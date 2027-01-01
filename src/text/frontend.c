#include "anlangc/frontend.h"
#include "anlangc/sexpr.h"
#include "anlangc/ffi.h"
#include "anlangc/layout.h"

#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define ANL_MAX_FUNCS 4096u
#define ANL_MAX_VARS 128u
#define ANL_MAX_LOCALS 128u
#define ANL_MAX_BLOCKS 256u
#define ANL_MAX_SCOPES 128u
#define ANL_MAX_DEFERS 128u
#define ANL_MAX_CLOSURES 512u
#define ANL_MAX_CLOSURE_CAPTURES 32u

typedef struct anl_fn_info {
  const anl_sexpr *decl;
  const anl_sexpr *name;
  const anl_sexpr *type_params;
  const anl_sexpr *bounds_form;
  const anl_sexpr *check_bounds_form;
  const anl_sexpr *impl_type_params_form;
  const anl_sexpr *regions_form;
  const anl_sexpr *outlives_form;
  const anl_sexpr *params;
  const anl_sexpr *ret_form;
  const anl_sexpr *effects;
  const anl_sexpr *doc_form;
  const anl_sexpr *export_form;
  const anl_sexpr *inline_form;
  const anl_sexpr *safety_form;
  bool is_unsafe_fn;
  bool is_import;
  size_t body_start;
  size_t order;
} anl_fn_info;

typedef struct anl_var {
  const anl_sexpr *name;
  const anl_sexpr *core_name;
  const anl_sexpr *type;
  size_t scope_id;
  bool is_temp;
  size_t temp_id;
  bool auto_drop;
  bool consumed;
  bool is_copy_capture;
  bool is_move_capture;
  bool is_borrow_capture;
  bool is_borrow_mut_capture;
  size_t capture_slot;
  size_t borrow_source;
  size_t place_owner;
  size_t borrow_loan_count;
  size_t borrow_mut_loan_count;
  size_t borrowed_source_count;
  size_t borrowed_sources[ANL_MAX_CLOSURE_CAPTURES];
  bool borrowed_sources_mut[ANL_MAX_CLOSURE_CAPTURES];
} anl_var;

typedef struct anl_scope {
  size_t id;
  bool is_loop;
} anl_scope;

typedef struct anl_defer_action {
  size_t scope_id;
  const char *code;
  size_t code_len;
  anl_span span;
} anl_defer_action;

typedef struct anl_local {
  const anl_sexpr *name;
  const anl_sexpr *type;
} anl_local;

typedef struct anl_block {
  char label[32];
  anl_buf code;
  anl_span spans[256];
  size_t span_count;
} anl_block;

typedef enum anl_const_kind {
  ANL_CONST_INT = 0,
  ANL_CONST_FLOAT,
  ANL_CONST_BOOL,
  ANL_CONST_STRING
} anl_const_kind;

typedef struct anl_const_value {
  anl_const_kind kind;
  unsigned bits;
  bool is_signed;
  uint64_t raw;
  double f;
  bool b;
  const char *data;
  size_t len;
} anl_const_value;

typedef struct anl_const_entry {
  const anl_sexpr *decl;
  const anl_sexpr *name;
  const anl_sexpr *type;
  const anl_sexpr *expr;
  bool is_private;
  size_t order;
  int state;
  const anl_sexpr *forward_at;
  const anl_sexpr *forward_name;
  anl_const_value type_desc;
  anl_const_value value;
} anl_const_entry;

typedef struct anl_closure_capture {
  const anl_sexpr *name;
  const anl_sexpr *type;
  bool is_move;
  bool is_borrow;
  bool is_borrow_mut;
  bool is_nested_borrow_mut;
  const anl_sexpr *region;
  size_t source_var_index;
} anl_closure_capture;

typedef struct anl_closure_task {
  const anl_sexpr *expr;
  const anl_sexpr *params;
  const anl_sexpr *ret_form;
  const anl_sexpr *effects;
  const anl_sexpr *regions_form;
  const anl_sexpr *safety_form;
  bool is_unsafe;
  size_t body_start;
  const anl_sexpr *lift_name;
  size_t capture_count;
  anl_closure_capture captures[ANL_MAX_CLOSURE_CAPTURES];
} anl_closure_task;

typedef struct anl_temp_borrow {
  size_t temp_id;
  size_t source_count;
  size_t sources[ANL_MAX_CLOSURE_CAPTURES];
  bool sources_mut[ANL_MAX_CLOSURE_CAPTURES];
  struct anl_temp_borrow *next;
} anl_temp_borrow;

typedef struct anl_ctx {
  anl_arena *arena;
  anl_diag_list *diags;
  bool failed;
  bool oom;
  const anl_sexpr *module;
  const anl_ffi_env *ffi;
  anl_anl_map_entry maps[4096];
  size_t map_count;
  anl_fn_info fns[ANL_MAX_FUNCS];
  size_t fn_count;
  anl_const_entry *consts;
  size_t const_count;
  size_t const_cap;
  const anl_sexpr *cur_type_params;
  bool allow_self_type;
  const anl_sexpr *cur_trait_assoc[64];
  size_t cur_trait_assoc_count;
  const anl_sexpr *cur_trait_name;
  const anl_sexpr *cur_trait_decl;
  const anl_sexpr *cur_gat_type_params;
  const anl_sexpr *cur_impl_trait;
  const anl_sexpr *cur_impl_target;
  const anl_sexpr *traits[256];
  size_t trait_count;
  const anl_sexpr *impls[256];
  size_t impl_count;
  const anl_sexpr *module_name;
  size_t closure_counter;
  anl_closure_task closures[ANL_MAX_CLOSURES];
  size_t closure_count;
} anl_ctx;

typedef struct anl_fn_gen {
  anl_ctx *ctx;
  anl_fn_info *info;
  anl_var vars[ANL_MAX_VARS];
  size_t var_count;
  anl_local locals[ANL_MAX_LOCALS];
  size_t local_count;
  anl_block blocks[ANL_MAX_BLOCKS];
  size_t block_count;
  size_t current_block;
  size_t temp_counter;
  size_t if_counter;
  size_t match_counter;
  size_t while_counter;
  size_t loan_counter;
  size_t region_counter;
  size_t unsafe_depth;
  bool is_unsafe_fn;
  const anl_sexpr *closure_env_name;
  bool closure_lift;
  size_t branch_depth;
  size_t loop_ids[16];
  bool loop_is_for[16];
  size_t loop_depth;
  anl_scope scopes[ANL_MAX_SCOPES];
  size_t scope_depth;
  size_t next_scope_id;
  anl_defer_action defers[ANL_MAX_DEFERS];
  size_t defer_count;
  anl_temp_borrow *temp_borrows;
  const anl_sexpr *cur_src;
  const anl_ffi_function *native_fn_temps[2048];
} anl_fn_gen;

static bool fail_code(anl_ctx *ctx, const anl_sexpr *at,
                      anl_diag_code code, const char *rule,
                      const char *message) {
  if (!ctx->failed && ctx->diags != NULL) {
    anl_diag diag = {.code = code,
                    .rule = rule,
                    .node = (size_t)-1,
                    .span = at != NULL ? at->span : (anl_span){0, 0},
                    .message = message};
    if (!anl_diag_list_push(ctx->diags, diag)) {
      ctx->oom = true;
    }
  }
  ctx->failed = true;
  return false;
}

static bool fail(anl_ctx *ctx, const anl_sexpr *at, const char *message) {
  return fail_code(ctx, at, ANL_DIAG_TYPE_INVALID, "ANL", message);
}

static bool fail_fmt(anl_ctx *ctx, const anl_sexpr *at,
                     anl_diag_code code, const char *rule,
                     const char *fmt, ...) {
  char tmp[512];
  va_list args;
  va_start(args, fmt);
  int written = vsnprintf(tmp, sizeof(tmp), fmt, args);
  va_end(args);
  if (written < 0) written = 0;
  if ((size_t)written >= sizeof(tmp)) written = (int)sizeof(tmp) - 1;
  char *copy = (char *)anl_arena_alloc(ctx->arena, (size_t)written + 1u, 1);
  if (copy == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return false;
  }
  memcpy(copy, tmp, (size_t)written);
  copy[written] = '\0';
  return fail_code(ctx, at, code, rule, copy);
}

static bool is_list(const anl_sexpr *e) {
  return e != NULL && e->kind == ANL_SEXPR_LIST;
}
static bool is_atom(const anl_sexpr *e) {
  return e != NULL && e->kind == ANL_SEXPR_ATOM;
}
static bool atom_is(const anl_sexpr *e, const char *text) {
  if (!is_atom(e)) {
    return false;
  }
  const size_t n = strlen(text);
  return e->as.atom.len == n && memcmp(e->as.atom.data, text, n) == 0;
}
static bool atoms_equal(const anl_sexpr *a, const anl_sexpr *b) {
  return is_atom(a) && is_atom(b) && a->as.atom.len == b->as.atom.len &&
         memcmp(a->as.atom.data, b->as.atom.data, a->as.atom.len) == 0;
}

static bool is_const_name_atom(const anl_sexpr *e) {
  if (!is_atom(e) || e->as.atom.len == 0) return false;
  char c0 = e->as.atom.data[0];
  if (!((c0 >= 'a' && c0 <= 'z') || (c0 >= 'A' && c0 <= 'Z'))) {
    return false;
  }
  for (size_t i = 1; i < e->as.atom.len; ++i) {
    char c = e->as.atom.data[i];
    if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
          (c >= '0' && c <= '9') || c == '_')) {
      return false;
    }
  }
  return true;
}

static bool const_lookup_name(const anl_ctx *ctx, const anl_sexpr *name,
                              size_t *out) {
  if (!is_atom(name)) return false;
  for (size_t i = 0; i < ctx->const_count; ++i) {
    if (atoms_equal(ctx->consts[i].name, name)) {
      if (out != NULL) *out = i;
      return true;
    }
  }
  return false;
}

static bool const_name_collides(const anl_ctx *ctx, const anl_sexpr *name) {
  return const_lookup_name(ctx, name, NULL);
}
static bool is_form(const anl_sexpr *e, const char *name) {
  return is_list(e) && e->as.list.len > 0 &&
         atom_is(e->as.list.items[0], name);
}
static bool is_mutable_global_form_anl(const anl_sexpr *e) {
  return is_form(e, "var") || is_form(e, "global") ||
         is_form(e, "static") || is_form(e, "mutable");
}
static bool is_ident_atom(const anl_sexpr *e) {
  if (!is_atom(e) || e->as.atom.len == 0 ||
      e->as.atom.data[0] < 'a' || e->as.atom.data[0] > 'z') {
    return false;
  }
  for (size_t i = 1; i < e->as.atom.len; ++i) {
    char c = e->as.atom.data[i];
    if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_')) {
      return false;
    }
  }
  return true;
}
static bool is_qname_atom(const anl_sexpr *e) {
  if (!is_atom(e) || e->as.atom.len == 0) {
    return false;
  }
  const char *t = e->as.atom.data;
  size_t start = 0;
  for (size_t i = 0; i <= e->as.atom.len; ++i) {
    if (i == e->as.atom.len || t[i] == '.') {
      if (i == start) {
        return false;
      }
      for (size_t j = start; j < i; ++j) {
        char c = t[j];
        if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
              c == '_')) {
          return false;
        }
      }
      if (!(t[start] >= 'a' && t[start] <= 'z')) {
        return false;
      }
      start = i + 1;
    }
  }
  return true;
}

static bool type_is_closure_expr(const anl_sexpr *t) {
  return is_list(t) && t->as.list.len >= 1u &&
         is_atom(t->as.list.items[0]) &&
         atom_is(t->as.list.items[0], "closure");
}

static bool closure_type_parts(const anl_sexpr *t, const anl_sexpr **params,
                               const anl_sexpr **ret,
                               const anl_sexpr **effects) {
  if (params != NULL) *params = NULL;
  if (ret != NULL) *ret = NULL;
  if (effects != NULL) *effects = NULL;
  if (!type_is_closure_expr(t)) return false;
  const anl_sexpr *p = NULL, *r = NULL, *e = NULL;
  for (size_t i = 1; i < t->as.list.len; ++i) {
    const anl_sexpr *it = t->as.list.items[i];
    if (is_form(it, "params")) p = it;
    else if (is_form(it, "ret")) r = it;
    else if (is_form(it, "effects")) e = it;
  }
  if (p == NULL || r == NULL || e == NULL || r->as.list.len != 2u) {
    return false;
  }
  if (params != NULL) *params = p;
  if (ret != NULL) *ret = r;
  if (effects != NULL) *effects = e;
  return true;
}

static bool type_is_copy_expr(const anl_sexpr *t);
static bool type_contains_closure_expr(const anl_sexpr *t);

static bool is_fn_type_form(const anl_sexpr *e) {
  return is_list(e) && e->as.list.len > 0 &&
         atom_is(e->as.list.items[0], "fn");
}

static unsigned effect_atom_bit(const anl_sexpr *e) {
  if (atom_is(e, "io")) return 1u << 0;
  if (atom_is(e, "alloc")) return 1u << 1;
  if (atom_is(e, "abort")) return 1u << 2;
  if (atom_is(e, "task")) return 1u << 3;
  return 0;
}

static unsigned effects_mask_expr(const anl_sexpr *form) {
  if (!is_form(form, "effects")) {
    return 0;
  }
  unsigned mask = 0;
  for (size_t i = 1; i < form->as.list.len; ++i) {
    mask |= effect_atom_bit(form->as.list.items[i]);
  }
  return mask;
}

static bool is_128bit_int_type_atom_anl(const anl_sexpr *atom) {
  return atom_is(atom, "i128") || atom_is(atom, "u128");
}

static bool is_primitive_type_atom_anl(const anl_sexpr *atom) {
  static const char *const names[] = {
      "unit", "bool", "i8", "i16", "i32", "i64", "i128",
      "u8", "u16", "u32", "u64", "u128", "f32", "f64",
      "string", "u8x16", "u8x32", "region-token"};
  for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); ++i) {
    if (atom_is(atom, names[i])) return true;
  }
  return false;
}

static bool is_builtin_type_form_atom(const anl_sexpr *atom) {
  static const char *const names[] = {
      "ptr-const", "own", "shared", "result", "ptr", "ptr-mut",
      "rawptr", "rawptr-mut", "array", "ref", "ref-mut", "slice",
      "slice-mut", "ffi", "fn"};
  for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); ++i) {
    if (atom_is(atom, names[i])) return true;
  }
  return false;
}

static bool is_type_param_name_atom(const anl_sexpr *e) {
  if (!is_atom(e) || e->as.atom.len == 0) return false;
  char c0 = e->as.atom.data[0];
  if (!((c0 >= 'a' && c0 <= 'z') || (c0 >= 'A' && c0 <= 'Z'))) {
    return false;
  }
  for (size_t i = 1; i < e->as.atom.len; ++i) {
    char c = e->as.atom.data[i];
    if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
          (c >= '0' && c <= '9') || c == '_')) {
      return false;
    }
  }
  return true;
}

static bool is_type_name_atom_anl(const anl_sexpr *e) {
  return is_type_param_name_atom(e);
}

static bool name_has_reserved_prefix(const anl_sexpr *e) {
  if (!is_atom(e) || e->as.atom.len < 9u) return false;
  return memcmp(e->as.atom.data, "anl_mono_", 9u) == 0 ||
         memcmp(e->as.atom.data, "anl_impl_", 9u) == 0 ||
         memcmp(e->as.atom.data, "anl_closure_", 12u) == 0;
}

static const char *reserved_prefix_name(const anl_sexpr *e) {
  if (is_atom(e) && e->as.atom.len >= 9u &&
      memcmp(e->as.atom.data, "anl_impl_", 9u) == 0) {
    return "anl_impl_";
  }
  return "anl_mono_";
}

static const anl_sexpr *type_decl_params_form(const anl_sexpr *decl) {
  if (!is_list(decl) || decl->as.list.len <= 3u) return NULL;
  const anl_sexpr *p = decl->as.list.items[3];
  if (is_form(p, "type-params")) return p;
  return NULL;
}

static const anl_sexpr *type_params_inner(const anl_sexpr *params_form) {
  if (!is_list(params_form) || params_form->as.list.len != 2u) return NULL;
  const anl_sexpr *inner = params_form->as.list.items[1];
  if (!is_list(inner)) return NULL;
  return inner;
}

static size_t type_params_lookup(const anl_sexpr *params_inner,
                                 const anl_sexpr *name) {
  if (!is_list(params_inner) || !is_atom(name)) return (size_t)-1;
  for (size_t i = 0; i < params_inner->as.list.len; ++i) {
    if (atoms_equal(params_inner->as.list.items[i], name)) return i;
  }
  return (size_t)-1;
}

static bool type_params_contains(const anl_sexpr *params_inner,
                                 const anl_sexpr *name) {
  return type_params_lookup(params_inner, name) != (size_t)-1;
}

static const anl_sexpr *find_any_type_decl(anl_ctx *ctx,
                                           const anl_sexpr *name) {
  if (!is_list(ctx->module) || !is_atom(name)) return NULL;
  for (size_t i = 2; i < ctx->module->as.list.len; ++i) {
    const anl_sexpr *item = ctx->module->as.list.items[i];
    if (is_form(item, "type") && item->as.list.len >= 3u &&
        is_atom(item->as.list.items[1]) &&
        atoms_equal(item->as.list.items[2], name)) {
      return item;
    }
  }
  return NULL;
}

static size_t type_decl_arity(const anl_sexpr *decl) {
  const anl_sexpr *inner =
      type_params_inner(type_decl_params_form(decl));
  return is_list(inner) ? inner->as.list.len : 0u;
}

static const anl_sexpr *validate_type_params_form(anl_ctx *ctx,
                                                  const anl_sexpr *form) {
  if (!is_form(form, "type-params") || form->as.list.len != 2u ||
      !is_list(form->as.list.items[1])) {
    fail(ctx, form, "type-params must be (type-params (T ...))");
    return NULL;
  }
  const anl_sexpr *inner = form->as.list.items[1];
  if (inner->as.list.len == 0) {
    fail(ctx, form, "type-params must not be empty");
    return NULL;
  }
  for (size_t i = 0; i < inner->as.list.len; ++i) {
    const anl_sexpr *name = inner->as.list.items[i];
    if (!is_type_param_name_atom(name)) {
      fail(ctx, is_atom(name) ? name : form, "invalid type parameter name");
      return NULL;
    }
    if (is_primitive_type_atom_anl(name)) {
      fail_fmt(ctx, name, ANL_DIAG_TYPE_INVALID, "TYPE",
               "type parameter name %.*s collides with a primitive type",
               (int)name->as.atom.len, name->as.atom.data);
      return NULL;
    }
    for (size_t j = 0; j < i; ++j) {
      if (atoms_equal(name, inner->as.list.items[j])) {
        fail_fmt(ctx, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                 "duplicate type parameter %.*s",
                 (int)name->as.atom.len, name->as.atom.data);
        return NULL;
      }
    }
  }
  return inner;
}

static const anl_sexpr *validate_regions_form(anl_ctx *ctx,
                                              const anl_sexpr *form) {
  if (!is_form(form, "regions") || !is_list(form)) {
    fail(ctx, form, "regions must be (regions r...)");
    return NULL;
  }
  for (size_t i = 1; i < form->as.list.len; ++i) {
    const anl_sexpr *name = form->as.list.items[i];
    if (!is_ident_atom(name) || atom_is(name, "frame") ||
        atom_is(name, "static")) {
      fail(ctx, is_atom(name) ? name : form, "invalid region parameter name");
      return NULL;
    }
    for (size_t j = 1; j < i; ++j) {
      if (atoms_equal(name, form->as.list.items[j])) {
        fail_fmt(ctx, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                 "duplicate region parameter %.*s",
                 (int)name->as.atom.len, name->as.atom.data);
        return NULL;
      }
    }
  }
  return form;
}

static const anl_sexpr *validate_outlives_form(anl_ctx *ctx,
                                               const anl_sexpr *form) {
  if (!is_form(form, "outlives") || form->as.list.len != 3 ||
      !is_ident_atom(form->as.list.items[1]) ||
      !is_ident_atom(form->as.list.items[2])) {
    fail(ctx, form, "outlives must be (outlives LONGER SHORTER)");
    return NULL;
  }
  return form;
}

typedef struct anl_type_app {
  const anl_sexpr *name;
  const anl_sexpr *list;
  size_t arg_start;
  size_t arg_count;
} anl_type_app;

static bool type_expr_app_info(const anl_sexpr *t, anl_type_app *out) {
  if (is_atom(t)) {
    out->name = t;
    out->list = NULL;
    out->arg_start = 0;
    out->arg_count = 0;
    return true;
  }
  if (is_list(t) && t->as.list.len >= 1u &&
      is_atom(t->as.list.items[0])) {
    out->name = t->as.list.items[0];
    out->list = t;
    out->arg_start = 1;
    out->arg_count = t->as.list.len - 1u;
    return true;
  }
  return false;
}

static const anl_sexpr *find_trait_decl_anl(anl_ctx *ctx,
                                            const anl_sexpr *name);
static const anl_sexpr *trait_find_assoc_decl_anl(const anl_sexpr *trait,
                                                   const anl_sexpr *name);
static size_t trait_assoc_arity_anl(const anl_sexpr *decl);
static bool require_trait_object_safe_anl(anl_ctx *ctx,
                                          const anl_sexpr *trait_name,
                                          const anl_sexpr *trait,
                                          const anl_sexpr *at);
static bool type_contains_dyn_expr(const anl_sexpr *t);

static bool ctx_assoc_contains(const anl_ctx *ctx, const anl_sexpr *atom) {
  if (!is_atom(atom)) return false;
  for (size_t i = 0; i < ctx->cur_trait_assoc_count; ++i) {
    if (atoms_equal(ctx->cur_trait_assoc[i], atom)) return true;
  }
  return false;
}

static const anl_sexpr *ctx_assoc_decl(const anl_ctx *ctx,
                                       const anl_sexpr *atom) {
  if (!is_atom(atom) || ctx->cur_trait_decl == NULL) return NULL;
  return trait_find_assoc_decl_anl(ctx->cur_trait_decl, atom);
}

static bool type_contains_dyn_expr(const anl_sexpr *t) {
  if (is_list(t) && t->as.list.len >= 2u &&
      is_atom(t->as.list.items[0]) && atom_is(t->as.list.items[0], "dyn")) {
    return true;
  }
  if (is_list(t)) {
    for (size_t i = 0; i < t->as.list.len; ++i) {
      if (type_contains_dyn_expr(t->as.list.items[i])) return true;
    }
  }
  return false;
}

static bool validate_type_expr_flags(anl_ctx *ctx, const anl_sexpr *t,
                                     const anl_sexpr *type_params,
                                     bool inst_arg, bool in_type_app) {
  if (is_atom(t)) {
    if (atom_is(t, "dyn")) {
      return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "dyn type must be (dyn TRAIT)");
    }
    if (ctx->allow_self_type && atom_is(t, "Self")) {
      return true;
    }
    if (ctx_assoc_contains(ctx, t)) {
      const anl_sexpr *adecl = ctx_assoc_decl(ctx, t);
      size_t arity = adecl != NULL ? trait_assoc_arity_anl(adecl) : 0u;
      if (arity > 0u) {
        const anl_sexpr *tn = ctx->cur_trait_name;
        return fail_fmt(ctx, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "associated type %.*s.%.*s expects %zu type "
                        "argument%s, got 0",
                        tn != NULL ? (int)tn->as.atom.len : 0,
                        tn != NULL ? tn->as.atom.data : "",
                        (int)t->as.atom.len, t->as.atom.data, arity,
                        arity == 1u ? "" : "s");
      }
      return true;
    }
    if (is_128bit_int_type_atom_anl(t)) {
      return fail_code(ctx, t, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "128-bit integer types (i128/u128) are not supported");
    }
    if (is_primitive_type_atom_anl(t)) return true;
    if (type_params_contains(type_params, t)) {
      return true;
    }
    const anl_sexpr *decl = find_any_type_decl(ctx, t);
    if (decl != NULL) {
      if (type_decl_arity(decl) > 0) {
        size_t arity = type_decl_arity(decl);
        return fail_fmt(ctx, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "type %.*s expects %zu type argument%s, got 0",
                        (int)t->as.atom.len, t->as.atom.data, arity,
                        arity == 1 ? "" : "s");
      }
      return true;
    }
    if (inst_arg) {
      return fail_fmt(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "type argument contains unbound type parameter %.*s",
                      (int)t->as.atom.len, t->as.atom.data);
    }
    if (type_params != NULL || in_type_app ||
        (t->as.atom.len > 0 && t->as.atom.data[0] >= 'A' &&
         t->as.atom.data[0] <= 'Z')) {
      return fail_fmt(ctx, t, ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown type %.*s",
                      (int)t->as.atom.len, t->as.atom.data);
    }
    if (is_ident_atom(t)) return true;
    return fail(ctx, t, "invalid type name");
  }
  if (!is_list(t) || t->as.list.len == 0 || !is_atom(t->as.list.items[0])) {
    return fail(ctx, t, "invalid type expression");
  }
  const anl_sexpr **items = (const anl_sexpr **)t->as.list.items;
  const size_t len = t->as.list.len;
  const anl_sexpr *head = items[0];
  if (atom_is(head, "dyn")) {
    if (len == 1u) {
      return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "dyn type must be (dyn TRAIT)");
    }
    if (len > 2u) {
      return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "dyn type takes exactly one trait in this version");
    }
    if (!is_atom(items[1]) || !is_type_name_atom_anl(items[1])) {
      return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "dyn type must be (dyn TRAIT)");
    }
    const anl_sexpr *trait_decl = find_trait_decl_anl(ctx, items[1]);
    if (trait_decl == NULL) {
      return fail_fmt(ctx, items[1], ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown trait %.*s", (int)items[1]->as.atom.len,
                      items[1]->as.atom.data);
    }
    if (!require_trait_object_safe_anl(ctx, items[1], trait_decl, t)) {
      return false;
    }
    return true;
  }
  if (atom_is(head, "ptr-const")) {
    return fail(ctx, t, "ptr-const is only allowed in .anlbind bindings");
  }
  if (atom_is(head, "inst")) {
    return fail_fmt(
        ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
        "(inst ...) is only allowed as a call target or fnref target");
  }
  if (atom_is(head, "rawptr") || atom_is(head, "rawptr-mut")) {
    if (len != 2) {
      return fail(ctx, t, "raw pointer type takes one argument");
    }
    if (!validate_type_expr_flags(ctx, items[1], type_params, inst_arg,
                                  in_type_app)) {
      return false;
    }
    if (!anl_layout_ptr_target_valid(ctx->module, items[1])) {
      return fail(ctx, items[1], "invalid raw pointer target type");
    }
    return true;
  }
  if (atom_is(head, "own") || atom_is(head, "shared") ||
      atom_is(head, "result") || atom_is(head, "ptr") ||
      atom_is(head, "ptr-mut")) {
    if (len != 2) {
      return fail(ctx, t, "type form takes one argument");
    }
    if (!validate_type_expr_flags(ctx, items[1], type_params, inst_arg,
                                  in_type_app)) {
      return false;
    }
    if (!atom_is(head, "own") &&
        anl_layout_contains_rawptr(ctx->module, items[1])) {
      return fail(ctx, t,
                  "raw pointer types are not allowed in this type form");
    }
    return true;
  }
  if (atom_is(head, "array")) {
    if (len != 3) {
      return fail(ctx, t, "array type takes an element type and length");
    }
    return validate_type_expr_flags(ctx, items[1], type_params, inst_arg,
                                    in_type_app);
  }
  if (atom_is(head, "ref") || atom_is(head, "ref-mut") ||
      atom_is(head, "slice") || atom_is(head, "slice-mut")) {
    if (len != 3 || !is_ident_atom(items[1])) {
      return fail(ctx, t, "reference type takes a region and a type");
    }
    if (!validate_type_expr_flags(ctx, items[2], type_params, inst_arg,
                                  in_type_app)) {
      return false;
    }
    if (anl_layout_contains_rawptr(ctx->module, items[2])) {
      return fail(ctx, t,
                  "raw pointer types are not allowed in reference or slice types");
    }
    return true;
  }
  if (atom_is(head, "assoc-type")) {
    if (len < 4u || !is_atom(items[1]) || !is_atom(items[2])) {
      return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "assoc-type must be (assoc-type TRAIT ITEM TYPE)");
    }
    const anl_sexpr *ptrait = find_trait_decl_anl(ctx, items[1]);
    if (ptrait == NULL) {
      return fail_fmt(ctx, items[1], ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown trait %.*s",
                      (int)items[1]->as.atom.len, items[1]->as.atom.data);
    }
    const anl_sexpr *adecl = trait_find_assoc_decl_anl(ptrait, items[2]);
    if (adecl == NULL) {
      return fail_fmt(ctx, items[2], ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown associated type %.*s.%.*s",
                      (int)items[1]->as.atom.len, items[1]->as.atom.data,
                      (int)items[2]->as.atom.len, items[2]->as.atom.data);
    }
    const size_t arity = trait_assoc_arity_anl(adecl);
    const size_t got = len - 4u;
    if (arity == 0u) {
      if (len != 4u) {
        return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "assoc-type must be (assoc-type TRAIT ITEM TYPE)");
      }
    } else if (got != arity) {
      return fail_fmt(ctx, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "associated type %.*s.%.*s expects %zu type "
                      "argument%s, got %zu",
                      (int)items[1]->as.atom.len, items[1]->as.atom.data,
                      (int)items[2]->as.atom.len, items[2]->as.atom.data,
                      arity, arity == 1u ? "" : "s", got);
    }
    if (!validate_type_expr_flags(ctx, items[3], type_params, inst_arg,
                                  in_type_app)) {
      return false;
    }
    for (size_t i = 4u; i < len; ++i) {
      if (!validate_type_expr_flags(ctx, items[i], type_params, inst_arg,
                                    true)) {
        return false;
      }
    }
    return true;
  }
  if (atom_is(head, "ffi")) {
    if (len != 3 || !is_qname_atom(items[1]) || !is_ident_atom(items[2])) {
      return fail(ctx, t, "ffi type must be (ffi BINDING TYPE)");
    }
    return true;
  }
  if (atom_is(head, "closure")) {
    if (type_params != NULL) {
      return fail_code(ctx, t, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "generic closures are not supported in this version");
    }
    size_t pos = 1u;
    bool unsafe = false;
    if (pos < len && is_form(items[pos], "safety")) {
      const anl_sexpr *sf = items[pos];
      if (sf->as.list.len != 2u || !is_atom(sf->as.list.items[1]) ||
          !atom_is(sf->as.list.items[1], "unsafe")) {
        return fail_code(ctx, sf, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "malformed closure type");
      }
      unsafe = true;
      pos += 1u;
    }
    if (pos < len && is_form(items[pos], "type-params")) {
      return fail_code(ctx, items[pos], ANL_DIAG_UNSUPPORTED, "TYPE",
                       "generic closures are not supported in this version");
    }
    const anl_sexpr *closure_regions_form = NULL;
    if (pos < len && is_form(items[pos], "regions")) {
      closure_regions_form = items[pos];
      for (size_t ri = 1; ri < closure_regions_form->as.list.len; ++ri) {
        const anl_sexpr *rname = closure_regions_form->as.list.items[ri];
        if (!is_ident_atom(rname) || atom_is(rname, "frame") ||
            atom_is(rname, "static")) {
          return fail_code(ctx, rname, ANL_DIAG_TYPE_INVALID, "TYPE",
                           "invalid region parameter name");
        }
        for (size_t rj = 1; rj < ri; ++rj) {
          if (atoms_equal(rname, closure_regions_form->as.list.items[rj])) {
            return fail_fmt(ctx, rname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                            "duplicate region %.*s",
                            (int)rname->as.atom.len, rname->as.atom.data);
          }
        }
      }
      pos += 1u;
    }
    if (len - pos != 4u || !is_form(items[pos], "params") ||
        !is_form(items[pos + 1u], "ret") ||
        items[pos + 1u]->as.list.len != 2u ||
        !is_form(items[pos + 2u], "effects") ||
        !is_form(items[pos + 3u], "captures")) {
      return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "malformed closure type");
    }
    const anl_sexpr *params = items[pos];
    const anl_sexpr *ret_form = items[pos + 1u];
    const anl_sexpr *effects = items[pos + 2u];
    const anl_sexpr *caps = items[pos + 3u];
    if (caps->as.list.len < 2u) {
      if (unsafe) {
        return fail_code(
            ctx, caps, ANL_DIAG_UNSUPPORTED, "TYPE",
            "unsafe closures without captures are not supported in this "
            "version");
      }
      return fail_code(ctx, caps, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "closure type captures must not be empty");
    }
    const bool rawptr_allowed = anl_safety_permits_rawptr(unsafe);
    for (size_t i = 1; i < params->as.list.len; ++i) {
      if (!validate_type_expr_flags(ctx, params->as.list.items[i], type_params,
                                    inst_arg, in_type_app)) {
        return false;
      }
      if (!rawptr_allowed &&
          anl_layout_contains_rawptr(ctx->module, params->as.list.items[i])) {
        return fail_code(ctx, params->as.list.items[i],
                         ANL_DIAG_TYPE_INVALID, "TYPE",
                         "raw pointer types are not allowed in closure types");
      }
    }
    if (!validate_type_expr_flags(ctx, ret_form->as.list.items[1], type_params,
                                  inst_arg, in_type_app)) {
      return false;
    }
    if (!rawptr_allowed &&
        anl_layout_contains_rawptr(ctx->module, ret_form->as.list.items[1])) {
      return fail_code(ctx, ret_form->as.list.items[1], ANL_DIAG_TYPE_INVALID,
                       "TYPE",
                       "raw pointer types are not allowed in closure types");
    }
    unsigned seen = 0;
    for (size_t i = 1; i < effects->as.list.len; ++i) {
      const anl_sexpr *eff = effects->as.list.items[i];
      unsigned bit = effect_atom_bit(eff);
      if (!is_atom(eff) || bit == 0) {
        return fail(ctx, eff, "unknown effect in closure type");
      }
      if ((seen & bit) != 0) {
        return fail(ctx, eff, "duplicate effect in closure type");
      }
      seen |= bit;
    }
    for (size_t i = 1; i < caps->as.list.len; ++i) {
      const anl_sexpr *cap = caps->as.list.items[i];
      if (!is_form(cap, "copy") && !is_form(cap, "move") &&
          !is_form(cap, "borrow") && !is_form(cap, "borrow-mut")) {
        return fail_code(ctx, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "malformed closure capture");
      }
      const bool is_copy = is_form(cap, "copy");
      const bool is_move = is_form(cap, "move");
      const bool is_borrow = is_form(cap, "borrow");
      const bool is_borrow_mut = is_form(cap, "borrow-mut");
      const size_t want = is_copy || is_move ? 2u : 3u;
      if (cap->as.list.len != want) {
        return fail_code(ctx, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "malformed closure capture");
      }
      if (want == 3u &&
          (!is_atom(cap->as.list.items[1]) ||
           !is_ident_atom(cap->as.list.items[1]))) {
        return fail_code(ctx, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "malformed closure capture");
      }
      const anl_sexpr *ty = cap->as.list.items[want - 1u];
      if (!validate_type_expr_flags(ctx, ty, type_params, inst_arg,
                                    in_type_app)) {
        return false;
      }
      if (!rawptr_allowed && anl_layout_contains_rawptr(ctx->module, ty)) {
        return fail_code(ctx, ty, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "raw pointer types are not allowed in closure types");
      }
      if (is_copy) {
        if (!type_is_copy_expr(ty)) {
          return fail_code(ctx, ty, ANL_DIAG_TYPE_INVALID, "TYPE",
                           "closure copy capture requires a Copy type");
        }
      } else if (is_move) {
        /* accepted */
      } else if (is_borrow_mut || is_borrow) {
        bool declared = false;
        if (closure_regions_form != NULL) {
          for (size_t ri = 1; ri < closure_regions_form->as.list.len; ++ri) {
            if (atoms_equal(cap->as.list.items[1],
                            closure_regions_form->as.list.items[ri])) {
              declared = true;
              break;
            }
          }
        }
        if (!declared) {
          return fail_code(ctx, cap->as.list.items[1], ANL_DIAG_UNKNOWN_NAME,
                           "NAME", "unknown region");
        }
        if (is_borrow_mut && is_list(ty) && ty->as.list.len >= 2u &&
            is_atom(ty->as.list.items[0]) &&
            atom_is(ty->as.list.items[0], "shared")) {
          return fail_code(ctx, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                           "cannot mutably borrow shared handle");
        }
      } else {
        return fail_code(ctx, cap, ANL_DIAG_UNSUPPORTED, "TYPE",
                         "closure capture mode is not supported in this "
                         "version");
      }
    }
    return true;
  }
  if (atom_is(head, "capture-env")) {
    return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "capture-env is an internal type");
  }

  if (atom_is(head, "fn")) {
    if (len >= 2 && is_form(items[1], "type-params")) {
      return fail_fmt(ctx, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "function types cannot declare type parameters");
    }
    if (len != 4 && len != 5) {
      return fail(ctx, t,
                  "function type must be (fn (params TYPE...) (ret TYPE) (effects ...))");
    }
    if (len == 5 && (!is_form(items[4], "method") ||
                     items[4]->as.list.len < 2u ||
                     items[4]->as.list.len > 3u)) {
      return fail(ctx, items[4], "malformed method value type marker");
    }
    const anl_sexpr *params = items[1];
    if (!is_form(params, "params")) {
      return fail(ctx, params,
                  "function type params must be (params TYPE...)");
    }
    for (size_t i = 1; i < params->as.list.len; ++i) {
      if (!validate_type_expr_flags(ctx, params->as.list.items[i],
                                    type_params, inst_arg, in_type_app)) {
        return false;
      }
      if (anl_layout_contains_rawptr_outside_unsafe_closure(
              ctx->module, params->as.list.items[i])) {
        return fail(ctx, params->as.list.items[i],
                    "raw pointer types are not allowed in function types");
      }
    }
    const anl_sexpr *ret = items[2];
    if (!is_form(ret, "ret") || ret->as.list.len != 2) {
      return fail(ctx, ret, "function type ret must be (ret TYPE)");
    }
    if (!validate_type_expr_flags(ctx, ret->as.list.items[1], type_params,
                                  inst_arg, in_type_app)) {
      return false;
    }
    if (anl_layout_contains_rawptr_outside_unsafe_closure(
            ctx->module, ret->as.list.items[1])) {
      return fail(ctx, ret->as.list.items[1],
                  "raw pointer types are not allowed in function types");
    }
    const anl_sexpr *effects = items[3];
    if (!is_form(effects, "effects")) {
      return fail(ctx, effects, "function type effects must be (effects ...)");
    }
    unsigned seen = 0;
    for (size_t i = 1; i < effects->as.list.len; ++i) {
      const anl_sexpr *eff = effects->as.list.items[i];
      unsigned bit = effect_atom_bit(eff);
      if (!is_atom(eff) || bit == 0) {
        return fail(ctx, eff, "unknown effect in function type");
      }
      if ((seen & bit) != 0) {
        return fail(ctx, eff, "duplicate effect in function type");
      }
      seen |= bit;
    }
    return true;
  }

  if (type_params_contains(type_params, head)) {
    return fail_fmt(ctx, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "type parameter %.*s cannot be applied to type arguments",
                    (int)head->as.atom.len, head->as.atom.data);
  }
  if (ctx_assoc_contains(ctx, head)) {
    const anl_sexpr *adecl = ctx_assoc_decl(ctx, head);
    const size_t arity = adecl != NULL ? trait_assoc_arity_anl(adecl) : 0u;
    const size_t got = len - 1u;
    if (arity == 0u) {
      return fail_fmt(ctx, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "associated type %.*s cannot be applied to type "
                      "arguments",
                      (int)head->as.atom.len, head->as.atom.data);
    }
    if (got != arity) {
      const anl_sexpr *tn = ctx->cur_trait_name;
      return fail_fmt(ctx, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "associated type %.*s.%.*s expects %zu type "
                      "argument%s, got %zu",
                      tn != NULL ? (int)tn->as.atom.len : 0,
                      tn != NULL ? tn->as.atom.data : "",
                      (int)head->as.atom.len, head->as.atom.data, arity,
                      arity == 1u ? "" : "s", got);
    }
    for (size_t i = 1u; i < len; ++i) {
      if (!validate_type_expr_flags(ctx, items[i], type_params, inst_arg,
                                    true)) {
        return false;
      }
    }
    return true;
  }
  const anl_sexpr *decl = find_any_type_decl(ctx, head);
  if (decl == NULL) {
    if (inst_arg) {
      return fail_fmt(ctx, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "type argument contains unbound type parameter %.*s",
                      (int)head->as.atom.len, head->as.atom.data);
    }
    return fail_fmt(ctx, head, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown type %.*s", (int)head->as.atom.len,
                    head->as.atom.data);
  }
  const size_t arity = type_decl_arity(decl);
  if (arity == 0) {
    return fail_fmt(ctx, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "type %.*s is not generic", (int)head->as.atom.len,
                    head->as.atom.data);
  }
  if (len - 1u != arity) {
    return fail_fmt(ctx, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "type %.*s expects %zu type argument%s, got %zu",
                    (int)head->as.atom.len, head->as.atom.data, arity,
                    arity == 1 ? "" : "s", len - 1u);
  }
  for (size_t i = 1; i < len; ++i) {
    if (!validate_type_expr_flags(ctx, items[i], type_params, inst_arg,
                                  true)) {
      return false;
    }
  }
  return true;
}

static bool validate_type_expr(anl_ctx *ctx, const anl_sexpr *t) {
  return validate_type_expr_flags(ctx, t, ctx->cur_type_params, false,
                                  false);
}

static const anl_sexpr *new_type_list(anl_ctx *ctx, const anl_sexpr *like,
                                      size_t len,
                                      const anl_sexpr *const *items) {
  anl_sexpr *node = (anl_sexpr *)anl_arena_alloc(
      ctx->arena, sizeof(anl_sexpr), _Alignof(anl_sexpr));
  anl_sexpr **copy = (anl_sexpr **)anl_arena_alloc(
      ctx->arena, (len > 0 ? len : 1u) * sizeof(anl_sexpr *),
      _Alignof(anl_sexpr *));
  if (node == NULL || copy == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return NULL;
  }
  memset(node, 0, sizeof(*node));
  node->kind = ANL_SEXPR_LIST;
  node->span = like != NULL ? like->span : (anl_span){0, 0};
  node->as.list.items = copy;
  node->as.list.len = len;
  for (size_t i = 0; i < len; ++i) copy[i] = (anl_sexpr *)items[i];
  return node;
}

static const anl_sexpr *new_type_atom_like(anl_ctx *ctx, const char *text,
                                          const anl_sexpr *like) {
  size_t len = strlen(text);
  char *copy = (char *)anl_arena_alloc(ctx->arena, len + 1u, 1);
  anl_sexpr *node = (anl_sexpr *)anl_arena_alloc(
      ctx->arena, sizeof(anl_sexpr), _Alignof(anl_sexpr));
  if (copy == NULL || node == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return NULL;
  }
  memcpy(copy, text, len + 1u);
  memset(node, 0, sizeof(*node));
  node->kind = ANL_SEXPR_ATOM;
  node->span = like != NULL ? like->span : (anl_span){0, 0};
  node->as.atom.data = copy;
  node->as.atom.len = len;
  return node;
}

static const anl_sexpr *subst_type_expr(anl_ctx *ctx, const anl_sexpr *t,
                                        const anl_sexpr *params_inner,
                                        const anl_sexpr *const *args,
                                        size_t arg_count) {
  if (params_inner == NULL || t == NULL) return t;
  if (is_atom(t)) {
    size_t idx = type_params_lookup(params_inner, t);
    if (idx != (size_t)-1 && idx < arg_count) return args[idx];
    return t;
  }
  if (!is_list(t) || t->as.list.len == 0 || !is_atom(t->as.list.items[0])) {
    return t;
  }
  const anl_sexpr **items = (const anl_sexpr **)t->as.list.items;
  const size_t len = t->as.list.len;
  const anl_sexpr *head = items[0];
  if (atom_is(head, "effects")) return t;
  if (atom_is(head, "params") || atom_is(head, "ret") ||
      atom_is(head, "fn")) {
    const anl_sexpr **out = (const anl_sexpr **)anl_arena_alloc(
        ctx->arena, len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
    if (out == NULL) {
      ctx->oom = true;
      ctx->failed = true;
      return NULL;
    }
    out[0] = head;
    for (size_t i = 1; i < len; ++i) {
      const anl_sexpr *it = items[i];
      if (atom_is(head, "fn") && i == 3u) {
        out[i] = it;
      } else if (atom_is(head, "fn") && (i == 1u || i == 2u) &&
                 is_list(it) && it->as.list.len >= 1u &&
                 is_atom(it->as.list.items[0])) {
        const anl_sexpr *sub = subst_type_expr(ctx, it, params_inner, args,
                                               arg_count);
        if (sub == NULL) return NULL;
        out[i] = sub;
      } else if (atom_is(head, "params") ||
                 (atom_is(head, "ret") && i == 1u)) {
        const anl_sexpr *sub = subst_type_expr(ctx, it, params_inner, args,
                                               arg_count);
        if (sub == NULL) return NULL;
        out[i] = sub;
      } else {
        out[i] = it;
      }
    }
    return new_type_list(ctx, t, len, out);
  }
  if (atom_is(head, "ref") || atom_is(head, "ref-mut") ||
      atom_is(head, "slice") || atom_is(head, "slice-mut")) {
    if (len != 3u) return t;
    const anl_sexpr *sub = subst_type_expr(ctx, items[2], params_inner,
                                           args, arg_count);
    if (sub == NULL) return NULL;
    const anl_sexpr *out[3] = {head, items[1], sub};
    return new_type_list(ctx, t, 3, out);
  }
  if (atom_is(head, "array")) {
    if (len != 3u) return t;
    const anl_sexpr *sub = subst_type_expr(ctx, items[1], params_inner,
                                           args, arg_count);
    if (sub == NULL) return NULL;
    const anl_sexpr *out[3] = {head, sub, items[2]};
    return new_type_list(ctx, t, 3, out);
  }
  if (atom_is(head, "ffi")) return t;
  const anl_sexpr **out = (const anl_sexpr **)anl_arena_alloc(
      ctx->arena, len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (out == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return NULL;
  }
  out[0] = head;
  for (size_t i = 1; i < len; ++i) {
    const anl_sexpr *sub = subst_type_expr(ctx, items[i], params_inner, args,
                                           arg_count);
    if (sub == NULL) return NULL;
    out[i] = sub;
  }
  return new_type_list(ctx, t, len, out);
}

static const anl_sexpr *normalize_type_projection_anl(anl_ctx *ctx,
                                                     const anl_sexpr *t,
                                                     size_t depth);

static const anl_sexpr *subst_type_for_decl(anl_ctx *ctx,
                                            const anl_sexpr *decl,
                                            const anl_sexpr *inst_type,
                                            const anl_sexpr *t) {
  const anl_sexpr *params_inner =
      type_params_inner(type_decl_params_form(decl));
  if (params_inner == NULL) return t;
  anl_type_app app;
  if (!type_expr_app_info(inst_type, &app)) return t;
  const anl_sexpr *const *args = NULL;
  if (app.list != NULL && app.arg_count > 0) {
    args = (const anl_sexpr *const *)(app.list->as.list.items + app.arg_start);
  }
  return normalize_type_projection_anl(
      ctx, subst_type_expr(ctx, t, params_inner, args, app.arg_count), 0u);
}

static const anl_sexpr *subst_type_for_fn(anl_ctx *ctx,
                                          const anl_sexpr *type_params_form,
                                          const anl_sexpr *inst_form,
                                          const anl_sexpr *t) {
  const anl_sexpr *params_inner = type_params_inner(type_params_form);
  if (params_inner == NULL) return t;
  if (!is_list(inst_form) || inst_form->as.list.len < 2u) return t;
  const anl_sexpr *const *args =
      (const anl_sexpr *const *)(inst_form->as.list.items + 2);
  size_t arg_count = inst_form->as.list.len - 2u;
  return normalize_type_projection_anl(
      ctx, subst_type_expr(ctx, t, params_inner, args, arg_count), 0u);
}

static bool type_expr_mentions_params(const anl_sexpr *t,
                                      const anl_sexpr *params_inner) {
  if (params_inner == NULL || t == NULL) return false;
  if (is_atom(t)) return type_params_contains(params_inner, t);
  if (!is_list(t)) return false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (type_expr_mentions_params(t->as.list.items[i], params_inner)) {
      return true;
    }
  }
  return false;
}

static bool type_expr_mentions_param_named(const anl_sexpr *t,
                                           const anl_sexpr *name) {
  if (t == NULL) return false;
  if (is_atom(t)) return atoms_equal(t, name);
  if (!is_list(t)) return false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (type_expr_mentions_param_named(t->as.list.items[i], name)) {
      return true;
    }
  }
  return false;
}

static bool type_expr_is_generic_or_param(anl_ctx *ctx, const anl_sexpr *t,
                                          const anl_sexpr *params_inner) {
  if (t == NULL) return false;
  if (is_atom(t)) return type_params_contains(params_inner, t);
  if (!is_list(t) || t->as.list.len == 0) return false;
  if (!is_atom(t->as.list.items[0])) return false;
  const anl_sexpr *head = t->as.list.items[0];
  if (is_builtin_type_form_atom(head)) {
    if (atom_is(head, "ffi") || atom_is(head, "fn")) return false;
    for (size_t i = 1; i < t->as.list.len; ++i) {
      if (type_expr_is_generic_or_param(ctx, t->as.list.items[i],
                                        params_inner)) {
        return true;
      }
    }
    return false;
  }
  const anl_sexpr *decl = find_any_type_decl(ctx, head);
  if (decl != NULL && type_decl_arity(decl) > 0) return true;
  return false;
}

static bool type_contains_fn_expr(const anl_sexpr *t) {
  if (is_fn_type_form(t)) {
    return true;
  }
  if (!is_list(t)) {
    return false;
  }
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (type_contains_fn_expr(t->as.list.items[i])) {
      return true;
    }
  }
  return false;
}

static bool type_contains_closure_expr(const anl_sexpr *t) {
  if (type_is_closure_expr(t)) return true;
  if (is_list(t) && t->as.list.len >= 1u && is_atom(t->as.list.items[0]) &&
      atom_is(t->as.list.items[0], "capture-env")) {
    return true;
  }
  if (!is_list(t)) return false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (type_contains_closure_expr(t->as.list.items[i])) return true;
  }
  return false;
}

static bool reject_closure_trait_signature(anl_ctx *ctx,
                                           const anl_sexpr *params_form,
                                           const anl_sexpr *ret_form) {
  for (size_t i = 1; params_form != NULL && i < params_form->as.list.len;
       ++i) {
    const anl_sexpr *p = params_form->as.list.items[i];
    if (is_list(p) && p->as.list.len == 2u &&
        type_contains_closure_expr(p->as.list.items[1])) {
      return fail_code(ctx, p->as.list.items[1], ANL_DIAG_UNSUPPORTED, "TYPE",
                       "closure types are not allowed in trait signatures in "
                       "this version");
    }
  }
  if (ret_form != NULL && is_list(ret_form) && ret_form->as.list.len == 2u &&
      type_contains_closure_expr(ret_form->as.list.items[1])) {
    return fail_code(ctx, ret_form->as.list.items[1], ANL_DIAG_UNSUPPORTED,
                     "TYPE",
                     "closure types are not allowed in trait signatures in "
                     "this version");
  }
  return true;
}

static bool trait_super_clause_item_anl(const anl_sexpr *item);

static bool validate_type_decl(anl_ctx *ctx, const anl_sexpr *decl) {
  if (!is_form(decl, "type") || decl->as.list.len < 3 ||
      !is_atom(decl->as.list.items[1])) {
    return fail(ctx, decl, "invalid type declaration");
  }
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    if (trait_super_clause_item_anl(decl->as.list.items[i])) {
      return fail_code(ctx, decl->as.list.items[i], ANL_DIAG_TYPE_INVALID,
                       "TYPE",
                       "supertrait clause is only allowed in trait declarations");
    }
  }
  const anl_sexpr *kind = decl->as.list.items[1];
  const anl_sexpr *name = decl->as.list.items[2];
  if (!is_type_name_atom_anl(name)) {
    return fail(ctx, name, "invalid type name");
  }
  if (name_has_reserved_prefix(name)) {
    return fail_fmt(ctx, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                    "name %.*s uses reserved prefix %s",
                    (int)name->as.atom.len, name->as.atom.data,
                    reserved_prefix_name(name));
  }
  if (is_primitive_type_atom_anl(name) ||
      is_builtin_type_form_atom(name)) {
    return fail_fmt(ctx, name, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "type name %.*s is reserved",
                    (int)name->as.atom.len, name->as.atom.data);
  }
  if (is_list(ctx->module)) {
    for (size_t i = 2; i < ctx->module->as.list.len; ++i) {
      const anl_sexpr *other = ctx->module->as.list.items[i];
      if (other != decl && is_form(other, "type") &&
          other->as.list.len >= 3 && is_atom(other->as.list.items[2]) &&
          atoms_equal(other->as.list.items[2], name)) {
        return fail_fmt(ctx, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                        "duplicate type name %.*s",
                        (int)name->as.atom.len, name->as.atom.data);
      }
    }
  }

  const anl_sexpr *type_params_form = NULL;
  if (decl->as.list.len > 3 && is_form(decl->as.list.items[3], "type-params")) {
    type_params_form = decl->as.list.items[3];
  }
  const anl_sexpr *saved_params = ctx->cur_type_params;
  const anl_sexpr *params_inner = NULL;
  bool ok = true;

  if (atom_is(kind, "opaque")) {
    if (type_params_form != NULL) {
      fail_fmt(ctx, type_params_form, ANL_DIAG_TYPE_INVALID, "TYPE",
               "opaque type %.*s cannot have type parameters",
               (int)name->as.atom.len, name->as.atom.data);
      return false;
    }
    for (size_t i = 4; i < decl->as.list.len; ++i) {
      if (is_form(decl->as.list.items[i], "type-params")) {
        return fail(ctx, decl->as.list.items[i],
                    "type-params must appear after the type name");
      }
    }
    if (decl->as.list.len != 3) {
      return fail(ctx, decl, "opaque type takes only a name");
    }
    return true;
  }

  if (!atom_is(kind, "struct") && !atom_is(kind, "enum")) {
    return true;
  }

  anl_repr_kind repr = ANL_REPR_NONE;
  if (type_params_form != NULL) {
    params_inner = validate_type_params_form(ctx, type_params_form);
    if (params_inner == NULL) return false;
  } else if (!anl_layout_decl_repr(decl, &repr)) {
    return fail(ctx, decl,
                "invalid repr annotation (only structs may use (repr c) or "
                "(repr c packed))");
  }
  ctx->cur_type_params = params_inner;

  size_t start = type_params_form != NULL ? 4u : 3u;
  if (atom_is(kind, "struct")) {
    if (type_params_form != NULL) {
      if (decl->as.list.len > start &&
          is_form(decl->as.list.items[start], "repr")) {
        if (!anl_layout_parse_repr(decl->as.list.items[start], &repr)) {
          fail(ctx, decl->as.list.items[start],
               "invalid repr annotation (only structs may use (repr c) or "
               "(repr c packed))");
          ok = false;
        }
        start += 1u;
      }
      for (size_t i = start; ok && i < decl->as.list.len; ++i) {
        if (is_form(decl->as.list.items[i], "repr")) {
          fail(ctx, decl->as.list.items[i],
               "repr annotation must appear before struct fields");
          ok = false;
        }
      }
    }
    for (size_t i = start; ok && i < decl->as.list.len; ++i) {
      if (is_form(decl->as.list.items[i], "type-params")) {
        fail(ctx, decl->as.list.items[i],
             "type-params must appear after the type name");
        ok = false;
        break;
      }
      const anl_sexpr *field = decl->as.list.items[i];
      if (!is_form(field, "field")) continue;
      if (field->as.list.len != 3) {
        ok = fail(ctx, field, "field must be (field NAME TYPE)");
        break;
      }
      const anl_sexpr *ftype = field->as.list.items[2];
      if (!validate_type_expr(ctx, ftype)) {
        ok = false;
        break;
      }
      if (repr != ANL_REPR_NONE && params_inner == NULL) {
        if (!anl_layout_repr_field_valid(ctx->module, ftype)) {
          ok = fail(ctx, ftype, "invalid field type in repr(C) struct");
          break;
        }
      } else if (anl_layout_contains_rawptr_outside_unsafe_closure(
                     ctx->module, ftype)) {
        ok = fail(ctx, ftype,
                  "raw pointer types are not allowed in ordinary struct fields");
        break;
      }
    }
  } else {
    for (size_t i = start; ok && i < decl->as.list.len; ++i) {
      if (is_form(decl->as.list.items[i], "repr")) {
        ok = fail(ctx, decl->as.list.items[i],
                  "repr annotation is only allowed on struct types");
        break;
      }
      if (is_form(decl->as.list.items[i], "type-params")) {
        ok = fail(ctx, decl->as.list.items[i],
                  "type-params must appear after the type name");
        break;
      }
      const anl_sexpr *variant = decl->as.list.items[i];
      if (!is_form(variant, "variant")) continue;
      for (size_t j = 2; ok && j < variant->as.list.len; ++j) {
        const anl_sexpr *field = variant->as.list.items[j];
        if (!is_form(field, "field") || field->as.list.len != 3) continue;
        const anl_sexpr *ftype = field->as.list.items[2];
        if (!validate_type_expr(ctx, ftype)) {
          ok = false;
          break;
        }
        if (anl_layout_contains_rawptr_outside_unsafe_closure(ctx->module,
                                                             ftype)) {
          ok = fail(ctx, ftype,
                    "raw pointer types are not allowed in enum payloads");
          break;
        }
      }
    }
  }
  ctx->cur_type_params = saved_params;
  return ok;
}

static bool write_sexpr(anl_ctx *ctx, anl_buf *buf, const anl_sexpr *expr);

static const anl_sexpr *find_trait_decl_anl(anl_ctx *ctx,
                                            const anl_sexpr *name) {
  if (!is_list(ctx->module) || !is_atom(name)) return NULL;
  for (size_t i = 2; i < ctx->module->as.list.len; ++i) {
    const anl_sexpr *item = ctx->module->as.list.items[i];
    if (is_form(item, "trait") && item->as.list.len >= 3u &&
        atoms_equal(item->as.list.items[1], name)) {
      return item;
    }
  }
  return NULL;
}

static const anl_sexpr *trait_find_method_anl(const anl_sexpr *trait,
                                              const anl_sexpr *name) {
  if (!is_list(trait) || !is_atom(name)) return NULL;
  for (size_t i = 2; i < trait->as.list.len; ++i) {
    const anl_sexpr *fn = trait->as.list.items[i];
    if (is_form(fn, "fn") && fn->as.list.len >= 2u &&
        atoms_equal(fn->as.list.items[1], name)) {
      return fn;
    }
  }
  return NULL;
}

static const anl_sexpr *trait_find_assoc_decl_anl(const anl_sexpr *trait,
                                                   const anl_sexpr *name) {
  if (!is_list(trait) || !is_atom(name)) return NULL;
  for (size_t i = 2; i < trait->as.list.len; ++i) {
    const anl_sexpr *item = trait->as.list.items[i];
    if (is_form(item, "assoc") &&
        (item->as.list.len == 3u || item->as.list.len == 4u) &&
        is_atom(item->as.list.items[1]) &&
        atom_is(item->as.list.items[1], "type") &&
        is_atom(item->as.list.items[2]) &&
        atoms_equal(item->as.list.items[2], name)) {
      return item;
    }
  }
  return NULL;
}

static size_t trait_assoc_arity_anl(const anl_sexpr *decl) {
  if (!is_list(decl) || decl->as.list.len < 4u) return 0u;
  const anl_sexpr *form = decl->as.list.items[3];
  if (!is_form(form, "type-params") || form->as.list.len != 2u) return 0u;
  const anl_sexpr *inner = form->as.list.items[1];
  return is_list(inner) ? inner->as.list.len : 0u;
}

static bool trait_super_clause_item_anl(const anl_sexpr *item) {
  return is_form(item, "supertrait") || is_form(item, "supertraits");
}

static bool trait_supertrait_reaches_anl(anl_ctx *ctx,
                                         const anl_sexpr *current,
                                         const anl_sexpr *target,
                                         const anl_sexpr **visited,
                                         size_t *visited_count) {
  if (!is_atom(current) || !is_atom(target)) return false;
  if (atoms_equal(current, target)) return true;
  for (size_t i = 0; i < *visited_count; ++i) {
    if (atoms_equal(visited[i], current)) return false;
  }
  if (*visited_count >= 256u) return false;
  const anl_sexpr *trait = find_trait_decl_anl(ctx, current);
  if (trait == NULL) return false;
  visited[(*visited_count)++] = current;
  for (size_t i = 2; i < trait->as.list.len; ++i) {
    const anl_sexpr *item = trait->as.list.items[i];
    if (!trait_super_clause_item_anl(item)) continue;
    for (size_t j = 1; j < item->as.list.len; ++j) {
      const anl_sexpr *sup = item->as.list.items[j];
      if (!is_atom(sup)) continue;
      if (trait_supertrait_reaches_anl(ctx, sup, target, visited,
                                       visited_count)) {
        return true;
      }
    }
  }
  return false;
}

static bool trait_extends_or_equals_anl(anl_ctx *ctx, const anl_sexpr *from,
                                        const anl_sexpr *to) {
  if (!is_atom(from) || !is_atom(to)) return false;
  if (atoms_equal(from, to)) return true;
  const anl_sexpr *visited[256];
  size_t visited_count = 0;
  return trait_supertrait_reaches_anl(ctx, from, to, visited, &visited_count);
}

static const anl_sexpr *trait_find_assoc_const_decl_anl(const anl_sexpr *trait,
                                                        const anl_sexpr *name) {
  if (!is_list(trait) || !is_atom(name)) return NULL;
  for (size_t i = 2; i < trait->as.list.len; ++i) {
    const anl_sexpr *item = trait->as.list.items[i];
    if (is_form(item, "assoc") && item->as.list.len == 5u &&
        is_atom(item->as.list.items[1]) &&
        atom_is(item->as.list.items[1], "const") &&
        is_atom(item->as.list.items[2]) &&
        atoms_equal(item->as.list.items[2], name)) {
      return item;
    }
  }
  return NULL;
}

static bool assoc_const_type_desc_anl(anl_ctx *ctx, const anl_sexpr *t,
                                      anl_const_value *desc) {
  memset(desc, 0, sizeof(*desc));
  if (!is_atom(t)) {
    return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "associated constant type must be an integer scalar type");
  }
  if (is_128bit_int_type_atom_anl(t)) {
    return fail_code(ctx, t, ANL_DIAG_UNSUPPORTED, "TYPE",
                     "128-bit integer types (i128/u128) are not supported");
  }
  static const struct {
    const char *name;
    unsigned bits;
    bool is_signed;
  } table[] = {
      {"i8", 8, true},   {"i16", 16, true},  {"i32", 32, true},
      {"i64", 64, true}, {"u8", 8, false},   {"u16", 16, false},
      {"u32", 32, false}, {"u64", 64, false},
  };
  for (size_t i = 0; i < sizeof(table) / sizeof(table[0]); ++i) {
    if (atom_is(t, table[i].name)) {
      desc->kind = ANL_CONST_INT;
      desc->bits = table[i].bits;
      desc->is_signed = table[i].is_signed;
      return true;
    }
  }
  if (is_primitive_type_atom_anl(t) || is_builtin_type_form_atom(t)) {
    return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "associated constant type must be an integer scalar type");
  }
  if (is_type_name_atom_anl(t) && t->as.atom.len > 0u &&
      t->as.atom.data[0] >= 'A' && t->as.atom.data[0] <= 'Z') {
    return fail_fmt(ctx, t, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown type %.*s", (int)t->as.atom.len,
                    t->as.atom.data);
  }
  return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                   "associated constant type must be an integer scalar type");
}

static bool validate_assoc_const_decl_anl(anl_ctx *ctx, const anl_sexpr *item,
                                          const anl_sexpr **out_name,
                                          const anl_sexpr **out_type,
                                          const anl_sexpr **out_value) {
  if (!is_form(item, "assoc") || item->as.list.len != 5u ||
      !is_atom(item->as.list.items[1]) ||
      !atom_is(item->as.list.items[1], "const") ||
      !is_atom(item->as.list.items[2])) {
    return fail_code(ctx, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "associated const declaration must be "
                     "(assoc const NAME TYPE VALUE)");
  }
  const anl_sexpr *name = item->as.list.items[2];
  if (!is_type_name_atom_anl(name)) {
    return fail_code(ctx, name, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "invalid associated const name");
  }
  if (is_primitive_type_atom_anl(name)) {
    return fail_fmt(ctx, name, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "associated const name %.*s collides with a primitive type",
                    (int)name->as.atom.len, name->as.atom.data);
  }
  if (name_has_reserved_prefix(name)) {
    return fail_fmt(ctx, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                    "name %.*s uses reserved prefix %s",
                    (int)name->as.atom.len, name->as.atom.data,
                    reserved_prefix_name(name));
  }
  const anl_sexpr *type = item->as.list.items[3];
  const anl_sexpr *value = item->as.list.items[4];
  anl_const_value desc;
  if (!assoc_const_type_desc_anl(ctx, type, &desc)) return false;
  if (out_name != NULL) *out_name = name;
  if (out_type != NULL) *out_type = type;
  if (out_value != NULL) *out_value = value;
  return true;
}

static size_t trait_collect_assoc_anl(const anl_sexpr *trait,
                                      const anl_sexpr **out, size_t cap) {
  size_t count = 0;
  if (!is_list(trait)) return 0;
  for (size_t i = 2; i < trait->as.list.len; ++i) {
    const anl_sexpr *item = trait->as.list.items[i];
    if (is_form(item, "assoc") &&
        (item->as.list.len == 3u || item->as.list.len == 4u) &&
        is_atom(item->as.list.items[1]) &&
        atom_is(item->as.list.items[1], "type") &&
        is_atom(item->as.list.items[2])) {
      if (count < cap) out[count] = item->as.list.items[2];
      count += 1u;
    }
  }
  return count;
}

static const anl_sexpr *fn_find_field_anl(const anl_sexpr *fn,
                                          const char *name) {
  if (!is_list(fn)) return NULL;
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    if (is_form(fn->as.list.items[i], name)) {
      return fn->as.list.items[i];
    }
  }
  return NULL;
}

static const char *anl_type_text(anl_ctx *ctx, const anl_sexpr *t) {
  anl_buf buf;
  anl_buf_init(&buf);
  if (!write_sexpr(ctx, &buf, t)) {
    anl_buf_free(&buf);
    return NULL;
  }
  char *copy = (char *)anl_arena_alloc(ctx->arena, buf.len + 1u, 1);
  if (copy != NULL) {
    if (buf.len > 0u) memcpy(copy, buf.data, buf.len);
    copy[buf.len] = '\0';
  } else {
    ctx->oom = true;
    ctx->failed = true;
  }
  anl_buf_free(&buf);
  return copy;
}

static bool type_expr_mentions_self_anl(const anl_sexpr *t) {
  if (is_atom(t)) return atom_is(t, "Self");
  if (!is_list(t)) return false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (type_expr_mentions_self_anl(t->as.list.items[i])) return true;
  }
  return false;
}

static bool trait_object_problem_anl(anl_ctx *ctx, const anl_sexpr *trait,
                                     const anl_sexpr *trait_name,
                                     const anl_sexpr **visited,
                                     size_t *visited_count, char *msg,
                                     size_t cap) {
  if (!is_list(trait) || !is_atom(trait_name)) return true;
  for (size_t i = 0; i < *visited_count; ++i) {
    if (atoms_equal(visited[i], trait_name)) return true;
  }
  if (*visited_count >= 32u) return true;
  visited[(*visited_count)++] = trait_name;
  for (size_t i = 2; i < trait->as.list.len; ++i) {
    const anl_sexpr *item = trait->as.list.items[i];
    if (is_form(item, "type-params")) {
      snprintf(msg, cap, "trait %.*s is not object-safe: trait type parameters",
               (int)trait_name->as.atom.len, trait_name->as.atom.data);
      return false;
    }
    if (trait_super_clause_item_anl(item)) {
      for (size_t j = 1; j < item->as.list.len; ++j) {
        const anl_sexpr *sup = item->as.list.items[j];
        if (!is_atom(sup)) continue;
        const anl_sexpr *parent = find_trait_decl_anl(ctx, sup);
        if (parent == NULL) continue;
        char inner[512];
        inner[0] = '\0';
        if (!trait_object_problem_anl(ctx, parent, sup, visited,
                                      visited_count, inner, sizeof(inner))) {
          snprintf(msg, cap,
                   "trait %.*s is not object-safe: supertrait %.*s is not "
                   "object-safe",
                   (int)trait_name->as.atom.len, trait_name->as.atom.data,
                   (int)sup->as.atom.len, sup->as.atom.data);
          return false;
        }
      }
      continue;
    }
    if (is_form(item, "assoc") && item->as.list.len >= 3u &&
        is_atom(item->as.list.items[1]) && is_atom(item->as.list.items[2])) {
      if (atom_is(item->as.list.items[1], "type")) {
        snprintf(msg, cap,
                 "trait %.*s is not object-safe: associated type %.*s",
                 (int)trait_name->as.atom.len, trait_name->as.atom.data,
                 (int)item->as.list.items[2]->as.atom.len,
                 item->as.list.items[2]->as.atom.data);
        return false;
      }
      if (atom_is(item->as.list.items[1], "const")) {
        snprintf(msg, cap,
                 "trait %.*s is not object-safe: associated const %.*s",
                 (int)trait_name->as.atom.len, trait_name->as.atom.data,
                 (int)item->as.list.items[2]->as.atom.len,
                 item->as.list.items[2]->as.atom.data);
        return false;
      }
    }
    if (!is_form(item, "fn")) continue;
    const anl_sexpr *mname = item->as.list.len >= 2u
                                 ? item->as.list.items[1] : NULL;
    for (size_t j = 2; j < item->as.list.len; ++j) {
      const anl_sexpr *part = item->as.list.items[j];
      if (is_form(part, "type-params")) {
        snprintf(msg, cap,
                 "trait %.*s is not object-safe: generic method %.*s",
                 (int)trait_name->as.atom.len, trait_name->as.atom.data,
                 mname != NULL ? (int)mname->as.atom.len : 0,
                 mname != NULL ? mname->as.atom.data : "");
        return false;
      }
      if (is_form(part, "bounds") || is_form(part, "where")) {
        snprintf(msg, cap,
                 "trait %.*s is not object-safe: method %.*s has bounds",
                 (int)trait_name->as.atom.len, trait_name->as.atom.data,
                 mname != NULL ? (int)mname->as.atom.len : 0,
                 mname != NULL ? mname->as.atom.data : "");
        return false;
      }
    }
    const anl_sexpr *params = fn_find_field_anl(item, "params");
    if (params != NULL && is_list(params)) {
      for (size_t p = 1; p < params->as.list.len; ++p) {
        const anl_sexpr *param = params->as.list.items[p];
        if (!is_list(param) || param->as.list.len != 2u) continue;
        const anl_sexpr *pt = param->as.list.items[1];
        if (!type_expr_mentions_self_anl(pt)) continue;
        if (p == 1u) {
          if (is_list(pt) && pt->as.list.len == 3u &&
              is_atom(pt->as.list.items[0]) &&
              (atom_is(pt->as.list.items[0], "ref") ||
               atom_is(pt->as.list.items[0], "ref-mut")) &&
              is_atom(pt->as.list.items[2]) &&
              atom_is(pt->as.list.items[2], "Self")) {
            continue;
          }
          bool by_value =
              (is_atom(pt) && atom_is(pt, "Self")) ||
              (is_list(pt) && pt->as.list.len == 2u &&
               is_atom(pt->as.list.items[0]) &&
               atom_is(pt->as.list.items[0], "own") &&
               is_atom(pt->as.list.items[1]) &&
               atom_is(pt->as.list.items[1], "Self"));
          if (by_value) {
            snprintf(msg, cap,
                     "trait %.*s is not object-safe: method %.*s takes Self "
                     "by value",
                     (int)trait_name->as.atom.len, trait_name->as.atom.data,
                     mname != NULL ? (int)mname->as.atom.len : 0,
                     mname != NULL ? mname->as.atom.data : "");
            return false;
          }
        }
        snprintf(msg, cap,
                 "trait %.*s is not object-safe: method %.*s mentions Self "
                 "outside receiver",
                 (int)trait_name->as.atom.len, trait_name->as.atom.data,
                 mname != NULL ? (int)mname->as.atom.len : 0,
                 mname != NULL ? mname->as.atom.data : "");
        return false;
      }
    }
    const anl_sexpr *ret = fn_find_field_anl(item, "ret");
    if (ret != NULL && is_list(ret) && ret->as.list.len == 2u &&
        type_expr_mentions_self_anl(ret->as.list.items[1])) {
      const anl_sexpr *rt = ret->as.list.items[1];
      if (is_atom(rt) && atom_is(rt, "Self")) {
        snprintf(msg, cap,
                 "trait %.*s is not object-safe: method %.*s returns Self",
                 (int)trait_name->as.atom.len, trait_name->as.atom.data,
                 mname != NULL ? (int)mname->as.atom.len : 0,
                 mname != NULL ? mname->as.atom.data : "");
      } else {
        snprintf(msg, cap,
                 "trait %.*s is not object-safe: method %.*s mentions Self "
                 "outside receiver",
                 (int)trait_name->as.atom.len, trait_name->as.atom.data,
                 mname != NULL ? (int)mname->as.atom.len : 0,
                 mname != NULL ? mname->as.atom.data : "");
      }
      return false;
    }
  }
  return true;
}

static bool require_trait_object_safe_anl(anl_ctx *ctx,
                                          const anl_sexpr *trait_name,
                                          const anl_sexpr *trait,
                                          const anl_sexpr *at) {
  char msg[512];
  msg[0] = '\0';
  const anl_sexpr *visited[32];
  size_t visited_count = 0;
  if (trait_object_problem_anl(ctx, trait, trait_name, visited,
                               &visited_count, msg, sizeof(msg))) {
    return true;
  }
  return fail_fmt(ctx, at, ANL_DIAG_E_TRAIT_OBJECT, "TYPE", "%s", msg);
}

static bool expr_uses_trait_as_dyn_anl(const anl_sexpr *e,
                                       const anl_sexpr *trait_name) {
  if (!is_list(e) || e->as.list.len == 0) return false;
  const anl_sexpr *head = e->as.list.items[0];
  if (is_atom(head) && e->as.list.len >= 2u &&
      is_atom(e->as.list.items[1]) &&
      atoms_equal(e->as.list.items[1], trait_name)) {
    if (atom_is(head, "dyn") || atom_is(head, "dyn.make") ||
        atom_is(head, "call.dyn")) {
      return true;
    }
  }
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (expr_uses_trait_as_dyn_anl(e->as.list.items[i], trait_name)) {
      return true;
    }
  }
  return false;
}

static bool trait_used_as_dyn_anl(anl_ctx *ctx, const anl_sexpr *trait_name) {
  return ctx != NULL && ctx->module != NULL &&
         expr_uses_trait_as_dyn_anl(ctx->module, trait_name);
}

static bool trait_has_type_params_anl(const anl_sexpr *decl) {
  if (!is_list(decl)) return false;
  for (size_t i = 2; i < decl->as.list.len; ++i) {
    if (is_form(decl->as.list.items[i], "type-params")) return true;
  }
  return false;
}

static bool validate_effects_form_anl(anl_ctx *ctx, const anl_sexpr *form) {
  if (!is_form(form, "effects")) {
    return fail(ctx, form, "expected (effects ...) in function signature");
  }
  unsigned seen = 0;
  for (size_t i = 1; i < form->as.list.len; ++i) {
    const anl_sexpr *eff = form->as.list.items[i];
    unsigned bit = effect_atom_bit(eff);
    if (!is_atom(eff) || bit == 0) {
      return fail(ctx, eff, "unknown effect");
    }
    if ((seen & bit) != 0) {
      return fail(ctx, eff, "duplicate effect");
    }
    seen |= bit;
  }
  return true;
}

static bool validate_trait_method_anl(anl_ctx *ctx, const anl_sexpr *fn) {
  if (!is_form(fn, "fn") || fn->as.list.len < 5u ||
      !is_ident_atom(fn->as.list.items[1])) {
    return fail_code(ctx, fn, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "trait method must be (fn NAME (params ...) (ret T) (effects ...))");
  }
  if (ctx->cur_trait_name != NULL &&
      trait_used_as_dyn_anl(ctx, ctx->cur_trait_name)) {
    for (size_t i = 2; i < fn->as.list.len; ++i) {
      if (is_form(fn->as.list.items[i], "type-params")) {
        return true;
      }
    }
  }
  const anl_sexpr *mname = fn->as.list.items[1];
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *part = fn->as.list.items[i];
    if (is_form(part, "type-params")) {
      return fail_code(ctx, part, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "generic trait methods are not supported in this version");
    }
    if (is_form(part, "bounds") || is_form(part, "where")) {
      return fail_code(ctx, part, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "trait method bounds are not supported in this version");
    }
    if (trait_super_clause_item_anl(part)) {
      return fail_code(ctx, part, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "supertrait clause is only allowed in trait declarations");
    }
    if (is_form(part, "export")) {
      return fail_fmt(ctx, part, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "trait method %.*s cannot be exported with (export c)",
                      (int)mname->as.atom.len, mname->as.atom.data);
    }
  }
  const anl_sexpr *saved_tp = ctx->cur_type_params;
  const bool saved_self = ctx->allow_self_type;
  ctx->cur_type_params = NULL;
  ctx->allow_self_type = true;
  size_t pos = 2;
  const anl_sexpr *regions_form = NULL;
  const anl_sexpr *outlives_form = NULL;
  bool ok = false;
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "regions")) {
    regions_form = validate_regions_form(ctx, fn->as.list.items[pos]);
    if (regions_form == NULL) goto done;
    pos += 1;
  }
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "outlives")) {
    outlives_form = validate_outlives_form(ctx, fn->as.list.items[pos]);
    if (outlives_form == NULL) goto done;
    pos += 1;
  }
  if (pos + 3u > fn->as.list.len ||
      !is_form(fn->as.list.items[pos], "params") ||
      !is_form(fn->as.list.items[pos + 1u], "ret") ||
      fn->as.list.items[pos + 1u]->as.list.len != 2u ||
      !is_form(fn->as.list.items[pos + 2u], "effects")) {
    fail_code(ctx, fn, ANL_DIAG_TYPE_INVALID, "TYPE",
              "trait method signature must be regions/outlives/params/ret/effects");
    goto done;
  }
  const anl_sexpr *params_form = fn->as.list.items[pos];
  const anl_sexpr *ret_form = fn->as.list.items[pos + 1u];
  const anl_sexpr *effects_form = fn->as.list.items[pos + 2u];
  if (!validate_effects_form_anl(ctx, effects_form)) goto done;
  for (size_t i = 1; i < params_form->as.list.len; ++i) {
    const anl_sexpr *param = params_form->as.list.items[i];
    if (!is_list(param) || param->as.list.len != 2u ||
        !is_atom(param->as.list.items[0])) {
      fail(ctx, param, "parameter must be (NAME TYPE)");
      goto done;
    }
    if (!validate_type_expr(ctx, param->as.list.items[1])) goto done;
    if (!is_ident_atom(param->as.list.items[0])) {
      fail(ctx, param->as.list.items[0], "invalid parameter name");
      goto done;
    }
  }
  if (!validate_type_expr(ctx, ret_form->as.list.items[1])) goto done;
  if (!reject_closure_trait_signature(ctx, params_form, ret_form)) goto done;
  pos += 3u;
  bool is_unsafe = false;
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "safety")) {
    const anl_sexpr *safety = fn->as.list.items[pos];
    if (safety->as.list.len != 2u ||
        !is_atom(safety->as.list.items[1]) ||
        (!atom_is(safety->as.list.items[1], "safe") &&
         !atom_is(safety->as.list.items[1], "unsafe"))) {
      fail(ctx, safety, "safety annotation must be (safety safe|unsafe)");
      goto done;
    }
    is_unsafe = atom_is(safety->as.list.items[1], "unsafe");
    pos += 1u;
  }
  /* Optional default method body: statements follow the signature. */
  if (!is_unsafe) {
    for (size_t i = 1; i < params_form->as.list.len; ++i) {
      const anl_sexpr *ptype = params_form->as.list.items[i]->as.list.items[1];
      if (anl_layout_contains_rawptr_outside_unsafe_closure(ctx->module,
                                                             ptype)) {
        fail(ctx, ptype,
             "raw pointer types are not allowed in a safe function signature");
        goto done;
      }
    }
    if (anl_layout_contains_rawptr_outside_unsafe_closure(
            ctx->module, ret_form->as.list.items[1])) {
      fail(ctx, ret_form->as.list.items[1],
           "raw pointer types are not allowed in a safe function signature");
      goto done;
    }
  }
  (void)regions_form;
  (void)outlives_form;
  ok = true;
done:
  ctx->cur_type_params = saved_tp;
  ctx->allow_self_type = saved_self;
  return ok;
}


static bool validate_assoc_type_params_decl_anl(anl_ctx *ctx,
                                               const anl_sexpr *item) {
  const anl_sexpr *form = item->as.list.items[3];
  if (!is_form(form, "type-params") || form->as.list.len != 2u ||
      !is_list(form->as.list.items[1])) {
    return fail_code(ctx, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "associated type type-params must be "
                     "(type-params (T ...))");
  }
  const anl_sexpr *inner = form->as.list.items[1];
  if (inner->as.list.len == 0u) {
    return fail_code(ctx, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "associated type type-params must not be empty");
  }
  for (size_t i = 0; i < inner->as.list.len; ++i) {
    const anl_sexpr *param = inner->as.list.items[i];
    if (!is_atom(param)) {
      return fail_code(ctx, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "associated type type-params must be "
                       "(type-params (T ...))");
    }
    if (atom_is(param, "Self")) {
      return fail_code(ctx, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "associated type type parameter cannot be named Self");
    }
    if (!is_type_param_name_atom(param)) {
      return fail_code(ctx, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "invalid associated type type parameter name");
    }
    if (is_primitive_type_atom_anl(param)) {
      return fail_fmt(
          ctx, param, ANL_DIAG_TYPE_INVALID, "TYPE",
          "associated type type parameter %.*s collides with a primitive type",
          (int)param->as.atom.len, param->as.atom.data);
    }
    if (name_has_reserved_prefix(param)) {
      return fail_fmt(ctx, param, ANL_DIAG_DUPLICATE_NAME, "NAME",
                      "name %.*s uses reserved prefix %s",
                      (int)param->as.atom.len, param->as.atom.data,
                      reserved_prefix_name(param));
    }
    for (size_t j = 0; j < i; ++j) {
      if (atoms_equal(param, inner->as.list.items[j])) {
        return fail_fmt(ctx, param, ANL_DIAG_DUPLICATE_NAME, "NAME",
                        "duplicate associated type type parameter %.*s",
                        (int)param->as.atom.len, param->as.atom.data);
      }
    }
  }
  return true;
}

static bool validate_assoc_binding_gat_params_anl(
    anl_ctx *ctx, const anl_sexpr *item, const anl_sexpr *impl_params,
    const anl_sexpr *aname, size_t trait_arity,
    const anl_sexpr **out_inner) {
  const anl_sexpr *form = item->as.list.items[3];
  if (!is_form(form, "type-params") || form->as.list.len != 2u ||
      !is_list(form->as.list.items[1])) {
    return fail_code(ctx, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "impl associated type binding must be (assoc type NAME "
                     "(type-params (T ...)) TYPE)");
  }
  const anl_sexpr *inner = form->as.list.items[1];
  for (size_t i = 0; i < inner->as.list.len; ++i) {
    const anl_sexpr *param = inner->as.list.items[i];
    if (!is_atom(param)) {
      return fail_code(ctx, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "impl associated type binding must be (assoc type "
                       "NAME (type-params (T ...)) TYPE)");
    }
    if (atom_is(param, "Self")) {
      return fail_code(ctx, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "associated type type parameter cannot be named Self");
    }
    if (!is_type_param_name_atom(param)) {
      return fail_code(ctx, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "invalid associated type type parameter name");
    }
    if (is_primitive_type_atom_anl(param)) {
      return fail_fmt(
          ctx, param, ANL_DIAG_TYPE_INVALID, "TYPE",
          "associated type type parameter %.*s collides with a primitive type",
          (int)param->as.atom.len, param->as.atom.data);
    }
    if (name_has_reserved_prefix(param)) {
      return fail_fmt(ctx, param, ANL_DIAG_DUPLICATE_NAME, "NAME",
                      "name %.*s uses reserved prefix %s",
                      (int)param->as.atom.len, param->as.atom.data,
                      reserved_prefix_name(param));
    }
    for (size_t j = 0; j < i; ++j) {
      if (atoms_equal(param, inner->as.list.items[j])) {
        return fail_fmt(ctx, param, ANL_DIAG_DUPLICATE_NAME, "NAME",
                        "duplicate associated type type parameter %.*s",
                        (int)param->as.atom.len, param->as.atom.data);
      }
    }
    if (impl_params != NULL && type_params_contains(impl_params, param)) {
      return fail_fmt(
          ctx, param, ANL_DIAG_TYPE_INVALID, "TYPE",
          "impl associated type binding type parameter %.*s shadows impl "
          "type parameter",
          (int)param->as.atom.len, param->as.atom.data);
    }
  }
  if (inner->as.list.len != trait_arity) {
    return fail_fmt(
        ctx, item, ANL_DIAG_TYPE_INVALID, "TYPE",
        "impl associated type binding for %.*s must declare %zu type "
        "parameter%s",
        (int)aname->as.atom.len, aname->as.atom.data, trait_arity,
        trait_arity == 1u ? "" : "s");
  }
  *out_inner = inner;
  return true;
}

static bool validate_trait_decl_anl(anl_ctx *ctx, const anl_sexpr *decl) {
  if (!is_form(decl, "trait") || decl->as.list.len < 3u ||
      !is_type_name_atom_anl(decl->as.list.items[1])) {
    return fail_code(ctx, decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "trait must be (trait NAME (fn METHOD ...) ...)");
  }
  const anl_sexpr *name = decl->as.list.items[1];
  if (name_has_reserved_prefix(name)) {
    return fail_fmt(ctx, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                    "name %.*s uses reserved prefix %s",
                    (int)name->as.atom.len, name->as.atom.data,
                    reserved_prefix_name(name));
  }
  if (is_list(ctx->module)) {
    for (size_t i = 2; i < ctx->module->as.list.len; ++i) {
      const anl_sexpr *other = ctx->module->as.list.items[i];
      if (other != decl && is_form(other, "trait") &&
          other->as.list.len >= 3u && is_atom(other->as.list.items[1]) &&
          atoms_equal(other->as.list.items[1], name)) {
        return fail_fmt(ctx, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                        "duplicate trait %.*s",
                        (int)name->as.atom.len, name->as.atom.data);
      }
    }
  }
  if (trait_has_type_params_anl(decl) && trait_used_as_dyn_anl(ctx, name)) {
    if (ctx->trait_count >= 256u) {
      return fail(ctx, decl, "too many trait declarations");
    }
    ctx->traits[ctx->trait_count++] = decl;
    return true;
  }
  const anl_sexpr *assoc_names[64];
  size_t assoc_count = 0;
  const anl_sexpr *super_names[64];
  size_t super_count = 0;
  const anl_sexpr *assoc_const_names[64];
  size_t assoc_const_count = 0;
  for (size_t i = 2; i < decl->as.list.len; ++i) {
    const anl_sexpr *item = decl->as.list.items[i];
    if (is_form(item, "type-params")) {
      return fail_code(ctx, item, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "generic traits are not supported in this version");
    }
    if (is_form(item, "super")) {
      return fail_code(ctx, item, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "supertraits are not supported in this version");
    }
    if (trait_super_clause_item_anl(item)) {
      if (item->as.list.len < 2u) {
        return fail_code(ctx, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "supertrait clause must list trait names");
      }
      for (size_t j = 1; j < item->as.list.len; ++j) {
        const anl_sexpr *sup = item->as.list.items[j];
        if (!is_atom(sup) || !is_type_name_atom_anl(sup)) {
          return fail_code(ctx, sup, ANL_DIAG_TYPE_INVALID, "TYPE",
                           "supertrait clause must list trait names");
        }
        if (name_has_reserved_prefix(sup)) {
          return fail_fmt(ctx, sup, ANL_DIAG_DUPLICATE_NAME, "NAME",
                          "name %.*s uses reserved prefix %s",
                          (int)sup->as.atom.len, sup->as.atom.data,
                          reserved_prefix_name(sup));
        }
        if (find_trait_decl_anl(ctx, sup) == NULL) {
          return fail_fmt(ctx, sup, ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown trait %.*s",
                          (int)sup->as.atom.len, sup->as.atom.data);
        }
        for (size_t k = 0; k < super_count; ++k) {
          if (atoms_equal(super_names[k], sup)) {
            return fail_fmt(ctx, sup, ANL_DIAG_DUPLICATE_NAME, "NAME",
                            "duplicate supertrait %.*s",
                            (int)sup->as.atom.len, sup->as.atom.data);
          }
        }
        if (super_count >= 64u) {
          return fail(ctx, item, "too many supertraits");
        }
        super_names[super_count++] = sup;
      }
      continue;
    }
    if (is_form(item, "assoc")) {
      if (item->as.list.len < 2u || !is_atom(item->as.list.items[1])) {
        return fail_code(ctx, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "trait associated item must be (assoc type NAME)");
      }
      if (atom_is(item->as.list.items[1], "const")) {
        const anl_sexpr *cname = NULL;
        if (!validate_assoc_const_decl_anl(ctx, item, &cname, NULL, NULL)) {
          return false;
        }
        for (size_t j = 0; j < assoc_const_count; ++j) {
          if (atoms_equal(assoc_const_names[j], cname)) {
            return fail_fmt(ctx, cname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                            "duplicate associated const %.*s",
                            (int)cname->as.atom.len, cname->as.atom.data);
          }
        }
        for (size_t j = 0; j < assoc_count; ++j) {
          if (atoms_equal(assoc_names[j], cname)) {
            return fail_fmt(ctx, cname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                            "duplicate associated const %.*s",
                            (int)cname->as.atom.len, cname->as.atom.data);
          }
        }
        if (assoc_const_count >= 64u) {
          return fail(ctx, item, "too many associated const declarations");
        }
        assoc_const_names[assoc_const_count++] = cname;
        continue;
      }
      if (!atom_is(item->as.list.items[1], "type")) {
        return fail_code(ctx, item, ANL_DIAG_UNSUPPORTED, "TYPE",
                         "trait associated items are not supported in this version");
      }
      if (item->as.list.len > 4u || item->as.list.len < 3u ||
          !is_atom(item->as.list.items[2])) {
        return fail_code(
            ctx, item, ANL_DIAG_TYPE_INVALID, "TYPE",
            "associated type declaration must be (assoc type NAME) or "
            "(assoc type NAME (type-params (T ...)))");
      }
      const anl_sexpr *aname = item->as.list.items[2];
      if (!is_type_name_atom_anl(aname)) {
        return fail_code(ctx, aname, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "invalid associated type name");
      }
      if (is_primitive_type_atom_anl(aname)) {
        return fail_fmt(ctx, aname, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "associated type name %.*s collides with a primitive type",
                        (int)aname->as.atom.len, aname->as.atom.data);
      }
      if (name_has_reserved_prefix(aname)) {
        return fail_fmt(ctx, aname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                        "name %.*s uses reserved prefix %s",
                        (int)aname->as.atom.len, aname->as.atom.data,
                        reserved_prefix_name(aname));
      }
      for (size_t j = 0; j < assoc_count; ++j) {
        if (atoms_equal(assoc_names[j], aname)) {
          return fail_fmt(ctx, aname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                          "duplicate associated type %.*s",
                          (int)aname->as.atom.len, aname->as.atom.data);
        }
      }
      for (size_t j = 0; j < assoc_const_count; ++j) {
        if (atoms_equal(assoc_const_names[j], aname)) {
          return fail_fmt(ctx, aname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                          "duplicate associated type %.*s",
                          (int)aname->as.atom.len, aname->as.atom.data);
        }
      }
      if (item->as.list.len == 4u) {
        if (!validate_assoc_type_params_decl_anl(ctx, item)) return false;
      }
      if (assoc_count >= 64u) {
        return fail(ctx, item, "too many associated type declarations");
      }
      assoc_names[assoc_count++] = aname;
      continue;
    }
    if (!is_form(item, "fn")) {
      return fail_code(ctx, item, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "trait associated items are not supported in this version");
    }
  }
  for (size_t k = 0; k < super_count; ++k) {
    const anl_sexpr *visited[256];
    size_t visited_count = 0;
    if (trait_supertrait_reaches_anl(ctx, super_names[k], name, visited,
                                     &visited_count)) {
      return fail_fmt(ctx, decl, ANL_DIAG_E_TRAIT_BOUND, "TYPE",
                      "cyclic supertrait relationship involving trait %.*s",
                      (int)name->as.atom.len, name->as.atom.data);
    }
  }
  const anl_sexpr *saved_assoc[64];
  size_t saved_count = ctx->cur_trait_assoc_count;
  const anl_sexpr *saved_trait_name = ctx->cur_trait_name;
  if (saved_count > 64u) saved_count = 64u;
  for (size_t k = 0; k < saved_count; ++k) {
    saved_assoc[k] = ctx->cur_trait_assoc[k];
  }
  const anl_sexpr *saved_trait_decl = ctx->cur_trait_decl;
  ctx->cur_trait_assoc_count = assoc_count;
  for (size_t k = 0; k < assoc_count; ++k) {
    ctx->cur_trait_assoc[k] = assoc_names[k];
  }
  ctx->cur_trait_name = name;
  ctx->cur_trait_decl = decl;
  bool ok = true;
  for (size_t i = 2; i < decl->as.list.len && ok; ++i) {
    const anl_sexpr *method = decl->as.list.items[i];
    if (!is_form(method, "fn")) continue;
    const anl_sexpr *mname = method->as.list.len >= 2u
                                 ? method->as.list.items[1] : NULL;
    for (size_t j = 2; j < i; ++j) {
      const anl_sexpr *prev = decl->as.list.items[j];
      if (is_form(prev, "fn") && prev->as.list.len >= 2u &&
          atoms_equal(prev->as.list.items[1], mname)) {
        ok = fail_fmt(ctx, mname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                      "duplicate trait method %.*s",
                      (int)mname->as.atom.len, mname->as.atom.data);
        break;
      }
    }
    if (!ok) break;
    ok = validate_trait_method_anl(ctx, method);
  }
  ctx->cur_trait_assoc_count = saved_count;
  for (size_t k = 0; k < saved_count; ++k) {
    ctx->cur_trait_assoc[k] = saved_assoc[k];
  }
  ctx->cur_trait_name = saved_trait_name;
  ctx->cur_trait_decl = saved_trait_decl;
  if (!ok) return false;
  if (ctx->trait_count >= 256u) {
    return fail(ctx, decl, "too many trait declarations");
  }
  ctx->traits[ctx->trait_count++] = decl;
  return true;
}

static bool validate_impl_target_type_named_anl(anl_ctx *ctx, const anl_sexpr *t,
                                               const char *invalid_message,
                                               bool binding_form) {
  if (is_atom(t)) {
    if (is_128bit_int_type_atom_anl(t)) {
      return fail_code(ctx, t, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "128-bit integer types (i128/u128) are not supported");
    }
    if (is_primitive_type_atom_anl(t)) return true;
    if (ctx->cur_type_params != NULL &&
        type_params_contains(ctx->cur_type_params, t)) {
      return true;
    }
    if (ctx->cur_gat_type_params != NULL &&
        type_params_contains(ctx->cur_gat_type_params, t)) {
      return true;
    }
    if (atom_is(t, "Self") || !is_type_name_atom_anl(t)) {
      return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                       invalid_message);
    }
    const anl_sexpr *decl = find_any_type_decl(ctx, t);
    if (decl == NULL) {
      if (t->as.atom.data[0] >= 'A' && t->as.atom.data[0] <= 'Z') {
        return fail_fmt(ctx, t, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown type %.*s",
                        (int)t->as.atom.len, t->as.atom.data);
      }
      return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                       invalid_message);
    }
    const size_t arity = type_decl_arity(decl);
    if (arity > 0u) {
      return fail_fmt(ctx, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "type %.*s expects %zu type argument%s, got 0",
                      (int)t->as.atom.len, t->as.atom.data, arity,
                      arity == 1u ? "" : "s");
    }
    return true;
  }
  if (!is_list(t) || t->as.list.len < 2u || !is_atom(t->as.list.items[0])) {
    return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                     invalid_message);
  }
  const anl_sexpr *head = t->as.list.items[0];
  if ((ctx->cur_type_params != NULL &&
       type_params_contains(ctx->cur_type_params, head)) ||
      (ctx->cur_gat_type_params != NULL &&
       type_params_contains(ctx->cur_gat_type_params, head))) {
    return fail_fmt(ctx, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "type parameter %.*s cannot be applied to type arguments",
                    (int)head->as.atom.len, head->as.atom.data);
  }
  if (atom_is(head, "assoc-type")) {
    if (t->as.list.len < 4u || !is_atom(t->as.list.items[1]) ||
        !is_atom(t->as.list.items[2])) {
      return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "assoc-type must be (assoc-type TRAIT ITEM TYPE)");
    }
    const anl_sexpr *ptrait = find_trait_decl_anl(ctx, t->as.list.items[1]);
    if (ptrait == NULL) {
      return fail_fmt(ctx, t->as.list.items[1], ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown trait %.*s",
                      (int)t->as.list.items[1]->as.atom.len,
                      t->as.list.items[1]->as.atom.data);
    }
    const anl_sexpr *adecl =
        trait_find_assoc_decl_anl(ptrait, t->as.list.items[2]);
    if (adecl == NULL) {
      return fail_fmt(ctx, t->as.list.items[2], ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown associated type %.*s.%.*s",
                      (int)t->as.list.items[1]->as.atom.len,
                      t->as.list.items[1]->as.atom.data,
                      (int)t->as.list.items[2]->as.atom.len,
                      t->as.list.items[2]->as.atom.data);
    }
    const size_t arity = trait_assoc_arity_anl(adecl);
    const size_t got = t->as.list.len - 4u;
    if (arity == 0u) {
      if (t->as.list.len != 4u) {
        return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "assoc-type must be (assoc-type TRAIT ITEM TYPE)");
      }
    } else if (got != arity) {
      return fail_fmt(ctx, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "associated type %.*s.%.*s expects %zu type "
                      "argument%s, got %zu",
                      (int)t->as.list.items[1]->as.atom.len,
                      t->as.list.items[1]->as.atom.data,
                      (int)t->as.list.items[2]->as.atom.len,
                      t->as.list.items[2]->as.atom.data, arity,
                      arity == 1u ? "" : "s", got);
    }
    for (size_t i = 3u; i < t->as.list.len; ++i) {
      if (!validate_impl_target_type_named_anl(ctx, t->as.list.items[i],
                                               invalid_message, binding_form)) {
        return false;
      }
    }
    return true;
  }
  if (binding_form && is_atom(head) &&
      ((atom_is(head, "result") && t->as.list.len == 2u) ||
       (atom_is(head, "array") && t->as.list.len == 3u))) {
    const size_t inner_idx = atom_is(head, "array") ? 1u : 1u;
    if (!validate_impl_target_type_named_anl(ctx, t->as.list.items[inner_idx],
                                             invalid_message, true)) {
      return false;
    }
    if (atom_is(head, "array") && !is_atom(t->as.list.items[2])) {
      return fail(ctx, t->as.list.items[2],
                  "array length must be a positive integer");
    }
    return true;
  }
  if (is_builtin_type_form_atom(head) || atom_is(head, "inst") ||
      atom_is(head, "Self") || atom_is(head, "ffi")) {
    return fail_code(ctx, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                     invalid_message);
  }
  const anl_sexpr *decl = find_any_type_decl(ctx, head);
  if (decl == NULL) {
    return fail_fmt(ctx, head, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown type %.*s", (int)head->as.atom.len,
                    head->as.atom.data);
  }
  const size_t arity = type_decl_arity(decl);
  if (arity == 0u) {
    return fail_fmt(ctx, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "type %.*s is not generic",
                    (int)head->as.atom.len, head->as.atom.data);
  }
  if (t->as.list.len - 1u != arity) {
    return fail_fmt(ctx, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "type %.*s expects %zu type argument%s, got %zu",
                    (int)head->as.atom.len, head->as.atom.data, arity,
                    arity == 1u ? "" : "s", t->as.list.len - 1u);
  }
  for (size_t i = 1; i < t->as.list.len; ++i) {
    if (!validate_impl_target_type_named_anl(ctx, t->as.list.items[i],
                                             invalid_message, binding_form)) {
      return false;
    }
  }
  return true;
}


static bool validate_impl_target_type_anl(anl_ctx *ctx, const anl_sexpr *t) {
  return validate_impl_target_type_named_anl(
      ctx, t, "impl target type must be a concrete non-region type", false);
}

static bool validate_assoc_binding_type_anl(anl_ctx *ctx, const anl_sexpr *t) {
  return validate_impl_target_type_named_anl(
      ctx, t, "impl associated type binding must be a concrete non-region type",
      true);
}
static bool parse_impl_method_info(anl_ctx *ctx, const anl_sexpr *fn,
                                   const anl_sexpr *impl_type_params_form,
                                   const anl_sexpr *impl_bounds_form,
                                   anl_fn_info *info) {
  memset(info, 0, sizeof(*info));
  if (!is_form(fn, "fn") || fn->as.list.len < 5u ||
      !is_ident_atom(fn->as.list.items[1])) {
    return fail_code(ctx, fn, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "impl method must be (fn NAME ...)");
  }
  const anl_sexpr *fn_name = fn->as.list.items[1];
  if (name_has_reserved_prefix(fn_name)) {
    return fail_fmt(ctx, fn_name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                    "name %.*s uses reserved prefix %s",
                    (int)fn_name->as.atom.len, fn_name->as.atom.data,
                    reserved_prefix_name(fn_name));
  }
  size_t pos = 2;
  while (pos < fn->as.list.len &&
         (is_form(fn->as.list.items[pos], "private") ||
          is_form(fn->as.list.items[pos], "pub"))) {
    if (fn->as.list.items[pos]->as.list.len != 1u) {
      return fail(ctx, fn->as.list.items[pos],
                  "visibility annotation takes no arguments");
    }
    pos += 1u;
  }
  const anl_sexpr *inline_form = NULL;
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "inline")) {
    if (fn->as.list.items[pos]->as.list.len != 1u) {
      return fail(ctx, fn->as.list.items[pos],
                  "inline annotation takes no arguments");
    }
    inline_form = fn->as.list.items[pos];
    pos += 1u;
  }
  const anl_sexpr *doc_form = NULL;
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "doc")) {
    doc_form = fn->as.list.items[pos];
    pos += 1u;
  }
  for (size_t i = pos; i < fn->as.list.len; ++i) {
    const anl_sexpr *part = fn->as.list.items[i];
    if (is_form(part, "type-params")) {
      return fail_code(ctx, part, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "generic impl methods are not supported in this version");
    }
    if (is_form(part, "bounds") || is_form(part, "where")) {
      return fail_code(ctx, part, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "impl methods cannot declare trait bounds");
    }
    if (trait_super_clause_item_anl(part)) {
      return fail_code(ctx, part, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "supertrait clause is only allowed in trait declarations");
    }
    if (is_form(part, "export")) {
      return fail_fmt(ctx, part, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "impl method %.*s cannot be exported with (export c)",
                      (int)fn_name->as.atom.len, fn_name->as.atom.data);
    }
  }
  const anl_sexpr *saved_tp = ctx->cur_type_params;
  const bool saved_self = ctx->allow_self_type;
  ctx->cur_type_params = impl_type_params_form != NULL
      ? type_params_inner(impl_type_params_form) : NULL;
  ctx->allow_self_type = false;
  const anl_sexpr *regions_form = NULL;
  const anl_sexpr *outlives_form = NULL;
  bool ok = false;
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "regions")) {
    regions_form = validate_regions_form(ctx, fn->as.list.items[pos]);
    if (regions_form == NULL) goto done;
    pos += 1u;
  }
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "outlives")) {
    outlives_form = validate_outlives_form(ctx, fn->as.list.items[pos]);
    if (outlives_form == NULL) goto done;
    pos += 1u;
  }
  if (pos + 3u > fn->as.list.len ||
      !is_form(fn->as.list.items[pos], "params") ||
      !is_form(fn->as.list.items[pos + 1u], "ret") ||
      fn->as.list.items[pos + 1u]->as.list.len != 2u ||
      !is_form(fn->as.list.items[pos + 2u], "effects")) {
    fail_code(ctx, fn, ANL_DIAG_TYPE_INVALID, "TYPE",
              "impl method signature must be regions/outlives/params/ret/effects");
    goto done;
  }
  const anl_sexpr *params = fn->as.list.items[pos];
  const anl_sexpr *ret = fn->as.list.items[pos + 1u];
  const anl_sexpr *effects = fn->as.list.items[pos + 2u];
  if (!validate_effects_form_anl(ctx, effects)) goto done;
  for (size_t i = 1; i < params->as.list.len; ++i) {
    const anl_sexpr *param = params->as.list.items[i];
    if (!is_list(param) || param->as.list.len != 2u ||
        !is_atom(param->as.list.items[0])) {
      fail(ctx, param, "parameter must be (NAME TYPE)");
      goto done;
    }
    if (!is_ident_atom(param->as.list.items[0])) {
      fail(ctx, param->as.list.items[0], "invalid parameter name");
      goto done;
    }
    if (!validate_type_expr(ctx, param->as.list.items[1])) goto done;
  }
  if (!validate_type_expr(ctx, ret->as.list.items[1])) goto done;
  if (!reject_closure_trait_signature(ctx, params, ret)) goto done;
  size_t idx = pos + 3u;
  const anl_sexpr *safety_form = NULL;
  bool is_unsafe = false;
  if (idx < fn->as.list.len && is_form(fn->as.list.items[idx], "safety")) {
    safety_form = fn->as.list.items[idx];
    if (safety_form->as.list.len != 2u ||
        !is_atom(safety_form->as.list.items[1]) ||
        (!atom_is(safety_form->as.list.items[1], "safe") &&
         !atom_is(safety_form->as.list.items[1], "unsafe"))) {
      fail(ctx, safety_form, "safety annotation must be (safety safe|unsafe)");
      goto done;
    }
    is_unsafe = atom_is(safety_form->as.list.items[1], "unsafe");
    idx += 1u;
  }
  if (!is_unsafe) {
    for (size_t i = 1; i < params->as.list.len; ++i) {
      const anl_sexpr *ptype = params->as.list.items[i]->as.list.items[1];
      if (anl_layout_contains_rawptr_outside_unsafe_closure(ctx->module,
                                                             ptype)) {
        fail(ctx, ptype,
             "raw pointer types are not allowed in a safe function signature");
        goto done;
      }
    }
    if (anl_layout_contains_rawptr_outside_unsafe_closure(
            ctx->module, ret->as.list.items[1])) {
      fail(ctx, ret->as.list.items[1],
           "raw pointer types are not allowed in a safe function signature");
      goto done;
    }
  }
  info->decl = fn;
  info->name = fn_name;
  info->type_params = NULL;
  info->bounds_form = NULL;
  info->check_bounds_form = impl_bounds_form;
  info->impl_type_params_form = impl_type_params_form;
  info->regions_form = regions_form;
  info->outlives_form = outlives_form;
  info->params = params;
  info->ret_form = ret;
  info->effects = effects;
  info->doc_form = doc_form;
  info->export_form = NULL;
  info->inline_form = inline_form;
  info->safety_form = safety_form;
  info->is_unsafe_fn = is_unsafe;
  info->is_import = false;
  info->body_start = idx;
  ok = true;
done:
  ctx->cur_type_params = saved_tp;
  ctx->allow_self_type = saved_self;
  return ok;
}

static bool trait_method_has_body_anl(const anl_sexpr *method) {
  if (!is_form(method, "fn")) return false;
  for (size_t i = 2; i < method->as.list.len; ++i) {
    const anl_sexpr *part = method->as.list.items[i];
    if (is_form(part, "regions") || is_form(part, "outlives") ||
        is_form(part, "params") || is_form(part, "ret") ||
        is_form(part, "effects") || is_form(part, "safety")) {
      continue;
    }
    return true;
  }
  return false;
}

static bool validate_bounds_clause_anl(anl_ctx *ctx,
                                          const anl_sexpr *form);

static bool validate_impl_block_anl_inner(anl_ctx *ctx,
                                           const anl_sexpr *decl) {
  if (!is_form(decl, "impl") || decl->as.list.len < 3u) {
    return fail_code(ctx, decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "impl must be (impl TRAIT TYPE (fn METHOD ...) ...)");
  }
  for (size_t i = 1; i < decl->as.list.len; ++i) {
    if (trait_super_clause_item_anl(decl->as.list.items[i])) {
      return fail_code(ctx, decl->as.list.items[i], ANL_DIAG_TYPE_INVALID,
                       "TYPE",
                       "supertrait clause is only allowed in trait declarations");
    }
  }
  const anl_sexpr **items = (const anl_sexpr **)decl->as.list.items;
  const size_t len = decl->as.list.len;
  size_t pos = 1;
  const anl_sexpr *type_params_form = NULL;
  const anl_sexpr *params_inner = NULL;
  if (pos < len && is_form(items[pos], "type-params")) {
    type_params_form = items[pos];
    params_inner = validate_type_params_form(ctx, type_params_form);
    if (params_inner == NULL) return false;
    pos += 1u;
  }
  ctx->cur_type_params = params_inner;
  const anl_sexpr *bounds_form = NULL;
  if (pos < len && (is_form(items[pos], "bounds") ||
                    is_form(items[pos], "where"))) {
    bounds_form = items[pos];
    if (!validate_bounds_clause_anl(ctx, bounds_form)) return false;
    pos += 1u;
  }
  if (pos < len && (is_form(items[pos], "bounds") ||
                    is_form(items[pos], "where"))) {
    return fail_code(ctx, items[pos], ANL_DIAG_TYPE_INVALID, "TYPE",
                     "impl cannot declare both bounds and where or duplicate clauses");
  }
  if (bounds_form != NULL && type_params_form == NULL) {
    return fail_code(ctx, bounds_form, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "impl bounds require type-params");
  }
  if (pos + 2u > len || !is_type_name_atom_anl(items[pos])) {
    return fail_code(ctx, decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "impl must be (impl TRAIT TYPE (fn METHOD ...) ...)");
  }
  const anl_sexpr *trait_name = items[pos];
  const anl_sexpr *target = items[pos + 1u];
  const size_t method_start = pos + 2u;
  const anl_sexpr *trait = find_trait_decl_anl(ctx, trait_name);
  if (trait == NULL) {
    return fail_fmt(ctx, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown trait %.*s",
                    (int)trait_name->as.atom.len,
                    trait_name->as.atom.data);
  }
  if (!validate_impl_target_type_anl(ctx, target)) return false;
  if (params_inner != NULL) {
    for (size_t i = 0; i < params_inner->as.list.len; ++i) {
      const anl_sexpr *param = params_inner->as.list.items[i];
      if (!type_expr_mentions_param_named(target, param)) {
        return fail_fmt(ctx, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "impl type parameter %.*s is not used in target type",
                        (int)param->as.atom.len, param->as.atom.data);
      }
    }
  }
  const char *target_text = anl_type_text(ctx, target);
  if (target_text == NULL) return false;
  const char *trait_text = anl_type_text(ctx, trait_name);
  if (trait_text == NULL) return false;
  const anl_sexpr *bound_assoc[64];
  size_t bound_assoc_count = 0;
  const anl_sexpr *bound_assoc_const[64];
  size_t bound_assoc_const_count = 0;
  for (size_t i = method_start; i < len; ++i) {
    const anl_sexpr *item = items[i];
    if (!is_form(item, "assoc")) continue;
    if (item->as.list.len < 2u || !is_atom(item->as.list.items[1])) {
      return fail_code(ctx, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "impl associated item must be (assoc type NAME TYPE)");
    }
    if (atom_is(item->as.list.items[1], "const")) {
      if (item->as.list.len != 4u ||
          !is_atom(item->as.list.items[2])) {
        return fail_code(ctx, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "impl associated const binding must be "
                         "(assoc const NAME VALUE)");
      }
      const anl_sexpr *cname = item->as.list.items[2];
      if (!is_type_name_atom_anl(cname)) {
        return fail_code(ctx, cname, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "invalid associated const name");
      }
      for (size_t j = 0; j < bound_assoc_const_count; ++j) {
        if (atoms_equal(bound_assoc_const[j], cname)) {
          return fail_fmt(ctx, cname, ANL_DIAG_E_IMPL_CONFLICT, "TYPE",
                          "conflicting associated const %.*s in impl %s %s",
                          (int)cname->as.atom.len, cname->as.atom.data,
                          trait_text, target_text);
        }
      }
      if (trait_find_assoc_const_decl_anl(trait, cname) == NULL) {
        return fail_fmt(ctx, cname, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                        "impl %s %s has extra associated const %.*s",
                        trait_text, target_text,
                        (int)cname->as.atom.len, cname->as.atom.data);
      }
      if (bound_assoc_const_count >= 64u) {
        return fail(ctx, item, "too many associated const bindings");
      }
      bound_assoc_const[bound_assoc_const_count++] = cname;
      continue;
    }
    if (!atom_is(item->as.list.items[1], "type") ||
        item->as.list.len < 4u || item->as.list.len > 5u ||
        !is_atom(item->as.list.items[2])) {
      return fail_code(ctx, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "impl associated type binding must be (assoc type NAME TYPE)");
    }
    const anl_sexpr *aname = item->as.list.items[2];
    if (!is_type_name_atom_anl(aname)) {
      return fail_code(ctx, aname, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "invalid associated type name");
    }
    for (size_t j = 0; j < bound_assoc_count; ++j) {
      if (atoms_equal(bound_assoc[j], aname)) {
        return fail_fmt(ctx, aname, ANL_DIAG_E_IMPL_CONFLICT, "TYPE",
                        "conflicting associated type %.*s in impl %s %s",
                        (int)aname->as.atom.len, aname->as.atom.data,
                        trait_text, target_text);
      }
    }
    const anl_sexpr *trait_assoc = trait_find_assoc_decl_anl(trait, aname);
    if (trait_assoc == NULL) {
      return fail_fmt(ctx, aname, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                      "impl %s %s has extra associated type %.*s",
                      trait_text, target_text,
                      (int)aname->as.atom.len, aname->as.atom.data);
    }
    const size_t trait_arity = trait_assoc_arity_anl(trait_assoc);
    if (trait_arity == 0u) {
      if (item->as.list.len != 4u) {
        return fail_code(ctx, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "impl associated type binding must be (assoc type NAME TYPE)");
      }
      if (!validate_assoc_binding_type_anl(ctx, item->as.list.items[3])) {
        return false;
      }
    } else {
      if (item->as.list.len != 5u ||
          !is_form(item->as.list.items[3], "type-params")) {
        return fail_code(
            ctx, item, ANL_DIAG_TYPE_INVALID, "TYPE",
            "impl associated type binding must be (assoc type NAME "
            "(type-params (T ...)) TYPE)");
      }
      const anl_sexpr *gat_inner = NULL;
      if (!validate_assoc_binding_gat_params_anl(ctx, item, params_inner,
                                                 aname, trait_arity,
                                                 &gat_inner)) {
        return false;
      }
      const anl_sexpr *saved_gat = ctx->cur_gat_type_params;
      ctx->cur_gat_type_params = gat_inner;
      bool binding_ok =
          validate_assoc_binding_type_anl(ctx, item->as.list.items[4]);
      ctx->cur_gat_type_params = saved_gat;
      if (!binding_ok) return false;
    }
    if (bound_assoc_count >= 64u) {
      return fail(ctx, item, "too many associated type bindings");
    }
    bound_assoc[bound_assoc_count++] = aname;
  }
  for (size_t i = method_start; i < len; ++i) {
    const anl_sexpr *method = items[i];
    if (is_form(method, "assoc")) continue;
    if (!is_form(method, "fn") || method->as.list.len < 2u ||
        !is_ident_atom(method->as.list.items[1])) {
      return fail_code(ctx, method, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "impl method must be (fn NAME ...)");
    }
    const anl_sexpr *mname = method->as.list.items[1];
    for (size_t j = method_start; j < i; ++j) {
      const anl_sexpr *prev = items[j];
      if (is_form(prev, "fn") && prev->as.list.len >= 2u &&
          atoms_equal(prev->as.list.items[1], mname)) {
        return fail_fmt(ctx, mname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                        "duplicate impl method %.*s",
                        (int)mname->as.atom.len, mname->as.atom.data);
      }
    }
    anl_fn_info info;
    if (!parse_impl_method_info(ctx, method, type_params_form, bounds_form,
                                &info)) return false;
    if (trait_find_method_anl(trait, mname) == NULL) {
      return fail_fmt(ctx, mname, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                      "impl %s %s has extra method %.*s", trait_text,
                      target_text, (int)mname->as.atom.len,
                      mname->as.atom.data);
    }
  }
  for (size_t i = 2; i < trait->as.list.len; ++i) {
    const anl_sexpr *trait_item = trait->as.list.items[i];
    if (!is_form(trait_item, "assoc")) continue;
    if ((trait_item->as.list.len != 3u && trait_item->as.list.len != 4u) ||
        !is_atom(trait_item->as.list.items[1]) ||
        !atom_is(trait_item->as.list.items[1], "type") ||
        !is_atom(trait_item->as.list.items[2])) {
      continue;
    }
    const anl_sexpr *aname = trait_item->as.list.items[2];
    bool found = false;
    for (size_t j = 0; j < bound_assoc_count; ++j) {
      if (atoms_equal(bound_assoc[j], aname)) {
        found = true;
        break;
      }
    }
    if (!found) {
      return fail_fmt(ctx, decl, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                      "impl %s %s is missing associated type %.*s",
                      trait_text, target_text,
                      (int)aname->as.atom.len, aname->as.atom.data);
    }
  }
  for (size_t i = 2; i < trait->as.list.len; ++i) {
    const anl_sexpr *trait_item = trait->as.list.items[i];
    if (!is_form(trait_item, "assoc") || trait_item->as.list.len != 5u ||
        !is_atom(trait_item->as.list.items[1]) ||
        !atom_is(trait_item->as.list.items[1], "const") ||
        !is_atom(trait_item->as.list.items[2])) {
      continue;
    }
    const anl_sexpr *cname = trait_item->as.list.items[2];
    bool found = false;
    for (size_t j = 0; j < bound_assoc_const_count; ++j) {
      if (atoms_equal(bound_assoc_const[j], cname)) {
        found = true;
        break;
      }
    }
    if (!found) {
      return fail_fmt(ctx, decl, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                      "impl %s %s is missing associated const %.*s",
                      trait_text, target_text,
                      (int)cname->as.atom.len, cname->as.atom.data);
    }
  }
  for (size_t i = 2; i < trait->as.list.len; ++i) {
    const anl_sexpr *trait_method = trait->as.list.items[i];
    if (!is_form(trait_method, "fn") || trait_method->as.list.len < 2u) {
      continue;
    }
    const anl_sexpr *mname = trait_method->as.list.items[1];
    bool found = false;
    for (size_t j = method_start; j < len; ++j) {
      const anl_sexpr *method = items[j];
      if (is_form(method, "fn") && method->as.list.len >= 2u &&
          atoms_equal(method->as.list.items[1], mname)) {
        found = true;
        break;
      }
    }
    if (!found && trait_method_has_body_anl(trait_method)) {
      continue;
    }
    if (!found) {
      return fail_fmt(ctx, decl, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                      "impl %s %s is missing method %.*s", trait_text,
                      target_text, (int)mname->as.atom.len,
                      mname->as.atom.data);
    }
  }
  if (ctx->impl_count >= 256u) {
    return fail(ctx, decl, "too many impl declarations");
  }
  ctx->impls[ctx->impl_count++] = decl;
  return true;
}

static bool validate_impl_block_anl(anl_ctx *ctx, const anl_sexpr *decl) {
  const anl_sexpr *saved = ctx->cur_type_params;
  bool ok = validate_impl_block_anl_inner(ctx, decl);
  ctx->cur_type_params = saved;
  return ok;
}

static bool validate_bounds_clause_anl(anl_ctx *ctx, const anl_sexpr *form) {
  if (!is_form(form, "bounds") && !is_form(form, "where")) {
    return fail_code(ctx, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "bounds clause must be (bounds (TRAIT TYPE)...)");
  }
  if (form->as.list.len < 2u) {
    return fail_code(ctx, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "bounds clause must list (TRAIT TYPE) obligations");
  }
  for (size_t i = 1; i < form->as.list.len; ++i) {
    const anl_sexpr *ob = form->as.list.items[i];
    if (!is_list(ob) || ob->as.list.len != 2u ||
        !is_type_name_atom_anl(ob->as.list.items[0])) {
      return fail_code(ctx, ob, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "bounds obligation must be (TRAIT TYPE)");
    }
    if (find_trait_decl_anl(ctx, ob->as.list.items[0]) == NULL) {
      return fail_fmt(ctx, ob->as.list.items[0], ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown trait %.*s",
                      (int)ob->as.list.items[0]->as.atom.len,
                      ob->as.list.items[0]->as.atom.data);
    }
    if (!validate_type_expr(ctx, ob->as.list.items[1])) return false;
  }
  return true;
}

static bool emit_append(anl_ctx *ctx, anl_buf *buf, const char *text,
                        size_t length) {
  if (!anl_buf_append(buf, text, length)) {
    ctx->oom = true;
    ctx->failed = true;
    return false;
  }
  return true;
}

static bool emit_str(anl_ctx *ctx, anl_buf *buf, const char *text) {
  return emit_append(ctx, buf, text, strlen(text));
}

static bool emitf(anl_ctx *ctx, anl_buf *buf, const char *fmt, ...) {
  char tmp[1024];
  va_list args;
  va_start(args, fmt);
  int written = vsnprintf(tmp, sizeof(tmp), fmt, args);
  va_end(args);
  if (written < 0 || (size_t)written >= sizeof(tmp)) {
    ctx->oom = true;
    ctx->failed = true;
    return false;
  }
  return emit_append(ctx, buf, tmp, (size_t)written);
}

static bool write_sexpr(anl_ctx *ctx, anl_buf *buf, const anl_sexpr *expr) {
  if (is_atom(expr)) {
    return emit_append(ctx, buf, expr->as.atom.data, expr->as.atom.len);
  }
  if (expr->kind == ANL_SEXPR_STRING) {
    if (!emit_append(ctx, buf, "\"", 1)) {
      return false;
    }
    for (size_t i = 0; i < expr->as.string.len; ++i) {
      unsigned char c = (unsigned char)expr->as.string.data[i];
      if (c == '"' || c == '\\') {
        if (!emit_append(ctx, buf, "\\", 1) ||
            !emit_append(ctx, buf, (const char *)&c, 1)) {
          return false;
        }
      } else if (c == '\n') {
        if (!emit_append(ctx, buf, "\\n", 2)) {
          return false;
        }
      } else if (c == '\r') {
        if (!emit_append(ctx, buf, "\\r", 2)) {
          return false;
        }
      } else if (c == '\t') {
        if (!emit_append(ctx, buf, "\\t", 2)) {
          return false;
        }
      } else if (c < 0x20u) {
        static const char hex[] = "0123456789abcdef";
        char esc[6] = {'\\', 'u', '{', hex[(c >> 4) & 15u], hex[c & 15u], '}'};
        if (!emit_append(ctx, buf, esc, 6)) {
          return false;
        }
      } else {
        if (!emit_append(ctx, buf, (const char *)&c, 1)) {
          return false;
        }
      }
    }
    return emit_append(ctx, buf, "\"", 1);
  }
  if (!is_list(expr)) {
    return fail(ctx, expr, "unexpected expression kind");
  }
  if (is_fn_type_form(expr) &&
      (expr->as.list.len == 4 || expr->as.list.len == 5) &&
      is_form(expr->as.list.items[1], "params") &&
      is_form(expr->as.list.items[2], "ret") &&
      is_form(expr->as.list.items[3], "effects")) {
    if (!emit_append(ctx, buf, "(fn ", 4) ||
        !write_sexpr(ctx, buf, expr->as.list.items[1]) ||
        !emit_append(ctx, buf, " ", 1) ||
        !write_sexpr(ctx, buf, expr->as.list.items[2]) ||
        !emit_append(ctx, buf, " (effects", 9)) {
      return false;
    }
    static const char *const order[] = {"io", "alloc", "abort", "task"};
    static const unsigned bits[] = {1u << 0, 1u << 1, 1u << 2, 1u << 3};
    const unsigned mask = effects_mask_expr(expr->as.list.items[3]);
    for (size_t i = 0; i < 4; ++i) {
      if ((mask & bits[i]) == 0) {
        continue;
      }
      if (!emit_append(ctx, buf, " ", 1) ||
          !emit_str(ctx, buf, order[i])) {
        return false;
      }
    }
    if (!emit_append(ctx, buf, ")", 1)) return false;
    if (expr->as.list.len == 5 &&
        !emit_append(ctx, buf, " ", 1)) {
      return false;
    }
    if (expr->as.list.len == 5 &&
        !write_sexpr(ctx, buf, expr->as.list.items[4])) {
      return false;
    }
    return emit_append(ctx, buf, ")", 1);
  }
  if (!emit_append(ctx, buf, "(", 1)) {
    return false;
  }
  for (size_t i = 0; i < expr->as.list.len; ++i) {
    if (i > 0 && !emit_append(ctx, buf, " ", 1)) {
      return false;
    }
    if (!write_sexpr(ctx, buf, expr->as.list.items[i])) {
      return false;
    }
  }
  return emit_append(ctx, buf, ")", 1);
}

/* Write a type expression in Core syntax, mapping .anl raw pointer types to
 * Core (ptr T)/(ptr-mut T). Also recurses into (field NAME TYPE) forms. */
static bool write_core_type(anl_ctx *ctx, anl_buf *buf, const anl_sexpr *e) {
  if (!is_list(e)) {
    return write_sexpr(ctx, buf, e);
  }
  if (is_fn_type_form(e)) {
    return write_sexpr(ctx, buf, e);
  }
  if (e->as.list.len == 2 && is_atom(e->as.list.items[0]) &&
      (atom_is(e->as.list.items[0], "rawptr") ||
       atom_is(e->as.list.items[0], "rawptr-mut"))) {
    const char *mapped =
        atom_is(e->as.list.items[0], "rawptr") ? "ptr" : "ptr-mut";
    return emit_append(ctx, buf, "(", 1) && emit_str(ctx, buf, mapped) &&
           emit_append(ctx, buf, " ", 1) &&
           write_core_type(ctx, buf, e->as.list.items[1]) &&
           emit_append(ctx, buf, ")", 1);
  }
  if (!emit_append(ctx, buf, "(", 1)) {
    return false;
  }
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (i > 0 && !emit_append(ctx, buf, " ", 1)) {
      return false;
    }
    if (!write_core_type(ctx, buf, e->as.list.items[i])) {
      return false;
    }
  }
  return emit_append(ctx, buf, ")", 1);
}

static bool type_names_known(anl_ctx *ctx, const anl_sexpr *t) {
  if (is_atom(t)) {
    return anl_layout_atom_is_known_type(ctx->module, t);
  }
  if (!is_list(t) || t->as.list.len == 0 || !is_atom(t->as.list.items[0])) {
    return true;
  }
  const anl_sexpr *head = t->as.list.items[0];
  if ((atom_is(head, "rawptr") || atom_is(head, "rawptr-mut") ||
       atom_is(head, "ptr") || atom_is(head, "ptr-mut")) &&
      t->as.list.len == 2) {
    return type_names_known(ctx, t->as.list.items[1]);
  }
  if (atom_is(head, "array") && t->as.list.len == 3) {
    return type_names_known(ctx, t->as.list.items[1]);
  }
  return true;
}

static bool closure_types_equal(const anl_sexpr *a, const anl_sexpr *b);

static bool sexpr_equal(const anl_sexpr *a, const anl_sexpr *b) {
  if (a->kind != b->kind) {
    return false;
  }
  if (is_atom(a)) {
    return atoms_equal(a, b);
  }
  if (a->kind == ANL_SEXPR_STRING) {
    return a->as.string.len == b->as.string.len &&
           memcmp(a->as.string.data, b->as.string.data,
                  a->as.string.len) == 0;
  }
  if (is_fn_type_form(a) && is_fn_type_form(b) &&
      (a->as.list.len == 4 || a->as.list.len == 5) &&
      (b->as.list.len == 4 || b->as.list.len == 5)) {
    return sexpr_equal(a->as.list.items[1], b->as.list.items[1]) &&
           sexpr_equal(a->as.list.items[2], b->as.list.items[2]) &&
           effects_mask_expr(a->as.list.items[3]) ==
               effects_mask_expr(b->as.list.items[3]);
  }
  if (type_is_closure_expr(a) && type_is_closure_expr(b)) {
    return closure_types_equal(a, b);
  }
  if (a->as.list.len != b->as.list.len) {
    return false;
  }
  for (size_t i = 0; i < a->as.list.len; ++i) {
    if (!sexpr_equal(a->as.list.items[i], b->as.list.items[i])) {
      return false;
    }
  }
  return true;
}

static bool closure_types_equal(const anl_sexpr *a, const anl_sexpr *b) {
  const anl_sexpr *parts_a[8];
  const anl_sexpr *parts_b[8];
  size_t count_a = 0u;
  size_t count_b = 0u;
  const anl_sexpr *regions_a = NULL;
  const anl_sexpr *regions_b = NULL;
  for (size_t i = 1; i < a->as.list.len && count_a < 8u; ++i) {
    const anl_sexpr *it = a->as.list.items[i];
    if (is_form(it, "regions")) {
      if (regions_a != NULL) return false;
      regions_a = it;
    } else {
      parts_a[count_a++] = it;
    }
  }
  for (size_t i = 1; i < b->as.list.len && count_b < 8u; ++i) {
    const anl_sexpr *it = b->as.list.items[i];
    if (is_form(it, "regions")) {
      if (regions_b != NULL) return false;
      regions_b = it;
    } else {
      parts_b[count_b++] = it;
    }
  }
  const size_t rcount_a = regions_a != NULL ? regions_a->as.list.len - 1u : 0u;
  const size_t rcount_b = regions_b != NULL ? regions_b->as.list.len - 1u : 0u;
  if (rcount_a != rcount_b) return false;
  if (count_a != count_b) return false;
  for (size_t i = 0; i < count_a; ++i) {
    const anl_sexpr *ai = parts_a[i];
    const anl_sexpr *bi = parts_b[i];
    if (is_form(ai, "effects") && is_form(bi, "effects")) {
      if (effects_mask_expr(ai) != effects_mask_expr(bi)) return false;
      continue;
    }
    if (is_form(ai, "captures") && is_form(bi, "captures")) {
      if (ai->as.list.len != bi->as.list.len) return false;
      for (size_t j = 1; j < ai->as.list.len; ++j) {
        const anl_sexpr *ca = ai->as.list.items[j];
        const anl_sexpr *cb = bi->as.list.items[j];
        if (!is_list(ca) || !is_list(cb) || ca->as.list.len != cb->as.list.len ||
            ca->as.list.len < 2u || !is_atom(ca->as.list.items[0]) ||
            !is_atom(cb->as.list.items[0]) ||
            !atoms_equal(ca->as.list.items[0], cb->as.list.items[0])) {
          return false;
        }
        const bool borrow = atom_is(ca->as.list.items[0], "borrow") ||
                            atom_is(ca->as.list.items[0], "borrow-mut");
        if (borrow) {
          if (ca->as.list.len != 3u || cb->as.list.len != 3u) return false;
          const anl_sexpr *ra = ca->as.list.items[1];
          const anl_sexpr *rb = cb->as.list.items[1];
          size_t ia = (size_t)-1;
          size_t ib = (size_t)-1;
          for (size_t k = 0; k < rcount_a; ++k) {
            if (atoms_equal(ra, regions_a->as.list.items[k + 1u])) ia = k;
            if (atoms_equal(rb, regions_b->as.list.items[k + 1u])) ib = k;
          }
          if (ia != (size_t)-1 || ib != (size_t)-1) {
            if (ia == (size_t)-1 || ib == (size_t)-1 || ia != ib) return false;
          } else if (!atoms_equal(ra, rb)) {
            return false;
          }
          if (!sexpr_equal(ca->as.list.items[2], cb->as.list.items[2])) {
            return false;
          }
        } else {
          if (!sexpr_equal(ca->as.list.items[1], cb->as.list.items[1])) {
            return false;
          }
        }
      }
      continue;
    }
    if (!sexpr_equal(ai, bi)) return false;
  }
  return true;
}

static bool type_is_copy_expr(const anl_sexpr *t) {
  if (is_atom(t)) {
    if (atom_is(t, "unit") || atom_is(t, "bool") || atom_is(t, "string") ||
        atom_is(t, "u8x16") || atom_is(t, "u8x32")) {
      return true;
    }
    if (t->as.atom.len >= 2 &&
        (t->as.atom.data[0] == 'i' || t->as.atom.data[0] == 'u' ||
         t->as.atom.data[0] == 'f')) {
      for (size_t i = 1; i < t->as.atom.len; ++i) {
        if (t->as.atom.data[i] < '0' || t->as.atom.data[i] > '9') {
          return false;
        }
      }
      return true;
    }
    return false;
  }
  if (is_fn_type_form(t)) {
    if (t->as.list.len == 5 && is_form(t->as.list.items[4], "method") &&
        t->as.list.items[4]->as.list.len >= 2u &&
        atom_is(t->as.list.items[4]->as.list.items[1], "linear")) {
      return false;
    }
    return true;
  }
  if (is_list(t) && t->as.list.len >= 1 &&
      (atom_is(t->as.list.items[0], "ref") ||
       atom_is(t->as.list.items[0], "slice") ||
       atom_is(t->as.list.items[0], "ptr") ||
       atom_is(t->as.list.items[0], "ptr-mut") ||
       atom_is(t->as.list.items[0], "rawptr") ||
       atom_is(t->as.list.items[0], "rawptr-mut"))) {
    return true;
  }
  return false;
}

static bool type_is_int_expr(const anl_sexpr *t) {
  if (!is_atom(t) || t->as.atom.len < 2) {
    return false;
  }
  char c = t->as.atom.data[0];
  if (c != 'i' && c != 'u') {
    return false;
  }
  for (size_t i = 1; i < t->as.atom.len; ++i) {
    if (t->as.atom.data[i] < '0' || t->as.atom.data[i] > '9') {
      return false;
    }
  }
  return true;
}
static bool type_is_int_or_param(anl_fn_gen *g, const anl_sexpr *t) {
  if (type_is_int_expr(t)) return true;
  if (g != NULL && g->ctx->allow_self_type && atom_is(t, "Self")) return true;
  return g != NULL &&
         type_expr_mentions_params(t, g->ctx->cur_type_params);
}

static bool type_is_u32_slice(const anl_sexpr *t, bool require_mut) {
  if (!is_list(t) || t->as.list.len != 3) return false;
  const anl_sexpr *h = t->as.list.items[0];
  bool ok = require_mut ? atom_is(h, "slice-mut")
                        : (atom_is(h, "slice") || atom_is(h, "slice-mut"));
  return ok && atom_is(t->as.list.items[2], "u32");
}
static bool type_is_bool_expr(const anl_sexpr *t) { return atom_is(t, "bool"); }
static bool type_is_unit_expr(const anl_sexpr *t) { return atom_is(t, "unit"); }

static bool type_is_rawptr_expr(const anl_sexpr *t, bool *is_mut,
                                const anl_sexpr **target) {
  if (!is_list(t) || t->as.list.len != 2 || !is_atom(t->as.list.items[0])) {
    return false;
  }
  const anl_sexpr *head = t->as.list.items[0];
  bool mut = false;
  if (atom_is(head, "rawptr") || atom_is(head, "ptr")) {
    mut = false;
  } else if (atom_is(head, "rawptr-mut") || atom_is(head, "ptr-mut")) {
    mut = true;
  } else {
    return false;
  }
  if (is_mut != NULL) {
    *is_mut = mut;
  }
  if (target != NULL) {
    *target = t->as.list.items[1];
  }
  return true;
}

/* One-way weakening: (rawptr-mut T) is assignable to (rawptr T). */
static bool type_assignable_expr(const anl_sexpr *actual,
                                 const anl_sexpr *expected) {
  if (sexpr_equal(actual, expected)) {
    return true;
  }
  bool actual_mut = false;
  bool expected_mut = false;
  const anl_sexpr *actual_target = NULL;
  const anl_sexpr *expected_target = NULL;
  if (type_is_rawptr_expr(actual, &actual_mut, &actual_target) &&
      type_is_rawptr_expr(expected, &expected_mut, &expected_target)) {
    if (actual_mut && !expected_mut &&
        sexpr_equal(actual_target, expected_target)) {
      return true;
    }
  }
  return false;
}

static bool rawptr_types_comparable(const anl_sexpr *a, const anl_sexpr *b) {
  bool a_mut = false;
  bool b_mut = false;
  const anl_sexpr *a_target = NULL;
  const anl_sexpr *b_target = NULL;
  if (!type_is_rawptr_expr(a, &a_mut, &a_target) ||
      !type_is_rawptr_expr(b, &b_mut, &b_target)) {
    return false;
  }
  (void)a_mut;
  (void)b_mut;
  return sexpr_equal(a_target, b_target);
}

static bool type_involves_rawptr(anl_ctx *ctx, const anl_sexpr *t) {
  return t != NULL && anl_layout_contains_rawptr(ctx->module, t);
}

static bool type_is_pointer_aggregate_expr(anl_ctx *ctx, const anl_sexpr *t) {
  if (t == NULL) {
    return false;
  }
  bool mut = false;
  if (type_is_rawptr_expr(t, &mut, NULL)) {
    return false;
  }
  if (is_atom(t) && atom_is(t, "own")) {
    return false;
  }
  return anl_layout_contains_rawptr(ctx->module, t);
}

static const anl_sexpr *find_enum_decl(anl_ctx *ctx, const anl_sexpr *name) {
  if (!is_list(ctx->module)) return NULL;
  for (size_t i = 2; i < ctx->module->as.list.len; ++i) {
    const anl_sexpr *item = ctx->module->as.list.items[i];
    if (is_form(item, "type") && item->as.list.len >= 3 &&
        atom_is(item->as.list.items[1], "enum") &&
        atoms_equal(item->as.list.items[2], name)) return item;
  }
  return NULL;
}
static bool find_enum_variant(const anl_sexpr *decl, const anl_sexpr *name,
                              size_t *idx, const anl_sexpr **out) {
  size_t k = 0;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *v = decl->as.list.items[i];
    if (!is_form(v, "variant") || v->as.list.len < 2 || !is_atom(v->as.list.items[1])) continue;
    if (atoms_equal(v->as.list.items[1], name)) { *idx = k; *out = v; return true; }
    k += 1;
  }
  return false;
}

static const anl_sexpr *find_type_decl(anl_ctx *ctx, const anl_sexpr *name) {
  if (!is_list(ctx->module)) {
    return NULL;
  }
  for (size_t i = 2; i < ctx->module->as.list.len; ++i) {
    const anl_sexpr *item = ctx->module->as.list.items[i];
    if (is_form(item, "type") && item->as.list.len >= 3 &&
        atom_is(item->as.list.items[1], "struct") &&
        atoms_equal(item->as.list.items[2], name)) {
      return item;
    }
  }
  return NULL;
}

static bool find_type_field(const anl_sexpr *decl, const anl_sexpr *name,
                            const anl_sexpr **out_type, size_t *out_index) {
  size_t idx = 0;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (!is_form(field, "field")) {
      continue;
    }
    if (atoms_equal(field->as.list.items[1], name)) {
      *out_type = field->as.list.items[2];
      *out_index = idx;
      return true;
    }
    idx += 1;
  }
  return false;
}

static const anl_sexpr *type_first_borrow_closure_region(anl_ctx *ctx,
                                                         const anl_sexpr *t,
                                                         int depth) {
  if (t == NULL || depth > 8) return NULL;
  if (is_atom(t)) {
    const anl_sexpr *decl = find_any_type_decl(ctx, t);
    if (decl == NULL || decl->as.list.len < 3u) return NULL;
    if (atom_is(decl->as.list.items[1], "enum")) {
      for (size_t i = 3u; i < decl->as.list.len; ++i) {
        const anl_sexpr *variant = decl->as.list.items[i];
        if (!is_form(variant, "variant")) continue;
        for (size_t j = 2u; j < variant->as.list.len; ++j) {
          const anl_sexpr *field = variant->as.list.items[j];
          if (!is_form(field, "field") || field->as.list.len != 3u) continue;
          const anl_sexpr *r = type_first_borrow_closure_region(
              ctx, field->as.list.items[2], depth + 1);
          if (r != NULL) return r;
        }
      }
      return NULL;
    }
    for (size_t i = 3; i < decl->as.list.len; ++i) {
      const anl_sexpr *field = decl->as.list.items[i];
      if (!is_form(field, "field") || field->as.list.len != 3u) continue;
      const anl_sexpr *r = type_first_borrow_closure_region(
          ctx, field->as.list.items[2], depth + 1);
      if (r != NULL) return r;
    }
    return NULL;
  }
  if (!is_list(t) || t->as.list.len == 0u || !is_atom(t->as.list.items[0])) {
    return NULL;
  }
  if (atom_is(t->as.list.items[0], "closure")) {
    for (size_t i = 1; i < t->as.list.len; ++i) {
      const anl_sexpr *part = t->as.list.items[i];
      if (!is_form(part, "captures")) continue;
      for (size_t j = 1; j < part->as.list.len; ++j) {
        const anl_sexpr *cap = part->as.list.items[j];
        if (is_form(cap, "borrow") && cap->as.list.len == 3u) {
          return cap->as.list.items[1];
        }
        if (is_form(cap, "borrow-mut") && cap->as.list.len == 3u) {
          return cap->as.list.items[1];
        }
        if (is_list(cap) && cap->as.list.len >= 2u) {
          const anl_sexpr *cap_type =
              cap->as.list.items[cap->as.list.len - 1u];
          const anl_sexpr *r = type_first_borrow_closure_region(
              ctx, cap_type, depth + 1);
          if (r != NULL) return r;
        }
      }
    }
    return NULL;
  }
  for (size_t i = 0; i < t->as.list.len; ++i) {
    const anl_sexpr *r =
        type_first_borrow_closure_region(ctx, t->as.list.items[i], depth + 1);
    if (r != NULL) return r;
  }
  return NULL;
}

static bool type_contains_borrow_mut_closure(anl_ctx *ctx,
                                             const anl_sexpr *t,
                                             int depth) {
  if (ctx == NULL || t == NULL || depth > 8) return false;
  if (is_atom(t)) {
    const anl_sexpr *decl = find_any_type_decl(ctx, t);
    if (decl == NULL || decl->as.list.len < 3u) return false;
    for (size_t i = 3u; i < decl->as.list.len; ++i) {
      const anl_sexpr *item = decl->as.list.items[i];
      if (is_form(item, "field") && item->as.list.len == 3u) {
        if (type_contains_borrow_mut_closure(ctx, item->as.list.items[2],
                                             depth + 1)) {
          return true;
        }
      } else if (is_form(item, "variant")) {
        for (size_t j = 2u; j < item->as.list.len; ++j) {
          const anl_sexpr *f = item->as.list.items[j];
          if (is_form(f, "field") && f->as.list.len == 3u &&
              type_contains_borrow_mut_closure(ctx, f->as.list.items[2],
                                               depth + 1)) {
            return true;
          }
        }
      }
    }
    return false;
  }
  if (!is_list(t)) return false;
  if (is_form(t, "borrow-mut")) return true;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (type_contains_borrow_mut_closure(ctx, t->as.list.items[i],
                                         depth + 1)) {
      return true;
    }
  }
  return false;
}

static size_t atom_decimal_size(const anl_sexpr *t) {
  if (!is_atom(t) || t->as.atom.len == 0) return 0;
  size_t v = 0;
  for (size_t i = 0; i < t->as.atom.len; ++i) {
    const char c = t->as.atom.data[i];
    if (c < '0' || c > '9') return 0;
    if (v > 10000u) return 10001u;
    v = v * 10u + (size_t)(c - '0');
  }
  return v;
}

/* Number of top-level borrow-mut closure values stored in a type.  A closure
 * value counts once even when it nests another borrow-mut closure by move;
 * struct fields sum, arrays multiply by the fixed length and enum variants
 * take the maximum active payload count.  Used to decide whether a move out
 * of an aggregate transfers all capture loans owned by that aggregate. */
static size_t type_borrow_mut_closure_count(anl_ctx *ctx,
                                            const anl_sexpr *t, int depth) {
  if (ctx == NULL || t == NULL || depth > 8) return 0;
  if (is_atom(t)) {
    const anl_sexpr *decl = find_any_type_decl(ctx, t);
    if (decl == NULL || decl->as.list.len < 3u) return 0;
    const bool is_enum = atom_is(decl->as.list.items[1], "enum");
    size_t total = 0;
    if (is_enum) {
      for (size_t i = 3u; i < decl->as.list.len; ++i) {
        const anl_sexpr *variant = decl->as.list.items[i];
        if (!is_form(variant, "variant")) continue;
        size_t vcount = 0;
        for (size_t j = 2u; j < variant->as.list.len; ++j) {
          const anl_sexpr *f = variant->as.list.items[j];
          if (is_form(f, "field") && f->as.list.len == 3u) {
            vcount += type_borrow_mut_closure_count(ctx, f->as.list.items[2],
                                                    depth + 1);
          }
        }
        if (vcount > total) total = vcount;
      }
      return total;
    }
    for (size_t i = 3u; i < decl->as.list.len; ++i) {
      const anl_sexpr *field = decl->as.list.items[i];
      if (is_form(field, "field") && field->as.list.len == 3u) {
        total += type_borrow_mut_closure_count(ctx, field->as.list.items[2],
                                               depth + 1);
      }
    }
    return total;
  }
  if (!is_list(t) || t->as.list.len == 0u) return 0;
  if (is_form(t, "closure")) {
    return type_contains_borrow_mut_closure(ctx, t, 0) ? 1u : 0u;
  }
  if (is_form(t, "array") && t->as.list.len == 3u) {
    const size_t n = atom_decimal_size(t->as.list.items[2]);
    const size_t per =
        type_borrow_mut_closure_count(ctx, t->as.list.items[1], depth + 1);
    if (n == 0 || per == 0) return 0;
    if (per > 10000u / n) return 10001u;
    return per * n;
  }
  return 0;
}

static bool type_is_borrow_mut_closure_carrier(anl_ctx *ctx,
                                               const anl_sexpr *t) {
  if (ctx == NULL || t == NULL) return false;
  if (is_atom(t)) {
    return find_type_decl(ctx, t) != NULL || find_enum_decl(ctx, t) != NULL;
  }
  return is_form(t, "array") && t->as.list.len == 3u;
}

static bool reject_nested_borrow_mut_call_arg(anl_ctx *ctx,
                                              const anl_sexpr *arg_type,
                                              const anl_sexpr *at) {
  if (!type_contains_borrow_mut_closure(ctx, arg_type, 0) ||
      type_is_closure_expr(arg_type) ||
      type_is_borrow_mut_closure_carrier(ctx, arg_type)) {
    return false;
  }
  (void)fail_code(ctx, at, ANL_DIAG_UNSUPPORTED, "TYPE",
                  "passing borrow-mut closures across functions is not "
                  "supported in this version");
  return true;
}

static anl_fn_info *find_fn_info(anl_ctx *ctx, const anl_sexpr *name) {
  for (size_t i = 0; i < ctx->fn_count; ++i) {
    if (atoms_equal(ctx->fns[i].name, name)) {
      return &ctx->fns[i];
    }
  }
  return NULL;
}

static anl_var *find_var(anl_fn_gen *g, const anl_sexpr *name) {
  for (size_t i = 0; i < g->var_count; ++i) {
    if (atoms_equal(g->vars[i].name, name)) {
      return &g->vars[i];
    }
  }
  return NULL;
}

static bool name_is_local(anl_fn_gen *g, const anl_sexpr *name) {
  if (find_var(g, name) != NULL) {
    return true;
  }
  for (size_t i = 0; i < g->local_count; ++i) {
    if (atoms_equal(g->locals[i].name, name)) {
      return true;
    }
  }
  return false;
}

static size_t current_scope_id(const anl_fn_gen *g) {
  return g->scope_depth > 0 ? g->scopes[g->scope_depth - 1u].id : 0;
}

static bool add_var(anl_fn_gen *g, const anl_sexpr *name, const anl_sexpr *type) {
  if (g->var_count >= ANL_MAX_VARS || !is_ident_atom(name)) {
    return fail(g->ctx, name, "invalid or too many variables");
  }
  if (find_var(g, name) != NULL) {
    return fail(g->ctx, name, "duplicate variable");
  }
  if (const_name_collides(g->ctx, name)) {
    return fail_fmt(g->ctx, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                    "local name %.*s collides with top-level const",
                    (int)name->as.atom.len, name->as.atom.data);
  }
  g->vars[g->var_count].name = name;
  g->vars[g->var_count].core_name = name;
  g->vars[g->var_count].type = type;
  g->vars[g->var_count].scope_id = current_scope_id(g);
  g->vars[g->var_count].is_temp = false;
  g->vars[g->var_count].temp_id = 0;
  g->vars[g->var_count].auto_drop = false;
  g->vars[g->var_count].consumed = false;
  g->vars[g->var_count].is_copy_capture = false;
  g->vars[g->var_count].is_move_capture = false;
  g->vars[g->var_count].is_borrow_capture = false;
  g->vars[g->var_count].is_borrow_mut_capture = false;
  g->vars[g->var_count].capture_slot = 0;
  g->vars[g->var_count].borrow_source = (size_t)-1;
  g->vars[g->var_count].place_owner = (size_t)-1;
  g->vars[g->var_count].borrow_loan_count = 0;
  g->vars[g->var_count].borrow_mut_loan_count = 0;
  g->vars[g->var_count].borrowed_source_count = 0;
  g->var_count += 1;
  return true;
}

static bool add_temp_var(anl_fn_gen *g, const anl_sexpr *name,
                         const anl_sexpr *type, size_t temp_id) {
  if (g->var_count >= ANL_MAX_VARS || !is_ident_atom(name)) {
    return fail(g->ctx, name, "invalid or too many variables");
  }
  if (find_var(g, name) != NULL) {
    return fail(g->ctx, name, "duplicate variable");
  }
  if (const_name_collides(g->ctx, name)) {
    return fail_fmt(g->ctx, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                    "local name %.*s collides with top-level const",
                    (int)name->as.atom.len, name->as.atom.data);
  }
  g->vars[g->var_count].name = name;
  g->vars[g->var_count].core_name = name;
  g->vars[g->var_count].type = type;
  g->vars[g->var_count].scope_id = current_scope_id(g);
  g->vars[g->var_count].is_temp = true;
  g->vars[g->var_count].temp_id = temp_id;
  g->vars[g->var_count].auto_drop = false;
  g->vars[g->var_count].consumed = false;
  g->vars[g->var_count].is_copy_capture = false;
  g->vars[g->var_count].is_move_capture = false;
  g->vars[g->var_count].is_borrow_capture = false;
  g->vars[g->var_count].is_borrow_mut_capture = false;
  g->vars[g->var_count].capture_slot = 0;
  g->vars[g->var_count].borrow_source = (size_t)-1;
  g->vars[g->var_count].place_owner = (size_t)-1;
  g->vars[g->var_count].borrow_loan_count = 0;
  g->vars[g->var_count].borrow_mut_loan_count = 0;
  g->vars[g->var_count].borrowed_source_count = 0;
  g->var_count += 1;
  return true;
}

static anl_temp_borrow *find_temp_borrow(anl_fn_gen *g, size_t temp_id) {
  for (anl_temp_borrow *b = g->temp_borrows; b != NULL; b = b->next) {
    if (b->temp_id == temp_id && b->source_count > 0u) return b;
  }
  return NULL;
}

static bool record_temp_borrow(anl_fn_gen *g, size_t temp_id,
                               const size_t *sources, const bool *muts,
                               size_t count) {
  if (count == 0u) return true;
  anl_temp_borrow *rec = NULL;
  for (anl_temp_borrow *b = g->temp_borrows; b != NULL; b = b->next) {
    if (b->temp_id == temp_id) {
      rec = b;
      break;
    }
  }
  if (rec == NULL) {
    rec = (anl_temp_borrow *)anl_arena_alloc(
        g->ctx->arena, sizeof(anl_temp_borrow), _Alignof(anl_temp_borrow));
    if (rec == NULL) {
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    memset(rec, 0, sizeof(*rec));
    rec->temp_id = temp_id;
    rec->next = g->temp_borrows;
    g->temp_borrows = rec;
  }
  if (count > ANL_MAX_CLOSURE_CAPTURES) count = ANL_MAX_CLOSURE_CAPTURES;
  rec->source_count = count;
  for (size_t i = 0; i < count; ++i) {
    rec->sources[i] = sources[i];
    rec->sources_mut[i] = muts != NULL ? muts[i] : false;
  }
  return true;
}

static void take_temp_borrow(anl_fn_gen *g, size_t temp_id,
                             size_t *out_sources, bool *out_muts,
                             size_t *out_count) {
  *out_count = 0u;
  anl_temp_borrow *rec = find_temp_borrow(g, temp_id);
  if (rec == NULL) return;
  size_t n = rec->source_count;
  if (n > ANL_MAX_CLOSURE_CAPTURES) n = ANL_MAX_CLOSURE_CAPTURES;
  memcpy(out_sources, rec->sources, n * sizeof(size_t));
  if (out_muts != NULL) {
    memcpy(out_muts, rec->sources_mut, n * sizeof(bool));
  }
  *out_count = n;
  rec->source_count = 0u;
}

static void append_temp_borrows(anl_fn_gen *g, size_t temp_id,
                                size_t *sources, bool *muts,
                                size_t *count) {
  anl_temp_borrow *rec = find_temp_borrow(g, temp_id);
  if (rec == NULL) return;
  for (size_t i = 0; i < rec->source_count &&
                     *count < ANL_MAX_CLOSURE_CAPTURES;
       ++i) {
    sources[*count] = rec->sources[i];
    muts[*count] = rec->sources_mut[i];
    *count += 1u;
  }
}

static bool assign_var_borrows(anl_fn_gen *g, size_t temp_id, anl_var *dest) {
  size_t sources[ANL_MAX_CLOSURE_CAPTURES];
  bool muts[ANL_MAX_CLOSURE_CAPTURES];
  size_t count = 0u;
  take_temp_borrow(g, temp_id, sources, muts, &count);
  dest->borrowed_source_count = count;
  for (size_t i = 0; i < count; ++i) {
    dest->borrowed_sources[i] = sources[i];
    dest->borrowed_sources_mut[i] = muts[i];
  }
  return true;
}

static void release_var_borrows(anl_fn_gen *g, anl_var *v) {
  for (size_t i = 0; i < v->borrowed_source_count; ++i) {
    const size_t idx = v->borrowed_sources[i];
    if (idx < g->var_count && g->vars[idx].borrow_loan_count > 0u) {
      g->vars[idx].borrow_loan_count -= 1u;
    }
    if (v->borrowed_sources_mut[i] && idx < g->var_count &&
        g->vars[idx].borrow_mut_loan_count > 0u) {
      g->vars[idx].borrow_mut_loan_count -= 1u;
    }
  }
  v->borrowed_source_count = 0u;
}

static void release_temp_borrows(anl_fn_gen *g, size_t temp_id) {
  anl_temp_borrow *rec = find_temp_borrow(g, temp_id);
  if (rec == NULL) return;
  for (size_t i = 0; i < rec->source_count; ++i) {
    const size_t idx = rec->sources[i];
    if (idx < g->var_count && g->vars[idx].borrow_loan_count > 0u) {
      g->vars[idx].borrow_loan_count -= 1u;
    }
    if (rec->sources_mut[i] && idx < g->var_count &&
        g->vars[idx].borrow_mut_loan_count > 0u) {
      g->vars[idx].borrow_mut_loan_count -= 1u;
    }
  }
  rec->source_count = 0u;
}

static void release_borrow_source_list(anl_fn_gen *g, const size_t *sources,
                                       const bool *muts, size_t count) {
  for (size_t i = 0; i < count; ++i) {
    const size_t idx = sources[i];
    if (idx < g->var_count && g->vars[idx].borrow_loan_count > 0u) {
      g->vars[idx].borrow_loan_count -= 1u;
    }
    if (muts[i] && idx < g->var_count &&
        g->vars[idx].borrow_mut_loan_count > 0u) {
      g->vars[idx].borrow_mut_loan_count -= 1u;
    }
  }
}

/* Clone the loan claim list owned by a variable onto a temporary with a fresh
 * count so a mutually-exclusive match branch can move/extract from the shared
 * scrutinee slot without corrupting the slot's own claim. */
static bool copy_var_borrows_to_temp(anl_fn_gen *g, const anl_var *src,
                                     size_t temp_id) {
  if (src == NULL || src->borrowed_source_count == 0u) return true;
  size_t sources[ANL_MAX_CLOSURE_CAPTURES];
  bool muts[ANL_MAX_CLOSURE_CAPTURES];
  size_t count = src->borrowed_source_count;
  if (count > ANL_MAX_CLOSURE_CAPTURES) count = ANL_MAX_CLOSURE_CAPTURES;
  for (size_t i = 0; i < count; ++i) {
    sources[i] = src->borrowed_sources[i];
    muts[i] = src->borrowed_sources_mut[i];
    const size_t idx = sources[i];
    if (idx < g->var_count) {
      g->vars[idx].borrow_loan_count += 1u;
      if (muts[i]) g->vars[idx].borrow_mut_loan_count += 1u;
    }
  }
  return record_temp_borrow(g, temp_id, sources, muts, count);
}

static const anl_sexpr *place_projection_base(const anl_sexpr *place) {
  const anl_sexpr *p = place;
  for (int guard = 0; guard < 16 && is_list(p) && p->as.list.len >= 2 &&
                      is_atom(p->as.list.items[0]);
       ++guard) {
    const anl_sexpr *head = p->as.list.items[0];
    if (atom_is(head, "field") || atom_is(head, "index") ||
        atom_is(head, "variant") || atom_is(head, "result.ok-place") ||
        atom_is(head, "deref")) {
      p = p->as.list.items[1];
      continue;
    }
    return NULL;
  }
  return p;
}

static anl_var *find_var_for_place(anl_fn_gen *g, const anl_sexpr *place) {
  const anl_sexpr *base = place_projection_base(place);
  if (!is_atom(base)) return NULL;
  if (base->as.atom.len >= 2 && base->as.atom.data[0] == '$') {
    const char *name = base->as.atom.data + 1;
    const size_t len = base->as.atom.len - 1u;
    for (size_t i = 0; i < g->var_count; ++i) {
      const anl_sexpr *cn = g->vars[i].core_name;
      if (is_atom(cn) && cn->as.atom.len == len &&
          memcmp(cn->as.atom.data, name, len) == 0) {
        return &g->vars[i];
      }
    }
    return NULL;
  }
  return find_var(g, base);
}

static bool merge_if_temp_borrows(anl_fn_gen *g, size_t then_temp,
                                   size_t else_temp, size_t result_temp) {
  size_t union_sources[ANL_MAX_CLOSURE_CAPTURES];
  bool union_muts[ANL_MAX_CLOSURE_CAPTURES];
  size_t union_count = 0u;
  anl_temp_borrow *recs[2] = {find_temp_borrow(g, then_temp),
                              find_temp_borrow(g, else_temp)};
  for (size_t r = 0; r < 2u; ++r) {
    anl_temp_borrow *rec = recs[r];
    if (rec == NULL) continue;
    for (size_t i = 0; i < rec->source_count &&
                       union_count < ANL_MAX_CLOSURE_CAPTURES;
         ++i) {
      const size_t src = rec->sources[i];
      bool seen = false;
      for (size_t k = 0; k < union_count; ++k) {
        if (union_sources[k] == src) {
          if (rec->sources_mut[i]) union_muts[k] = true;
          seen = true;
          break;
        }
      }
      if (!seen) {
        union_sources[union_count] = src;
        union_muts[union_count] = rec->sources_mut[i];
        union_count += 1u;
      }
    }
  }
  release_temp_borrows(g, then_temp);
  release_temp_borrows(g, else_temp);
  if (union_count == 0u) return true;
  for (size_t i = 0; i < union_count; ++i) {
    const size_t idx = union_sources[i];
    if (idx < g->var_count) {
      g->vars[idx].borrow_loan_count += 1u;
      if (union_muts[i]) g->vars[idx].borrow_mut_loan_count += 1u;
    }
  }
  return record_temp_borrow(g, result_temp, union_sources, union_muts,
                            union_count);
}

static bool transfer_var_borrows_to_temp(anl_fn_gen *g, anl_var *v,
                                         size_t temp_id) {
  if (v->borrowed_source_count == 0u) return true;
  if (!record_temp_borrow(g, temp_id, v->borrowed_sources,
                          v->borrowed_sources_mut, v->borrowed_source_count)) {
    return false;
  }
  v->borrowed_source_count = 0u;
  return true;
}

static bool add_local_decl(anl_fn_gen *g, const anl_sexpr *name,
                           const anl_sexpr *type) {
  if (g->local_count >= ANL_MAX_LOCALS) {
    return fail(g->ctx, name, "too many locals");
  }
  if (const_name_collides(g->ctx, name)) {
    return fail_fmt(g->ctx, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                    "local name %.*s collides with top-level const",
                    (int)name->as.atom.len, name->as.atom.data);
  }
  g->locals[g->local_count].name = name;
  g->locals[g->local_count].type = type;
  g->local_count += 1;
  return true;
}

static const anl_sexpr *make_atom_copy(anl_fn_gen *g, const char *text,
                                     size_t len);
static bool add_local_decl_unique(anl_fn_gen *g, const anl_sexpr *name,
                                  const anl_sexpr *type, const anl_sexpr **out_core) {
  for (size_t attempt = 0; attempt < 256u; ++attempt) {
    char buf[160];
    int n;
    if (attempt == 0)
      n = snprintf(buf, sizeof(buf), "%.*s", (int)name->as.atom.len, name->as.atom.data);
    else
      n = snprintf(buf, sizeof(buf), "%.*s__%zu", (int)name->as.atom.len, name->as.atom.data, attempt);
    if (n < 0 || (size_t)n >= sizeof(buf)) return fail(g->ctx, name, "variable name too long");
    bool clash = false;
    for (size_t i = 0; i < g->local_count; ++i) {
      const anl_sexpr *ln = g->locals[i].name;
      if (ln->kind == ANL_SEXPR_ATOM && ln->as.atom.len == (size_t)n &&
          memcmp(ln->as.atom.data, buf, (size_t)n) == 0) { clash = true; break; }
    }
    if (clash) continue;
    const anl_sexpr *core = make_atom_copy(g, buf, (size_t)n);
    if (!core) return false;
    if (!add_local_decl(g, core, type)) return false;
    *out_core = core;
    return true;
  }
  return fail(g->ctx, name, "too many local name collisions");
}

static bool block_line_end(anl_fn_gen *g) {
  anl_block *blk = &g->blocks[g->current_block];
  if (blk->span_count < 256u) {
    blk->spans[blk->span_count] = g->cur_src ? g->cur_src->span : (anl_span){0, 0};
  }
  blk->span_count += 1u;
  return anl_buf_append_byte(&blk->code, '\n');
}

static bool emit_block_line(anl_fn_gen *g, const char *fmt, ...) {
  char tmp[1024];
  va_list args;
  va_start(args, fmt);
  int n = vsnprintf(tmp, sizeof(tmp), fmt, args);
  va_end(args);
  if (n < 0 || (size_t)n >= sizeof(tmp)) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return false;
  }
  if (!anl_buf_append(&g->blocks[g->current_block].code, "          ", 10) ||
      !anl_buf_append(&g->blocks[g->current_block].code, tmp, (size_t)n) ||
      !block_line_end(g)) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return false;
  }
  return true;
}

static bool start_block(anl_fn_gen *g, const char *fmt, ...) {
  if (g->block_count >= ANL_MAX_BLOCKS) {
    return fail(g->ctx, g->info->decl, "too many basic blocks");
  }
  char tmp[32];
  va_list args;
  va_start(args, fmt);
  int n = vsnprintf(tmp, sizeof(tmp), fmt, args);
  va_end(args);
  if (n < 0 || (size_t)n >= sizeof(tmp)) {
    return fail(g->ctx, g->info->decl, "block label too long");
  }
  anl_block *block = &g->blocks[g->block_count];
  memset(block, 0, sizeof(*block));
  memcpy(block->label, tmp, (size_t)n + 1u);
  anl_buf_init(&block->code);
  g->current_block = g->block_count;
  g->block_count += 1;
  return true;
}

static bool push_scope(anl_fn_gen *g, bool is_loop) {
  if (g->scope_depth >= ANL_MAX_SCOPES) {
    return fail(g->ctx, g->info->decl, "too many nested scopes");
  }
  anl_scope *scope = &g->scopes[g->scope_depth++];
  scope->id = g->next_scope_id++;
  scope->is_loop = is_loop;
  return true;
}

static void pop_scope(anl_fn_gen *g) {
  if (g->scope_depth > 0) {
    g->scope_depth -= 1u;
  }
}

static bool scope_active_from(const anl_fn_gen *g, size_t scope_id,
                              size_t min_depth) {
  for (size_t d = min_depth; d < g->scope_depth; ++d) {
    if (g->scopes[d].id == scope_id) {
      return true;
    }
  }
  return false;
}

/* Deferred cleanup bundles are emitted as Core `(defer INSTR...)` lines at
 * every scope-exit point, in LIFO order.  The action carries a single already
 * formatted line (including indentation and trailing newline) so the block
 * line/span tables stay one-to-one. */
static bool emit_defer_action(anl_fn_gen *g, const anl_defer_action *action) {
  anl_block *blk = &g->blocks[g->current_block];
  if (!anl_buf_append(&blk->code, action->code, action->code_len)) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return false;
  }
  if (blk->span_count < 256u) {
    blk->spans[blk->span_count] = action->span;
  }
  blk->span_count += 1u;
  return true;
}

static bool emit_defers_from(anl_fn_gen *g, size_t min_depth) {
  for (size_t i = g->defer_count; i > 0; --i) {
    const anl_defer_action *action = &g->defers[i - 1u];
    if (!scope_active_from(g, action->scope_id, min_depth)) {
      continue;
    }
    if (!emit_defer_action(g, action)) {
      return false;
    }
  }
  return true;
}

static bool emit_active_defers(anl_fn_gen *g) {
  return emit_defers_from(g, 0);
}

static bool emit_scope_defers(anl_fn_gen *g, size_t scope_id) {
  for (size_t i = g->defer_count; i > 0; --i) {
    const anl_defer_action *action = &g->defers[i - 1u];
    if (action->scope_id != scope_id) {
      continue;
    }
    if (!emit_defer_action(g, action)) {
      return false;
    }
  }
  return true;
}

static bool type_is_droppable_expr(const anl_sexpr *t) {
  if (!is_list(t) || t->as.list.len == 0) {
    return true;
  }
  const anl_sexpr *h = t->as.list.items[0];
  if (atom_is(h, "fn") && t->as.list.len == 5 &&
      is_form(t->as.list.items[4], "method")) {
    return true;
  }
  return !(atom_is(h, "ref") || atom_is(h, "slice") ||
           atom_is(h, "ptr") || atom_is(h, "ptr-mut") ||
           atom_is(h, "rawptr") || atom_is(h, "rawptr-mut") ||
           atom_is(h, "fn"));
}

static bool emit_var_release(anl_fn_gen *g, anl_var *v) {
  if (v->is_move_capture || v->is_borrow_capture ||
      v->is_borrow_mut_capture) {
    return true;
  }
  if (type_is_closure_expr(v->type)) {
    release_var_borrows(g, v);
    return true;
  }
  if (is_list(v->type) && v->type->as.list.len >= 1u &&
      is_atom(v->type->as.list.items[0]) &&
      atom_is(v->type->as.list.items[0], "capture-env")) {
    return true;
  }
  if (type_is_droppable_expr(v->type)) {
    return emit_block_line(g, "(drop $%.*s)",
                           (int)v->core_name->as.atom.len,
                           v->core_name->as.atom.data);
  }
  if (type_is_copy_expr(v->type)) {
    const size_t tmp = g->temp_counter++;
    return emit_block_line(g, "(let %%%zu (move $%.*s))", tmp,
                           (int)v->core_name->as.atom.len,
                           v->core_name->as.atom.data);
  }
  return true;
}

static bool emit_scope_cleanup_from(anl_fn_gen *g, size_t min_depth,
                                    bool mark_consumed) {
  for (size_t i = g->var_count; i > 0; --i) {
    anl_var *v = &g->vars[i - 1u];
    if (v->is_temp || v->consumed || v->is_move_capture) {
      continue;
    }
    if (!scope_active_from(g, v->scope_id, min_depth)) {
      continue;
    }
    if (!emit_var_release(g, v)) {
      return false;
    }
    release_var_borrows(g, v);
    if (mark_consumed) {
      v->consumed = true;
    }
  }
  return true;
}

static bool emit_current_scope_cleanup(anl_fn_gen *g) {
  if (g->scope_depth == 0) {
    return true;
  }
  if (!emit_scope_defers(g, current_scope_id(g))) {
    return false;
  }
  return emit_scope_cleanup_from(g, g->scope_depth - 1u, true);
}

static bool emit_auto_drops(anl_fn_gen *g) {
  if (!emit_active_defers(g)) {
    return false;
  }
  return emit_scope_cleanup_from(g, 0, false);
}

static bool emit_capture_restores(anl_fn_gen *g) {
  if (!g->closure_lift || g->closure_env_name == NULL) {
    return true;
  }
  for (size_t i = 0; i < g->var_count; ++i) {
    anl_var *v = &g->vars[i];
    if (!v->is_move_capture) continue;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (move $%.*s))", t,
                         (int)v->core_name->as.atom.len,
                         v->core_name->as.atom.data)) {
      return false;
    }
    if (!emit_block_line(g, "(capture.set $%.*s %zu %%%zu)",
                         (int)g->closure_env_name->as.atom.len,
                         g->closure_env_name->as.atom.data,
                         v->capture_slot, t)) {
      return false;
    }
  }
  return true;
}

static bool emit_loop_exit_drops(anl_fn_gen *g) {
  for (size_t d = g->scope_depth; d > 0; --d) {
    if (g->scopes[d - 1u].is_loop) {
      if (!emit_defers_from(g, d - 1u)) {
        return false;
      }
      return emit_scope_cleanup_from(g, d - 1u, false);
    }
  }
  return true;
}

static const anl_sexpr *make_type_atom(const char *text) {
  static anl_sexpr atoms[32];
  static bool init = false;
  static size_t index = 0;
  if (!init) {
    memset(atoms, 0, sizeof(atoms));
    init = true;
  }
  for (size_t i = 0; i < index; ++i) {
    if (atoms[i].as.atom.len == strlen(text) &&
        memcmp(atoms[i].as.atom.data, text, strlen(text)) == 0) {
      return &atoms[i];
    }
  }
  if (index >= 32) {
    return NULL;
  }
  anl_sexpr *a = &atoms[index++];
  a->kind = ANL_SEXPR_ATOM;
  a->as.atom.data = text;
  a->as.atom.len = strlen(text);
  return a;
}

static const anl_sexpr *make_type_list(anl_fn_gen *g, const char *head_text,
                                      const anl_sexpr *a, const anl_sexpr *b,
                                      size_t arity) {
  const anl_sexpr *head = make_type_atom(head_text);
  if (head == NULL) {
    fail(g->ctx, g->info->decl, "type atom table exhausted");
    return NULL;
  }
  anl_sexpr *type = (anl_sexpr *)anl_arena_alloc(
      g->ctx->arena, sizeof(anl_sexpr), _Alignof(anl_sexpr));
  anl_sexpr **items = (anl_sexpr **)anl_arena_alloc(
      g->ctx->arena, arity * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (type == NULL || items == NULL) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return NULL;
  }
  memset(type, 0, sizeof(*type));
  type->kind = ANL_SEXPR_LIST;
  type->as.list.items = items;
  type->as.list.len = arity;
  items[0] = (anl_sexpr *)head;
  if (arity > 1) {
    items[1] = (anl_sexpr *)a;
  }
  if (arity > 2) {
    items[2] = (anl_sexpr *)b;
  }
  return type;
}

static bool type_is_synthetic(const anl_sexpr *t) {
  if (is_atom(t) && atom_is(t, "__callback")) {
    return true;
  }
  if (is_list(t) && t->as.list.len >= 1) {
    const anl_sexpr *h = t->as.list.items[0];
    if (atom_is(h, "anl-lib") || atom_is(h, "anl-fn") ||
        atom_is(h, "anl-fn-native")) {
      return true;
    }
  }
  return false;
}

static const anl_sexpr *make_int_atom(anl_fn_gen *g, size_t value) {
  char tmp[32];
  int n = snprintf(tmp, sizeof(tmp), "%zu", value);
  if (n < 0 || (size_t)n >= sizeof(tmp)) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return NULL;
  }
  char *copy = (char *)anl_arena_alloc(g->ctx->arena, (size_t)n + 1u, 1);
  anl_sexpr *atom = (anl_sexpr *)anl_arena_alloc(
      g->ctx->arena, sizeof(anl_sexpr), _Alignof(anl_sexpr));
  if (copy == NULL || atom == NULL) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return NULL;
  }
  memcpy(copy, tmp, (size_t)n + 1u);
  memset(atom, 0, sizeof(*atom));
  atom->kind = ANL_SEXPR_ATOM;
  atom->as.atom.data = copy;
  atom->as.atom.len = (size_t)n;
  return atom;
}

static const anl_sexpr *make_result_type(anl_fn_gen *g, const anl_sexpr *inner) {
  const anl_sexpr *head = make_type_atom("result");
  if (head == NULL) {
    fail(g->ctx, g->info->decl, "type atom table exhausted");
    return NULL;
  }
  anl_sexpr *type = (anl_sexpr *)anl_arena_alloc(
      g->ctx->arena, sizeof(anl_sexpr), _Alignof(anl_sexpr));
  anl_sexpr **items = (anl_sexpr **)anl_arena_alloc(
      g->ctx->arena, 2u * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (type == NULL || items == NULL) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return NULL;
  }
  memset(type, 0, sizeof(*type));
  type->kind = ANL_SEXPR_LIST;
  type->as.list.items = items;
  type->as.list.len = 2;
  items[0] = (anl_sexpr *)head;
  items[1] = (anl_sexpr *)inner;
  return type;
}

static bool type_is_result_expr(const anl_sexpr *t) {
  return is_list(t) && t->as.list.len == 2 &&
         atom_is(t->as.list.items[0], "result");
}

static void free_gen_blocks(anl_fn_gen *g);

static bool lower_expr(anl_fn_gen *g, const anl_sexpr *expr,
                       const anl_sexpr **out_type, size_t *out_temp);
static bool lower_stmt(anl_fn_gen *g, const anl_sexpr *stmt, bool *terminated);

static bool write_call_target(anl_fn_gen *g, anl_buf *buf,
                              const anl_sexpr *target, bool is_inst) {
  if (is_inst) return write_core_type(g->ctx, buf, target);
  return write_sexpr(g->ctx, buf, target);
}

typedef struct anl_call_region_entry {
  const anl_sexpr *formal;
  const anl_sexpr *actual;
} anl_call_region_entry;

typedef struct anl_call_region_map {
  anl_call_region_entry entries[16];
  size_t count;
} anl_call_region_map;

static bool region_formal_in(const anl_sexpr *regions_form,
                             const anl_sexpr *name) {
  if (regions_form == NULL || !is_atom(name)) return false;
  for (size_t i = 1; i < regions_form->as.list.len; ++i) {
    if (atoms_equal(regions_form->as.list.items[i], name)) return true;
  }
  return false;
}

static bool region_map_bind_frontend(anl_call_region_map *map,
                                     const anl_sexpr *formal,
                                     const anl_sexpr *actual) {
  for (size_t i = 0; i < map->count; ++i) {
    if (atoms_equal(map->entries[i].formal, formal)) {
      return atoms_equal(map->entries[i].actual, actual);
    }
  }
  if (map->count >= 16u) return false;
  map->entries[map->count].formal = formal;
  map->entries[map->count].actual = actual;
  map->count += 1u;
  return true;
}

static bool type_match_regions_frontend(const anl_sexpr *actual,
                                        const anl_sexpr *expected,
                                        const anl_sexpr *regions_form,
                                        anl_call_region_map *map) {
  if (is_atom(expected)) {
    return sexpr_equal(actual, expected);
  }
  if (!is_list(actual) || !is_list(expected) ||
      actual->as.list.len != expected->as.list.len ||
      expected->as.list.len == 0 || !is_atom(expected->as.list.items[0])) {
    return false;
  }
  const anl_sexpr *head = expected->as.list.items[0];
  if (!is_atom(actual->as.list.items[0]) ||
      !atoms_equal(actual->as.list.items[0], head)) {
    return false;
  }
  const bool ref_like = atom_is(head, "ref") || atom_is(head, "ref-mut") ||
                        atom_is(head, "slice") || atom_is(head, "slice-mut");
  if (ref_like && expected->as.list.len == 3) {
    if (!is_atom(actual->as.list.items[1]) || !is_atom(expected->as.list.items[1])) {
      return false;
    }
    if (region_formal_in(regions_form, expected->as.list.items[1])) {
      if (!region_map_bind_frontend(map, expected->as.list.items[1],
                                    actual->as.list.items[1])) {
        return false;
      }
    } else if (!atoms_equal(actual->as.list.items[1], expected->as.list.items[1])) {
      return false;
    }
    return type_match_regions_frontend(actual->as.list.items[2],
                                       expected->as.list.items[2],
                                       regions_form, map);
  }
  for (size_t i = 1; i < expected->as.list.len; ++i) {
    if (!type_match_regions_frontend(actual->as.list.items[i],
                                     expected->as.list.items[i],
                                     regions_form, map)) {
      return false;
    }
  }
  return true;
}

static const anl_sexpr *region_map_lookup_frontend(
    const anl_call_region_map *map, const anl_sexpr *formal) {
  for (size_t i = 0; i < map->count; ++i) {
    if (atoms_equal(map->entries[i].formal, formal)) {
      return map->entries[i].actual;
    }
  }
  return NULL;
}

static const anl_sexpr *subst_regions_frontend(anl_ctx *ctx, const anl_sexpr *t,
                                               const anl_call_region_map *map) {
  if (t == NULL || map->count == 0u) return t;
  if (!is_list(t) || t->as.list.len == 0 || !is_atom(t->as.list.items[0])) {
    return t;
  }
  const anl_sexpr **items = (const anl_sexpr **)t->as.list.items;
  const anl_sexpr *head = items[0];
  if ((atom_is(head, "ref") || atom_is(head, "ref-mut") ||
       atom_is(head, "slice") || atom_is(head, "slice-mut")) &&
      t->as.list.len == 3) {
    const anl_sexpr *actual = region_map_lookup_frontend(map, items[1]);
    const anl_sexpr *new_region = actual != NULL ? actual : items[1];
    const anl_sexpr *new_inner = subst_regions_frontend(ctx, items[2], map);
    const anl_sexpr *parts[3] = {head, new_region, new_inner};
    return new_type_list(ctx, t, 3u, parts);
  }
  bool changed = false;
  const anl_sexpr **out = (const anl_sexpr **)anl_arena_alloc(
      ctx->arena, t->as.list.len * sizeof(anl_sexpr *),
      _Alignof(anl_sexpr *));
  if (out == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return t;
  }
  out[0] = items[0];
  for (size_t i = 1; i < t->as.list.len; ++i) {
    out[i] = subst_regions_frontend(ctx, items[i], map);
    if (out[i] != items[i]) changed = true;
  }
  if (!changed) return t;
  return new_type_list(ctx, t, t->as.list.len, out);
}

static bool defer_body_append(anl_fn_gen *g, anl_buf *body, anl_buf *item) {
  if (body->len > 0 && !anl_buf_append_byte(body, ' ')) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return false;
  }
  if (item->len > 0 && !anl_buf_append(body, item->data, item->len)) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return false;
  }
  return true;
}

static bool lower_call(anl_fn_gen *g, const anl_sexpr *expr,
                       const anl_sexpr **out_type, size_t *out_temp,
                       bool as_statement, anl_buf *defer_body) {
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  if (len < 2) {
    return fail(g->ctx, expr, "call must name a function");
  }
  const anl_sexpr *target = items[1];
  bool is_inst = false;
  const anl_sexpr *callee_name = target;
  if (is_list(target)) {
    if (!is_form(target, "inst")) {
      return fail(g->ctx, target,
                  "call target must be a function name or (inst NAME TYPE...)");
    }
    if (target->as.list.len < 2 || !is_atom(target->as.list.items[1])) {
      return fail(g->ctx, target, "inst must be (inst NAME TYPE...)");
    }
    is_inst = true;
    callee_name = target->as.list.items[1];
  } else if (!is_atom(target) || target->as.atom.len == 0) {
    return fail(g->ctx, expr, "call must name a function");
  }
  anl_fn_info *info = find_fn_info(g->ctx, callee_name);
  if (info == NULL) {
    if (is_inst) {
      return fail_fmt(g->ctx, callee_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown function %.*s",
                      (int)callee_name->as.atom.len,
                      callee_name->as.atom.data);
    }
    return fail(g->ctx, callee_name, "unknown function");
  }
  if (is_inst) {
    if (info->type_params == NULL) {
      return fail_fmt(g->ctx, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "function %.*s is not generic",
                      (int)callee_name->as.atom.len,
                      callee_name->as.atom.data);
    }
    const anl_sexpr *params_inner = type_params_inner(info->type_params);
    const size_t arity = is_list(params_inner)
        ? params_inner->as.list.len : 0u;
    const size_t actual = target->as.list.len - 2u;
    if (actual != arity) {
      return fail_fmt(g->ctx, target, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "function %.*s expects %zu type argument%s, got %zu",
                      (int)callee_name->as.atom.len,
                      callee_name->as.atom.data, arity,
                      arity == 1 ? "" : "s", actual);
    }
    for (size_t i = 2; i < target->as.list.len; ++i) {
      if (!validate_type_expr_flags(g->ctx, target->as.list.items[i],
                                    g->ctx->cur_type_params, true, false)) {
        return false;
      }
    }
  } else if (info->type_params != NULL) {
    return fail_fmt(g->ctx, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "function %.*s has type parameters; use (call (inst %.*s T...) ...)",
                    (int)callee_name->as.atom.len, callee_name->as.atom.data,
                    (int)callee_name->as.atom.len,
                    callee_name->as.atom.data);
  }
  const anl_sexpr *params = info->params;
  const size_t param_count = params->as.list.len - 1u;
  if (len - 2 != param_count) {
    return fail(g->ctx, expr, "call argument count mismatch");
  }
  const anl_sexpr *ret_type = info->ret_form->as.list.items[1];
  if (is_inst && info->type_params != NULL) {
    ret_type = subst_type_for_fn(g->ctx, info->type_params, target, ret_type);
    if (ret_type == NULL) return false;
  }
  const bool has_regions = info->regions_form != NULL &&
                           info->regions_form->as.list.len > 1u;
  anl_call_region_map rmap;
  memset(&rmap, 0, sizeof(rmap));
  if (as_statement && !type_is_unit_expr(ret_type)) {
    if (defer_body != NULL) {
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "ANL",
                       "defer expression must have unit type");
    }
    return fail(g->ctx, expr, "non-unit call result must be used");
  }
  if (!as_statement && type_is_unit_expr(ret_type)) {
    return fail(g->ctx, expr, "unit call cannot be used as an expression");
  }
  if (param_count > 32u) {
    return fail(g->ctx, expr, "too many call arguments");
  }
  size_t temps[32];
  for (size_t i = 0; i < param_count; ++i) {
    const anl_sexpr *arg_type = NULL;
    if (!lower_expr(g, items[i + 2], &arg_type, &temps[i])) {
      return false;
    }
    if (reject_nested_borrow_mut_call_arg(g->ctx, arg_type,
                                          items[i + 2])) {
      return false;
    }
    const anl_sexpr *param_type =
        params->as.list.items[i + 1]->as.list.items[1];
    if (is_inst && info->type_params != NULL) {
      param_type = subst_type_for_fn(g->ctx, info->type_params, target,
                                     param_type);
      if (param_type == NULL) return false;
    }
    bool arg_ok = false;
    if (has_regions) {
      arg_ok = type_match_regions_frontend(arg_type, param_type,
                                           info->regions_form, &rmap);
    } else {
      arg_ok = type_assignable_expr(arg_type, param_type);
    }
    if (!arg_ok) {
      if (type_involves_rawptr(g->ctx, arg_type) ||
          type_involves_rawptr(g->ctx, param_type)) {
        return fail_code(g->ctx, items[i + 2], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "call argument raw pointer type mismatch");
      }
      if (type_contains_closure_expr(arg_type) ||
          type_contains_closure_expr(param_type)) {
        return fail_code(g->ctx, items[i + 2], ANL_DIAG_TYPE_MISMATCH, "ANL",
                         "call argument type mismatch");
      }
      return fail(g->ctx, items[i + 2], "call argument type mismatch");
    }
  }
  if (has_regions && rmap.count > 0u) {
    ret_type = subst_regions_frontend(g->ctx, ret_type, &rmap);
    if (ret_type == NULL) return false;
  }
  const bool wrap_unsafe =
      !g->is_unsafe_fn && g->unsafe_depth > 0 && info->is_unsafe_fn;
  anl_buf line;
  anl_buf_init(&line);
  bool ok = true;
  if (as_statement) {
    ok = emit_str(g->ctx, &line, wrap_unsafe ? "(unsafe (call " : "(call ") &&
         write_call_target(g, &line, target, is_inst);
    for (size_t i = 0; ok && i < param_count; ++i) {
      ok = emitf(g->ctx, &line, " %%%zu", temps[i]);
    }
    ok = ok && emit_str(g->ctx, &line, wrap_unsafe ? "))" : ")");
  } else {
    const size_t result = g->temp_counter++;
    ok = emitf(g->ctx, &line,
               wrap_unsafe ? "(let %%%zu (unsafe (call " : "(let %%%zu (call ",
               result) &&
         write_call_target(g, &line, target, is_inst);
    for (size_t i = 0; ok && i < param_count; ++i) {
      ok = emitf(g->ctx, &line, " %%%zu", temps[i]);
    }
    ok = ok && emit_str(g->ctx, &line, wrap_unsafe ? ")))" : "))");
    if (ok) {
      *out_type = ret_type;
      *out_temp = result;
    }
  }
  if (ok && defer_body != NULL) {
    ok = defer_body_append(g, defer_body, &line);
    anl_buf_free(&line);
    return ok;
  }
  if (!ok ||
      !anl_buf_append(&g->blocks[g->current_block].code, "          ", 10) ||
      !anl_buf_append(&g->blocks[g->current_block].code, line.data,
                     line.len) ||
      !block_line_end(g)) {
    anl_buf_free(&line);
    g->ctx->oom = true;
    g->ctx->failed = true;
    return false;
  }
  anl_buf_free(&line);
  for (size_t i = 0; i < param_count; ++i) {
    release_temp_borrows(g, temps[i]);
  }
  return true;
}

static const anl_sexpr *subst_self_type_anl(anl_ctx *ctx, const anl_sexpr *t,
                                            const anl_sexpr *self_type) {
  if (t == NULL) return NULL;
  if (is_atom(t)) {
    return atom_is(t, "Self") ? self_type : t;
  }
  if (!is_list(t) || t->as.list.len == 0u) return t;
  const anl_sexpr **out = (const anl_sexpr **)anl_arena_alloc(
      ctx->arena, t->as.list.len * sizeof(anl_sexpr *),
      _Alignof(anl_sexpr *));
  if (out == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return NULL;
  }
  bool changed = false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    const anl_sexpr *sub = subst_self_type_anl(ctx, t->as.list.items[i],
                                               self_type);
    if (sub == NULL) return NULL;
    out[i] = sub;
    if (sub != t->as.list.items[i]) changed = true;
  }
  if (!changed) return t;
  return new_type_list(ctx, t, t->as.list.len, out);
}

static bool infer_self_from_param_anl(const anl_sexpr *param_t,
                                      const anl_sexpr *arg_t,
                                      const anl_sexpr **self_out) {
  if (param_t == NULL || arg_t == NULL) return true;
  if (is_atom(param_t)) {
    if (atom_is(param_t, "Self")) {
      if (*self_out == NULL) {
        *self_out = arg_t;
        return true;
      }
      return sexpr_equal(*self_out, arg_t);
    }
    return true;
  }
  if (!is_list(param_t) || !is_list(arg_t) ||
      param_t->as.list.len != arg_t->as.list.len) {
    return true;
  }
  if (param_t->as.list.len == 3u && is_atom(param_t->as.list.items[0]) &&
      (atom_is(param_t->as.list.items[0], "ref") ||
       atom_is(param_t->as.list.items[0], "ref-mut") ||
       atom_is(param_t->as.list.items[0], "slice") ||
       atom_is(param_t->as.list.items[0], "slice-mut"))) {
    if (!is_atom(arg_t->as.list.items[0]) ||
        !atoms_equal(param_t->as.list.items[0], arg_t->as.list.items[0])) {
      return true;
    }
    return infer_self_from_param_anl(param_t->as.list.items[2],
                                     arg_t->as.list.items[2], self_out);
  }
  for (size_t i = 1; i < param_t->as.list.len; ++i) {
    if (!infer_self_from_param_anl(param_t->as.list.items[i],
                                   arg_t->as.list.items[i], self_out)) {
      return false;
    }
  }
  return true;
}

static bool sexpr_contains_atom_anl(const anl_sexpr *t, const char *text) {
  if (t == NULL) return false;
  if (is_atom(t)) return atom_is(t, text);
  if (!is_list(t)) return false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (sexpr_contains_atom_anl(t->as.list.items[i], text)) return true;
  }
  return false;
}

static bool impl_header_parse_anl(const anl_sexpr *decl,
                                  const anl_sexpr **tp_inner,
                                  const anl_sexpr **trait_name,
                                  const anl_sexpr **target,
                                  size_t *method_start) {
  *tp_inner = NULL;
  *trait_name = NULL;
  *target = NULL;
  *method_start = 0;
  if (!is_form(decl, "impl") || decl->as.list.len < 3u) return false;
  const anl_sexpr **items = (const anl_sexpr **)decl->as.list.items;
  const size_t len = decl->as.list.len;
  size_t pos = 1u;
  if (pos < len && is_form(items[pos], "type-params")) {
    *tp_inner = type_params_inner(items[pos]);
    pos += 1u;
  }
  if (pos < len && (is_form(items[pos], "bounds") ||
                    is_form(items[pos], "where"))) {
    pos += 1u;
  }
  if (pos + 2u > len || !is_atom(items[pos])) return false;
  *trait_name = items[pos];
  *target = items[pos + 1u];
  *method_start = pos + 2u;
  return true;
}

typedef struct anl_impl_assoc_binding_entry {
  const anl_sexpr *type;
  const anl_sexpr *params_inner;
  size_t arity;
} anl_impl_assoc_binding_entry;

static bool impl_find_assoc_binding_entry_anl(
    const anl_sexpr *decl, size_t method_start, const anl_sexpr *assoc_name,
    anl_impl_assoc_binding_entry *out) {
  const anl_sexpr **items = (const anl_sexpr **)decl->as.list.items;
  const size_t len = decl->as.list.len;
  for (size_t i = method_start; i < len; ++i) {
    const anl_sexpr *item = items[i];
    if (is_form(item, "assoc") &&
        (item->as.list.len == 4u ||
         (item->as.list.len == 5u &&
          is_form(item->as.list.items[3], "type-params"))) &&
        is_atom(item->as.list.items[1]) &&
        atom_is(item->as.list.items[1], "type") &&
        is_atom(item->as.list.items[2]) &&
        atoms_equal(item->as.list.items[2], assoc_name)) {
      out->type = item->as.list.len == 5u ? item->as.list.items[4]
                                          : item->as.list.items[3];
      out->params_inner = NULL;
      out->arity = 0u;
      if (item->as.list.len == 5u) {
        const anl_sexpr *form = item->as.list.items[3];
        if (is_form(form, "type-params") && form->as.list.len == 2u &&
            is_list(form->as.list.items[1])) {
          out->params_inner = form->as.list.items[1];
          out->arity = out->params_inner->as.list.len;
        }
      }
      return true;
    }
  }
  return false;
}

static bool pattern_bind_match_anl(const anl_sexpr *pattern,
                                   const anl_sexpr *concrete,
                                   const anl_sexpr *params_inner,
                                   const anl_sexpr **binds, size_t bind_count) {
  if (is_atom(pattern)) {
    size_t idx = type_params_lookup(params_inner, pattern);
    if (idx != (size_t)-1) {
      if (idx >= bind_count) return false;
      if (binds[idx] == NULL) {
        if (!is_atom(concrete) && !is_list(concrete)) return false;
        ((const anl_sexpr **)binds)[idx] = concrete;
        return true;
      }
      return sexpr_equal(binds[idx], concrete);
    }
    return is_atom(concrete) && atoms_equal(pattern, concrete);
  }
  if (!is_list(pattern) || pattern->as.list.len < 2u ||
      !is_atom(pattern->as.list.items[0])) {
    return false;
  }
  if (!is_list(concrete) || concrete->as.list.len != pattern->as.list.len ||
      !is_atom(concrete->as.list.items[0])) {
    return false;
  }
  if (!atoms_equal(pattern->as.list.items[0], concrete->as.list.items[0])) {
    return false;
  }
  for (size_t i = 1; i < pattern->as.list.len; ++i) {
    if (!pattern_bind_match_anl(pattern->as.list.items[i],
                                concrete->as.list.items[i], params_inner,
                                binds, bind_count)) {
      return false;
    }
  }
  return true;
}

static const anl_sexpr *subst_gat_binding_anl(
    anl_ctx *ctx, const anl_impl_assoc_binding_entry *entry,
    const anl_sexpr *const *args, size_t arg_count) {
  if (entry == NULL) return NULL;
  if (entry->params_inner == NULL || entry->arity == 0u) return entry->type;
  if (arg_count != entry->arity) return NULL;
  return subst_type_expr(ctx, entry->type, entry->params_inner, args,
                         arg_count);
}

static bool find_impl_assoc_binding_anl(anl_ctx *ctx,
                                        const anl_sexpr *trait_name,
                                        const anl_sexpr *assoc_name,
                                        const anl_sexpr *self_type,
                                        const anl_sexpr *const *args,
                                        size_t arg_count,
                                        const anl_sexpr **out_type) {
  *out_type = NULL;
  for (size_t i = 0; i < ctx->impl_count; ++i) {
    const anl_sexpr *decl = ctx->impls[i];
    const anl_sexpr *tp_inner = NULL;
    const anl_sexpr *in_trait = NULL;
    const anl_sexpr *target = NULL;
    size_t method_start = 0;
    if (!impl_header_parse_anl(decl, &tp_inner, &in_trait, &target,
                               &method_start)) {
      continue;
    }
    if (tp_inner != NULL || !atoms_equal(in_trait, trait_name)) continue;
    if (!sexpr_equal(target, self_type)) continue;
    anl_impl_assoc_binding_entry entry;
    if (impl_find_assoc_binding_entry_anl(decl, method_start, assoc_name,
                                          &entry)) {
      if (entry.arity != arg_count) continue;
      const anl_sexpr *sub =
          subst_gat_binding_anl(ctx, &entry, args, arg_count);
      if (sub == NULL) return false;
      *out_type = sub;
      return true;
    }
  }
  for (size_t i = 0; i < ctx->impl_count; ++i) {
    const anl_sexpr *decl = ctx->impls[i];
    const anl_sexpr *tp_inner = NULL;
    const anl_sexpr *in_trait = NULL;
    const anl_sexpr *target = NULL;
    size_t method_start = 0;
    if (!impl_header_parse_anl(decl, &tp_inner, &in_trait, &target,
                               &method_start)) {
      continue;
    }
    if (tp_inner == NULL || !atoms_equal(in_trait, trait_name)) continue;
    if (!is_list(tp_inner) || tp_inner->as.list.len == 0u ||
        tp_inner->as.list.len > 32u) {
      continue;
    }
    const anl_sexpr *binds[32];
    memset(binds, 0, sizeof(binds));
    if (!pattern_bind_match_anl(target, self_type, tp_inner, binds,
                                tp_inner->as.list.len)) {
      continue;
    }
    bool all_bound = true;
    for (size_t k = 0; k < tp_inner->as.list.len; ++k) {
      if (binds[k] == NULL) {
        all_bound = false;
        break;
      }
    }
    if (!all_bound) continue;
    anl_impl_assoc_binding_entry entry;
    if (!impl_find_assoc_binding_entry_anl(decl, method_start, assoc_name,
                                           &entry)) {
      continue;
    }
    if (entry.arity != arg_count) continue;
    const anl_sexpr *sub = subst_type_expr(
        ctx, entry.type, tp_inner, binds, tp_inner->as.list.len);
    if (sub == NULL) return false;
    if (entry.params_inner != NULL && entry.arity != 0u) {
      sub = subst_type_expr(ctx, sub, entry.params_inner, args, arg_count);
      if (sub == NULL) return false;
    }
    *out_type = sub;
    return true;
  }
  return true;
}

static const anl_sexpr *normalize_type_projection_anl(anl_ctx *ctx,
                                                     const anl_sexpr *t,
                                                     size_t depth) {
  if (t == NULL) return NULL;
  if (depth > 32u) return t;
  if (!is_list(t) || t->as.list.len == 0u || !is_atom(t->as.list.items[0])) {
    if (is_list(t)) {
      const anl_sexpr **out = (const anl_sexpr **)anl_arena_alloc(
          ctx->arena, t->as.list.len * sizeof(anl_sexpr *),
          _Alignof(anl_sexpr *));
      if (out == NULL) {
        ctx->oom = true;
        ctx->failed = true;
        return NULL;
      }
      bool changed = false;
      for (size_t i = 0; i < t->as.list.len; ++i) {
        out[i] = normalize_type_projection_anl(ctx, t->as.list.items[i],
                                               depth);
        if (out[i] == NULL) return NULL;
        if (out[i] != t->as.list.items[i]) changed = true;
      }
      if (!changed) return t;
      return new_type_list(ctx, t, t->as.list.len, out);
    }
    return t;
  }
  const anl_sexpr *head = t->as.list.items[0];
  if (atom_is(head, "assoc-type")) {
    if (t->as.list.len < 4u || !is_atom(t->as.list.items[1]) ||
        !is_atom(t->as.list.items[2])) {
      return t;
    }
    const anl_sexpr *ptrait = find_trait_decl_anl(ctx, t->as.list.items[1]);
    if (ptrait == NULL) return t;
    const anl_sexpr *adecl =
        trait_find_assoc_decl_anl(ptrait, t->as.list.items[2]);
    if (adecl == NULL) return t;
    const size_t arity = trait_assoc_arity_anl(adecl);
    const size_t got = t->as.list.len - 4u;
    if (got != arity) return t;
    const anl_sexpr *self_t = normalize_type_projection_anl(
        ctx, t->as.list.items[3], depth + 1u);
    if (self_t == NULL) return NULL;
    if (type_expr_mentions_params(self_t, ctx->cur_type_params)) return t;
    const anl_sexpr *args[32];
    if (got > 32u) return t;
    for (size_t i = 0; i < got; ++i) {
      args[i] = normalize_type_projection_anl(
          ctx, t->as.list.items[4u + i], depth + 1u);
      if (args[i] == NULL) return NULL;
      if (type_expr_mentions_params(args[i], ctx->cur_type_params)) return t;
    }
    const anl_sexpr *binding = NULL;
    if (!find_impl_assoc_binding_anl(ctx, t->as.list.items[1],
                                     t->as.list.items[2], self_t, args, got,
                                     &binding)) {
      return NULL;
    }
    if (binding == NULL) return t;
    return normalize_type_projection_anl(ctx, binding, depth + 1u);
  }
  const anl_sexpr **out = (const anl_sexpr **)anl_arena_alloc(
      ctx->arena, t->as.list.len * sizeof(anl_sexpr *),
      _Alignof(anl_sexpr *));
  if (out == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return NULL;
  }
  bool changed = false;
  out[0] = head;
  for (size_t i = 1u; i < t->as.list.len; ++i) {
    out[i] = normalize_type_projection_anl(ctx, t->as.list.items[i], depth);
    if (out[i] == NULL) return NULL;
    if (out[i] != t->as.list.items[i]) changed = true;
  }
  if (!changed) return t;
  return new_type_list(ctx, t, t->as.list.len, out);
}

static bool sexpr_contains_assoc_atom_anl(const anl_ctx *ctx,
                                         const anl_sexpr *t) {
  if (t == NULL) return false;
  if (is_atom(t)) return ctx_assoc_contains(ctx, t);
  if (!is_list(t)) return false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (sexpr_contains_assoc_atom_anl(ctx, t->as.list.items[i])) return true;
  }
  return false;
}

static bool assoc_self_is_symbolic(anl_ctx *ctx, const anl_sexpr *self_type) {
  if (self_type == NULL) return true;
  if (sexpr_contains_atom_anl(self_type, "Self")) return true;
  if (type_expr_mentions_params(self_type, ctx->cur_type_params)) return true;
  return sexpr_contains_assoc_atom_anl(ctx, self_type);
}

static bool type_contains_assoc_projection_anl(const anl_sexpr *t) {
  if (t == NULL) return false;
  if (is_list(t) && t->as.list.len >= 4u && is_atom(t->as.list.items[0]) &&
      atom_is(t->as.list.items[0], "assoc-type")) {
    return true;
  }
  if (is_list(t)) {
    for (size_t i = 0; i < t->as.list.len; ++i) {
      if (type_contains_assoc_projection_anl(t->as.list.items[i])) return true;
    }
  }
  return false;
}

static bool type_contains_short_assoc_projection_anl(const anl_ctx *ctx,
                                                      const anl_sexpr *t) {
  if (t == NULL) return false;
  if (is_list(t) && t->as.list.len >= 2u && is_atom(t->as.list.items[0]) &&
      ctx_assoc_contains(ctx, t->as.list.items[0])) {
    const anl_sexpr *adecl = ctx_assoc_decl(ctx, t->as.list.items[0]);
    if (adecl != NULL && trait_assoc_arity_anl(adecl) > 0u) return true;
  }
  if (is_list(t)) {
    for (size_t i = 0; i < t->as.list.len; ++i) {
      if (type_contains_short_assoc_projection_anl(ctx,
                                                   t->as.list.items[i])) {
        return true;
      }
    }
  }
  return false;
}

/* Resolve a GAT projection `(assoc-type TRAIT ITEM SELF ARG...)` in a
 * concrete frontend type context; returns false only on OOM. When no matching
 * binding is known, keeps the symbolic projection form. */
static const anl_sexpr *resolve_assoc_projection_anl(
    anl_ctx *ctx, const anl_sexpr *trait_name, const anl_sexpr *assoc_name,
    const anl_sexpr *self_type, const anl_sexpr *const *args,
    size_t arg_count, const anl_sexpr *like) {
  const anl_sexpr *binding = NULL;
  if (!find_impl_assoc_binding_anl(ctx, trait_name, assoc_name, self_type,
                                   args, arg_count, &binding)) {
    return NULL;
  }
  if (binding != NULL) {
    return normalize_type_projection_anl(ctx, binding, 0u);
  }
  const anl_sexpr *op = new_type_atom_like(ctx, "assoc-type", like);
  if (op == NULL) return NULL;
  const size_t len = 4u + arg_count;
  const anl_sexpr **parts = (const anl_sexpr **)anl_arena_alloc(
      ctx->arena, len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (parts == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return NULL;
  }
  parts[0] = op;
  parts[1] = trait_name;
  parts[2] = assoc_name;
  parts[3] = self_type;
  for (size_t i = 0; i < arg_count; ++i) parts[4u + i] = args[i];
  return new_type_list(ctx, like, len, parts);
}

static const anl_sexpr *assoc_subst_type_anl(anl_ctx *ctx,
                                             const anl_sexpr *trait_decl,
                                             const anl_sexpr *trait_name,
                                             const anl_sexpr *t,
                                             const anl_sexpr *self_type,
                                             bool symbolic) {
  if (t == NULL) return NULL;
  if (is_atom(t)) {
    const anl_sexpr *adecl = trait_find_assoc_decl_anl(trait_decl, t);
    if (adecl == NULL) return t;
    const size_t arity = trait_assoc_arity_anl(adecl);
    if (arity > 0u) {
      if (symbolic && ctx->cur_trait_name != NULL &&
          atoms_equal(ctx->cur_trait_name, trait_name) &&
          ctx_assoc_contains(ctx, t)) {
        return t;
      }
      return resolve_assoc_projection_anl(ctx, trait_name, t, self_type, NULL,
                                          0u, t);
    }
    if (!symbolic) {
      const anl_sexpr *binding = NULL;
      if (!find_impl_assoc_binding_anl(ctx, trait_name, t, self_type, NULL,
                                       0u, &binding)) {
        return NULL;
      }
      if (binding != NULL) return binding;
    } else if (ctx->cur_trait_name != NULL &&
               atoms_equal(ctx->cur_trait_name, trait_name) &&
               ctx_assoc_contains(ctx, t)) {
      return t;
    }
    const anl_sexpr *head = new_type_atom_like(ctx, "assoc-type", t);
    if (head == NULL) return NULL;
    const anl_sexpr *parts[4] = {head, trait_name, t, self_type};
    return new_type_list(ctx, t, 4u, parts);
  }
  if (!is_list(t) || t->as.list.len == 0u) return t;
  const anl_sexpr *head = t->as.list.items[0];
  if (is_atom(head) && atom_is(head, "assoc-type")) {
    if (symbolic) return t;
    if (t->as.list.len < 4u || !is_atom(t->as.list.items[1]) ||
        !is_atom(t->as.list.items[2])) {
      return t;
    }
    const anl_sexpr *ptrait = find_trait_decl_anl(ctx, t->as.list.items[1]);
    if (ptrait == NULL) return t;
    const anl_sexpr *adecl =
        trait_find_assoc_decl_anl(ptrait, t->as.list.items[2]);
    if (adecl == NULL) return t;
    const size_t arity = trait_assoc_arity_anl(adecl);
    const size_t got = t->as.list.len - 4u;
    if (got != arity) return t;
    const anl_sexpr *self_p = t->as.list.items[3];
    const anl_sexpr *resolved_self = assoc_subst_type_anl(
        ctx, trait_decl, trait_name, self_p, self_type, symbolic);
    if (resolved_self == NULL) return NULL;
    const anl_sexpr *arg_sub[32];
    if (got > 32u) return t;
    for (size_t i = 0; i < got; ++i) {
      arg_sub[i] = assoc_subst_type_anl(ctx, trait_decl, trait_name,
                                        t->as.list.items[4u + i], self_type,
                                        symbolic);
      if (arg_sub[i] == NULL) return NULL;
    }
    return resolve_assoc_projection_anl(ctx, t->as.list.items[1],
                                        t->as.list.items[2], resolved_self,
                                        arg_sub, got, t);
  }
  if (is_atom(head)) {
    const anl_sexpr *adecl = trait_find_assoc_decl_anl(trait_decl, head);
    const size_t arity = adecl != NULL ? trait_assoc_arity_anl(adecl) : 0u;
    if (arity > 0u && t->as.list.len - 1u == arity) {
      const anl_sexpr *arg_sub[32];
      if (arity > 32u) return t;
      for (size_t i = 0; i < arity; ++i) {
        arg_sub[i] = assoc_subst_type_anl(ctx, trait_decl, trait_name,
                                          t->as.list.items[i + 1u], self_type,
                                          symbolic);
        if (arg_sub[i] == NULL) return NULL;
      }
      if (symbolic && ctx->cur_trait_name != NULL &&
          atoms_equal(ctx->cur_trait_name, trait_name) &&
          ctx_assoc_contains(ctx, head)) {
        const anl_sexpr **parts = (const anl_sexpr **)anl_arena_alloc(
            ctx->arena, (arity + 1u) * sizeof(anl_sexpr *),
            _Alignof(anl_sexpr *));
        if (parts == NULL) {
          ctx->oom = true;
          ctx->failed = true;
          return NULL;
        }
        parts[0] = head;
        for (size_t i = 0; i < arity; ++i) parts[i + 1u] = arg_sub[i];
        return new_type_list(ctx, t, arity + 1u, parts);
      }
      return resolve_assoc_projection_anl(ctx, trait_name, head, self_type,
                                          arg_sub, arity, t);
    }
  }
  const anl_sexpr **out = (const anl_sexpr **)anl_arena_alloc(
      ctx->arena, t->as.list.len * sizeof(anl_sexpr *),
      _Alignof(anl_sexpr *));
  if (out == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return NULL;
  }
  bool changed = false;
  out[0] = head;
  for (size_t i = 1u; i < t->as.list.len; ++i) {
    const anl_sexpr *sub = assoc_subst_type_anl(ctx, trait_decl, trait_name,
                                                t->as.list.items[i],
                                                self_type, symbolic);
    if (sub == NULL) return NULL;
    out[i] = sub;
    if (sub != t->as.list.items[i]) changed = true;
  }
  if (!changed) return t;
  return new_type_list(ctx, t, t->as.list.len, out);
}

static bool bounds_has_obligation_anl(anl_ctx *ctx,
                                      const anl_sexpr *bounds_form,
                                      const anl_sexpr *trait_name,
                                      const anl_sexpr *type) {
  if (!is_list(bounds_form) ||
      (!is_form(bounds_form, "bounds") && !is_form(bounds_form, "where"))) {
    return false;
  }
  for (size_t i = 1; i < bounds_form->as.list.len; ++i) {
    const anl_sexpr *ob = bounds_form->as.list.items[i];
    if (is_list(ob) && ob->as.list.len == 2u &&
        is_atom(ob->as.list.items[0]) &&
        sexpr_equal(ob->as.list.items[1], type) &&
        trait_extends_or_equals_anl(ctx, ob->as.list.items[0], trait_name)) {
      return true;
    }
  }
  return false;
}

static bool lower_call_trait(anl_fn_gen *g, const anl_sexpr *expr,
                             const anl_sexpr **out_type, size_t *out_temp,
                             bool as_statement, anl_buf *defer_body) {
  anl_ctx *ctx = g->ctx;
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  if (len < 3u) {
    return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "call.trait must be (call.trait TRAIT METHOD ARG...)");
  }
  const anl_sexpr *trait_name = NULL;
  const anl_sexpr *explicit_self = NULL;
  if (is_atom(items[1])) {
    trait_name = items[1];
  } else if (is_list(items[1]) && items[1]->as.list.len == 2u &&
             is_atom(items[1]->as.list.items[0])) {
    trait_name = items[1]->as.list.items[0];
    explicit_self = items[1]->as.list.items[1];
  } else {
    return fail_code(ctx, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                     "call.trait target must be TRAIT or (TRAIT TYPE)");
  }
  const anl_sexpr *method_name = items[2];
  if (!is_ident_atom(method_name)) {
    return fail_code(ctx, method_name, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "call.trait method must be a method name");
  }
  const anl_sexpr *trait = find_trait_decl_anl(ctx, trait_name);
  if (trait == NULL) {
    return fail_fmt(ctx, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown trait %.*s",
                    (int)trait_name->as.atom.len, trait_name->as.atom.data);
  }
  const anl_sexpr *method = trait_find_method_anl(trait, method_name);
  if (method == NULL) {
    return fail_fmt(ctx, method_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown trait method %.*s.%.*s",
                    (int)trait_name->as.atom.len, trait_name->as.atom.data,
                    (int)method_name->as.atom.len, method_name->as.atom.data);
  }
  const anl_sexpr *mparams = fn_find_field_anl(method, "params");
  const anl_sexpr *mret = fn_find_field_anl(method, "ret");
  const anl_sexpr *meffects = fn_find_field_anl(method, "effects");
  const anl_sexpr *mregions = fn_find_field_anl(method, "regions");
  if (mparams == NULL || mret == NULL || mret->as.list.len != 2u ||
      meffects == NULL) {
    return fail(ctx, method, "malformed trait method signature");
  }
  const size_t param_count = mparams->as.list.len - 1u;
  const size_t arg_count = len - 3u;
  if (arg_count != param_count) {
    return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                     "call.trait argument count does not match trait method signature");
  }
  if (param_count > 32u) {
    return fail(ctx, expr, "too many call.trait arguments");
  }
  size_t temps[32];
  const anl_sexpr *arg_types[32];
  for (size_t i = 0; i < param_count; ++i) {
    if (!lower_expr(g, items[i + 3u], &arg_types[i], &temps[i])) {
      return false;
    }
    if (type_contains_borrow_mut_closure(ctx, arg_types[i], 0)) {
      return fail_code(ctx, items[i + 3u], ANL_DIAG_UNSUPPORTED, "TYPE",
                       "passing borrow-mut closures across functions is not "
                       "supported in this version");
    }
  }
  const anl_sexpr *self_type = explicit_self;
  if (self_type != NULL) {
    if (!validate_type_expr_flags(ctx, self_type, ctx->cur_type_params, false,
                                  false)) {
      return false;
    }
  } else {
    const anl_sexpr *inferred = NULL;
    for (size_t i = 0; i < param_count; ++i) {
      const anl_sexpr *param = mparams->as.list.items[i + 1u];
      if (!is_list(param) || param->as.list.len != 2u) {
        return fail(ctx, param, "malformed trait method parameter");
      }
      if (!infer_self_from_param_anl(param->as.list.items[1], arg_types[i],
                                     &inferred)) {
        return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "conflicting Self types in call.trait arguments");
      }
    }
    if (inferred == NULL) {
      return fail_code(
          ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
          "cannot infer Self for call.trait; use (call.trait (TRAIT TYPE) METHOD ...)");
    }
    self_type = inferred;
    if (!validate_type_expr_flags(ctx, self_type, ctx->cur_type_params, false,
                                  false)) {
      return false;
    }
  }
  if (ctx->cur_type_params != NULL &&
      type_expr_mentions_params(self_type, ctx->cur_type_params)) {
    const bool projection_self =
        type_contains_assoc_projection_anl(self_type) ||
        type_contains_short_assoc_projection_anl(ctx, self_type);
    if (!projection_self &&
        !bounds_has_obligation_anl(ctx, g->info->check_bounds_form, trait_name,
                                   self_type)) {
      const char *self_text = anl_type_text(ctx, self_type);
      const char *trait_text = anl_type_text(ctx, trait_name);
      if (self_text == NULL || trait_text == NULL) return false;
      return fail_fmt(ctx, expr, ANL_DIAG_E_TRAIT_BOUND, "TYPE",
                      "trait method %s.%.*s requires bound (%s %s)",
                      trait_text, (int)method_name->as.atom.len,
                      method_name->as.atom.data, trait_text, self_text);
    }
  }
  const bool has_regions = mregions != NULL && mregions->as.list.len > 1u;
  const bool assoc_symbolic = assoc_self_is_symbolic(ctx, self_type);
  anl_call_region_map rmap;
  memset(&rmap, 0, sizeof(rmap));
  for (size_t i = 0; i < param_count; ++i) {
    const anl_sexpr *param = mparams->as.list.items[i + 1u];
    const anl_sexpr *expected = subst_self_type_anl(
        ctx, param->as.list.items[1], self_type);
    if (expected == NULL) return false;
    expected = assoc_subst_type_anl(ctx, trait, trait_name, expected,
                                    self_type, assoc_symbolic);
    if (expected == NULL) return false;
    bool type_ok = true;
    if (type_contains_assoc_projection_anl(expected) ||
        type_contains_short_assoc_projection_anl(ctx, expected)) {
      type_ok = true;
    } else if (has_regions) {
      type_ok = type_match_regions_frontend(arg_types[i], expected, mregions,
                                            &rmap);
    } else {
      type_ok = type_assignable_expr(arg_types[i], expected);
    }
    if (!type_ok) {
      return fail_code(ctx, items[i + 3u], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "call.trait argument type mismatch");
    }
  }
  const anl_sexpr *ret_type = subst_self_type_anl(
      ctx, mret->as.list.items[1], self_type);
  if (ret_type == NULL) return false;
  ret_type = assoc_subst_type_anl(ctx, trait, trait_name, ret_type,
                                  self_type, assoc_symbolic);
  if (ret_type == NULL) return false;
  if (has_regions && rmap.count > 0u) {
    ret_type = subst_regions_frontend(ctx, ret_type, &rmap);
    if (ret_type == NULL) return false;
  }
  if (as_statement && !type_is_unit_expr(ret_type)) {
    if (defer_body != NULL) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "ANL",
                       "defer expression must have unit type");
    }
    return fail(ctx, expr, "non-unit call.trait result must be used");
  }
  if (!as_statement && type_is_unit_expr(ret_type)) {
    return fail(ctx, expr, "unit call.trait cannot be used as an expression");
  }
  anl_buf line;
  anl_buf_init(&line);
  bool ok = true;
  size_t result = 0;
  if (as_statement) {
    ok = emit_str(ctx, &line, "(call.trait (") &&
         write_sexpr(ctx, &line, trait_name) &&
         emit_str(ctx, &line, " ") &&
         write_core_type(ctx, &line, self_type) &&
         emit_str(ctx, &line, ") ") &&
         write_sexpr(ctx, &line, method_name);
  } else {
    result = g->temp_counter++;
    ok = emitf(ctx, &line, "(let %%%zu (call.trait (", result) &&
         write_sexpr(ctx, &line, trait_name) &&
         emit_str(ctx, &line, " ") &&
         write_core_type(ctx, &line, self_type) &&
         emit_str(ctx, &line, ") ") &&
         write_sexpr(ctx, &line, method_name);
  }
  for (size_t i = 0; ok && i < param_count; ++i) {
    ok = emitf(ctx, &line, " %%%zu", temps[i]);
  }
  ok = ok && emit_str(ctx, &line, as_statement ? ")" : "))");
  if (ok && defer_body != NULL) {
    ok = defer_body_append(g, defer_body, &line);
    anl_buf_free(&line);
    return ok;
  }
  if (!ok ||
      !anl_buf_append(&g->blocks[g->current_block].code, "          ", 10) ||
      !anl_buf_append(&g->blocks[g->current_block].code, line.data,
                     line.len) ||
      !block_line_end(g)) {
    anl_buf_free(&line);
    ctx->oom = true;
    ctx->failed = true;
    return false;
  }
  anl_buf_free(&line);
  if (!as_statement) {
    *out_type = ret_type;
    *out_temp = result;
  }
  return true;
}

static bool lower_const_trait(anl_fn_gen *g, const anl_sexpr *expr,
                              const anl_sexpr **out_type, size_t *out_temp) {
  anl_ctx *ctx = g->ctx;
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  if (len != 3u) {
    return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "const.trait must be (const.trait (TRAIT TYPE) NAME)");
  }
  const anl_sexpr *target = items[1];
  if (!is_list(target) || target->as.list.len != 2u ||
      !is_atom(target->as.list.items[0])) {
    return fail_code(ctx, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "const.trait target must be (TRAIT TYPE)");
  }
  const anl_sexpr *trait_name = target->as.list.items[0];
  const anl_sexpr *self_type = target->as.list.items[1];
  const anl_sexpr *const_name = items[2];
  if (!is_type_name_atom_anl(const_name)) {
    return fail_code(ctx, const_name, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "const.trait name must be an associated const name");
  }
  const anl_sexpr *trait = find_trait_decl_anl(ctx, trait_name);
  if (trait == NULL) {
    return fail_fmt(ctx, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown trait %.*s",
                    (int)trait_name->as.atom.len, trait_name->as.atom.data);
  }
  const anl_sexpr *decl = trait_find_assoc_const_decl_anl(trait, const_name);
  if (decl == NULL) {
    return fail_fmt(ctx, const_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown associated const %.*s.%.*s",
                    (int)trait_name->as.atom.len, trait_name->as.atom.data,
                    (int)const_name->as.atom.len, const_name->as.atom.data);
  }
  if (!validate_type_expr_flags(ctx, self_type, ctx->cur_type_params, false,
                                false)) {
    return false;
  }
  if (ctx->cur_type_params != NULL &&
      type_expr_mentions_params(self_type, ctx->cur_type_params)) {
    bool self_impl = ctx->cur_impl_trait != NULL &&
                     ctx->cur_impl_target != NULL &&
                     atoms_equal(ctx->cur_impl_trait, trait_name) &&
                     sexpr_equal(ctx->cur_impl_target, self_type);
    const bool projection_self =
        type_contains_assoc_projection_anl(self_type) ||
        type_contains_short_assoc_projection_anl(ctx, self_type);
    if (!self_impl && !projection_self &&
        !bounds_has_obligation_anl(ctx, g->info->check_bounds_form, trait_name,
                                   self_type)) {
      const char *self_text = anl_type_text(ctx, self_type);
      const char *trait_text = anl_type_text(ctx, trait_name);
      if (self_text == NULL || trait_text == NULL) return false;
      return fail_fmt(ctx, expr, ANL_DIAG_E_TRAIT_BOUND, "TYPE",
                      "associated const %s.%.*s requires bound (%s %s)",
                      trait_text, (int)const_name->as.atom.len,
                      const_name->as.atom.data, trait_text, self_text);
    }
  }
  const anl_sexpr *decl_type = decl->as.list.items[3];
  const size_t result = g->temp_counter++;
  anl_buf line;
  anl_buf_init(&line);
  bool ok = emitf(ctx, &line, "(let %%%zu (assoc-const ", result) &&
             write_sexpr(ctx, &line, trait_name) &&
             emit_str(ctx, &line, " ") &&
             write_sexpr(ctx, &line, const_name) &&
             emit_str(ctx, &line, " ") &&
             write_core_type(ctx, &line, self_type) &&
             emit_str(ctx, &line, "))");
  if (!ok ||
      !anl_buf_append(&g->blocks[g->current_block].code, "          ", 10) ||
      !anl_buf_append(&g->blocks[g->current_block].code, line.data,
                     line.len) ||
      !block_line_end(g)) {
    anl_buf_free(&line);
    ctx->oom = true;
    ctx->failed = true;
    return false;
  }
  anl_buf_free(&line);
  *out_type = decl_type;
  *out_temp = result;
  return true;
}

static const anl_sexpr *make_atom_copy(anl_fn_gen *g, const char *text,
                                      size_t len) {
  char *copy = (char *)anl_arena_alloc(g->ctx->arena, len + 1u, 1);
  anl_sexpr *atom = (anl_sexpr *)anl_arena_alloc(
      g->ctx->arena, sizeof(anl_sexpr), _Alignof(anl_sexpr));
  if (copy == NULL || atom == NULL) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return NULL;
  }
  memcpy(copy, text, len);
  copy[len] = '\0';
  memset(atom, 0, sizeof(*atom));
  atom->kind = ANL_SEXPR_ATOM;
  atom->as.atom.data = copy;
  atom->as.atom.len = len;
  return atom;
}

static anl_sexpr *make_list_copy(anl_fn_gen *g, size_t len,
                                 const anl_sexpr *const *items) {
  anl_sexpr *node = (anl_sexpr *)anl_arena_alloc(
      g->ctx->arena, sizeof(anl_sexpr), _Alignof(anl_sexpr));
  anl_sexpr **copy = (anl_sexpr **)anl_arena_alloc(
      g->ctx->arena, (len > 0 ? len : 1u) * sizeof(anl_sexpr *),
      _Alignof(anl_sexpr *));
  if (node == NULL || copy == NULL) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return NULL;
  }
  memset(node, 0, sizeof(*node));
  node->kind = ANL_SEXPR_LIST;
  node->as.list.items = copy;
  node->as.list.len = len;
  for (size_t i = 0; i < len; ++i) {
    copy[i] = (anl_sexpr *)items[i];
  }
  return node;
}

static const anl_sexpr *make_fn_type_from_info(anl_fn_gen *g,
                                               const anl_fn_info *info) {
  const size_t param_count = info->params->as.list.len - 1u;
  const anl_sexpr **pitems = (const anl_sexpr **)anl_arena_alloc(
      g->ctx->arena, (param_count + 1u) * sizeof(anl_sexpr *),
      _Alignof(anl_sexpr *));
  if (pitems == NULL) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return NULL;
  }
  const anl_sexpr *params_head = make_atom_copy(g, "params", 6);
  const anl_sexpr *fn_head = make_atom_copy(g, "fn", 2);
  if (params_head == NULL || fn_head == NULL) {
    return NULL;
  }
  pitems[0] = params_head;
  for (size_t i = 0; i < param_count; ++i) {
    const anl_sexpr *param = info->params->as.list.items[i + 1u];
    if (!is_list(param) || param->as.list.len != 2) {
      fail(g->ctx, param, "invalid function parameter");
      return NULL;
    }
    pitems[i + 1u] = param->as.list.items[1];
  }
  const anl_sexpr *params_form = make_list_copy(g, param_count + 1u, pitems);
  if (params_form == NULL) {
    return NULL;
  }
  const anl_sexpr *fitems[4] = {fn_head, params_form, info->ret_form,
                                info->effects};
  return make_list_copy(g, 4, fitems);
}

static bool fn_type_parts(const anl_sexpr *t, const anl_sexpr **params_form,
                          const anl_sexpr **ret_type) {
  if (!is_fn_type_form(t) ||
      (t->as.list.len != 4 && t->as.list.len != 5)) {
    return false;
  }
  const anl_sexpr *params = t->as.list.items[1];
  const anl_sexpr *ret = t->as.list.items[2];
  const anl_sexpr *effects = t->as.list.items[3];
  if (!is_form(params, "params") || !is_form(ret, "ret") ||
      ret->as.list.len != 2 || !is_form(effects, "effects")) {
    return false;
  }
  *params_form = params;
  *ret_type = ret->as.list.items[1];
  return true;
}

static bool emit_line_buf(anl_fn_gen *g, anl_buf *line);

static const anl_sexpr *make_closure_lift_name(anl_ctx *ctx,
                                              const anl_sexpr *at) {
  static const char hex[] = "0123456789abcdef";
  char buf[512];
  size_t n = 0;
  const char *prefix = "anl_closure_";
  for (size_t i = 0; prefix[i] != '\0' && n + 1u < sizeof(buf); ++i) {
    buf[n++] = prefix[i];
  }
  const anl_sexpr *mn = ctx->module_name;
  if (mn != NULL && is_atom(mn)) {
    for (size_t i = 0; i < mn->as.atom.len; ++i) {
      unsigned char c = (unsigned char)mn->as.atom.data[i];
      if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
          (c >= '0' && c <= '9') || c == '_') {
        if (n + 1u >= sizeof(buf)) break;
        buf[n++] = (char)c;
      } else {
        if (n + 4u >= sizeof(buf)) break;
        buf[n++] = '_';
        buf[n++] = hex[(c >> 4) & 15u];
        buf[n++] = hex[c & 15u];
      }
    }
  } else {
    if (n + 1u < sizeof(buf)) buf[n++] = 'm';
  }
  if (n + 3u >= sizeof(buf)) {
    ctx->oom = true;
    ctx->failed = true;
    return NULL;
  }
  buf[n++] = '_';
  buf[n++] = '_';
  char num[32];
  int nn = snprintf(num, sizeof(num), "%zu", ctx->closure_counter);
  if (nn < 0 || (size_t)nn >= sizeof(num) || n + (size_t)nn >= sizeof(buf)) {
    ctx->oom = true;
    ctx->failed = true;
    return NULL;
  }
  memcpy(buf + n, num, (size_t)nn);
  n += (size_t)nn;
  buf[n] = '\0';
  const anl_sexpr *atom = new_type_atom_like(ctx, buf, at);
  if (atom != NULL) ctx->closure_counter += 1u;
  return atom;
}

static bool lower_closure_expr(anl_fn_gen *g, const anl_sexpr *expr,
                               const anl_sexpr **out_type, size_t *out_temp) {
  anl_ctx *ctx = g->ctx;
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  if (ctx->cur_type_params != NULL) {
    return fail_code(ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                     "generic closures are not supported in this version");
  }
  size_t pos = 1u;
  bool is_unsafe = false;
  if (pos < len && is_form(items[pos], "safety")) {
    const anl_sexpr *sf = items[pos];
    if (sf->as.list.len != 2u || !is_atom(sf->as.list.items[1]) ||
        !atom_is(sf->as.list.items[1], "unsafe")) {
      return fail_code(ctx, sf, ANL_DIAG_TYPE_INVALID, "ANL",
                       "malformed closure");
    }
    is_unsafe = anl_safety_form_is_unsafe(sf);
    pos += 1u;
  }
  if (pos < len && is_form(items[pos], "type-params")) {
    return fail_code(ctx, items[pos], ANL_DIAG_UNSUPPORTED, "TYPE",
                     "generic closures are not supported in this version");
  }
  if (pos < len && (is_form(items[pos], "regions") ||
                    is_form(items[pos], "outlives"))) {
    return fail_code(ctx, items[pos], ANL_DIAG_UNSUPPORTED, "TYPE",
                     "closure region parameters are not supported in this "
                     "version");
  }
  if (pos < len && is_form(items[pos], "export")) {
    return fail_code(ctx, items[pos], ANL_DIAG_UNSUPPORTED, "TYPE",
                     "closure export is not supported in this version");
  }
  if (len - pos < 4u || !is_form(items[pos], "params") ||
      !is_form(items[pos + 1u], "ret") ||
      items[pos + 1u]->as.list.len != 2u ||
      !is_form(items[pos + 2u], "effects") ||
      !is_form(items[pos + 3u], "captures")) {
    return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "ANL",
                     "malformed closure: expected params, ret, effects and "
                     "captures");
  }
  const anl_sexpr *params = items[pos];
  const anl_sexpr *ret_form = items[pos + 1u];
  const anl_sexpr *effects = items[pos + 2u];
  const anl_sexpr *captures_form = items[pos + 3u];
  const size_t body_start = pos + 4u;
  if (!validate_effects_form_anl(ctx, effects)) return false;
  for (size_t i = 1; i < params->as.list.len; ++i) {
    const anl_sexpr *param = params->as.list.items[i];
    if (!is_list(param) || param->as.list.len != 2u ||
        !is_atom(param->as.list.items[0]) ||
        !is_ident_atom(param->as.list.items[0])) {
      return fail_code(ctx, param, ANL_DIAG_TYPE_INVALID, "ANL",
                       "malformed closure parameter");
    }
    if (!validate_type_expr_flags(ctx, param->as.list.items[1],
                                  ctx->cur_type_params, false, false)) {
      return false;
    }
    if (!anl_safety_permits_rawptr(is_unsafe) &&
        type_involves_rawptr(ctx, param->as.list.items[1])) {
      return fail_code(ctx, param->as.list.items[1], ANL_DIAG_TYPE_INVALID,
                       "TYPE",
                       "raw pointer types are not allowed in closure types");
    }
    for (size_t j = 1; j < i; ++j) {
      if (atoms_equal(param->as.list.items[0],
                      params->as.list.items[j]->as.list.items[0])) {
        return fail_fmt(ctx, param->as.list.items[0],
                        ANL_DIAG_DUPLICATE_NAME, "NAME",
                        "duplicate closure parameter %.*s",
                        (int)param->as.list.items[0]->as.atom.len,
                        param->as.list.items[0]->as.atom.data);
      }
    }
  }
  if (!validate_type_expr_flags(ctx, ret_form->as.list.items[1],
                                ctx->cur_type_params, false, false)) {
    return false;
  }
  if (!anl_safety_permits_rawptr(is_unsafe) &&
      type_involves_rawptr(ctx, ret_form->as.list.items[1])) {
    return fail_code(ctx, ret_form->as.list.items[1], ANL_DIAG_TYPE_INVALID,
                     "TYPE",
                     "raw pointer types are not allowed in closure types");
  }
  if (ctx->closure_count >= ANL_MAX_CLOSURES) {
    return fail(ctx, expr, "too many closures");
  }
  anl_closure_task *task = &ctx->closures[ctx->closure_count];
  memset(task, 0, sizeof(*task));
  task->expr = expr;
  task->ret_form = ret_form;
  task->effects = effects;
  task->is_unsafe = is_unsafe;
  task->body_start = body_start;
  size_t cap_count = captures_form->as.list.len - 1u;
  if (cap_count > ANL_MAX_CLOSURE_CAPTURES) {
    return fail(ctx, captures_form, "too many closure captures");
  }
  if (is_unsafe && cap_count == 0u) {
    return fail_code(ctx, captures_form, ANL_DIAG_UNSUPPORTED, "TYPE",
                     "unsafe closures without captures are not supported in "
                     "this version");
  }
  size_t borrow_sources[ANL_MAX_CLOSURE_CAPTURES];
  bool borrow_sources_mut[ANL_MAX_CLOSURE_CAPTURES];
  size_t borrow_source_count = 0u;
  size_t borrow_region_counter = 0u;
  for (size_t i = 1; i < captures_form->as.list.len; ++i) {
    const anl_sexpr *cap = captures_form->as.list.items[i];
    const bool is_move_cap =
        is_list(cap) && cap->as.list.len == 2u &&
        is_atom(cap->as.list.items[0]) &&
        atom_is(cap->as.list.items[0], "move");
    const bool is_borrow_cap =
        is_list(cap) && cap->as.list.len == 2u &&
        is_atom(cap->as.list.items[0]) &&
        atom_is(cap->as.list.items[0], "borrow");
    const bool is_borrow_mut_cap =
        is_list(cap) && cap->as.list.len == 2u &&
        is_atom(cap->as.list.items[0]) &&
        atom_is(cap->as.list.items[0], "borrow-mut");
    const bool is_loan_cap = is_borrow_cap || is_borrow_mut_cap;
    if (is_atom(cap) || is_move_cap || is_loan_cap) {
      const anl_sexpr *cname = is_atom(cap) ? cap : cap->as.list.items[1];
      if (!is_atom(cname)) {
        return fail_code(ctx, cap, ANL_DIAG_TYPE_INVALID, "ANL",
                         "malformed closure capture");
      }
      anl_var *var = find_var(g, cname);
      if (var == NULL) {
        return fail_fmt(ctx, cap, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown closure capture %.*s",
                        (int)cname->as.atom.len, cname->as.atom.data);
      }
      for (size_t j = 0; j < task->capture_count; ++j) {
        if (atoms_equal(task->captures[j].name, cname)) {
          return fail_fmt(ctx, cap, ANL_DIAG_DUPLICATE_NAME, "NAME",
                          "duplicate closure capture %.*s",
                          (int)cname->as.atom.len, cname->as.atom.data);
        }
      }
      for (size_t j = 1; j < params->as.list.len; ++j) {
        if (atoms_equal(params->as.list.items[j]->as.list.items[0], cname)) {
          return fail_fmt(ctx, cap, ANL_DIAG_DUPLICATE_NAME, "NAME",
                          "duplicate closure capture %.*s",
                          (int)cname->as.atom.len, cname->as.atom.data);
        }
      }
      const bool nested_borrow_mut =
          is_borrow_mut_cap && g->closure_lift && var->is_borrow_mut_capture &&
          is_list(var->type) && var->type->as.list.len == 3u &&
          atom_is(var->type->as.list.items[0], "ref-mut");
      if (is_borrow_mut_cap && g->closure_lift && !nested_borrow_mut) {
        return fail_code(ctx, cap, ANL_DIAG_UNSUPPORTED, "TYPE",
                         "nested closure captures of borrow-mut closures are "
                         "not supported in this version");
      }
      if (var->is_borrow_mut_capture && !nested_borrow_mut) {
        return fail_code(ctx, cap, ANL_DIAG_UNSUPPORTED, "TYPE",
                         "nested closure captures of borrow-mut closures are "
                         "not supported in this version");
      }
      if (var->is_temp && !nested_borrow_mut) {
        return fail_code(ctx, cap, ANL_DIAG_UNSUPPORTED, "TYPE",
                         "closure captures of temporary bindings are not "
                         "supported in this version");
      }
      if (var->is_borrow_capture) {
        return fail_code(ctx, cap, ANL_DIAG_UNSUPPORTED, "TYPE",
                         "closure captures of borrowed references are not "
                         "supported in this version");
      }
      /* S3b-h: borrowing an `(own T)`/`(shared T)` handle captures the
       * handle's payload `T`, not the handle wrapper itself. */
      const bool handle_loan_capture =
          is_loan_cap && !nested_borrow_mut && is_list(var->type) &&
          var->type->as.list.len == 2u &&
          is_atom(var->type->as.list.items[0]) &&
          (atom_is(var->type->as.list.items[0], "own") ||
           atom_is(var->type->as.list.items[0], "shared"));
      const anl_sexpr *capture_type =
          handle_loan_capture ? var->type->as.list.items[1]
          : nested_borrow_mut ? var->type->as.list.items[2]
                              : var->type;
      const bool capture_closure_value =
          is_list(capture_type) && type_is_closure_expr(capture_type);
      /* S3b-g: a non-lift outer closure may move-capture a direct local
       * aggregate (struct field / enum payload / fixed array element) whose
       * type contains borrow-mut closures; the aggregate's transferred
       * exclusive loans live as long as the outer closure. Lift bodies and
       * non-move captures of such containers stay rejected. */
      const bool move_borrow_mut_container =
          is_move_cap && !g->closure_lift &&
          type_contains_borrow_mut_closure(ctx, capture_type, 0u);
      if (type_contains_borrow_mut_closure(ctx, capture_type, 0u) &&
          !move_borrow_mut_container &&
          !(is_move_cap && capture_closure_value)) {
        return fail_code(ctx, cap, ANL_DIAG_UNSUPPORTED, "TYPE",
                         "nested closure captures of borrow-mut closures are "
                         "not supported in this version");
      }
      if (g->closure_lift && is_move_cap && capture_closure_value &&
          type_contains_borrow_mut_closure(ctx, capture_type, 0u)) {
        return fail_code(ctx, cap, ANL_DIAG_UNSUPPORTED, "TYPE",
                         "nested closure captures of borrow-mut closures are "
                         "not supported in this version");
      }
      if (!is_loan_cap && var->is_copy_capture) {
        return fail_fmt(ctx, cap, ANL_DIAG_TYPE_INVALID, "ANL",
                        "cannot mutate copy capture %.*s",
                        (int)cname->as.atom.len, cname->as.atom.data);
      }
      if (!is_loan_cap && var->is_move_capture) {
        return fail_code(ctx, cap, ANL_DIAG_TYPE_INVALID, "ANL",
                         "cannot move out of owned closure capture; use set "
                         "or return a copied value");
      }
      if (!is_move_cap && !is_loan_cap && !type_is_copy_expr(var->type)) {
        return fail(ctx, cap,
                    "non-Copy capture requires explicit (move NAME), "
                    "(borrow NAME) or (borrow-mut NAME)");
      }
      if (!anl_safety_permits_rawptr(is_unsafe) &&
          type_involves_rawptr(ctx, capture_type)) {
        return fail_code(ctx, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "raw pointer types are not allowed in closure types");
      }
      if (!is_move_cap && var->consumed) {
        return fail_code(ctx, cap, ANL_DIAG_E_INIT_READ, "ANL",
                         "use of moved local");
      }
      if (is_loan_cap) {
        if (handle_loan_capture && is_borrow_mut_cap &&
            atom_is(var->type->as.list.items[0], "shared")) {
          return fail_code(ctx, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                           "cannot mutably borrow shared handle");
        }
        char rbuf[32];
        snprintf(rbuf, sizeof(rbuf), "r%zu", borrow_region_counter++);
        const anl_sexpr *region = new_type_atom_like(ctx, rbuf, expr);
        if (region == NULL) return false;
        const size_t source_index = (size_t)(var - g->vars);
        var->borrow_loan_count += 1u;
        if (is_borrow_mut_cap) var->borrow_mut_loan_count += 1u;
        task->captures[task->capture_count].name = cname;
        task->captures[task->capture_count].type = capture_type;
        task->captures[task->capture_count].is_move = false;
        task->captures[task->capture_count].is_borrow = is_borrow_cap;
        task->captures[task->capture_count].is_borrow_mut = is_borrow_mut_cap;
        task->captures[task->capture_count].is_nested_borrow_mut =
            nested_borrow_mut;
        task->captures[task->capture_count].region = region;
        task->captures[task->capture_count].source_var_index = source_index;
        borrow_sources[borrow_source_count] = source_index;
        borrow_sources_mut[borrow_source_count] = is_borrow_mut_cap;
        borrow_source_count += 1u;
        task->capture_count += 1u;
        continue;
      }
      if (is_move_cap && var->borrow_loan_count > 0u) {
        return fail_code(ctx, cap, ANL_DIAG_E_LOAN_CONFLICT, "ANL",
                         "place conflicts with an active loan");
      }
      if (is_move_cap && var->borrowed_source_count > 0u) {
        for (size_t bi = 0; bi < var->borrowed_source_count; ++bi) {
          if (borrow_source_count >= ANL_MAX_CLOSURE_CAPTURES) {
            return fail(ctx, cap, "too many closure captures");
          }
          borrow_sources[borrow_source_count] = var->borrowed_sources[bi];
          borrow_sources_mut[borrow_source_count] =
              var->borrowed_sources_mut[bi];
          borrow_source_count += 1u;
        }
        var->borrowed_source_count = 0u;
      }
      if (is_move_cap) var->consumed = true;
      task->captures[task->capture_count].name = cname;
      task->captures[task->capture_count].type = var->type;
      task->captures[task->capture_count].is_move = is_move_cap;
      task->captures[task->capture_count].is_borrow = false;
      task->captures[task->capture_count].region = NULL;
      task->captures[task->capture_count].source_var_index = (size_t)-1;
      task->capture_count += 1u;
      continue;
    }
    if (is_list(cap) && cap->as.list.len >= 1u &&
        is_atom(cap->as.list.items[0]) &&
        (atom_is(cap->as.list.items[0], "borrow") ||
         atom_is(cap->as.list.items[0], "borrow-mut"))) {
      return fail_code(ctx, cap, ANL_DIAG_TYPE_INVALID, "ANL",
                       "malformed closure capture");
    }
    if (is_list(cap) && cap->as.list.len >= 1u &&
        is_atom(cap->as.list.items[0]) &&
        atom_is(cap->as.list.items[0], "move")) {
      return fail_code(ctx, cap, ANL_DIAG_TYPE_INVALID, "ANL",
                       "malformed closure capture");
    }
    return fail_code(ctx, cap, ANL_DIAG_TYPE_INVALID, "ANL",
                     "malformed closure capture");
  }
  /* Build the normalized closure/fn type and lift signature. */
  const anl_sexpr *params_head = new_type_atom_like(ctx, "params", params);
  const anl_sexpr *ret_head = new_type_atom_like(ctx, "ret", ret_form);
  const anl_sexpr *effects_head = new_type_atom_like(ctx, "effects", effects);
  const anl_sexpr *fn_head = new_type_atom_like(ctx, "fn", expr);
  const anl_sexpr *closure_head = new_type_atom_like(ctx, "closure", expr);
  const anl_sexpr *captures_head = new_type_atom_like(ctx, "captures", captures_form);
  const anl_sexpr *copy_atom = new_type_atom_like(ctx, "copy", expr);
  const anl_sexpr *move_atom = new_type_atom_like(ctx, "move", expr);
  const anl_sexpr *borrow_atom = new_type_atom_like(ctx, "borrow", expr);
  const anl_sexpr *borrow_mut_atom =
      new_type_atom_like(ctx, "borrow-mut", expr);
  const anl_sexpr *safety_head = NULL;
  const anl_sexpr *unsafe_atom = NULL;
  const anl_sexpr *safety_form = NULL;
  if (is_unsafe) {
    safety_head = new_type_atom_like(ctx, "safety", expr);
    unsafe_atom = new_type_atom_like(ctx, "unsafe", expr);
    if (safety_head != NULL && unsafe_atom != NULL) {
      const anl_sexpr *safety_parts[2] = {safety_head, unsafe_atom};
      safety_form = new_type_list(ctx, expr, 2u, safety_parts);
    }
  }
  if (params_head == NULL || ret_head == NULL || effects_head == NULL ||
      fn_head == NULL || closure_head == NULL || captures_head == NULL ||
      copy_atom == NULL || move_atom == NULL || borrow_atom == NULL ||
      borrow_mut_atom == NULL || (is_unsafe && safety_form == NULL)) {
    return false;
  }
  const size_t pcount = params->as.list.len - 1u;
  const anl_sexpr **ptype_items = (const anl_sexpr **)anl_arena_alloc(
      ctx->arena, (pcount + 1u) * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (ptype_items == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return false;
  }
  ptype_items[0] = params_head;
  for (size_t i = 0; i < pcount; ++i) {
    ptype_items[i + 1u] = params->as.list.items[i + 1u]->as.list.items[1];
  }
  const anl_sexpr *params_type =
      new_type_list(ctx, params, pcount + 1u, ptype_items);
  const anl_sexpr **cap_type_items = (const anl_sexpr **)anl_arena_alloc(
      ctx->arena, (cap_count + 1u) * sizeof(anl_sexpr *),
      _Alignof(anl_sexpr *));
  if (cap_type_items == NULL || params_type == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return false;
  }
  cap_type_items[0] = captures_head;
  for (size_t i = 0; i < cap_count; ++i) {
    if (task->captures[i].is_borrow || task->captures[i].is_borrow_mut) {
      const anl_sexpr *parts3[3] = {
          task->captures[i].is_borrow_mut ? borrow_mut_atom : borrow_atom,
          task->captures[i].region, task->captures[i].type};
      cap_type_items[i + 1u] = new_type_list(ctx, expr, 3u, parts3);
    } else {
      const anl_sexpr *parts2[2] = {
          task->captures[i].is_move ? move_atom : copy_atom,
          task->captures[i].type};
      cap_type_items[i + 1u] = new_type_list(ctx, expr, 2u, parts2);
    }
    if (cap_type_items[i + 1u] == NULL) return false;
  }
  const anl_sexpr *captures_type =
      new_type_list(ctx, captures_form, cap_count + 1u, cap_type_items);
  const anl_sexpr *effects_form = effects;
  const anl_sexpr *regions_type_form = NULL;
  if (borrow_region_counter > 0u) {
    const anl_sexpr *regions_head = new_type_atom_like(ctx, "regions", expr);
    if (regions_head == NULL) return false;
    const anl_sexpr **reg_items = (const anl_sexpr **)anl_arena_alloc(
        ctx->arena, (borrow_region_counter + 1u) * sizeof(anl_sexpr *),
        _Alignof(anl_sexpr *));
    if (reg_items == NULL) {
      ctx->oom = true;
      ctx->failed = true;
      return false;
    }
    reg_items[0] = regions_head;
    size_t ri = 0u;
    for (size_t i = 0; i < cap_count; ++i) {
      if (task->captures[i].is_borrow || task->captures[i].is_borrow_mut) {
        reg_items[ri + 1u] = task->captures[i].region;
        ri += 1u;
      }
    }
    regions_type_form = new_type_list(ctx, expr, borrow_region_counter + 1u,
                                      reg_items);
    if (regions_type_form == NULL) return false;
    task->regions_form = regions_type_form;
  }
  if (cap_count > 0u) {
    if (cap_type_items == NULL || captures_type == NULL) return false;
    const anl_sexpr *env_head = new_type_atom_like(ctx, "capture-env", expr);
    if (env_head == NULL) return false;
    const anl_sexpr **env_items = (const anl_sexpr **)anl_arena_alloc(
        ctx->arena, (cap_count + 1u) * sizeof(anl_sexpr *),
        _Alignof(anl_sexpr *));
    if (env_items == NULL) {
      ctx->oom = true;
      ctx->failed = true;
      return false;
    }
    env_items[0] = env_head;
    for (size_t i = 0; i < cap_count; ++i) {
      env_items[i + 1u] = cap_type_items[i + 1u];
    }
    const anl_sexpr *env_type = new_type_list(ctx, expr, cap_count + 1u,
                                              env_items);
    if (env_type == NULL) return false;
    char envbuf[64];
    const anl_sexpr *env_name = NULL;
    for (size_t attempt = 0; attempt < 64u; ++attempt) {
      if (attempt == 0) {
        snprintf(envbuf, sizeof(envbuf), "closure_env");
      } else {
        snprintf(envbuf, sizeof(envbuf), "closure_env%zu", attempt);
      }
      env_name = new_type_atom_like(ctx, envbuf, expr);
      if (env_name == NULL) return false;
      bool used = false;
      for (size_t i = 1; i < params->as.list.len; ++i) {
        const anl_sexpr *pn = params->as.list.items[i]->as.list.items[0];
        if (pn->as.atom.len == env_name->as.atom.len &&
            memcmp(pn->as.atom.data, env_name->as.atom.data,
                   env_name->as.atom.len) == 0) {
          used = true;
          break;
        }
      }
      for (size_t i = 0; !used && i < task->capture_count; ++i) {
        const anl_sexpr *cn = task->captures[i].name;
        if (cn->as.atom.len == env_name->as.atom.len &&
            memcmp(cn->as.atom.data, env_name->as.atom.data,
                   env_name->as.atom.len) == 0) {
          used = true;
        }
      }
      if (!used) {
        snprintf(envbuf, sizeof(envbuf), "%.*s",
                 (int)env_name->as.atom.len, env_name->as.atom.data);
        break;
      }
    }
    if (env_name == NULL) return false;
    const anl_sexpr *env_pair_parts[2] = {env_name, env_type};
    const anl_sexpr *env_pair = new_type_list(ctx, expr, 2u, env_pair_parts);
    if (env_pair == NULL) return false;
    const anl_sexpr **lift_items = (const anl_sexpr **)anl_arena_alloc(
        ctx->arena, (params->as.list.len + 1u) * sizeof(anl_sexpr *),
        _Alignof(anl_sexpr *));
    if (lift_items == NULL) {
      ctx->oom = true;
      ctx->failed = true;
      return false;
    }
    lift_items[0] = new_type_atom_like(ctx, "params", params);
    if (lift_items[0] == NULL) return false;
    lift_items[1] = env_pair;
    for (size_t i = 1; i < params->as.list.len; ++i) {
      lift_items[i + 1u] = params->as.list.items[i];
    }
    task->params = new_type_list(ctx, params, params->as.list.len + 1u,
                                 lift_items);
    if (task->params == NULL) return false;
  } else {
    task->params = params;
  }
  const anl_sexpr *closure_type = NULL;
  if (cap_count == 0u) {
    const anl_sexpr *fn_parts[4] = {fn_head, params_type, ret_form, effects_form};
    closure_type = new_type_list(ctx, expr, 4u, fn_parts);
  } else {
    const anl_sexpr *cl_parts[7];
    size_t ci = 0u;
    cl_parts[ci++] = closure_head;
    if (safety_form != NULL) cl_parts[ci++] = safety_form;
    if (regions_type_form != NULL) cl_parts[ci++] = regions_type_form;
    cl_parts[ci++] = params_type;
    cl_parts[ci++] = ret_form;
    cl_parts[ci++] = effects_form;
    cl_parts[ci++] = captures_type;
    closure_type = new_type_list(ctx, expr, ci, cl_parts);
  }
  if (closure_type == NULL) return false;
  task->safety_form = safety_form;
  task->lift_name = make_closure_lift_name(ctx, expr);
  if (task->lift_name == NULL) return false;
  ctx->closure_count += 1u;
  if (cap_count == 0u) {
    const size_t t = g->temp_counter++;
    anl_buf line;
    anl_buf_init(&line);
    bool ok = emitf(ctx, &line, "(let %%%zu (fnref ", t) &&
               write_sexpr(ctx, &line, task->lift_name) &&
               emit_str(ctx, &line, "))");
    if (!ok || !emit_line_buf(g, &line)) {
      anl_buf_free(&line);
      return false;
    }
    *out_type = closure_type;
    *out_temp = t;
    return true;
  }
  const size_t env_temp = g->temp_counter++;
  anl_buf line;
  anl_buf_init(&line);
  bool ok = emitf(ctx, &line, "(let %%%zu (capture.env", env_temp);
  for (size_t i = 0; ok && i < cap_count; ++i) {
    anl_var *var = find_var(g, task->captures[i].name);
    if (var == NULL) {
      anl_buf_free(&line);
      return false;
    }
    if (task->captures[i].is_nested_borrow_mut) {
      ok = emit_str(ctx, &line, " (borrow-mut ") &&
           write_sexpr(ctx, &line, task->captures[i].region) &&
           emitf(ctx, &line, " (deref %%%zu))", var->temp_id);
    } else if (task->captures[i].is_borrow ||
               task->captures[i].is_borrow_mut) {
      ok = emit_str(ctx, &line,
                    task->captures[i].is_borrow_mut ? " (borrow-mut "
                                                    : " (borrow ") &&
           write_sexpr(ctx, &line, task->captures[i].region) &&
           emit_str(ctx, &line, " $") &&
           emit_append(ctx, &line, var->core_name->as.atom.data,
                       var->core_name->as.atom.len) &&
           emit_str(ctx, &line, ")");
    } else {
      ok = emit_str(ctx, &line,
                    task->captures[i].is_move ? " (move $" : " (copy $") &&
           emit_append(ctx, &line, var->core_name->as.atom.data,
                       var->core_name->as.atom.len) &&
           emit_str(ctx, &line, ")");
    }
  }
  ok = ok && emit_str(ctx, &line, "))");
  if (!ok || !emit_line_buf(g, &line)) {
    anl_buf_free(&line);
    return false;
  }
  const size_t ct = g->temp_counter++;
  anl_buf_init(&line);
  ok = emitf(ctx, &line, "(let %%%zu (closure.make %%%zu ", ct, env_temp) &&
       write_sexpr(ctx, &line, task->lift_name) &&
       emit_str(ctx, &line, "))");
  if (!ok || !emit_line_buf(g, &line)) {
    anl_buf_free(&line);
    return false;
  }
  if (borrow_source_count > 0u &&
      !record_temp_borrow(g, ct, borrow_sources, borrow_sources_mut,
                          borrow_source_count)) {
    return false;
  }
  (void)ret_head;
  (void)effects_head;
  *out_type = closure_type;
  *out_temp = ct;
  return true;
}

static bool lower_indirect_call(anl_fn_gen *g, const anl_sexpr *expr,
                                const anl_sexpr **out_type, size_t *out_temp,
                                bool as_statement, anl_buf *defer_body) {
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  if (len < 2) {
    return fail(g->ctx, expr, "call.fn requires a function value");
  }
  const anl_sexpr *ftype = NULL;
  size_t ftemp = 0;
  char closure_operand[256];
  size_t closure_operand_len = 0;
  bool have_callee = false;
  if (is_atom(items[1])) {
    anl_var *var = find_var(g, items[1]);
    if (var != NULL && type_is_closure_expr(var->type)) {
      ftype = var->type;
      int n = 0;
      if (var->is_temp) {
        n = snprintf(closure_operand, sizeof(closure_operand), "%%%zu",
                     var->temp_id);
      } else {
        n = snprintf(closure_operand, sizeof(closure_operand), "$%.*s",
                     (int)var->core_name->as.atom.len,
                     var->core_name->as.atom.data);
      }
      if (n <= 0 || (size_t)n >= sizeof(closure_operand)) {
        return fail(g->ctx, items[1], "closure binding name too long");
      }
      closure_operand_len = (size_t)n;
      have_callee = true;
    }
  } else if (is_list(items[1]) && is_form(items[1], "get") &&
             items[1]->as.list.len == 3u &&
             is_atom(items[1]->as.list.items[1]) &&
             is_atom(items[1]->as.list.items[2])) {
    anl_var *var = find_var(g, items[1]->as.list.items[1]);
    anl_type_app app;
    if (var != NULL && type_expr_app_info(var->type, &app)) {
      const anl_sexpr *decl = find_type_decl(g->ctx, app.name);
      const anl_sexpr *field_type = NULL;
      size_t field_index = 0;
      if (decl != NULL && find_type_field(decl, items[1]->as.list.items[2],
                                          &field_type, &field_index)) {
        (void)field_index;
        field_type = subst_type_for_decl(g->ctx, decl, var->type,
                                         field_type);
        if (field_type != NULL && type_is_closure_expr(field_type)) {
          ftype = field_type;
          int n = snprintf(closure_operand, sizeof(closure_operand),
                           "(field $%.*s %.*s)",
                           (int)var->core_name->as.atom.len,
                           var->core_name->as.atom.data,
                           (int)items[1]->as.list.items[2]->as.atom.len,
                           items[1]->as.list.items[2]->as.atom.data);
          if (n <= 0 || (size_t)n >= sizeof(closure_operand)) {
            return fail(g->ctx, items[1], "closure field operand too long");
          }
          closure_operand_len = (size_t)n;
          have_callee = true;
        }
      }
    }
  }
  if (!have_callee) {
    if (!lower_expr(g, items[1], &ftype, &ftemp)) {
      return false;
    }
  }
  const bool closure_callee = type_is_closure_expr(ftype);
  if (closure_callee) {
    const anl_sexpr *params = NULL;
    const anl_sexpr *ret_form = NULL;
    if (!closure_type_parts(ftype, &params, &ret_form, NULL)) {
      return fail(g->ctx, items[1], "malformed closure type in call.fn");
    }
    const anl_sexpr *ret_type = ret_form->as.list.items[1];
    const size_t param_count = params->as.list.len - 1u;
    if (len - 2u != param_count) {
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "ANL",
                       "call.fn argument count mismatch");
    }
    if (as_statement && !type_is_unit_expr(ret_type)) {
      if (defer_body != NULL) {
        return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "ANL",
                         "defer expression must have unit type");
      }
      return fail(g->ctx, expr, "non-unit call.fn result must be used");
    }
    if (!as_statement && type_is_unit_expr(ret_type)) {
      return fail(g->ctx, expr, "unit call.fn cannot be used as an expression");
    }
    if (param_count > 32u) {
      return fail(g->ctx, expr, "too many call.fn arguments");
    }
    size_t temps[32];
    for (size_t i = 0; i < param_count; ++i) {
      const anl_sexpr *arg_type = NULL;
      if (!lower_expr(g, items[i + 2u], &arg_type, &temps[i])) {
        return false;
      }
      if (reject_nested_borrow_mut_call_arg(g->ctx, arg_type,
                                            items[i + 2u])) {
        return false;
      }
      const anl_sexpr *param_type = params->as.list.items[i + 1u];
      if (!sexpr_equal(arg_type, param_type)) {
        return fail_code(g->ctx, items[i + 2u], ANL_DIAG_TYPE_MISMATCH, "ANL",
                         "call.fn argument type mismatch");
      }
    }
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0 &&
                             anl_closure_type_is_unsafe(ftype);
    anl_buf line;
    anl_buf_init(&line);
    bool ok = true;
    if (as_statement) {
      ok = emit_str(g->ctx, &line,
                    wrap_unsafe ? "(unsafe (call.closure " : "(call.closure ");
      if (ok) {
        if (have_callee) {
          ok = emit_append(g->ctx, &line, closure_operand,
                           closure_operand_len);
        } else {
          ok = emitf(g->ctx, &line, "%%%zu", ftemp);
        }
      }
      for (size_t i = 0; ok && i < param_count; ++i) {
        ok = emitf(g->ctx, &line, " %%%zu", temps[i]);
      }
      ok = ok && emit_str(g->ctx, &line, wrap_unsafe ? "))" : ")");
    } else {
      const size_t result = g->temp_counter++;
      ok = emitf(g->ctx, &line,
                 wrap_unsafe ? "(let %%%zu (unsafe (call.closure "
                             : "(let %%%zu (call.closure ",
                 result);
      if (ok) {
        if (have_callee) {
          ok = emit_append(g->ctx, &line, closure_operand,
                           closure_operand_len);
        } else {
          ok = emitf(g->ctx, &line, "%%%zu", ftemp);
        }
      }
      for (size_t i = 0; ok && i < param_count; ++i) {
        ok = emitf(g->ctx, &line, " %%%zu", temps[i]);
      }
      ok = ok && emit_str(g->ctx, &line, wrap_unsafe ? ")))" : "))");
      if (ok) {
        *out_type = ret_type;
        *out_temp = result;
      }
    }
    if (!ok) {
      anl_buf_free(&line);
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    if (defer_body != NULL) {
      ok = defer_body_append(g, defer_body, &line);
      anl_buf_free(&line);
      return ok;
    }
    if (!emit_line_buf(g, &line)) return false;
    if (!have_callee && closure_callee) {
      if (!emit_block_line(g, "(closure.drop %%%zu)", ftemp)) {
        return false;
      }
      release_temp_borrows(g, ftemp);
    }
    for (size_t i = 0; i < param_count; ++i) {
      release_temp_borrows(g, temps[i]);
    }
    return true;
  }
  if (!is_fn_type_form(ftype)) {
    return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "ANL",
                     "call.fn requires a function value");
  }
  const anl_sexpr *params = NULL;
  const anl_sexpr *ret_type = NULL;
  if (!fn_type_parts(ftype, &params, &ret_type)) {
    return fail(g->ctx, items[1], "malformed function type in call.fn");
  }
  const size_t param_count = params->as.list.len - 1u;
  if (len - 2u != param_count) {
    return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "ANL",
                     "call.fn argument count mismatch");
  }
  if (as_statement && !type_is_unit_expr(ret_type)) {
    if (defer_body != NULL) {
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "ANL",
                       "defer expression must have unit type");
    }
    return fail(g->ctx, expr, "non-unit call.fn result must be used");
  }
  if (!as_statement && type_is_unit_expr(ret_type)) {
    return fail(g->ctx, expr, "unit call.fn cannot be used as an expression");
  }
  if (param_count > 32u) {
    return fail(g->ctx, expr, "too many call.fn arguments");
  }
  size_t temps[32];
  for (size_t i = 0; i < param_count; ++i) {
    const anl_sexpr *arg_type = NULL;
    if (!lower_expr(g, items[i + 2u], &arg_type, &temps[i])) {
      return false;
    }
    if (reject_nested_borrow_mut_call_arg(g->ctx, arg_type,
                                          items[i + 2u])) {
      return false;
    }
    const anl_sexpr *param_type = params->as.list.items[i + 1u];
    if (!sexpr_equal(arg_type, param_type)) {
      return fail_code(g->ctx, items[i + 2u], ANL_DIAG_TYPE_MISMATCH, "ANL",
                       "call.fn argument type mismatch");
    }
  }
  anl_buf line;
  anl_buf_init(&line);
  bool ok = true;
  if (as_statement) {
    ok = emitf(g->ctx, &line, "(call.indirect %%%zu", ftemp);
    for (size_t i = 0; ok && i < param_count; ++i) {
      ok = emitf(g->ctx, &line, " %%%zu", temps[i]);
    }
    ok = ok && emit_str(g->ctx, &line, ")");
  } else {
    const size_t result = g->temp_counter++;
    ok = emitf(g->ctx, &line, "(let %%%zu (call.indirect %%%zu", result,
               ftemp);
    for (size_t i = 0; ok && i < param_count; ++i) {
      ok = emitf(g->ctx, &line, " %%%zu", temps[i]);
    }
    ok = ok && emit_str(g->ctx, &line, "))");
    if (ok) {
      *out_type = ret_type;
      *out_temp = result;
    }
  }
  if (!ok) {
    anl_buf_free(&line);
    g->ctx->oom = true;
    g->ctx->failed = true;
    return false;
  }
  if (defer_body != NULL) {
    ok = defer_body_append(g, defer_body, &line);
    anl_buf_free(&line);
    return ok;
  }
  if (!emit_line_buf(g, &line)) return false;
  for (size_t i = 0; i < param_count; ++i) {
    release_temp_borrows(g, temps[i]);
  }
  return true;
}

static bool emit_line_buf(anl_fn_gen *g, anl_buf *line) {
  bool ok = anl_buf_append(&g->blocks[g->current_block].code, "          ", 10) &&
            anl_buf_append(&g->blocks[g->current_block].code, line->data,
                          line->len) &&
            block_line_end(g);
  anl_buf_free(line);
  if (!ok) {
    g->ctx->oom = true;
    g->ctx->failed = true;
  }
  return ok;
}

static bool lower_dyn_make(anl_fn_gen *g, const anl_sexpr *expr,
                           const anl_sexpr **out_type, size_t *out_temp) {
  anl_ctx *ctx = g->ctx;
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  if (len != 3u || !is_atom(items[1]) ||
      !is_type_name_atom_anl(items[1])) {
    return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "dyn.make must be (dyn.make TRAIT EXPR)");
  }
  const anl_sexpr *trait_name = items[1];
  const anl_sexpr *trait = find_trait_decl_anl(ctx, trait_name);
  if (trait == NULL) {
    return fail_fmt(ctx, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown trait %.*s", (int)trait_name->as.atom.len,
                    trait_name->as.atom.data);
  }
  if (!require_trait_object_safe_anl(ctx, trait_name, trait, expr)) {
    return false;
  }
  const anl_sexpr *value_type = NULL;
  size_t value_temp = 0;
  if (!lower_expr(g, items[2], &value_type, &value_temp)) return false;
  const anl_sexpr *dyn_type = make_type_list(g, "dyn", trait_name, NULL, 2);
  if (dyn_type == NULL) return false;
  const size_t t = g->temp_counter++;
  anl_buf line;
  anl_buf_init(&line);
  bool ok = emitf(ctx, &line, "(let %%%zu (dyn.make ", t) &&
             write_sexpr(ctx, &line, trait_name) &&
             emitf(ctx, &line, " %%%zu))", value_temp);
  if (!ok) {
    anl_buf_free(&line);
    ctx->oom = true;
    ctx->failed = true;
    return false;
  }
  if (!emit_line_buf(g, &line)) return false;
  *out_type = dyn_type;
  *out_temp = t;
  return true;
}

static bool lower_call_dyn(anl_fn_gen *g, const anl_sexpr *expr,
                           const anl_sexpr **out_type, size_t *out_temp,
                           bool as_statement) {
  anl_ctx *ctx = g->ctx;
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  if (len < 4u || !is_atom(items[1]) ||
      !is_type_name_atom_anl(items[1])) {
    return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "call.dyn must be (call.dyn TRAIT METHOD RECEIVER ARG...)");
  }
  const anl_sexpr *trait_name = items[1];
  const anl_sexpr *method_name = items[2];
  const anl_sexpr *trait = find_trait_decl_anl(ctx, trait_name);
  if (trait == NULL) {
    return fail_fmt(ctx, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown trait %.*s", (int)trait_name->as.atom.len,
                    trait_name->as.atom.data);
  }
  if (!is_atom(method_name) || !is_ident_atom(method_name)) {
    return fail_code(ctx, method_name, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "call.dyn method must be a method name");
  }
  const anl_sexpr *method = trait_find_method_anl(trait, method_name);
  if (method == NULL) {
    return fail_fmt(ctx, method_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown trait method %.*s.%.*s",
                    (int)trait_name->as.atom.len, trait_name->as.atom.data,
                    (int)method_name->as.atom.len, method_name->as.atom.data);
  }
  if (!require_trait_object_safe_anl(ctx, trait_name, trait, expr)) {
    return false;
  }
  const size_t arg_count = len - 4u;
  if (arg_count > 32u) {
    return fail(ctx, expr, "too many call.dyn arguments");
  }
  const anl_sexpr *recv_type = NULL;
  size_t recv_temp = 0;
  if (!lower_expr(g, items[3], &recv_type, &recv_temp)) return false;
  if (type_contains_borrow_mut_closure(ctx, recv_type, 0)) {
    return fail_code(ctx, items[3], ANL_DIAG_UNSUPPORTED, "TYPE",
                     "passing borrow-mut closures across functions is not "
                     "supported in this version");
  }
  size_t arg_temps[32];
  const anl_sexpr *arg_types[32];
  for (size_t i = 0; i < arg_count; ++i) {
    if (!lower_expr(g, items[i + 4u], &arg_types[i], &arg_temps[i])) {
      return false;
    }
    if (type_contains_borrow_mut_closure(ctx, arg_types[i], 0)) {
      return fail_code(ctx, items[i + 4u], ANL_DIAG_UNSUPPORTED, "TYPE",
                       "passing borrow-mut closures across functions is not "
                       "supported in this version");
    }
  }
  const anl_sexpr *mret = fn_find_field_anl(method, "ret");
  const anl_sexpr *ret_type = (mret != NULL && is_list(mret) &&
                               mret->as.list.len == 2u)
                                  ? mret->as.list.items[1]
                                  : make_type_atom("unit");
  if (ret_type == NULL) return false;
  const anl_sexpr *mparams = fn_find_field_anl(method, "params");
  const anl_sexpr *mregions = fn_find_field_anl(method, "regions");
  anl_call_region_map rmap;
  memset(&rmap, 0, sizeof(rmap));
  if (mparams != NULL && is_list(mparams) && mparams->as.list.len >= 2u) {
    const anl_sexpr *recv_param = mparams->as.list.items[1];
    if (is_list(recv_param) && recv_param->as.list.len == 2u &&
        is_list(recv_param->as.list.items[1]) &&
        recv_param->as.list.items[1]->as.list.len == 3u &&
        is_atom(recv_param->as.list.items[1]->as.list.items[1]) &&
        is_list(recv_type) && recv_type->as.list.len == 3u &&
        is_atom(recv_type->as.list.items[1])) {
      region_map_bind_frontend(
          &rmap, recv_param->as.list.items[1]->as.list.items[1],
          recv_type->as.list.items[1]);
    }
    for (size_t i = 0; i < arg_count; ++i) {
      if (mparams->as.list.len <= i + 2u) break;
      const anl_sexpr *param = mparams->as.list.items[i + 2u];
      if (!is_list(param) || param->as.list.len != 2u) continue;
      (void)type_match_regions_frontend(arg_types[i], param->as.list.items[1],
                                        mregions, &rmap);
    }
  }
  if (rmap.count > 0u) {
    ret_type = subst_regions_frontend(ctx, ret_type, &rmap);
    if (ret_type == NULL) return false;
  }
  anl_buf line;
  anl_buf_init(&line);
  bool ok = true;
  size_t result = 0;
  const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0;
  if (as_statement) {
    ok = emit_str(ctx, &line,
                  (wrap_unsafe ? "(unsafe (call.dyn " : "(call.dyn ")) &&
         write_sexpr(ctx, &line, trait_name) &&
         emit_str(ctx, &line, " ") &&
         write_sexpr(ctx, &line, method_name);
  } else {
    result = g->temp_counter++;
    ok = emitf(ctx, &line,
               (wrap_unsafe ? "(let %%%zu (unsafe (call.dyn "
                            : "(let %%%zu (call.dyn "),
               result) &&
         write_sexpr(ctx, &line, trait_name) &&
         emit_str(ctx, &line, " ") &&
         write_sexpr(ctx, &line, method_name);
  }
  ok = ok && emitf(ctx, &line, " %%%zu", recv_temp);
  for (size_t i = 0; ok && i < arg_count; ++i) {
    ok = emitf(ctx, &line, " %%%zu", arg_temps[i]);
  }
  const char *tail = wrap_unsafe
                         ? (as_statement ? "))" : ")))")
                         : (as_statement ? ")" : "))");
  ok = ok && emit_str(ctx, &line, tail);
  if (!ok) {
    anl_buf_free(&line);
    ctx->oom = true;
    ctx->failed = true;
    return false;
  }
  if (!emit_line_buf(g, &line)) return false;
  if (!as_statement) {
    *out_type = ret_type;
    *out_temp = result;
  }
  return true;
}

typedef enum mv_recv_kind {
  MV_RECV_VALUE = 0,
  MV_RECV_OWN,
  MV_RECV_REF,
  MV_RECV_REF_MUT
} mv_recv_kind;

static bool method_value_receiver_template(const anl_sexpr *method,
                                           mv_recv_kind *out_kind,
                                           const anl_sexpr **out_region) {
  *out_kind = MV_RECV_VALUE;
  if (out_region != NULL) *out_region = NULL;
  const anl_sexpr *params = fn_find_field_anl(method, "params");
  if (params == NULL || !is_list(params) || params->as.list.len < 2u) {
    return false;
  }
  const anl_sexpr *param = params->as.list.items[1];
  if (!is_list(param) || param->as.list.len != 2u) return false;
  const anl_sexpr *pt = param->as.list.items[1];
  if (is_atom(pt) && atom_is(pt, "Self")) {
    *out_kind = MV_RECV_VALUE;
    return true;
  }
  if (is_list(pt) && pt->as.list.len == 2u && is_atom(pt->as.list.items[0]) &&
      atom_is(pt->as.list.items[0], "own") && is_atom(pt->as.list.items[1]) &&
      atom_is(pt->as.list.items[1], "Self")) {
    *out_kind = MV_RECV_OWN;
    return true;
  }
  if (is_list(pt) && pt->as.list.len == 3u && is_atom(pt->as.list.items[0]) &&
      is_atom(pt->as.list.items[1]) && is_atom(pt->as.list.items[2]) &&
      atom_is(pt->as.list.items[2], "Self") &&
      (atom_is(pt->as.list.items[0], "ref") ||
       atom_is(pt->as.list.items[0], "ref-mut"))) {
    *out_kind = atom_is(pt->as.list.items[0], "ref-mut") ? MV_RECV_REF_MUT
                                                        : MV_RECV_REF;
    if (out_region != NULL) *out_region = pt->as.list.items[1];
    return true;
  }
  return false;
}

static bool method_value_unsafe_anl(const anl_sexpr *method) {
  const anl_sexpr *safety = fn_find_field_anl(method, "safety");
  return safety != NULL && is_list(safety) && safety->as.list.len == 2u &&
         is_atom(safety->as.list.items[1]) &&
         atom_is(safety->as.list.items[1], "unsafe");
}

static bool method_value_type_is_dyn(const anl_sexpr *t,
                                     const anl_sexpr **out_trait) {
  if (out_trait != NULL) *out_trait = NULL;
  if (!is_list(t) || t->as.list.len != 2u || !is_atom(t->as.list.items[0]) ||
      !atom_is(t->as.list.items[0], "dyn") || !is_atom(t->as.list.items[1])) {
    return false;
  }
  if (out_trait != NULL) *out_trait = t->as.list.items[1];
  return true;
}

static const anl_sexpr *method_value_fn_type(anl_ctx *ctx,
                                             const anl_sexpr *params_form,
                                             const anl_sexpr *ret_type,
                                             const anl_sexpr *effects,
                                             bool linear,
                                             const anl_sexpr *region) {
  const anl_sexpr *fn_head = make_type_atom("fn");
  const anl_sexpr *method_head = make_type_atom("method");
  const anl_sexpr *kind = make_type_atom(linear ? "linear" : "shared");
  if (fn_head == NULL || method_head == NULL || kind == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return NULL;
  }
  const anl_sexpr *marker = NULL;
  if (region != NULL) {
    const anl_sexpr *mitems[3] = {method_head, kind, region};
    marker = new_type_list(ctx, params_form, 3u, mitems);
  } else {
    const anl_sexpr *mitems[2] = {method_head, kind};
    marker = new_type_list(ctx, params_form, 2u, mitems);
  }
  if (marker == NULL) return NULL;
  const anl_sexpr *ret_head = make_type_atom("ret");
  if (ret_head == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return NULL;
  }
  const anl_sexpr *ret_items[2] = {ret_head, ret_type};
  const anl_sexpr *ret_form =
      new_type_list(ctx, params_form, 2u, ret_items);
  if (ret_form == NULL) return NULL;
  const anl_sexpr *items[5] = {fn_head, params_form, ret_form, effects,
                               marker};
  return new_type_list(ctx, params_form, 5u, items);
}

static bool lower_method_value(anl_fn_gen *g, const anl_sexpr *expr,
                               const anl_sexpr **out_type, size_t *out_temp) {
  anl_ctx *ctx = g->ctx;
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  bool explicit_trait = false;
  const anl_sexpr *trait_name = NULL;
  const anl_sexpr *explicit_type = NULL;
  const anl_sexpr *method_name = NULL;
  const anl_sexpr *receiver = NULL;
  bool has_receiver = false;
  if (len == 3u) {
    if (is_list(items[1]) && items[1]->as.list.len == 2u &&
        is_atom(items[1]->as.list.items[0])) {
      explicit_trait = true;
      trait_name = items[1]->as.list.items[0];
      explicit_type = items[1]->as.list.items[1];
      method_name = items[2];
    } else {
      return fail(ctx, expr, "unknown expression form");
    }
  } else if (len == 4u) {
    if (is_list(items[1]) && items[1]->as.list.len == 2u &&
        is_atom(items[1]->as.list.items[0])) {
      explicit_trait = true;
      trait_name = items[1]->as.list.items[0];
      explicit_type = items[1]->as.list.items[1];
      method_name = items[2];
    } else if (is_atom(items[1])) {
      trait_name = items[1];
      method_name = items[2];
    } else {
      return fail_code(
          ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
          "method value must be (method (TRAIT TYPE) METHOD RECEIVER) or "
          "(method TRAIT METHOD RECEIVER)");
    }
    receiver = items[3];
    has_receiver = true;
  } else if (len > 4u) {
    return fail_code(
        ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
        "method value takes only a receiver; partial application is not "
        "supported in this version");
  } else {
    return fail(ctx, expr, "unknown expression form");
  }
  if (!is_atom(trait_name) || !is_type_name_atom_anl(trait_name)) {
    return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "method value trait must be a trait name");
  }
  const anl_sexpr *trait = find_trait_decl_anl(ctx, trait_name);
  if (trait == NULL) {
    return fail_fmt(ctx, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown trait %.*s", (int)trait_name->as.atom.len,
                    trait_name->as.atom.data);
  }
  if (!is_atom(method_name) || !is_ident_atom(method_name)) {
    return fail_code(ctx, method_name, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "method value method must be a method name");
  }
  const anl_sexpr *method = trait_find_method_anl(trait, method_name);
  if (method == NULL) {
    return fail_fmt(ctx, method_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown trait method %.*s.%.*s",
                    (int)trait_name->as.atom.len, trait_name->as.atom.data,
                    (int)method_name->as.atom.len, method_name->as.atom.data);
  }
  if (method_value_unsafe_anl(method)) {
    return fail_code(ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                     "method values for unsafe methods are not supported in "
                     "this version");
  }
  mv_recv_kind recv_kind = MV_RECV_VALUE;
  const anl_sexpr *recv_formal_region = NULL;
  if (!method_value_receiver_template(method, &recv_kind,
                                      &recv_formal_region)) {
    return fail_fmt(ctx, method, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "trait method %.*s.%.*s has no Self receiver",
                    (int)trait_name->as.atom.len, trait_name->as.atom.data,
                    (int)method_name->as.atom.len, method_name->as.atom.data);
  }
  const anl_sexpr *mparams = fn_find_field_anl(method, "params");
  const anl_sexpr *mret = fn_find_field_anl(method, "ret");
  const anl_sexpr *meffects = fn_find_field_anl(method, "effects");
  const anl_sexpr *mregions = fn_find_field_anl(method, "regions");
  if (mparams == NULL || !is_form(mparams, "params") || mret == NULL ||
      !is_form(mret, "ret") || mret->as.list.len != 2u || meffects == NULL ||
      !is_form(meffects, "effects")) {
    return fail_code(ctx, method, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "malformed trait method signature");
  }
  const bool has_regions = mregions != NULL && is_list(mregions) &&
                           mregions->as.list.len > 1u;

  if (explicit_trait && explicit_type != NULL) {
    if (!validate_type_expr_flags(ctx, explicit_type, ctx->cur_type_params,
                                  false, false)) {
      return false;
    }
    const anl_sexpr *dyn_trait = NULL;
    if (method_value_type_is_dyn(explicit_type, &dyn_trait)) {
      if (!atoms_equal(dyn_trait, trait_name)) {
        return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "method value receiver does not match Self");
      }
      if (!require_trait_object_safe_anl(ctx, trait_name, trait, expr)) {
        return false;
      }
    }
    if (!has_receiver && dyn_trait != NULL) {
      return fail_code(ctx, expr, ANL_DIAG_E_TRAIT_OBJECT, "TYPE",
                       "dyn method value requires a receiver");
    }
  }

  if (!has_receiver) {
    const anl_sexpr *self_type = explicit_type;
    if (self_type == NULL) {
      return fail(ctx, expr, "unknown expression form");
    }
    const size_t param_count = mparams->as.list.len - 1u;
    const anl_sexpr **pitems = (const anl_sexpr **)anl_arena_alloc(
        ctx->arena, (param_count + 1u) * sizeof(*pitems),
        _Alignof(const anl_sexpr *));
    if (pitems == NULL) {
      ctx->oom = true;
      ctx->failed = true;
      return false;
    }
    const anl_sexpr *params_head = make_type_atom("params");
    if (params_head == NULL) {
      return fail(ctx, expr, "type atom table exhausted");
    }
    pitems[0] = params_head;
    size_t pcount = 1u;
    for (size_t i = 1u; i < mparams->as.list.len; ++i) {
      const anl_sexpr *param = mparams->as.list.items[i];
      if (!is_list(param) || param->as.list.len != 2u) {
        return fail(ctx, param, "invalid trait method parameter");
      }
      const anl_sexpr *ptype = subst_self_type_anl(
          ctx, param->as.list.items[1], self_type);
      if (ptype == NULL) return false;
      pitems[pcount++] = ptype;
    }
    const anl_sexpr *params_form = new_type_list(ctx, mparams, pcount, pitems);
    if (params_form == NULL) return false;
    const anl_sexpr *ret_type = subst_self_type_anl(
        ctx, mret->as.list.items[1], self_type);
    if (ret_type == NULL) return false;
    const anl_sexpr *fn_type = method_value_fn_type(ctx, params_form, ret_type,
                                                    meffects, false, NULL);
    if (fn_type == NULL) return false;
    const size_t t = g->temp_counter++;
    anl_buf line;
    anl_buf_init(&line);
    bool ok = emitf(ctx, &line, "(let %%%zu (method (", t) &&
               write_sexpr(ctx, &line, trait_name) &&
               emit_str(ctx, &line, " ") &&
               write_core_type(ctx, &line, explicit_type) &&
               emit_str(ctx, &line, ") ") &&
               write_sexpr(ctx, &line, method_name) &&
               emit_str(ctx, &line, "))");
    if (!ok) {
      anl_buf_free(&line);
      ctx->oom = true;
      ctx->failed = true;
      return false;
    }
    if (!emit_line_buf(g, &line)) return false;
    *out_type = fn_type;
    *out_temp = t;
    return true;
  }

  /* Bound method value: infer Self, resolve receiver binding and regions. */
  anl_var *peek_var = NULL;
  const anl_sexpr *peek_type = NULL;
  if (is_atom(receiver)) {
    peek_var = find_var(g, receiver);
    if (peek_var != NULL) peek_type = peek_var->type;
  }
  bool lowered = false;
  size_t recv_temp = 0;
  const anl_sexpr *recv_type = NULL;
  const anl_sexpr *self_type = explicit_type;
  if (self_type == NULL) {
    const anl_sexpr *infer_src = peek_type;
    if (infer_src == NULL) {
      if (!lower_expr(g, receiver, &recv_type, &recv_temp)) return false;
      lowered = true;
      infer_src = recv_type;
    }
    if (infer_src == NULL) {
      return fail_code(
          ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
          "cannot infer Self for method value; use (method (TRAIT TYPE) METHOD "
          "RECEIVER)");
    }
    if (recv_kind == MV_RECV_REF || recv_kind == MV_RECV_REF_MUT) {
      if (is_list(infer_src) && infer_src->as.list.len == 3u &&
          is_atom(infer_src->as.list.items[0]) &&
          (atom_is(infer_src->as.list.items[0], "ref") ||
           atom_is(infer_src->as.list.items[0], "ref-mut"))) {
        const bool want_mut = recv_kind == MV_RECV_REF_MUT;
        const bool got_mut = atom_is(infer_src->as.list.items[0], "ref-mut");
        if (want_mut && !got_mut) {
          return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                           "method value receiver does not match Self");
        }
        self_type = infer_src->as.list.items[2];
      } else {
        self_type = infer_src;
      }
    } else {
      self_type = infer_src;
    }
  }
  const anl_sexpr *self_dyn_trait = NULL;
  const bool self_is_dyn =
      method_value_type_is_dyn(self_type, &self_dyn_trait);
  if (self_is_dyn) {
    if (!atoms_equal(self_dyn_trait, trait_name)) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "method value receiver does not match Self");
    }
    if (!require_trait_object_safe_anl(ctx, trait_name, trait, expr)) {
      return false;
    }
  }

  const char *recv_mode = NULL;
  const anl_sexpr *actual_region = NULL;
  bool auto_borrow = false;
  size_t auto_loan_id = 0;
  const anl_sexpr *lowered_type = recv_type;

  if (recv_kind == MV_RECV_REF || recv_kind == MV_RECV_REF_MUT) {
    const bool want_mut = recv_kind == MV_RECV_REF_MUT;
    const anl_sexpr *src_type = peek_type != NULL ? peek_type : lowered_type;
    if (src_type == NULL) {
      if (!lowered) {
        if (!lower_expr(g, receiver, &recv_type, &recv_temp)) return false;
        lowered = true;
        src_type = recv_type;
      }
    }
    if (src_type != NULL && is_list(src_type) && src_type->as.list.len == 3u &&
        is_atom(src_type->as.list.items[0]) &&
        (atom_is(src_type->as.list.items[0], "ref") ||
         atom_is(src_type->as.list.items[0], "ref-mut"))) {
      const bool got_mut = atom_is(src_type->as.list.items[0], "ref-mut");
      if (want_mut && !got_mut) {
        return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "method value receiver does not match Self");
      }
      if (!!self_is_dyn && !sexpr_equal(src_type->as.list.items[2],
                                        self_type)) {
        return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "method value receiver does not match Self");
      }
      if (!lowered) {
        if (!lower_expr(g, receiver, &recv_type, &recv_temp)) return false;
        lowered = true;
      }
      actual_region = src_type->as.list.items[1];
      recv_mode = want_mut ? "ref-mut" : "ref";
    } else {
      const bool type_ok =
          src_type != NULL &&
          (sexpr_equal(src_type, self_type) ||
           (self_is_dyn && is_list(src_type) && src_type->as.list.len == 2u &&
            is_atom(src_type->as.list.items[0]) &&
            atom_is(src_type->as.list.items[0], "dyn")));
      if (!type_ok) {
        return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "method value receiver does not match Self");
      }
      if (peek_var != NULL && !peek_var->is_temp) {
        const size_t loan_id = g->loan_counter++;
        const size_t bt = g->temp_counter++;
        const char *bkind = want_mut ? "borrow.mut" : "borrow.shared";
        if (!emit_block_line(g, "(let %%%zu (%s !l%zu frame $%.*s))", bt,
                             bkind, loan_id,
                             (int)peek_var->core_name->as.atom.len,
                             peek_var->core_name->as.atom.data)) {
          return false;
        }
        recv_temp = bt;
        actual_region = make_type_atom("frame");
        recv_mode = want_mut ? "ref-mut" : "ref";
        auto_borrow = true;
        auto_loan_id = loan_id;
      } else if (!want_mut && type_is_copy_expr(self_type)) {
        if (!lowered) {
          if (!lower_expr(g, receiver, &recv_type, &recv_temp)) return false;
          lowered = true;
        }
        actual_region = make_type_atom("frame");
        recv_mode = "capture-ref";
      } else {
        return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "method value receiver does not match Self");
      }
    }
  } else {
    const bool want_own = recv_kind == MV_RECV_OWN;
    const anl_sexpr *src_type = peek_type != NULL ? peek_type : lowered_type;
    if (src_type == NULL && !lowered) {
      if (!lower_expr(g, receiver, &recv_type, &recv_temp)) return false;
      lowered = true;
      src_type = recv_type;
    }
    bool type_ok = src_type != NULL && sexpr_equal(src_type, self_type);
    if (!type_ok && want_own) {
      const anl_sexpr *own_head = make_type_atom("own");
      if (own_head != NULL) {
        const anl_sexpr *own_items[2] = {own_head, self_type};
        const anl_sexpr *own_t = new_type_list(ctx, expr, 2u, own_items);
        if (own_t != NULL && src_type != NULL &&
            sexpr_equal(src_type, own_t)) {
          type_ok = true;
        }
      }
    }
    if (!type_ok) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "method value receiver does not match Self");
    }
    if (!lowered) {
      if (!lower_expr(g, receiver, &recv_type, &recv_temp)) return false;
      lowered = true;
    }
    recv_mode = "own";
  }

  /* Build the remaining function type after substituting Self and receiver
     region, then bind the method value. */
  anl_call_region_map rmap;
  memset(&rmap, 0, sizeof(rmap));
  if ((recv_kind == MV_RECV_REF || recv_kind == MV_RECV_REF_MUT) &&
      recv_formal_region != NULL && actual_region != NULL) {
    if (!region_map_bind_frontend(&rmap, recv_formal_region, actual_region)) {
      return fail(ctx, expr, "method value region mapping failed");
    }
  }
  if (has_regions && rmap.count == 0u) {
    for (size_t i = 1u; i < mregions->as.list.len; ++i) {
      const anl_sexpr *reg = mregions->as.list.items[i];
      if (is_atom(reg) &&
          !region_map_bind_frontend(&rmap, reg, make_type_atom("frame"))) {
        return fail(ctx, expr, "method value region mapping failed");
      }
    }
  }
  const size_t param_count = mparams->as.list.len - 2u;
  const anl_sexpr **pitems = (const anl_sexpr **)anl_arena_alloc(
      ctx->arena, (param_count + 1u) * sizeof(*pitems),
      _Alignof(const anl_sexpr *));
  if (pitems == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return false;
  }
  const anl_sexpr *params_head = make_type_atom("params");
  if (params_head == NULL) {
    return fail(ctx, expr, "type atom table exhausted");
  }
  pitems[0] = params_head;
  size_t pcount = 1u;
  for (size_t i = 2u; i < mparams->as.list.len; ++i) {
    const anl_sexpr *param = mparams->as.list.items[i];
    if (!is_list(param) || param->as.list.len != 2u) {
      return fail(ctx, param, "invalid trait method parameter");
    }
    const anl_sexpr *ptype =
        subst_self_type_anl(ctx, param->as.list.items[1], self_type);
    if (ptype == NULL) return false;
    if (rmap.count > 0u) {
      ptype = subst_regions_frontend(ctx, ptype, &rmap);
      if (ptype == NULL) return false;
    }
    pitems[pcount++] = ptype;
  }
  const anl_sexpr *params_form = new_type_list(ctx, mparams, pcount, pitems);
  if (params_form == NULL) return false;
  const anl_sexpr *ret_type =
      subst_self_type_anl(ctx, mret->as.list.items[1], self_type);
  if (ret_type == NULL) return false;
  if (rmap.count > 0u) {
    ret_type = subst_regions_frontend(ctx, ret_type, &rmap);
    if (ret_type == NULL) return false;
  }
  const bool linear = recv_kind == MV_RECV_REF_MUT ||
                      (recv_kind == MV_RECV_REF && false) ||
                      (recv_kind == MV_RECV_VALUE || recv_kind == MV_RECV_OWN);
  const anl_sexpr *marker_region = NULL;
  if (recv_mode != NULL &&
      (strcmp(recv_mode, "ref") == 0 || strcmp(recv_mode, "ref-mut") == 0)) {
    marker_region = actual_region;
  } else if (recv_mode != NULL && strcmp(recv_mode, "capture-ref") == 0) {
    marker_region = make_type_atom("frame");
  }
  const anl_sexpr *fn_type = method_value_fn_type(
      ctx, params_form, ret_type, meffects, linear, marker_region);
  if (fn_type == NULL) return false;

  const size_t t = g->temp_counter++;
  anl_buf line;
  anl_buf_init(&line);
  bool ok = emitf(ctx, &line, "(let %%%zu (method ", t);
  if (ok && explicit_trait) {
    ok = emit_str(ctx, &line, "(") &&
         write_sexpr(ctx, &line, trait_name) &&
         emit_str(ctx, &line, " ") &&
         write_core_type(ctx, &line, explicit_type) &&
         emit_str(ctx, &line, ")");
  } else {
    ok = write_sexpr(ctx, &line, trait_name);
  }
  ok = ok && emit_str(ctx, &line, " ") &&
       write_sexpr(ctx, &line, method_name);
  ok = ok && emitf(ctx, &line, " %%%zu))", recv_temp);
  if (!ok) {
    anl_buf_free(&line);
    ctx->oom = true;
    ctx->failed = true;
    return false;
  }
  if (!emit_line_buf(g, &line)) return false;
  if (auto_borrow) {
    if (!emit_block_line(g, "(loan.end !l%zu)", auto_loan_id)) return false;
  }
  *out_type = fn_type;
  *out_temp = t;
  return true;
}

static bool defer_append_item_buf(anl_fn_gen *g, anl_buf *body,
                                  anl_buf *item) {
  bool ok = defer_body_append(g, body, item);
  anl_buf_free(item);
  return ok;
}

static bool lower_defer_body(anl_fn_gen *g, const anl_sexpr *body_expr,
                             anl_buf *body);

static bool lower_defer_unit_builtin(anl_fn_gen *g, const anl_sexpr *expr,
                                     anl_buf *body, const char *head_text,
                                     size_t arity) {
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  if (expr->as.list.len != arity + 1u) {
    return fail_fmt(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "ANL",
                    "invalid %s in defer", head_text);
  }
  size_t temps[8];
  if (arity > 8u) {
    return fail(g->ctx, expr, "too many arguments for defer builtin");
  }
  for (size_t i = 0; i < arity; ++i) {
    const anl_sexpr *atype = NULL;
    if (!lower_expr(g, items[i + 1u], &atype, &temps[i])) {
      return false;
    }
    (void)atype;
  }
  anl_buf item;
  anl_buf_init(&item);
  bool ok = emitf(g->ctx, &item, "(%s", head_text);
  for (size_t i = 0; ok && i < arity; ++i) {
    ok = emitf(g->ctx, &item, " %%%zu", temps[i]);
  }
  ok = ok && emit_str(g->ctx, &item, ")");
  if (!ok) {
    anl_buf_free(&item);
    g->ctx->oom = true;
    g->ctx->failed = true;
    return false;
  }
  return defer_append_item_buf(g, body, &item);
}

typedef struct anl_defer_builtin {
  const char *name;
  size_t arity;
} anl_defer_builtin;

static const anl_defer_builtin k_defer_builtins[] = {
    {"bytes.free", 1},          {"bytes.zeroize", 1},
    {"vec.free_u32", 1},        {"vec.clear_u32", 1},
    {"str.unpin", 1},           {"async.close", 1},
    {"async.timer_close", 1},   {"tls.close", 1},
    {"tls.x509_free", 1},       {"tls.server_ctx_free", 1},
    {"net.close", 1},           {"crypto.ed25519_free", 1},
    {"crypto.x25519_free", 1},  {"regex.free", 1},
    {"time.sleep_ms", 1},       {"slice.fill_u32", 3},
    {"slice.copy_u32", 3},      {"slice.reverse_u32", 1},
    {"slice.sort_u32", 1},
};

static bool defer_is_forbidden_stmt(const anl_sexpr *head) {
  static const char *const forbidden[] = {
      "let", "set", "if", "while", "for", "loop", "break", "continue",
      "with-borrow", "with-borrow-mut", "with-slice", "with-slice-mut",
      "abort", "unsafe"};
  for (size_t i = 0; i < sizeof(forbidden) / sizeof(forbidden[0]); ++i) {
    if (atom_is(head, forbidden[i])) return true;
  }
  return false;
}

static bool defer_head_value_producing(const anl_sexpr *head) {
  static const char *const names[] = {
      "const", "string", "add", "sub", "mul", "div", "rem",
      "add.checked", "sub.checked", "mul.checked", "div.checked",
      "rem.checked", "and", "or", "not", "cmp", "eq", "ne", "lt", "le",
      "gt", "ge", "cast", "select", "array", "make", "get", "len",
      "sizeof", "alignof", "offsetof", "fnref", "deref", "str.len",
      "str.eq", "str.concat", "str.slice", "str.find", "str.join",
      "str.replace", "str.repeat", "str.trim", "str.pinned", "str.byte_at",
      "str.load_u32_le", "str.load_u64_le", "str.from_u64", "str.from_i64",
      "ptr.load", "ptr.offset", "ptr.to_u64", "ptr.from_u64", "ptr.null",
      "ptr.is_null", "ptr.eq", "bytes.new", "bytes.len", "bytes.get_u8",
      "bytes.is_live", "bytes.to_string", "bytes.take_string", "bytes.capacity",
      "vec.new_u32", "vec.len_u32", "vec.get_u32", "vec.pop_u32",
      "vec.capacity_u32", "math.sin", "math.cos", "math.tan", "math.exp",
      "math.log", "math.log10", "math.atan2", "math.pow"};
  for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); ++i) {
    if (atom_is(head, names[i])) return true;
  }
  if (is_atom(head)) {
    const char *text = head->as.atom.data;
    const size_t len = head->as.atom.len;
    if (len >= 4u && memcmp(text, "str.", 4u) == 0) return true;
    if (len >= 6u && memcmp(text, "slice.", 6u) == 0 &&
        !atom_is(head, "slice.fill_u32") &&
        !atom_is(head, "slice.copy_u32") &&
        !atom_is(head, "slice.reverse_u32") &&
        !atom_is(head, "slice.sort_u32")) {
      return true;
    }
    if (len >= 6u && memcmp(text, "bytes.", 6u) == 0 &&
        !atom_is(head, "bytes.free") && !atom_is(head, "bytes.zeroize")) {
      return true;
    }
    if (len >= 4u && memcmp(text, "vec.", 4u) == 0 &&
        !atom_is(head, "vec.free_u32") && !atom_is(head, "vec.clear_u32")) {
      return true;
    }
  }
  return false;
}

static bool lower_defer_body(anl_fn_gen *g, const anl_sexpr *body_expr,
                             anl_buf *body) {
  if (body_expr->kind != ANL_SEXPR_LIST) {
    return fail_code(g->ctx, body_expr, ANL_DIAG_TYPE_INVALID, "ANL",
                     "defer expression must have unit type");
  }
  if (body_expr->as.list.len == 0 ||
      !is_atom(body_expr->as.list.items[0])) {
    return fail(g->ctx, body_expr, "invalid statement in defer");
  }
  const anl_sexpr **items = (const anl_sexpr **)body_expr->as.list.items;
  const size_t len = body_expr->as.list.len;
  const anl_sexpr *head = items[0];

  if (atom_is(head, "unsafe")) {
    if (len != 2 || !is_list(items[1])) {
      return fail(g->ctx, body_expr, "unsafe takes one statement");
    }
    if (g->unsafe_depth > 0) {
      return fail_code(g->ctx, body_expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "nested unsafe wrapper");
    }
    g->unsafe_depth += 1u;
    const bool ok = lower_defer_body(g, items[1], body);
    g->unsafe_depth -= 1u;
    return ok;
  }
  if (atom_is(head, "return")) {
    return fail_code(g->ctx, body_expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                     "return is not allowed inside defer");
  }
  if (atom_is(head, "yield")) {
    return fail_code(g->ctx, body_expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                     "yield is not allowed inside defer");
  }
  if (atom_is(head, "defer")) {
    return fail_code(g->ctx, body_expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                     "nested defer is not allowed");
  }
  if (atom_is(head, "drop")) {
    if (len != 2 || !is_atom(items[1])) {
      return fail(g->ctx, body_expr, "drop takes one variable");
    }
    anl_var *dvar = find_var(g, items[1]);
    if (dvar == NULL) {
      return fail(g->ctx, items[1], "unknown variable");
    }
    const size_t cap = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (move $%.*s))", cap,
                         (int)dvar->core_name->as.atom.len,
                         dvar->core_name->as.atom.data)) {
      return false;
    }
    dvar->consumed = true;
    anl_buf item;
    anl_buf_init(&item);
    if (!emitf(g->ctx, &item, "(drop %%%zu)", cap)) {
      anl_buf_free(&item);
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    return defer_append_item_buf(g, body, &item);
  }
  if (atom_is(head, "call")) {
    const anl_sexpr *rtype = NULL;
    size_t rtemp = 0;
    return lower_call(g, body_expr, &rtype, &rtemp, true, body);
  }
  if (atom_is(head, "call.fn")) {
    const anl_sexpr *rtype = NULL;
    size_t rtemp = 0;
    return lower_indirect_call(g, body_expr, &rtype, &rtemp, true, body);
  }
  if (atom_is(head, "call.trait")) {
    const anl_sexpr *rtype = NULL;
    size_t rtemp = 0;
    return lower_call_trait(g, body_expr, &rtype, &rtemp, true, body);
  }
  if (atom_is(head, "ptr.store")) {
    if (len != 3) {
      return fail(g->ctx, body_expr, "ptr.store takes a pointer and a value");
    }
    const anl_sexpr *ptype = NULL;
    size_t pt = 0;
    const anl_sexpr *vtype = NULL;
    size_t vt = 0;
    if (!lower_expr(g, items[1], &ptype, &pt) ||
        !lower_expr(g, items[2], &vtype, &vt)) {
      return false;
    }
    bool is_mut = false;
    const anl_sexpr *target = NULL;
    if (!type_is_rawptr_expr(ptype, &is_mut, &target)) {
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "ptr.store requires a raw pointer");
    }
    if (!is_mut) {
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "ptr.store requires a mutable raw pointer");
    }
    if (!type_assignable_expr(vtype, target)) {
      return fail_code(g->ctx, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "ptr.store value type does not match pointer target");
    }
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0;
    anl_buf item;
    anl_buf_init(&item);
    bool ok = emitf(g->ctx, &item,
                    wrap_unsafe ? "(unsafe (ptr.store %%%zu %%%zu))"
                                : "(ptr.store %%%zu %%%zu)",
                    pt, vt);
    if (!ok) {
      anl_buf_free(&item);
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    return defer_append_item_buf(g, body, &item);
  }
  if (atom_is(head, "write")) {
    if (len != 3 || !is_atom(items[1])) {
      return fail(g->ctx, body_expr, "write must be (write REF EXPR)");
    }
    anl_var *ref = find_var(g, items[1]);
    if (ref == NULL || !ref->is_temp || !is_list(ref->type) ||
        ref->type->as.list.len != 3 ||
        !atom_is(ref->type->as.list.items[0], "ref-mut")) {
      return fail(g->ctx, items[1], "write requires a mutable reference");
    }
    const anl_sexpr *value_type = NULL;
    size_t value_temp = 0;
    if (!lower_expr(g, items[2], &value_type, &value_temp)) {
      return false;
    }
    if (!sexpr_equal(value_type, ref->type->as.list.items[2])) {
      return fail(g->ctx, body_expr, "write value type mismatch");
    }
    anl_buf item;
    anl_buf_init(&item);
    bool ok = emitf(g->ctx, &item, "(store (deref %%%zu) %%%zu)",
                    ref->temp_id, value_temp);
    if (!ok) {
      anl_buf_free(&item);
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    return defer_append_item_buf(g, body, &item);
  }
  if (atom_is(head, "print") || atom_is(head, "println") ||
      atom_is(head, "eprint") || atom_is(head, "eprintln")) {
    if (len != 2) {
      return fail(g->ctx, body_expr,
                  "print/println/eprint/eprintln requires one operand");
    }
    const bool is_err = atom_is(head, "eprint") || atom_is(head, "eprintln");
    anl_buf item;
    anl_buf_init(&item);
    bool ok = emit_str(g->ctx, &item, is_err ? "(eprint " : "(print ");
    if (items[1]->kind == ANL_SEXPR_STRING) {
      ok = ok && write_sexpr(g->ctx, &item, items[1]);
    } else {
      const anl_sexpr *ptype = NULL;
      size_t ptemp = 0;
      if (!ok || !lower_expr(g, items[1], &ptype, &ptemp)) {
        anl_buf_free(&item);
        return false;
      }
      if (type_contains_fn_expr(ptype)) {
        anl_buf_free(&item);
        return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "ANL",
                         "print does not support function values");
      }
      ok = emitf(g->ctx, &item, "%%%zu", ptemp);
    }
    ok = ok && emit_str(g->ctx, &item, ")");
    if (!ok) {
      anl_buf_free(&item);
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    if (!defer_append_item_buf(g, body, &item)) {
      return false;
    }
    if (atom_is(head, "println") || atom_is(head, "eprintln")) {
      anl_buf nl;
      anl_buf_init(&nl);
      ok = emit_str(g->ctx, &nl, is_err ? "(eprint \"\\n\")"
                                        : "(print \"\\n\")");
      if (!ok) {
        anl_buf_free(&nl);
        g->ctx->oom = true;
        g->ctx->failed = true;
        return false;
      }
      if (!defer_append_item_buf(g, body, &nl)) {
        return false;
      }
    }
    return true;
  }
  if (defer_is_forbidden_stmt(head)) {
    return fail_code(g->ctx, body_expr, ANL_DIAG_UNSUPPORTED, "ANL",
                     "unsupported statement in defer");
  }
  for (size_t i = 0; i < sizeof(k_defer_builtins) / sizeof(k_defer_builtins[0]);
       ++i) {
    if (atom_is(head, k_defer_builtins[i].name)) {
      return lower_defer_unit_builtin(g, body_expr, body, k_defer_builtins[i].name,
                                      k_defer_builtins[i].arity);
    }
  }
  if (defer_head_value_producing(head)) {
    return fail_code(g->ctx, body_expr, ANL_DIAG_TYPE_INVALID, "ANL",
                     "defer expression must have unit type");
  }
  return fail_code(g->ctx, body_expr, ANL_DIAG_UNSUPPORTED, "ANL",
                   "unsupported statement in defer");
}

static bool lower_defer_stmt(anl_fn_gen *g, const anl_sexpr *stmt) {
  if (stmt->as.list.len != 2) {
    return fail(g->ctx, stmt, "defer must be (defer STATEMENT)");
  }
  if (g->defer_count >= ANL_MAX_DEFERS) {
    return fail(g->ctx, stmt, "too many defer statements");
  }
  anl_buf body;
  anl_buf_init(&body);
  if (!lower_defer_body(g, stmt->as.list.items[1], &body)) {
    anl_buf_free(&body);
    return false;
  }
  if (body.len == 0) {
    anl_buf_free(&body);
    return fail(g->ctx, stmt, "defer requires a statement");
  }
  anl_buf full;
  anl_buf_init(&full);
  bool ok = emit_str(g->ctx, &full, "          (defer ") &&
            anl_buf_append(&full, body.data, body.len) &&
            emit_str(g->ctx, &full, ")\n");
  anl_buf_free(&body);
  if (!ok) {
    anl_buf_free(&full);
    g->ctx->oom = true;
    g->ctx->failed = true;
    return false;
  }
  char *copy = (char *)anl_arena_alloc(g->ctx->arena, full.len + 1u, 1u);
  if (copy == NULL) {
    anl_buf_free(&full);
    g->ctx->oom = true;
    g->ctx->failed = true;
    return false;
  }
  memcpy(copy, full.data, full.len);
  copy[full.len] = '\0';
  anl_defer_action *action = &g->defers[g->defer_count++];
  action->scope_id = current_scope_id(g);
  action->code = copy;
  action->code_len = full.len;
  action->span = stmt->span;
  anl_buf_free(&full);
  return true;
}

static const anl_sexpr *ffi_surface_type(anl_fn_gen *g,
                                        const anl_sexpr *binding_atom,
                                        const anl_ffi_type *ffi) {
  switch (ffi->kind) {
    case ANL_FFI_VOID: return make_type_atom("unit");
    case ANL_FFI_BOOL: return make_type_atom("bool");
    case ANL_FFI_FLOAT: return make_type_atom(ffi->bits == 32 ? "f32" : "f64");
    case ANL_FFI_INT:
      if (ffi->bits == 8) return make_type_atom(ffi->is_signed ? "i8" : "u8");
      if (ffi->bits == 16) return make_type_atom(ffi->is_signed ? "i16" : "u16");
      if (ffi->bits == 32) return make_type_atom(ffi->is_signed ? "i32" : "u32");
      if (ffi->bits == 64) return make_type_atom(ffi->is_signed ? "i64" : "u64");
      return NULL;
    case ANL_FFI_POINTER:
      if (ffi->sig != NULL) return make_type_atom("__callback");
      return make_type_list(g, "ptr", make_type_atom("u8"), NULL, 2);
    case ANL_FFI_AGGREGATE: {
      if (ffi->desc == NULL) {
        if (ffi->array_element == NULL || ffi->array_count == 0u) return NULL;
        const anl_sexpr *elem = ffi_surface_type(g, binding_atom,
                                                 ffi->array_element);
        if (elem == NULL) return NULL;
        const anl_sexpr *len_atom = make_int_atom(g, ffi->array_count);
        if (len_atom == NULL) return NULL;
        return make_type_list(g, "array", elem, len_atom, 3);
      }
      if (binding_atom == NULL) return NULL;
      size_t name_len = 0;
      const char *name = anl_ffi_type_desc_name(ffi->desc, &name_len);
      if (name == NULL || name_len == 0) return NULL;
      const anl_sexpr *name_atom = make_atom_copy(g, name, name_len);
      if (name_atom == NULL) return NULL;
      return make_type_list(g, "ffi", binding_atom, name_atom, 3);
    }
    default:
      return NULL;
  }
}

static bool lower_ffi_call(anl_fn_gen *g, const anl_sexpr *expr,
                           const anl_ffi_function *fn,
                           const anl_sexpr *binding_atom,
                           const anl_sexpr *fn_atom, size_t arg_start,
                           bool fnptr, size_t fn_temp,
                           const anl_sexpr **out_type, size_t *out_temp) {
  const size_t arg_count = expr->as.list.len - arg_start;
  if ((!fn->variadic && arg_count != fn->param_count) ||
      (fn->variadic && arg_count < fn->param_count))
    return fail(g->ctx, expr, "FFI argument count mismatch");
  if (arg_count > 64u)
    return fail(g->ctx, expr, "too many FFI arguments");
  size_t atemps[64];
  for (size_t i = 0; i < arg_count; ++i) {
    const anl_sexpr *atype = NULL;
    if (!lower_expr(g, expr->as.list.items[arg_start + i], &atype, &atemps[i]))
      return false;
  }
  const anl_sexpr *ret = ffi_surface_type(g, binding_atom, &fn->ret);
  if (ret == NULL)
    return fail(g->ctx, expr, "FFI return type not supported in .anl");
  const bool is_void = fn->ret.kind == ANL_FFI_VOID;
  anl_buf line;
  anl_buf_init(&line);
  const size_t t = g->temp_counter++;
  bool ok = true;
  if (!is_void) ok = emitf(g->ctx, &line, "(let %%%zu (unsafe (call.", t);
  else ok = emit_str(g->ctx, &line, "(unsafe (call.");
  if (ok && fnptr) {
    ok = emitf(g->ctx, &line, "fnptr %%%zu", fn_temp);
  } else if (ok) {
    ok = emit_str(g->ctx, &line, "extern ") &&
         write_sexpr(g->ctx, &line, binding_atom) && emit_str(g->ctx, &line, " ") &&
         write_sexpr(g->ctx, &line, fn_atom);
  }
  for (size_t i = 0; ok && i < arg_count; ++i)
    ok = emitf(g->ctx, &line, " %%%zu", atemps[i]);
  ok = ok && emit_str(g->ctx, &line, is_void ? "))" : ")))");
  if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
  if (is_void) {
    const size_t ut = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", ut)) return false;
    *out_type = make_type_atom("unit");
    *out_temp = ut;
  } else {
    *out_type = ret;
    *out_temp = t;
  }
  return true;
}

static bool slice_bound_is_literal(const anl_sexpr *expr) {
  if (!is_atom(expr) || expr->as.atom.len == 0) {
    return false;
  }
  for (size_t i = 0; i < expr->as.atom.len; ++i) {
    if (expr->as.atom.data[i] < '0' || expr->as.atom.data[i] > '9') {
      return false;
    }
  }
  return true;
}

static bool slice_bound_is_negative_literal(const anl_sexpr *expr) {
  if (!is_atom(expr) || expr->as.atom.len < 2 ||
      expr->as.atom.data[0] != '-') {
    return false;
  }
  for (size_t i = 1; i < expr->as.atom.len; ++i) {
    if (expr->as.atom.data[i] < '0' || expr->as.atom.data[i] > '9') {
      return false;
    }
  }
  return true;
}

/* Lower a slice START/LEN bound to either a preserved decimal literal atom or
 * a `%temp` of integer type. Literals keep the classic Core shape; runtime
 * expressions are evaluated before the slice.from instruction. */
static bool lower_slice_bound(anl_fn_gen *g, const anl_sexpr *expr,
                              const anl_sexpr **out_type, size_t *out_temp,
                              bool *out_is_literal) {
  *out_type = NULL;
  *out_temp = 0;
  *out_is_literal = false;
  if (slice_bound_is_literal(expr)) {
    *out_is_literal = true;
    return true;
  }
  if (slice_bound_is_negative_literal(expr)) {
    return fail(g->ctx, expr, "slice bounds are out of range");
  }
  const anl_sexpr *type = NULL;
  size_t temp = 0;
  if (!lower_expr(g, expr, &type, &temp)) {
    return false;
  }
  if (!type_is_int_or_param(g, type)) {
    return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                     "slice bounds must be integers");
  }
  *out_type = type;
  *out_temp = temp;
  return true;
}

static bool lower_expr_inner(anl_fn_gen *g, const anl_sexpr *expr,
                             const anl_sexpr **out_type, size_t *out_temp);

static bool lower_addr_place(anl_fn_gen *g, const anl_sexpr *place,
                             anl_buf *buf, const anl_sexpr **out_type) {
  if (is_atom(place)) {
    anl_var *var = find_var(g, place);
    if (var == NULL) {
      return fail_code(g->ctx, place, ANL_DIAG_UNKNOWN_NAME, "NAME",
                       "unknown variable in addr place");
    }
    if (var->is_temp) {
      return fail_code(g->ctx, place, ANL_DIAG_PLACE_INVALID, "TYPE",
                       "addr requires an addressable local place");
    }
    if (var->is_borrow_mut_capture) {
      return fail_code(g->ctx, place, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "borrow-mut closure capture cannot be addressed in this "
                       "version");
    }
    if (var->borrow_mut_loan_count > 0u) {
      return fail_code(g->ctx, place, ANL_DIAG_E_LOAN_CONFLICT, "ANL",
                       "place conflicts with an active loan");
    }
    *out_type = var->type;
    return anl_buf_append(buf, "$", 1) &&
           anl_buf_append(buf, var->core_name->as.atom.data,
                          var->core_name->as.atom.len);
  }
  if (is_form(place, "get") && place->as.list.len == 3 &&
      is_atom(place->as.list.items[2])) {
    if (!anl_buf_append(buf, "(field ", 7)) {
      return false;
    }
    const anl_sexpr *base_type = NULL;
    if (!lower_addr_place(g, place->as.list.items[1], buf, &base_type)) {
      return false;
    }
    anl_type_app base_app;
    if (!type_expr_app_info(base_type, &base_app)) {
      return fail_code(g->ctx, place, ANL_DIAG_PLACE_INVALID, "TYPE",
                       "addr field projection requires a struct place");
    }
    const anl_sexpr *decl = find_type_decl(g->ctx, base_app.name);
    if (decl == NULL) {
      return fail_code(g->ctx, place, ANL_DIAG_PLACE_INVALID, "TYPE",
                       "addr field projection requires a struct place");
    }
    const anl_sexpr *field_type = NULL;
    size_t field_index = 0;
    if (!find_type_field(decl, place->as.list.items[2], &field_type,
                         &field_index)) {
      return fail_code(g->ctx, place->as.list.items[2], ANL_DIAG_UNKNOWN_NAME,
                       "NAME", "unknown struct field in addr place");
    }
    (void)field_index;
    field_type = subst_type_for_decl(g->ctx, decl, base_type, field_type);
    if (field_type == NULL) return NULL;
    *out_type = field_type;
    return anl_buf_append(buf, " ", 1) &&
           anl_buf_append(buf, place->as.list.items[2]->as.atom.data,
                          place->as.list.items[2]->as.atom.len) &&
           anl_buf_append(buf, ")", 1);
  }
  return fail_code(g->ctx, place, ANL_DIAG_PLACE_INVALID, "TYPE",
                   "addr requires a place");
}

static bool lower_expr(anl_fn_gen *g, const anl_sexpr *expr,
                       const anl_sexpr **out_type, size_t *out_temp) {
  const anl_sexpr *saved = g->cur_src;
  g->cur_src = expr;
  const bool ok = lower_expr_inner(g, expr, out_type, out_temp);
  g->cur_src = saved;
  return ok;
}

static bool emit_bool_const(anl_fn_gen *g, bool value, size_t *out) {
  const size_t t = g->temp_counter++;
  if (!emit_block_line(g, "(let %%%zu (const bool %s))", t,
                       value ? "true" : "false")) return false;
  *out = t;
  return true;
}

static anl_fn_info *find_gvec_accessor(anl_fn_gen *g, const char *name) {
  char mangled[96];
  int n = snprintf(mangled, sizeof(mangled), "std__gvec__%s", name);
  if (n > 0 && (size_t)n < sizeof(mangled)) {
    const size_t ml = (size_t)n;
    for (size_t i = 0; i < g->ctx->fn_count; ++i) {
      const anl_sexpr *fn_name = g->ctx->fns[i].name;
      if (is_atom(fn_name) && fn_name->as.atom.len == ml &&
          memcmp(fn_name->as.atom.data, mangled, ml) == 0) {
        return &g->ctx->fns[i];
      }
    }
  }
  const size_t nl = strlen(name);
  for (size_t i = 0; i < g->ctx->fn_count; ++i) {
    const anl_sexpr *fn_name = g->ctx->fns[i].name;
    if (is_atom(fn_name) && fn_name->as.atom.len == nl &&
        memcmp(fn_name->as.atom.data, name, nl) == 0) {
      return &g->ctx->fns[i];
    }
  }
  for (size_t i = 0; i < g->ctx->fn_count; ++i) {
    const anl_sexpr *fn_name = g->ctx->fns[i].name;
    if (is_atom(fn_name) && fn_name->as.atom.len > nl + 2u &&
        memcmp(fn_name->as.atom.data + fn_name->as.atom.len - nl, name, nl) == 0 &&
        memcmp(fn_name->as.atom.data + fn_name->as.atom.len - nl - 2u, "__", 2) == 0) {
      return &g->ctx->fns[i];
    }
  }
  return NULL;
}

static bool lower_bytes_borrow_elem(anl_fn_gen *g, const anl_sexpr *expr,
                                    bool is_mut, const anl_sexpr **out_type,
                                    size_t *out_temp) {
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  if (len != 3) {
    return fail(g->ctx, expr, is_mut
                ? "bytes.borrow_elem.mut takes SOURCE and INDEX"
                : "bytes.borrow_elem.shared takes SOURCE and INDEX");
  }
  const anl_sexpr *srctype = NULL;
  size_t stemp = 0;
  anl_var *svar = NULL;
  if (is_atom(items[1]) && (svar = find_var(g, items[1])) != NULL) {
    srctype = svar->type;
    stemp = svar->temp_id;
  } else if (!lower_expr(g, items[1], &srctype, &stemp)) {
    return false;
  }
  if (!is_list(srctype) || srctype->as.list.len != 3 ||
      !is_atom(srctype->as.list.items[0]) ||
      !atom_is(srctype->as.list.items[0], is_mut ? "ref-mut" : "ref")) {
    return fail(g->ctx, items[1],
                is_mut ? "bytes.borrow_elem.mut requires a mutable reference"
                       : "bytes.borrow_elem.shared requires a shared reference");
  }
  const anl_sexpr *vec = srctype->as.list.items[2];
  if (!is_list(vec) || vec->as.list.len != 2 || !is_atom(vec->as.list.items[0])) {
    return fail(g->ctx, items[1], "bytes.borrow_elem requires a Vec<T> reference");
  }
  const anl_sexpr *elem = vec->as.list.items[1];
  if (!validate_type_expr(g->ctx, elem)) {
    return false;
  }
  const anl_sexpr *region = srctype->as.list.items[1];
  const anl_sexpr *itype = NULL;
  size_t itemp = 0;
  if (!lower_expr(g, items[2], &itype, &itemp)) {
    return false;
  }
  const size_t loan_id = g->loan_counter++;
  const size_t t = g->temp_counter++;
  anl_buf line;
  anl_buf_init(&line);
  bool ok = emitf(g->ctx, &line, "(let %%%zu (bytes.borrow_elem.%s ", t,
                  is_mut ? "mut" : "shared") &&
            write_core_type(g->ctx, &line, elem) &&
            emit_str(g->ctx, &line, " ") &&
            write_sexpr(g->ctx, &line, region) &&
            emitf(g->ctx, &line, " !l%zu ", loan_id);
  if (ok && svar != NULL) {
    if (svar->is_temp) {
      ok = emitf(g->ctx, &line, "%%%zu", svar->temp_id);
    } else {
      ok = emitf(g->ctx, &line, "$%.*s", (int)svar->core_name->as.atom.len,
                 svar->core_name->as.atom.data);
    }
  } else if (ok) {
    ok = emitf(g->ctx, &line, "%%%zu", stemp);
  }
  ok = ok && emitf(g->ctx, &line, " %%%zu))", itemp);
  if (!ok || !emit_line_buf(g, &line)) {
    anl_buf_free(&line);
    return false;
  }
  anl_buf_free(&line);
  const anl_sexpr *ref_type =
      make_type_list(g, is_mut ? "ref-mut" : "ref", region, elem, 3);
  if (ref_type == NULL) {
    return false;
  }
  const anl_sexpr *result_type = make_result_type(g, ref_type);
  if (result_type == NULL) {
    return false;
  }
  *out_type = result_type;
  *out_temp = t;
  return true;
}

__extension__ typedef __int128 anl_const_i128;
__extension__ typedef unsigned __int128 anl_const_u128;

static uint64_t const_int_mask(unsigned bits) {
  return bits >= 64u ? UINT64_MAX : (((uint64_t)1u << bits) - 1u);
}

static int64_t const_raw_signed(uint64_t raw, unsigned bits) {
  raw &= const_int_mask(bits);
  if (bits < 64u && (raw & ((uint64_t)1u << (bits - 1u))) != 0u) {
    raw |= ~const_int_mask(bits);
  }
  return (int64_t)raw;
}

static void const_type_label(anl_const_kind kind, unsigned bits, bool is_signed,
                             char *buf, size_t cap) {
  if (kind == ANL_CONST_INT) {
    snprintf(buf, cap, "%c%u", is_signed ? 'i' : 'u', bits);
  } else if (kind == ANL_CONST_FLOAT) {
    snprintf(buf, cap, "f%u", bits);
  } else if (kind == ANL_CONST_BOOL) {
    snprintf(buf, cap, "bool");
  } else {
    snprintf(buf, cap, "string");
  }
}

static bool const_parse_type_desc(anl_ctx *ctx, const anl_sexpr *t,
                                 anl_const_value *desc) {
  memset(desc, 0, sizeof(*desc));
  if (is_atom(t)) {
    if (atom_is(t, "bool")) {
      desc->kind = ANL_CONST_BOOL;
      return true;
    }
    if (atom_is(t, "string")) {
      desc->kind = ANL_CONST_STRING;
      return true;
    }
    static const struct {
      const char *name;
      anl_const_kind kind;
      unsigned bits;
      bool is_signed;
    } table[] = {
        {"i8", ANL_CONST_INT, 8, true},
        {"i16", ANL_CONST_INT, 16, true},
        {"i32", ANL_CONST_INT, 32, true},
        {"i64", ANL_CONST_INT, 64, true},
        {"u8", ANL_CONST_INT, 8, false},
        {"u16", ANL_CONST_INT, 16, false},
        {"u32", ANL_CONST_INT, 32, false},
        {"u64", ANL_CONST_INT, 64, false},
        {"f32", ANL_CONST_FLOAT, 32, false},
        {"f64", ANL_CONST_FLOAT, 64, false},
    };
    for (size_t i = 0; i < sizeof(table) / sizeof(table[0]); ++i) {
      if (atom_is(t, table[i].name)) {
        desc->kind = table[i].kind;
        desc->bits = table[i].bits;
        desc->is_signed = table[i].is_signed;
        return true;
      }
    }
    if (atom_is(t, "i128") || atom_is(t, "u128")) {
      return fail_code(ctx, t, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "128-bit integer types (i128/u128) are not supported");
    }
    return fail_fmt(ctx, t, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "unsupported top-level const type %.*s",
                    (int)t->as.atom.len, t->as.atom.data);
  }
  return fail_code(ctx, t, ANL_DIAG_UNSUPPORTED, "TYPE",
                   "unsupported top-level const type (allowed: integer scalars, "
                   "f32/f64, bool, string)");
}

static bool const_value_matches_desc(const anl_const_value *v,
                                     const anl_const_value *desc) {
  if (v->kind != desc->kind) return false;
  if (v->kind == ANL_CONST_INT) {
    return v->bits == desc->bits && v->is_signed == desc->is_signed;
  }
  if (v->kind == ANL_CONST_FLOAT) {
    return v->bits == desc->bits;
  }
  return true;
}

static bool const_parse_int_literal(anl_ctx *ctx, const anl_sexpr *lit,
                                    unsigned bits, bool is_signed,
                                    uint64_t *out_raw) {
  if (!is_atom(lit) || lit->as.atom.len == 0) {
    return fail_code(ctx, lit, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "invalid integer literal in top-level const");
  }
  const char *text = lit->as.atom.data;
  const size_t len = lit->as.atom.len;
  size_t start = 0;
  bool negative = false;
  if (text[0] == '-') {
    if (!is_signed || len == 1) {
      return fail_code(ctx, lit, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "invalid integer literal in top-level const");
    }
    negative = true;
    start = 1;
  }
  uint64_t magnitude = 0;
  for (size_t i = start; i < len; ++i) {
    unsigned char c = (unsigned char)text[i];
    if (c < '0' || c > '9') {
      return fail_code(ctx, lit, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "invalid integer literal in top-level const");
    }
    unsigned digit = (unsigned)(c - '0');
    if (magnitude > (UINT64_MAX - digit) / 10u) {
      return fail_code(ctx, lit, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "integer literal overflows in top-level const");
    }
    magnitude = magnitude * 10u + digit;
  }
  const uint64_t mask = const_int_mask(bits);
  if (is_signed) {
    const uint64_t min_mag = bits == 64u ? ((uint64_t)1u << 63u)
                                         : ((uint64_t)1u << (bits - 1u));
    const uint64_t max_mag = min_mag - 1u;
    if (negative) {
      if (magnitude > min_mag) {
        return fail_code(ctx, lit, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "integer literal out of range in top-level const");
      }
      *out_raw = (uint64_t)(0u - magnitude) & mask;
    } else {
      if (magnitude > max_mag) {
        return fail_code(ctx, lit, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "integer literal out of range in top-level const");
      }
      *out_raw = magnitude & mask;
    }
  } else {
    if (negative || magnitude > mask) {
      return fail_code(ctx, lit, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "integer literal out of range in top-level const");
    }
    *out_raw = magnitude;
  }
  return true;
}

static bool const_parse_float_literal(anl_ctx *ctx, const anl_sexpr *lit,
                                      unsigned bits, double *out) {
  if (!is_atom(lit) || lit->as.atom.len == 0 || lit->as.atom.len >= 64u) {
    return fail_code(ctx, lit, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "invalid floating literal in top-level const");
  }
  const char *text = lit->as.atom.data;
  const size_t len = lit->as.atom.len;
  bool has_digit = false;
  for (size_t i = 0; i < len; ++i) {
    unsigned char c = (unsigned char)text[i];
    if (c >= '0' && c <= '9') {
      has_digit = true;
    } else if (c != '+' && c != '-' && c != '.' && c != 'e' && c != 'E') {
      return fail_code(ctx, lit, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "invalid floating literal in top-level const");
    }
  }
  if (!has_digit) {
    return fail_code(ctx, lit, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "invalid floating literal in top-level const");
  }
  char buffer[64];
  memcpy(buffer, text, len);
  buffer[len] = '\0';
  char *end = NULL;
  double value = strtod(buffer, &end);
  if (end == buffer || *end != '\0') {
    return fail_code(ctx, lit, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "invalid floating literal in top-level const");
  }
  if (bits == 32u) value = (double)(float)value;
  *out = value;
  return true;
}

static bool const_eval_expr_h(anl_ctx *ctx, size_t owner,
                              const anl_sexpr *expr,
                              const anl_const_value *hint,
                              anl_const_value *out);
static bool const_eval_entry(anl_ctx *ctx, size_t idx, const anl_sexpr *at,
                             anl_const_value *out);

static bool const_eval_require_kind(anl_ctx *ctx, const anl_sexpr *at,
                                    const anl_const_value *v,
                                    anl_const_kind kind, const char *what) {
  if (v->kind != kind) {
    return fail_fmt(ctx, at, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "top-level const %s requires %s", what,
                    kind == ANL_CONST_INT ? "an integer" :
                    kind == ANL_CONST_FLOAT ? "a float" :
                    kind == ANL_CONST_BOOL ? "a bool" : "a string");
  }
  return true;
}

static bool const_atom_numeric_like(const anl_sexpr *e) {
  if (!is_atom(e) || e->as.atom.len == 0) return false;
  char c = e->as.atom.data[0];
  return (c >= '0' && c <= '9') || c == '-' || c == '+' || c == '.';
}

static bool const_atom_looks_float(const anl_sexpr *e) {
  if (!is_atom(e)) return false;
  for (size_t i = 0; i < e->as.atom.len; ++i) {
    char c = e->as.atom.data[i];
    if (c == '.' || c == 'e' || c == 'E') return true;
  }
  return false;
}

static bool const_eval_pair(anl_ctx *ctx, size_t owner,
                            const anl_sexpr *ea, const anl_sexpr *eb,
                            const anl_const_value *hint,
                            anl_const_value *a, anl_const_value *b) {
  memset(a, 0, sizeof(*a));
  memset(b, 0, sizeof(*b));
  const bool a_bare = const_atom_numeric_like(ea);
  const bool b_bare = const_atom_numeric_like(eb);
  if (a_bare && !b_bare) {
    if (!const_eval_expr_h(ctx, owner, eb, hint, b)) return false;
    return const_eval_expr_h(ctx, owner, ea, b, a);
  }
  if (!a_bare && b_bare) {
    if (!const_eval_expr_h(ctx, owner, ea, hint, a)) return false;
    return const_eval_expr_h(ctx, owner, eb, a, b);
  }
  if (a_bare && b_bare &&
      (hint == NULL ||
       (hint->kind != ANL_CONST_INT && hint->kind != ANL_CONST_FLOAT))) {
    anl_const_value def;
    memset(&def, 0, sizeof(def));
    if (const_atom_looks_float(ea) || const_atom_looks_float(eb)) {
      def.kind = ANL_CONST_FLOAT;
      def.bits = 64;
    } else {
      def.kind = ANL_CONST_INT;
      def.bits = 64;
      def.is_signed = true;
    }
    return const_eval_expr_h(ctx, owner, ea, &def, a) &&
           const_eval_expr_h(ctx, owner, eb, &def, b);
  }
  if (!const_eval_expr_h(ctx, owner, ea, hint, a)) return false;
  const anl_const_value *bhint = hint;
  if (bhint == NULL ||
      (bhint->kind != ANL_CONST_INT && bhint->kind != ANL_CONST_FLOAT)) {
    bhint = a;
  }
  return const_eval_expr_h(ctx, owner, eb, bhint, b);
}

static bool const_eval_expr_h(anl_ctx *ctx, size_t owner,
                              const anl_sexpr *expr,
                              const anl_const_value *hint,
                              anl_const_value *out) {
  memset(out, 0, sizeof(*out));
  if (expr == NULL) {
    return fail_code(ctx, NULL, ANL_DIAG_UNSUPPORTED, "ANL",
                     "cannot evaluate empty top-level const expression");
  }
  if (expr->kind == ANL_SEXPR_STRING) {
    out->kind = ANL_CONST_STRING;
    out->data = expr->as.string.data;
    out->len = expr->as.string.len;
    return true;
  }
  if (is_atom(expr)) {
    if (atom_is(expr, "true") || atom_is(expr, "false")) {
      out->kind = ANL_CONST_BOOL;
      out->b = atom_is(expr, "true");
      return true;
    }
    size_t idx = 0;
    if (const_lookup_name(ctx, expr, &idx)) {
      if (idx > owner && ctx->consts[owner].forward_at == NULL) {
        ctx->consts[owner].forward_at = expr;
        ctx->consts[owner].forward_name = ctx->consts[idx].name;
      }
      return const_eval_entry(ctx, idx, expr, out);
    }
    if (const_atom_numeric_like(expr)) {
      anl_const_value def;
      memset(&def, 0, sizeof(def));
      const anl_const_value *desc = hint;
      if (desc == NULL ||
          (desc->kind != ANL_CONST_INT && desc->kind != ANL_CONST_FLOAT)) {
        if (const_atom_looks_float(expr)) {
          def.kind = ANL_CONST_FLOAT;
          def.bits = 64;
        } else {
          def.kind = ANL_CONST_INT;
          def.bits = 64;
          def.is_signed = true;
        }
        desc = &def;
      }
      if (desc->kind == ANL_CONST_INT) {
        out->kind = ANL_CONST_INT;
        out->bits = desc->bits;
        out->is_signed = desc->is_signed;
        return const_parse_int_literal(ctx, expr, desc->bits,
                                       desc->is_signed, &out->raw);
      }
      out->kind = ANL_CONST_FLOAT;
      out->bits = desc->bits;
      return const_parse_float_literal(ctx, expr, desc->bits, &out->f);
    }
    return fail_fmt(ctx, expr, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown top-level const %.*s",
                    (int)expr->as.atom.len, expr->as.atom.data);
  }
  if (!is_list(expr) || expr->as.list.len == 0 ||
      !is_atom(expr->as.list.items[0])) {
    return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "invalid top-level const expression");
  }
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  const anl_sexpr *head = items[0];

  if (atom_is(head, "const")) {
    if (len < 2) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "const literal requires a type");
    }
    anl_const_value desc;
    if (!const_parse_type_desc(ctx, items[1], &desc)) return false;
    if (desc.kind == ANL_CONST_BOOL) {
      if (len != 3 || (!atom_is(items[2], "true") &&
                       !atom_is(items[2], "false"))) {
        return fail_code(ctx, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                         "boolean literal must be true or false");
      }
      out->kind = ANL_CONST_BOOL;
      out->b = atom_is(items[2], "true");
      return true;
    }
    if (desc.kind == ANL_CONST_INT) {
      if (len != 3) {
        return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "integer literal takes a type and one literal");
      }
      out->kind = ANL_CONST_INT;
      out->bits = desc.bits;
      out->is_signed = desc.is_signed;
      return const_parse_int_literal(ctx, items[2], desc.bits,
                                     desc.is_signed, &out->raw);
    }
    if (desc.kind == ANL_CONST_FLOAT) {
      if (len != 3) {
        return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "floating literal takes a type and one literal");
      }
      out->kind = ANL_CONST_FLOAT;
      out->bits = desc.bits;
      return const_parse_float_literal(ctx, items[2], desc.bits, &out->f);
    }
    if (len != 3 || items[2]->kind != ANL_SEXPR_STRING) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "string literal requires one string");
    }
    out->kind = ANL_CONST_STRING;
    out->data = items[2]->as.string.data;
    out->len = items[2]->as.string.len;
    return true;
  }

  if (atom_is(head, "str.concat") || atom_is(head, "str.eq") ||
      atom_is(head, "str.len") || atom_is(head, "str.slice")) {
    if (atom_is(head, "str.len")) {
      if (len != 2) {
        return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "str.len takes one string");
      }
      anl_const_value a;
      memset(&a, 0, sizeof(a));
      if (!const_eval_expr_h(ctx, owner, items[1], NULL, &a)) return false;
      if (!const_eval_require_kind(ctx, items[1], &a, ANL_CONST_STRING,
                                   "str.len")) {
        return false;
      }
      out->kind = ANL_CONST_INT;
      out->bits = 64;
      out->is_signed = false;
      out->raw = (uint64_t)a.len;
      return true;
    }
    if (atom_is(head, "str.slice")) {
      if (len != 4) {
        return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "str.slice takes string, start, len");
      }
      anl_const_value a;
      anl_const_value st;
      anl_const_value ln;
      anl_const_value u64hint;
      memset(&a, 0, sizeof(a));
      memset(&st, 0, sizeof(st));
      memset(&ln, 0, sizeof(ln));
      memset(&u64hint, 0, sizeof(u64hint));
      u64hint.kind = ANL_CONST_INT;
      u64hint.bits = 64;
      u64hint.is_signed = false;
      if (!const_eval_expr_h(ctx, owner, items[1], NULL, &a) ||
          !const_eval_expr_h(ctx, owner, items[2], &u64hint, &st) ||
          !const_eval_expr_h(ctx, owner, items[3], &u64hint, &ln)) {
        return false;
      }
      if (a.kind != ANL_CONST_STRING) {
        return fail_code(ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "str.slice requires a string");
      }
      if (st.kind != ANL_CONST_INT || st.bits != 64u || st.is_signed ||
          ln.kind != ANL_CONST_INT || ln.bits != 64u || ln.is_signed) {
        return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "str.slice bounds must be u64 in top-level const");
      }
      size_t start = (size_t)st.raw;
      size_t take = (size_t)ln.raw;
      if (start > a.len) start = a.len;
      if (take > a.len - start) take = a.len - start;
      out->kind = ANL_CONST_STRING;
      out->data = a.data + start;
      out->len = take;
      return true;
    }
    if (len != 3) {
      return fail_fmt(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "%.*s takes two operands in top-level const",
                      (int)head->as.atom.len, head->as.atom.data);
    }
    anl_const_value a;
    anl_const_value b;
    memset(&a, 0, sizeof(a));
    memset(&b, 0, sizeof(b));
    if (!const_eval_expr_h(ctx, owner, items[1], NULL, &a) ||
        !const_eval_expr_h(ctx, owner, items[2], NULL, &b)) {
      return false;
    }
    if (!const_eval_require_kind(ctx, items[1], &a, ANL_CONST_STRING,
                                 "string operation") ||
        !const_eval_require_kind(ctx, items[2], &b, ANL_CONST_STRING,
                                 "string operation")) {
      return false;
    }
    if (atom_is(head, "str.eq")) {
      out->kind = ANL_CONST_BOOL;
      out->b = a.len == b.len &&
               (a.len == 0u || memcmp(a.data, b.data, a.len) == 0);
      return true;
    }
    if (a.len > (size_t)-1 - b.len) {
      return fail_code(ctx, expr, ANL_DIAG_OUT_OF_MEMORY, "ANL",
                       "string concat length overflow");
    }
    size_t total = a.len + b.len;
    char *buf = (char *)anl_arena_alloc(ctx->arena, total + 1u, 1);
    if (buf == NULL) {
      ctx->oom = true;
      ctx->failed = true;
      return false;
    }
    if (a.len > 0u) memcpy(buf, a.data, a.len);
    if (b.len > 0u) memcpy(buf + a.len, b.data, b.len);
    buf[total] = '\0';
    out->kind = ANL_CONST_STRING;
    out->data = buf;
    out->len = total;
    return true;
  }

  if (atom_is(head, "add") || atom_is(head, "sub") || atom_is(head, "mul") ||
      atom_is(head, "add.sat") || atom_is(head, "sub.sat") ||
      atom_is(head, "mul.sat") || atom_is(head, "band") ||
      atom_is(head, "bor") || atom_is(head, "bxor") ||
      atom_is(head, "shl") || atom_is(head, "shr")) {
    if (len != 3) {
      return fail_fmt(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "%.*s takes two operands in top-level const",
                      (int)head->as.atom.len, head->as.atom.data);
    }
    anl_const_value a;
    anl_const_value b;
    if (!const_eval_pair(ctx, owner, items[1], items[2], hint, &a, &b)) {
      return false;
    }
    if (a.kind != ANL_CONST_INT || b.kind != ANL_CONST_INT ||
        a.bits != b.bits || a.is_signed != b.is_signed) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "arithmetic operands must have the same integer type");
    }
    const unsigned bits = a.bits;
    const uint64_t mask = const_int_mask(bits);
    out->kind = ANL_CONST_INT;
    out->bits = bits;
    out->is_signed = a.is_signed;
    if (atom_is(head, "band")) {
      out->raw = (a.raw & b.raw) & mask;
      return true;
    }
    if (atom_is(head, "bor")) {
      out->raw = (a.raw | b.raw) & mask;
      return true;
    }
    if (atom_is(head, "bxor")) {
      out->raw = (a.raw ^ b.raw) & mask;
      return true;
    }
    if (atom_is(head, "shl") || atom_is(head, "shr")) {
      uint64_t count = b.raw & mask;
      if (count >= bits) count %= bits;
      if (atom_is(head, "shl")) {
        out->raw = (uint64_t)((anl_const_u128)(a.raw & mask) << count) & mask;
      } else if (a.is_signed) {
        out->raw = (uint64_t)(const_raw_signed(a.raw, bits) >> count) & mask;
      } else {
        out->raw = (a.raw & mask) >> count;
      }
      return true;
    }
    const bool sat = atom_is(head, "add.sat") || atom_is(head, "sub.sat") ||
                     atom_is(head, "mul.sat");
    const bool is_add = atom_is(head, "add") || atom_is(head, "add.sat");
    const bool is_sub = atom_is(head, "sub") || atom_is(head, "sub.sat");
    anl_const_i128 result = 0;
    if (a.is_signed) {
      anl_const_i128 x = (anl_const_i128)const_raw_signed(a.raw, bits);
      anl_const_i128 y = (anl_const_i128)const_raw_signed(b.raw, bits);
      result = is_add ? x + y : is_sub ? x - y : x * y;
      if (sat) {
        const anl_const_i128 min = -((anl_const_i128)1 << (bits - 1u));
        const anl_const_i128 max = ((anl_const_i128)1 << (bits - 1u)) - 1;
        if (result < min) result = min;
        if (result > max) result = max;
      }
    } else {
      anl_const_u128 x = (anl_const_u128)(a.raw & mask);
      anl_const_u128 y = (anl_const_u128)(b.raw & mask);
      if (is_sub && x < y) {
        if (sat) {
          result = 0;
        } else {
          result = (anl_const_i128)(x - y);
        }
      } else {
        anl_const_u128 ures = is_add ? x + y : is_sub ? x - y : x * y;
        if (sat && ures > (anl_const_u128)mask) ures = (anl_const_u128)mask;
        result = (anl_const_i128)ures;
      }
    }
    out->raw = (uint64_t)result & mask;
    return true;
  }

  if (atom_is(head, "bitnot")) {
    if (len != 2) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "bitnot takes one operand in top-level const");
    }
    anl_const_value a;
    memset(&a, 0, sizeof(a));
    if (!const_eval_expr_h(ctx, owner, items[1], hint, &a)) return false;
    if (a.kind != ANL_CONST_INT) {
      return fail_code(ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "bitnot requires an integer");
    }
    out->kind = ANL_CONST_INT;
    out->bits = a.bits;
    out->is_signed = a.is_signed;
    out->raw = (~a.raw) & const_int_mask(a.bits);
    return true;
  }

  if (atom_is(head, "fadd") || atom_is(head, "fsub") ||
      atom_is(head, "fmul") || atom_is(head, "fdiv")) {
    if (len != 3) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "float operation takes two operands");
    }
    anl_const_value a;
    anl_const_value b;
    if (!const_eval_pair(ctx, owner, items[1], items[2], hint, &a, &b)) {
      return false;
    }
    if (a.kind != ANL_CONST_FLOAT || b.kind != ANL_CONST_FLOAT ||
        a.bits != b.bits) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "float operands must be f32 or f64 of the same type");
    }
    double r = 0.0;
    if (atom_is(head, "fadd")) r = a.f + b.f;
    else if (atom_is(head, "fsub")) r = a.f - b.f;
    else if (atom_is(head, "fmul")) r = a.f * b.f;
    else r = a.f / b.f;
    if (a.bits == 32u) r = (double)(float)r;
    out->kind = ANL_CONST_FLOAT;
    out->bits = a.bits;
    out->f = r;
    return true;
  }

  if (atom_is(head, "eq") || atom_is(head, "ne") || atom_is(head, "lt") ||
      atom_is(head, "le") || atom_is(head, "gt") || atom_is(head, "ge")) {
    if (len != 3) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "comparison takes two operands");
    }
    anl_const_value a;
    anl_const_value b;
    if (!const_eval_pair(ctx, owner, items[1], items[2], hint, &a, &b)) {
      return false;
    }
    const bool eq = atom_is(head, "eq");
    const bool ne = atom_is(head, "ne");
    const bool lt = atom_is(head, "lt");
    const bool le = atom_is(head, "le");
    const bool gt = atom_is(head, "gt");
    bool result = false;
    if (a.kind == ANL_CONST_INT && b.kind == ANL_CONST_INT) {
      if (a.bits != b.bits || a.is_signed != b.is_signed) {
        return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "comparison operands must have the same type");
      }
      if (a.is_signed) {
        int64_t x = const_raw_signed(a.raw, a.bits);
        int64_t y = const_raw_signed(b.raw, b.bits);
        result = eq ? x == y : ne ? x != y : lt ? x < y :
                 le ? x <= y : gt ? x > y : x >= y;
      } else {
        uint64_t x = a.raw & const_int_mask(a.bits);
        uint64_t y = b.raw & const_int_mask(b.bits);
        result = eq ? x == y : ne ? x != y : lt ? x < y :
                 le ? x <= y : gt ? x > y : x >= y;
      }
    } else if (a.kind == ANL_CONST_FLOAT && b.kind == ANL_CONST_FLOAT) {
      if (a.bits != b.bits) {
        return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "comparison operands must have the same type");
      }
      double x = a.f;
      double y = b.f;
      if (eq) result = x == y;
      else if (ne) result = (x != y) && x == x && y == y;
      else if (lt) result = x < y;
      else if (le) result = x <= y;
      else if (gt) result = x > y;
      else result = x >= y;
    } else if (a.kind == ANL_CONST_BOOL && b.kind == ANL_CONST_BOOL) {
      if (!eq && !ne) {
        return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "bool comparison supports only eq and ne");
      }
      result = eq ? a.b == b.b : a.b != b.b;
    } else if (a.kind == ANL_CONST_STRING && b.kind == ANL_CONST_STRING) {
      size_t n = a.len < b.len ? a.len : b.len;
      int cmp = n == 0u ? 0 : memcmp(a.data, b.data, n);
      if (cmp == 0) cmp = a.len < b.len ? -1 : a.len > b.len ? 1 : 0;
      result = eq ? cmp == 0 : ne ? cmp != 0 : lt ? cmp < 0 :
               le ? cmp <= 0 : gt ? cmp > 0 : cmp >= 0;
    } else {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "comparison operands must have the same type");
    }
    out->kind = ANL_CONST_BOOL;
    out->b = result;
    return true;
  }

  if (atom_is(head, "not") || atom_is(head, "and") || atom_is(head, "or")) {
    const bool unary = atom_is(head, "not");
    if (len != (unary ? 2u : 3u)) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "invalid boolean operation");
    }
    anl_const_value a;
    memset(&a, 0, sizeof(a));
    if (!const_eval_expr_h(ctx, owner, items[1], NULL, &a)) return false;
    if (a.kind != ANL_CONST_BOOL) {
      return fail_code(ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "boolean operands must have type bool");
    }
    bool r = false;
    if (unary) {
      r = !a.b;
    } else {
      anl_const_value b;
      memset(&b, 0, sizeof(b));
      if (!const_eval_expr_h(ctx, owner, items[2], NULL, &b)) return false;
      if (b.kind != ANL_CONST_BOOL) {
        return fail_code(ctx, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "boolean operands must have type bool");
      }
      r = atom_is(head, "and") ? (a.b && b.b) : (a.b || b.b);
    }
    out->kind = ANL_CONST_BOOL;
    out->b = r;
    return true;
  }

  if (atom_is(head, "select") || atom_is(head, "if")) {
    if (len != 4) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "conditional takes condition, then, else");
    }
    anl_const_value c;
    anl_const_value a;
    anl_const_value b;
    memset(&c, 0, sizeof(c));
    memset(&a, 0, sizeof(a));
    memset(&b, 0, sizeof(b));
    if (!const_eval_expr_h(ctx, owner, items[1], NULL, &c)) return false;
    if (c.kind != ANL_CONST_BOOL) {
      return fail_code(ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "condition must have type bool");
    }
    if (!const_eval_pair(ctx, owner, items[2], items[3], hint, &a, &b)) {
      return false;
    }
    if (a.kind != b.kind ||
        (a.kind == ANL_CONST_INT &&
         (a.bits != b.bits || a.is_signed != b.is_signed)) ||
        (a.kind == ANL_CONST_FLOAT && a.bits != b.bits)) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "conditional branches must have the same type");
    }
    *out = c.b ? a : b;
    return true;
  }

  if (atom_is(head, "cast")) {
    if (len != 4 || !is_atom(items[1])) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "cast must be (cast MODE TYPE EXPR) in top-level const");
    }
    const anl_sexpr *mode = items[1];
    if (atom_is(mode, "checked")) {
      return fail_code(ctx, expr, ANL_DIAG_UNSUPPORTED, "ANL",
                       "cannot evaluate top-level const: checked cast has result type");
    }
    if (!atom_is(mode, "wrap") && !atom_is(mode, "bits")) {
      return fail_code(ctx, expr, ANL_DIAG_UNSUPPORTED, "ANL",
                       "cannot evaluate top-level const: unsupported cast mode");
    }
    anl_const_value to;
    if (!const_parse_type_desc(ctx, items[2], &to)) return false;
    if (to.kind != ANL_CONST_INT && to.kind != ANL_CONST_FLOAT) {
      return fail_code(ctx, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                       "cast requires numeric source and target types");
    }
    anl_const_value a;
    memset(&a, 0, sizeof(a));
    if (!const_eval_expr_h(ctx, owner, items[3], &to, &a)) return false;
    if (a.kind != ANL_CONST_INT && a.kind != ANL_CONST_FLOAT) {
      return fail_code(ctx, items[3], ANL_DIAG_TYPE_INVALID, "TYPE",
                       "cast requires numeric source and target types");
    }
    if (atom_is(mode, "wrap")) {
      if (a.kind != ANL_CONST_INT || to.kind != ANL_CONST_INT) {
        return fail_code(ctx, mode, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "wrap cast requires integer types");
      }
      const anl_const_i128 numeric =
          a.is_signed ? (anl_const_i128)const_raw_signed(a.raw, a.bits)
                      : (anl_const_i128)(a.raw & const_int_mask(a.bits));
      out->kind = ANL_CONST_INT;
      out->bits = to.bits;
      out->is_signed = to.is_signed;
      out->raw = (uint64_t)numeric & const_int_mask(to.bits);
      return true;
    }
    if (a.bits != to.bits || a.bits == 0u) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "bits cast requires equal bit widths");
    }
    if (a.kind == ANL_CONST_INT && to.kind == ANL_CONST_INT) {
      const anl_const_i128 numeric =
          a.is_signed ? (anl_const_i128)const_raw_signed(a.raw, a.bits)
                      : (anl_const_i128)(a.raw & const_int_mask(a.bits));
      out->kind = ANL_CONST_INT;
      out->bits = to.bits;
      out->is_signed = to.is_signed;
      out->raw = (uint64_t)numeric & const_int_mask(to.bits);
      return true;
    }
    if (a.kind == ANL_CONST_FLOAT && to.kind == ANL_CONST_INT) {
      uint64_t raw = 0;
      if (a.bits == 32u) {
        float f = (float)a.f;
        uint32_t u = 0;
        memcpy(&u, &f, sizeof(u));
        raw = (uint64_t)u;
      } else {
        double d = a.f;
        memcpy(&raw, &d, sizeof(raw));
      }
      out->kind = ANL_CONST_INT;
      out->bits = to.bits;
      out->is_signed = to.is_signed;
      out->raw = raw & const_int_mask(to.bits);
      return true;
    }
    if (a.kind == ANL_CONST_INT && to.kind == ANL_CONST_FLOAT) {
      uint64_t raw = a.raw & const_int_mask(a.bits);
      double d = 0.0;
      if (to.bits == 32u) {
        uint32_t u = (uint32_t)raw;
        float f = 0.0f;
        memcpy(&f, &u, sizeof(f));
        d = (double)f;
      } else {
        memcpy(&d, &raw, sizeof(d));
      }
      out->kind = ANL_CONST_FLOAT;
      out->bits = to.bits;
      out->f = d;
      return true;
    }
    if (a.kind == ANL_CONST_FLOAT && to.kind == ANL_CONST_FLOAT) {
      double d = a.f;
      if (to.bits == 32u) d = (double)(float)d;
      out->kind = ANL_CONST_FLOAT;
      out->bits = to.bits;
      out->f = d;
      return true;
    }
    return fail_code(ctx, expr, ANL_DIAG_UNSUPPORTED, "ANL",
                     "cannot evaluate top-level const cast");
  }

  if (atom_is(head, "call")) {
    if (len < 2) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "call in top-level const requires a target");
    }
    const anl_sexpr *target = items[1];
    const anl_sexpr *fname = target;
    if (is_list(target) && is_form(target, "inst") &&
        target->as.list.len >= 2 && is_atom(target->as.list.items[1])) {
      fname = target->as.list.items[1];
    }
    if (!is_atom(fname)) {
      return fail_code(ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "invalid call target in top-level const");
    }
    anl_fn_info *info = find_fn_info(ctx, fname);
    if (info == NULL) {
      return fail_fmt(ctx, fname, ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown function %.*s in top-level const initializer",
                      (int)fname->as.atom.len, fname->as.atom.data);
    }
    if (effects_mask_expr(info->effects) != 0u) {
      return fail_fmt(ctx, expr, ANL_DIAG_E_EFFECT_MISMATCH, "EFFECT",
                      "top-level const initializer must be pure: call to %.*s "
                      "declares effects",
                      (int)fname->as.atom.len, fname->as.atom.data);
    }
    return fail_fmt(ctx, expr, ANL_DIAG_UNSUPPORTED, "ANL",
                    "cannot evaluate top-level const: call to %.*s is not a "
                    "literal or constant combination",
                    (int)fname->as.atom.len, fname->as.atom.data);
  }

  if (atom_is(head, "print") || atom_is(head, "println") ||
      atom_is(head, "eprint") || atom_is(head, "call.fn") ||
      atom_is(head, "call.extern") || atom_is(head, "call.fnptr")) {
    return fail_code(ctx, expr, ANL_DIAG_E_EFFECT_MISMATCH, "EFFECT",
                     "top-level const initializer must be pure");
  }
  if (is_atom(head) &&
      ((head->as.atom.len >= 5u &&
        memcmp(head->as.atom.data, "file.", 5u) == 0) ||
       (head->as.atom.len >= 6u &&
        memcmp(head->as.atom.data, "stdin.", 6u) == 0) ||
       (head->as.atom.len >= 7u &&
        memcmp(head->as.atom.data, "stdout.", 7u) == 0) ||
       (head->as.atom.len >= 7u &&
        memcmp(head->as.atom.data, "stderr.", 7u) == 0) ||
       (head->as.atom.len >= 7u &&
        memcmp(head->as.atom.data, "stderr.", 7u) == 0) ||
       (head->as.atom.len >= 4u &&
        memcmp(head->as.atom.data, "env.", 4u) == 0) ||
       (head->as.atom.len >= 4u &&
        memcmp(head->as.atom.data, "net.", 4u) == 0) ||
       (head->as.atom.len >= 4u &&
        memcmp(head->as.atom.data, "tls.", 4u) == 0) ||
       (head->as.atom.len >= 8u &&
        memcmp(head->as.atom.data, "process.", 8u) == 0) ||
       (head->as.atom.len >= 3u &&
        memcmp(head->as.atom.data, "os.", 3u) == 0) ||
       (head->as.atom.len >= 5u &&
        memcmp(head->as.atom.data, "sync.", 5u) == 0) ||
       (head->as.atom.len >= 7u &&
        memcmp(head->as.atom.data, "thread.", 7u) == 0) ||
       (head->as.atom.len >= 4u &&
        memcmp(head->as.atom.data, "lib.", 4u) == 0))) {
    return fail_code(ctx, expr, ANL_DIAG_E_EFFECT_MISMATCH, "EFFECT",
                     "top-level const initializer must be pure");
  }
  return fail_fmt(ctx, expr, ANL_DIAG_UNSUPPORTED, "ANL",
                  "cannot evaluate top-level const: unsupported operation %.*s",
                  (int)head->as.atom.len, head->as.atom.data);
}

static bool const_eval_entry(anl_ctx *ctx, size_t idx, const anl_sexpr *at,
                             anl_const_value *out) {
  anl_const_entry *entry = &ctx->consts[idx];
  if (entry->state == 1) {
    return fail_fmt(ctx, at, ANL_DIAG_UNSUPPORTED, "ANL",
                    "cannot evaluate top-level const: circular reference "
                    "(cycle) involving %.*s",
                    (int)entry->name->as.atom.len,
                    entry->name->as.atom.data);
  }
  if (entry->state == 2) {
    if (out != NULL) *out = entry->value;
    return true;
  }
  entry->state = 1;
  anl_const_value v;
  memset(&v, 0, sizeof(v));
  if (!const_eval_expr_h(ctx, idx, entry->expr, &entry->type_desc, &v)) {
    return false;
  }
  if (!const_value_matches_desc(&v, &entry->type_desc)) {
    char got[16];
    char want[16];
    const_type_label(v.kind, v.bits, v.is_signed, got, sizeof(got));
    const_type_label(entry->type_desc.kind, entry->type_desc.bits,
                     entry->type_desc.is_signed, want, sizeof(want));
    return fail_fmt(ctx, entry->expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "top-level const %.*s initializer has type %s, expected %s",
                    (int)entry->name->as.atom.len, entry->name->as.atom.data,
                    got, want);
  }
  entry->value = v;
  entry->state = 2;
  if (out != NULL) *out = v;
  return true;
}

static bool parse_const_decl(anl_ctx *ctx, const anl_sexpr *item,
                             size_t order) {
  if (!is_form(item, "const") || item->as.list.len < 4u ||
      !is_const_name_atom(item->as.list.items[1])) {
    return fail_code(ctx, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "top-level const must be (const NAME TYPE EXPR)");
  }
  const anl_sexpr *name = item->as.list.items[1];
  if (name_has_reserved_prefix(name)) {
    return fail_fmt(ctx, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                    "name %.*s uses reserved prefix anl_mono_",
                    (int)name->as.atom.len, name->as.atom.data);
  }
  if (is_primitive_type_atom_anl(name) ||
      is_builtin_type_form_atom(name) || atom_is(name, "true") ||
      atom_is(name, "false")) {
    return fail_fmt(ctx, name, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "const name %.*s is reserved",
                    (int)name->as.atom.len, name->as.atom.data);
  }
  size_t pos = 2u;
  bool is_private = false;
  if (pos < item->as.list.len &&
      (is_form(item->as.list.items[pos], "private") ||
       is_form(item->as.list.items[pos], "pub"))) {
    if (item->as.list.items[pos]->as.list.len != 1u) {
      return fail(ctx, item->as.list.items[pos],
                  "visibility annotation takes no arguments");
    }
    is_private = is_form(item->as.list.items[pos], "private");
    pos += 1u;
  }
  if (item->as.list.len != pos + 2u) {
    return fail_code(ctx, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "top-level const must be (const NAME TYPE EXPR)");
  }
  const anl_sexpr *type = item->as.list.items[pos];
  const anl_sexpr *expr = item->as.list.items[pos + 1u];
  if (const_lookup_name(ctx, name, NULL)) {
    return fail_fmt(ctx, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                    "duplicate top-level const name %.*s",
                    (int)name->as.atom.len, name->as.atom.data);
  }
  if (ctx->const_count == ctx->const_cap) {
    size_t nc = ctx->const_cap ? ctx->const_cap * 2u : 16u;
    if (nc < ctx->const_cap || nc > ((size_t)-1) / sizeof(*ctx->consts)) {
      ctx->oom = true;
      ctx->failed = true;
      return false;
    }
    anl_const_entry *grown =
        (anl_const_entry *)realloc(ctx->consts, nc * sizeof(*grown));
    if (grown == NULL) {
      ctx->oom = true;
      ctx->failed = true;
      return false;
    }
    ctx->consts = grown;
    ctx->const_cap = nc;
  }
  const anl_sexpr *saved = ctx->cur_type_params;
  ctx->cur_type_params = NULL;
  bool type_ok = validate_type_expr(ctx, type);
  ctx->cur_type_params = saved;
  if (!type_ok) return false;
  anl_const_value desc;
  if (!const_parse_type_desc(ctx, type, &desc)) return false;
  anl_const_entry *entry = &ctx->consts[ctx->const_count++];
  memset(entry, 0, sizeof(*entry));
  entry->decl = item;
  entry->name = name;
  entry->type = type;
  entry->expr = expr;
  entry->is_private = is_private;
  entry->order = order;
  entry->type_desc = desc;
  return true;
}

static bool const_check_duplicate_decls(anl_ctx *ctx) {
  for (size_t i = 0; i < ctx->const_count; ++i) {
    const anl_sexpr *name = ctx->consts[i].name;
    for (size_t f = 0; f < ctx->fn_count; ++f) {
      if (atoms_equal(ctx->fns[f].name, name)) {
        return fail_fmt(ctx, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                        "top-level const name %.*s duplicates a function name",
                        (int)name->as.atom.len, name->as.atom.data);
      }
    }
    if (is_list(ctx->module)) {
      for (size_t k = 2; k < ctx->module->as.list.len; ++k) {
        const anl_sexpr *item = ctx->module->as.list.items[k];
        if (is_form(item, "type") && item->as.list.len >= 3u &&
            is_atom(item->as.list.items[2]) &&
            atoms_equal(item->as.list.items[2], name)) {
          return fail_fmt(ctx, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                          "top-level const name %.*s duplicates a type name",
                          (int)name->as.atom.len, name->as.atom.data);
        }
      }
    }
  }
  return true;
}

typedef enum anl_pat_kind {
  ANL_PAT_WILD,
  ANL_PAT_BIND,
  ANL_PAT_BOOL,
  ANL_PAT_INT,
  ANL_PAT_STRING,
  ANL_PAT_ENUM,
  ANL_PAT_RESULT_OK,
  ANL_PAT_RESULT_ERR,
  ANL_PAT_STRUCT
} anl_pat_kind;

typedef struct anl_pattern {
  anl_pat_kind kind;
  const anl_sexpr *at;
  const anl_sexpr *name;
  const anl_sexpr *variant_name;
  const anl_sexpr *lit;
  const anl_sexpr *type;
  const anl_sexpr *decl;
  size_t variant_idx;
  struct anl_pattern **subs;
  const anl_sexpr **field_names;
  size_t sub_count;
  bool irrefutable;
  uint64_t int_value;
} anl_pattern;

static anl_pattern *pat_alloc(anl_fn_gen *g, const anl_sexpr *at) {
  anl_pattern *p = (anl_pattern *)anl_arena_alloc(
      g->ctx->arena, sizeof(anl_pattern), _Alignof(anl_pattern));
  if (p == NULL) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return NULL;
  }
  memset(p, 0, sizeof(*p));
  p->at = at;
  return p;
}

static bool pat_int_type_info(const anl_sexpr *t, bool *is_signed,
                              unsigned *bits) {
  if (!is_atom(t) || t->as.atom.len < 2u) {
    return false;
  }
  char c = t->as.atom.data[0];
  if (c != 'i' && c != 'u') {
    return false;
  }
  unsigned value = 0;
  for (size_t i = 1; i < t->as.atom.len; ++i) {
    char d = t->as.atom.data[i];
    if (d < '0' || d > '9') {
      return false;
    }
    if (value > 1000u) {
      return false;
    }
    value = value * 10u + (unsigned)(d - '0');
  }
  if (value != 8u && value != 16u && value != 32u && value != 64u) {
    return false;
  }
  *is_signed = (c == 'i');
  *bits = value;
  return true;
}

static bool pat_atom_is_int_literal_candidate(const anl_sexpr *atom) {
  if (!is_atom(atom) || atom->as.atom.len == 0u) {
    return false;
  }
  char c = atom->as.atom.data[0];
  return c == '-' || (c >= '0' && c <= '9');
}

static bool pat_parse_int_literal(const anl_sexpr *atom, bool is_signed,
                                  unsigned bits, uint64_t *out) {
  const char *s = atom->as.atom.data;
  const size_t n = atom->as.atom.len;
  if (n == 0u) {
    return false;
  }
  bool negative = false;
  size_t i = 0;
  if (s[0] == '-') {
    if (!is_signed) {
      return false;
    }
    negative = true;
    i = 1u;
    if (i == n) {
      return false;
    }
  }
  uint64_t max_mag = 0;
  if (is_signed) {
    if (negative) {
      max_mag = bits == 64u ? ((uint64_t)1u << 63)
                            : ((uint64_t)1u << (bits - 1u));
    } else {
      max_mag = bits == 64u ? (((uint64_t)1u << 63) - 1u)
                            : (((uint64_t)1u << (bits - 1u)) - 1u);
    }
  } else {
    if (negative) {
      return false;
    }
    max_mag = bits == 64u ? UINT64_MAX
                          : (((uint64_t)1u << bits) - 1u);
  }
  uint64_t mag = 0;
  for (; i < n; ++i) {
    char c = s[i];
    if (c < '0' || c > '9') {
      return false;
    }
    uint64_t digit = (uint64_t)(c - '0');
    if (mag > (max_mag - digit) / 10u) {
      return false;
    }
    mag = mag * 10u + digit;
  }
  *out = negative ? (uint64_t)0u - mag : mag;
  return true;
}

static bool build_match_pattern(anl_fn_gen *g, const anl_sexpr *node,
                                const anl_sexpr *value_type,
                                anl_pattern **out, size_t depth) {
  if (depth > 32u) {
    return fail(g->ctx, node, "match pattern is too deeply nested");
  }
  if (node == NULL) {
    return fail(g->ctx, node, "invalid match pattern");
  }
  anl_pattern *p = pat_alloc(g, node);
  if (p == NULL) {
    return false;
  }
  p->type = value_type;
  anl_type_app vapp;
  const bool has_app = type_expr_app_info(value_type, &vapp);
  const anl_sexpr *edecl =
      has_app ? find_enum_decl(g->ctx, vapp.name) : NULL;
  const anl_sexpr *sdecl =
      has_app ? find_type_decl(g->ctx, vapp.name) : NULL;
  const bool value_bool = atom_is(value_type, "bool");
  const bool value_string = atom_is(value_type, "string");
  const bool value_result = type_is_result_expr(value_type);
  bool value_signed = false;
  unsigned value_bits = 0;
  const bool value_int =
      pat_int_type_info(value_type, &value_signed, &value_bits);

  if (is_atom(node)) {
    if (atom_is(node, "_")) {
      p->kind = ANL_PAT_WILD;
      p->irrefutable = true;
      *out = p;
      return true;
    }
    if (atom_is(node, "true") || atom_is(node, "false")) {
      if (!value_bool) {
        return fail_code(g->ctx, node, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "bool pattern requires a bool scrutinee");
      }
      p->kind = ANL_PAT_BOOL;
      p->lit = node;
      *out = p;
      return true;
    }
    if (pat_atom_is_int_literal_candidate(node)) {
      if (!value_int) {
        return fail_code(g->ctx, node, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "integer pattern requires an integer scrutinee");
      }
      uint64_t value = 0;
      if (!pat_parse_int_literal(node, value_signed, value_bits, &value)) {
        return fail_code(g->ctx, node, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "invalid or out-of-range integer literal in match pattern");
      }
      p->kind = ANL_PAT_INT;
      p->lit = node;
      p->int_value = value;
      *out = p;
      return true;
    }
    if (is_ident_atom(node)) {
      p->kind = ANL_PAT_BIND;
      p->name = node;
      p->irrefutable = true;
      *out = p;
      return true;
    }
    return fail(g->ctx, node, "invalid match pattern");
  }
  if (node->kind == ANL_SEXPR_STRING) {
    if (!value_string) {
      return fail_code(g->ctx, node, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "string pattern requires a string scrutinee");
    }
    p->kind = ANL_PAT_STRING;
    p->lit = node;
    *out = p;
    return true;
  }
  if (!is_list(node) || node->as.list.len == 0u ||
      !is_atom(node->as.list.items[0])) {
    return fail(g->ctx, node, "invalid match pattern");
  }
  const anl_sexpr **items = (const anl_sexpr **)node->as.list.items;
  const size_t nlen = node->as.list.len;
  const anl_sexpr *head = items[0];

  if (atom_is(head, "const")) {
    if (nlen != 3u || !is_atom(items[1])) {
      return fail(g->ctx, node,
                  "const pattern must be (const TYPE LITERAL)");
    }
    if (!sexpr_equal(items[1], value_type)) {
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "const pattern type does not match scrutinee type");
    }
    if (value_bool) {
      if (!atom_is(items[2], "true") && !atom_is(items[2], "false")) {
        return fail(g->ctx, items[2],
                    "boolean pattern must be true or false");
      }
      p->kind = ANL_PAT_BOOL;
      p->lit = items[2];
      *out = p;
      return true;
    }
    if (value_int) {
      if (!pat_atom_is_int_literal_candidate(items[2])) {
        return fail(g->ctx, items[2],
                    "invalid integer literal in match pattern");
      }
      uint64_t value = 0;
      if (!pat_parse_int_literal(items[2], value_signed, value_bits, &value)) {
        return fail_code(g->ctx, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                         "invalid or out-of-range integer literal in match pattern");
      }
      p->kind = ANL_PAT_INT;
      p->lit = items[2];
      p->int_value = value;
      *out = p;
      return true;
    }
    return fail_code(g->ctx, node, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                     "const pattern requires a bool or integer scrutinee");
  }
  if (atom_is(head, "string")) {
    if (!value_string) {
      return fail_code(g->ctx, node, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "string pattern requires a string scrutinee");
    }
    if (nlen != 2u || items[1]->kind != ANL_SEXPR_STRING) {
      return fail(g->ctx, node,
                  "string pattern must be (string \"...\")");
    }
    p->kind = ANL_PAT_STRING;
    p->lit = items[1];
    *out = p;
    return true;
  }

  if (edecl != NULL) {
    p->kind = ANL_PAT_ENUM;
    p->decl = edecl;
    p->variant_name = head;
    size_t idx = 0;
    const anl_sexpr *variant = NULL;
    if (!find_enum_variant(edecl, head, &idx, &variant)) {
      return fail(g->ctx, head, "unknown enum variant in pattern");
    }
    p->variant_idx = idx;
    const size_t fields = variant->as.list.len - 2u;
    if (nlen - 1u != fields) {
      return fail(g->ctx, node,
                  "pattern binding count does not match variant fields");
    }
    p->sub_count = fields;
    if (fields > 0u) {
      p->subs = (anl_pattern **)anl_arena_alloc(
          g->ctx->arena, fields * sizeof(anl_pattern *),
          _Alignof(anl_pattern *));
      p->field_names = (const anl_sexpr **)anl_arena_alloc(
          g->ctx->arena, fields * sizeof(anl_sexpr *),
          _Alignof(anl_sexpr *));
      if (p->subs == NULL || p->field_names == NULL) {
        g->ctx->oom = true;
        g->ctx->failed = true;
        return false;
      }
    }
    for (size_t k = 0; k < fields; ++k) {
      const anl_sexpr *fld = variant->as.list.items[2u + k];
      if (!is_list(fld) || fld->as.list.len != 3u ||
          !is_atom(fld->as.list.items[1])) {
        return fail(g->ctx, variant, "invalid enum field declaration");
      }
      const anl_sexpr *ftype = subst_type_for_decl(
          g->ctx, edecl, value_type, fld->as.list.items[2]);
      if (ftype == NULL) {
        return false;
      }
      p->field_names[k] = fld->as.list.items[1];
      anl_pattern *sub = NULL;
      if (!build_match_pattern(g, items[1u + k], ftype, &sub, depth + 1u)) {
        return false;
      }
      p->subs[k] = sub;
    }
    bool irref = true;
    for (size_t k = 0; k < fields; ++k) {
      if (!p->subs[k]->irrefutable) {
        irref = false;
        break;
      }
    }
    size_t variant_count = 0u;
    for (size_t i = 3u; i < edecl->as.list.len; ++i) {
      if (is_form(edecl->as.list.items[i], "variant")) {
        variant_count++;
      }
    }
    p->irrefutable = variant_count == 1u && irref;
    *out = p;
    return true;
  }

  if (value_result) {
    if (atom_is(head, "ok")) {
      if (nlen != 2u) {
        return fail(g->ctx, node, "result ok pattern takes one subpattern");
      }
      const anl_sexpr *inner = value_type->as.list.items[1];
      anl_pattern *sub = NULL;
      if (!build_match_pattern(g, items[1], inner, &sub, depth + 1u)) {
        return false;
      }
      p->kind = ANL_PAT_RESULT_OK;
      p->sub_count = 1u;
      p->subs = (anl_pattern **)anl_arena_alloc(
          g->ctx->arena, sizeof(anl_pattern *), _Alignof(anl_pattern *));
      if (p->subs == NULL) {
        g->ctx->oom = true;
        g->ctx->failed = true;
        return false;
      }
      p->subs[0] = sub;
      p->irrefutable = false;
      *out = p;
      return true;
    }
    if (atom_is(head, "err")) {
      if (nlen != 1u &&
          !(nlen == 2u && atom_is(items[1], "_"))) {
        return fail(g->ctx, node, "result err pattern takes no binding");
      }
      p->kind = ANL_PAT_RESULT_ERR;
      *out = p;
      return true;
    }
    return fail_code(g->ctx, node, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                     "result pattern must be (ok PATTERN) or (err)");
  }

  if (sdecl != NULL) {
    size_t spec_start = 1u;
    if (atom_is(head, "struct")) {
      if (nlen == 1u) {
        spec_start = 1u;
      } else {
        anl_type_app papp;
        const bool explicit_type =
            type_expr_app_info(items[1], &papp) &&
            atoms_equal(papp.name, sdecl->as.list.items[2]);
        if (explicit_type) {
          spec_start = 2u;
        } else if (is_list(items[1])) {
          spec_start = 1u;
        } else {
          return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                           "struct pattern type does not match scrutinee type");
        }
      }
    } else {
      if (!atoms_equal(head, sdecl->as.list.items[2])) {
        return fail_code(g->ctx, head, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "struct pattern type does not match scrutinee type");
      }
    }
    const anl_sexpr *dfields[128];
    size_t dfcount = 0;
    for (size_t i = 3u; i < sdecl->as.list.len; ++i) {
      if (is_form(sdecl->as.list.items[i], "field")) {
        if (dfcount >= 128u) {
          return fail(g->ctx, sdecl, "too many struct fields");
        }
        dfields[dfcount++] = sdecl->as.list.items[i];
      }
    }
    const size_t spec_count = nlen - spec_start;
    if (spec_count == 0u) {
      p->kind = ANL_PAT_STRUCT;
      p->decl = sdecl;
      p->irrefutable = true;
      *out = p;
      return true;
    }
    bool named = false;
    for (size_t k = 0; k < spec_count; ++k) {
      if (is_form(items[spec_start + k], "field")) {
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
        size_t fidx = 0;
        if (!find_type_field(sdecl, spec->as.list.items[0], &ftype, &fidx)) {
          shorthand = false;
          break;
        }
      }
      if (shorthand) {
        named = true;
      }
    }
    p->sub_count = spec_count;
    p->subs = (anl_pattern **)anl_arena_alloc(
        g->ctx->arena, spec_count * sizeof(anl_pattern *),
        _Alignof(anl_pattern *));
    p->field_names = (const anl_sexpr **)anl_arena_alloc(
        g->ctx->arena, spec_count * sizeof(anl_sexpr *),
        _Alignof(anl_sexpr *));
    if (p->subs == NULL || p->field_names == NULL) {
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    if (named) {
      for (size_t k = 0; k < spec_count; ++k) {
        const anl_sexpr *spec = items[spec_start + k];
        const anl_sexpr *fname = NULL;
        const anl_sexpr *fpat = NULL;
        if (is_form(spec, "field") && spec->as.list.len == 3u &&
            is_atom(spec->as.list.items[1])) {
          fname = spec->as.list.items[1];
          fpat = spec->as.list.items[2];
        } else if (is_list(spec) && spec->as.list.len == 2u &&
                   is_atom(spec->as.list.items[0])) {
          fname = spec->as.list.items[0];
          fpat = spec->as.list.items[1];
        } else {
          return fail(g->ctx, spec,
                      "named struct pattern fields must be (field NAME PATTERN)");
        }
        for (size_t j = 0; j < k; ++j) {
          if (atoms_equal(p->field_names[j], fname)) {
            return fail(g->ctx, fname, "duplicate struct field in pattern");
          }
        }
        const anl_sexpr *ftype = NULL;
        size_t fidx = 0;
        if (!find_type_field(sdecl, fname, &ftype, &fidx)) {
          return fail(g->ctx, fname, "unknown struct field in pattern");
        }
        ftype = subst_type_for_decl(g->ctx, sdecl, value_type, ftype);
        if (ftype == NULL) {
          return false;
        }
        p->field_names[k] = fname;
        anl_pattern *sub = NULL;
        if (!build_match_pattern(g, fpat, ftype, &sub, depth + 1u)) {
          return false;
        }
        p->subs[k] = sub;
      }
    } else {
      if (spec_count != dfcount) {
        return fail(g->ctx, node,
                    "struct pattern field count does not match struct fields");
      }
      for (size_t k = 0; k < spec_count; ++k) {
        const anl_sexpr *fld = dfields[k];
        const anl_sexpr *fname = fld->as.list.items[1];
        const anl_sexpr *ftype = subst_type_for_decl(
            g->ctx, sdecl, value_type, fld->as.list.items[2]);
        if (ftype == NULL) {
          return false;
        }
        p->field_names[k] = fname;
        anl_pattern *sub = NULL;
        if (!build_match_pattern(g, items[spec_start + k], ftype, &sub,
                                 depth + 1u)) {
          return false;
        }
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
    p->kind = ANL_PAT_STRUCT;
    p->decl = sdecl;
    p->irrefutable = irref;
    *out = p;
    return true;
  }

  return fail_code(g->ctx, node, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                   "pattern does not match scrutinee type");
}

static bool collect_pattern_bindings(anl_fn_gen *g, const anl_pattern *p,
                                     const anl_sexpr **names, size_t *count) {
  if (p->kind == ANL_PAT_BIND) {
    for (size_t i = 0; i < *count; ++i) {
      if (atoms_equal(names[i], p->name)) {
        return fail_code(g->ctx, p->name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                         "duplicate pattern binding");
      }
    }
    if (*count >= 64u) {
      return fail(g->ctx, p->name, "too many pattern bindings");
    }
    names[(*count)++] = p->name;
    return true;
  }
  if (p->kind == ANL_PAT_ENUM || p->kind == ANL_PAT_STRUCT) {
    for (size_t i = 0; i < p->sub_count; ++i) {
      if (!collect_pattern_bindings(g, p->subs[i], names, count)) {
        return false;
      }
    }
    return true;
  }
  if (p->kind == ANL_PAT_RESULT_OK && p->sub_count > 0u) {
    return collect_pattern_bindings(g, p->subs[0], names, count);
  }
  return true;
}

static const anl_pattern *pat_norm(const anl_pattern *p) {
  if (p == NULL) return NULL;
  if (p->kind == ANL_PAT_WILD || p->kind == ANL_PAT_BIND) return NULL;
  return p;
}

static bool pat_same_loose(const anl_pattern *a, const anl_pattern *b) {
  const bool aw = a == NULL || a->kind == ANL_PAT_WILD ||
                  a->kind == ANL_PAT_BIND;
  const bool bw = b == NULL || b->kind == ANL_PAT_WILD ||
                  b->kind == ANL_PAT_BIND;
  if (aw || bw) return aw && bw;
  if (a->kind != b->kind) return false;
  switch (a->kind) {
    case ANL_PAT_WILD:
    case ANL_PAT_BIND:
    case ANL_PAT_RESULT_ERR:
      return true;
    case ANL_PAT_BOOL:
      return atoms_equal(a->lit, b->lit);
    case ANL_PAT_INT:
      return a->int_value == b->int_value;
    case ANL_PAT_STRING:
      return sexpr_equal(a->lit, b->lit);
    case ANL_PAT_ENUM:
      if (a->variant_idx != b->variant_idx ||
          a->sub_count != b->sub_count) {
        return false;
      }
      for (size_t k = 0; k < a->sub_count; ++k) {
        if (!pat_same_loose(a->subs[k], b->subs[k])) return false;
      }
      return true;
    case ANL_PAT_RESULT_OK:
      if (a->sub_count != b->sub_count) return false;
      for (size_t k = 0; k < a->sub_count; ++k) {
        if (!pat_same_loose(a->subs[k], b->subs[k])) return false;
      }
      return true;
    case ANL_PAT_STRUCT:
      if (a->sub_count != b->sub_count) return false;
      for (size_t k = 0; k < a->sub_count; ++k) {
        size_t match = (size_t)-1;
        for (size_t j = 0; j < b->sub_count; ++j) {
          if (atoms_equal(a->field_names[k], b->field_names[j])) {
            match = j;
            break;
          }
        }
        if (match == (size_t)-1 ||
            !pat_same_loose(a->subs[k], b->subs[match])) {
          return false;
        }
      }
      return true;
  }
  return false;
}

typedef enum anl_pat_ctor_kind {
  ANL_PAT_CTOR_ENUM,
  ANL_PAT_CTOR_RESULT_OK,
  ANL_PAT_CTOR_RESULT_ERR,
  ANL_PAT_CTOR_BOOL,
  ANL_PAT_CTOR_INT,
  ANL_PAT_CTOR_STRING,
  ANL_PAT_CTOR_STRUCT
} anl_pat_ctor_kind;

typedef struct anl_pat_ctor {
  anl_pat_ctor_kind kind;
  size_t variant_idx;
  bool bool_value;
  uint64_t int_value;
  const anl_sexpr *str_lit;
  size_t arity;
  const anl_sexpr **field_names;
  const anl_sexpr **child_types;
} anl_pat_ctor;

static bool pat_arena_ptr_array(anl_fn_gen *g, size_t count, void **out) {
  *out = NULL;
  if (count == 0u) return true;
  if (count > ((size_t)-1) / sizeof(void *)) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return false;
  }
  void *mem = anl_arena_alloc(g->ctx->arena, count * sizeof(void *),
                              _Alignof(void *));
  if (mem == NULL) {
    g->ctx->oom = true;
    g->ctx->failed = true;
    return false;
  }
  *out = mem;
  return true;
}

static bool pat_ctor_alloc(anl_fn_gen *g, anl_pat_ctor *c, size_t arity) {
  c->arity = arity;
  c->field_names = NULL;
  c->child_types = NULL;
  if (arity == 0u) return true;
  void *names = NULL;
  void *types = NULL;
  if (!pat_arena_ptr_array(g, arity, &names) ||
      !pat_arena_ptr_array(g, arity, &types)) {
    return false;
  }
  c->field_names = (const anl_sexpr **)names;
  c->child_types = (const anl_sexpr **)types;
  for (size_t k = 0; k < arity; ++k) {
    c->field_names[k] = NULL;
    c->child_types[k] = NULL;
  }
  return true;
}

static bool pat_make_enum_ctor(anl_fn_gen *g, const anl_sexpr *decl,
                               const anl_sexpr *inst_type, size_t vidx,
                               anl_pat_ctor *c) {
  const anl_sexpr *variant = NULL;
  size_t k = 0;
  for (size_t i = 3u; i < decl->as.list.len; ++i) {
    const anl_sexpr *cand = decl->as.list.items[i];
    if (!is_form(cand, "variant") || cand->as.list.len < 2u) continue;
    if (k == vidx) {
      variant = cand;
      break;
    }
    k++;
  }
  if (variant == NULL) {
    return fail(g->ctx, decl, "match coverage enum variant missing");
  }
  memset(c, 0, sizeof(*c));
  c->kind = ANL_PAT_CTOR_ENUM;
  c->variant_idx = vidx;
  const size_t fields = variant->as.list.len - 2u;
  if (!pat_ctor_alloc(g, c, fields)) return false;
  for (size_t f = 0; f < fields; ++f) {
    const anl_sexpr *fld = variant->as.list.items[2u + f];
    if (!is_list(fld) || fld->as.list.len != 3u ||
        !is_atom(fld->as.list.items[1])) {
      return fail(g->ctx, variant, "invalid enum field declaration");
    }
    c->field_names[f] = fld->as.list.items[1];
    const anl_sexpr *ftype = subst_type_for_decl(
        g->ctx, decl, inst_type, fld->as.list.items[2]);
    if (ftype == NULL) return false;
    c->child_types[f] = ftype;
  }
  return true;
}

static bool pat_make_struct_ctor(anl_fn_gen *g, const anl_sexpr *decl,
                                 const anl_sexpr *inst_type,
                                 anl_pat_ctor *c) {
  size_t count = 0;
  for (size_t i = 3u; i < decl->as.list.len; ++i) {
    if (is_form(decl->as.list.items[i], "field")) count++;
  }
  memset(c, 0, sizeof(*c));
  c->kind = ANL_PAT_CTOR_STRUCT;
  if (!pat_ctor_alloc(g, c, count)) return false;
  size_t f = 0;
  for (size_t i = 3u; i < decl->as.list.len; ++i) {
    const anl_sexpr *fld = decl->as.list.items[i];
    if (!is_form(fld, "field")) continue;
    if (fld->as.list.len != 3u || !is_atom(fld->as.list.items[1])) {
      return fail(g->ctx, fld, "invalid struct field declaration");
    }
    c->field_names[f] = fld->as.list.items[1];
    const anl_sexpr *ftype = subst_type_for_decl(
        g->ctx, decl, inst_type, fld->as.list.items[2]);
    if (ftype == NULL) return false;
    c->child_types[f] = ftype;
    f++;
  }
  return true;
}

static bool pat_expand_ctor_cell(const anl_pattern *q_in,
                                 const anl_pat_ctor *c,
                                 const anl_pattern **out) {
  const anl_pattern *q = pat_norm(q_in);
  if (q == NULL) {
    for (size_t k = 0; k < c->arity; ++k) out[k] = NULL;
    return true;
  }
  switch (c->kind) {
    case ANL_PAT_CTOR_ENUM:
      if (q->kind != ANL_PAT_ENUM || q->variant_idx != c->variant_idx ||
          q->sub_count != c->arity) {
        return false;
      }
      for (size_t k = 0; k < c->arity; ++k) out[k] = q->subs[k];
      return true;
    case ANL_PAT_CTOR_RESULT_OK:
      if (q->kind != ANL_PAT_RESULT_OK || q->sub_count != 1u ||
          c->arity != 1u) {
        return false;
      }
      out[0] = q->subs[0];
      return true;
    case ANL_PAT_CTOR_RESULT_ERR:
      return q->kind == ANL_PAT_RESULT_ERR;
    case ANL_PAT_CTOR_BOOL:
      return q->kind == ANL_PAT_BOOL &&
             atom_is(q->lit, c->bool_value ? "true" : "false");
    case ANL_PAT_CTOR_INT:
      return q->kind == ANL_PAT_INT && q->int_value == c->int_value;
    case ANL_PAT_CTOR_STRING:
      return q->kind == ANL_PAT_STRING &&
             sexpr_equal(q->lit, c->str_lit);
    case ANL_PAT_CTOR_STRUCT:
      if (q->kind != ANL_PAT_STRUCT) return false;
      for (size_t k = 0; k < c->arity; ++k) {
        out[k] = NULL;
        for (size_t j = 0; j < q->sub_count; ++j) {
          if (atoms_equal(q->field_names[j], c->field_names[k])) {
            out[k] = q->subs[j];
            break;
          }
        }
      }
      return true;
  }
  return false;
}

static bool pat_matrix_useful(anl_fn_gen *g, const anl_sexpr **types,
                              const anl_pattern **cells, size_t nrows,
                              size_t ncols, const anl_pattern **vec,
                              bool *out) {
  if (ncols == 0u) {
    *out = nrows == 0u;
    return true;
  }
  if (nrows == 0u) {
    *out = true;
    return true;
  }
  for (size_t r = 0; r < nrows; ++r) {
    bool all_wild = true;
    for (size_t c = 0; c < ncols; ++c) {
      if (pat_norm(cells[r * ncols + c]) != NULL) {
        all_wild = false;
        break;
      }
    }
    if (all_wild) {
      *out = false;
      return true;
    }
  }

  const anl_sexpr *col_type = types[0];
  const anl_pattern *head = pat_norm(vec[0]);
  const size_t new_width = ncols - 1u;

  if (type_is_result_expr(col_type)) {
    const anl_sexpr *inner = col_type->as.list.items[1];
    if (head == NULL) {
      anl_pat_ctor okc;
      memset(&okc, 0, sizeof(okc));
      okc.kind = ANL_PAT_CTOR_RESULT_OK;
      if (!pat_ctor_alloc(g, &okc, 1u)) return false;
      okc.child_types[0] = inner;
      size_t width = 1u + new_width;
      const anl_pattern **new_cells = NULL;
      const anl_sexpr **new_types = NULL;
      const anl_pattern **new_vec = NULL;
      if (!pat_arena_ptr_array(g, nrows * width, (void **)&new_cells) ||
          !pat_arena_ptr_array(g, width, (void **)&new_types) ||
          !pat_arena_ptr_array(g, width, (void **)&new_vec)) {
        return false;
      }
      const anl_pattern *rowbuf[1] = {NULL};
      size_t nr = 0;
      for (size_t r = 0; r < nrows; ++r) {
        if (!pat_expand_ctor_cell(cells[r * ncols], &okc, rowbuf)) continue;
        new_cells[nr * width] = rowbuf[0];
        for (size_t c = 1u; c < ncols; ++c) {
          new_cells[nr * width + c] = cells[r * ncols + c];
        }
        nr++;
      }
      new_vec[0] = NULL;
      for (size_t c = 1u; c < ncols; ++c) new_vec[c] = vec[c];
      new_types[0] = inner;
      for (size_t c = 1u; c < ncols; ++c) new_types[c] = types[c];
      bool ok = false;
      if (!pat_matrix_useful(g, new_types, new_cells, nr, width, new_vec,
                             &ok)) {
        return false;
      }
      if (ok) {
        *out = true;
        return true;
      }
      anl_pat_ctor errc;
      memset(&errc, 0, sizeof(errc));
      errc.kind = ANL_PAT_CTOR_RESULT_ERR;
      width = new_width;
      new_cells = NULL;
      new_types = NULL;
      new_vec = NULL;
      if (!pat_arena_ptr_array(g, nrows * width, (void **)&new_cells) ||
          !pat_arena_ptr_array(g, width, (void **)&new_types) ||
          !pat_arena_ptr_array(g, width, (void **)&new_vec)) {
        return false;
      }
      nr = 0;
      for (size_t r = 0; r < nrows; ++r) {
        if (!pat_expand_ctor_cell(cells[r * ncols], &errc, NULL)) continue;
        for (size_t c = 1u; c < ncols; ++c) {
          new_cells[nr * width + (c - 1u)] = cells[r * ncols + c];
        }
        nr++;
      }
      for (size_t c = 1u; c < ncols; ++c) {
        new_vec[c - 1u] = vec[c];
        new_types[c - 1u] = types[c];
      }
      return pat_matrix_useful(g, new_types, new_cells, nr, width, new_vec,
                               out);
    }
    anl_pat_ctor ctor;
    memset(&ctor, 0, sizeof(ctor));
    if (head->kind == ANL_PAT_RESULT_OK) {
      ctor.kind = ANL_PAT_CTOR_RESULT_OK;
      if (!pat_ctor_alloc(g, &ctor, 1u)) return false;
      ctor.child_types[0] = inner;
    } else if (head->kind == ANL_PAT_RESULT_ERR) {
      ctor.kind = ANL_PAT_CTOR_RESULT_ERR;
    } else {
      *out = false;
      return true;
    }
    const size_t width = ctor.arity + new_width;
    const anl_pattern **new_cells = NULL;
    const anl_sexpr **new_types = NULL;
    const anl_pattern **new_vec = NULL;
    if (!pat_arena_ptr_array(g, nrows * width, (void **)&new_cells) ||
        !pat_arena_ptr_array(g, width, (void **)&new_types) ||
        !pat_arena_ptr_array(g, width, (void **)&new_vec)) {
      return false;
    }
    const anl_pattern *rowbuf[1] = {NULL};
    if (ctor.arity > 0u &&
        !pat_expand_ctor_cell(vec[0], &ctor, rowbuf)) {
      *out = false;
      return true;
    }
    size_t nr = 0;
    for (size_t r = 0; r < nrows; ++r) {
      if (!pat_expand_ctor_cell(cells[r * ncols], &ctor, rowbuf)) continue;
      for (size_t k = 0; k < ctor.arity; ++k) {
        new_cells[nr * width + k] = rowbuf[k];
      }
      for (size_t c = 1u; c < ncols; ++c) {
        new_cells[nr * width + ctor.arity + (c - 1u)] = cells[r * ncols + c];
      }
      nr++;
    }
    if (ctor.arity > 0u) {
      new_vec[0] = head->kind == ANL_PAT_RESULT_OK ? head->subs[0] : NULL;
    }
    for (size_t k = 0; k < ctor.arity; ++k) {
      new_types[k] = ctor.child_types[k];
    }
    for (size_t c = 1u; c < ncols; ++c) {
      new_vec[ctor.arity + (c - 1u)] = vec[c];
      new_types[ctor.arity + (c - 1u)] = types[c];
    }
    return pat_matrix_useful(g, new_types, new_cells, nr, width, new_vec,
                             out);
  }

  anl_type_app vapp;
  const bool has_app = type_expr_app_info(col_type, &vapp);
  if (has_app && atom_is(col_type, "bool")) {
    const bool values[2] = {false, true};
    if (head != NULL) {
      if (head->kind != ANL_PAT_BOOL) {
        *out = false;
        return true;
      }
      const bool want = atom_is(head->lit, "true");
      anl_pat_ctor ctor;
      memset(&ctor, 0, sizeof(ctor));
      ctor.kind = ANL_PAT_CTOR_BOOL;
      ctor.bool_value = want;
      if (!pat_expand_ctor_cell(vec[0], &ctor, NULL)) {
        *out = false;
        return true;
      }
      const anl_pattern **new_cells = NULL;
      if (!pat_arena_ptr_array(g, nrows * new_width, (void **)&new_cells)) {
        return false;
      }
      size_t nr = 0;
      for (size_t r = 0; r < nrows; ++r) {
        if (!pat_expand_ctor_cell(cells[r * ncols], &ctor, NULL)) continue;
        for (size_t c = 1u; c < ncols; ++c) {
          new_cells[nr * new_width + (c - 1u)] = cells[r * ncols + c];
        }
        nr++;
      }
      return pat_matrix_useful(g, types + 1u, new_cells, nr, new_width,
                               vec + 1u, out);
    }
    for (size_t v = 0; v < 2u; ++v) {
      anl_pat_ctor ctor;
      memset(&ctor, 0, sizeof(ctor));
      ctor.kind = ANL_PAT_CTOR_BOOL;
      ctor.bool_value = values[v];
      const anl_pattern **new_cells = NULL;
      if (!pat_arena_ptr_array(g, nrows * new_width, (void **)&new_cells)) {
        return false;
      }
      size_t nr = 0;
      for (size_t r = 0; r < nrows; ++r) {
        if (!pat_expand_ctor_cell(cells[r * ncols], &ctor, NULL)) continue;
        for (size_t c = 1u; c < ncols; ++c) {
          new_cells[nr * new_width + (c - 1u)] = cells[r * ncols + c];
        }
        nr++;
      }
      bool ok = false;
      if (!pat_matrix_useful(g, types + 1u, new_cells, nr, new_width,
                             vec + 1u, &ok)) {
        return false;
      }
      if (ok) {
        *out = true;
        return true;
      }
    }
    *out = false;
    return true;
  }

  if (atom_is(col_type, "string")) {
    if (head == NULL) {
      const anl_pattern **new_cells = NULL;
      if (!pat_arena_ptr_array(g, nrows * new_width, (void **)&new_cells)) {
        return false;
      }
      size_t nr = 0;
      for (size_t r = 0; r < nrows; ++r) {
        if (pat_norm(cells[r * ncols]) != NULL) continue;
        for (size_t c = 1u; c < ncols; ++c) {
          new_cells[nr * new_width + (c - 1u)] = cells[r * ncols + c];
        }
        nr++;
      }
      return pat_matrix_useful(g, types + 1u, new_cells, nr, new_width,
                               vec + 1u, out);
    }
    if (head->kind != ANL_PAT_STRING) {
      *out = false;
      return true;
    }
    anl_pat_ctor ctor;
    memset(&ctor, 0, sizeof(ctor));
    ctor.kind = ANL_PAT_CTOR_STRING;
    ctor.str_lit = head->lit;
    const anl_pattern **new_cells = NULL;
    if (!pat_arena_ptr_array(g, nrows * new_width, (void **)&new_cells)) {
      return false;
    }
    size_t nr = 0;
    for (size_t r = 0; r < nrows; ++r) {
      if (!pat_expand_ctor_cell(cells[r * ncols], &ctor, NULL)) continue;
      for (size_t c = 1u; c < ncols; ++c) {
        new_cells[nr * new_width + (c - 1u)] = cells[r * ncols + c];
      }
      nr++;
    }
    return pat_matrix_useful(g, types + 1u, new_cells, nr, new_width,
                             vec + 1u, out);
  }

  bool is_signed = false;
  unsigned bits = 0;
  if (pat_int_type_info(col_type, &is_signed, &bits)) {
    (void)is_signed;
    (void)bits;
    if (head == NULL) {
      const anl_pattern **new_cells = NULL;
      if (!pat_arena_ptr_array(g, nrows * new_width, (void **)&new_cells)) {
        return false;
      }
      size_t nr = 0;
      for (size_t r = 0; r < nrows; ++r) {
        if (pat_norm(cells[r * ncols]) != NULL) continue;
        for (size_t c = 1u; c < ncols; ++c) {
          new_cells[nr * new_width + (c - 1u)] = cells[r * ncols + c];
        }
        nr++;
      }
      return pat_matrix_useful(g, types + 1u, new_cells, nr, new_width,
                               vec + 1u, out);
    }
    if (head->kind != ANL_PAT_INT) {
      *out = false;
      return true;
    }
    anl_pat_ctor ctor;
    memset(&ctor, 0, sizeof(ctor));
    ctor.kind = ANL_PAT_CTOR_INT;
    ctor.int_value = head->int_value;
    const anl_pattern **new_cells = NULL;
    if (!pat_arena_ptr_array(g, nrows * new_width, (void **)&new_cells)) {
      return false;
    }
    size_t nr = 0;
    for (size_t r = 0; r < nrows; ++r) {
      if (!pat_expand_ctor_cell(cells[r * ncols], &ctor, NULL)) continue;
      for (size_t c = 1u; c < ncols; ++c) {
        new_cells[nr * new_width + (c - 1u)] = cells[r * ncols + c];
      }
      nr++;
    }
    return pat_matrix_useful(g, types + 1u, new_cells, nr, new_width,
                             vec + 1u, out);
  }

  if (has_app) {
    const anl_sexpr *edecl = find_enum_decl(g->ctx, vapp.name);
    if (edecl != NULL) {
      if (head != NULL) {
        if (head->kind != ANL_PAT_ENUM) {
          *out = false;
          return true;
        }
        anl_pat_ctor ctor;
        if (!pat_make_enum_ctor(g, edecl, col_type, head->variant_idx,
                                &ctor)) {
          return false;
        }
        const size_t width = ctor.arity + new_width;
        const anl_pattern **new_cells = NULL;
        const anl_sexpr **new_types = NULL;
        const anl_pattern **new_vec = NULL;
        if (!pat_arena_ptr_array(g, nrows * width, (void **)&new_cells) ||
            !pat_arena_ptr_array(g, width, (void **)&new_types) ||
            !pat_arena_ptr_array(g, width, (void **)&new_vec)) {
          return false;
        }
        const anl_sexpr **rowtypes = ctor.child_types;
        void *rowbuf_mem = NULL;
        if (!pat_arena_ptr_array(g, ctor.arity, &rowbuf_mem)) return false;
        const anl_pattern **rowbuf = (const anl_pattern **)rowbuf_mem;
        if (!pat_expand_ctor_cell(vec[0], &ctor, rowbuf)) {
          *out = false;
          return true;
        }
        size_t nr = 0;
        for (size_t r = 0; r < nrows; ++r) {
          if (!pat_expand_ctor_cell(cells[r * ncols], &ctor, rowbuf)) continue;
          for (size_t k = 0; k < ctor.arity; ++k) {
            new_cells[nr * width + k] = rowbuf[k];
          }
          for (size_t c = 1u; c < ncols; ++c) {
            new_cells[nr * width + ctor.arity + (c - 1u)] =
                cells[r * ncols + c];
          }
          nr++;
        }
        for (size_t k = 0; k < ctor.arity; ++k) {
          new_vec[k] = head->subs[k];
          new_types[k] = rowtypes[k];
        }
        for (size_t c = 1u; c < ncols; ++c) {
          new_vec[ctor.arity + (c - 1u)] = vec[c];
          new_types[ctor.arity + (c - 1u)] = types[c];
        }
        return pat_matrix_useful(g, new_types, new_cells, nr, width,
                                 new_vec, out);
      }
      size_t variant_count = 0;
      for (size_t i = 3u; i < edecl->as.list.len; ++i) {
        if (is_form(edecl->as.list.items[i], "variant")) variant_count++;
      }
      for (size_t vidx = 0; vidx < variant_count; ++vidx) {
        anl_pat_ctor ctor;
        if (!pat_make_enum_ctor(g, edecl, col_type, vidx, &ctor)) {
          return false;
        }
        const size_t width = ctor.arity + new_width;
        const anl_pattern **new_cells = NULL;
        const anl_sexpr **new_types = NULL;
        const anl_pattern **new_vec = NULL;
        if (!pat_arena_ptr_array(g, nrows * width, (void **)&new_cells) ||
            !pat_arena_ptr_array(g, width, (void **)&new_types) ||
            !pat_arena_ptr_array(g, width, (void **)&new_vec)) {
          return false;
        }
        void *rowbuf_mem = NULL;
        if (!pat_arena_ptr_array(g, ctor.arity, &rowbuf_mem)) return false;
        const anl_pattern **rowbuf = (const anl_pattern **)rowbuf_mem;
        size_t nr = 0;
        for (size_t r = 0; r < nrows; ++r) {
          if (!pat_expand_ctor_cell(cells[r * ncols], &ctor, rowbuf)) continue;
          for (size_t k = 0; k < ctor.arity; ++k) {
            new_cells[nr * width + k] = rowbuf[k];
          }
          for (size_t c = 1u; c < ncols; ++c) {
            new_cells[nr * width + ctor.arity + (c - 1u)] =
                cells[r * ncols + c];
          }
          nr++;
        }
        for (size_t k = 0; k < ctor.arity; ++k) {
          new_vec[k] = NULL;
          new_types[k] = ctor.child_types[k];
        }
        for (size_t c = 1u; c < ncols; ++c) {
          new_vec[ctor.arity + (c - 1u)] = vec[c];
          new_types[ctor.arity + (c - 1u)] = types[c];
        }
        bool ok = false;
        if (!pat_matrix_useful(g, new_types, new_cells, nr, width, new_vec,
                               &ok)) {
          return false;
        }
        if (ok) {
          *out = true;
          return true;
        }
      }
      *out = false;
      return true;
    }
    const anl_sexpr *sdecl = find_type_decl(g->ctx, vapp.name);
    if (sdecl != NULL) {
      if (head != NULL && head->kind != ANL_PAT_STRUCT) {
        *out = false;
        return true;
      }
      anl_pat_ctor ctor;
      if (!pat_make_struct_ctor(g, sdecl, col_type, &ctor)) return false;
      const size_t width = ctor.arity + new_width;
      const anl_pattern **new_cells = NULL;
      const anl_sexpr **new_types = NULL;
      const anl_pattern **new_vec = NULL;
      if (!pat_arena_ptr_array(g, nrows * width, (void **)&new_cells) ||
          !pat_arena_ptr_array(g, width, (void **)&new_types) ||
          !pat_arena_ptr_array(g, width, (void **)&new_vec)) {
        return false;
      }
      void *rowbuf_mem = NULL;
      if (!pat_arena_ptr_array(g, ctor.arity, &rowbuf_mem)) return false;
      const anl_pattern **rowbuf = (const anl_pattern **)rowbuf_mem;
      if (head != NULL &&
          !pat_expand_ctor_cell(vec[0], &ctor, rowbuf)) {
        *out = false;
        return true;
      }
      size_t nr = 0;
      for (size_t r = 0; r < nrows; ++r) {
        if (!pat_expand_ctor_cell(cells[r * ncols], &ctor, rowbuf)) continue;
        for (size_t k = 0; k < ctor.arity; ++k) {
          new_cells[nr * width + k] = rowbuf[k];
        }
        for (size_t c = 1u; c < ncols; ++c) {
          new_cells[nr * width + ctor.arity + (c - 1u)] =
              cells[r * ncols + c];
        }
        nr++;
      }
      for (size_t k = 0; k < ctor.arity; ++k) {
        if (head != NULL) {
          new_vec[k] = NULL;
          for (size_t j = 0; j < head->sub_count; ++j) {
            if (atoms_equal(head->field_names[j], ctor.field_names[k])) {
              new_vec[k] = head->subs[j];
              break;
            }
          }
        } else {
          new_vec[k] = NULL;
        }
        new_types[k] = ctor.child_types[k];
      }
      for (size_t c = 1u; c < ncols; ++c) {
        new_vec[ctor.arity + (c - 1u)] = vec[c];
        new_types[ctor.arity + (c - 1u)] = types[c];
      }
      return pat_matrix_useful(g, new_types, new_cells, nr, width, new_vec,
                               out);
    }
  }

  *out = false;
  return true;
}

static const anl_sexpr *make_unique_anon_atom(anl_fn_gen *g,
                                              const char *prefix, size_t id) {
  for (size_t attempt = 0; attempt < 256u; ++attempt) {
    char buf[80];
    int n;
    if (attempt == 0u) {
      n = snprintf(buf, sizeof(buf), "%s%zu", prefix, id);
    } else {
      n = snprintf(buf, sizeof(buf), "%s%zu_%zu", prefix, id, attempt);
    }
    if (n < 0 || (size_t)n >= sizeof(buf)) {
      fail(g->ctx, g->info->decl, "internal name too long");
      return NULL;
    }
    bool clash = false;
    for (size_t i = 0; i < g->local_count && !clash; ++i) {
      const anl_sexpr *ln = g->locals[i].name;
      if (is_atom(ln) && ln->as.atom.len == (size_t)n &&
          memcmp(ln->as.atom.data, buf, (size_t)n) == 0) {
        clash = true;
      }
    }
    for (size_t i = 0; i < g->var_count && !clash; ++i) {
      if (is_atom(g->vars[i].name) &&
          g->vars[i].name->as.atom.len == (size_t)n &&
          memcmp(g->vars[i].name->as.atom.data, buf, (size_t)n) == 0) {
        clash = true;
      }
    }
    if (!clash) {
      return make_atom_copy(g, buf, (size_t)n);
    }
  }
  fail(g->ctx, g->info->decl, "too many internal name collisions");
  return NULL;
}

static const anl_sexpr *make_dollar_atom(anl_fn_gen *g,
                                         const anl_sexpr *name) {
  if (!is_atom(name) || name->as.atom.len + 1u >= 128u) {
    fail(g->ctx, name, "invalid internal local name");
    return NULL;
  }
  char buf[128];
  buf[0] = '$';
  memcpy(buf + 1, name->as.atom.data, name->as.atom.len);
  return make_atom_copy(g, buf, name->as.atom.len + 1u);
}

static const anl_sexpr *make_place_field(anl_fn_gen *g,
                                         const anl_sexpr *base,
                                         const anl_sexpr *field) {
  const anl_sexpr *head = make_atom_copy(g, "field", 5u);
  if (head == NULL) {
    return NULL;
  }
  const anl_sexpr *parts[3] = {head, base, field};
  return make_list_copy(g, 3u, parts);
}

static const anl_sexpr *make_place_variant(anl_fn_gen *g,
                                           const anl_sexpr *base,
                                           const anl_sexpr *variant,
                                           const anl_sexpr *field) {
  const anl_sexpr *head = make_atom_copy(g, "variant", 7u);
  if (head == NULL) {
    return NULL;
  }
  const anl_sexpr *parts[4] = {head, base, variant, field};
  return make_list_copy(g, 4u, parts);
}

static const anl_sexpr *make_place_result_ok(anl_fn_gen *g,
                                             const anl_sexpr *base) {
  const anl_sexpr *head = make_atom_copy(g, "result.ok-place", 15u);
  if (head == NULL) {
    return NULL;
  }
  const anl_sexpr *parts[2] = {head, base};
  return make_list_copy(g, 2u, parts);
}

static bool emit_bind_from_place(anl_fn_gen *g, const anl_sexpr *name,
                                 const anl_sexpr *type,
                                 const anl_sexpr *place) {
  const bool ref_like = is_list(type) && type->as.list.len == 3u &&
                        is_atom(type->as.list.items[0]) &&
                        (atom_is(type->as.list.items[0], "ref") ||
                         atom_is(type->as.list.items[0], "ref-mut"));
  anl_var *root = ref_like ? NULL : find_var_for_place(g, place);
  const size_t bind_bmut =
      ref_like ? 0u : type_borrow_mut_closure_count(g->ctx, type, 0);
  const size_t root_bmut =
      root != NULL ? type_borrow_mut_closure_count(g->ctx, root->type, 0)
                   : 0u;
  const bool clone_claims =
      root != NULL && root->borrowed_source_count > 0u && bind_bmut > 0u &&
      bind_bmut == root_bmut;
  const anl_sexpr *core = NULL;
  size_t bound_index = (size_t)-1;
  if (!ref_like) {
    bound_index = g->var_count;
    if (!add_var(g, name, type)) {
      return false;
    }
    if (!add_local_decl_unique(g, name, type, &core)) {
      return false;
    }
    g->vars[g->var_count - 1u].core_name = core;
  }
  const bool copy = type_is_copy_expr(type);
  const size_t pt = g->temp_counter++;
  anl_buf line;
  anl_buf_init(&line);
  const bool ok = emitf(g->ctx, &line, "(let %%%zu (%s ", pt,
                        copy ? "copy" : "move") &&
                   write_sexpr(g->ctx, &line, place) &&
                   emit_str(g->ctx, &line, "))");
  if (!ok) {
    anl_buf_free(&line);
    return false;
  }
  if (!emit_line_buf(g, &line)) {
    return false;
  }
  if (ref_like) {
    return add_temp_var(g, name, type, pt);
  }
  if (clone_claims) {
    if (!copy_var_borrows_to_temp(g, root, pt)) return false;
    if (!assign_var_borrows(g, pt, &g->vars[bound_index])) return false;
  }
  return emit_block_line(g, "(store $%.*s %%%zu)",
                         (int)core->as.atom.len, core->as.atom.data, pt);
}

static bool emit_pattern_bindings(anl_fn_gen *g, const anl_pattern *pat,
                                  const anl_sexpr *place) {
  switch (pat->kind) {
    case ANL_PAT_WILD:
    case ANL_PAT_BOOL:
    case ANL_PAT_INT:
    case ANL_PAT_STRING:
    case ANL_PAT_RESULT_ERR:
      return true;
    case ANL_PAT_BIND:
      return emit_bind_from_place(g, pat->name, pat->type, place);
    case ANL_PAT_ENUM: {
      for (size_t k = 0; k < pat->sub_count; ++k) {
        const anl_sexpr *child = make_place_variant(
            g, place, pat->variant_name, pat->field_names[k]);
        if (child == NULL) {
          return false;
        }
        if (!emit_pattern_bindings(g, pat->subs[k], child)) {
          return false;
        }
      }
      return true;
    }
    case ANL_PAT_STRUCT: {
      for (size_t k = 0; k < pat->sub_count; ++k) {
        const anl_sexpr *child =
            make_place_field(g, place, pat->field_names[k]);
        if (child == NULL) {
          return false;
        }
        if (!emit_pattern_bindings(g, pat->subs[k], child)) {
          return false;
        }
      }
      return true;
    }
    case ANL_PAT_RESULT_OK:
      if (pat->sub_count > 0u) {
        const anl_sexpr *child = make_place_result_ok(g, place);
        if (child == NULL) {
          return false;
        }
        return emit_pattern_bindings(g, pat->subs[0], child);
      }
      return true;
  }
  return true;
}

static bool evaluate_top_level_consts(anl_ctx *ctx) {
  for (size_t i = 0; i < ctx->const_count; ++i) {
    anl_const_value v;
    memset(&v, 0, sizeof(v));
    if (!const_eval_entry(ctx, i, ctx->consts[i].decl, &v)) return false;
  }
  for (size_t i = 0; i < ctx->const_count; ++i) {
    if (ctx->consts[i].forward_at != NULL) {
      const anl_sexpr *target = ctx->consts[i].forward_name;
      return fail_fmt(ctx, ctx->consts[i].forward_at, ANL_DIAG_UNKNOWN_NAME,
                      "NAME",
                      "forward reference to top-level const %.*s before its "
                      "declaration",
                      (int)target->as.atom.len, target->as.atom.data);
    }
  }
  return true;
}

static bool assoc_const_value_type_mismatch(anl_ctx *ctx, const anl_sexpr *at,
                                            const anl_sexpr *name,
                                            const char *impl_trait_text,
                                            const char *impl_target_text) {
  if (impl_trait_text != NULL && impl_target_text != NULL) {
    return fail_fmt(ctx, at, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "impl %s %s associated const %.*s value type mismatch",
                    impl_trait_text, impl_target_text,
                    (int)name->as.atom.len, name->as.atom.data);
  }
  return fail_fmt(ctx, at, ANL_DIAG_TYPE_INVALID, "TYPE",
                  "associated const %.*s value type mismatch",
                  (int)name->as.atom.len, name->as.atom.data);
}

static bool assoc_const_eval_value_frontend(
    anl_ctx *ctx, const anl_sexpr *at, const anl_sexpr *name,
    const anl_sexpr *type, const anl_sexpr *expr,
    const char *impl_trait_text, const char *impl_target_text,
    anl_const_value *out) {
  anl_const_value desc;
  if (!assoc_const_type_desc_anl(ctx, type, &desc)) return false;
  anl_const_value v;
  memset(&v, 0, sizeof(v));
  const size_t diag_before = ctx->diags != NULL ? ctx->diags->len : 0u;
  if (!const_eval_expr_h(ctx, (size_t)-1, expr, &desc, &v)) {
    char msg[512];
    int n = 0;
    if (impl_trait_text != NULL && impl_target_text != NULL) {
      n = snprintf(msg, sizeof(msg),
                   "impl %s %s associated const %.*s value type mismatch",
                   impl_trait_text, impl_target_text,
                   (int)name->as.atom.len, name->as.atom.data);
    } else {
      n = snprintf(msg, sizeof(msg),
                   "associated const %.*s value type mismatch",
                   (int)name->as.atom.len, name->as.atom.data);
    }
    if (n < 0) n = 0;
    if ((size_t)n >= sizeof(msg)) n = (int)sizeof(msg) - 1;
    if (ctx->diags != NULL && ctx->diags->len > diag_before) {
      anl_diag *d = &ctx->diags->items[ctx->diags->len - 1u];
      char *copy = (char *)anl_arena_alloc(ctx->arena, (size_t)n + 1u, 1);
      if (copy == NULL) {
        ctx->oom = true;
        ctx->failed = true;
        return false;
      }
      memcpy(copy, msg, (size_t)n);
      copy[n] = '\0';
      d->code = ANL_DIAG_TYPE_INVALID;
      d->rule = "TYPE";
      d->span = at != NULL ? at->span : (anl_span){0, 0};
      d->message = copy;
      ctx->failed = true;
      return false;
    }
    return assoc_const_value_type_mismatch(ctx, at, name, impl_trait_text,
                                           impl_target_text);
  }
  if (!const_value_matches_desc(&v, &desc)) {
    return assoc_const_value_type_mismatch(ctx, at, name, impl_trait_text,
                                           impl_target_text);
  }
  if (out != NULL) *out = v;
  return true;
}

static bool assoc_const_literal_text(const anl_const_value *v, char *buf,
                                     size_t cap) {
  if (v->is_signed) {
    snprintf(buf, cap, "%lld",
             (long long)const_raw_signed(v->raw, v->bits));
  } else {
    snprintf(buf, cap, "%llu",
             (unsigned long long)(v->raw & const_int_mask(v->bits)));
  }
  return true;
}

static bool validate_assoc_const_values_frontend(anl_ctx *ctx) {
  for (size_t i = 0; i < ctx->trait_count; ++i) {
    const anl_sexpr *trait = ctx->traits[i];
    if (!is_list(trait)) continue;
    for (size_t j = 2; j < trait->as.list.len; ++j) {
      const anl_sexpr *item = trait->as.list.items[j];
      if (!is_form(item, "assoc") || item->as.list.len < 2u ||
          !is_atom(item->as.list.items[1]) ||
          !atom_is(item->as.list.items[1], "const")) {
        continue;
      }
      const anl_sexpr *cname = NULL;
      const anl_sexpr *ctype = NULL;
      const anl_sexpr *cvalue = NULL;
      if (!validate_assoc_const_decl_anl(ctx, item, &cname, &ctype,
                                         &cvalue)) {
        return false;
      }
      if (!assoc_const_eval_value_frontend(ctx, cvalue, cname, ctype, cvalue,
                                           NULL, NULL, NULL)) {
        return false;
      }
    }
  }
  for (size_t i = 0; i < ctx->impl_count; ++i) {
    const anl_sexpr *decl = ctx->impls[i];
    const anl_sexpr *tp_inner = NULL;
    const anl_sexpr *trait_name = NULL;
    const anl_sexpr *target = NULL;
    size_t method_start = 0;
    if (!impl_header_parse_anl(decl, &tp_inner, &trait_name, &target,
                               &method_start)) {
      continue;
    }
    (void)tp_inner;
    const anl_sexpr *trait = find_trait_decl_anl(ctx, trait_name);
    if (trait == NULL) continue;
    const char *trait_text = anl_type_text(ctx, trait_name);
    if (trait_text == NULL) return false;
    const char *target_text = anl_type_text(ctx, target);
    if (target_text == NULL) return false;
    for (size_t j = method_start; j < decl->as.list.len; ++j) {
      const anl_sexpr *item = decl->as.list.items[j];
      if (!is_form(item, "assoc") || item->as.list.len != 4u ||
          !is_atom(item->as.list.items[1]) ||
          !atom_is(item->as.list.items[1], "const") ||
          !is_atom(item->as.list.items[2])) {
        continue;
      }
      const anl_sexpr *cname = item->as.list.items[2];
      const anl_sexpr *cdecl = trait_find_assoc_const_decl_anl(trait, cname);
      if (cdecl == NULL) continue;
      const anl_sexpr *ctype = cdecl->as.list.items[3];
      if (!assoc_const_eval_value_frontend(ctx, item, cname, ctype,
                                           item->as.list.items[3],
                                           trait_text, target_text, NULL)) {
        return false;
      }
    }
  }
  return true;
}

static bool const_format_float_literal(double value, char *buf, size_t cap) {
  int n = snprintf(buf, cap, "%.17g", value);
  if (n <= 0 || (size_t)n >= cap) return false;
  bool has_dot_or_exp = false;
  for (size_t i = 0; i < (size_t)n; ++i) {
    if (buf[i] == '.' || buf[i] == 'e' || buf[i] == 'E') {
      has_dot_or_exp = true;
      break;
    }
  }
  if (!has_dot_or_exp) {
    if ((size_t)n + 2u >= cap) return false;
    buf[n++] = '.';
    buf[n++] = '0';
    buf[n] = '\0';
  }
  return true;
}

static bool lower_const_ref(anl_fn_gen *g, const anl_sexpr *expr, size_t idx,
                            const anl_sexpr **out_type, size_t *out_temp) {
  anl_const_entry *entry = &g->ctx->consts[idx];
  if (g->info->order < entry->order) {
    return fail_fmt(g->ctx, expr, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "forward reference to top-level const %.*s before its "
                    "declaration",
                    (int)entry->name->as.atom.len,
                    entry->name->as.atom.data);
  }
  const anl_const_value *v = &entry->value;
  const size_t t = g->temp_counter++;
  if (v->kind == ANL_CONST_INT) {
    char lit[64];
    if (v->is_signed) {
      snprintf(lit, sizeof(lit), "%lld",
               (long long)const_raw_signed(v->raw, v->bits));
    } else {
      snprintf(lit, sizeof(lit), "%llu",
               (unsigned long long)(v->raw & const_int_mask(v->bits)));
    }
    if (!emit_block_line(g, "(let %%%zu (const %.*s %s))", t,
                         (int)entry->type->as.atom.len,
                         entry->type->as.atom.data, lit)) {
      return false;
    }
  } else if (v->kind == ANL_CONST_FLOAT) {
    char lit[80];
    if (!const_format_float_literal(v->f, lit, sizeof(lit))) {
      return fail_code(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "ANL",
                       "cannot emit floating constant literal");
    }
    if (!emit_block_line(g, "(let %%%zu (const %.*s %s))", t,
                         (int)entry->type->as.atom.len,
                         entry->type->as.atom.data, lit)) {
      return false;
    }
  } else if (v->kind == ANL_CONST_BOOL) {
    if (!emit_block_line(g, "(let %%%zu (const bool %s))", t,
                         v->b ? "true" : "false")) {
      return false;
    }
  } else {
    anl_sexpr str_node;
    memset(&str_node, 0, sizeof(str_node));
    str_node.kind = ANL_SEXPR_STRING;
    str_node.as.string.data = v->data;
    str_node.as.string.len = v->len;
    anl_buf line;
    anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (string ", t) &&
               write_sexpr(g->ctx, &line, &str_node) &&
               emit_str(g->ctx, &line, "))");
    if (!ok || !emit_line_buf(g, &line)) {
      anl_buf_free(&line);
      return false;
    }
  }
  *out_type = entry->type;
  *out_temp = t;
  return true;
}

static bool emit_copy_place_temp(anl_fn_gen *g, const anl_sexpr *place,
                                 size_t *out_temp) {
  const size_t t = g->temp_counter++;
  anl_buf line;
  anl_buf_init(&line);
  const bool ok = emitf(g->ctx, &line, "(let %%%zu (copy ", t) &&
                   write_sexpr(g->ctx, &line, place) &&
                   emit_str(g->ctx, &line, "))");
  if (!ok) {
    anl_buf_free(&line);
    return false;
  }
  if (!emit_line_buf(g, &line)) {
    return false;
  }
  *out_temp = t;
  return true;
}

static bool emit_literal_temp(anl_fn_gen *g, const anl_pattern *pat,
                              size_t *out_temp) {
  const size_t t = g->temp_counter++;
  anl_buf line;
  anl_buf_init(&line);
  bool ok = false;
  if (pat->kind == ANL_PAT_STRING) {
    ok = emitf(g->ctx, &line, "(let %%%zu (string ", t) &&
         write_sexpr(g->ctx, &line, pat->lit) &&
         emit_str(g->ctx, &line, "))");
  } else {
    ok = emitf(g->ctx, &line, "(let %%%zu (const ", t) &&
         write_sexpr(g->ctx, &line, pat->type) &&
         emit_str(g->ctx, &line, " ") &&
         write_sexpr(g->ctx, &line, pat->lit) &&
         emit_str(g->ctx, &line, "))");
  }
  if (!ok) {
    anl_buf_free(&line);
    return false;
  }
  if (!emit_line_buf(g, &line)) {
    return false;
  }
  *out_temp = t;
  return true;
}

static bool emit_literal_eq_temp(anl_fn_gen *g, const anl_pattern *pat,
                                 size_t value_temp, size_t lit_temp,
                                 size_t *out_temp) {
  const size_t t = g->temp_counter++;
  anl_buf line;
  anl_buf_init(&line);
  bool ok = false;
  if (pat->kind == ANL_PAT_STRING) {
    ok = emitf(g->ctx, &line, "(let %%%zu (str.eq %%%zu %%%zu))", t,
               value_temp, lit_temp);
  } else {
    ok = emitf(g->ctx, &line, "(let %%%zu (cmp eq ", t) &&
         write_sexpr(g->ctx, &line, pat->type) &&
         emitf(g->ctx, &line, " %%%zu %%%zu))", value_temp, lit_temp);
  }
  if (!ok) {
    anl_buf_free(&line);
    return false;
  }
  if (!emit_line_buf(g, &line)) {
    return false;
  }
  *out_temp = t;
  return true;
}

static bool emit_result_is_ok_place(anl_fn_gen *g, const anl_sexpr *place,
                                    size_t *out_temp) {
  const size_t t = g->temp_counter++;
  anl_buf line;
  anl_buf_init(&line);
  bool ok = emitf(g->ctx, &line, "(let %%%zu (result.is-ok ", t) &&
             write_sexpr(g->ctx, &line, place) &&
             emit_str(g->ctx, &line, "))");
  if (!ok) {
    anl_buf_free(&line);
    return false;
  }
  if (!emit_line_buf(g, &line)) {
    return false;
  }
  *out_temp = t;
  return true;
}

static bool emit_pattern_dispatch(anl_fn_gen *g, const anl_pattern *pat,
                                  const anl_sexpr *place,
                                  const char *success, const char *fail_label,
                                  size_t id, size_t *seq);

static bool pat_needs_dispatch_test(const anl_pattern *pat) {
  if (pat == NULL) return false;
  switch (pat->kind) {
    case ANL_PAT_WILD:
    case ANL_PAT_BIND:
      return false;
    case ANL_PAT_STRUCT:
      for (size_t k = 0; k < pat->sub_count; ++k) {
        if (pat_needs_dispatch_test(pat->subs[k])) return true;
      }
      return false;
    case ANL_PAT_BOOL:
    case ANL_PAT_INT:
    case ANL_PAT_STRING:
    case ANL_PAT_ENUM:
    case ANL_PAT_RESULT_OK:
    case ANL_PAT_RESULT_ERR:
      return true;
  }
  return true;
}

static bool emit_pattern_children_dispatch(
    anl_fn_gen *g, const anl_pattern *pat, const anl_sexpr *place,
    bool is_variant, const char *success, const char *fail_label, size_t id,
    size_t *seq) {
  bool any_test = false;
  for (size_t k = 0; k < pat->sub_count; ++k) {
    if (pat_needs_dispatch_test(pat->subs[k])) {
      any_test = true;
      break;
    }
  }
  if (!any_test) {
    return emit_block_line(g, "(br @%s)", success);
  }
  for (size_t k = 0; k < pat->sub_count; ++k) {
    if (!pat_needs_dispatch_test(pat->subs[k])) continue;
    const anl_sexpr *child = is_variant
        ? make_place_variant(g, place, pat->variant_name, pat->field_names[k])
        : make_place_field(g, place, pat->field_names[k]);
    if (child == NULL) {
      return false;
    }
    bool last = true;
    for (size_t j = k + 1u; j < pat->sub_count; ++j) {
      if (pat_needs_dispatch_test(pat->subs[j])) {
        last = false;
        break;
      }
    }
    char next_label[32];
    const char *succ = success;
    if (!last) {
      int n = snprintf(next_label, sizeof(next_label), "pt%zu_%zu", id,
                       (*seq)++);
      if (n <= 0 || (size_t)n >= sizeof(next_label)) {
        return fail(g->ctx, pat->at, "match pattern label too long");
      }
      succ = next_label;
    }
    if (!emit_pattern_dispatch(g, pat->subs[k], child, succ, fail_label, id, seq)) {
      return false;
    }
    if (!last) {
      if (!start_block(g, "%s", next_label)) {
        return false;
      }
    }
  }
  return true;
}

static bool emit_pattern_dispatch(anl_fn_gen *g, const anl_pattern *pat,
                                  const anl_sexpr *place,
                                  const char *success, const char *fail_label,
                                  size_t id, size_t *seq) {
  if (pat->kind == ANL_PAT_WILD || pat->kind == ANL_PAT_BIND) {
    return emit_block_line(g, "(br @%s)", success);
  }
  if (pat->kind == ANL_PAT_STRUCT) {
    return emit_pattern_children_dispatch(g, pat, place, false, success, fail_label,
                                          id, seq);
  }
  if (pat->kind == ANL_PAT_ENUM) {
    const size_t tag_temp = g->temp_counter++;
    anl_buf tline;
    anl_buf_init(&tline);
    bool tok = emitf(g->ctx, &tline, "(let %%%zu (tag ", tag_temp) &&
               write_core_type(g->ctx, &tline, pat->type) &&
               emit_str(g->ctx, &tline, " ") &&
               write_sexpr(g->ctx, &tline, place) &&
               emit_str(g->ctx, &tline, "))");
    if (!tok) {
      anl_buf_free(&tline);
      return false;
    }
    if (!emit_line_buf(g, &tline)) {
      return false;
    }
    const size_t idx_temp = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const u32 %zu))", idx_temp,
                         pat->variant_idx)) {
      return false;
    }
    const size_t eq_temp = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (cmp eq u32 %%%zu %%%zu))", eq_temp,
                         tag_temp, idx_temp)) {
      return false;
    }
    bool child_test = false;
    for (size_t k = 0; k < pat->sub_count; ++k) {
      if (pat_needs_dispatch_test(pat->subs[k])) {
        child_test = true;
        break;
      }
    }
    if (!child_test) {
      return emit_block_line(g,
                             "(switch %%%zu (case true @%s) (case false @%s))",
                             eq_temp, success, fail_label);
    }
    char ok_label[32];
    int n = snprintf(ok_label, sizeof(ok_label), "pt%zu_%zu", id, (*seq)++);
    if (n <= 0 || (size_t)n >= sizeof(ok_label)) {
      return fail(g->ctx, pat->at, "match pattern label too long");
    }
    if (!emit_block_line(g,
                         "(switch %%%zu (case true @%s) (case false @%s))",
                         eq_temp, ok_label, fail_label)) {
      return false;
    }
    if (!start_block(g, "%s", ok_label)) {
      return false;
    }
    return emit_pattern_children_dispatch(g, pat, place, true, success,
                                          fail_label, id, seq);
  }
  if (pat->kind == ANL_PAT_RESULT_OK) {
    size_t is_ok_temp = 0;
    if (!emit_result_is_ok_place(g, place, &is_ok_temp)) {
      return false;
    }
    bool child_test = pat->sub_count > 0u &&
                      pat_needs_dispatch_test(pat->subs[0]);
    if (!child_test) {
      return emit_block_line(g,
                             "(switch %%%zu (case true @%s) (case false @%s))",
                             is_ok_temp, success, fail_label);
    }
    char ok_label[32];
    int n = snprintf(ok_label, sizeof(ok_label), "pt%zu_%zu", id, (*seq)++);
    if (n <= 0 || (size_t)n >= sizeof(ok_label)) {
      return fail(g->ctx, pat->at, "match pattern label too long");
    }
    if (!emit_block_line(g,
                         "(switch %%%zu (case true @%s) (case false @%s))",
                         is_ok_temp, ok_label, fail_label)) {
      return false;
    }
    if (!start_block(g, "%s", ok_label)) {
      return false;
    }
    const anl_sexpr *child = make_place_result_ok(g, place);
    if (child == NULL) {
      return false;
    }
    return emit_pattern_dispatch(g, pat->subs[0], child, success, fail_label, id,
                                 seq);
  }
  if (pat->kind == ANL_PAT_RESULT_ERR) {
    size_t is_ok_temp = 0;
    if (!emit_result_is_ok_place(g, place, &is_ok_temp)) {
      return false;
    }
    return emit_block_line(g,
                           "(switch %%%zu (case true @%s) (case false @%s))",
                           is_ok_temp, fail_label, success);
  }
  if (pat->kind == ANL_PAT_BOOL || pat->kind == ANL_PAT_INT ||
      pat->kind == ANL_PAT_STRING) {
    if (!type_is_copy_expr(pat->type)) {
      return fail_code(g->ctx, pat->at, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "literal field pattern requires a Copy field type");
    }
    size_t value_temp = 0;
    size_t lit_temp = 0;
    size_t cmp_temp = 0;
    if (!emit_copy_place_temp(g, place, &value_temp) ||
        !emit_literal_temp(g, pat, &lit_temp) ||
        !emit_literal_eq_temp(g, pat, value_temp, lit_temp, &cmp_temp)) {
      return false;
    }
    return emit_block_line(g,
                           "(switch %%%zu (case true @%s) (case false @%s))",
                           cmp_temp, success, fail_label);
  }
  return fail(g->ctx, pat->at, "invalid match pattern in condition lowering");
}

typedef struct anl_match_result_borrows {
  size_t sources[ANL_MAX_CLOSURE_CAPTURES];
  bool muts[ANL_MAX_CLOSURE_CAPTURES];
  size_t count;
} anl_match_result_borrows;

static void match_result_merge_borrows(anl_fn_gen *g,
                                       anl_match_result_borrows *acc,
                                       const size_t *sources,
                                       const bool *muts, size_t count) {
  (void)g;
  for (size_t i = 0; i < count; ++i) {
    bool seen = false;
    for (size_t k = 0; k < acc->count; ++k) {
      if (acc->sources[k] == sources[i]) {
        if (muts[i]) acc->muts[k] = true;
        seen = true;
        break;
      }
    }
    if (!seen && acc->count < ANL_MAX_CLOSURE_CAPTURES) {
      acc->sources[acc->count] = sources[i];
      acc->muts[acc->count] = muts[i];
      acc->count += 1u;
    }
  }
}

static bool match_emit_branch_tail(anl_fn_gen *g,
                                   const anl_sexpr *branch_expr,
                                   const anl_sexpr *hidden_atom,
                                   bool *hidden_added,
                                   const anl_sexpr **result_type,
                                   const char *type_err, size_t saved_vars,
                                   bool drop_slot, const anl_sexpr *slot_decl,
                                   size_t join_id,
                                   anl_match_result_borrows *acc) {
  const anl_sexpr *btype = NULL;
  size_t btemp = 0;
  if (!lower_expr(g, branch_expr, &btype, &btemp)) {
    return false;
  }
  if (!*hidden_added) {
    if (!add_local_decl(g, hidden_atom, btype)) {
      return false;
    }
    *hidden_added = true;
    *result_type = btype;
  } else if (!sexpr_equal(*result_type, btype)) {
    return fail(g->ctx, branch_expr, type_err);
  }
  if (!emit_block_line(g, "(store $%.*s %%%zu)",
                       (int)hidden_atom->as.atom.len,
                       hidden_atom->as.atom.data, btemp)) {
    return false;
  }
  if (acc != NULL &&
      type_contains_borrow_mut_closure(g->ctx, btype, 0u)) {
    size_t bsources[ANL_MAX_CLOSURE_CAPTURES];
    bool bmuts[ANL_MAX_CLOSURE_CAPTURES];
    size_t bcount = 0u;
    take_temp_borrow(g, btemp, bsources, bmuts, &bcount);
    if (bcount > 0u) {
      match_result_merge_borrows(g, acc, bsources, bmuts, bcount);
      release_borrow_source_list(g, bsources, bmuts, bcount);
    }
  }
  for (size_t i = g->var_count; i > saved_vars; --i) {
    anl_var *v = &g->vars[i - 1u];
    if (v->consumed || v->is_temp) {
      continue;
    }
    if (!emit_var_release(g, v)) {
      return false;
    }
    v->consumed = true;
  }
  g->var_count = saved_vars;
  if (drop_slot) {
    if (slot_decl == NULL) {
      return fail(g->ctx, branch_expr, "internal match slot error");
    }
    if (!emit_block_line(g, "(drop $%.*s)",
                         (int)slot_decl->as.atom.len,
                         slot_decl->as.atom.data)) {
      return false;
    }
  }
  return emit_block_line(g, "(br @mj%zu)", join_id);
}

static bool emit_sequential_match_branches(
    anl_fn_gen *g, const anl_sexpr **items, size_t branch_count,
    anl_pattern **pats, const anl_sexpr *slot_decl,
    const anl_sexpr *slot_place, const anl_sexpr *hidden_atom,
    bool *hidden_added, const anl_sexpr **result_type, const char *type_err,
    size_t id, anl_match_result_borrows *acc) {
  size_t test_seq = 0;
  for (size_t i = 0; i < branch_count; ++i) {
    const anl_pattern *pt = pats[i];
    const bool last = i + 1u == branch_count;
    if (!last) {
      char mb_label[32];
      char mn_label[32];
      int nmb = snprintf(mb_label, sizeof(mb_label), "mb%zu_%zu", id, i);
      int nmn = snprintf(mn_label, sizeof(mn_label), "mn%zu_%zu", id, i);
      if (nmb <= 0 || (size_t)nmb >= sizeof(mb_label) ||
          nmn <= 0 || (size_t)nmn >= sizeof(mn_label)) {
        return fail(g->ctx, pt->at, "match pattern label too long");
      }
      if (!emit_pattern_dispatch(g, pt, slot_place, mb_label, mn_label, id,
                                 &test_seq)) {
        return false;
      }
      if (!start_block(g, "mb%zu_%zu", id, i)) {
        return false;
      }
    }
    const size_t saved_vars = g->var_count;
    if (!emit_pattern_bindings(g, pt, slot_place)) {
      return false;
    }
    const bool moved =
        pt->kind == ANL_PAT_BIND && !type_is_copy_expr(pt->type);
    if (!match_emit_branch_tail(g, items[3u + i * 2u], hidden_atom,
                                hidden_added, result_type, type_err,
                                saved_vars, !moved, slot_decl, id, acc)) {
      return false;
    }
    if (!last) {
      if (!start_block(g, "mn%zu_%zu", id, i)) {
        return false;
      }
    }
  }
  return true;
}

static bool lower_match_expr(anl_fn_gen *g, const anl_sexpr *expr,
                             const anl_sexpr **out_type, size_t *out_temp) {
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  if (len < 4u || ((len - 2u) % 2u) != 0u) {
    return fail(g->ctx, expr,
                "match requires a scrutinee and PATTERN EXPR branch pairs");
  }
  const size_t branch_count = (len - 2u) / 2u;
  if (branch_count > 64u) {
    return fail(g->ctx, expr, "too many match branches");
  }
  const anl_sexpr *scrut_type = NULL;
  size_t scrut_temp = 0;
  if (!lower_expr(g, items[1], &scrut_type, &scrut_temp)) {
    return false;
  }
  anl_type_app tapp;
  const bool has_app = type_expr_app_info(scrut_type, &tapp);
  const anl_sexpr *edecl =
      has_app ? find_enum_decl(g->ctx, tapp.name) : NULL;
  const anl_sexpr *sdecl =
      has_app ? find_type_decl(g->ctx, tapp.name) : NULL;
  const bool is_bool = atom_is(scrut_type, "bool");
  const bool is_string = atom_is(scrut_type, "string");
  const bool is_result = type_is_result_expr(scrut_type);
  bool is_signed = false;
  unsigned int_bits = 0;
  const bool is_int = pat_int_type_info(scrut_type, &is_signed, &int_bits);
  (void)is_signed;
  (void)int_bits;
  if (!is_bool && !is_string && !is_result && !is_int &&
      edecl == NULL && sdecl == NULL) {
    return fail(g->ctx, expr,
                "match requires a bool, integer, string, result, enum, or struct value");
  }

  size_t variant_count = 0;
  if (edecl != NULL) {
    for (size_t i = 3u; i < edecl->as.list.len; ++i) {
      if (is_form(edecl->as.list.items[i], "variant")) {
        if (variant_count >= 64u) {
          return fail(g->ctx, edecl, "too many enum variants for match");
        }
        variant_count++;
      }
    }
  }

  anl_pattern *pats[64];
  const anl_sexpr *binding_names[64];
  for (size_t i = 0; i < branch_count; ++i) {
    if (!build_match_pattern(g, items[2u + i * 2u], scrut_type, &pats[i],
                             0u)) {
      return false;
    }
    size_t bcount = 0;
    if (!collect_pattern_bindings(g, pats[i], binding_names, &bcount)) {
      return false;
    }
  }

  const anl_sexpr *type_vec[1] = {scrut_type};
  bool catchall_seen = false;
  size_t catch_idx = 0;
  for (size_t i = 0; i < branch_count; ++i) {
    bool useful = true;
    if (i > 0u) {
      const anl_pattern **cells = NULL;
      if (!pat_arena_ptr_array(g, i, (void **)&cells)) return false;
      for (size_t j = 0; j < i; ++j) cells[j] = pats[j];
      const anl_pattern *vec[1] = {pats[i]};
      if (!pat_matrix_useful(g, type_vec, cells, i, 1u, vec, &useful)) {
        return false;
      }
    }
    if (!useful) {
      bool duplicate = false;
      const anl_pattern *pt = pats[i];
      const bool dup_kind =
          (edecl != NULL && pt->kind == ANL_PAT_ENUM) ||
          (is_result && (pt->kind == ANL_PAT_RESULT_OK ||
                         pt->kind == ANL_PAT_RESULT_ERR)) ||
          ((is_bool || is_int || is_string) &&
           pt->kind != ANL_PAT_WILD && pt->kind != ANL_PAT_BIND);
      if (dup_kind) {
        for (size_t j = 0; j < i; ++j) {
          if (pat_same_loose(pt, pats[j])) {
            duplicate = true;
            break;
          }
        }
      }
      const char *msg = duplicate
          ? (edecl != NULL ? "duplicate enum branch"
                           : "duplicate match branch")
          : "unreachable match branch";
      return fail(g->ctx, pt->at, msg);
    }
    if (pats[i]->kind == ANL_PAT_WILD || pats[i]->kind == ANL_PAT_BIND) {
      catchall_seen = true;
      catch_idx = i;
    }
  }

  {
    const anl_pattern **cells = NULL;
    if (!pat_arena_ptr_array(g, branch_count, (void **)&cells)) return false;
    for (size_t i = 0; i < branch_count; ++i) cells[i] = pats[i];
    const anl_pattern *wildvec[1] = {NULL};
    bool missing = false;
    if (!pat_matrix_useful(g, type_vec, cells, branch_count, 1u, wildvec,
                           &missing)) {
      return false;
    }
    if (missing) {
      if (edecl != NULL) {
        return fail(g->ctx, expr,
                    "enum match must cover every variant: missing enum branch");
      } else if (is_result) {
        return fail(g->ctx, expr, "result match must cover ok and err");
      } else if (is_bool) {
        return fail(g->ctx, expr,
                    "bool match must cover true and false or have a wildcard branch");
      } else if (is_int) {
        return fail(g->ctx, expr, "integer match requires a wildcard branch");
      } else if (is_string) {
        return fail(g->ctx, expr, "string match requires a wildcard branch");
      } else {
        return fail(g->ctx, expr, "struct match requires a wildcard branch");
      }
    }
  }

  const size_t id = g->match_counter++;
  const anl_sexpr *hidden_atom =
      make_unique_anon_atom(g, "match_tmp", id);
  if (hidden_atom == NULL) {
    return false;
  }
  bool hidden_added = false;
  const anl_sexpr *result_type = NULL;
  const size_t match_var_base = g->var_count;
  const char *type_err =
      edecl != NULL ? "enum match branches have different types"
                    : "match branches have different types";
  anl_match_result_borrows match_borrows;
  memset(&match_borrows, 0, sizeof(match_borrows));

  {
    const anl_sexpr *slot_decl =
        make_unique_anon_atom(g, "match_scrut", id);
    if (slot_decl == NULL) {
      return false;
    }
    if (!add_local_decl(g, slot_decl, scrut_type) ||
        !emit_block_line(g, "(store $%.*s %%%zu)",
                         (int)slot_decl->as.atom.len,
                         slot_decl->as.atom.data, scrut_temp)) {
      return false;
    }
    if (!add_var(g, slot_decl, scrut_type) ||
        !assign_var_borrows(g, scrut_temp,
                            &g->vars[g->var_count - 1u])) {
      return false;
    }
    const anl_sexpr *slot_place = make_dollar_atom(g, slot_decl);
    if (slot_place == NULL) {
      return false;
    }

    if (edecl != NULL || is_result || sdecl != NULL) {
      if (!emit_sequential_match_branches(g, items, branch_count, pats,
                                          slot_decl, slot_place, hidden_atom,
                                          &hidden_added, &result_type,
                                          type_err, id, &match_borrows)) {
        return false;
      }
    } else if (is_bool || is_int) {
      const size_t sv = g->temp_counter++;
      if (!emit_block_line(g, "(let %%%zu (copy $%.*s))", sv,
                           (int)slot_decl->as.atom.len,
                           slot_decl->as.atom.data)) {
        return false;
      }
      anl_buf sw;
      anl_buf_init(&sw);
      bool sok = emitf(g->ctx, &sw, "(switch %%%zu", sv);
      for (size_t i = 0; sok && i < branch_count; ++i) {
        if (is_bool && pats[i]->kind == ANL_PAT_BOOL) {
          sok = emitf(g->ctx, &sw, " (case %.*s @mb%zu_%zu)",
                      (int)pats[i]->lit->as.atom.len,
                      pats[i]->lit->as.atom.data, id, i);
        } else if (is_int && pats[i]->kind == ANL_PAT_INT) {
          sok = emit_str(g->ctx, &sw, " (case ") &&
                write_sexpr(g->ctx, &sw, pats[i]->lit) &&
                emitf(g->ctx, &sw, " @mb%zu_%zu)", id, i);
        }
      }
      if (sok && catchall_seen) {
        sok = emitf(g->ctx, &sw, " (default @mb%zu_%zu)", id, catch_idx);
      }
      sok = sok && emit_str(g->ctx, &sw, ")");
      if (!sok) {
        anl_buf_free(&sw);
        return false;
      }
      if (!emit_line_buf(g, &sw)) {
        return false;
      }
      for (size_t i = 0; i < branch_count; ++i) {
        if (!start_block(g, "mb%zu_%zu", id, i)) {
          return false;
        }
        const size_t saved_vars = g->var_count;
        if (!emit_pattern_bindings(g, pats[i], slot_place)) {
          return false;
        }
        if (!match_emit_branch_tail(g, items[3u + i * 2u], hidden_atom,
                                    &hidden_added, &result_type, type_err,
                                    saved_vars, true, slot_decl, id,
                                    &match_borrows)) {
          return false;
        }
      }
    } else if (is_string) {
      bool finished = false;
      for (size_t i = 0; i < branch_count; ++i) {
        const anl_pattern *pt = pats[i];
        if (pt->kind == ANL_PAT_WILD || pt->kind == ANL_PAT_BIND) {
          const size_t saved_vars = g->var_count;
          if (!emit_pattern_bindings(g, pt, slot_place)) {
            return false;
          }
          if (!match_emit_branch_tail(g, items[3u + i * 2u], hidden_atom,
                                      &hidden_added, &result_type, type_err,
                                      saved_vars, true, slot_decl, id,
                                      &match_borrows)) {
            return false;
          }
          finished = true;
          break;
        }
        size_t sc = 0;
        size_t lit = 0;
        size_t eq = 0;
        if (!emit_copy_place_temp(g, slot_place, &sc) ||
            !emit_literal_temp(g, pt, &lit) ||
            !emit_literal_eq_temp(g, pt, sc, lit, &eq) ||
            !emit_block_line(g,
                             "(switch %%%zu (case true @mb%zu_%zu) "
                             "(case false @mn%zu_%zu))",
                             eq, id, i, id, i)) {
          return false;
        }
        if (!start_block(g, "mb%zu_%zu", id, i)) {
          return false;
        }
        const size_t saved_vars = g->var_count;
        if (!match_emit_branch_tail(g, items[3u + i * 2u], hidden_atom,
                                    &hidden_added, &result_type, type_err,
                                    saved_vars, true, slot_decl, id,
                                    &match_borrows)) {
          return false;
        }
        if (!start_block(g, "mn%zu_%zu", id, i)) {
          return false;
        }
      }
      if (!finished) {
        return fail(g->ctx, expr, "string match requires a wildcard branch");
      }
    }
  }

  if (!hidden_added || result_type == NULL) {
    return fail(g->ctx, expr, "match has no branches");
  }
  if (g->var_count > match_var_base) {
    release_var_borrows(g, &g->vars[match_var_base]);
    g->var_count = match_var_base;
  }
  size_t kept_sources[ANL_MAX_CLOSURE_CAPTURES];
  bool kept_muts[ANL_MAX_CLOSURE_CAPTURES];
  size_t kept_count = 0u;
  for (size_t i = 0; i < match_borrows.count; ++i) {
    const size_t src = match_borrows.sources[i];
    if (src >= g->var_count) continue;
    kept_sources[kept_count] = src;
    kept_muts[kept_count] = match_borrows.muts[i];
    kept_count += 1u;
    g->vars[src].borrow_loan_count += 1u;
    if (match_borrows.muts[i]) {
      g->vars[src].borrow_mut_loan_count += 1u;
    }
  }
  if (!start_block(g, "mj%zu", id)) {
    return false;
  }
  const size_t joined = g->temp_counter++;
  if (!emit_block_line(g, "(let %%%zu (move $%.*s))", joined,
                       (int)hidden_atom->as.atom.len,
                       hidden_atom->as.atom.data)) {
    return false;
  }
  if (kept_count > 0u &&
      !record_temp_borrow(g, joined, kept_sources, kept_muts, kept_count)) {
    return false;
  }
  *out_type = result_type;
  *out_temp = joined;
  return true;
}

static bool lower_expr_inner(anl_fn_gen *g, const anl_sexpr *expr,
                             const anl_sexpr **out_type, size_t *out_temp) {
  if (is_atom(expr)) {
    anl_var *var = find_var(g, expr);
    if (var == NULL) {
      size_t const_idx = 0;
      if (const_lookup_name(g->ctx, expr, &const_idx)) {
        return lower_const_ref(g, expr, const_idx, out_type, out_temp);
      }
      return fail(g->ctx, expr, "unknown variable");
    }
    if (var->borrow_mut_loan_count > 0u) {
      return fail_code(g->ctx, expr, ANL_DIAG_E_LOAN_CONFLICT, "ANL",
                       "place conflicts with an active loan");
    }
    if (var->is_borrow_mut_capture) {
      return fail_fmt(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                      "borrow-mut closure capture %.*s can only be used with "
                      "deref, write or field projection in this version",
                      (int)expr->as.atom.len, expr->as.atom.data);
    }
    if (var->is_temp) {
      *out_type = var->type;
      *out_temp = var->temp_id;
      return true;
    }
    const bool copy = type_is_copy_expr(var->type);
    if (var->is_move_capture && !copy) {
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "ANL",
                       "cannot move out of owned closure capture; use set "
                       "or return a copied value");
    }
    if (!copy && var->borrow_loan_count > 0u) {
      return fail_code(g->ctx, expr, ANL_DIAG_E_LOAN_CONFLICT, "ANL",
                       "place conflicts with an active loan");
    }
    const size_t t = g->temp_counter++;
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0 &&
                             type_is_pointer_aggregate_expr(g->ctx, var->type);
    if (!emit_block_line(g, wrap_unsafe ? "(let %%%zu (unsafe (%s $%.*s)))"
                                        : "(let %%%zu (%s $%.*s))",
                         t, copy ? "copy" : "move",
                         (int)var->core_name->as.atom.len,
                         var->core_name->as.atom.data)) {
      return false;
    }
    if (!copy) {
      if (var->borrowed_source_count > 0u) {
        if (!transfer_var_borrows_to_temp(g, var, t)) return false;
      }
      var->consumed = true;
    }
    *out_type = var->type;
    *out_temp = t;
    return true;
  }
  if (expr->kind == ANL_SEXPR_STRING) {
    const size_t t = g->temp_counter++;
    anl_buf line; anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (string ", t) &&
               write_sexpr(g->ctx, &line, expr) &&
               emit_str(g->ctx, &line, "))");
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    *out_type = make_type_atom("string");
    *out_temp = t;
    return true;
  }
  if (!is_list(expr) || expr->as.list.len == 0 || !is_atom(expr->as.list.items[0])) {
    return fail(g->ctx, expr, "invalid expression");
  }
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  const anl_sexpr *head = items[0];
  if (atom_is(head, "yield")) {
    return fail_code(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                     "yield is only supported as a statement inside a (coro ...) body");
  }
  if (atom_is(head, "try")) {
    return fail_code(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                     "try is only allowed inside a (coro ...) body");
  }
  if (atom_is(head, "await")) {
    return fail_code(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                     "await is not supported in this version");
  }
  if (atom_is(head, "inst")) {
    return fail_fmt(
        g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
        "(inst ...) is only allowed as a call target or fnref target");
  }

  if (atom_is(head, "const")) {
    if (len < 2) {
      return fail(g->ctx, expr, "const requires a type");
    }
    if (!validate_type_expr(g->ctx, items[1]) ||
        type_contains_fn_expr(items[1]) ||
        type_contains_closure_expr(items[1])) {
      if (!g->ctx->failed) {
        return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "ANL",
                         "constant type must be a scalar primitive");
      }
      return false;
    }
    if (type_involves_rawptr(g->ctx, items[1])) {
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                       "raw pointers cannot be constructed with const");
    }
    const size_t t = g->temp_counter++;
    anl_buf line;
    anl_buf_init(&line);
    if (!emitf(g->ctx, &line, "(let %%%zu (const ", t) ||
        !write_sexpr(g->ctx, &line, items[1])) {
      anl_buf_free(&line);
      return false;
    }
    for (size_t i = 2; i < len; ++i) {
      if (!emit_append(g->ctx, &line, " ", 1) ||
          !write_sexpr(g->ctx, &line, items[i])) {
        anl_buf_free(&line);
        return false;
      }
    }
    if (!emit_append(g->ctx, &line, "))", 2)) {
      anl_buf_free(&line);
      return false;
    }
    if (!anl_buf_append(&g->blocks[g->current_block].code, "          ", 10) ||
        !anl_buf_append(&g->blocks[g->current_block].code, line.data,
                       line.len) ||
        !block_line_end(g)) {
      anl_buf_free(&line);
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    anl_buf_free(&line);
    *out_type = items[1];
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "sizeof") || atom_is(head, "alignof")) {
    if (len != 2) {
      return fail(g->ctx, expr, "sizeof/alignof takes one type");
    }
    const anl_sexpr *ty = items[1];
    if (!validate_type_expr(g->ctx, ty)) {
      return false;
    }
    if (type_expr_is_generic_or_param(g->ctx, ty,
                                       g->ctx->cur_type_params) ||
        (g->ctx->allow_self_type && atom_is(ty, "Self"))) {
      const size_t t = g->temp_counter++;
      anl_buf line;
      anl_buf_init(&line);
      bool ok = emitf(g->ctx, &line, "(let %%%zu (%.*s ", t,
                      (int)head->as.atom.len, head->as.atom.data) &&
                write_core_type(g->ctx, &line, ty) &&
                emit_str(g->ctx, &line, "))");
      if (!ok || !emit_line_buf(g, &line)) {
        anl_buf_free(&line);
        return false;
      }
      anl_buf_free(&line);
      *out_type = make_type_atom("u64");
      *out_temp = t;
      return true;
    }
    if (!type_names_known(g->ctx, ty)) {
      return fail_code(g->ctx, ty, ANL_DIAG_UNKNOWN_NAME, "NAME",
                       "unknown type in layout intrinsic");
    }
    size_t sz = 0;
    size_t al = 0;
    if (!anl_layout_size_align(g->ctx->module, ty, &sz, &al)) {
      return fail_code(g->ctx, ty, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "type is not layout-known");
    }
    const size_t value = atom_is(head, "sizeof") ? sz : al;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const u64 %zu))", t, value)) {
      return false;
    }
    *out_type = make_type_atom("u64");
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "offsetof")) {
    if (len != 3) {
      return fail(g->ctx, expr,
                  "offsetof takes a struct type and a field name");
    }
    const anl_sexpr *ty = items[1];
    const anl_sexpr *fname = items[2];
    if (!is_atom(fname) || !is_ident_atom(fname)) {
      return fail(g->ctx, fname, "offsetof field must be a field name");
    }
    if (type_expr_is_generic_or_param(g->ctx, ty,
                                       g->ctx->cur_type_params)) {
      if (!validate_type_expr(g->ctx, ty)) {
        return false;
      }
      anl_type_app app;
      if (!type_expr_app_info(ty, &app)) {
        return fail_code(g->ctx, ty, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "offsetof requires a repr(C) struct type");
      }
      const anl_sexpr *decl = find_type_decl(g->ctx, app.name);
      if (decl == NULL) {
        return fail_code(g->ctx, ty, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "offsetof requires a repr(C) struct type");
      }
      bool field_exists = false;
      for (size_t i = 3; i < decl->as.list.len; ++i) {
        const anl_sexpr *field = decl->as.list.items[i];
        if (is_form(field, "field") && field->as.list.len == 3 &&
            atoms_equal(field->as.list.items[1], fname)) {
          field_exists = true;
          break;
        }
      }
      if (!field_exists) {
        return fail_code(g->ctx, fname, ANL_DIAG_UNKNOWN_NAME, "NAME",
                         "unknown field in offsetof");
      }
      const size_t t = g->temp_counter++;
      anl_buf line;
      anl_buf_init(&line);
      bool ok = emitf(g->ctx, &line, "(let %%%zu (offsetof ", t) &&
                write_core_type(g->ctx, &line, ty) &&
                emit_str(g->ctx, &line, " ") &&
                emit_append(g->ctx, &line, fname->as.atom.data,
                            fname->as.atom.len) &&
                emit_str(g->ctx, &line, "))");
      if (!ok || !emit_line_buf(g, &line)) {
        anl_buf_free(&line);
        return false;
      }
      anl_buf_free(&line);
      *out_type = make_type_atom("u64");
      *out_temp = t;
      return true;
    }
    if (!is_atom(ty)) {
      if (!validate_type_expr(g->ctx, ty)) {
        return false;
      }
      return fail_code(g->ctx, ty, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "offsetof requires a repr(C) struct type");
    }
    if (!anl_layout_atom_is_known_type(g->ctx->module, ty)) {
      return fail_code(g->ctx, ty, ANL_DIAG_UNKNOWN_NAME, "NAME",
                       "unknown type in offsetof");
    }
    const anl_sexpr *decl = anl_layout_find_type_decl(g->ctx->module, ty);
    anl_repr_kind repr = ANL_REPR_NONE;
    if (decl == NULL || !is_atom(decl->as.list.items[1]) ||
        !atom_is(decl->as.list.items[1], "struct") ||
        !anl_layout_decl_repr(decl, &repr) || repr == ANL_REPR_NONE) {
      return fail_code(g->ctx, ty, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "offsetof requires a repr(C) struct type");
    }
    bool field_exists = false;
    for (size_t i = 3; i < decl->as.list.len; ++i) {
      const anl_sexpr *field = decl->as.list.items[i];
      if (is_form(field, "field") && field->as.list.len == 3 &&
          atoms_equal(field->as.list.items[1], fname)) {
        field_exists = true;
        break;
      }
    }
    if (!field_exists) {
      return fail_code(g->ctx, fname, ANL_DIAG_UNKNOWN_NAME, "NAME",
                       "unknown field in offsetof");
    }
    size_t offset = 0;
    if (!anl_layout_field_offset(g->ctx->module, ty, fname, &offset, NULL)) {
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "offsetof layout is not available");
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const u64 %zu))", t, offset)) {
      return false;
    }
    *out_type = make_type_atom("u64");
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "addr")) {
    if (len != 2) {
      return fail(g->ctx, expr, "addr takes one place");
    }
    anl_buf place;
    anl_buf_init(&place);
    const anl_sexpr *place_type = NULL;
    if (!lower_addr_place(g, items[1], &place, &place_type)) {
      anl_buf_free(&place);
      return false;
    }
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0;
    const size_t t = g->temp_counter++;
    anl_buf line;
    anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line,
                    wrap_unsafe ? "(let %%%zu (unsafe (ptr.addr "
                                : "(let %%%zu (ptr.addr ",
                    t) &&
              anl_buf_append(&line, place.data, place.len) &&
              emit_str(g->ctx, &line, wrap_unsafe ? ")))" : "))");
    anl_buf_free(&place);
    if (!ok || !emit_line_buf(g, &line)) {
      anl_buf_free(&line);
      return false;
    }
    *out_type = make_type_list(g, "rawptr-mut", place_type, NULL, 2);
    if (*out_type == NULL) {
      return false;
    }
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "ptr.load")) {
    if (len != 2) {
      return fail(g->ctx, expr, "ptr.load takes one raw pointer");
    }
    const anl_sexpr *ptype = NULL;
    size_t pt = 0;
    if (!lower_expr(g, items[1], &ptype, &pt)) {
      return false;
    }
    const anl_sexpr *target = NULL;
    if (!type_is_rawptr_expr(ptype, NULL, &target)) {
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "ptr.load requires a raw pointer");
    }
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g,
                         wrap_unsafe
                             ? "(let %%%zu (unsafe (ptr.load %%%zu)))"
                             : "(let %%%zu (ptr.load %%%zu))",
                         t, pt)) {
      return false;
    }
    *out_type = target;
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "ptr.store")) {
    if (len != 3) {
      return fail(g->ctx, expr, "ptr.store takes a pointer and a value");
    }
    const anl_sexpr *ptype = NULL;
    size_t pt = 0;
    const anl_sexpr *vtype = NULL;
    size_t vt = 0;
    if (!lower_expr(g, items[1], &ptype, &pt) ||
        !lower_expr(g, items[2], &vtype, &vt)) {
      return false;
    }
    bool is_mut = false;
    const anl_sexpr *target = NULL;
    if (!type_is_rawptr_expr(ptype, &is_mut, &target)) {
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "ptr.store requires a raw pointer");
    }
    if (!is_mut) {
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "ptr.store requires a mutable raw pointer");
    }
    if (!type_assignable_expr(vtype, target)) {
      return fail_code(g->ctx, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "ptr.store value type does not match pointer target");
    }
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0;
    if (!emit_block_line(g,
                         wrap_unsafe
                             ? "(unsafe (ptr.store %%%zu %%%zu))"
                             : "(ptr.store %%%zu %%%zu)",
                         pt, vt)) {
      return false;
    }
    const size_t ut = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", ut)) {
      return false;
    }
    *out_type = make_type_atom("unit");
    *out_temp = ut;
    return true;
  }

  if (atom_is(head, "ptr.offset")) {
    if (len != 3) {
      return fail(g->ctx, expr, "ptr.offset takes a pointer and an offset");
    }
    const anl_sexpr *ptype = NULL;
    size_t pt = 0;
    const anl_sexpr *otype = NULL;
    size_t ot = 0;
    if (!lower_expr(g, items[1], &ptype, &pt) ||
        !lower_expr(g, items[2], &otype, &ot)) {
      return false;
    }
    if (!type_is_rawptr_expr(ptype, NULL, NULL)) {
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "ptr.offset requires a raw pointer");
    }
    if (!atom_is(otype, "i64")) {
      return fail_code(g->ctx, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "ptr.offset offset must have type i64");
    }
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g,
                         wrap_unsafe
                             ? "(let %%%zu (unsafe (ptr.offset %%%zu %%%zu)))"
                             : "(let %%%zu (ptr.offset %%%zu %%%zu))",
                         t, pt, ot)) {
      return false;
    }
    *out_type = ptype;
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "ptr.to_u64")) {
    if (len != 2) {
      return fail(g->ctx, expr, "ptr.to_u64 takes one raw pointer");
    }
    const anl_sexpr *ptype = NULL;
    size_t pt = 0;
    if (!lower_expr(g, items[1], &ptype, &pt)) {
      return false;
    }
    if (!type_is_rawptr_expr(ptype, NULL, NULL)) {
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "ptr.to_u64 requires a raw pointer");
    }
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g,
                         wrap_unsafe
                             ? "(let %%%zu (unsafe (ptr.to_u64 %%%zu)))"
                             : "(let %%%zu (ptr.to_u64 %%%zu))",
                         t, pt)) {
      return false;
    }
    *out_type = make_type_atom("u64");
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "ptr.from_u64")) {
    if (len != 3) {
      return fail(g->ctx, expr,
                  "ptr.from_u64 takes a target type and a u64 address");
    }
    const anl_sexpr *ty = items[1];
    if (!validate_type_expr(g->ctx, ty)) {
      return false;
    }
    if (!anl_layout_ptr_target_valid(g->ctx->module, ty)) {
      return fail_code(g->ctx, ty, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "invalid raw pointer target type");
    }
    const anl_sexpr *ntype = NULL;
    size_t nt = 0;
    if (!lower_expr(g, items[2], &ntype, &nt)) {
      return false;
    }
    if (!atom_is(ntype, "u64")) {
      return fail_code(g->ctx, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "ptr.from_u64 address must have type u64");
    }
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0;
    const size_t t = g->temp_counter++;
    anl_buf line;
    anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line,
                    wrap_unsafe ? "(let %%%zu (unsafe (ptr.from_u64 "
                                : "(let %%%zu (ptr.from_u64 ",
                    t) &&
              write_core_type(g->ctx, &line, ty) &&
              emitf(g->ctx, &line, " %%%zu%s", nt,
                    wrap_unsafe ? ")))" : "))");
    if (!ok || !emit_line_buf(g, &line)) {
      anl_buf_free(&line);
      return false;
    }
    *out_type = make_type_list(g, "rawptr-mut", ty, NULL, 2);
    if (*out_type == NULL) {
      return false;
    }
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "ptr.null")) {
    if (len != 2) {
      return fail(g->ctx, expr, "ptr.null takes one target type");
    }
    const anl_sexpr *ty = items[1];
    if (!validate_type_expr(g->ctx, ty)) {
      return false;
    }
    if (!anl_layout_ptr_target_valid(g->ctx->module, ty)) {
      return fail_code(g->ctx, ty, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "invalid raw pointer target type");
    }
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0;
    const size_t t = g->temp_counter++;
    anl_buf line;
    anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line,
                    wrap_unsafe ? "(let %%%zu (unsafe (ptr.null "
                                : "(let %%%zu (ptr.null ",
                    t) &&
              write_core_type(g->ctx, &line, ty) &&
              emit_str(g->ctx, &line, wrap_unsafe ? ")))" : "))");
    if (!ok || !emit_line_buf(g, &line)) {
      anl_buf_free(&line);
      return false;
    }
    *out_type = make_type_list(g, "rawptr-mut", ty, NULL, 2);
    if (*out_type == NULL) {
      return false;
    }
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "ptr.is_null")) {
    if (len != 2) {
      return fail(g->ctx, expr, "ptr.is_null takes one raw pointer");
    }
    const anl_sexpr *ptype = NULL;
    size_t pt = 0;
    if (!lower_expr(g, items[1], &ptype, &pt)) {
      return false;
    }
    if (!type_is_rawptr_expr(ptype, NULL, NULL)) {
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "ptr.is_null requires a raw pointer");
    }
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g,
                         wrap_unsafe
                             ? "(let %%%zu (unsafe (ptr.is_null %%%zu)))"
                             : "(let %%%zu (ptr.is_null %%%zu))",
                         t, pt)) {
      return false;
    }
    *out_type = make_type_atom("bool");
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "add") || atom_is(head, "sub") || atom_is(head, "mul")) {
    if (len != 3) {
      return fail(g->ctx, expr, "arithmetic takes two operands");
    }
    const anl_sexpr *ta = NULL;
    const anl_sexpr *tb = NULL;
    size_t a = 0;
    size_t b = 0;
    if (!lower_expr(g, items[1], &ta, &a) ||
        !lower_expr(g, items[2], &tb, &b)) {
      return false;
    }
    if (!sexpr_equal(ta, tb) || !type_is_int_or_param(g, ta)) {
      return fail(g->ctx, expr, "arithmetic operands must have the same integer type");
    }
    const size_t t = g->temp_counter++;
    anl_buf line;
    anl_buf_init(&line);
    if (!emitf(g->ctx, &line, "(let %%%zu (arith wrap %.*s ", t,
               (int)head->as.atom.len, head->as.atom.data) ||
        !write_sexpr(g->ctx, &line, ta) ||
        !emitf(g->ctx, &line, " %%%zu %%%zu))", a, b)) {
      anl_buf_free(&line);
      return false;
    }
    if (!anl_buf_append(&g->blocks[g->current_block].code, "          ", 10) ||
        !anl_buf_append(&g->blocks[g->current_block].code, line.data,
                       line.len) ||
        !block_line_end(g)) {
      anl_buf_free(&line);
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    anl_buf_free(&line);
    *out_type = ta;
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "eq") || atom_is(head, "ne") || atom_is(head, "lt") ||
      atom_is(head, "le") || atom_is(head, "gt") || atom_is(head, "ge")) {
    if (len != 3) {
      return fail(g->ctx, expr, "comparison takes two operands");
    }
    const anl_sexpr *ta = NULL;
    const anl_sexpr *tb = NULL;
    size_t a = 0;
    size_t b = 0;
    if (!lower_expr(g, items[1], &ta, &a) ||
        !lower_expr(g, items[2], &tb, &b)) {
      return false;
    }
    const bool a_ptr = type_is_rawptr_expr(ta, NULL, NULL);
    const bool b_ptr = type_is_rawptr_expr(tb, NULL, NULL);
    if (a_ptr || b_ptr) {
      if (!a_ptr || !b_ptr || !rawptr_types_comparable(ta, tb)) {
        return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "pointer comparison requires raw pointers with the same target type");
      }
      if (!atom_is(head, "eq") && !atom_is(head, "ne")) {
        return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "raw pointers support only eq and ne comparisons");
      }
      const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0;
      const size_t t = g->temp_counter++;
      if (wrap_unsafe) {
        if (!emit_block_line(g, "(let %%%zu (unsafe (ptr.eq %%%zu %%%zu)))",
                             t, a, b)) {
          return false;
        }
      } else if (!emit_block_line(g, "(let %%%zu (ptr.eq %%%zu %%%zu))",
                                  t, a, b)) {
        return false;
      }
      size_t result = t;
      if (atom_is(head, "ne")) {
        size_t f = 0;
        if (!emit_bool_const(g, false, &f)) {
          return false;
        }
        const size_t nt = g->temp_counter++;
        if (!emit_block_line(g, "(let %%%zu (cmp eq bool %%%zu %%%zu))", nt,
                             t, f)) {
          return false;
        }
        result = nt;
      }
      *out_type = make_type_atom("bool");
      *out_temp = result;
      return true;
    }
    if (!sexpr_equal(ta, tb)) {
      return fail(g->ctx, expr, "comparison operands must have the same type");
    }
    if (type_contains_fn_expr(ta)) {
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "ANL",
                       "comparison does not support function values");
    }
    if (type_contains_closure_expr(ta)) {
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "ANL",
                       "closure value is not Copy");
    }
    const size_t t = g->temp_counter++;
    anl_buf line;
    anl_buf_init(&line);
    if (!emitf(g->ctx, &line, "(let %%%zu (cmp %.*s ", t,
               (int)head->as.atom.len, head->as.atom.data) ||
        !write_sexpr(g->ctx, &line, ta) ||
        !emitf(g->ctx, &line, " %%%zu %%%zu))", a, b)) {
      anl_buf_free(&line);
      return false;
    }
    if (!anl_buf_append(&g->blocks[g->current_block].code, "          ", 10) ||
        !anl_buf_append(&g->blocks[g->current_block].code, line.data,
                       line.len) ||
        !block_line_end(g)) {
      anl_buf_free(&line);
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    anl_buf_free(&line);
    /* build a bool type expression from the module's form pool via a tiny
       atom copy is not available; use the constant parser by storing the
       atom in the function info? Instead use a static atom-like value. */
    static anl_sexpr bool_type;
    static bool bool_init = false;
    if (!bool_init) {
      memset(&bool_type, 0, sizeof(bool_type));
      bool_type.kind = ANL_SEXPR_ATOM;
      bool_type.as.atom.data = "bool";
      bool_type.as.atom.len = 4;
      bool_init = true;
    }
    *out_type = &bool_type;
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "if")) {
    if (len != 4) {
      return fail(g->ctx, expr, "if takes condition, then, else");
    }
    const anl_sexpr *cond_type = NULL;
    size_t cond_temp = 0;
    if (!lower_expr(g, items[1], &cond_type, &cond_temp)) {
      return false;
    }
    if (!type_is_bool_expr(cond_type)) {
      return fail(g->ctx, items[1], "if condition must have type bool");
    }
    const size_t id = g->if_counter++;
    char hidden[32];
    snprintf(hidden, sizeof(hidden), "if_tmp%zu", id);
    for (;;) {
      bool exists = false;
      for (size_t i = 0; i < g->var_count; ++i) {
        if (g->vars[i].name->as.atom.len == strlen(hidden) &&
            memcmp(g->vars[i].name->as.atom.data, hidden,
                   strlen(hidden)) == 0) {
          exists = true;
          break;
        }
      }
      if (!exists) {
        break;
      }
      /* Extremely unlikely collision: extend the suffix. */
      snprintf(hidden, sizeof(hidden), "if_tmp%zu_", id);
      break;
    }
    if (!emit_block_line(g, "(switch %%%zu (case true @if_then%zu) "
                            "(case false @if_else%zu))",
                         cond_temp, id, id)) {
      return false;
    }
    if (!start_block(g, "if_then%zu", id)) {
      return false;
    }
    const anl_sexpr *then_type = NULL;
    size_t then_temp = 0;
    if (!lower_expr(g, items[2], &then_type, &then_temp)) {
      return false;
    }
    /* Build a synthetic atom with a stable arena copy of the hidden name. */
    const size_t hidden_len = strlen(hidden);
    char *hidden_copy = (char *)anl_arena_alloc(
        g->ctx->arena, hidden_len + 1u, 1);
    if (hidden_copy == NULL) {
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    memcpy(hidden_copy, hidden, hidden_len + 1u);
    anl_sexpr *name_atom = (anl_sexpr *)anl_arena_alloc(
        g->ctx->arena, sizeof(anl_sexpr), _Alignof(anl_sexpr));
    if (name_atom == NULL) {
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    memset(name_atom, 0, sizeof(*name_atom));
    name_atom->kind = ANL_SEXPR_ATOM;
    name_atom->as.atom.data = hidden_copy;
    name_atom->as.atom.len = hidden_len;
    if (!add_local_decl(g, name_atom, then_type)) {
      return false;
    }
    if (!emit_block_line(g, "(store $%s %%%zu)", hidden, then_temp) ||
        !emit_block_line(g, "(br @if_join%zu)", id)) {
      return false;
    }
    if (!start_block(g, "if_else%zu", id)) {
      return false;
    }
    const anl_sexpr *else_type = NULL;
    size_t else_temp = 0;
    if (!lower_expr(g, items[3], &else_type, &else_temp)) {
      return false;
    }
    if (!sexpr_equal(then_type, else_type)) {
      if (type_contains_closure_expr(then_type) ||
          type_contains_closure_expr(else_type)) {
        return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "ANL",
                         "if branches have different types");
      }
      return fail(g->ctx, expr, "if branches have different types");
    }
    if (!emit_block_line(g, "(store $%s %%%zu)", hidden, else_temp) ||
        !emit_block_line(g, "(br @if_join%zu)", id)) {
      return false;
    }
    if (!start_block(g, "if_join%zu", id)) {
      return false;
    }
    const size_t result = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (move $%s))", result, hidden)) {
      return false;
    }
    if (!merge_if_temp_borrows(g, then_temp, else_temp, result)) {
      return false;
    }
    *out_type = then_type;
    *out_temp = result;
    return true;
  }

  if (atom_is(head, "add.checked") || atom_is(head, "sub.checked") ||
      atom_is(head, "mul.checked") || atom_is(head, "div.checked") ||
      atom_is(head, "rem.checked") || atom_is(head, "div") ||
      atom_is(head, "rem")) {
    if (len != 3) {
      return fail(g->ctx, expr, "checked arithmetic takes two operands");
    }
    const char *op = atom_is(head, "add.checked") ? "add" :
                     atom_is(head, "sub.checked") ? "sub" :
                     atom_is(head, "mul.checked") ? "mul" :
                     (atom_is(head, "div.checked") || atom_is(head, "div")) ? "div" : "rem";
    const anl_sexpr *ta = NULL;
    const anl_sexpr *tb = NULL;
    size_t a = 0;
    size_t b = 0;
    if (!lower_expr(g, items[1], &ta, &a) ||
        !lower_expr(g, items[2], &tb, &b)) {
      return false;
    }
    if (!sexpr_equal(ta, tb) || !type_is_int_or_param(g, ta)) {
      return fail(g->ctx, expr,
                  "checked arithmetic operands must have the same integer type");
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (arith checked %s %.*s "
                            "%%%zu %%%zu))",
                         t, op, (int)ta->as.atom.len, ta->as.atom.data, a,
                         b)) {
      return false;
    }
    const anl_sexpr *rtype = make_result_type(g, ta);
    if (rtype == NULL) {
      return false;
    }
    *out_type = rtype;
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "result.ok")) {
    if (len != 2) return fail(g->ctx, expr, "result.ok takes one expression");
    const anl_sexpr *vt = NULL;
    size_t vv = 0;
    if (!lower_expr(g, items[1], &vt, &vv)) return false;
    if (type_involves_rawptr(g->ctx, vt)) {
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                       "raw pointer types are not allowed in result");
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (result.make-ok %%%zu))", t, vv))
      return false;
    size_t res_sources[ANL_MAX_CLOSURE_CAPTURES];
    bool res_muts[ANL_MAX_CLOSURE_CAPTURES];
    size_t res_count = 0u;
    take_temp_borrow(g, vv, res_sources, res_muts, &res_count);
    if (res_count > 0u &&
        !record_temp_borrow(g, t, res_sources, res_muts, res_count)) {
      return false;
    }
    const anl_sexpr *rtype = make_result_type(g, vt);
    if (rtype == NULL) return false;
    *out_type = rtype;
    *out_temp = t;
    return true;
  }
  if (atom_is(head, "result.err")) {
    if (len != 2) return fail(g->ctx, expr, "result.err takes one type");
    if (!validate_type_expr(g->ctx, items[1]) ||
        type_contains_fn_expr(items[1])) {
      if (!g->ctx->failed) {
        return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                         "result.err requires a (result T) type");
      }
      return false;
    }
    if (!type_is_result_expr(items[1])) {
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "result.err requires a (result T) type");
    }
    if (type_involves_rawptr(g->ctx, items[1])) {
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                       "raw pointer types are not allowed in result");
    }
    const size_t t = g->temp_counter++;
    anl_buf line;
    anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (result.make-err ", t) &&
               write_core_type(g->ctx, &line, items[1]) &&
               emit_str(g->ctx, &line, "))") &&
               emit_line_buf(g, &line);
    if (!ok) { anl_buf_free(&line); return false; }
    anl_buf_free(&line);
    *out_type = items[1];
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "match")) {
    return lower_match_expr(g, expr, out_type, out_temp);
  }

  if (atom_is(head, "with-borrow") || atom_is(head, "with-borrow-mut")) {
    if (len != 4 || !is_atom(items[1]) || !is_atom(items[2])) {
      return fail(g->ctx, expr,
                  "with-borrow takes variable, binding, and body");
    }
    anl_var *var = find_var(g, items[1]);
    const bool is_mut = atom_is(head, "with-borrow-mut");
    if (var != NULL && var->is_borrow_mut_capture) {
      if (!is_list(var->type) || var->type->as.list.len != 3u ||
          !atom_is(var->type->as.list.items[0], "ref-mut")) {
        return fail(g->ctx, items[1], "borrow requires a local variable");
      }
      const anl_sexpr *inner = var->type->as.list.items[2];
      const size_t loan_id = g->loan_counter++;
      const size_t ref_temp = g->temp_counter++;
      const char *kind = is_mut ? "reborrow.mut" : "reborrow.shared";
      if (!emit_block_line(g, "(let %%%zu (%s !l%zu frame %%%zu))",
                           ref_temp, kind, loan_id, var->temp_id)) {
        return false;
      }
      const size_t source_idx = (size_t)(var - g->vars);
      const anl_sexpr *frame = make_type_atom("frame");
      const anl_sexpr *ref_type = make_type_list(
          g, is_mut ? "ref-mut" : "ref", frame, inner, 3);
      if (ref_type == NULL || !add_temp_var(g, items[2], ref_type, ref_temp)) {
        return false;
      }
      g->vars[g->var_count - 1u].borrow_source = source_idx;
      const anl_sexpr *body_type = NULL;
      size_t body_temp = 0;
      if (!lower_expr(g, items[3], &body_type, &body_temp)) {
        return false;
      }
      if (!emit_block_line(g, "(loan.end !l%zu)", loan_id)) {
        return false;
      }
      *out_type = body_type;
      *out_temp = body_temp;
      return true;
    }
    if (var == NULL || var->is_temp) {
      return fail(g->ctx, items[1], "borrow requires a local variable");
    }
    if (var->is_borrow_capture && is_mut) {
      return fail_fmt(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "ANL",
                      "cannot mutate shared borrow capture %.*s",
                      (int)items[1]->as.atom.len, items[1]->as.atom.data);
    }
    if (is_mut && var->borrow_loan_count > 0u) {
      return fail_code(g->ctx, items[1], ANL_DIAG_E_LOAN_CONFLICT, "ANL",
                       "place conflicts with an active loan");
    }
    if (!is_mut && var->borrow_mut_loan_count > 0u) {
      return fail_code(g->ctx, items[1], ANL_DIAG_E_LOAN_CONFLICT, "ANL",
                       "place conflicts with an active loan");
    }
    const size_t loan_id = g->loan_counter++;
    const size_t ref_temp = g->temp_counter++;
    const char *kind = is_mut ? "borrow.mut" : "borrow.shared";
    if (!emit_block_line(g, "(let %%%zu (%s !l%zu frame $%.*s))",
                         ref_temp, kind, loan_id,
                         (int)var->core_name->as.atom.len,
                         var->core_name->as.atom.data)) {
      return false;
    }
    const size_t source_idx = (size_t)(var - g->vars);
    const anl_sexpr *frame = make_type_atom("frame");
    const anl_sexpr *ref_type = make_type_list(
        g, is_mut ? "ref-mut" : "ref", frame, var->type, 3);
    if (ref_type == NULL || !add_temp_var(g, items[2], ref_type, ref_temp)) {
      return false;
    }
    g->vars[g->var_count - 1u].borrow_source = source_idx;
    const anl_sexpr *body_type = NULL;
    size_t body_temp = 0;
    if (!lower_expr(g, items[3], &body_type, &body_temp)) {
      return false;
    }
    if (!emit_block_line(g, "(loan.end !l%zu)", loan_id)) {
      return false;
    }
    *out_type = body_type;
    *out_temp = body_temp;
    return true;
  }

  if (atom_is(head, "with-slice") || atom_is(head, "with-slice-mut")) {
    if (len != 6 || !is_atom(items[1]) || !is_atom(items[4])) {
      return fail(g->ctx, expr,
                  "with-slice takes array, start, len, binding, and body");
    }
    anl_var *var = find_var(g, items[1]);
    if (var == NULL || var->is_temp || !is_list(var->type) ||
        var->type->as.list.len != 3 ||
        !atom_is(var->type->as.list.items[0], "array")) {
      return fail(g->ctx, items[1], "slice requires an array variable");
    }
    const size_t slice_source_index = (size_t)(var - g->vars);
    const anl_sexpr *elem = var->type->as.list.items[1];
    const bool is_mut = atom_is(head, "with-slice-mut");
    const anl_sexpr *start_type = NULL;
    const anl_sexpr *len_type = NULL;
    size_t start_temp = 0;
    size_t len_temp = 0;
    bool start_literal = false;
    bool len_literal = false;
    if (!lower_slice_bound(g, items[2], &start_type, &start_temp,
                           &start_literal) ||
        !lower_slice_bound(g, items[3], &len_type, &len_temp,
                           &len_literal)) {
      return false;
    }
    (void)start_type;
    (void)len_type;
    char start_buf[32];
    char len_buf[32];
    const char *start_text = NULL;
    const char *len_text = NULL;
    size_t start_text_len = 0;
    size_t len_text_len = 0;
    if (start_literal) {
      start_text = items[2]->as.atom.data;
      start_text_len = items[2]->as.atom.len;
    } else {
      int written = snprintf(start_buf, sizeof(start_buf), "%%%zu", start_temp);
      if (written <= 0 || (size_t)written >= sizeof(start_buf)) {
        return fail(g->ctx, expr, "slice start temporary is too large");
      }
      start_text = start_buf;
      start_text_len = (size_t)written;
    }
    if (len_literal) {
      len_text = items[3]->as.atom.data;
      len_text_len = items[3]->as.atom.len;
    } else {
      int written = snprintf(len_buf, sizeof(len_buf), "%%%zu", len_temp);
      if (written <= 0 || (size_t)written >= sizeof(len_buf)) {
        return fail(g->ctx, expr, "slice len temporary is too large");
      }
      len_text = len_buf;
      len_text_len = (size_t)written;
    }
    const size_t loan_id = g->loan_counter++;
    const size_t slice_temp = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (slice.from.%s frame !l%zu $%.*s "
                            "%.*s %.*s))",
                         slice_temp, is_mut ? "mut" : "shared", loan_id,
                         (int)var->core_name->as.atom.len,
                         var->core_name->as.atom.data,
                         (int)start_text_len, start_text,
                         (int)len_text_len, len_text)) {
      return false;
    }
    const anl_sexpr *frame = make_type_atom("frame");
    const anl_sexpr *slice_type = make_type_list(
        g, is_mut ? "slice-mut" : "slice", frame, elem, 3);
    if (slice_type == NULL ||
        !add_var(g, items[4], slice_type) ||
        !add_local_decl(g, items[4], slice_type) ||
        !emit_block_line(g, "(store $%.*s %%%zu)",
                         (int)items[4]->as.atom.len,
                         items[4]->as.atom.data, slice_temp)) {
      return false;
    }
    anl_var *slice_var = &g->vars[g->var_count - 1u];
    slice_var->place_owner = slice_source_index;
    const anl_sexpr *body_type = NULL;
    size_t body_temp = 0;
    if (!lower_expr(g, items[5], &body_type, &body_temp)) {
      return false;
    }
    if (type_contains_borrow_mut_closure(g->ctx, body_type, 0)) {
      return fail_code(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "extracting borrow-mut closures from slice expressions "
                       "is not supported in this version");
    }
    if (!emit_block_line(g, "(loan.end !l%zu)", loan_id)) {
      return false;
    }
    if (is_mut && !slice_var->consumed) {
      if (!emit_block_line(g, "(drop $%.*s)",
                           (int)items[4]->as.atom.len,
                           items[4]->as.atom.data)) {
        return false;
      }
      slice_var->consumed = true;
    }
    *out_type = body_type;
    *out_temp = body_temp;
    return true;
  }

  if (atom_is(head, "len")) {
    if (len != 2) {
      return fail(g->ctx, expr, "len takes one slice expression");
    }
    const anl_sexpr *stype = NULL;
    size_t stemp = 0;
    if (!lower_expr(g, items[1], &stype, &stemp)) {
      return false;
    }
    if (!is_list(stype) || stype->as.list.len != 3 ||
        (!atom_is(stype->as.list.items[0], "slice") &&
         !atom_is(stype->as.list.items[0], "slice-mut"))) {
      return fail(g->ctx, expr, "len requires a slice");
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (slice.len %%%zu))", t, stemp)) {
      return false;
    }
    *out_type = make_type_atom("u64");
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "deref")) {
    if (len != 2) {
      return fail(g->ctx, expr, "deref takes one reference expression");
    }
    const anl_sexpr *rtype = NULL;
    size_t rtemp = 0;
    anl_var *mut_cap = NULL;
    if (is_atom(items[1])) {
      anl_var *pv = find_var(g, items[1]);
      if (pv != NULL && pv->is_borrow_mut_capture) mut_cap = pv;
    }
    if (mut_cap != NULL) {
      rtype = mut_cap->type;
      rtemp = mut_cap->temp_id;
    } else if (!lower_expr(g, items[1], &rtype, &rtemp)) {
      return false;
    }
    if (!is_list(rtype) || rtype->as.list.len != 3 ||
        (!atom_is(rtype->as.list.items[0], "ref") &&
         !atom_is(rtype->as.list.items[0], "ref-mut"))) {
      return fail(g->ctx, expr, "deref requires a reference");
    }
    const anl_sexpr *inner = rtype->as.list.items[2];
    if (!type_is_copy_expr(inner) && is_atom(items[1])) {
      anl_var *dref = find_var(g, items[1]);
      if (dref != NULL && dref->is_borrow_capture) {
        return fail_fmt(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "ANL",
                        "cannot mutate shared borrow capture %.*s",
                        (int)items[1]->as.atom.len, items[1]->as.atom.data);
      }
      if (dref != NULL && dref->is_borrow_mut_capture) {
        return fail_fmt(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                        "moving out of borrow-mut closure capture %.*s is "
                        "not supported in this version",
                        (int)items[1]->as.atom.len, items[1]->as.atom.data);
      }
      if (dref != NULL && dref->is_temp &&
          dref->borrow_source != (size_t)-1 &&
          dref->borrow_source < g->var_count &&
          g->vars[dref->borrow_source].is_borrow_mut_capture) {
        const anl_var *src = &g->vars[dref->borrow_source];
        return fail_fmt(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                        "moving out of borrow-mut closure capture %.*s is "
                        "not supported in this version",
                        (int)src->name->as.atom.len, src->name->as.atom.data);
      }
    }
    /* Copy-ness of T is decided after monomorphization (GENERICS.md 4.2).
     * Copy values stay copies; concrete non-Copy values move out of the
     * referenced place.  Generic pointees keep the copy form so the
     * monomorphizer can rewrite it to a move for non-Copy instances. */
    const bool maybe_copy =
        type_is_copy_expr(inner) ||
        type_expr_mentions_params(inner, g->ctx->cur_type_params) ||
        (g->ctx->allow_self_type && atom_is(inner, "Self"));
    anl_var *deref_owner = NULL;
    const size_t inner_bmut_count =
        maybe_copy ? 0u : type_borrow_mut_closure_count(g->ctx, inner, 0);
    if (!type_is_copy_expr(inner) && is_atom(items[1])) {
      anl_var *ref = find_var(g, items[1]);
      if (ref != NULL && ref->is_temp &&
          ref->borrow_source != (size_t)-1 &&
          ref->borrow_source < g->var_count) {
        g->vars[ref->borrow_source].consumed = true;
      }
      if (ref != NULL && ref->place_owner != (size_t)-1 &&
          ref->place_owner < g->var_count) {
        deref_owner = &g->vars[ref->place_owner];
      }
    }
    if (deref_owner != NULL && deref_owner->is_move_capture) {
      /* A move capture is restored from the environment on every call, so a
       * non-Copy move-out through a slice/index binding would read a moved
       * out slot on the second invocation.  Keep it rejected like the get/
       * match extraction paths. */
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "ANL",
                       "cannot move out of owned closure capture; use set "
                       "or return a copied value");
    }
    if (deref_owner != NULL && inner_bmut_count > 0u) {
      const size_t owner_bmut_count =
          type_borrow_mut_closure_count(g->ctx, deref_owner->type, 0);
      if (owner_bmut_count != inner_bmut_count) {
        return fail_code(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                         "moving a borrow-mut closure out of an aggregate "
                         "holding multiple borrow-mut closures is not "
                         "supported in this version");
      }
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s (deref %%%zu)))", t,
                         maybe_copy ? "copy" : "move", rtemp)) {
      return false;
    }
    if (deref_owner != NULL && inner_bmut_count > 0u &&
        deref_owner->borrowed_source_count > 0u &&
        !transfer_var_borrows_to_temp(g, deref_owner, t)) {
      return false;
    }
    *out_type = inner;
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "array")) {
    if (len < 2) {
      return fail(g->ctx, expr, "array requires an element type");
    }
    const anl_sexpr *elem = items[1];
    if (!validate_type_expr(g->ctx, elem)) {
      return false;
    }
    const size_t count = len - 2u;
    size_t temps[64];
    size_t array_borrow_sources[ANL_MAX_CLOSURE_CAPTURES];
    bool array_borrow_sources_mut[ANL_MAX_CLOSURE_CAPTURES];
    size_t array_borrow_count = 0u;
    if (count > 64u) {
      return fail(g->ctx, expr, "array literal too long");
    }
    for (size_t i = 0; i < count; ++i) {
      const anl_sexpr *etype = NULL;
      if (!lower_expr(g, items[i + 2], &etype, &temps[i])) {
        return false;
      }
      if (!sexpr_equal(etype, elem)) {
        return fail(g->ctx, items[i + 2], "array element type mismatch");
      }
      append_temp_borrows(g, temps[i], array_borrow_sources,
                          array_borrow_sources_mut, &array_borrow_count);
    }
    const anl_sexpr *len_atom = make_int_atom(g, count);
    if (len_atom == NULL) {
      return false;
    }
    const anl_sexpr *array_type =
        make_type_list(g, "array", elem, len_atom, 3);
    if (array_type == NULL) {
      return false;
    }
    const size_t t = g->temp_counter++;
    anl_buf line;
    anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (make.array ", t) &&
               write_core_type(g->ctx, &line, array_type);
    for (size_t i = 0; ok && i < count; ++i) {
      ok = emitf(g->ctx, &line, " %%%zu", temps[i]);
    }
    ok = ok && emit_append(g->ctx, &line, "))", 2);
    if (!ok ||
        !anl_buf_append(&g->blocks[g->current_block].code, "          ", 10) ||
        !anl_buf_append(&g->blocks[g->current_block].code, line.data,
                       line.len) ||
        !block_line_end(g)) {
      anl_buf_free(&line);
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    anl_buf_free(&line);
    if (array_borrow_count > 0u &&
        !record_temp_borrow(g, t, array_borrow_sources,
                            array_borrow_sources_mut, array_borrow_count)) {
      return false;
    }
    *out_type = array_type;
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "write")) {
    if (len != 3 || !is_atom(items[1])) {
      return fail(g->ctx, expr, "write must be (write REF EXPR)");
    }
    anl_var *ref = find_var(g, items[1]);
    if (ref != NULL && ref->is_borrow_capture) {
      return fail_fmt(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "ANL",
                      "cannot mutate shared borrow capture %.*s",
                      (int)items[1]->as.atom.len, items[1]->as.atom.data);
    }
    if (ref == NULL || !ref->is_temp || !is_list(ref->type) ||
        ref->type->as.list.len != 3 ||
        !atom_is(ref->type->as.list.items[0], "ref-mut")) {
      return fail(g->ctx, items[1], "write requires a mutable reference");
    }
    const anl_sexpr *value_type = NULL;
    size_t value_temp = 0;
    if (!lower_expr(g, items[2], &value_type, &value_temp)) {
      return false;
    }
    if (!sexpr_equal(value_type, ref->type->as.list.items[2])) {
      return fail(g->ctx, expr, "write value type mismatch");
    }
    if (!emit_block_line(g, "(store (deref %%%zu) %%%zu)", ref->temp_id,
                         value_temp)) {
      return false;
    }
    const size_t unit_temp = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", unit_temp)) {
      return false;
    }
    *out_type = make_type_atom("unit");
    *out_temp = unit_temp;
    return true;
  }

  if (atom_is(head, "unsafe")) {
    if (len != 2) return fail(g->ctx, expr, "unsafe takes one expression");
    if (g->unsafe_depth > 0) {
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "nested unsafe wrapper");
    }
    g->unsafe_depth += 1;
    const bool ok = lower_expr(g, items[1], out_type, out_temp);
    g->unsafe_depth -= 1;
    return ok;
  }
  if (atom_is(head, "lib.open")) {
    if (len != 2 || items[1]->kind != ANL_SEXPR_STRING)
      return fail(g->ctx, expr, "lib.open takes a library name string");
    if (!g->is_unsafe_fn && g->unsafe_depth == 0)
      return fail(g->ctx, expr, "lib.open requires an unsafe block");
    const char *lpath = items[1]->as.string.data;
    const size_t lplen = items[1]->as.string.len;
    const bool native_path = lplen >= 7u &&
        memcmp(lpath + lplen - 7u, ".anl.so", 7u) == 0;
    if (g->ctx->ffi == NULL && !native_path)
      return fail(g->ctx, expr, "lib.open requires an FFI binding environment");
    char region[32];
    snprintf(region, sizeof(region), "libreg%zu", g->region_counter++);
    const anl_sexpr *region_atom = make_atom_copy(g, region, strlen(region));
    anl_buf line;
    anl_buf_init(&line);
    const size_t t = g->temp_counter++;
    bool ok = emitf(g->ctx, &line, "(let %%%zu (unsafe (lib.open ", t) &&
               write_sexpr(g->ctx, &line, region_atom) &&
               emit_str(g->ctx, &line, " ") &&
               write_sexpr(g->ctx, &line, items[1]) &&
               emit_str(g->ctx, &line, ")))");
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    *out_type = make_type_list(g, "anl-lib", region_atom, NULL, 2);
    *out_temp = t;
    return *out_type != NULL;
  }
  if (atom_is(head, "lib.symbol")) {
    if (len != 4 || !is_atom(items[1]))
      return fail(g->ctx, expr, "lib.symbol takes HANDLE BINDING FN or "
                                "HANDLE \"SYMBOL\" (fn ...)");
    const bool native_sym = items[2]->kind == ANL_SEXPR_STRING;
    if (!native_sym && (!is_atom(items[2]) || !is_atom(items[3])))
      return fail(g->ctx, expr, "lib.symbol takes HANDLE BINDING FN");
    if (native_sym && !is_list(items[3]))
      return fail(g->ctx, expr,
                  "lib.symbol typed form takes HANDLE \"SYMBOL\" (fn ...)");
    anl_var *handle = find_var(g, items[1]);
    if (handle == NULL || !handle->is_temp || !is_list(handle->type) ||
        handle->type->as.list.len != 2 ||
        !atom_is(handle->type->as.list.items[0], "anl-lib"))
      return fail(g->ctx, items[1], "lib.symbol requires a library handle");
    const anl_sexpr *region_atom = handle->type->as.list.items[1];
    anl_buf line;
    anl_buf_init(&line);
    const size_t t = g->temp_counter++;
    bool ok = emitf(g->ctx, &line, "(let %%%zu (unsafe (lib.symbol ", t) &&
               write_sexpr(g->ctx, &line, region_atom) &&
               emitf(g->ctx, &line, " %%%zu ", handle->temp_id) &&
               write_sexpr(g->ctx, &line, items[2]) &&
               emit_str(g->ctx, &line, " ") &&
               write_sexpr(g->ctx, &line, items[3]) &&
               emit_str(g->ctx, &line, ")))");
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    if (native_sym) {
      anl_ffi_function *fn = NULL;
      char err[256];
      err[0] = '\0';
      anl_status st = anl_ffi_function_parse_type(
          g->ctx->arena, "native", 6u, items[2]->as.string.data,
          items[2]->as.string.len, items[3], &fn, err, sizeof err);
      if (st != ANL_OK || fn == NULL) {
        return fail_fmt(g->ctx, items[3], ANL_DIAG_UNSUPPORTED, "V16",
                        "native module symbol type: %s",
                        err[0] != '\0' ? err : "invalid signature");
      }
      if (t < sizeof(g->native_fn_temps) / sizeof(g->native_fn_temps[0])) {
        g->native_fn_temps[t] = fn;
      }
      *out_type = make_type_list(g, "anl-fn-native", region_atom, items[3], 3);
      *out_temp = t;
      return *out_type != NULL;
    }
    *out_type = make_type_list(g, "anl-fn", items[2], items[3], 3);
    *out_temp = t;
    return *out_type != NULL;
  }

  if (atom_is(head, "call.extern")) {
    if (len < 3 || !is_atom(items[1]) || !is_atom(items[2]))
      return fail(g->ctx, expr, "call.extern takes BINDING FN and arguments");
    if (!g->is_unsafe_fn && g->unsafe_depth == 0)
      return fail(g->ctx, expr, "call.extern requires an unsafe block");
    if (g->ctx->ffi == NULL)
      return fail(g->ctx, expr, "call.extern requires an FFI environment");
    const anl_ffi_binding *binding = anl_ffi_find_binding(
        g->ctx->ffi, items[1]->as.atom.data, items[1]->as.atom.len);
    if (binding == NULL) return fail(g->ctx, items[1], "unknown FFI binding");
    const anl_ffi_function *fn = anl_ffi_find_function(
        binding, items[2]->as.atom.data, items[2]->as.atom.len);
    if (fn == NULL) return fail(g->ctx, items[2], "unknown FFI function");
    return lower_ffi_call(g, expr, fn, items[1], items[2], 3, false, 0,
                          out_type, out_temp);
  }
  if (atom_is(head, "call.fnptr")) {
    if (len < 2)
      return fail(g->ctx, expr, "call.fnptr takes a function value and arguments");
    if (!g->is_unsafe_fn && g->unsafe_depth == 0)
      return fail(g->ctx, expr, "call.fnptr requires an unsafe block");
    const anl_sexpr *ftype = NULL;
    size_t ftemp = 0;
    if (!lower_expr(g, items[1], &ftype, &ftemp)) return false;
    if (is_list(ftype) && ftype->as.list.len == 3 &&
        atom_is(ftype->as.list.items[0], "anl-fn-native")) {
      const anl_ffi_function *fn =
          ftemp < sizeof(g->native_fn_temps) / sizeof(g->native_fn_temps[0])
              ? g->native_fn_temps[ftemp]
              : NULL;
      if (fn == NULL) {
        return fail(g->ctx, items[1], "invalid native module function value");
      }
      return lower_ffi_call(g, expr, fn, NULL, NULL, 2, true, ftemp,
                            out_type, out_temp);
    }
    if (g->ctx->ffi == NULL)
      return fail(g->ctx, expr, "call.fnptr requires an FFI environment");
    if (!is_list(ftype) || ftype->as.list.len != 3 ||
        !atom_is(ftype->as.list.items[0], "anl-fn"))
      return fail(g->ctx, items[1], "call.fnptr requires a foreign function");
    const anl_sexpr *b_atom = ftype->as.list.items[1];
    const anl_sexpr *f_atom = ftype->as.list.items[2];
    const anl_ffi_binding *binding = anl_ffi_find_binding(
        g->ctx->ffi, b_atom->as.atom.data, b_atom->as.atom.len);
    if (binding == NULL) return fail(g->ctx, b_atom, "unknown FFI binding");
    const anl_ffi_function *fn = anl_ffi_find_function(
        binding, f_atom->as.atom.data, f_atom->as.atom.len);
    if (fn == NULL) return fail(g->ctx, f_atom, "unknown FFI function");
    return lower_ffi_call(g, expr, fn, b_atom, f_atom, 2, true, ftemp,
                          out_type, out_temp);
  }

  if (atom_is(head, "lib.close")) {
    if (len != 2 || !is_atom(items[1]))
      return fail(g->ctx, expr, "lib.close takes a library handle");
    anl_var *handle = find_var(g, items[1]);
    if (handle == NULL || !handle->is_temp || !is_list(handle->type) ||
        handle->type->as.list.len != 2 ||
        !atom_is(handle->type->as.list.items[0], "anl-lib"))
      return fail(g->ctx, items[1], "lib.close requires a library handle");
    if (!emit_block_line(g, "(unsafe (lib.close %%%zu))", handle->temp_id))
      return false;
    const size_t ut = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", ut)) return false;
    *out_type = make_type_atom("unit");
    *out_temp = ut;
    return true;
  }
  if (atom_is(head, "export.fnptr")) {
    if (len != 2 || !is_atom(items[1]))
      return fail(g->ctx, expr, "export.fnptr takes a function name");
    anl_fn_info *export_info = find_fn_info(g->ctx, items[1]);
    if (export_info != NULL && export_info->type_params != NULL) {
      return fail_fmt(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "generic function %.*s cannot be exported",
                      (int)items[1]->as.atom.len, items[1]->as.atom.data);
    }
    if (!g->is_unsafe_fn && g->unsafe_depth == 0)
      return fail(g->ctx, expr, "export.fnptr requires an unsafe block");
    const size_t t = g->temp_counter++;
    anl_buf line; anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (unsafe (export.fnptr ", t) &&
               write_sexpr(g->ctx, &line, items[1]) &&
               emit_str(g->ctx, &line, ")))");
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    *out_type = make_type_atom("__callback");
    *out_temp = t;
    return true;
  }
  if (atom_is(head, "extern.global.get")) {
    if (len != 3 || !is_atom(items[1]) || !is_atom(items[2]))
      return fail(g->ctx, expr, "extern.global.get takes BINDING GLOBAL");
    if (!g->is_unsafe_fn && g->unsafe_depth == 0)
      return fail(g->ctx, expr, "extern.global.get requires an unsafe block");
    if (g->ctx->ffi == NULL)
      return fail(g->ctx, expr, "extern.global.get requires an FFI environment");
    const anl_ffi_binding *binding = anl_ffi_find_binding(
        g->ctx->ffi, items[1]->as.atom.data, items[1]->as.atom.len);
    if (binding == NULL) return fail(g->ctx, items[1], "unknown FFI binding");
    const anl_ffi_global *glob = anl_ffi_find_global(
        binding, items[2]->as.atom.data, items[2]->as.atom.len);
    if (glob == NULL) return fail(g->ctx, items[2], "unknown FFI global");
    const anl_sexpr *rtype = ffi_surface_type(g, items[1], &glob->type);
    if (rtype == NULL)
      return fail(g->ctx, expr, "unsupported FFI global type in .anl");
    const size_t t = g->temp_counter++;
    anl_buf line; anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (unsafe (extern.global.get ", t) &&
               write_sexpr(g->ctx, &line, items[1]) &&
               emit_str(g->ctx, &line, " ") &&
               write_sexpr(g->ctx, &line, items[2]) &&
               emit_str(g->ctx, &line, ")))");
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    *out_type = rtype;
    *out_temp = t;
    return true;
  }
  if (atom_is(head, "extern.global.set")) {
    if (len != 4 || !is_atom(items[1]) || !is_atom(items[2]))
      return fail(g->ctx, expr, "extern.global.set takes BINDING GLOBAL VALUE");
    if (!g->is_unsafe_fn && g->unsafe_depth == 0)
      return fail(g->ctx, expr, "extern.global.set requires an unsafe block");
    if (g->ctx->ffi == NULL)
      return fail(g->ctx, expr, "extern.global.set requires an FFI environment");
    const anl_ffi_binding *binding = anl_ffi_find_binding(
        g->ctx->ffi, items[1]->as.atom.data, items[1]->as.atom.len);
    if (binding == NULL) return fail(g->ctx, items[1], "unknown FFI binding");
    const anl_ffi_global *glob = anl_ffi_find_global(
        binding, items[2]->as.atom.data, items[2]->as.atom.len);
    if (glob == NULL) return fail(g->ctx, items[2], "unknown FFI global");
    const anl_sexpr *vtype = NULL;
    size_t vtemp = 0;
    if (!lower_expr(g, items[3], &vtype, &vtemp)) return false;
    anl_buf line; anl_buf_init(&line);
    bool ok = emit_str(g->ctx, &line, "(unsafe (extern.global.set ") &&
               write_sexpr(g->ctx, &line, items[1]) &&
               emit_str(g->ctx, &line, " ") &&
               write_sexpr(g->ctx, &line, items[2]) &&
               emitf(g->ctx, &line, " %%%zu))", vtemp);
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    const size_t ut = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", ut)) return false;
    *out_type = make_type_atom("unit");
    *out_temp = ut;
    return true;
  }

  if (atom_is(head, "bytes.borrow_elem.shared") ||
      atom_is(head, "bytes.borrow_elem.mut")) {
    return lower_bytes_borrow_elem(g, expr, atom_is(head, "bytes.borrow_elem.mut"),
                                   out_type, out_temp);
  }

  if (atom_is(head, "with-vec-ref") || atom_is(head, "with-vec-ref-mut")) {
    const bool is_mut = atom_is(head, "with-vec-ref-mut");
    if (len != 6 || !is_atom(items[1])) {
      return fail(g->ctx, expr,
                  "with-vec-ref takes V IDX (R) BODY FALLBACK");
    }
    const anl_sexpr *binding_atom = NULL;
    if (is_atom(items[3])) {
      binding_atom = items[3];
    } else if (is_list(items[3]) && items[3]->as.list.len == 1 &&
               is_atom(items[3]->as.list.items[0])) {
      binding_atom = items[3]->as.list.items[0];
    } else {
      return fail(g->ctx, expr,
                  "with-vec-ref takes V IDX (R) BODY FALLBACK");
    }
    anl_var *vvar = find_var(g, items[1]);
    if (vvar == NULL || vvar->is_temp) {
      return fail(g->ctx, items[1], "with-vec-ref requires a vector variable");
    }
    const anl_sexpr *vtype = vvar->type;
    if (!is_list(vtype) || vtype->as.list.len != 2 ||
        !is_atom(vtype->as.list.items[0])) {
      return fail(g->ctx, items[1], "with-vec-ref requires a Vec<T> variable");
    }
    const anl_sexpr *elem = vtype->as.list.items[1];
    anl_fn_info *accessor = find_gvec_accessor(g, is_mut ? "get_mut" : "get_ref");
    if (accessor == NULL) {
      return fail(g->ctx, expr, is_mut
                  ? "with-vec-ref-mut requires std.gvec get_mut"
                  : "with-vec-ref requires std.gvec get_ref");
    }
    const anl_sexpr *itype = NULL;
    size_t itemp = 0;
    if (!lower_expr(g, items[2], &itype, &itemp)) {
      return false;
    }
    const size_t id = g->match_counter++;
    const size_t loan_id = g->loan_counter++;
    const size_t rv_temp = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (borrow.%s !l%zu frame $%.*s))",
                         rv_temp, is_mut ? "mut" : "shared", loan_id,
                         (int)vvar->core_name->as.atom.len,
                         vvar->core_name->as.atom.data)) {
      return false;
    }
    const size_t res_temp = g->temp_counter++;
    anl_buf call_line;
    anl_buf_init(&call_line);
    bool call_ok = emitf(g->ctx, &call_line, "(let %%%zu (call (inst ", res_temp) &&
                   write_sexpr(g->ctx, &call_line, accessor->name) &&
                   emit_str(g->ctx, &call_line, " ") &&
                   write_core_type(g->ctx, &call_line, elem) &&
                   emitf(g->ctx, &call_line, ") %%%zu %%%zu))", rv_temp, itemp);
    if (!call_ok || !emit_line_buf(g, &call_line)) {
      anl_buf_free(&call_line);
      return false;
    }
    anl_buf_free(&call_line);
    const size_t ok_temp = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (result.is-ok %%%zu))", ok_temp,
                         res_temp) ||
        !emit_block_line(g, "(switch %%%zu (case true @vec_ok%zu) "
                            "(case false @vec_err%zu))", ok_temp, id, id) ||
        !start_block(g, "vec_ok%zu", id)) {
      return false;
    }
    const size_t ref_temp = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (result.take-ok %%%zu))", ref_temp,
                         res_temp)) {
      return false;
    }
    const anl_sexpr *ref_type = make_type_list(
        g, is_mut ? "ref-mut" : "ref", make_type_atom("frame"), elem, 3);
    const size_t saved_vars = g->var_count;
    if (ref_type == NULL ||
        !add_temp_var(g, binding_atom, ref_type, ref_temp)) {
      return false;
    }
    const anl_sexpr *body_type = NULL;
    size_t body_temp = 0;
    if (!lower_expr(g, items[4], &body_type, &body_temp)) {
      return false;
    }
    char hidden[32];
    snprintf(hidden, sizeof(hidden), "vec_tmp%zu", id);
    const anl_sexpr *hidden_atom = make_atom_copy(g, hidden, strlen(hidden));
    if (hidden_atom == NULL || !add_local_decl(g, hidden_atom, body_type)) {
      return false;
    }
    if (!emit_block_line(g, "(store $%s %%%zu)", hidden, body_temp) ||
        !emit_block_line(g, "(br @vec_join%zu)", id)) {
      return false;
    }
    g->var_count = saved_vars;
    if (!start_block(g, "vec_err%zu", id) ||
        !emit_block_line(g, "(result.take-err %%%zu)", res_temp)) {
      return false;
    }
    const anl_sexpr *fb_type = NULL;
    size_t fb_temp = 0;
    if (!lower_expr(g, items[5], &fb_type, &fb_temp)) {
      return false;
    }
    if (!sexpr_equal(body_type, fb_type)) {
      return fail(g->ctx, expr,
                  is_mut ? "with-vec-ref-mut branches have different types"
                         : "with-vec-ref branches have different types");
    }
    if (!emit_block_line(g, "(store $%s %%%zu)", hidden, fb_temp) ||
        !emit_block_line(g, "(br @vec_join%zu)", id) ||
        !start_block(g, "vec_join%zu", id) ||
        !emit_block_line(g, "(loan.end !l%zu)", loan_id)) {
      return false;
    }
    const size_t joined = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (move $%s))", joined, hidden)) {
      return false;
    }
    g->var_count = saved_vars;
    *out_type = body_type;
    *out_temp = joined;
    return true;
  }

  if (atom_is(head, "with-index") || atom_is(head, "with-index-mut")) {
    if (len != 6)
      return fail(g->ctx, expr,
                  "with-index takes SLICE IDX (R) BODY FALLBACK");
    const anl_sexpr *binding_atom = NULL;
    if (is_atom(items[3])) {
      binding_atom = items[3];
    } else if (is_list(items[3]) && items[3]->as.list.len == 1 &&
               is_atom(items[3]->as.list.items[0])) {
      binding_atom = items[3]->as.list.items[0];
    } else {
      return fail(g->ctx, expr,
                  "with-index takes SLICE IDX (R) BODY FALLBACK");
    }
    const bool is_mut = atom_is(head, "with-index-mut");
    if (!is_atom(items[1]))
      return fail(g->ctx, items[1], "with-index requires a slice variable");
    anl_var *svar = find_var(g, items[1]);
    if (svar == NULL || svar->is_temp)
      return fail(g->ctx, items[1], "with-index requires a slice variable");
    const anl_sexpr *stype = svar->type;
    if (!is_list(stype) || stype->as.list.len != 3 ||
        (!atom_is(stype->as.list.items[0], "slice") &&
         !atom_is(stype->as.list.items[0], "slice-mut")))
      return fail(g->ctx, items[1], "with-index requires a slice");
    const anl_sexpr *elem = stype->as.list.items[2];
    const anl_sexpr *itype = NULL;
    size_t itemp = 0;
    if (!lower_expr(g, items[2], &itype, &itemp)) return false;
    const size_t id = g->match_counter++;
    const size_t loan_id = g->loan_counter++;
    const size_t res_temp = g->temp_counter++;
    const char *kind = is_mut ? "index.checked.mut" : "index.checked.shared";
    if (!emit_block_line(g, "(let %%%zu (%s frame !l%zu $%.*s %%%zu))",
                         res_temp, kind, loan_id,
                         (int)svar->core_name->as.atom.len,
                         svar->core_name->as.atom.data, itemp)) return false;
    const size_t ok_temp = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (result.is-ok %%%zu))", ok_temp,
                         res_temp) ||
        !emit_block_line(g, "(switch %%%zu (case true @idx_ok%zu) "
                            "(case false @idx_err%zu))", ok_temp, id, id) ||
        !start_block(g, "idx_ok%zu", id)) return false;
    const size_t ref_temp = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (result.take-ok %%%zu))", ref_temp,
                         res_temp)) return false;
    const anl_sexpr *ref_type = make_type_list(
        g, is_mut ? "ref-mut" : "ref", make_type_atom("frame"), elem, 3);
    const size_t saved_vars = g->var_count;
    const size_t index_slice_index = (size_t)(svar - g->vars);
    if (ref_type == NULL || !add_temp_var(g, binding_atom, ref_type, ref_temp))
      return false;
    g->vars[g->var_count - 1u].place_owner =
        svar->place_owner != (size_t)-1 ? svar->place_owner
                                        : index_slice_index;
    const anl_sexpr *body_type = NULL;
    size_t body_temp = 0;
    if (!lower_expr(g, items[4], &body_type, &body_temp)) return false;
    if (type_contains_borrow_mut_closure(g->ctx, body_type, 0)) {
      return fail_code(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "extracting borrow-mut closures from slice expressions "
                       "is not supported in this version");
    }
    char hidden[32];
    snprintf(hidden, sizeof(hidden), "idx_tmp%zu", id);
    const anl_sexpr *hidden_atom = make_atom_copy(g, hidden, strlen(hidden));
    if (hidden_atom == NULL || !add_local_decl(g, hidden_atom, body_type))
      return false;
    if (!emit_block_line(g, "(store $%s %%%zu)", hidden, body_temp) ||
        !emit_block_line(g, "(br @idx_join%zu)", id) ||
        !start_block(g, "idx_err%zu", id) ||
        !emit_block_line(g, "(result.take-err %%%zu)", res_temp)) return false;
    const anl_sexpr *fb_type = NULL;
    size_t fb_temp = 0;
    if (!lower_expr(g, items[5], &fb_type, &fb_temp)) return false;
    if (!sexpr_equal(body_type, fb_type))
      return fail(g->ctx, expr, "with-index branches have different types");
    if (type_contains_borrow_mut_closure(g->ctx, fb_type, 0)) {
      return fail_code(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "extracting borrow-mut closures from slice expressions "
                       "is not supported in this version");
    }
    if (!emit_block_line(g, "(store $%s %%%zu)", hidden, fb_temp) ||
        !emit_block_line(g, "(br @idx_join%zu)", id) ||
        !start_block(g, "idx_join%zu", id) ||
        !emit_block_line(g, "(loan.end !l%zu)", loan_id)) return false;
    const size_t joined = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (move $%s))", joined, hidden))
      return false;
    g->var_count = saved_vars;
    *out_type = body_type;
    *out_temp = joined;
    return true;
  }

  if (atom_is(head, "ffi.make")) {
    if (len < 3 || !is_atom(items[1]) || !is_atom(items[2]))
      return fail(g->ctx, expr, "ffi.make takes BINDING TYPE and fields");
    const anl_sexpr *ftype = make_type_list(g, "ffi", items[1], items[2], 3);
    if (ftype == NULL) return false;
    const size_t t = g->temp_counter++;
    anl_buf line; anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (ffi.make ", t) &&
               write_sexpr(g->ctx, &line, items[1]) &&
               emit_str(g->ctx, &line, " ") &&
               write_sexpr(g->ctx, &line, items[2]);
    for (size_t i = 3; ok && i < len; ++i) {
      const anl_sexpr *fld = items[i];
      if (!is_list(fld) || fld->as.list.len != 3 ||
          !atom_is(fld->as.list.items[0], "field") ||
          !is_atom(fld->as.list.items[1])) {
        anl_buf_free(&line);
        return fail(g->ctx, fld, "ffi.make field must be (field NAME EXPR)");
      }
      const anl_sexpr *vtype = NULL;
      size_t vtemp = 0;
      if (!lower_expr(g, fld->as.list.items[2], &vtype, &vtemp)) {
        anl_buf_free(&line); return false;
      }
      ok = emit_str(g->ctx, &line, " (field ") &&
           write_sexpr(g->ctx, &line, fld->as.list.items[1]) &&
           emitf(g->ctx, &line, " %%%zu)", vtemp);
    }
    ok = ok && emit_str(g->ctx, &line, "))");
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    *out_type = ftype;
    *out_temp = t;
    return true;
  }
  if (atom_is(head, "ffi.get")) {
    if (len != 3 || !is_atom(items[2]))
      return fail(g->ctx, expr, "ffi.get takes AGG and FIELD");
    const anl_sexpr *atype = NULL;
    size_t atemp = 0;
    if (!lower_expr(g, items[1], &atype, &atemp)) return false;
    if (!is_list(atype) || atype->as.list.len != 3 ||
        !atom_is(atype->as.list.items[0], "ffi"))
      return fail(g->ctx, items[1], "ffi.get requires an FFI aggregate");
    if (g->ctx->ffi == NULL)
      return fail(g->ctx, expr, "ffi.get requires an FFI environment");
    const anl_sexpr *batom = atype->as.list.items[1];
    const anl_sexpr *tatom = atype->as.list.items[2];
    const anl_ffi_binding *binding = anl_ffi_find_binding(
        g->ctx->ffi, batom->as.atom.data, batom->as.atom.len);
    if (binding == NULL) return fail(g->ctx, batom, "unknown FFI binding");
    const anl_ffi_type_desc *desc = anl_ffi_find_type_desc(
        binding, tatom->as.atom.data, tatom->as.atom.len);
    if (desc == NULL) return fail(g->ctx, tatom, "unknown FFI type");
    const anl_sexpr *field_type = NULL;
    const size_t fc = anl_ffi_type_desc_field_count(desc);
    for (size_t i = 0; i < fc; ++i) {
      const anl_ffi_field_info *fi = anl_ffi_type_desc_field(desc, i);
      if (fi != NULL && fi->name_len == items[2]->as.atom.len &&
          memcmp(fi->name, items[2]->as.atom.data, fi->name_len) == 0) {
        field_type = ffi_surface_type(g, batom, &fi->type);
        break;
      }
    }
    if (field_type == NULL)
      return fail(g->ctx, items[2], "unknown or unsupported FFI field");
    const size_t t = g->temp_counter++;
    anl_buf line; anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (ffi.get %%%zu ", t, atemp) &&
               write_sexpr(g->ctx, &line, items[2]) &&
               emit_str(g->ctx, &line, "))");
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    if (!emit_block_line(g, "(drop %%%zu)", atemp)) return false;
    *out_type = field_type;
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "not") || atom_is(head, "and") || atom_is(head, "or")) {
    if (len != (atom_is(head, "not") ? 2u : 3u))
      return fail(g->ctx, expr, "invalid boolean operation");
    const anl_sexpr *at = NULL, *bt = NULL;
    size_t a = 0, b = 0;
    if (!lower_expr(g, items[1], &at, &a) ||
        (!atom_is(head, "not") && !lower_expr(g, items[2], &bt, &b)))
      return false;
    if (!type_is_bool_expr(at) || (!atom_is(head, "not") && !type_is_bool_expr(bt)))
      return fail(g->ctx, expr, "boolean operands must have type bool");
    const size_t t = g->temp_counter++;
    if (atom_is(head, "not")) {
      size_t f = 0;
      if (!emit_bool_const(g, false, &f) ||
          !emit_block_line(g, "(let %%%zu (cmp eq bool %%%zu %%%zu))", t, a, f))
        return false;
    } else if (atom_is(head, "and")) {
      size_t f = 0;
      if (!emit_bool_const(g, false, &f) ||
          !emit_block_line(g, "(let %%%zu (select bool %%%zu %%%zu %%%zu))", t, a, b, f))
        return false;
    } else {
      size_t tr = 0;
      if (!emit_bool_const(g, true, &tr) ||
          !emit_block_line(g, "(let %%%zu (select bool %%%zu %%%zu %%%zu))", t, a, tr, b))
        return false;
    }
    *out_type = make_type_atom("bool");
    *out_temp = t;
    return true;
  }
  if (atom_is(head, "band") || atom_is(head, "bor") || atom_is(head, "bxor")) {
    if (len != 3) return fail(g->ctx, expr, "bit op takes two operands");
    const anl_sexpr *ta = NULL, *tb = NULL;
    size_t a = 0, b = 0;
    if (!lower_expr(g, items[1], &ta, &a) || !lower_expr(g, items[2], &tb, &b))
      return false;
    if (!sexpr_equal(ta, tb) || !type_is_int_or_param(g, ta))
      return fail(g->ctx, expr, "bit operands must have the same integer type");
    const char *op = atom_is(head, "band") ? "and" : atom_is(head, "bor") ? "or" : "xor";
    const size_t t = g->temp_counter++;
    anl_buf line; anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (bit %s ", t, op) &&
               write_sexpr(g->ctx, &line, ta) &&
               emitf(g->ctx, &line, " %%%zu %%%zu))", a, b);
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    *out_type = ta; *out_temp = t; return true;
  }
  if (atom_is(head, "bitnot")) {
    if (len != 2) return fail(g->ctx, expr, "bitnot takes one operand");
    const anl_sexpr *ta = NULL; size_t a = 0;
    if (!lower_expr(g, items[1], &ta, &a)) return false;
    if (!type_is_int_or_param(g, ta)) return fail(g->ctx, expr, "bitnot requires integer");
    const size_t t = g->temp_counter++;
    anl_buf line; anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (unary bitnot ", t) &&
               write_sexpr(g->ctx, &line, ta) &&
               emitf(g->ctx, &line, " %%%zu))", a);
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    *out_type = ta; *out_temp = t; return true;
  }
  if (atom_is(head, "shl") || atom_is(head, "shr")) {
    if (len != 3) return fail(g->ctx, expr, "shift takes two operands");
    const anl_sexpr *ta = NULL, *tb = NULL; size_t a = 0, b = 0;
    if (!lower_expr(g, items[1], &ta, &a) || !lower_expr(g, items[2], &tb, &b))
      return false;
    if (!sexpr_equal(ta, tb) || !type_is_int_or_param(g, ta))
      return fail(g->ctx, expr, "shift operands must have the same integer type");
    const size_t t = g->temp_counter++;
    anl_buf line; anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (shift wrap %s ", t,
                    atom_is(head, "shl") ? "shl" : "shr") &&
               write_sexpr(g->ctx, &line, ta) &&
               emitf(g->ctx, &line, " %%%zu %%%zu))", a, b);
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    *out_type = ta; *out_temp = t; return true;
  }
  if (atom_is(head, "add.sat") || atom_is(head, "sub.sat") || atom_is(head, "mul.sat")) {
    if (len != 3) return fail(g->ctx, expr, "sat arithmetic takes two operands");
    const anl_sexpr *ta = NULL, *tb = NULL; size_t a = 0, b = 0;
    if (!lower_expr(g, items[1], &ta, &a) || !lower_expr(g, items[2], &tb, &b))
      return false;
    if (!sexpr_equal(ta, tb) || !type_is_int_or_param(g, ta))
      return fail(g->ctx, expr, "sat operands must have the same integer type");
    const char *op = atom_is(head, "add.sat") ? "add" : atom_is(head, "sub.sat") ? "sub" : "mul";
    const size_t t = g->temp_counter++;
    anl_buf line; anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (arith sat %s ", t, op) &&
               write_sexpr(g->ctx, &line, ta) &&
               emitf(g->ctx, &line, " %%%zu %%%zu))", a, b);
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    *out_type = ta; *out_temp = t; return true;
  }
  if (atom_is(head, "fadd") || atom_is(head, "fsub") ||
      atom_is(head, "fmul") || atom_is(head, "fdiv")) {
    if (len != 3) return fail(g->ctx, expr, "float op takes two operands");
    const anl_sexpr *ta = NULL, *tb = NULL; size_t a = 0, b = 0;
    if (!lower_expr(g, items[1], &ta, &a) || !lower_expr(g, items[2], &tb, &b))
      return false;
    if (!sexpr_equal(ta, tb) ||
        !(atom_is(ta, "f32") || atom_is(ta, "f64")))
      return fail(g->ctx, expr, "float operands must be f32 or f64 of the same type");
    const char *op = atom_is(head, "fadd") ? "add" : atom_is(head, "fsub") ? "sub" :
                     atom_is(head, "fmul") ? "mul" : "div";
    const size_t t = g->temp_counter++;
    anl_buf line; anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (float %s ", t, op) &&
               write_sexpr(g->ctx, &line, ta) &&
               emitf(g->ctx, &line, " %%%zu %%%zu))", a, b);
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    *out_type = ta; *out_temp = t; return true;
  }
  if (atom_is(head, "select")) {
    if (len != 4) return fail(g->ctx, expr, "select takes condition, a, b");
    const anl_sexpr *ct = NULL, *at = NULL, *bt = NULL;
    size_t c = 0, a = 0, b = 0;
    if (!lower_expr(g, items[1], &ct, &c) ||
        !lower_expr(g, items[2], &at, &a) ||
        !lower_expr(g, items[3], &bt, &b)) return false;
    if (!type_is_bool_expr(ct) || !sexpr_equal(at, bt))
      return fail(g->ctx, expr, "invalid select operands");
    const size_t t = g->temp_counter++;
    anl_buf line; anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (select ", t) &&
               write_sexpr(g->ctx, &line, at) &&
               emitf(g->ctx, &line, " %%%zu %%%zu %%%zu))", c, a, b);
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    *out_type = at; *out_temp = t; return true;
  }
  if (atom_is(head, "cast")) {
    if (len != 4 || !is_atom(items[1]))
      return fail(g->ctx, expr, "cast must be (cast MODE TYPE EXPR)");
    const anl_sexpr *to = items[2];
    if (!validate_type_expr(g->ctx, to) || type_contains_fn_expr(to))
      return fail_code(g->ctx, to, ANL_DIAG_TYPE_INVALID, "ANL",
                       "cast cannot convert function values");
    if (type_contains_closure_expr(to))
      return fail_code(g->ctx, to, ANL_DIAG_TYPE_INVALID, "ANL",
                       "cast cannot convert closure values");
    const anl_sexpr *from = NULL; size_t a = 0;
    if (!lower_expr(g, items[3], &from, &a)) return false;
    if (type_contains_fn_expr(from))
      return fail_code(g->ctx, items[3], ANL_DIAG_TYPE_INVALID, "ANL",
                       "cast cannot convert function values");
    if (type_contains_closure_expr(from))
      return fail_code(g->ctx, items[3], ANL_DIAG_TYPE_INVALID, "ANL",
                       "cast cannot convert closure values");
    const char *mode = items[1]->as.atom.data;
    if (!(atom_is(items[1], "wrap") || atom_is(items[1], "bits") ||
          atom_is(items[1], "checked")))
      return fail(g->ctx, items[1], "cast mode must be wrap, bits, or checked");
    const size_t t = g->temp_counter++;
    anl_buf line; anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (cast %.*s ", t,
                    (int)items[1]->as.atom.len, mode) &&
               write_core_type(g->ctx, &line, from) &&
               emit_str(g->ctx, &line, " ") &&
               write_core_type(g->ctx, &line, to) &&
               emitf(g->ctx, &line, " %%%zu))", a);
    if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    if (atom_is(items[1], "checked")) {
      const anl_sexpr *rtype = make_result_type(g, to);
      if (!rtype) return false;
      *out_type = rtype;
    } else *out_type = to;
    *out_temp = t; return true;
  }
  if (atom_is(head, "do")) {
    if (len < 2) return fail(g->ctx, expr, "do requires a final expression");
    const size_t saved_vars = g->var_count;
    if (!push_scope(g, false)) return false;
    bool ok = true;
    for (size_t i = 1; ok && i + 1u < len; ++i) {
      bool term = false;
      ok = lower_stmt(g, items[i], &term);
      if (ok && term) { fail(g->ctx, items[i], "return/break/continue not allowed inside do expression"); ok = false; }
    }
    const anl_sexpr *body_type = NULL;
    size_t body_temp = 0;
    if (ok) ok = lower_expr(g, items[len - 1u], &body_type, &body_temp);
    if (ok && !emit_current_scope_cleanup(g)) ok = false;
    pop_scope(g);
    if (ok) {
      for (size_t i = g->var_count; i > saved_vars; --i) {
        anl_var *v = &g->vars[i - 1u];
        if (v->consumed || v->is_temp || v->is_move_capture) continue;
        if (!emit_var_release(g, v)) { ok = false; break; }
        v->consumed = true;
      }
    }
    if (!ok) { free_gen_blocks(g); return false; }
    g->var_count = saved_vars;
    *out_type = body_type;
    *out_temp = body_temp;
    return true;
  }

  if (atom_is(head, "str.len")) {
    if (len != 2) return fail(g->ctx, expr, "str.len takes one string");
    const anl_sexpr *st = NULL; size_t sv = 0;
    if (!lower_expr(g, items[1], &st, &sv)) return false;
    if (!atom_is(st, "string")) return fail(g->ctx, expr, "str.len requires a string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.len %%%zu))", t, sv)) return false;
    *out_type = make_type_atom("u64");
    *out_temp = t;
    return true;
  }
  if (atom_is(head, "str.eq")) {
    if (len != 3) return fail(g->ctx, expr, "str.eq takes two strings");
    const anl_sexpr *ta = NULL, *tb = NULL; size_t a = 0, b = 0;
    if (!lower_expr(g, items[1], &ta, &a) || !lower_expr(g, items[2], &tb, &b))
      return false;
    if (!atom_is(ta, "string") || !atom_is(tb, "string"))
      return fail(g->ctx, expr, "str.eq requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.eq %%%zu %%%zu))", t, a, b))
      return false;
    *out_type = make_type_atom("bool");
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "str.concat")) {
    if (len != 3) return fail(g->ctx, expr, "str.concat takes two strings");
    const anl_sexpr *ta = NULL, *tb = NULL; size_t a = 0, b = 0;
    if (!lower_expr(g, items[1], &ta, &a) || !lower_expr(g, items[2], &tb, &b))
      return false;
    if (!atom_is(ta, "string") || !atom_is(tb, "string"))
      return fail(g->ctx, expr, "str.concat requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.concat %%%zu %%%zu))", t, a, b))
      return false;
    *out_type = make_type_atom("string");
    *out_temp = t;
    return true;
  }
  if (atom_is(head, "str.slice")) {
    if (len != 4) return fail(g->ctx, expr, "str.slice takes string, start, len");
    const anl_sexpr *st = NULL, *tt = NULL, *lt = NULL;
    size_t s = 0, start = 0, lenv = 0;
    if (!lower_expr(g, items[1], &st, &s) ||
        !lower_expr(g, items[2], &tt, &start) ||
        !lower_expr(g, items[3], &lt, &lenv)) return false;
    if (!atom_is(st, "string") || !atom_is(tt, "u64") || !atom_is(lt, "u64"))
      return fail(g->ctx, expr, "str.slice requires string and u64 bounds");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.slice %%%zu %%%zu %%%zu))", t, s, start, lenv))
      return false;
    *out_type = make_type_atom("string");
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "str.pin")) {
    if (len != 2) return fail(g->ctx, expr, "str.pin takes one string");
    const anl_sexpr *st = NULL; size_t sv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !atom_is(st, "string"))
      return fail(g->ctx, expr, "str.pin requires string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.pin %%%zu))", t, sv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.unpin")) {
    if (len != 2) return fail(g->ctx, expr, "str.unpin takes one handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail(g->ctx, expr, "str.unpin requires i64");
    if (!emit_block_line(g, "(str.unpin %%%zu)", hv)) return false;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", t)) return false;
    *out_type = make_type_atom("unit"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.pinned")) {
    if (len != 2) return fail(g->ctx, expr, "str.pinned takes one handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail(g->ctx, expr, "str.pinned requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.pinned %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.find")) {
    if (len != 4) return fail(g->ctx, expr, "str.find takes string, needle, start");
    const anl_sexpr *st = NULL, *nt = NULL, *it = NULL;
    size_t sv = 0, nv = 0, iv = 0;
    if (!lower_expr(g, items[1], &st, &sv) ||
        !lower_expr(g, items[2], &nt, &nv) ||
        !lower_expr(g, items[3], &it, &iv)) return false;
    if (!atom_is(st, "string") || !atom_is(nt, "string") || !atom_is(it, "u64"))
      return fail(g->ctx, expr, "str.find requires two strings and u64 start");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.find %%%zu %%%zu %%%zu))", t, sv, nv, iv))
      return false;
    *out_type = make_type_atom("u64");
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "str.join")) {
    if (len != 3) return fail(g->ctx, expr, "str.join takes parts and separator");
    const anl_sexpr *pt = NULL, *st = NULL; size_t pv = 0, sv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !lower_expr(g, items[2], &st, &sv))
      return false;
    if (!is_list(pt) || pt->as.list.len != 3 ||
        (!atom_is(pt->as.list.items[0], "slice") &&
         !atom_is(pt->as.list.items[0], "slice-mut")) ||
        !atom_is(pt->as.list.items[2], "string") || !atom_is(st, "string"))
      return fail(g->ctx, expr, "str.join requires string slice and separator");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.join %%%zu %%%zu))", t, pv, sv))
      return false;
    *out_type = make_type_atom("string");
    *out_temp = t;
    return true;
  }
  if (atom_is(head, "str.replace")) {
    if (len != 4) return fail(g->ctx, expr, "str.replace takes string, from, to");
    const anl_sexpr *ta = NULL, *tb = NULL, *tc = NULL;
    size_t a = 0, b = 0, c = 0;
    if (!lower_expr(g, items[1], &ta, &a) ||
        !lower_expr(g, items[2], &tb, &b) ||
        !lower_expr(g, items[3], &tc, &c)) return false;
    if (!atom_is(ta, "string") || !atom_is(tb, "string") || !atom_is(tc, "string"))
      return fail(g->ctx, expr, "str.replace requires three strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.replace %%%zu %%%zu %%%zu))", t, a, b, c))
      return false;
    *out_type = make_type_atom("string");
    *out_temp = t;
    return true;
  }
  if (atom_is(head, "slice.sum_u32")) {
    if (len != 2) return fail(g->ctx, expr, "slice.sum_u32 takes one slice");
    const anl_sexpr *st = NULL; size_t sv = 0;
    if (!lower_expr(g, items[1], &st, &sv)) return false;
    if (!type_is_u32_slice(st, false))
      return fail(g->ctx, expr, "slice.sum_u32 requires slice of u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (slice.sum_u32 %%%zu))", t, sv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "slice.count_u32")) {
    if (len != 3) return fail(g->ctx, expr, "slice.count_u32 takes slice and value");
    const anl_sexpr *st = NULL, *vt = NULL; size_t sv = 0, vv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !lower_expr(g, items[2], &vt, &vv))
      return false;
    if (!type_is_u32_slice(st, false) || !atom_is(vt, "u32"))
      return fail(g->ctx, expr, "slice.count_u32 requires slice of u32 and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (slice.count_u32 %%%zu %%%zu))", t, sv, vv))
      return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "slice.max_u32") || atom_is(head, "slice.min_u32")) {
    const bool is_min = atom_is(head, "slice.min_u32");
    if (len != 3) return fail(g->ctx, expr, "slice min/max takes slice and fallback");
    const anl_sexpr *st = NULL, *vt = NULL; size_t sv = 0, vv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !lower_expr(g, items[2], &vt, &vv))
      return false;
    if (!type_is_u32_slice(st, false) || !atom_is(vt, "u32"))
      return fail(g->ctx, expr, "slice min/max requires slice of u32 and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (slice.%s_u32 %%%zu %%%zu))", t,
                         is_min ? "min" : "max", sv, vv)) return false;
    *out_type = make_type_atom("u32"); *out_temp = t; return true;
  }
  if (atom_is(head, "slice.fill_u32")) {
    if (len != 4) return fail(g->ctx, expr, "slice.fill_u32 takes slice, n and value");
    const anl_sexpr *st = NULL, *nt = NULL, *vt = NULL;
    size_t sv = 0, nv = 0, vv = 0;
    if (!lower_expr(g, items[1], &st, &sv) ||
        !lower_expr(g, items[2], &nt, &nv) ||
        !lower_expr(g, items[3], &vt, &vv)) return false;
    if (!type_is_u32_slice(st, true) || !atom_is(nt, "u64") || !atom_is(vt, "u32"))
      return fail(g->ctx, expr, "slice.fill_u32 requires slice-mut, u64 n, u32 value");
    if (!emit_block_line(g, "(slice.fill_u32 %%%zu %%%zu %%%zu)", sv, nv, vv))
      return false;
    const size_t ut = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", ut)) return false;
    *out_type = make_type_atom("unit"); *out_temp = ut; return true;
  }
  if (atom_is(head, "slice.set_u32")) {
    if (len != 4) return fail(g->ctx, expr, "slice.set_u32 takes slice, idx and value");
    const anl_sexpr *st = NULL, *it = NULL, *vt = NULL;
    size_t sv = 0, iv = 0, vv = 0;
    if (!lower_expr(g, items[1], &st, &sv) ||
        !lower_expr(g, items[2], &it, &iv) ||
        !lower_expr(g, items[3], &vt, &vv)) return false;
    if (!type_is_u32_slice(st, true) || !atom_is(it, "u64") || !atom_is(vt, "u32"))
      return fail(g->ctx, expr, "slice.set_u32 requires slice-mut, u64 idx, u32 value");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (slice.set_u32 %%%zu %%%zu %%%zu))", t, sv, iv, vv))
      return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "slice.copy_u32")) {
    if (len != 4) return fail(g->ctx, expr, "slice.copy_u32 takes dst, src, n");
    const anl_sexpr *dt = NULL, *st = NULL, *nt = NULL;
    size_t dv = 0, sv = 0, nv = 0;
    if (!lower_expr(g, items[1], &dt, &dv) ||
        !lower_expr(g, items[2], &st, &sv) ||
        !lower_expr(g, items[3], &nt, &nv)) return false;
    if (!type_is_u32_slice(dt, true) || !type_is_u32_slice(st, false) ||
        !atom_is(nt, "u64"))
      return fail(g->ctx, expr, "slice.copy_u32 requires dst slice-mut, src slice, u64 n");
    if (!emit_block_line(g, "(slice.copy_u32 %%%zu %%%zu %%%zu)", dv, sv, nv)) return false;
    const size_t ut = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", ut)) return false;
    *out_type = make_type_atom("unit"); *out_temp = ut; return true;
  }
  if (atom_is(head, "slice.swap_u32")) {
    if (len != 4) return fail(g->ctx, expr, "slice.swap_u32 takes slice, i, j");
    const anl_sexpr *st = NULL, *at = NULL, *bt = NULL;
    size_t sv = 0, a = 0, b = 0;
    if (!lower_expr(g, items[1], &st, &sv) ||
        !lower_expr(g, items[2], &at, &a) ||
        !lower_expr(g, items[3], &bt, &b)) return false;
    if (!type_is_u32_slice(st, true) || !atom_is(at, "u64") || !atom_is(bt, "u64"))
      return fail(g->ctx, expr, "slice.swap_u32 requires slice-mut and two u64 indices");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (slice.swap_u32 %%%zu %%%zu %%%zu))", t, sv, a, b))
      return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "slice.reverse_u32") || atom_is(head, "slice.sort_u32")) {
    if (len != 2) return fail(g->ctx, expr, "slice mutation takes one slice");
    const anl_sexpr *st = NULL; size_t sv = 0;
    if (!lower_expr(g, items[1], &st, &sv)) return false;
    if (!type_is_u32_slice(st, true))
      return fail(g->ctx, expr, "slice mutation requires slice-mut of u32");
    if (!emit_block_line(g, "(%s %%%zu)",
                         atom_is(head, "slice.reverse_u32") ? "slice.reverse_u32"
                                                            : "slice.sort_u32", sv))
      return false;
    const size_t ut = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", ut)) return false;
    *out_type = make_type_atom("unit"); *out_temp = ut; return true;
  }
  if (atom_is(head, "str.repeat")) {
    if (len != 3) return fail(g->ctx, expr, "str.repeat takes string and u64");
    const anl_sexpr *st = NULL, *nt = NULL; size_t sv = 0, nv = 0;
    if (!lower_expr(g, items[1], &st, &sv) ||
        !lower_expr(g, items[2], &nt, &nv)) return false;
    if (!atom_is(st, "string") || !atom_is(nt, "u64"))
      return fail(g->ctx, expr, "str.repeat requires string and u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.repeat %%%zu %%%zu))", t, sv, nv))
      return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.trim")) {
    if (len != 2) return fail(g->ctx, expr, "str.trim takes one string");
    const anl_sexpr *st = NULL; size_t sv = 0;
    if (!lower_expr(g, items[1], &st, &sv)) return false;
    if (!atom_is(st, "string")) return fail(g->ctx, expr, "str.trim requires string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.trim %%%zu))", t, sv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.trim_start") || atom_is(head, "str.trim_end") ||
      atom_is(head, "str.to_upper") || atom_is(head, "str.to_lower")) {
    if (len != 2) return fail(g->ctx, expr, "string transform takes one string");
    const anl_sexpr *st = NULL; size_t sv = 0;
    if (!lower_expr(g, items[1], &st, &sv)) return false;
    if (!atom_is(st, "string")) return fail(g->ctx, expr, "string transform requires string");
    const size_t t = g->temp_counter++;
    const char *op = atom_is(head, "str.trim_start") ? "str.trim_start" :
                     atom_is(head, "str.trim_end") ? "str.trim_end" :
                     atom_is(head, "str.to_upper") ? "str.to_upper" : "str.to_lower";
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, sv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.compare")) {
    if (len != 3) return fail(g->ctx, expr, "str.compare takes two strings");
    const anl_sexpr *ta = NULL, *tb = NULL; size_t a = 0, b = 0;
    if (!lower_expr(g, items[1], &ta, &a) || !lower_expr(g, items[2], &tb, &b))
      return false;
    if (!atom_is(ta, "string") || !atom_is(tb, "string"))
      return fail(g->ctx, expr, "str.compare requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.compare %%%zu %%%zu))", t, a, b))
      return false;
    *out_type = make_type_atom("i32"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.rfind")) {
    if (len != 4) return fail(g->ctx, expr, "str.rfind takes string, needle, start");
    const anl_sexpr *ta = NULL, *tb = NULL, *tc = NULL; size_t a = 0, b = 0, c = 0;
    if (!lower_expr(g, items[1], &ta, &a) ||
        !lower_expr(g, items[2], &tb, &b) ||
        !lower_expr(g, items[3], &tc, &c)) return false;
    if (!atom_is(ta, "string") || !atom_is(tb, "string") || !atom_is(tc, "u64"))
      return fail(g->ctx, expr, "str.rfind requires two strings and u64 start");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.rfind %%%zu %%%zu %%%zu))", t, a, b, c))
      return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.byte_at")) {
    if (len != 3) return fail(g->ctx, expr, "str.byte_at takes string and u64");
    const anl_sexpr *st = NULL, *it = NULL; size_t sv = 0, iv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !lower_expr(g, items[2], &it, &iv))
      return false;
    if (!atom_is(st, "string") || !atom_is(it, "u64"))
      return fail(g->ctx, expr, "str.byte_at requires string and u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.byte_at %%%zu %%%zu))", t, sv, iv))
      return false;
    *out_type = make_type_atom("u8"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.parse_digits8")) {
    if (len != 3) return fail(g->ctx, expr, "str.parse_digits8 takes string and u64");
    const anl_sexpr *st = NULL, *pt = NULL; size_t sv = 0, pv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !lower_expr(g, items[2], &pt, &pv) ||
        !atom_is(st, "string") || !atom_is(pt, "u64"))
      return fail(g->ctx, expr, "str.parse_digits8 requires string and u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.parse_digits8 %%%zu %%%zu))", t, sv, pv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.count_digits8_unchecked")) {
    if (len != 3) return fail(g->ctx, expr, "str.count_digits8_unchecked takes string and u64");
    const anl_sexpr *st = NULL, *ot = NULL; size_t sv = 0, ov = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !lower_expr(g, items[2], &ot, &ov) ||
        !atom_is(st, "string") || !atom_is(ot, "u64"))
      return fail(g->ctx, expr, "str.count_digits8_unchecked requires string and u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.count_digits8_unchecked %%%zu %%%zu))", t, sv, ov)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.parse_digits8_unchecked")) {
    if (len != 4) return fail(g->ctx, expr, "str.parse_digits8_unchecked takes string, offset and count u64");
    const anl_sexpr *st = NULL, *ot = NULL, *ct = NULL; size_t sv = 0, ov = 0, cv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &ct, &cv) ||
        !atom_is(st, "string") || !atom_is(ot, "u64") || !atom_is(ct, "u64"))
      return fail(g->ctx, expr, "str.parse_digits8_unchecked requires string, u64 and u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.parse_digits8_unchecked %%%zu %%%zu %%%zu))", t, sv, ov, cv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.find_special_slow")) {
    if (len != 7) return fail(g->ctx, expr, "str.find_special_slow takes string, from u64, c1/c2/lo/hi u32");
    const anl_sexpr *st = NULL, *ft = NULL; size_t sv = 0, fv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !lower_expr(g, items[2], &ft, &fv) ||
        !atom_is(st, "string") || !atom_is(ft, "u64"))
      return fail(g->ctx, expr, "str.find_special_slow requires string and u64 from");
    size_t tv[4];
    for (size_t k = 0; k < 4; ++k) {
      const anl_sexpr *ut = NULL;
      if (!lower_expr(g, items[3 + k], &ut, &tv[k]) || !atom_is(ut, "u32"))
        return fail(g->ctx, expr, "str.find_special_slow requires u32 class bytes");
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.find_special_slow %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, sv, fv, tv[0], tv[1], tv[2], tv[3])) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.scan_quoted")) {
    if (len != 7) return fail(g->ctx, expr, "str.scan_quoted takes string, from u64, quote/escape/lo/hi u32");
    const anl_sexpr *st = NULL, *ft = NULL; size_t sv = 0, fv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !lower_expr(g, items[2], &ft, &fv) ||
        !atom_is(st, "string") || !atom_is(ft, "u64"))
      return fail(g->ctx, expr, "str.scan_quoted requires string and u64 from");
    size_t tv[4];
    for (size_t k = 0; k < 4; ++k) {
      const anl_sexpr *ut = NULL;
      if (!lower_expr(g, items[3 + k], &ut, &tv[k]) || !atom_is(ut, "u32"))
        return fail(g->ctx, expr, "str.scan_quoted requires u32 class bytes");
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.scan_quoted %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, sv, fv, tv[0], tv[1], tv[2], tv[3])) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.find_special")) {
    if (len != 7) return fail(g->ctx, expr, "str.find_special takes string, from u64, c1/c2/lo/hi u32");
    const anl_sexpr *st = NULL, *ft = NULL; size_t sv = 0, fv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !lower_expr(g, items[2], &ft, &fv) ||
        !atom_is(st, "string") || !atom_is(ft, "u64"))
      return fail(g->ctx, expr, "str.find_special requires string and u64 from");
    size_t tv[4];
    for (size_t k = 0; k < 4; ++k) {
      const anl_sexpr *ut = NULL;
      if (!lower_expr(g, items[3 + k], &ut, &tv[k]) || !atom_is(ut, "u32"))
        return fail(g->ctx, expr, "str.find_special requires u32 class bytes");
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.find_special %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, sv, fv, tv[0], tv[1], tv[2], tv[3])) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.load_u32_le") || atom_is(head, "str.load_u64_le")) {
    const bool is64 = atom_is(head, "str.load_u64_le");
    if (len != 3) return fail(g->ctx, expr, is64 ? "str.load_u64_le takes string and u64" : "str.load_u32_le takes string and u64");
    const anl_sexpr *st = NULL, *it = NULL; size_t sv = 0, iv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !lower_expr(g, items[2], &it, &iv))
      return false;
    if (!atom_is(st, "string") || !atom_is(it, "u64"))
      return fail(g->ctx, expr, is64 ? "str.load_u64_le requires string and u64" : "str.load_u32_le requires string and u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, is64 ? "(let %%%zu (str.load_u64_le %%%zu %%%zu))" : "(let %%%zu (str.load_u32_le %%%zu %%%zu))", t, sv, iv))
      return false;
    *out_type = make_type_atom(is64 ? "u64" : "u32"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.load_u32_le_unchecked") ||
      atom_is(head, "str.load_u64_le_unchecked") ||
      atom_is(head, "str.load_u16_le_unchecked")) {
    const bool is64 = atom_is(head, "str.load_u64_le_unchecked");
    const char *op = is64 ? "str.load_u64_le_unchecked"
                          : (atom_is(head, "str.load_u16_le_unchecked")
                                 ? "str.load_u16_le_unchecked"
                                 : "str.load_u32_le_unchecked");
    if (len != 3) return fail(g->ctx, expr, is64
        ? "str.load_u64_le_unchecked takes string and u64"
        : (atom_is(head, "str.load_u16_le_unchecked")
               ? "str.load_u16_le_unchecked takes string and u64"
               : "str.load_u32_le_unchecked takes string and u64"));
    const anl_sexpr *st = NULL, *it = NULL; size_t sv = 0, iv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !lower_expr(g, items[2], &it, &iv))
      return false;
    if (!atom_is(st, "string") || !atom_is(it, "u64"))
      return fail(g->ctx, expr, is64 ? "str.load_u64_le_unchecked requires string and u64"
                                     : "str.load_u32_le_unchecked requires string and u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, sv, iv))
      return false;
    *out_type = make_type_atom(is64 ? "u64" : "u32"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.byte_at_unchecked")) {
    if (len != 3) return fail(g->ctx, expr, "str.byte_at_unchecked takes string and u64");
    const anl_sexpr *st = NULL, *it = NULL; size_t sv = 0, iv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !lower_expr(g, items[2], &it, &iv))
      return false;
    if (!atom_is(st, "string") || !atom_is(it, "u64"))
      return fail(g->ctx, expr, "str.byte_at_unchecked requires string and u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.byte_at_unchecked %%%zu %%%zu))", t, sv, iv))
      return false;
    *out_type = make_type_atom("u32"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.slice_unchecked")) {
    if (len != 4) return fail(g->ctx, expr, "str.slice_unchecked takes string, start and end");
    const anl_sexpr *st = NULL, *bt = NULL, *et = NULL;
    size_t sv = 0, bv = 0, ev = 0;
    if (!lower_expr(g, items[1], &st, &sv) ||
        !lower_expr(g, items[2], &bt, &bv) ||
        !lower_expr(g, items[3], &et, &ev)) return false;
    if (!atom_is(st, "string") || !atom_is(bt, "u64") || !atom_is(et, "u64"))
      return fail(g->ctx, expr, "str.slice_unchecked requires string and u64 bounds");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.slice_unchecked %%%zu %%%zu %%%zu))", t, sv, bv, ev))
      return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "slice.index_of_u32") || atom_is(head, "slice.last_index_of_u32") ||
      atom_is(head, "slice.binary_search_u32")) {
    if (len != 3) return fail(g->ctx, expr, "slice search takes slice and key");
    const anl_sexpr *st = NULL, *kt = NULL; size_t sv = 0, kv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !lower_expr(g, items[2], &kt, &kv))
      return false;
    if (!type_is_u32_slice(st, false) || !atom_is(kt, "u32"))
      return fail(g->ctx, expr, "slice search requires slice of u32 and u32 key");
    const size_t t = g->temp_counter++;
    const char *op = atom_is(head, "slice.index_of_u32") ? "slice.index_of_u32" :
                     atom_is(head, "slice.last_index_of_u32") ? "slice.last_index_of_u32"
                                                               : "slice.binary_search_u32";
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, sv, kv))
      return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.from_u64")) {
    if (len != 2) return fail(g->ctx, expr, "str.from_u64 takes one u64");
    const anl_sexpr *nt = NULL; size_t nv = 0;
    if (!lower_expr(g, items[1], &nt, &nv)) return false;
    if (!atom_is(nt, "u64")) return fail(g->ctx, expr, "str.from_u64 requires u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.from_u64 %%%zu))", t, nv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.from_f64")) {
    if (len != 3) return fail(g->ctx, expr, "str.from_f64 takes f64 and u32 precision");
    const anl_sexpr *ft = NULL, *pt = NULL; size_t fv = 0, pv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &pt, &pv)) return false;
    if (!atom_is(ft, "f64") || !atom_is(pt, "u32")) return fail(g->ctx, expr, "str.from_f64 requires f64 and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.from_f64 %%%zu %%%zu))", t, fv, pv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.from_u64_hex")) {
    if (len != 2) return fail(g->ctx, expr, "str.from_u64_hex takes one u64");
    const anl_sexpr *nt = NULL; size_t nv = 0;
    if (!lower_expr(g, items[1], &nt, &nv)) return false;
    if (!atom_is(nt, "u64")) return fail(g->ctx, expr, "str.from_u64_hex requires u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.from_u64_hex %%%zu))", t, nv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.from_i64")) {
    if (len != 2) return fail(g->ctx, expr, "str.from_i64 takes one i64");
    const anl_sexpr *nt = NULL; size_t nv = 0;
    if (!lower_expr(g, items[1], &nt, &nv)) return false;
    if (!atom_is(nt, "i64")) return fail(g->ctx, expr, "str.from_i64 requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.from_i64 %%%zu))", t, nv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "slice.rotate_left_u32") || atom_is(head, "slice.rotate_right_u32")) {
    if (len != 3) return fail(g->ctx, expr, "slice rotate takes slice and u64");
    const anl_sexpr *st = NULL, *nt = NULL; size_t sv = 0, nv = 0;
    if (!lower_expr(g, items[1], &st, &sv) ||
        !lower_expr(g, items[2], &nt, &nv)) return false;
    if (!type_is_u32_slice(st, true) || !atom_is(nt, "u64"))
      return fail(g->ctx, expr, "slice rotate requires slice-mut of u32 and u64");
    if (!emit_block_line(g, "(%s %%%zu %%%zu)",
                         atom_is(head, "slice.rotate_left_u32")
                           ? "slice.rotate_left_u32" : "slice.rotate_right_u32", sv, nv))
      return false;
    const size_t ut = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", ut)) return false;
    *out_type = make_type_atom("unit"); *out_temp = ut; return true;
  }
  if (atom_is(head, "bytes.new")) {
    if (len != 2) return fail(g->ctx, expr, "bytes.new takes u64 capacity");
    const anl_sexpr *nt = NULL; size_t nv = 0;
    if (!lower_expr(g, items[1], &nt, &nv) || !atom_is(nt, "u64")) return fail(g->ctx, expr, "bytes.new requires u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.new %%%zu))", t, nv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.new_from_raw")) {
    if (len != 3) return fail(g->ctx, expr, "bytes.new_from_raw takes pointer and u64 length");
    const anl_sexpr *pt = NULL, *nt = NULL; size_t pv = 0, nv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !lower_expr(g, items[2], &nt, &nv))
      return false;
    const anl_sexpr *target = NULL;
    if (!type_is_rawptr_expr(pt, NULL, &target) ||
        !atom_is(target, "u8"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "bytes.new_from_raw requires (rawptr u8)");
    if (!atom_is(nt, "u64"))
      return fail(g->ctx, expr, "bytes.new_from_raw requires u64");
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g,
                         wrap_unsafe
                           ? "(let %%%zu (unsafe (bytes.new_from_raw %%%zu %%%zu)))"
                           : "(let %%%zu (bytes.new_from_raw %%%zu %%%zu))",
                         t, pv, nv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.append_raw")) {
    if (len != 4) return fail(g->ctx, expr, "bytes.append_raw takes handle, pointer and u64 length");
    const anl_sexpr *ht = NULL, *pt = NULL, *nt = NULL; size_t hv = 0, pv = 0, nv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &pt, &pv) ||
        !lower_expr(g, items[3], &nt, &nv))
      return false;
    const anl_sexpr *target = NULL;
    if (!atom_is(ht, "i64") || !type_is_rawptr_expr(pt, NULL, &target) ||
        !atom_is(target, "u8") || !atom_is(nt, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "bytes.append_raw requires i64, (rawptr u8), u64");
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g,
                         wrap_unsafe
                           ? "(let %%%zu (unsafe (bytes.append_raw %%%zu %%%zu %%%zu)))"
                           : "(let %%%zu (bytes.append_raw %%%zu %%%zu %%%zu))",
                         t, hv, pv, nv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.copy_to_raw")) {
    if (len != 5) return fail(g->ctx, expr, "bytes.copy_to_raw takes handle, offset, pointer and u64 length");
    const anl_sexpr *ht = NULL, *ot = NULL, *pt = NULL, *nt = NULL;
    size_t hv = 0, ov = 0, pv = 0, nv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &pt, &pv) || !lower_expr(g, items[4], &nt, &nv))
      return false;
    bool pmut = false;
    const anl_sexpr *target = NULL;
    if (!atom_is(ht, "i64") || !atom_is(ot, "u64") ||
        !type_is_rawptr_expr(pt, &pmut, &target) || !pmut ||
        !atom_is(target, "u8") || !atom_is(nt, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "bytes.copy_to_raw requires i64, u64, (rawptr-mut u8), u64");
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g,
                         wrap_unsafe
                           ? "(let %%%zu (unsafe (bytes.copy_to_raw %%%zu %%%zu %%%zu %%%zu)))"
                           : "(let %%%zu (bytes.copy_to_raw %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, ov, pv, nv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.append_u8")) {
    if (len != 3) return fail(g->ctx, expr, "bytes.append_u8 takes handle and u32");
    const anl_sexpr *ht = NULL, *vt = NULL; size_t hv = 0, vv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &vt, &vv)) return false;
    if (!atom_is(ht, "i64") || !atom_is(vt, "u32")) return fail(g->ctx, expr, "bytes.append_u8 requires i64 and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.append_u8 %%%zu %%%zu))", t, hv, vv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.append2_u8")) {
    if (len != 4) return fail(g->ctx, expr, "bytes.append2_u8 takes handle and two u32");
    const anl_sexpr *ht = NULL, *at = NULL, *bt = NULL; size_t hv = 0, av = 0, bv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &at, &av) ||
        !lower_expr(g, items[3], &bt, &bv) || !atom_is(ht, "i64") ||
        !atom_is(at, "u32") || !atom_is(bt, "u32"))
      return fail(g->ctx, expr, "bytes.append2_u8 requires i64, u32, u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.append2_u8 %%%zu %%%zu %%%zu))", t, hv, av, bv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.append_str")) {
    if (len != 3) return fail(g->ctx, expr, "bytes.append_str takes handle and string");
    const anl_sexpr *ht = NULL, *st = NULL; size_t hv = 0, sv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &st, &sv) ||
        !atom_is(ht, "i64") || !atom_is(st, "string"))
      return fail(g->ctx, expr, "bytes.append_str requires i64 and string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.append_str %%%zu %%%zu))", t, hv, sv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.append_range")) {
    if (len != 5) return fail(g->ctx, expr, "bytes.append_range takes handle, string, start, end");
    const anl_sexpr *ht = NULL, *st = NULL, *at = NULL, *et = NULL;
    size_t hv = 0, sv = 0, av = 0, ev = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &st, &sv) ||
        !lower_expr(g, items[3], &at, &av) || !lower_expr(g, items[4], &et, &ev) ||
        !atom_is(ht, "i64") || !atom_is(st, "string") ||
        !atom_is(at, "u64") || !atom_is(et, "u64"))
      return fail(g->ctx, expr, "bytes.append_range requires i64, string, u64, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.append_range %%%zu %%%zu %%%zu %%%zu))", t, hv, sv, av, ev)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.append_range_u8") || atom_is(head, "bytes.append_range2_u8")) {
    const bool two = atom_is(head, "bytes.append_range2_u8");
    size_t arity = two ? 7u : 6u;
    if (len != arity) return fail(g->ctx, expr, "bytes range u8 append arity");
    const anl_sexpr *ht = NULL, *st = NULL; size_t hv = 0, sv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &st, &sv) ||
        !atom_is(ht, "i64") || !atom_is(st, "string"))
      return fail(g->ctx, expr, "bytes range u8 append requires i64 and string");
    size_t a1 = 0, a2 = 0, a3 = 0, a4 = 0;
    const anl_sexpr *t1 = NULL, *t2 = NULL, *t3 = NULL, *t4 = NULL;
    if (!lower_expr(g, items[3], &t1, &a1) || !lower_expr(g, items[4], &t2, &a2) ||
        !lower_expr(g, items[5], &t3, &a3) ||
        !atom_is(t1, "u64") || !atom_is(t2, "u64") || !atom_is(t3, "u32"))
      return fail(g->ctx, expr, "bytes range u8 append requires u64, u64, u32");
    const size_t t = g->temp_counter++;
    if (two) {
      if (!lower_expr(g, items[6], &t4, &a4) || !atom_is(t4, "u32"))
        return fail(g->ctx, expr, "bytes.append_range2_u8 requires second u32");
      if (!emit_block_line(g, "(let %%%zu (bytes.append_range2_u8 %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu))",
                           t, hv, sv, a1, a2, a3, a4)) return false;
    } else {
      if (!emit_block_line(g, "(let %%%zu (bytes.append_range_u8 %%%zu %%%zu %%%zu %%%zu %%%zu))",
                           t, hv, sv, a1, a2, a3)) return false;
    }
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.len")) {
    if (len != 2) return fail(g->ctx, expr, "bytes.len takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "bytes.len requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.len %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.is_live")) {
    if (len != 2) return fail(g->ctx, expr, "bytes.is_live takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "bytes.is_live requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.is_live %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.to_string")) {
    if (len != 2) return fail(g->ctx, expr, "bytes.to_string takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "bytes.to_string requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.to_string %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.take_string")) {
    if (len != 2) return fail(g->ctx, expr, "bytes.take_string takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "bytes.take_string requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.take_string %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.free")) {
    if (len != 2) return fail(g->ctx, expr, "bytes.free takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "bytes.free requires i64");
    if (!emit_block_line(g, "(bytes.free %%%zu)", hv)) return false;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", t)) return false;
    *out_type = make_type_atom("unit"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.get_u8")) {
    if (len != 4) return fail(g->ctx, expr, "bytes.get_u8 takes handle, index, fallback");
    const anl_sexpr *ht = NULL, *it = NULL, *ft = NULL;
    size_t hv = 0, iv = 0, fv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &it, &iv) ||
        !lower_expr(g, items[3], &ft, &fv) ||
        !atom_is(ht, "i64") || !atom_is(it, "u64") || !atom_is(ft, "u32"))
      return fail(g->ctx, expr, "bytes.get_u8 requires i64, u64, u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.get_u8 %%%zu %%%zu %%%zu))", t, hv, iv, fv)) return false;
    *out_type = make_type_atom("u32"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.set_u8")) {
    if (len != 4) return fail(g->ctx, expr, "bytes.set_u8 takes handle, index, value");
    const anl_sexpr *ht = NULL, *it = NULL, *vt = NULL;
    size_t hv = 0, iv = 0, vv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &it, &iv) ||
        !lower_expr(g, items[3], &vt, &vv) ||
        !atom_is(ht, "i64") || !atom_is(it, "u64") || !atom_is(vt, "u32"))
      return fail(g->ctx, expr, "bytes.set_u8 requires i64, u64, u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.set_u8 %%%zu %%%zu %%%zu))", t, hv, iv, vv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.copy_within")) {
    if (len != 5) return fail(g->ctx, expr, "bytes.copy_within takes handle, dst, src, n");
    const anl_sexpr *ht = NULL, *dt = NULL, *st = NULL, *nt = NULL;
    size_t hv = 0, dv = 0, sv = 0, nv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &dt, &dv) ||
        !lower_expr(g, items[3], &st, &sv) || !lower_expr(g, items[4], &nt, &nv) ||
        !atom_is(ht, "i64") || !atom_is(dt, "u64") || !atom_is(st, "u64") ||
        !atom_is(nt, "u64"))
      return fail(g->ctx, expr, "bytes.copy_within requires i64, u64, u64, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.copy_within %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, dv, sv, nv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.copy_within_unchecked")) {
    if (len != 5) return fail(g->ctx, expr, "bytes.copy_within_unchecked takes handle, dst, src, n");
    const anl_sexpr *ht = NULL, *dt = NULL, *st = NULL, *nt = NULL;
    size_t hv = 0, dv = 0, sv = 0, nv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &dt, &dv) ||
        !lower_expr(g, items[3], &st, &sv) || !lower_expr(g, items[4], &nt, &nv) ||
        !atom_is(ht, "i64") || !atom_is(dt, "u64") || !atom_is(st, "u64") ||
        !atom_is(nt, "u64"))
      return fail(g->ctx, expr, "bytes.copy_within_unchecked requires i64, u64, u64, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.copy_within_unchecked %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, dv, sv, nv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.copy_from_str_unchecked")) {
    if (len != 6) return fail(g->ctx, expr, "bytes.copy_from_str_unchecked takes handle, dst, string, start, len");
    const anl_sexpr *ht = NULL, *dt = NULL, *st = NULL, *at = NULL, *lt = NULL;
    size_t hv = 0, dv = 0, sv = 0, av = 0, lv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &dt, &dv) ||
        !lower_expr(g, items[3], &st, &sv) || !lower_expr(g, items[4], &at, &av) ||
        !lower_expr(g, items[5], &lt, &lv) ||
        !atom_is(ht, "i64") || !atom_is(dt, "u64") || !atom_is(st, "string") ||
        !atom_is(at, "u64") || !atom_is(lt, "u64"))
      return fail(g->ctx, expr, "bytes.copy_from_str_unchecked requires i64, u64, string, u64, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.copy_from_str_unchecked %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, dv, sv, av, lv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.xor_pattern") || atom_is(head, "bytes.xor_pattern_unchecked")) {
    const bool unchecked = atom_is(head, "bytes.xor_pattern_unchecked");
    if (len != 5) return fail(g->ctx, expr, unchecked
                                                  ? "bytes.xor_pattern_unchecked takes handle, off, len, pattern"
                                                  : "bytes.xor_pattern takes handle, off, len, pattern");
    const anl_sexpr *ht = NULL, *ot = NULL, *lt = NULL, *pt = NULL;
    size_t hv = 0, ov = 0, lv = 0, pv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &lt, &lv) || !lower_expr(g, items[4], &pt, &pv) ||
        !atom_is(ht, "i64") || !atom_is(ot, "u64") || !atom_is(lt, "u64") ||
        !atom_is(pt, "string"))
      return fail(g->ctx, expr, unchecked ? "bytes.xor_pattern_unchecked requires i64, u64, u64, string"
                                          : "bytes.xor_pattern requires i64, u64, u64, string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, unchecked
                                ? "(let %%%zu (bytes.xor_pattern_unchecked %%%zu %%%zu %%%zu %%%zu))"
                                : "(let %%%zu (bytes.xor_pattern %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, ov, lv, pv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.copy_from_str")) {
    if (len != 6) return fail(g->ctx, expr, "bytes.copy_from_str takes handle, dst, string, start, end");
    const anl_sexpr *ht = NULL, *dt = NULL, *st = NULL, *at = NULL, *et = NULL;
    size_t hv = 0, dv = 0, sv = 0, av = 0, evv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &dt, &dv) ||
        !lower_expr(g, items[3], &st, &sv) || !lower_expr(g, items[4], &at, &av) ||
        !lower_expr(g, items[5], &et, &evv) ||
        !atom_is(ht, "i64") || !atom_is(dt, "u64") || !atom_is(st, "string") ||
        !atom_is(at, "u64") || !atom_is(et, "u64"))
      return fail(g->ctx, expr, "bytes.copy_from_str requires i64, u64, string, u64, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.copy_from_str %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, dv, sv, av, evv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.load_u64_le")) {
    if (len != 4) return fail(g->ctx, expr, "bytes.load_u64_le takes handle, off, default");
    const anl_sexpr *ht = NULL, *ot = NULL, *dt = NULL;
    size_t hv = 0, ov = 0, dv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &dt, &dv) ||
        !atom_is(ht, "i64") || !atom_is(ot, "u64") || !atom_is(dt, "u64"))
      return fail(g->ctx, expr, "bytes.load_u64_le requires i64, u64, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.load_u64_le %%%zu %%%zu %%%zu))", t, hv, ov, dv))
      return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.store_u64_le")) {
    if (len != 4) return fail(g->ctx, expr, "bytes.store_u64_le takes handle, off, value");
    const anl_sexpr *ht = NULL, *ot = NULL, *vt = NULL;
    size_t hv = 0, ov = 0, vv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &vt, &vv) ||
        !atom_is(ht, "i64") || !atom_is(ot, "u64") || !atom_is(vt, "u64"))
      return fail(g->ctx, expr, "bytes.store_u64_le requires i64, u64, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.store_u64_le %%%zu %%%zu %%%zu))", t, hv, ov, vv))
      return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.load_u64_le_unchecked")) {
    if (len != 3) return fail(g->ctx, expr, "bytes.load_u64_le_unchecked takes handle and off");
    const anl_sexpr *ht = NULL, *ot = NULL;
    size_t hv = 0, ov = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ot, &ov) ||
        !atom_is(ht, "i64") || !atom_is(ot, "u64"))
      return fail(g->ctx, expr, "bytes.load_u64_le_unchecked requires i64 and u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.load_u64_le_unchecked %%%zu %%%zu))", t, hv, ov))
      return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.store_u64_le_unchecked")) {
    if (len != 4) return fail(g->ctx, expr, "bytes.store_u64_le_unchecked takes handle, off and value");
    const anl_sexpr *ht = NULL, *ot = NULL, *vt = NULL;
    size_t hv = 0, ov = 0, vv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &vt, &vv) ||
        !atom_is(ht, "i64") || !atom_is(ot, "u64") || !atom_is(vt, "u64"))
      return fail(g->ctx, expr, "bytes.store_u64_le_unchecked requires i64, u64, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.store_u64_le_unchecked %%%zu %%%zu %%%zu))", t, hv, ov, vv))
      return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.load_u32_le")) {
    if (len != 4) return fail(g->ctx, expr, "bytes.load_u32_le takes handle, off, default");
    const anl_sexpr *ht = NULL, *ot = NULL, *dt = NULL;
    size_t hv = 0, ov = 0, dv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &dt, &dv) ||
        !atom_is(ht, "i64") || !atom_is(ot, "u64") || !atom_is(dt, "u64"))
      return fail(g->ctx, expr, "bytes.load_u32_le requires i64, u64, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.load_u32_le %%%zu %%%zu %%%zu))", t, hv, ov, dv))
      return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.store_u32_le")) {
    if (len != 4) return fail(g->ctx, expr, "bytes.store_u32_le takes handle, off, value");
    const anl_sexpr *ht = NULL, *ot = NULL, *vt = NULL;
    size_t hv = 0, ov = 0, vv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &vt, &vv) ||
        !atom_is(ht, "i64") || !atom_is(ot, "u64") || !atom_is(vt, "u32"))
      return fail(g->ctx, expr, "bytes.store_u32_le requires i64, u64, u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.store_u32_le %%%zu %%%zu %%%zu))", t, hv, ov, vv))
      return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.slice_to_string") || atom_is(head, "bytes.as_string")) {
    const bool is_view = atom_is(head, "bytes.as_string");
    const char *op = is_view ? "bytes.as_string" : "bytes.slice_to_string";
    if (len != 4) return fail(g->ctx, expr, is_view
                                        ? "bytes.as_string takes handle, start, len"
                                        : "bytes.slice_to_string takes handle, start, len");
    const anl_sexpr *ht = NULL, *st = NULL, *lt = NULL;
    size_t hv = 0, sv = 0, lv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &st, &sv) ||
        !lower_expr(g, items[3], &lt, &lv) ||
        !atom_is(ht, "i64") || !atom_is(st, "u64") || !atom_is(lt, "u64"))
      return fail(g->ctx, expr, is_view ? "bytes.as_string requires i64, u64, u64"
                                        : "bytes.slice_to_string requires i64, u64, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu))", t, op, hv, sv, lv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.slice_to_string_unchecked")) {
    if (len != 4) return fail(g->ctx, expr, "bytes.slice_to_string_unchecked takes handle, off and len");
    const anl_sexpr *ht = NULL, *ot = NULL, *lt = NULL;
    size_t hv = 0, ov = 0, lv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &lt, &lv) ||
        !atom_is(ht, "i64") || !atom_is(ot, "u64") || !atom_is(lt, "u64"))
      return fail(g->ctx, expr, "bytes.slice_to_string_unchecked requires i64, u64, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.slice_to_string_unchecked %%%zu %%%zu %%%zu))", t, hv, ov, lv))
      return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.truncate") || atom_is(head, "bytes.reserve") ||
      atom_is(head, "bytes.set_len")) {
    const bool is_trunc = atom_is(head, "bytes.truncate");
    const bool is_reserve = atom_is(head, "bytes.reserve");
    const char *op = is_trunc ? "bytes.truncate" : (is_reserve ? "bytes.reserve" : "bytes.set_len");
    if (len != 3) return fail(g->ctx, expr, is_trunc ? "bytes.truncate takes handle and newlen"
                                                     : (is_reserve ? "bytes.reserve takes handle and cap"
                                                                   : "bytes.set_len takes handle and newlen"));
    const anl_sexpr *ht = NULL, *nt = NULL;
    size_t hv = 0, nv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &nt, &nv) ||
        !atom_is(ht, "i64") || !atom_is(nt, "u64"))
      return fail(g->ctx, expr, is_trunc ? "bytes.truncate requires i64 and u64"
                                         : (is_reserve ? "bytes.reserve requires i64 and u64"
                                                       : "bytes.set_len requires i64 and u64"));
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, hv, nv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.capacity")) {
    if (len != 2) return fail(g->ctx, expr, "bytes.capacity takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail(g->ctx, expr, "bytes.capacity requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.capacity %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.data_addr")) {
    if (len != 2) return fail(g->ctx, expr, "bytes.data_addr takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail(g->ctx, expr, "bytes.data_addr requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.data_addr %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "bytes.zeroize")) {
    if (len != 2) return fail(g->ctx, expr, "bytes.zeroize takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail(g->ctx, expr, "bytes.zeroize requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (bytes.zeroize %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.new_u32")) {
    if (len != 2) return fail(g->ctx, expr, "vec.new_u32 takes u64 capacity");
    const anl_sexpr *nt = NULL; size_t nv = 0;
    if (!lower_expr(g, items[1], &nt, &nv) || !atom_is(nt, "u64")) return fail(g->ctx, expr, "vec.new_u32 requires u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.new_u32 %%%zu))", t, nv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.push_u32")) {
    if (len != 3) return fail(g->ctx, expr, "vec.push_u32 takes handle and u32");
    const anl_sexpr *ht = NULL, *vt = NULL; size_t hv = 0, vv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &vt, &vv)) return false;
    if (!atom_is(ht, "i64") || !atom_is(vt, "u32")) return fail(g->ctx, expr, "vec.push_u32 requires i64 and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.push_u32 %%%zu %%%zu))", t, hv, vv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.len_u32")) {
    if (len != 2) return fail(g->ctx, expr, "vec.len_u32 takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "vec.len_u32 requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.len_u32 %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.data_addr_u32")) {
    if (len != 2) return fail(g->ctx, expr, "vec.data_addr_u32 takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail(g->ctx, expr, "vec.data_addr_u32 requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.data_addr_u32 %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.get_u32")) {
    if (len != 4) return fail(g->ctx, expr, "vec.get_u32 takes handle, u64, u32");
    const anl_sexpr *ht = NULL, *it = NULL, *ft = NULL; size_t hv = 0, iv = 0, fv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &it, &iv) || !lower_expr(g, items[3], &ft, &fv)) return false;
    if (!atom_is(ht, "i64") || !atom_is(it, "u64") || !atom_is(ft, "u32")) return fail(g->ctx, expr, "vec.get_u32 types mismatch");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.get_u32 %%%zu %%%zu %%%zu))", t, hv, iv, fv)) return false;
    *out_type = make_type_atom("u32"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.get_u32_unchecked")) {
    if (len != 3) return fail(g->ctx, expr, "vec.get_u32_unchecked takes handle and u64");
    const anl_sexpr *ht = NULL, *it = NULL; size_t hv = 0, iv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &it, &iv)) return false;
    if (!atom_is(ht, "i64") || !atom_is(it, "u64"))
      return fail(g->ctx, expr, "vec.get_u32_unchecked requires i64 and u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.get_u32_unchecked %%%zu %%%zu))", t, hv, iv)) return false;
    *out_type = make_type_atom("u32"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.set_u32")) {
    if (len != 4) return fail(g->ctx, expr, "vec.set_u32 takes handle, u64, u32");
    const anl_sexpr *ht = NULL, *it = NULL, *vt = NULL; size_t hv = 0, iv = 0, vv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &it, &iv) || !lower_expr(g, items[3], &vt, &vv)) return false;
    if (!atom_is(ht, "i64") || !atom_is(it, "u64") || !atom_is(vt, "u32")) return fail(g->ctx, expr, "vec.set_u32 types mismatch");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.set_u32 %%%zu %%%zu %%%zu))", t, hv, iv, vv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.set_u32_unchecked")) {
    if (len != 4) return fail(g->ctx, expr, "vec.set_u32_unchecked takes handle, u64 and u32");
    const anl_sexpr *ht = NULL, *it = NULL, *vt = NULL; size_t hv = 0, iv = 0, vv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &it, &iv) ||
        !lower_expr(g, items[3], &vt, &vv)) return false;
    if (!atom_is(ht, "i64") || !atom_is(it, "u64") || !atom_is(vt, "u32"))
      return fail(g->ctx, expr, "vec.set_u32_unchecked requires i64, u64, u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.set_u32_unchecked %%%zu %%%zu %%%zu))", t, hv, iv, vv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.pop_u32")) {
    if (len != 2) return fail(g->ctx, expr, "vec.pop_u32 takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "vec.pop_u32 requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.pop_u32 %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("u32"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.clear_u32")) {
    if (len != 2) return fail(g->ctx, expr, "vec.clear_u32 takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "vec.clear_u32 requires i64");
    if (!emit_block_line(g, "(vec.clear_u32 %%%zu)", hv)) return false;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", t)) return false;
    *out_type = make_type_atom("unit"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.reserve_u32")) {
    if (len != 3) return fail(g->ctx, expr, "vec.reserve_u32 takes handle and capacity");
    const anl_sexpr *ht = NULL, *ct = NULL; size_t hv = 0, cv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ct, &cv)) return false;
    if (!atom_is(ht, "i64") || !atom_is(ct, "u64")) return fail(g->ctx, expr, "vec.reserve_u32 requires i64 and u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.reserve_u32 %%%zu %%%zu))", t, hv, cv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.swap_u32")) {
    if (len != 3) return fail(g->ctx, expr, "vec.swap_u32 takes two handles");
    const anl_sexpr *at=NULL,*bt=NULL; size_t av=0,bv=0;
    if (!lower_expr(g,items[1],&at,&av) || !lower_expr(g,items[2],&bt,&bv) ||
        !atom_is(at,"i64") || !atom_is(bt,"i64")) return fail(g->ctx, expr, "vec.swap_u32 requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.swap_u32 %%%zu %%%zu))", t, av, bv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.capacity_u32")) {
    if (len != 2) return fail(g->ctx, expr, "vec.capacity_u32 takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "vec.capacity_u32 requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.capacity_u32 %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.shrink_u32")) {
    if (len != 2) return fail(g->ctx, expr, "vec.shrink_u32 takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "vec.shrink_u32 requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.shrink_u32 %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.to_string_u32")) {
    if (len != 2) return fail(g->ctx, expr, "vec.to_string_u32 takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "vec.to_string_u32 requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.to_string_u32 %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.append_str_u32")) {
    if (len != 3) return fail(g->ctx, expr, "vec.append_str_u32 takes handle and string");
    const anl_sexpr *ht = NULL, *st = NULL; size_t hv = 0, sv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &st, &sv) ||
        !atom_is(ht, "i64") || !atom_is(st, "string"))
      return fail(g->ctx, expr, "vec.append_str_u32 requires i64 and string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.append_str_u32 %%%zu %%%zu))", t, hv, sv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.slice_to_string_u32")) {
    if (len != 4) return fail(g->ctx, expr, "vec.slice_to_string_u32 takes handle, start, len");
    const anl_sexpr *ht = NULL, *st = NULL, *lt = NULL; size_t hv = 0, sv = 0, lv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &st, &sv) ||
        !lower_expr(g, items[3], &lt, &lv) ||
        !atom_is(ht, "i64") || !atom_is(st, "u64") || !atom_is(lt, "u64"))
      return fail(g->ctx, expr, "vec.slice_to_string_u32 requires i64, u64, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.slice_to_string_u32 %%%zu %%%zu %%%zu))", t, hv, sv, lv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.append_u32_2")) {
    if (len != 4) return fail(g->ctx, expr, "vec.append_u32_2 takes handle and two u32");
    const anl_sexpr *ht = NULL, *at = NULL, *bt = NULL; size_t hv = 0, av = 0, bv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &at, &av) ||
        !lower_expr(g, items[3], &bt, &bv) || !atom_is(ht, "i64") ||
        !atom_is(at, "u32") || !atom_is(bt, "u32"))
      return fail(g->ctx, expr, "vec.append_u32_2 requires i64, u32, u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.append_u32_2 %%%zu %%%zu %%%zu))", t, hv, av, bv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.pop_u32_2")) {
    if (len != 2) return fail(g->ctx, expr, "vec.pop_u32_2 takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail(g->ctx, expr, "vec.pop_u32_2 requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.pop_u32_2 %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.set_u32_3")) {
    if (len != 6) return fail(g->ctx, expr, "vec.set_u32_3 takes handle, index, three u32");
    const anl_sexpr *ht = NULL, *it = NULL, *at = NULL, *bt = NULL, *ct = NULL;
    size_t hv = 0, iv = 0, av = 0, bv = 0, cv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &it, &iv) ||
        !lower_expr(g, items[3], &at, &av) || !lower_expr(g, items[4], &bt, &bv) ||
        !lower_expr(g, items[5], &ct, &cv) || !atom_is(ht, "i64") || !atom_is(it, "u64") ||
        !atom_is(at, "u32") || !atom_is(bt, "u32") || !atom_is(ct, "u32"))
      return fail(g->ctx, expr, "vec.set_u32_3 requires i64, u64, u32, u32, u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.set_u32_3 %%%zu %%%zu %%%zu %%%zu %%%zu))", t, hv, iv, av, bv, cv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.append_u32_5")) {
    if (len != 7) return fail(g->ctx, expr, "vec.append_u32_5 takes handle and five u32");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail(g->ctx, expr, "vec.append_u32_5 requires i64 handle");
    size_t vs[5];
    for (size_t k = 0; k < 5; ++k) {
      const anl_sexpr *vt = NULL;
      if (!lower_expr(g, items[2 + k], &vt, &vs[k]) || !atom_is(vt, "u32"))
        return fail(g->ctx, expr, "vec.append_u32_5 requires u32 values");
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.append_u32_5 %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, vs[0], vs[1], vs[2], vs[3], vs[4])) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.set_u32_2")) {
    if (len != 5) return fail(g->ctx, expr, "vec.set_u32_2 takes handle, index, two u32");
    const anl_sexpr *ht = NULL, *it = NULL, *at = NULL, *bt = NULL;
    size_t hv = 0, iv = 0, av = 0, bv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &it, &iv) ||
        !lower_expr(g, items[3], &at, &av) || !lower_expr(g, items[4], &bt, &bv) ||
        !atom_is(ht, "i64") || !atom_is(it, "u64") ||
        !atom_is(at, "u32") || !atom_is(bt, "u32"))
      return fail(g->ctx, expr, "vec.set_u32_2 requires i64, u64, u32, u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.set_u32_2 %%%zu %%%zu %%%zu %%%zu))", t, hv, iv, av, bv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.replace_u32_2")) {
    if (len != 5) return fail(g->ctx, expr, "vec.replace_u32_2 takes handle, index, two u32");
    const anl_sexpr *ht = NULL, *it = NULL, *at = NULL, *bt = NULL;
    size_t hv = 0, iv = 0, av = 0, bv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &it, &iv) ||
        !lower_expr(g, items[3], &at, &av) || !lower_expr(g, items[4], &bt, &bv) ||
        !atom_is(ht, "i64") || !atom_is(it, "u64") ||
        !atom_is(at, "u32") || !atom_is(bt, "u32"))
      return fail(g->ctx, expr, "vec.replace_u32_2 requires i64, u64, u32, u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.replace_u32_2 %%%zu %%%zu %%%zu %%%zu))", t, hv, iv, av, bv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.write_u32_5")) {
    if (len != 8) return fail(g->ctx, expr, "vec.write_u32_5 takes handle, index and five u32");
    const anl_sexpr *ht = NULL, *it = NULL; size_t hv = 0, iv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &it, &iv) ||
        !atom_is(ht, "i64") || !atom_is(it, "u64"))
      return fail(g->ctx, expr, "vec.write_u32_5 requires i64 and u64");
    size_t vs[5];
    for (size_t k = 0; k < 5; ++k) {
      const anl_sexpr *vt = NULL;
      if (!lower_expr(g, items[3 + k], &vt, &vs[k]) || !atom_is(vt, "u32"))
        return fail(g->ctx, expr, "vec.write_u32_5 requires u32 values");
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.write_u32_5 %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, iv, vs[0], vs[1], vs[2], vs[3], vs[4])) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.exchange_u32_2")) {
    if (len != 5) return fail(g->ctx, expr, "vec.exchange_u32_2 takes handle, index, two u32");
    const anl_sexpr *ht = NULL, *it = NULL, *at = NULL, *bt = NULL;
    size_t hv = 0, iv = 0, av = 0, bv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &it, &iv) ||
        !lower_expr(g, items[3], &at, &av) || !lower_expr(g, items[4], &bt, &bv) ||
        !atom_is(ht, "i64") || !atom_is(it, "u64") ||
        !atom_is(at, "u32") || !atom_is(bt, "u32"))
      return fail(g->ctx, expr, "vec.exchange_u32_2 requires i64, u64, u32, u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.exchange_u32_2 %%%zu %%%zu %%%zu %%%zu))", t, hv, iv, av, bv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.set_len_u32")) {
    if (len != 3) return fail(g->ctx, expr, "vec.set_len_u32 takes handle and u64");
    const anl_sexpr *ht = NULL, *lt = NULL; size_t hv = 0, lv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &lt, &lv) ||
        !atom_is(ht, "i64") || !atom_is(lt, "u64"))
      return fail(g->ctx, expr, "vec.set_len_u32 requires i64 and u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.set_len_u32 %%%zu %%%zu))", t, hv, lv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.append_u32_4")) {
    if (len != 6) return fail(g->ctx, expr, "vec.append_u32_4 takes handle and four u32");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail(g->ctx, expr, "vec.append_u32_4 requires i64 handle");
    size_t vs[4];
    for (size_t k = 0; k < 4; ++k) {
      const anl_sexpr *vt = NULL;
      if (!lower_expr(g, items[2 + k], &vt, &vs[k]) || !atom_is(vt, "u32"))
        return fail(g->ctx, expr, "vec.append_u32_4 requires u32 values");
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.append_u32_4 %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, vs[0], vs[1], vs[2], vs[3])) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.append_u32_unchecked")) {
    if (len != 3) return fail(g->ctx, expr, "vec.append_u32_unchecked takes handle and u32");
    const anl_sexpr *ht = NULL, *vt = NULL; size_t hv = 0, vv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &vt, &vv)) return false;
    if (!atom_is(ht, "i64") || !atom_is(vt, "u32"))
      return fail(g->ctx, expr, "vec.append_u32_unchecked requires i64 and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.append_u32_unchecked %%%zu %%%zu))", t, hv, vv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.append_u32_4_unchecked")) {
    if (len != 6) return fail(g->ctx, expr, "vec.append_u32_4_unchecked takes handle and four u32");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail(g->ctx, expr, "vec.append_u32_4_unchecked requires i64 handle");
    size_t vs[4];
    for (size_t k = 0; k < 4; ++k) {
      const anl_sexpr *vt = NULL;
      if (!lower_expr(g, items[2 + k], &vt, &vs[k]) || !atom_is(vt, "u32"))
        return fail(g->ctx, expr, "vec.append_u32_4_unchecked requires u32 values");
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.append_u32_4_unchecked %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, vs[0], vs[1], vs[2], vs[3])) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.append_u32_5_unchecked")) {
    if (len != 7) return fail(g->ctx, expr, "vec.append_u32_5_unchecked takes handle and five u32");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail(g->ctx, expr, "vec.append_u32_5_unchecked requires i64 handle");
    size_t vs[5];
    for (size_t k = 0; k < 5; ++k) {
      const anl_sexpr *vt = NULL;
      if (!lower_expr(g, items[2 + k], &vt, &vs[k]) || !atom_is(vt, "u32"))
        return fail(g->ctx, expr, "vec.append_u32_5_unchecked requires u32 values");
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.append_u32_5_unchecked %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, vs[0], vs[1], vs[2], vs[3], vs[4])) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.append_u32_6")) {
    if (len != 8) return fail(g->ctx, expr, "vec.append_u32_6 takes handle and six u32");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail(g->ctx, expr, "vec.append_u32_6 requires i64 handle");
    size_t vs[6];
    for (size_t k = 0; k < 6; ++k) {
      const anl_sexpr *vt = NULL;
      if (!lower_expr(g, items[2 + k], &vt, &vs[k]) || !atom_is(vt, "u32"))
        return fail(g->ctx, expr, "vec.append_u32_6 requires u32 values");
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.append_u32_6 %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, vs[0], vs[1], vs[2], vs[3], vs[4], vs[5])) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.free_u32")) {
    if (len != 2) return fail(g->ctx, expr, "vec.free_u32 takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "vec.free_u32 requires i64");
    if (!emit_block_line(g, "(vec.free_u32 %%%zu)", hv)) return false;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", t)) return false;
    *out_type = make_type_atom("unit"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.copy_within_u32")) {
    if (len != 5) return fail(g->ctx, expr, "vec.copy_within_u32 takes handle, dst, src, n");
    const anl_sexpr *ht=NULL,*dt=NULL,*st=NULL,*nt=NULL; size_t hv=0,dv=0,sv=0,nv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&dt,&dv) ||
        !lower_expr(g,items[3],&st,&sv) || !lower_expr(g,items[4],&nt,&nv)) return false;
    if (!atom_is(ht,"i64") || !atom_is(dt,"u64") || !atom_is(st,"u64") || !atom_is(nt,"u64"))
      return fail(g->ctx, expr, "vec.copy_within_u32 requires i64, u64, u64, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.copy_within_u32 %%%zu %%%zu %%%zu %%%zu))", t, hv, dv, sv, nv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "vec.fill_u32")) {
    if (len != 5) return fail(g->ctx, expr, "vec.fill_u32 takes handle, dst, value, n");
    const anl_sexpr *ht=NULL,*dt=NULL,*vt=NULL,*nt=NULL; size_t hv=0,dv=0,vv=0,nv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&dt,&dv) ||
        !lower_expr(g,items[3],&vt,&vv) || !lower_expr(g,items[4],&nt,&nv)) return false;
    if (!atom_is(ht,"i64") || !atom_is(dt,"u64") || !atom_is(vt,"u32") || !atom_is(nt,"u64"))
      return fail(g->ctx, expr, "vec.fill_u32 requires i64, u64, u32, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (vec.fill_u32 %%%zu %%%zu %%%zu %%%zu))", t, hv, dv, vv, nv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "process.run")) {
    if (len != 2) return fail(g->ctx, expr, "process.run takes string command");
    const anl_sexpr *ct = NULL; size_t cv = 0;
    if (!lower_expr(g, items[1], &ct, &cv) || !atom_is(ct, "string")) return fail(g->ctx, expr, "process.run requires string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (process.run %%%zu))", t, cv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "process.pid")) {
    if (len != 1) return fail(g->ctx, expr, "process.pid takes no operands");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (process.pid))", t)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "process.cwd")) {
    if (len != 1) return fail(g->ctx, expr, "process.cwd takes no operands");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (process.cwd))", t)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "process.chdir")) {
    if (len != 2) return fail(g->ctx, expr, "process.chdir takes path string");
    const anl_sexpr *pt = NULL; size_t pv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !atom_is(pt, "string")) return fail(g->ctx, expr, "process.chdir requires string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (process.chdir %%%zu))", t, pv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "process.spawn_argv")) {
    if (len != 5) return fail(g->ctx, expr, "process.spawn_argv takes argv blob, input, max_output, timeout_ms");
    const anl_sexpr *at = NULL, *it = NULL, *mt = NULL, *tt = NULL;
    size_t av = 0, iv = 0, mv = 0, tv = 0;
    if (!lower_expr(g, items[1], &at, &av) || !lower_expr(g, items[2], &it, &iv) ||
        !lower_expr(g, items[3], &mt, &mv) || !lower_expr(g, items[4], &tt, &tv)) return false;
    if (!atom_is(at, "string") || !atom_is(it, "string")) return fail(g->ctx, expr, "process.spawn_argv requires string argv and input");
    if (!atom_is(mt, "u64")) return fail(g->ctx, expr, "process.spawn_argv requires u64 max_output");
    if (!atom_is(tt, "i64")) return fail(g->ctx, expr, "process.spawn_argv requires i64 timeout_ms");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (process.spawn_argv %%%zu %%%zu %%%zu %%%zu))", t, av, iv, mv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "process.result_error") || atom_is(head, "process.result_exit_code") ||
      atom_is(head, "process.result_signal")) {
    const char *op = atom_is(head, "process.result_error") ? "process.result_error" :
                     atom_is(head, "process.result_exit_code") ? "process.result_exit_code" :
                     "process.result_signal";
    if (len != 2) return fail(g->ctx, expr, "process result accessor takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "process result accessor requires i64 handle");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, hv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "process.result_stdout") || atom_is(head, "process.result_stderr")) {
    const char *op = atom_is(head, "process.result_stdout") ? "process.result_stdout" : "process.result_stderr";
    if (len != 2) return fail(g->ctx, expr, "process result string takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "process result string requires i64 handle");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, hv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "process.result_free")) {
    if (len != 2) return fail(g->ctx, expr, "process.result_free takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "process.result_free requires i64 handle");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (process.result_free %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "process.spawn_child")) {
    if (len != 5) return fail(g->ctx, expr, "process.spawn_child takes argv blob, workdir, env blob, env_mode");
    const anl_sexpr *at = NULL, *wt = NULL, *et = NULL, *mt = NULL;
    size_t av = 0, wv = 0, ev = 0, mv = 0;
    if (!lower_expr(g, items[1], &at, &av) || !lower_expr(g, items[2], &wt, &wv) ||
        !lower_expr(g, items[3], &et, &ev) || !lower_expr(g, items[4], &mt, &mv)) return false;
    if (!atom_is(at, "string") || !atom_is(wt, "string") || !atom_is(et, "string"))
      return fail(g->ctx, expr, "process.spawn_child requires argv blob, workdir and env strings");
    if (!atom_is(mt, "i64")) return fail(g->ctx, expr, "process.spawn_child requires i64 env_mode");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (process.spawn_child %%%zu %%%zu %%%zu %%%zu))",
                         t, av, wv, ev, mv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "process.child_info") || atom_is(head, "process.child_wait") ||
      atom_is(head, "process.kill_pid") || atom_is(head, "process.signal_set")) {
    const char *op = atom_is(head, "process.child_info") ? "process.child_info" :
                     atom_is(head, "process.child_wait") ? "process.child_wait" :
                     atom_is(head, "process.kill_pid") ? "process.kill_pid" :
                                                         "process.signal_set";
    if (len != 3) return fail(g->ctx, expr, "process child/signal op takes two i64 operands");
    const anl_sexpr *at = NULL, *bt = NULL; size_t av = 0, bv = 0;
    if (!lower_expr(g, items[1], &at, &av) || !lower_expr(g, items[2], &bt, &bv) ||
        !atom_is(at, "i64") || !atom_is(bt, "i64"))
      return fail(g->ctx, expr, "process child/signal op requires i64 operands");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, av, bv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "process.child_close_io")) {
    if (len != 3) return fail(g->ctx, expr, "process.child_close_io takes handle and stream index");
    const anl_sexpr *ht = NULL, *wt = NULL; size_t hv = 0, wv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &wt, &wv) ||
        !atom_is(ht, "i64") || !atom_is(wt, "i64"))
      return fail(g->ctx, expr, "process.child_close_io requires i64 handle and i64 index");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (process.child_close_io %%%zu %%%zu))", t, hv, wv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "process.child_free")) {
    if (len != 2) return fail(g->ctx, expr, "process.child_free takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail(g->ctx, expr, "process.child_free requires i64 handle");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (process.child_free %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "process.child_write")) {
    if (len != 4) return fail(g->ctx, expr, "process.child_write takes handle, data, timeout_ms");
    const anl_sexpr *ht = NULL, *dt = NULL, *tt = NULL; size_t hv = 0, dv = 0, tv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &dt, &dv) ||
        !lower_expr(g, items[3], &tt, &tv))
      return false;
    if (!atom_is(ht, "i64") || !atom_is(dt, "string") || !atom_is(tt, "i64"))
      return fail(g->ctx, expr, "process.child_write requires i64 handle, string data, i64 timeout_ms");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (process.child_write %%%zu %%%zu %%%zu))", t, hv, dv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "simd.splat_u8") || atom_is(head, "simd.splat_u8_32")) {
    const bool wide = atom_is(head, "simd.splat_u8_32");
    const char *op = wide ? "simd.splat_u8_32" : "simd.splat_u8";
    const char *vt = wide ? "u8x32" : "u8x16";
    if (len != 2) return fail(g->ctx, expr, wide ? "simd.splat_u8_32 takes one u32 value" : "simd.splat_u8 takes one u32 value");
    const anl_sexpr *xt = NULL; size_t xv = 0;
    if (!lower_expr(g, items[1], &xt, &xv) || !atom_is(xt, "u32"))
      return fail(g->ctx, expr, wide ? "simd.splat_u8_32 requires u32" : "simd.splat_u8 requires u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, xv)) return false;
    *out_type = make_type_atom(vt); *out_temp = t; return true;
  }
  if (atom_is(head, "simd.load_str16") || atom_is(head, "simd.load_str32") ||
      atom_is(head, "simd.load_str16_unchecked") || atom_is(head, "simd.load_str32_unchecked")) {
    const bool unchecked = atom_is(head, "simd.load_str16_unchecked") ||
                           atom_is(head, "simd.load_str32_unchecked");
    const bool wide = atom_is(head, "simd.load_str32") ||
                      atom_is(head, "simd.load_str32_unchecked");
    const char *op = unchecked ? (wide ? "simd.load_str32_unchecked" : "simd.load_str16_unchecked")
                               : (wide ? "simd.load_str32" : "simd.load_str16");
    const char *vt = wide ? "u8x32" : "u8x16";
    if (len != 3) return fail(g->ctx, expr, unchecked
        ? (wide ? "simd.load_str32_unchecked takes string and u64 offset"
                : "simd.load_str16_unchecked takes string and u64 offset")
        : (wide ? "simd.load_str32 takes string and u64 offset"
                : "simd.load_str16 takes string and u64 offset"));
    const anl_sexpr *st = NULL, *ot = NULL; size_t sv = 0, ov = 0;
    if (!lower_expr(g, items[1], &st, &sv) ||
        !lower_expr(g, items[2], &ot, &ov)) return false;
    if (!atom_is(st, "string") || !atom_is(ot, "u64"))
      return fail(g->ctx, expr, unchecked
          ? (wide ? "simd.load_str32_unchecked requires string and u64"
                  : "simd.load_str16_unchecked requires string and u64")
          : (wide ? "simd.load_str32 requires string and u64"
                  : "simd.load_str16 requires string and u64"));
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, sv, ov))
      return false;
    *out_type = make_type_atom(vt); *out_temp = t; return true;
  }
  if (atom_is(head, "simd.shr_u8") || atom_is(head, "simd.shl_u8")) {
    const bool is_shl = atom_is(head, "simd.shl_u8");
    if (len != 3) return fail(g->ctx, expr, is_shl ? "simd.shl_u8 takes vector and u32 shift"
                                                   : "simd.shr_u8 takes vector and u32 shift");
    const anl_sexpr *vt = NULL, *nt = NULL; size_t vv = 0, nv = 0;
    if (!lower_expr(g, items[1], &vt, &vv) ||
        !lower_expr(g, items[2], &nt, &nv)) return false;
    if (!(atom_is(vt, "u8x16") || atom_is(vt, "u8x32")) || !atom_is(nt, "u32"))
      return fail(g->ctx, expr, is_shl ? "simd.shl_u8 requires u8x16/u8x32 and u32"
                                       : "simd.shr_u8 requires u8x16/u8x32 and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t,
                         is_shl ? "simd.shl_u8" : "simd.shr_u8", vv, nv)) return false;
    *out_type = make_type_atom(atom_is(vt, "u8x32") ? "u8x32" : "u8x16");
    *out_temp = t; return true;
  }
  if (atom_is(head, "simd.sub_u8") || atom_is(head, "simd.add_u8") ||
      atom_is(head, "simd.sub_u8_16") || atom_is(head, "simd.sub_u8_32") ||
      atom_is(head, "simd.add_u8_16") || atom_is(head, "simd.add_u8_32")) {
    const bool is_add = atom_is(head, "simd.add_u8") || atom_is(head, "simd.add_u8_16") ||
                        atom_is(head, "simd.add_u8_32");
    const bool force16 = atom_is(head, "simd.sub_u8_16") || atom_is(head, "simd.add_u8_16");
    const bool force32 = atom_is(head, "simd.sub_u8_32") || atom_is(head, "simd.add_u8_32");
    const char *opname = is_add ? "simd.add_u8" : "simd.sub_u8";
    if (len != 3)
      return fail(g->ctx, expr, is_add ? "simd.add_u8 takes vector and u32"
                                       : "simd.sub_u8 takes vector and u32");
    const anl_sexpr *vt = NULL, *kt = NULL; size_t vv = 0, kv = 0;
    if (!lower_expr(g, items[1], &vt, &vv) ||
        !lower_expr(g, items[2], &kt, &kv)) return false;
    const bool vwide = atom_is(vt, "u8x32");
    const bool vok = (atom_is(vt, "u8x16") || vwide) &&
                     !(force16 && vwide) && !(force32 && !vwide);
    if (!vok || !atom_is(kt, "u32"))
      return fail(g->ctx, expr, is_add ? "simd.add_u8 requires u8x16/u8x32 and u32"
                                       : "simd.sub_u8 requires u8x16/u8x32 and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, opname, vv, kv)) return false;
    *out_type = make_type_atom(vwide ? "u8x32" : "u8x16");
    *out_temp = t; return true;
  }
  if (atom_is(head, "simd.eq") || atom_is(head, "simd.lt") ||
      atom_is(head, "simd.gt") || atom_is(head, "simd.and") ||
      atom_is(head, "simd.or") || atom_is(head, "simd.xor") ||
      atom_is(head, "simd.shuffle_u8")) {
    if (len != 3) return fail(g->ctx, expr, "simd binary op takes two same-width vector operands");
    const anl_sexpr *at = NULL, *bt = NULL; size_t av = 0, bv = 0;
    if (!lower_expr(g, items[1], &at, &av) ||
        !lower_expr(g, items[2], &bt, &bv)) return false;
    const bool awide = atom_is(at, "u8x32");
    const bool aok = awide || atom_is(at, "u8x16");
    const bool bok = awide ? atom_is(bt, "u8x32") : atom_is(bt, "u8x16");
    if (!aok || !bok)
      return fail(g->ctx, expr, "simd binary op requires matching u8x16 or u8x32 operands");
    const char *op = atom_is(head, "simd.eq") ? "simd.eq" :
                     atom_is(head, "simd.lt") ? "simd.lt" :
                     atom_is(head, "simd.gt") ? "simd.gt" :
                     atom_is(head, "simd.and") ? "simd.and" :
                     atom_is(head, "simd.or") ? "simd.or" :
                     atom_is(head, "simd.xor") ? "simd.xor" : "simd.shuffle_u8";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, av, bv))
      return false;
    *out_type = make_type_atom(awide ? "u8x32" : "u8x16"); *out_temp = t; return true;
  }
  if (atom_is(head, "simd.not") || atom_is(head, "simd.movemask")) {
    const bool is_not = atom_is(head, "simd.not");
    if (len != 2)
      return fail(g->ctx, expr, is_not ? "simd.not takes one u8x16/u8x32 operand"
                                       : "simd.movemask takes one u8x16/u8x32 operand");
    const anl_sexpr *vt = NULL; size_t vv = 0;
    if (!lower_expr(g, items[1], &vt, &vv) ||
        !(atom_is(vt, "u8x16") || atom_is(vt, "u8x32")))
      return fail(g->ctx, expr, is_not ? "simd.not requires u8x16 or u8x32"
                                       : "simd.movemask requires u8x16 or u8x32");
    const bool wide = atom_is(vt, "u8x32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t,
                         is_not ? "simd.not" : "simd.movemask", vv)) return false;
    *out_type = make_type_atom(is_not ? (wide ? "u8x32" : "u8x16") : "u32");
    *out_temp = t; return true;
  }
  if (atom_is(head, "simd.extract")) {
    if (len != 3) return fail(g->ctx, expr, "simd.extract takes u8x16/u8x32 and u64 index");
    const anl_sexpr *vt = NULL, *it = NULL; size_t vv = 0, iv = 0;
    if (!lower_expr(g, items[1], &vt, &vv) ||
        !lower_expr(g, items[2], &it, &iv)) return false;
    if (!(atom_is(vt, "u8x16") || atom_is(vt, "u8x32")) || !atom_is(it, "u64"))
      return fail(g->ctx, expr, "simd.extract requires u8x16/u8x32 and u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (simd.extract %%%zu %%%zu))", t, vv, iv))
      return false;
    *out_type = make_type_atom("u32"); *out_temp = t; return true;
  }
  if (atom_is(head, "bit.popcount_u32") || atom_is(head, "bit.clz_u32") || atom_is(head, "bit.ctz_u32")) {
    if (len != 2) return fail(g->ctx, expr, "bit intrinsic takes u32");
    const anl_sexpr *nt = NULL; size_t nv = 0;
    if (!lower_expr(g, items[1], &nt, &nv) || !atom_is(nt, "u32")) return fail(g->ctx, expr, "bit intrinsic requires u32");
    const char *op = atom_is(head, "bit.popcount_u32") ? "bit.popcount_u32" :
                     atom_is(head, "bit.clz_u32") ? "bit.clz_u32" : "bit.ctz_u32";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, nv)) return false;
    *out_type = make_type_atom("u32"); *out_temp = t; return true;
  }
  if (atom_is(head, "bit.popcount_u64") || atom_is(head, "bit.clz_u64") || atom_is(head, "bit.ctz_u64")) {
    if (len != 2) return fail(g->ctx, expr, "bit intrinsic takes u64");
    const anl_sexpr *nt = NULL; size_t nv = 0;
    if (!lower_expr(g, items[1], &nt, &nv) || !atom_is(nt, "u64")) return fail(g->ctx, expr, "bit intrinsic requires u64");
    const char *op = atom_is(head, "bit.popcount_u64") ? "bit.popcount_u64" :
                     atom_is(head, "bit.clz_u64") ? "bit.clz_u64" : "bit.ctz_u64";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, nv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "coro.new")) {
    if (len != 3) return fail(g->ctx, expr, "coro.new takes state and slots");
    const anl_sexpr *st=NULL,*nt=NULL; size_t sv=0,nv=0;
    if (!lower_expr(g,items[1],&st,&sv) || !lower_expr(g,items[2],&nt,&nv) || !atom_is(st,"i64") || !atom_is(nt,"u32"))
      return fail(g->ctx, expr, "coro.new requires i64 state and u32 slots");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (coro.new %%%zu %%%zu))", t, sv, nv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "coro.new_typed")) {
    if (len != 4)
      return fail(g->ctx, expr, "coro.new_typed takes state, slots and type descriptor");
    const anl_sexpr *st=NULL,*nt=NULL,*dt=NULL; size_t sv=0,nv=0,dv=0;
    if (!lower_expr(g,items[1],&st,&sv) || !lower_expr(g,items[2],&nt,&nv) ||
        !lower_expr(g,items[3],&dt,&dv) || !atom_is(st,"i64") ||
        !atom_is(nt,"u32") || !atom_is(dt,"string"))
      return fail(g->ctx, expr,
                  "coro.new_typed requires i64 state, u32 slots and string type descriptor");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (coro.new_typed %%%zu %%%zu %%%zu))", t, sv, nv, dv))
      return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "coro.slot_get_typed") || atom_is(head, "coro.slot_set_typed")) {
    const bool setop = atom_is(head, "coro.slot_set_typed");
    const bool coro_scalar =
        (len > 3u && is_atom(items[3]) &&
         (atom_is(items[3], "i8") || atom_is(items[3], "i16") ||
          atom_is(items[3], "i32") || atom_is(items[3], "i64") ||
          atom_is(items[3], "u8") || atom_is(items[3], "u16") ||
          atom_is(items[3], "u32") || atom_is(items[3], "u64") ||
          atom_is(items[3], "bool") || atom_is(items[3], "f32") ||
          atom_is(items[3], "f64") || atom_is(items[3], "string")));
    if (len != (setop ? 5u : 4u) || !coro_scalar)
      return fail(g->ctx, expr,
                  setop ? "coro.slot_set_typed requires handle, index, Copy scalar type and value"
                        : "coro.slot_get_typed requires handle, index and Copy scalar type");
    const anl_sexpr *ht=NULL,*it=NULL,*vt=NULL; size_t hv=0,iv=0,vv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&it,&iv) ||
        !atom_is(ht,"i64") || !atom_is(it,"u32"))
      return fail(g->ctx, expr, "coro typed slot op requires i64 handle and u32 index");
    const size_t t = g->temp_counter++;
    if (setop) {
      if (!lower_expr(g,items[4],&vt,&vv) || !atoms_equal(vt, items[3]))
        return fail(g->ctx, expr, "coro.slot_set_typed value type mismatch");
      anl_buf line; anl_buf_init(&line);
      bool ok = emitf(g->ctx, &line,
                      "(let %%%zu (coro.slot_set_typed %%%zu %%%zu ", t, hv, iv) &&
                write_sexpr(g->ctx, &line, items[3]) &&
                emitf(g->ctx, &line, " %%%zu))", vv) &&
                emit_line_buf(g, &line);
      if (!ok) { anl_buf_free(&line); return false; }
      *out_type = make_type_atom("bool");
    } else {
      anl_buf line; anl_buf_init(&line);
      bool ok = emitf(g->ctx, &line,
                      "(let %%%zu (coro.slot_get_typed %%%zu %%%zu ", t, hv, iv) &&
                write_sexpr(g->ctx, &line, items[3]) &&
                emit_str(g->ctx, &line, "))") &&
                emit_line_buf(g, &line);
      if (!ok) { anl_buf_free(&line); return false; }
      *out_type = items[3];
    }
    *out_temp = t; return true;
  }
  if (atom_is(head, "coro.slot_type") || atom_is(head, "coro.slot_width") ||
      atom_is(head, "coro.slot_align") || atom_is(head, "coro.slot_offset")) {
    if (len != 3) return fail(g->ctx, expr, "coro slot layout query takes handle and index");
    const anl_sexpr *ht=NULL,*it=NULL; size_t hv=0,iv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&it,&iv) ||
        !atom_is(ht,"i64") || !atom_is(it,"u32"))
      return fail(g->ctx, expr, "coro slot layout query requires i64 handle and u32 index");
    const size_t t = g->temp_counter++;
    const char *op = atom_is(head, "coro.slot_type") ? "coro.slot_type" :
                     atom_is(head, "coro.slot_width") ? "coro.slot_width" :
                     atom_is(head, "coro.slot_align") ? "coro.slot_align" :
                                                        "coro.slot_offset";
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, hv, iv))
      return false;
    *out_type = make_type_atom(atom_is(head, "coro.slot_offset") ? "u64" : "u32");
    *out_temp = t; return true;
  }
  if (atom_is(head, "coro.data_offset") || atom_is(head, "coro.data_size")) {
    if (len != 2) return fail(g->ctx, expr, "coro handle layout query takes handle");
    const anl_sexpr *ht=NULL; size_t hv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !atom_is(ht,"i64"))
      return fail(g->ctx, expr, "coro handle layout query requires i64 handle");
    const size_t t = g->temp_counter++;
    const char *op = atom_is(head, "coro.data_offset") ? "coro.data_offset" : "coro.data_size";
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, hv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "coro.free") || atom_is(head, "coro.set_state") || atom_is(head, "coro.set_done")) {
    const bool set_s = atom_is(head, "coro.set_state");
    const bool set_d = atom_is(head, "coro.set_done");
    if (len != (set_s || set_d ? 3u : 2u)) return fail(g->ctx, expr, "invalid coro statement");
    const anl_sexpr *ht=NULL,*vt=NULL; size_t hv=0,vv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !atom_is(ht,"i64")) return fail(g->ctx, expr, "coro statement requires i64 handle");
    if (set_s) {
      if (!lower_expr(g,items[2],&vt,&vv) || !atom_is(vt,"i64")) return fail(g->ctx, expr, "coro.set_state requires i64");
      if (!emit_block_line(g, "(coro.set_state %%%zu %%%zu)", hv, vv)) return false;
    } else if (set_d) {
      if (!lower_expr(g,items[2],&vt,&vv) || !atom_is(vt,"bool")) return fail(g->ctx, expr, "coro.set_done requires bool");
      if (!emit_block_line(g, "(coro.set_done %%%zu %%%zu)", hv, vv)) return false;
    } else {
      if (!emit_block_line(g, "(coro.free %%%zu)", hv)) return false;
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", t)) return false;
    *out_type = make_type_atom("unit"); *out_temp = t; return true;
  }
  if (atom_is(head, "coro.state") || atom_is(head, "coro.done")) {
    if (len != 2) return fail(g->ctx, expr, "coro query takes handle");
    const anl_sexpr *ht=NULL; size_t hv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !atom_is(ht,"i64")) return fail(g->ctx, expr, "coro query requires i64");
    const size_t t = g->temp_counter++;
    const bool dn = atom_is(head, "coro.done");
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, dn ? "coro.done" : "coro.state", hv)) return false;
    *out_type = make_type_atom(dn ? "bool" : "i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "coro.slot_get") || atom_is(head, "coro.slot_set")) {
    const bool setop = atom_is(head, "coro.slot_set");
    if (len != (setop ? 4u : 3u)) return fail(g->ctx, expr, "invalid coro slot op");
    const anl_sexpr *ht=NULL,*it=NULL,*vt=NULL; size_t hv=0,iv=0,vv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&it,&iv) || !atom_is(ht,"i64") || !atom_is(it,"u32"))
      return fail(g->ctx, expr, "coro slot op requires i64 handle and u32 index");
    const size_t t = g->temp_counter++;
    if (setop) {
      if (!lower_expr(g,items[3],&vt,&vv) || !atom_is(vt,"i64")) return fail(g->ctx, expr, "coro.slot_set requires i64 value");
      if (!emit_block_line(g, "(let %%%zu (coro.slot_set %%%zu %%%zu %%%zu))", t, hv, iv, vv)) return false;
      *out_type = make_type_atom("bool");
    } else {
      if (!emit_block_line(g, "(let %%%zu (coro.slot_get %%%zu %%%zu))", t, hv, iv)) return false;
      *out_type = make_type_atom("i64");
    }
    *out_temp = t; return true;
  }
  if (atom_is(head, "async.timer_new")) {
    if (len != 3) return fail(g->ctx, expr, "async.timer_new takes delay and interval");
    const anl_sexpr *at=NULL,*bt=NULL; size_t av=0,bv=0;
    if (!lower_expr(g,items[1],&at,&av) || !lower_expr(g,items[2],&bt,&bv) || !atom_is(at,"i64") || !atom_is(bt,"i64"))
      return fail(g->ctx, expr, "async.timer_new requires i64 args");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (async.timer_new %%%zu %%%zu))", t, av, bv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "async.timer_read")) {
    if (len != 2) return fail(g->ctx, expr, "async.timer_read takes handle");
    const anl_sexpr *ht=NULL; size_t hv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !atom_is(ht,"i64")) return fail(g->ctx, expr, "async.timer_read requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (async.timer_read %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "async.timer_close")) {
    if (len != 2) return fail(g->ctx, expr, "async.timer_close takes handle");
    const anl_sexpr *ht=NULL; size_t hv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !atom_is(ht,"i64")) return fail(g->ctx, expr, "async.timer_close requires i64");
    if (!emit_block_line(g, "(async.timer_close %%%zu)", hv)) return false;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", t)) return false;
    *out_type = make_type_atom("unit"); *out_temp = t; return true;
  }
  if (atom_is(head, "async.timer_fd")) {
    if (len != 2) return fail(g->ctx, expr, "async.timer_fd takes handle");
    const anl_sexpr *ht=NULL; size_t hv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !atom_is(ht,"i64")) return fail(g->ctx, expr, "async.timer_fd requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (async.timer_fd %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "async.new")) {
    if (len != 1) return fail(g->ctx, expr, "async.new takes no args");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (async.new))", t)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "async.add")) {
    if (len != 4) return fail(g->ctx, expr, "async.add takes loop, handle, events");
    const anl_sexpr *lt=NULL,*ht=NULL,*et=NULL; size_t lv=0,hv=0,ev=0;
    if (!lower_expr(g,items[1],&lt,&lv) || !lower_expr(g,items[2],&ht,&hv) || !lower_expr(g,items[3],&et,&ev) ||
        !atom_is(lt,"i64") || !atom_is(ht,"i64") || !atom_is(et,"u32"))
      return fail(g->ctx, expr, "async.add requires i64, i64, u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (async.add %%%zu %%%zu %%%zu))", t, lv, hv, ev)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "async.remove") || atom_is(head, "async.wait") ||
      atom_is(head, "async.ready_handle") || atom_is(head, "async.ready_events")) {
    if (len != 3) return fail(g->ctx, expr, "async op takes loop and i64");
    const anl_sexpr *lt=NULL,*xt=NULL; size_t lv=0,xv=0;
    if (!lower_expr(g,items[1],&lt,&lv) || !lower_expr(g,items[2],&xt,&xv) || !atom_is(lt,"i64") || !atom_is(xt,"i64"))
      return fail(g->ctx, expr, "async op requires i64 args");
    const char *op = atom_is(head,"async.remove") ? "async.remove" :
                     atom_is(head,"async.wait") ? "async.wait" :
                     atom_is(head,"async.ready_handle") ? "async.ready_handle" : "async.ready_events";
    const char *rt = atom_is(head,"async.ready_events") ? "u32" : atom_is(head,"async.remove") ? "bool" : "i64";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, lv, xv)) return false;
    *out_type = make_type_atom(rt); *out_temp = t; return true;
  }
  if (atom_is(head, "async.close")) {
    if (len != 2) return fail(g->ctx, expr, "async.close takes loop");
    const anl_sexpr *lt=NULL; size_t lv=0;
    if (!lower_expr(g,items[1],&lt,&lv) || !atom_is(lt,"i64")) return fail(g->ctx, expr, "async.close requires i64");
    if (!emit_block_line(g, "(async.close %%%zu)", lv)) return false;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", t)) return false;
    *out_type = make_type_atom("unit"); *out_temp = t; return true;
  }
  if (atom_is(head, "async.wake_new")) {
    if (len != 2) return fail(g->ctx, expr, "async.wake_new takes loop");
    const anl_sexpr *lt=NULL; size_t lv=0;
    if (!lower_expr(g,items[1],&lt,&lv) || !atom_is(lt,"i64")) return fail(g->ctx, expr, "async.wake_new requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (async.wake_new %%%zu))", t, lv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "async.wake") || atom_is(head, "async.stop") ||
      atom_is(head, "async.stopped") || atom_is(head, "async.wake_close")) {
    if (len != 2) return fail(g->ctx, expr, "async wake op takes handle");
    const anl_sexpr *wt=NULL; size_t wv=0;
    if (!lower_expr(g,items[1],&wt,&wv) || !atom_is(wt,"i64")) return fail(g->ctx, expr, "async wake op requires i64");
    const char *op = atom_is(head,"async.wake") ? "async.wake" :
                     atom_is(head,"async.stop") ? "async.stop" :
                     atom_is(head,"async.stopped") ? "async.stopped" : "async.wake_close";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, wv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "sync.atomic_new_u64") || atom_is(head, "sync.atomic_new_u32")) {
    if (len != 2) return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE", "sync atomic op has wrong arity");
    const bool u64 = atom_is(head, "sync.atomic_new_u64");
    const anl_sexpr *vt = NULL; size_t vv = 0;
    if (!lower_expr(g, items[1], &vt, &vv)) return false;
    if (!atom_is(vt, u64 ? "u64" : "u32"))
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync atomic value width mismatch");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t,
                         u64 ? "sync.atomic_new_u64" : "sync.atomic_new_u32", vv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "sync.atomic_free")) {
    if (len != 2) return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE", "sync atomic op has wrong arity");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv)) return false;
    if (!atom_is(ht, "i64"))
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync atomic handle must be i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (sync.atomic_free %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "sync.atomic_load_u64") || atom_is(head, "sync.atomic_load_u32")) {
    if (len != 3) return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE", "sync atomic op has wrong arity");
    const bool u64 = atom_is(head, "sync.atomic_load_u64");
    const anl_sexpr *ht = NULL, *ot = NULL; size_t hv = 0, ov = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ot, &ov)) return false;
    if (!atom_is(ht, "i64"))
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync atomic handle must be i64");
    if (!atom_is(ot, "u32"))
      return fail_code(g->ctx, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync atomic ordering must be u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t,
                         u64 ? "sync.atomic_load_u64" : "sync.atomic_load_u32", hv, ov)) return false;
    *out_type = make_type_atom(u64 ? "u64" : "u32"); *out_temp = t; return true;
  }
  if (atom_is(head, "sync.atomic_store_u64") || atom_is(head, "sync.atomic_store_u32")) {
    if (len != 4) return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE", "sync atomic op has wrong arity");
    const bool u64 = atom_is(head, "sync.atomic_store_u64");
    const anl_sexpr *ht = NULL, *vt = NULL, *ot = NULL; size_t hv = 0, vv = 0, ov = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &vt, &vv) ||
        !lower_expr(g, items[3], &ot, &ov)) return false;
    if (!atom_is(ht, "i64"))
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync atomic handle must be i64");
    if (!atom_is(vt, u64 ? "u64" : "u32"))
      return fail_code(g->ctx, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync atomic value width mismatch");
    if (!atom_is(ot, "u32"))
      return fail_code(g->ctx, items[3], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync atomic ordering must be u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu))", t,
                         u64 ? "sync.atomic_store_u64" : "sync.atomic_store_u32",
                         hv, vv, ov)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "sync.atomic_add_u64") || atom_is(head, "sync.atomic_add_u32") ||
      atom_is(head, "sync.atomic_sub_u64") || atom_is(head, "sync.atomic_sub_u32")) {
    if (len != 4) return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE", "sync atomic op has wrong arity");
    const bool u64 = atom_is(head, "sync.atomic_add_u64") || atom_is(head, "sync.atomic_sub_u64");
    const bool add = atom_is(head, "sync.atomic_add_u64") || atom_is(head, "sync.atomic_add_u32");
    const char *op = add ? (u64 ? "sync.atomic_add_u64" : "sync.atomic_add_u32")
                         : (u64 ? "sync.atomic_sub_u64" : "sync.atomic_sub_u32");
    const anl_sexpr *ht = NULL, *vt = NULL, *ot = NULL; size_t hv = 0, vv = 0, ov = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &vt, &vv) ||
        !lower_expr(g, items[3], &ot, &ov)) return false;
    if (!atom_is(ht, "i64"))
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync atomic handle must be i64");
    if (!atom_is(vt, u64 ? "u64" : "u32"))
      return fail_code(g->ctx, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync atomic value width mismatch");
    if (!atom_is(ot, "u32"))
      return fail_code(g->ctx, items[3], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync atomic ordering must be u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu))", t, op, hv, vv, ov)) return false;
    *out_type = make_type_atom(u64 ? "u64" : "u32"); *out_temp = t; return true;
  }
  if (atom_is(head, "sync.atomic_cas_u64") || atom_is(head, "sync.atomic_cas_u32")) {
    if (len != 5) return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE", "sync atomic op has wrong arity");
    const bool u64 = atom_is(head, "sync.atomic_cas_u64");
    const anl_sexpr *ht = NULL, *et = NULL, *dt = NULL, *ot = NULL;
    size_t hv = 0, ev = 0, dv = 0, ov = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &et, &ev) ||
        !lower_expr(g, items[3], &dt, &dv) || !lower_expr(g, items[4], &ot, &ov)) return false;
    if (!atom_is(ht, "i64"))
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync atomic handle must be i64");
    if (!atom_is(et, u64 ? "u64" : "u32") || !atom_is(dt, u64 ? "u64" : "u32"))
      return fail_code(g->ctx, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync atomic value width mismatch");
    if (!atom_is(ot, "u32"))
      return fail_code(g->ctx, items[4], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync atomic ordering must be u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu %%%zu))", t,
                         u64 ? "sync.atomic_cas_u64" : "sync.atomic_cas_u32",
                         hv, ev, dv, ov)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "sync.mutex_new") || atom_is(head, "sync.condvar_new")) {
    if (len != 1) return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE", "sync mutex/condvar op has wrong arity");
    const char *op = atom_is(head, "sync.mutex_new") ? "sync.mutex_new" : "sync.condvar_new";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s))", t, op)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "sync.mutex_free") || atom_is(head, "sync.condvar_free") ||
      atom_is(head, "sync.mutex_lock") || atom_is(head, "sync.mutex_try_lock") ||
      atom_is(head, "sync.mutex_unlock") || atom_is(head, "sync.condvar_signal") ||
      atom_is(head, "sync.condvar_broadcast")) {
    if (len != 2) return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE", "sync mutex/condvar op has wrong arity");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv)) return false;
    if (!atom_is(ht, "i64"))
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync mutex/condvar handle must be i64");
    const char *op = atom_is(head, "sync.mutex_free") ? "sync.mutex_free" :
                     atom_is(head, "sync.condvar_free") ? "sync.condvar_free" :
                     atom_is(head, "sync.mutex_lock") ? "sync.mutex_lock" :
                     atom_is(head, "sync.mutex_try_lock") ? "sync.mutex_try_lock" :
                     atom_is(head, "sync.mutex_unlock") ? "sync.mutex_unlock" :
                     atom_is(head, "sync.condvar_signal") ? "sync.condvar_signal"
                                                          : "sync.condvar_broadcast";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, hv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "sync.condvar_wait")) {
    if (len != 3) return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE", "sync.condvar_wait has wrong arity");
    const anl_sexpr *ct = NULL, *mt = NULL; size_t cv = 0, mv = 0;
    if (!lower_expr(g, items[1], &ct, &cv) || !lower_expr(g, items[2], &mt, &mv)) return false;
    if (!atom_is(ct, "i64") || !atom_is(mt, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync condvar/mutex handle must be i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (sync.condvar_wait %%%zu %%%zu))", t, cv, mv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "sync.thread_id")) {
    if (len != 1) return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE", "sync.thread_id takes no arguments");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (sync.thread_id))", t)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "sync.tls_get")) {
    if (len != 2) return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE", "sync.tls_get has wrong arity");
    const anl_sexpr *st = NULL; size_t sv = 0;
    if (!lower_expr(g, items[1], &st, &sv)) return false;
    if (!atom_is(st, "u32"))
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync tls slot must be u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (sync.tls_get %%%zu))", t, sv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "sync.tls_set")) {
    if (len != 3) return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE", "sync.tls_set has wrong arity");
    const anl_sexpr *st = NULL, *vt = NULL; size_t sv = 0, vv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !lower_expr(g, items[2], &vt, &vv)) return false;
    if (!atom_is(st, "u32"))
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync tls slot must be u32");
    if (!atom_is(vt, "u64"))
      return fail_code(g->ctx, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE", "sync tls value must be u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (sync.tls_set %%%zu %%%zu))", t, sv, vv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "thread.spawn")) {
    if (len != 3)
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "thread.spawn takes a function value and u64");
    const anl_sexpr *ft = NULL, *at = NULL; size_t fv = 0, av = 0;
    if (!lower_expr(g, items[1], &ft, &fv) ||
        !lower_expr(g, items[2], &at, &av)) return false;
    (void)ft; (void)at;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (thread.spawn %%%zu %%%zu))",
                         t, fv, av)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "thread.join")) {
    if (len != 2)
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "thread.join takes one handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv)) return false;
    (void)ht;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (thread.join %%%zu))", t, hv))
      return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.chmod")) {
    if (len != 3) return fail(g->ctx, expr, "file.chmod takes path and mode");
    const anl_sexpr *pt=NULL,*mt=NULL; size_t pv=0,mv=0;
    if (!lower_expr(g,items[1],&pt,&pv) || !lower_expr(g,items[2],&mt,&mv) || !atom_is(pt,"string") || !atom_is(mt,"u32"))
      return fail(g->ctx, expr, "file.chmod requires string and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (file.chmod %%%zu %%%zu))", t, pv, mv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.symlink")) {
    if (len != 3) return fail(g->ctx, expr, "file.symlink takes target and link path");
    const anl_sexpr *tt=NULL,*pt=NULL; size_t tv=0,pv=0;
    if (!lower_expr(g,items[1],&tt,&tv) || !lower_expr(g,items[2],&pt,&pv) || !atom_is(tt,"string") || !atom_is(pt,"string"))
      return fail(g->ctx, expr, "file.symlink requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (file.symlink %%%zu %%%zu))", t, tv, pv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.walk_or")) {
    if (len != 5) return fail(g->ctx, expr, "file.walk_or takes root, max_depth, max_entries, fallback");
    const anl_sexpr *rt=NULL,*dt=NULL,*et=NULL,*ft=NULL; size_t rv=0,dv=0,ev=0,fv=0;
    if (!lower_expr(g,items[1],&rt,&rv) || !lower_expr(g,items[2],&dt,&dv) || !lower_expr(g,items[3],&et,&ev) || !lower_expr(g,items[4],&ft,&fv) ||
        !atom_is(rt,"string") || !atom_is(dt,"u32") || !atom_is(et,"u32") || !atom_is(ft,"string"))
      return fail(g->ctx, expr, "file.walk_or requires string, u32, u32, string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (file.walk_or %%%zu %%%zu %%%zu %%%zu))", t, rv, dv, ev, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.kind") || atom_is(head, "file.mtime") || atom_is(head, "file.mode")) {
    if (len != 2) return fail(g->ctx, expr, "file metadata op takes path");
    const anl_sexpr *pt=NULL; size_t pv=0;
    if (!lower_expr(g,items[1],&pt,&pv) || !atom_is(pt,"string")) return fail(g->ctx, expr, "file metadata op requires string");
    const char *op = atom_is(head, "file.kind") ? "file.kind" : atom_is(head, "file.mtime") ? "file.mtime" : "file.mode";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, pv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.list_dir_or") || atom_is(head, "file.realpath_or")) {
    if (len != 3) return fail(g->ctx, expr, "file path query takes path and fallback");
    const anl_sexpr *pt=NULL,*ft=NULL; size_t pv=0,fv=0;
    if (!lower_expr(g,items[1],&pt,&pv) || !lower_expr(g,items[2],&ft,&fv) ||
        !atom_is(pt,"string") || !atom_is(ft,"string")) return fail(g->ctx, expr, "file path query requires strings");
    const size_t t = g->temp_counter++;
    const char *op = atom_is(head, "file.list_dir_or") ? "file.list_dir_or" : "file.realpath_or";
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, pv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.udp_bind")) {
    if (len != 3) return fail(g->ctx, expr, "net.udp_bind takes host and port");
    const anl_sexpr *ht=NULL,*pt=NULL; size_t hv=0,pv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&pt,&pv) || !atom_is(ht,"string") || !atom_is(pt,"u32"))
      return fail(g->ctx, expr, "net.udp_bind requires string and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (net.udp_bind %%%zu %%%zu))", t, hv, pv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.udp_send_last")) {
    if (len != 4) return fail(g->ctx, expr, "net.udp_send_last takes handle, data, timeout");
    const anl_sexpr *ht=NULL,*dt=NULL,*tt=NULL; size_t hv=0,dv=0,tv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&dt,&dv) || !lower_expr(g,items[3],&tt,&tv) ||
        !atom_is(ht,"i64") || !atom_is(dt,"string") || !atom_is(tt,"i64"))
      return fail(g->ctx, expr, "net.udp_send_last requires i64, string, i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (net.udp_send_last %%%zu %%%zu %%%zu))", t, hv, dv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.udp_recvfrom_or")) {
    if (len != 5) return fail(g->ctx, expr, "net.udp_recvfrom_or takes handle, max_len, timeout, fallback");
    const anl_sexpr *ht=NULL,*mt=NULL,*tt=NULL,*ft=NULL; size_t hv=0,mv=0,tv=0,fv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&mt,&mv) || !lower_expr(g,items[3],&tt,&tv) || !lower_expr(g,items[4],&ft,&fv) ||
        !atom_is(ht,"i64") || !atom_is(mt,"u64") || !atom_is(tt,"i64") || !atom_is(ft,"string"))
      return fail(g->ctx, expr, "net.udp_recvfrom_or requires i64, u64, i64, string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (net.udp_recvfrom_or %%%zu %%%zu %%%zu %%%zu))", t, hv, mv, tv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.udp_connect")) {
    if (len != 3) return fail(g->ctx, expr, "net.udp_connect takes host and port");
    const anl_sexpr *ht=NULL,*pt=NULL; size_t hv=0,pv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&pt,&pv) || !atom_is(ht,"string") || !atom_is(pt,"u32"))
      return fail(g->ctx, expr, "net.udp_connect requires string and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (net.udp_connect %%%zu %%%zu))", t, hv, pv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.resolve_or")) {
    if (len != 3) return fail(g->ctx, expr, "net.resolve_or takes host and fallback");
    const anl_sexpr *ht=NULL,*ft=NULL; size_t hv=0,fv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&ft,&fv) ||
        !atom_is(ht,"string") || !atom_is(ft,"string")) return fail(g->ctx, expr, "net.resolve_or requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (net.resolve_or %%%zu %%%zu))", t, hv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.unix_listen")) {
    if (len != 3) return fail(g->ctx, expr, "net.unix_listen takes path and backlog");
    const anl_sexpr *pt=NULL,*bt=NULL; size_t pv=0,bv=0;
    if (!lower_expr(g,items[1],&pt,&pv) || !lower_expr(g,items[2],&bt,&bv) || !atom_is(pt,"string") || !atom_is(bt,"u32"))
      return fail(g->ctx, expr, "net.unix_listen requires string and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (net.unix_listen %%%zu %%%zu))", t, pv, bv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.unix_connect")) {
    if (len != 3) return fail(g->ctx, expr, "net.unix_connect takes path and timeout");
    const anl_sexpr *pt=NULL,*tt=NULL; size_t pv=0,tv=0;
    if (!lower_expr(g,items[1],&pt,&pv) || !lower_expr(g,items[2],&tt,&tv) || !atom_is(pt,"string") || !atom_is(tt,"i64"))
      return fail(g->ctx, expr, "net.unix_connect requires string and i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (net.unix_connect %%%zu %%%zu))", t, pv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.unix_accept")) {
    if (len != 3) return fail(g->ctx, expr, "net.unix_accept takes handle and timeout");
    const anl_sexpr *ht=NULL,*tt=NULL; size_t hv=0,tv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&tt,&tv) || !atom_is(ht,"i64") || !atom_is(tt,"i64"))
      return fail(g->ctx, expr, "net.unix_accept requires i64 handle and timeout");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (net.unix_accept %%%zu %%%zu))", t, hv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.unix_dgram_bind") || atom_is(head, "net.unix_dgram_connect")) {
    if (len != 2) return fail(g->ctx, expr, "net unix dgram endpoint op takes path");
    const anl_sexpr *pt=NULL; size_t pv=0;
    if (!lower_expr(g,items[1],&pt,&pv) || !atom_is(pt,"string"))
      return fail(g->ctx, expr, "net unix dgram endpoint op requires string path");
    const char *op = atom_is(head, "net.unix_dgram_bind") ? "net.unix_dgram_bind" : "net.unix_dgram_connect";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, pv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.unix_dgram_send_to")) {
    if (len != 5) return fail(g->ctx, expr, "net.unix_dgram_send_to takes handle, path, data, timeout");
    const anl_sexpr *ht=NULL,*pt=NULL,*dt=NULL,*tt=NULL; size_t hv=0,pv=0,dv=0,tv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&pt,&pv) ||
        !lower_expr(g,items[3],&dt,&dv) || !lower_expr(g,items[4],&tt,&tv) ||
        !atom_is(ht,"i64") || !atom_is(pt,"string") || !atom_is(dt,"string") || !atom_is(tt,"i64"))
      return fail(g->ctx, expr, "net.unix_dgram_send_to requires i64, string, string, i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (net.unix_dgram_send_to %%%zu %%%zu %%%zu %%%zu))", t, hv, pv, dv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.listen")) {
    if (len != 6) return fail(g->ctx, expr, "tls.listen takes host, port, backlog, cert, key");
    const anl_sexpr *ts[5]; size_t vs[5];
    for (size_t i = 0; i < 5; ++i) {
      if (!lower_expr(g, items[i+1], &ts[i], &vs[i])) return false;
    }
    if (!atom_is(ts[0],"string") || !atom_is(ts[1],"u32") || !atom_is(ts[2],"u32") || !atom_is(ts[3],"string") || !atom_is(ts[4],"string"))
      return fail(g->ctx, expr, "tls.listen requires string, u32, u32, string, string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.listen %%%zu %%%zu %%%zu %%%zu %%%zu))", t, vs[0], vs[1], vs[2], vs[3], vs[4])) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.accept")) {
    if (len != 3) return fail(g->ctx, expr, "tls.accept takes listener and timeout");
    const anl_sexpr *lt=NULL,*tt=NULL; size_t lv=0,tv=0;
    if (!lower_expr(g,items[1],&lt,&lv) || !lower_expr(g,items[2],&tt,&tv) || !atom_is(lt,"i64") || !atom_is(tt,"i64"))
      return fail(g->ctx, expr, "tls.accept requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.accept %%%zu %%%zu))", t, lv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "str.parse_f64_or")) {
    if (len != 3) return fail(g->ctx, expr, "str.parse_f64_or takes string and fallback");
    const anl_sexpr *st=NULL,*ft=NULL; size_t sv=0,fv=0;
    if (!lower_expr(g,items[1],&st,&sv) || !lower_expr(g,items[2],&ft,&fv) || !atom_is(st,"string") || !atom_is(ft,"f64"))
      return fail(g->ctx, expr, "str.parse_f64_or requires string and f64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (str.parse_f64_or %%%zu %%%zu))", t, sv, fv)) return false;
    *out_type = make_type_atom("f64"); *out_temp = t; return true;
  }
  if (atom_is(head, "time.utc_part")) {
    if (len != 3) return fail(g->ctx, expr, "time.utc_part takes unix seconds and part id");
    const anl_sexpr *tt=NULL,*pt=NULL; size_t tv=0,pv=0;
    if (!lower_expr(g,items[1],&tt,&tv) || !lower_expr(g,items[2],&pt,&pv) || !atom_is(tt,"i64") || !atom_is(pt,"u32"))
      return fail(g->ctx, expr, "time.utc_part requires i64 and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (time.utc_part %%%zu %%%zu))", t, tv, pv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "time.iso8601_utc_or")) {
    if (len != 3) return fail(g->ctx, expr, "time.iso8601_utc_or takes unix seconds and fallback");
    const anl_sexpr *tt=NULL,*ft=NULL; size_t tv=0,fv=0;
    if (!lower_expr(g,items[1],&tt,&tv) || !lower_expr(g,items[2],&ft,&fv) || !atom_is(tt,"i64") || !atom_is(ft,"string"))
      return fail(g->ctx, expr, "time.iso8601_utc_or requires i64 and string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (time.iso8601_utc_or %%%zu %%%zu))", t, tv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.connect")) {
    if (len != 6) return fail(g->ctx, expr, "tls.connect takes host, port, timeout, ca_file, verify");
    const anl_sexpr *ht=NULL,*pt=NULL,*tt=NULL,*ct=NULL,*vt=NULL; size_t hv=0,pv=0,tv=0,cv=0,vv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&pt,&pv) || !lower_expr(g,items[3],&tt,&tv) ||
        !lower_expr(g,items[4],&ct,&cv) || !lower_expr(g,items[5],&vt,&vv) ||
        !atom_is(ht,"string") || !atom_is(pt,"u32") || !atom_is(tt,"i64") || !atom_is(ct,"string") || !atom_is(vt,"bool"))
      return fail(g->ctx, expr, "tls.connect requires string, u32, i64, string, bool");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.connect %%%zu %%%zu %%%zu %%%zu %%%zu))", t, hv, pv, tv, cv, vv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.send")) {
    if (len != 4) return fail(g->ctx, expr, "tls.send takes handle, data, timeout");
    const anl_sexpr *ht=NULL,*dt=NULL,*tt=NULL; size_t hv=0,dv=0,tv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&dt,&dv) || !lower_expr(g,items[3],&tt,&tv) ||
        !atom_is(ht,"i64") || !atom_is(dt,"string") || !atom_is(tt,"i64"))
      return fail(g->ctx, expr, "tls.send requires i64, string, i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.send %%%zu %%%zu %%%zu))", t, hv, dv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.recv_or")) {
    if (len != 5) return fail(g->ctx, expr, "tls.recv_or takes handle, max_len, timeout, fallback");
    const anl_sexpr *ht=NULL,*mt=NULL,*tt=NULL,*ft=NULL; size_t hv=0,mv=0,tv=0,fv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&mt,&mv) || !lower_expr(g,items[3],&tt,&tv) || !lower_expr(g,items[4],&ft,&fv) ||
        !atom_is(ht,"i64") || !atom_is(mt,"u64") || !atom_is(tt,"i64") || !atom_is(ft,"string"))
      return fail(g->ctx, expr, "tls.recv_or requires i64, u64, i64, string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.recv_or %%%zu %%%zu %%%zu %%%zu))", t, hv, mv, tv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.close")) {
    if (len != 2) return fail(g->ctx, expr, "tls.close takes handle");
    const anl_sexpr *ht=NULL; size_t hv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !atom_is(ht,"i64")) return fail(g->ctx, expr, "tls.close requires i64");
    if (!emit_block_line(g, "(tls.close %%%zu)", hv)) return false;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", t)) return false;
    *out_type = make_type_atom("unit"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.connect_ex")) {
    if (len != 7) return fail(g->ctx, expr, "tls.connect_ex takes host, port, timeout, ca_file, verify, alpn");
    const anl_sexpr *ts[6]; size_t vs[6];
    for (size_t i = 0; i < 6; ++i) {
      if (!lower_expr(g, items[i+1], &ts[i], &vs[i])) return false;
    }
    if (!atom_is(ts[0],"string") || !atom_is(ts[1],"u32") || !atom_is(ts[2],"i64") ||
        !atom_is(ts[3],"string") || !atom_is(ts[4],"bool") || !atom_is(ts[5],"string"))
      return fail(g->ctx, expr, "tls.connect_ex requires string, u32, i64, string, bool, string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.connect_ex %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, vs[0], vs[1], vs[2], vs[3], vs[4], vs[5])) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.listen_alpn")) {
    if (len != 7) return fail(g->ctx, expr, "tls.listen_alpn takes host, port, backlog, cert, key, alpn");
    const anl_sexpr *ts[6]; size_t vs[6];
    for (size_t i = 0; i < 6; ++i) {
      if (!lower_expr(g, items[i+1], &ts[i], &vs[i])) return false;
    }
    if (!atom_is(ts[0],"string") || !atom_is(ts[1],"u32") || !atom_is(ts[2],"u32") ||
        !atom_is(ts[3],"string") || !atom_is(ts[4],"string") || !atom_is(ts[5],"string"))
      return fail(g->ctx, expr, "tls.listen_alpn requires string, u32, u32, string, string, string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.listen_alpn %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, vs[0], vs[1], vs[2], vs[3], vs[4], vs[5])) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.listen_add_sni") || atom_is(head, "tls.server_ctx_add_sni")) {
    const char *op = atom_is(head, "tls.listen_add_sni") ? "tls.listen_add_sni"
                                                         : "tls.server_ctx_add_sni";
    if (len != 5) return fail(g->ctx, expr, "tls server add_sni takes handle, hostname, cert, key");
    const anl_sexpr *ts[4]; size_t vs[4];
    for (size_t i = 0; i < 4; ++i) {
      if (!lower_expr(g, items[i+1], &ts[i], &vs[i])) return false;
    }
    if (!atom_is(ts[0],"i64") || !atom_is(ts[1],"string") ||
        !atom_is(ts[2],"string") || !atom_is(ts[3],"string"))
      return fail(g->ctx, expr, "tls server add_sni requires i64, string, string, string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu %%%zu))",
                         t, op, vs[0], vs[1], vs[2], vs[3])) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.listen_set_client_ca") || atom_is(head, "tls.server_ctx_set_client_ca")) {
    const char *op = atom_is(head, "tls.listen_set_client_ca") ? "tls.listen_set_client_ca"
                                                               : "tls.server_ctx_set_client_ca";
    if (len != 4) return fail(g->ctx, expr, "tls server set_client_ca takes handle, ca_file, require");
    const anl_sexpr *ts[3]; size_t vs[3];
    for (size_t i = 0; i < 3; ++i) {
      if (!lower_expr(g, items[i+1], &ts[i], &vs[i])) return false;
    }
    if (!atom_is(ts[0],"i64") || !atom_is(ts[1],"string") || !atom_is(ts[2],"bool"))
      return fail(g->ctx, expr, "tls server set_client_ca requires i64, string, bool");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu))",
                         t, op, vs[0], vs[1], vs[2])) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.query_string") || atom_is(head, "tls.query_int")) {
    const bool is_str = atom_is(head, "tls.query_string");
    if (len != 5) return fail(g->ctx, expr, "tls.query_* takes handle, kind, field, fallback");
    const anl_sexpr *ts[4]; size_t vs[4];
    for (size_t i = 0; i < 4; ++i) {
      if (!lower_expr(g, items[i+1], &ts[i], &vs[i])) return false;
    }
    if (!atom_is(ts[0],"i64") || !atom_is(ts[1],"u32") || !atom_is(ts[2],"u32") ||
        !atom_is(ts[3], is_str ? "string" : "i64"))
      return fail(g->ctx, expr, "tls.query_* requires i64, u32, u32, fallback");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu %%%zu))", t,
                         is_str ? "tls.query_string" : "tls.query_int",
                         vs[0], vs[1], vs[2], vs[3])) return false;
    *out_type = make_type_atom(is_str ? "string" : "i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.x509_parse")) {
    if (len != 3) return fail(g->ctx, expr, "tls.x509_parse takes data and format");
    const anl_sexpr *dt=NULL,*ft=NULL; size_t dv=0,fv=0;
    if (!lower_expr(g,items[1],&dt,&dv) || !lower_expr(g,items[2],&ft,&fv) ||
        !atom_is(dt,"string") || !atom_is(ft,"u32"))
      return fail(g->ctx, expr, "tls.x509_parse requires string and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.x509_parse %%%zu %%%zu))", t, dv, fv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.x509_free")) {
    if (len != 2) return fail(g->ctx, expr, "tls.x509_free takes handle");
    const anl_sexpr *ht=NULL; size_t hv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !atom_is(ht,"i64")) return fail(g->ctx, expr, "tls.x509_free requires i64");
    if (!emit_block_line(g, "(tls.x509_free %%%zu)", hv)) return false;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", t)) return false;
    *out_type = make_type_atom("unit"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.x509_verify")) {
    if (len != 7) return fail(g->ctx, expr, "tls.x509_verify takes leaf, leaf_fmt, ca, ca_fmt, hostname, unix_time");
    const anl_sexpr *ts[6]; size_t vs[6];
    for (size_t i = 0; i < 6; ++i) {
      if (!lower_expr(g, items[i+1], &ts[i], &vs[i])) return false;
    }
    if (!atom_is(ts[0],"string") || !atom_is(ts[1],"u32") || !atom_is(ts[2],"string") ||
        !atom_is(ts[3],"u32") || !atom_is(ts[4],"string") || !atom_is(ts[5],"i64"))
      return fail(g->ctx, expr, "tls.x509_verify requires string, u32, string, u32, string, i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.x509_verify %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, vs[0], vs[1], vs[2], vs[3], vs[4], vs[5])) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.last_error")) {
    if (len != 1) return fail(g->ctx, expr, "tls.last_error takes no arguments");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.last_error))", t)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.connect_session")) {
    if (len != 8) return fail(g->ctx, expr, "tls.connect_session takes host, port, timeout, ca_file, verify, alpn, ticket");
    const anl_sexpr *ts[7]; size_t vs[7];
    for (size_t i = 0; i < 7; ++i) {
      if (!lower_expr(g, items[i+1], &ts[i], &vs[i])) return false;
    }
    if (!atom_is(ts[0],"string") || !atom_is(ts[1],"u32") || !atom_is(ts[2],"i64") ||
        !atom_is(ts[3],"string") || !atom_is(ts[4],"bool") || !atom_is(ts[5],"string") ||
        !atom_is(ts[6],"string"))
      return fail(g->ctx, expr, "tls.connect_session requires string, u32, i64, string, bool, string, string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.connect_session %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, vs[0], vs[1], vs[2], vs[3], vs[4], vs[5], vs[6])) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.client_new")) {
    if (len != 5) return fail(g->ctx, expr, "tls.client_new takes host, ca_file, verify, alpn");
    const anl_sexpr *ts[4]; size_t vs[4];
    for (size_t i = 0; i < 4; ++i) {
      if (!lower_expr(g, items[i+1], &ts[i], &vs[i])) return false;
    }
    if (!atom_is(ts[0],"string") || !atom_is(ts[1],"string") ||
        !atom_is(ts[2],"bool") || !atom_is(ts[3],"string"))
      return fail(g->ctx, expr, "tls.client_new requires string, string, bool, string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.client_new %%%zu %%%zu %%%zu %%%zu))",
                         t, vs[0], vs[1], vs[2], vs[3])) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.server_ctx_new")) {
    if (len != 4) return fail(g->ctx, expr, "tls.server_ctx_new takes cert, key, alpn");
    const anl_sexpr *ts[3]; size_t vs[3];
    for (size_t i = 0; i < 3; ++i) {
      if (!lower_expr(g, items[i+1], &ts[i], &vs[i])) return false;
    }
    if (!atom_is(ts[0],"string") || !atom_is(ts[1],"string") || !atom_is(ts[2],"string"))
      return fail(g->ctx, expr, "tls.server_ctx_new requires string, string, string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.server_ctx_new %%%zu %%%zu %%%zu))",
                         t, vs[0], vs[1], vs[2])) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.server_ctx_free")) {
    if (len != 2) return fail(g->ctx, expr, "tls.server_ctx_free takes server context");
    const anl_sexpr *ct=NULL; size_t cv=0;
    if (!lower_expr(g,items[1],&ct,&cv) || !atom_is(ct,"i64"))
      return fail(g->ctx, expr, "tls.server_ctx_free requires i64");
    if (!emit_block_line(g, "(tls.server_ctx_free %%%zu)", cv)) return false;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", t)) return false;
    *out_type = make_type_atom("unit"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.server_new")) {
    if (len != 2) return fail(g->ctx, expr, "tls.server_new takes server context");
    const anl_sexpr *ct=NULL; size_t cv=0;
    if (!lower_expr(g,items[1],&ct,&cv) || !atom_is(ct,"i64"))
      return fail(g->ctx, expr, "tls.server_new requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.server_new %%%zu))", t, cv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.handshake_step") || atom_is(head, "tls.read_step") || atom_is(head, "tls.write_step")) {
    const char *op = atom_is(head, "tls.handshake_step") ? "tls.handshake_step" :
                     atom_is(head, "tls.read_step") ? "tls.read_step" : "tls.write_step";
    if (len != 3) return fail(g->ctx, expr, "tls step takes handle and string");
    const anl_sexpr *ht=NULL,*dt=NULL; size_t hv=0,dv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&dt,&dv) ||
        !atom_is(ht,"i64") || !atom_is(dt,"string"))
      return fail(g->ctx, expr, "tls step requires i64 and string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, hv, dv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.take_out") || atom_is(head, "tls.session_ticket")) {
    const char *op = atom_is(head, "tls.take_out") ? "tls.take_out" : "tls.session_ticket";
    if (len != 2) return fail(g->ctx, expr, "tls string query takes handle");
    const anl_sexpr *ht=NULL; size_t hv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !atom_is(ht,"i64"))
      return fail(g->ctx, expr, "tls string query requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, hv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.handshake_done") || atom_is(head, "tls.deadline_remaining")) {
    const char *op = atom_is(head, "tls.handshake_done") ? "tls.handshake_done" : "tls.deadline_remaining";
    if (len != 2) return fail(g->ctx, expr, "tls int query takes handle");
    const anl_sexpr *ht=NULL; size_t hv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !atom_is(ht,"i64"))
      return fail(g->ctx, expr, "tls int query requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, hv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.set_deadline")) {
    if (len != 3) return fail(g->ctx, expr, "tls.set_deadline takes handle and timeout");
    const anl_sexpr *ht=NULL,*tt=NULL; size_t hv=0,tv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&tt,&tv) ||
        !atom_is(ht,"i64") || !atom_is(tt,"i64"))
      return fail(g->ctx, expr, "tls.set_deadline requires i64 and i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.set_deadline %%%zu %%%zu))", t, hv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "tls.session_set")) {
    if (len != 3) return fail(g->ctx, expr, "tls.session_set takes handle and ticket");
    const anl_sexpr *ht=NULL,*tt=NULL; size_t hv=0,tv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&tt,&tv) ||
        !atom_is(ht,"i64") || !atom_is(tt,"string"))
      return fail(g->ctx, expr, "tls.session_set requires i64 and string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (tls.session_set %%%zu %%%zu))", t, hv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "math.sin") || atom_is(head, "math.cos") || atom_is(head, "math.tan") ||
      atom_is(head, "math.exp") || atom_is(head, "math.log") || atom_is(head, "math.log10")) {
    if (len != 2) return fail(g->ctx, expr, "math op takes f64");
    const anl_sexpr *xt=NULL; size_t xv=0;
    if (!lower_expr(g,items[1],&xt,&xv) || !atom_is(xt,"f64")) return fail(g->ctx, expr, "math op requires f64");
    const char *op = atom_is(head,"math.sin") ? "math.sin" : atom_is(head,"math.cos") ? "math.cos" :
                     atom_is(head,"math.tan") ? "math.tan" : atom_is(head,"math.exp") ? "math.exp" :
                     atom_is(head,"math.log") ? "math.log" : "math.log10";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, xv)) return false;
    *out_type = make_type_atom("f64"); *out_temp = t; return true;
  }
  if (atom_is(head, "math.atan2") || atom_is(head, "math.pow")) {
    if (len != 3) return fail(g->ctx, expr, "math binary op takes two f64");
    const anl_sexpr *xt=NULL,*yt=NULL; size_t xv=0,yv=0;
    if (!lower_expr(g,items[1],&xt,&xv) || !lower_expr(g,items[2],&yt,&yv) || !atom_is(xt,"f64") || !atom_is(yt,"f64"))
      return fail(g->ctx, expr, "math binary op requires f64");
    const char *op = atom_is(head,"math.atan2") ? "math.atan2" : "math.pow";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, xv, yv)) return false;
    *out_type = make_type_atom("f64"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.tcp_connect") || atom_is(head, "net.tcp_listen")) {
    const bool listen = atom_is(head, "net.tcp_listen");
    if (len != 4) return fail(g->ctx, expr, "net endpoint op takes 3 args");
    const anl_sexpr *ht=NULL,*pt=NULL,*tt=NULL; size_t hv=0,pv=0,tv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&pt,&pv) || !lower_expr(g,items[3],&tt,&tv) ||
        !atom_is(ht,"string") || !atom_is(pt,"u32") || !atom_is(tt, listen ? "u32" : "i64"))
      return fail(g->ctx, expr, "bad net endpoint arguments");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu))", t, listen ? "net.tcp_listen" : "net.tcp_connect", hv, pv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.tcp_accept") || atom_is(head, "net.local_port")) {
    if (atom_is(head, "net.tcp_accept")) {
      if (len != 3) return fail(g->ctx, expr, "net.tcp_accept takes handle and timeout");
      const anl_sexpr *ht=NULL,*tt=NULL; size_t hv=0,tv=0;
      if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&tt,&tv) || !atom_is(ht,"i64") || !atom_is(tt,"i64"))
        return fail(g->ctx, expr, "net.tcp_accept requires i64 handle and timeout");
      const size_t t = g->temp_counter++;
      if (!emit_block_line(g, "(let %%%zu (net.tcp_accept %%%zu %%%zu))", t, hv, tv)) return false;
      *out_type = make_type_atom("i64"); *out_temp = t; return true;
    }
    if (len != 2) return fail(g->ctx, expr, "net.local_port takes handle");
    const anl_sexpr *ht=NULL; size_t hv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !atom_is(ht,"i64")) return fail(g->ctx, expr, "net.local_port requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (net.local_port %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.send")) {
    if (len != 4) return fail(g->ctx, expr, "net.send takes handle, data, timeout");
    const anl_sexpr *ht=NULL,*dt=NULL,*tt=NULL; size_t hv=0,dv=0,tv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&dt,&dv) || !lower_expr(g,items[3],&tt,&tv) ||
        !atom_is(ht,"i64") || !atom_is(dt,"string") || !atom_is(tt,"i64"))
      return fail(g->ctx, expr, "net.send requires i64, string, i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (net.send %%%zu %%%zu %%%zu))", t, hv, dv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.recv_or")) {
    if (len != 5) return fail(g->ctx, expr, "net.recv_or takes handle, max_len, timeout, fallback");
    const anl_sexpr *ht=NULL,*mt=NULL,*tt=NULL,*ft=NULL; size_t hv=0,mv=0,tv=0,fv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&mt,&mv) || !lower_expr(g,items[3],&tt,&tv) || !lower_expr(g,items[4],&ft,&fv) ||
        !atom_is(ht,"i64") || !atom_is(mt,"u64") || !atom_is(tt,"i64") || !atom_is(ft,"string"))
      return fail(g->ctx, expr, "net.recv_or requires i64, u64, i64, string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (net.recv_or %%%zu %%%zu %%%zu %%%zu))", t, hv, mv, tv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.wait_read") || atom_is(head, "net.wait_write")) {
    if (len != 3) return fail(g->ctx, expr, "net.wait takes handle and timeout");
    const anl_sexpr *ht=NULL,*tt=NULL; size_t hv=0,tv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !lower_expr(g,items[2],&tt,&tv) || !atom_is(ht,"i64") || !atom_is(tt,"i64"))
      return fail(g->ctx, expr, "net.wait requires i64 handle and timeout");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, atom_is(head,"net.wait_read") ? "net.wait_read" : "net.wait_write", hv, tv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.close")) {
    if (len != 2) return fail(g->ctx, expr, "net.close takes handle");
    const anl_sexpr *ht=NULL; size_t hv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !atom_is(ht,"i64")) return fail(g->ctx, expr, "net.close requires i64");
    if (!emit_block_line(g, "(net.close %%%zu)", hv)) return false;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", t)) return false;
    *out_type = make_type_atom("unit"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.fd")) {
    if (len != 2) return fail(g->ctx, expr, "net.fd takes handle");
    const anl_sexpr *ht=NULL; size_t hv=0;
    if (!lower_expr(g,items[1],&ht,&hv) || !atom_is(ht,"i64")) return fail(g->ctx, expr, "net.fd requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (net.fd %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "net.wrap_fd")) {
    if (len != 2) return fail(g->ctx, expr, "net.wrap_fd takes fd");
    const anl_sexpr *ft=NULL; size_t fv=0;
    if (!lower_expr(g,items[1],&ft,&fv) || !atom_is(ft,"i64")) return fail(g->ctx, expr, "net.wrap_fd requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (net.wrap_fd %%%zu))", t, fv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "backend.name")) {
    if (len != 2) return fail(g->ctx, expr, "backend.name takes provider");
    const anl_sexpr *pt = NULL; size_t pv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !atom_is(pt, "string")) return fail(g->ctx, expr, "backend.name requires string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (backend.name %%%zu))", t, pv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "backend.is")) {
    if (len != 3) return fail(g->ctx, expr, "backend.is takes provider and name");
    const anl_sexpr *pt = NULL, *nt = NULL; size_t pv = 0, nv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !lower_expr(g, items[2], &nt, &nv) ||
        !atom_is(pt, "string") || !atom_is(nt, "string")) return fail(g->ctx, expr, "backend.is requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (backend.is %%%zu %%%zu))", t, pv, nv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.pbkdf2_sha256_hex_or")) {
    if (len != 6) return fail(g->ctx, expr, "crypto.pbkdf2_sha256_hex_or takes password, salt, iterations, out_len, fallback");
    const anl_sexpr *pt=NULL,*st=NULL,*it=NULL,*ot=NULL,*ft=NULL; size_t pv=0,sv=0,iv=0,ov=0,fv=0;
    if (!lower_expr(g,items[1],&pt,&pv) || !lower_expr(g,items[2],&st,&sv) || !lower_expr(g,items[3],&it,&iv) ||
        !lower_expr(g,items[4],&ot,&ov) || !lower_expr(g,items[5],&ft,&fv) ||
        !atom_is(pt,"string") || !atom_is(st,"string") || !atom_is(it,"u32") || !atom_is(ot,"u32") || !atom_is(ft,"string"))
      return fail(g->ctx, expr, "crypto.pbkdf2_sha256_hex_or requires string, string, u32, u32, string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (crypto.pbkdf2_sha256_hex_or %%%zu %%%zu %%%zu %%%zu %%%zu))", t, pv, sv, iv, ov, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.aes_gcm_encrypt_or") || atom_is(head, "crypto.aes_gcm_decrypt_or")) {
    if (len != 6) return fail(g->ctx, expr, "crypto aead op takes key, nonce, data, aad, fallback");
    const anl_sexpr *ts[5]; size_t vs[5];
    for (size_t i = 0; i < 5; ++i) {
      if (!lower_expr(g, items[i + 1], &ts[i], &vs[i]) || !atom_is(ts[i], "string"))
        return fail(g->ctx, expr, "crypto aead op requires strings");
    }
    const size_t t = g->temp_counter++;
    const char *op = atom_is(head, "crypto.aes_gcm_encrypt_or") ? "crypto.aes_gcm_encrypt_or" : "crypto.aes_gcm_decrypt_or";
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu %%%zu %%%zu))", t, op, vs[0], vs[1], vs[2], vs[3], vs[4])) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.sha512_hex_or") || atom_is(head, "crypto.sha384_hex_or")) {
    if (len != 3) return fail(g->ctx, expr, "crypto digest op takes data and fallback");
    const anl_sexpr *dt=NULL,*ft=NULL; size_t dv=0,fv=0;
    if (!lower_expr(g,items[1],&dt,&dv) || !lower_expr(g,items[2],&ft,&fv) ||
        !atom_is(dt,"string") || !atom_is(ft,"string")) return fail(g->ctx, expr, "crypto digest op requires strings");
    const size_t t = g->temp_counter++;
    const char *op = atom_is(head,"crypto.sha512_hex_or") ? "crypto.sha512_hex_or" : "crypto.sha384_hex_or";
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, dv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.hmac_sha512_hex_or")) {
    if (len != 4) return fail(g->ctx, expr, "crypto hmac op takes key, message, fallback");
    const anl_sexpr *kt=NULL,*mt=NULL,*ft=NULL; size_t kv=0,mv=0,fv=0;
    if (!lower_expr(g,items[1],&kt,&kv) || !lower_expr(g,items[2],&mt,&mv) || !lower_expr(g,items[3],&ft,&fv) ||
        !atom_is(kt,"string") || !atom_is(mt,"string") || !atom_is(ft,"string")) return fail(g->ctx, expr, "crypto hmac op requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (crypto.hmac_sha512_hex_or %%%zu %%%zu %%%zu))", t, kv, mv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.sha256_hex_or")) {
    if (len != 3) return fail(g->ctx, expr, "crypto.sha256_hex_or takes data and fallback");
    const anl_sexpr *dt = NULL, *ft = NULL; size_t dv = 0, fv = 0;
    if (!lower_expr(g, items[1], &dt, &dv) || !lower_expr(g, items[2], &ft, &fv) ||
        !atom_is(dt, "string") || !atom_is(ft, "string")) return fail(g->ctx, expr, "crypto.sha256_hex_or requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (crypto.sha256_hex_or %%%zu %%%zu))", t, dv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.hmac_sha256_hex_or")) {
    if (len != 4) return fail(g->ctx, expr, "crypto.hmac_sha256_hex_or takes key, message, fallback");
    const anl_sexpr *kt = NULL, *mt = NULL, *ft = NULL; size_t kv = 0, mv = 0, fv = 0;
    if (!lower_expr(g, items[1], &kt, &kv) || !lower_expr(g, items[2], &mt, &mv) || !lower_expr(g, items[3], &ft, &fv) ||
        !atom_is(kt, "string") || !atom_is(mt, "string") || !atom_is(ft, "string"))
      return fail(g->ctx, expr, "crypto.hmac_sha256_hex_or requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (crypto.hmac_sha256_hex_or %%%zu %%%zu %%%zu))", t, kv, mv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.random_bytes_or")) {
    if (len != 3) return fail(g->ctx, expr, "crypto.random_bytes_or takes len and fallback");
    const anl_sexpr *nt = NULL, *ft = NULL; size_t nv = 0, fv = 0;
    if (!lower_expr(g, items[1], &nt, &nv) || !lower_expr(g, items[2], &ft, &fv) || !atom_is(nt, "u64") || !atom_is(ft, "string"))
      return fail(g->ctx, expr, "crypto.random_bytes_or requires u64 and string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (crypto.random_bytes_or %%%zu %%%zu))", t, nv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.sha1_hex_or")) {
    if (len != 3) return fail(g->ctx, expr, "crypto.sha1_hex_or takes data and fallback");
    const anl_sexpr *dt = NULL, *ft = NULL; size_t dv = 0, fv = 0;
    if (!lower_expr(g, items[1], &dt, &dv) || !lower_expr(g, items[2], &ft, &fv) ||
        !atom_is(dt, "string") || !atom_is(ft, "string"))
      return fail(g->ctx, expr, "crypto.sha1_hex_or requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (crypto.sha1_hex_or %%%zu %%%zu))", t, dv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.hmac_sha1_hex_or")) {
    if (len != 4) return fail(g->ctx, expr, "crypto.hmac_sha1_hex_or takes key, message, fallback");
    const anl_sexpr *kt = NULL, *mt = NULL, *ft = NULL; size_t kv = 0, mv = 0, fv = 0;
    if (!lower_expr(g, items[1], &kt, &kv) || !lower_expr(g, items[2], &mt, &mv) ||
        !lower_expr(g, items[3], &ft, &fv) ||
        !atom_is(kt, "string") || !atom_is(mt, "string") || !atom_is(ft, "string"))
      return fail(g->ctx, expr, "crypto.hmac_sha1_hex_or requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (crypto.hmac_sha1_hex_or %%%zu %%%zu %%%zu))", t, kv, mv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.chacha20_poly1305_encrypt_or") ||
      atom_is(head, "crypto.chacha20_poly1305_decrypt_or")) {
    if (len != 6) return fail(g->ctx, expr, "crypto chacha op takes key, nonce, data, aad, fallback");
    const anl_sexpr *ts[5]; size_t vs[5];
    for (size_t i = 0; i < 5; ++i) {
      if (!lower_expr(g, items[i + 1], &ts[i], &vs[i]) || !atom_is(ts[i], "string"))
        return fail(g->ctx, expr, "crypto chacha op requires strings");
    }
    const size_t t = g->temp_counter++;
    const char *op = atom_is(head, "crypto.chacha20_poly1305_encrypt_or")
        ? "crypto.chacha20_poly1305_encrypt_or" : "crypto.chacha20_poly1305_decrypt_or";
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, op, vs[0], vs[1], vs[2], vs[3], vs[4])) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.hkdf_sha256_or") || atom_is(head, "crypto.hkdf_sha512_or")) {
    if (len != 6) return fail(g->ctx, expr, "crypto hkdf op takes ikm, salt, info, out_len, fallback");
    const anl_sexpr *ts[5]; size_t vs[5];
    for (size_t i = 0; i < 5; ++i) {
      if (!lower_expr(g, items[i + 1], &ts[i], &vs[i])) return false;
    }
    if (!atom_is(ts[0], "string") || !atom_is(ts[1], "string") ||
        !atom_is(ts[2], "string") || !atom_is(ts[3], "u32") ||
        !atom_is(ts[4], "string"))
      return fail(g->ctx, expr, "crypto hkdf op requires string, string, string, u32, string");
    const size_t t = g->temp_counter++;
    const char *op = atom_is(head, "crypto.hkdf_sha256_or")
        ? "crypto.hkdf_sha256_or" : "crypto.hkdf_sha512_or";
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, op, vs[0], vs[1], vs[2], vs[3], vs[4])) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.ct_equal")) {
    if (len != 3) return fail(g->ctx, expr, "crypto.ct_equal takes two strings");
    const anl_sexpr *at = NULL, *bt = NULL; size_t av = 0, bv = 0;
    if (!lower_expr(g, items[1], &at, &av) || !lower_expr(g, items[2], &bt, &bv) ||
        !atom_is(at, "string") || !atom_is(bt, "string"))
      return fail(g->ctx, expr, "crypto.ct_equal requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (crypto.ct_equal %%%zu %%%zu))", t, av, bv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.ed25519_keygen") || atom_is(head, "crypto.x25519_keygen")) {
    if (len != 1) return fail(g->ctx, expr, "crypto keygen takes no arguments");
    const char *op = atom_is(head, "crypto.ed25519_keygen") ? "crypto.ed25519_keygen" : "crypto.x25519_keygen";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s))", t, op)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.ed25519_key_from_seed") || atom_is(head, "crypto.x25519_key_from_secret")) {
    if (len != 2) return fail(g->ctx, expr, "crypto key import takes string");
    const anl_sexpr *st = NULL; size_t sv = 0;
    if (!lower_expr(g, items[1], &st, &sv) || !atom_is(st, "string"))
      return fail(g->ctx, expr, "crypto key import requires string");
    const char *op = atom_is(head, "crypto.ed25519_key_from_seed") ? "crypto.ed25519_key_from_seed" : "crypto.x25519_key_from_secret";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, sv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.ed25519_public_key_or") || atom_is(head, "crypto.x25519_public_key_or")) {
    if (len != 3) return fail(g->ctx, expr, "crypto public key takes handle and fallback");
    const anl_sexpr *ht = NULL, *ft = NULL; size_t hv = 0, fv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ft, &fv) ||
        !atom_is(ht, "i64") || !atom_is(ft, "string"))
      return fail(g->ctx, expr, "crypto public key requires i64 and string");
    const char *op = atom_is(head, "crypto.ed25519_public_key_or") ? "crypto.ed25519_public_key_or" : "crypto.x25519_public_key_or";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, hv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.ed25519_sign_or") || atom_is(head, "crypto.x25519_shared_secret_or")) {
    if (len != 4) return fail(g->ctx, expr, "crypto key op takes handle, string, fallback");
    const anl_sexpr *ht = NULL, *mt = NULL, *ft = NULL; size_t hv = 0, mv = 0, fv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &mt, &mv) ||
        !lower_expr(g, items[3], &ft, &fv) || !atom_is(ht, "i64") ||
        !atom_is(mt, "string") || !atom_is(ft, "string"))
      return fail(g->ctx, expr, "crypto key op requires i64, string, string");
    const char *op = atom_is(head, "crypto.ed25519_sign_or") ? "crypto.ed25519_sign_or" : "crypto.x25519_shared_secret_or";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu))", t, op, hv, mv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.ed25519_verify")) {
    if (len != 4) return fail(g->ctx, expr, "crypto.ed25519_verify takes public key, message, signature");
    const anl_sexpr *ts[3]; size_t vs[3];
    for (size_t i = 0; i < 3; ++i) {
      if (!lower_expr(g, items[i + 1], &ts[i], &vs[i]) || !atom_is(ts[i], "string"))
        return fail(g->ctx, expr, "crypto.ed25519_verify requires strings");
    }
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (crypto.ed25519_verify %%%zu %%%zu %%%zu))", t, vs[0], vs[1], vs[2])) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "crypto.ed25519_free") || atom_is(head, "crypto.x25519_free")) {
    if (len != 2) return fail(g->ctx, expr, "crypto key free takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail(g->ctx, expr, "crypto key free requires i64");
    const char *op = atom_is(head, "crypto.ed25519_free") ? "crypto.ed25519_free" : "crypto.x25519_free";
    if (!emit_block_line(g, "(%s %%%zu)", op, hv)) return false;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", t)) return false;
    *out_type = make_type_atom("unit"); *out_temp = t; return true;
  }
  if (atom_is(head, "regex.compile")) {
    if (len != 2) return fail(g->ctx, expr, "regex.compile takes string");
    const anl_sexpr *pt = NULL; size_t pv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !atom_is(pt, "string")) return fail(g->ctx, expr, "regex.compile requires string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (regex.compile %%%zu))", t, pv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "regex.match")) {
    if (len != 3) return fail(g->ctx, expr, "regex.match takes handle and string");
    const anl_sexpr *ht = NULL, *st = NULL; size_t hv = 0, sv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &st, &sv) ||
        !atom_is(ht, "i64") || !atom_is(st, "string")) return fail(g->ctx, expr, "regex.match requires i64 and string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (regex.match %%%zu %%%zu))", t, hv, sv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "regex.match_span")) {
    if (len != 4) return fail(g->ctx, expr, "regex.match_span takes handle, string, part");
    const anl_sexpr *ht = NULL, *st = NULL, *pt = NULL; size_t hv = 0, sv = 0, pv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &st, &sv) ||
        !lower_expr(g, items[3], &pt, &pv) ||
        !atom_is(ht, "i64") || !atom_is(st, "string") || !atom_is(pt, "i64"))
      return fail(g->ctx, expr, "regex.match_span requires i64, string, i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (regex.match_span %%%zu %%%zu %%%zu))", t, hv, sv, pv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "regex.free")) {
    if (len != 2) return fail(g->ctx, expr, "regex.free takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64")) return fail(g->ctx, expr, "regex.free requires i64");
    if (!emit_block_line(g, "(regex.free %%%zu)", hv)) return false;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", t)) return false;
    *out_type = make_type_atom("unit"); *out_temp = t; return true;
  }
  if (atom_is(head, "zlib.compress_or") || atom_is(head, "zlib.decompress_or") || atom_is(head, "zlib.gzip_compress_or") || atom_is(head, "zlib.gzip_decompress_or")) {
    if (len != 4) return fail(g->ctx, expr, "zlib op takes data, param, fallback");
    const anl_sexpr *dt = NULL, *pt = NULL, *ft = NULL; size_t dv = 0, pv = 0, fv = 0;
    if (!lower_expr(g, items[1], &dt, &dv) || !lower_expr(g, items[2], &pt, &pv) || !lower_expr(g, items[3], &ft, &fv)) return false;
    if (!atom_is(dt, "string") || !atom_is(ft, "string")) return fail(g->ctx, expr, "zlib op requires string data and fallback");
    const char *op = (atom_is(head, "zlib.compress_or") || atom_is(head, "zlib.gzip_compress_or")) ? (atom_is(head, "zlib.gzip_compress_or") ? "zlib.gzip_compress_or" : "zlib.compress_or") : (atom_is(head, "zlib.gzip_decompress_or") ? "zlib.gzip_decompress_or" : "zlib.decompress_or");
    const char *want = (atom_is(head, "zlib.compress_or") || atom_is(head, "zlib.gzip_compress_or")) ? "i64" : "u64";
    if (!atom_is(pt, want)) return fail(g->ctx, expr, "zlib op param type mismatch");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu))", t, op, dv, pv, fv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "time.unix_s")) {
    if (len != 1) return fail(g->ctx, expr, "time.unix_s takes no operands");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (time.unix_s))", t)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "time.monotonic_ns")) {
    if (len != 1) return fail(g->ctx, expr, "time.monotonic_ns takes no operands");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (time.monotonic_ns))", t)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "time.sleep_ms")) {
    if (len != 2) return fail(g->ctx, expr, "time.sleep_ms takes u64");
    const anl_sexpr *nt = NULL; size_t nv = 0;
    if (!lower_expr(g, items[1], &nt, &nv) || !atom_is(nt, "u64")) return fail(g->ctx, expr, "time.sleep_ms requires u64");
    if (!emit_block_line(g, "(time.sleep_ms %%%zu)", nv)) return false;
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", t)) return false;
    *out_type = make_type_atom("unit"); *out_temp = t; return true;
  }
  if (atom_is(head, "time.local_offset_minutes")) {
    if (len != 3) return fail(g->ctx, expr, "time.local_offset_minutes takes unix seconds and fallback");
    const anl_sexpr *tt = NULL, *ft = NULL; size_t tv = 0, fv = 0;
    if (!lower_expr(g, items[1], &tt, &tv) || !lower_expr(g, items[2], &ft, &fv) ||
        !atom_is(tt, "i64") || !atom_is(ft, "i64"))
      return fail(g->ctx, expr, "time.local_offset_minutes requires i64 and i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (time.local_offset_minutes %%%zu %%%zu))", t, tv, fv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.epoll_create") || atom_is(head, "os.eventfd_create")) {
    if (len != 1) return fail(g->ctx, expr, "os creation op takes no operands");
    const char *op = atom_is(head, "os.epoll_create") ? "os.epoll_create" : "os.eventfd_create";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s))", t, op)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.errno")) {
    if (len != 1) return fail(g->ctx, expr, "os.errno takes no operands");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.errno))", t)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.set_errno")) {
    if (len != 2) return fail(g->ctx, expr, "os.set_errno takes value");
    const anl_sexpr *vt = NULL; size_t vv = 0;
    if (!lower_expr(g, items[1], &vt, &vv) || !atom_is(vt, "i64"))
      return fail(g->ctx, expr, "os.set_errno requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.set_errno %%%zu))", t, vv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.epoll_add") || atom_is(head, "os.epoll_mod")) {
    if (len != 5) return fail(g->ctx, expr, "os.epoll_add/mod takes epfd, fd, events, token");
    const anl_sexpr *et = NULL, *ft = NULL, *evt = NULL, *tt = NULL;
    size_t epv = 0, fv = 0, evv = 0, tv = 0;
    if (!lower_expr(g, items[1], &et, &epv) || !lower_expr(g, items[2], &ft, &fv) ||
        !lower_expr(g, items[3], &evt, &evv) || !lower_expr(g, items[4], &tt, &tv) ||
        !atom_is(et, "i64") || !atom_is(ft, "i64") ||
        !atom_is(evt, "u32") || !atom_is(tt, "u64"))
      return fail(g->ctx, expr, "os.epoll_add/mod requires i64, i64, u32, u64");
    const char *op = atom_is(head, "os.epoll_add") ? "os.epoll_add" : "os.epoll_mod";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu %%%zu))", t, op, epv, fv, evv, tv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.epoll_del") || atom_is(head, "os.epoll_wait")) {
    if (len != 3) return fail(g->ctx, expr, "os.epoll_del/wait takes epfd and i64");
    const anl_sexpr *et = NULL, *xt = NULL;
    size_t epv = 0, xv = 0;
    if (!lower_expr(g, items[1], &et, &epv) || !lower_expr(g, items[2], &xt, &xv) ||
        !atom_is(et, "i64") || !atom_is(xt, "i64"))
      return fail(g->ctx, expr, "os.epoll_del/wait requires i64, i64");
    const char *op = atom_is(head, "os.epoll_del") ? "os.epoll_del" : "os.epoll_wait";
    const char *rt = atom_is(head, "os.epoll_del") ? "bool" : "i64";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, epv, xv)) return false;
    *out_type = make_type_atom(rt); *out_temp = t; return true;
  }
  if (atom_is(head, "os.epoll_event_token") || atom_is(head, "os.epoll_event_events")) {
    if (len != 2) return fail(g->ctx, expr, "os.epoll_event_* takes u64 index");
    const anl_sexpr *it = NULL; size_t iv = 0;
    if (!lower_expr(g, items[1], &it, &iv) || !atom_is(it, "u64"))
      return fail(g->ctx, expr, "os.epoll_event_* requires u64");
    const char *op = atom_is(head, "os.epoll_event_token") ? "os.epoll_event_token" : "os.epoll_event_events";
    const char *rt = atom_is(head, "os.epoll_event_token") ? "u64" : "u32";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, iv)) return false;
    *out_type = make_type_atom(rt); *out_temp = t; return true;
  }
  if (atom_is(head, "os.eventfd_signal")) {
    if (len != 3) return fail(g->ctx, expr, "os.eventfd_signal takes fd and value");
    const anl_sexpr *ft = NULL, *vt = NULL; size_t fv = 0, vv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &vt, &vv) ||
        !atom_is(ft, "i64") || !atom_is(vt, "u64"))
      return fail(g->ctx, expr, "os.eventfd_signal requires i64, u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.eventfd_signal %%%zu %%%zu))", t, fv, vv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.eventfd_drain")) {
    if (len != 2) return fail(g->ctx, expr, "os.eventfd_drain takes fd");
    const anl_sexpr *ft = NULL; size_t fv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !atom_is(ft, "i64"))
      return fail(g->ctx, expr, "os.eventfd_drain requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.eventfd_drain %%%zu))", t, fv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.fd_close") || atom_is(head, "os.fd_set_nonblock")) {
    if (len != 2) return fail(g->ctx, expr, "os fd op takes fd");
    const anl_sexpr *ft = NULL; size_t fv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !atom_is(ft, "i64"))
      return fail(g->ctx, expr, "os fd op requires i64");
    const char *op = atom_is(head, "os.fd_close") ? "os.fd_close" : "os.fd_set_nonblock";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, fv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.read") || atom_is(head, "os.recv")) {
    if (len != 3) return fail(g->ctx, expr, "os read/recv takes fd and max_len");
    const anl_sexpr *ft = NULL, *mt = NULL; size_t fv = 0, mv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &mt, &mv) ||
        !atom_is(ft, "i64") || !atom_is(mt, "u64"))
      return fail(g->ctx, expr, "os read/recv requires i64 fd and u64 max_len");
    const char *op = atom_is(head, "os.read") ? "os.read" : "os.recv";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, fv, mv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.write") || atom_is(head, "os.send")) {
    if (len != 3) return fail(g->ctx, expr, "os write/send takes fd and data");
    const anl_sexpr *ft = NULL, *dt = NULL; size_t fv = 0, dv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &dt, &dv) ||
        !atom_is(ft, "i64") || !atom_is(dt, "string"))
      return fail(g->ctx, expr, "os write/send requires i64 fd and string");
    const char *op = atom_is(head, "os.write") ? "os.write" : "os.send";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, fv, dv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.read_into") || atom_is(head, "os.write_from") ||
      atom_is(head, "os.recv_into") || atom_is(head, "os.send_from") ||
      atom_is(head, "os.recvfrom_v4_into")) {
    if (len != 5)
      return fail(g->ctx, expr, "os zero-copy I/O takes fd, handle, off, len");
    const anl_sexpr *ft = NULL, *ht = NULL, *ot = NULL, *lt = NULL;
    size_t fv = 0, hv = 0, ov = 0, lv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &ht, &hv) ||
        !lower_expr(g, items[3], &ot, &ov) || !lower_expr(g, items[4], &lt, &lv))
      return false;
    if (!atom_is(ft, "i64") || !atom_is(ht, "i64") ||
        !atom_is(ot, "u64") || !atom_is(lt, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os zero-copy I/O requires i64 fd, i64 handle, u64 off, u64 len");
    const char *op = atom_is(head, "os.read_into") ? "os.read_into" :
                     atom_is(head, "os.write_from") ? "os.write_from" :
                     atom_is(head, "os.recv_into") ? "os.recv_into" :
                     atom_is(head, "os.send_from") ? "os.send_from"
                                                   : "os.recvfrom_v4_into";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu %%%zu))",
                         t, op, fv, hv, ov, lv))
      return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.file_open_read") || atom_is(head, "os.file_open_write") ||
      atom_is(head, "os.file_open_append")) {
    if (len != 2) return fail(g->ctx, expr, "os file open takes path");
    const anl_sexpr *pt = NULL; size_t pv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !atom_is(pt, "string"))
      return fail(g->ctx, expr, "os file open requires string");
    const char *op = atom_is(head, "os.file_open_read") ? "os.file_open_read" :
                     atom_is(head, "os.file_open_write") ? "os.file_open_write" :
                                                           "os.file_open_append";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, pv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.file_open_rw") || atom_is(head, "os.file_open_dir")) {
    if (len != 2) return fail(g->ctx, expr, "os file open rw/dir takes path");
    const anl_sexpr *pt = NULL; size_t pv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !atom_is(pt, "string"))
      return fail(g->ctx, expr, "os file open rw/dir requires string");
    const char *op = atom_is(head, "os.file_open_rw") ? "os.file_open_rw" : "os.file_open_dir";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, pv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.file_open_exclusive")) {
    if (len != 3) return fail(g->ctx, expr, "os.file_open_exclusive takes path and mode");
    const anl_sexpr *pt = NULL, *mt = NULL; size_t pv = 0, mv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !lower_expr(g, items[2], &mt, &mv) ||
        !atom_is(pt, "string") || !atom_is(mt, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.file_open_exclusive requires string and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.file_open_exclusive %%%zu %%%zu))", t, pv, mv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.pread")) {
    if (len != 4) return fail(g->ctx, expr, "os.pread takes fd, offset, max_len");
    const anl_sexpr *ft = NULL, *ot = NULL, *mt = NULL; size_t fv = 0, ov = 0, mv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &mt, &mv) ||
        !atom_is(ft, "i64") || !atom_is(ot, "i64") || !atom_is(mt, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.pread requires i64 fd, i64 offset, u64 max_len");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.pread %%%zu %%%zu %%%zu))", t, fv, ov, mv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.pwrite")) {
    if (len != 4) return fail(g->ctx, expr, "os.pwrite takes fd, offset, data");
    const anl_sexpr *ft = NULL, *ot = NULL, *dt = NULL; size_t fv = 0, ov = 0, dv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &dt, &dv) ||
        !atom_is(ft, "i64") || !atom_is(ot, "i64") || !atom_is(dt, "string"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.pwrite requires i64 fd, i64 offset, string data");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.pwrite %%%zu %%%zu %%%zu))", t, fv, ov, dv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.ftruncate")) {
    if (len != 3) return fail(g->ctx, expr, "os.ftruncate takes fd and length");
    const anl_sexpr *ft = NULL, *lt = NULL; size_t fv = 0, lv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &lt, &lv) ||
        !atom_is(ft, "i64") || !atom_is(lt, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.ftruncate requires i64 fd and i64 length");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.ftruncate %%%zu %%%zu))", t, fv, lv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.truncate")) {
    if (len != 3) return fail(g->ctx, expr, "os.truncate takes path and length");
    const anl_sexpr *pt = NULL, *lt = NULL; size_t pv = 0, lv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !lower_expr(g, items[2], &lt, &lv) ||
        !atom_is(pt, "string") || !atom_is(lt, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.truncate requires string path and i64 length");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.truncate %%%zu %%%zu))", t, pv, lv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.fsync") || atom_is(head, "os.fdatasync")) {
    if (len != 2) return fail(g->ctx, expr, "os sync op takes fd");
    const anl_sexpr *ft = NULL; size_t fv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !atom_is(ft, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os sync op requires i64 fd");
    const char *op = atom_is(head, "os.fsync") ? "os.fsync" : "os.fdatasync";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, fv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.chmod")) {
    if (len != 3) return fail(g->ctx, expr, "os.chmod takes path and mode");
    const anl_sexpr *pt = NULL, *mt = NULL; size_t pv = 0, mv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !lower_expr(g, items[2], &mt, &mv) ||
        !atom_is(pt, "string") || !atom_is(mt, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.chmod requires string and u32");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.chmod %%%zu %%%zu))", t, pv, mv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.fchmod")) {
    if (len != 3) return fail(g->ctx, expr, "os.fchmod takes fd and mode");
    const anl_sexpr *ft = NULL, *mt = NULL; size_t fv = 0, mv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &mt, &mv) ||
        !atom_is(ft, "i64") || !atom_is(mt, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.fchmod requires i64 fd and u32 mode");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.fchmod %%%zu %%%zu))", t, fv, mv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.chown")) {
    if (len != 4) return fail(g->ctx, expr, "os.chown takes path, uid, gid");
    const anl_sexpr *pt = NULL, *ut = NULL, *gt = NULL; size_t pv = 0, uv = 0, gv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !lower_expr(g, items[2], &ut, &uv) ||
        !lower_expr(g, items[3], &gt, &gv) ||
        !atom_is(pt, "string") || !atom_is(ut, "i64") || !atom_is(gt, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.chown requires string, i64, i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.chown %%%zu %%%zu %%%zu))", t, pv, uv, gv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.fchown")) {
    if (len != 4) return fail(g->ctx, expr, "os.fchown takes fd, uid, gid");
    const anl_sexpr *ft = NULL, *ut = NULL, *gt = NULL; size_t fv = 0, uv = 0, gv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &ut, &uv) ||
        !lower_expr(g, items[3], &gt, &gv) ||
        !atom_is(ft, "i64") || !atom_is(ut, "i64") || !atom_is(gt, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.fchown requires i64, i64, i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.fchown %%%zu %%%zu %%%zu))", t, fv, uv, gv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.flock")) {
    if (len != 3) return fail(g->ctx, expr, "os.flock takes fd and op");
    const anl_sexpr *ft = NULL, *ot = NULL; size_t fv = 0, ov = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &ot, &ov) ||
        !atom_is(ft, "i64") || !atom_is(ot, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.flock requires i64 fd and u32 op");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.flock %%%zu %%%zu))", t, fv, ov)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.fcntl_lock")) {
    if (len != 7) return fail(g->ctx, expr, "os.fcntl_lock takes fd, cmd, kind, whence, start, len");
    const anl_sexpr *ft=NULL,*ct=NULL,*kt=NULL,*wt=NULL,*st=NULL,*lt=NULL;
    size_t fv=0,cv=0,kv=0,wv=0,sv=0,lv=0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &ct, &cv) ||
        !lower_expr(g, items[3], &kt, &kv) || !lower_expr(g, items[4], &wt, &wv) ||
        !lower_expr(g, items[5], &st, &sv) || !lower_expr(g, items[6], &lt, &lv) ||
        !atom_is(ft, "i64") || !atom_is(ct, "u32") || !atom_is(kt, "u32") ||
        !atom_is(wt, "u32") || !atom_is(st, "i64") || !atom_is(lt, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.fcntl_lock requires i64, u32, u32, u32, i64, i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.fcntl_lock %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, fv, cv, kv, wv, sv, lv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.seek")) {
    if (len != 4) return fail(g->ctx, expr, "os.seek takes fd, offset, whence");
    const anl_sexpr *ft = NULL, *ot = NULL, *wt = NULL; size_t fv = 0, ov = 0, wv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &wt, &wv) ||
        !atom_is(ft, "i64") || !atom_is(ot, "i64") || !atom_is(wt, "u32"))
      return fail(g->ctx, expr, "os.seek requires i64 fd, i64 offset, u32 whence");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.seek %%%zu %%%zu %%%zu))", t, fv, ov, wv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.socket_stream") || atom_is(head, "os.socket_dgram")) {
    if (len != 2) return fail(g->ctx, expr, "os socket op takes domain");
    const anl_sexpr *dt = NULL; size_t dv = 0;
    if (!lower_expr(g, items[1], &dt, &dv) || !atom_is(dt, "u32"))
      return fail(g->ctx, expr, "os socket op requires u32 domain");
    const char *op = atom_is(head, "os.socket_stream") ? "os.socket_stream" : "os.socket_dgram";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, dv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.bind_v4") || atom_is(head, "os.connect_v4")) {
    if (len != 4) return fail(g->ctx, expr, "os bind/connect_v4 takes fd, ip, port");
    const anl_sexpr *ft = NULL, *it = NULL, *pt = NULL; size_t fv = 0, iv = 0, pv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &it, &iv) ||
        !lower_expr(g, items[3], &pt, &pv) ||
        !atom_is(ft, "i64") || !atom_is(it, "string") || !atom_is(pt, "u32"))
      return fail(g->ctx, expr, "os bind/connect_v4 requires i64 fd, string ip, u32 port");
    const bool bind_op = atom_is(head, "os.bind_v4");
    const char *op = bind_op ? "os.bind_v4" : "os.connect_v4";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu))", t, op, fv, iv, pv)) return false;
    *out_type = make_type_atom(bind_op ? "bool" : "i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.sendto_v4")) {
    if (len != 5)
      return fail(g->ctx, expr, "os.sendto_v4 takes fd, data, ip, port");
    const anl_sexpr *ft = NULL, *dt = NULL, *it = NULL, *pt = NULL;
    size_t fv = 0, dv = 0, iv = 0, pv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) ||
        !lower_expr(g, items[2], &dt, &dv) ||
        !lower_expr(g, items[3], &it, &iv) ||
        !lower_expr(g, items[4], &pt, &pv))
      return false;
    if (!atom_is(ft, "i64") || !atom_is(dt, "string") ||
        !atom_is(it, "string") || !atom_is(pt, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.sendto_v4 requires i64 fd, string data, string ip, u32 port");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.sendto_v4 %%%zu %%%zu %%%zu %%%zu))",
                         t, fv, dv, iv, pv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.recvfrom_v4")) {
    if (len != 3)
      return fail(g->ctx, expr, "os.recvfrom_v4 takes fd and max_len");
    const anl_sexpr *ft = NULL, *mt = NULL;
    size_t fv = 0, mv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) ||
        !lower_expr(g, items[2], &mt, &mv) ||
        !atom_is(ft, "i64") || !atom_is(mt, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.recvfrom_v4 requires i64 fd and u64 max_len");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.recvfrom_v4 %%%zu %%%zu))",
                         t, fv, mv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.recvfrom_v4_peer_ip")) {
    if (len != 1)
      return fail(g->ctx, expr, "os.recvfrom_v4_peer_ip takes no operands");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.recvfrom_v4_peer_ip))", t))
      return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.recvfrom_v4_peer_port")) {
    if (len != 1)
      return fail(g->ctx, expr, "os.recvfrom_v4_peer_port takes no operands");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.recvfrom_v4_peer_port))", t))
      return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.listen") || atom_is(head, "os.shutdown")) {
    if (len != 3) return fail(g->ctx, expr, "os listen/shutdown takes fd and u32");
    const anl_sexpr *ft = NULL, *vt = NULL; size_t fv = 0, vv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &vt, &vv) ||
        !atom_is(ft, "i64") || !atom_is(vt, "u32"))
      return fail(g->ctx, expr, "os listen/shutdown requires i64 fd and u32");
    const char *op = atom_is(head, "os.listen") ? "os.listen" : "os.shutdown";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, fv, vv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.accept") || atom_is(head, "os.local_port") ||
      atom_is(head, "os.socket_error")) {
    if (len != 2) return fail(g->ctx, expr, "os fd op takes fd");
    const anl_sexpr *ft = NULL; size_t fv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !atom_is(ft, "i64"))
      return fail(g->ctx, expr, "os fd op requires i64");
    const char *op = atom_is(head, "os.accept") ? "os.accept" :
                     atom_is(head, "os.local_port") ? "os.local_port" : "os.socket_error";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, fv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.set_reuseaddr")) {
    if (len != 2) return fail(g->ctx, expr, "os.set_reuseaddr takes fd");
    const anl_sexpr *ft = NULL; size_t fv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !atom_is(ft, "i64"))
      return fail(g->ctx, expr, "os.set_reuseaddr requires i64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.set_reuseaddr %%%zu))", t, fv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.setsockopt")) {
    if (len != 5) return fail(g->ctx, expr, "os.setsockopt takes fd, level, optname, optval");
    const anl_sexpr *ft = NULL, *lt = NULL, *ot = NULL, *vt = NULL;
    size_t fv = 0, lv = 0, ov = 0, vv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &lt, &lv) ||
        !lower_expr(g, items[3], &ot, &ov) || !lower_expr(g, items[4], &vt, &vv))
      return false;
    if (!atom_is(ft, "i64") || !atom_is(lt, "u32") ||
        !atom_is(ot, "u32") || !atom_is(vt, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.setsockopt requires i64 fd, u32 level, u32 optname, u32 optval");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.setsockopt %%%zu %%%zu %%%zu %%%zu))",
                         t, fv, lv, ov, vv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.setsockopt_ip_mreq")) {
    if (len != 5)
      return fail(g->ctx, expr,
                  "os.setsockopt_ip_mreq takes fd, option, group_ip, iface_ip");
    const anl_sexpr *ft = NULL, *ot = NULL, *gt = NULL, *it = NULL;
    size_t fv = 0, ov = 0, gv = 0, iv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) ||
        !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &gt, &gv) ||
        !lower_expr(g, items[4], &it, &iv))
      return false;
    if (!atom_is(ft, "i64") || !atom_is(ot, "u32") ||
        !atom_is(gt, "string") || !atom_is(it, "string"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.setsockopt_ip_mreq requires i64 fd, u32 option, string group_ip, string iface_ip");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.setsockopt_ip_mreq %%%zu %%%zu %%%zu %%%zu))",
                         t, fv, ov, gv, iv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.setsockopt_ip_u8")) {
    if (len != 4)
      return fail(g->ctx, expr, "os.setsockopt_ip_u8 takes fd, option, value");
    const anl_sexpr *ft = NULL, *ot = NULL, *vt = NULL;
    size_t fv = 0, ov = 0, vv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) ||
        !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &vt, &vv))
      return false;
    if (!atom_is(ft, "i64") || !atom_is(ot, "u32") || !atom_is(vt, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.setsockopt_ip_u8 requires i64 fd, u32 option, u32 value");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.setsockopt_ip_u8 %%%zu %%%zu %%%zu))",
                         t, fv, ov, vv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.getsockopt_ip_u8")) {
    if (len != 3)
      return fail(g->ctx, expr, "os.getsockopt_ip_u8 takes fd and option");
    const anl_sexpr *ft = NULL, *ot = NULL;
    size_t fv = 0, ov = 0;
    if (!lower_expr(g, items[1], &ft, &fv) ||
        !lower_expr(g, items[2], &ot, &ov))
      return false;
    if (!atom_is(ft, "i64") || !atom_is(ot, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.getsockopt_ip_u8 requires i64 fd and u32 option");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.getsockopt_ip_u8 %%%zu %%%zu))",
                         t, fv, ov)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.sol_socket") || atom_is(head, "os.so_reuseaddr") ||
      atom_is(head, "os.so_reuseport") || atom_is(head, "os.so_keepalive") ||
      atom_is(head, "os.ipproto_ip") || atom_is(head, "os.ip_add_membership") ||
      atom_is(head, "os.ip_drop_membership") ||
      atom_is(head, "os.ip_multicast_ttl") ||
      atom_is(head, "os.ip_multicast_loop")) {
    if (len != 1) return fail(g->ctx, expr, "os socket constant op takes no operands");
    const char *op = atom_is(head, "os.sol_socket") ? "os.sol_socket" :
                     atom_is(head, "os.so_reuseaddr") ? "os.so_reuseaddr" :
                     atom_is(head, "os.so_reuseport") ? "os.so_reuseport" :
                     atom_is(head, "os.so_keepalive") ? "os.so_keepalive" :
                     atom_is(head, "os.ipproto_ip") ? "os.ipproto_ip" :
                     atom_is(head, "os.ip_add_membership") ? "os.ip_add_membership" :
                     atom_is(head, "os.ip_drop_membership") ? "os.ip_drop_membership" :
                     atom_is(head, "os.ip_multicast_ttl") ? "os.ip_multicast_ttl" :
                                                           "os.ip_multicast_loop";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s))", t, op)) return false;
    *out_type = make_type_atom("u32"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.pipe") || atom_is(head, "os.pipe_write")) {
    if (len != 1) return fail(g->ctx, expr, "os pipe op takes no operands");
    const char *op = atom_is(head, "os.pipe") ? "os.pipe" : "os.pipe_write";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s))", t, op)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.dup")) {
    if (len != 2) return fail(g->ctx, expr, "os.dup takes fd");
    const anl_sexpr *ft = NULL; size_t fv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !atom_is(ft, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.dup requires i64 fd");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.dup %%%zu))", t, fv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.dup2")) {
    if (len != 3) return fail(g->ctx, expr, "os.dup2 takes oldfd and newfd");
    const anl_sexpr *ot = NULL, *nt = NULL; size_t ov = 0, nv = 0;
    if (!lower_expr(g, items[1], &ot, &ov) || !lower_expr(g, items[2], &nt, &nv) ||
        !atom_is(ot, "i64") || !atom_is(nt, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.dup2 requires i64 oldfd and i64 newfd");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.dup2 %%%zu %%%zu))", t, ov, nv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.fcntl")) {
    if (len != 4) return fail(g->ctx, expr, "os.fcntl takes fd, cmd, arg");
    const anl_sexpr *ft = NULL, *ct = NULL, *at = NULL;
    size_t fv = 0, cv = 0, av = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &ct, &cv) ||
        !lower_expr(g, items[3], &at, &av) ||
        !atom_is(ft, "i64") || !atom_is(ct, "u32") || !atom_is(at, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.fcntl requires i64 fd, u32 cmd, i64 arg");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.fcntl %%%zu %%%zu %%%zu))", t, fv, cv, av)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.stat_size") || atom_is(head, "os.stat_mode") ||
      atom_is(head, "os.stat_mtime") || atom_is(head, "os.stat_kind")) {
    if (len != 2) return fail(g->ctx, expr, "os.stat_* takes path");
    const anl_sexpr *pt = NULL; size_t pv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !atom_is(pt, "string"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.stat_* requires string path");
    const char *op = atom_is(head, "os.stat_size") ? "os.stat_size" :
                     atom_is(head, "os.stat_mode") ? "os.stat_mode" :
                     atom_is(head, "os.stat_mtime") ? "os.stat_mtime" : "os.stat_kind";
    const char *rt = atom_is(head, "os.stat_kind") ? "u32" : "i64";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, pv)) return false;
    *out_type = make_type_atom(rt); *out_temp = t; return true;
  }
  if (atom_is(head, "os.fstat_size") || atom_is(head, "os.fstat_mode") ||
      atom_is(head, "os.fstat_mtime") || atom_is(head, "os.fstat_kind")) {
    if (len != 2) return fail(g->ctx, expr, "os.fstat_* takes fd");
    const anl_sexpr *ft = NULL; size_t fv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !atom_is(ft, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.fstat_* requires i64 fd");
    const char *op = atom_is(head, "os.fstat_size") ? "os.fstat_size" :
                     atom_is(head, "os.fstat_mode") ? "os.fstat_mode" :
                     atom_is(head, "os.fstat_mtime") ? "os.fstat_mtime" : "os.fstat_kind";
    const char *rt = atom_is(head, "os.fstat_kind") ? "u32" : "i64";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, fv)) return false;
    *out_type = make_type_atom(rt); *out_temp = t; return true;
  }
  if (atom_is(head, "os.rename") || atom_is(head, "os.symlink")) {
    if (len != 3) return fail(g->ctx, expr, "os rename/symlink takes two paths");
    const anl_sexpr *at = NULL, *bt = NULL; size_t av = 0, bv = 0;
    if (!lower_expr(g, items[1], &at, &av) || !lower_expr(g, items[2], &bt, &bv) ||
        !atom_is(at, "string") || !atom_is(bt, "string"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os rename/symlink requires two strings");
    const char *op = atom_is(head, "os.rename") ? "os.rename" : "os.symlink";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, op, av, bv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.unlink") || atom_is(head, "os.rmdir")) {
    if (len != 2) return fail(g->ctx, expr, "os unlink/rmdir takes path");
    const anl_sexpr *pt = NULL; size_t pv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !atom_is(pt, "string"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os unlink/rmdir requires string path");
    const char *op = atom_is(head, "os.unlink") ? "os.unlink" : "os.rmdir";
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, op, pv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.mkdir")) {
    if (len != 3) return fail(g->ctx, expr, "os.mkdir takes path and mode");
    const anl_sexpr *pt = NULL, *mt = NULL; size_t pv = 0, mv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !lower_expr(g, items[2], &mt, &mv) ||
        !atom_is(pt, "string") || !atom_is(mt, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.mkdir requires string path and u32 mode");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.mkdir %%%zu %%%zu))", t, pv, mv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_setup")) {
    if (len != 3) return fail(g->ctx, expr, "os.io_uring_setup takes entries and params_addr");
    const anl_sexpr *et = NULL, *pt = NULL; size_t ev = 0, pv = 0;
    if (!lower_expr(g, items[1], &et, &ev) || !lower_expr(g, items[2], &pt, &pv) ||
        !atom_is(et, "u32") || !atom_is(pt, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_setup requires u32 entries and u64 params_addr");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_setup %%%zu %%%zu))", t, ev, pv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_enter")) {
    if (len != 5) return fail(g->ctx, expr, "os.io_uring_enter takes fd, to_submit, min_complete, flags");
    const anl_sexpr *ft = NULL, *st = NULL, *mt = NULL, *gt = NULL;
    size_t fv = 0, sv = 0, mv = 0, gv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &st, &sv) ||
        !lower_expr(g, items[3], &mt, &mv) || !lower_expr(g, items[4], &gt, &gv) ||
        !atom_is(ft, "i64") || !atom_is(st, "u32") || !atom_is(mt, "u32") ||
        !atom_is(gt, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_enter requires i64 fd, u32 to_submit, u32 min_complete, u32 flags");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_enter %%%zu %%%zu %%%zu %%%zu))",
                         t, fv, sv, mv, gv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_register")) {
    if (len != 5) return fail(g->ctx, expr, "os.io_uring_register takes fd, opcode, arg_addr, nr_args");
    const anl_sexpr *ft = NULL, *ot = NULL, *at = NULL, *nt = NULL;
    size_t fv = 0, ov = 0, av = 0, nv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &at, &av) || !lower_expr(g, items[4], &nt, &nv) ||
        !atom_is(ft, "i64") || !atom_is(ot, "u32") || !atom_is(at, "u64") ||
        !atom_is(nt, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_register requires i64 fd, u32 opcode, u64 arg_addr, u32 nr_args");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_register %%%zu %%%zu %%%zu %%%zu))",
                         t, fv, ov, av, nv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.mmap_shared")) {
    if (len != 4) return fail(g->ctx, expr, "os.mmap_shared takes fd, offset, len");
    const anl_sexpr *ft = NULL, *ot = NULL, *lt = NULL;
    size_t fv = 0, ov = 0, lv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &ot, &ov) ||
        !lower_expr(g, items[3], &lt, &lv) ||
        !atom_is(ft, "i64") || !atom_is(ot, "u64") || !atom_is(lt, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.mmap_shared requires i64 fd, u64 offset, u64 len");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.mmap_shared %%%zu %%%zu %%%zu))",
                         t, fv, ov, lv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.munmap")) {
    if (len != 3) return fail(g->ctx, expr, "os.munmap takes addr and len");
    const anl_sexpr *at = NULL, *lt = NULL; size_t av = 0, lv = 0;
    if (!lower_expr(g, items[1], &at, &av) || !lower_expr(g, items[2], &lt, &lv) ||
        !atom_is(at, "u64") || !atom_is(lt, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.munmap requires u64 addr and u64 len");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.munmap %%%zu %%%zu))", t, av, lv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_init")) {
    if (len != 2) return fail(g->ctx, expr, "os.io_uring_init takes entries");
    const anl_sexpr *et = NULL; size_t ev = 0;
    if (!lower_expr(g, items[1], &et, &ev) || !atom_is(et, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_init requires u32 entries");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_init %%%zu))", t, ev)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_prep_nop")) {
    if (len != 2) return fail(g->ctx, expr, "os.io_uring_prep_nop takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_prep_nop requires i64 handle");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_prep_nop %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_prep_timeout")) {
    if (len != 3) return fail(g->ctx, expr, "os.io_uring_prep_timeout takes handle and timeout_ms");
    const anl_sexpr *ht = NULL, *tt = NULL; size_t hv = 0, tv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &tt, &tv) ||
        !atom_is(ht, "i64") || !atom_is(tt, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_prep_timeout requires i64 handle and u64 timeout_ms");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_prep_timeout %%%zu %%%zu))", t, hv, tv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_prep_read") ||
      atom_is(head, "os.io_uring_prep_write")) {
    const bool is_read = atom_is(head, "os.io_uring_prep_read");
    if (len != 6)
      return fail(g->ctx, expr, is_read ? "os.io_uring_prep_read takes handle, fd, buf_addr, len and offset"
                                        : "os.io_uring_prep_write takes handle, fd, buf_addr, len and offset");
    const anl_sexpr *ht = NULL, *ft = NULL, *bt = NULL, *lt = NULL, *ot = NULL;
    size_t hv = 0, fv = 0, bv = 0, lv = 0, ov = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ft, &fv) ||
        !lower_expr(g, items[3], &bt, &bv) || !lower_expr(g, items[4], &lt, &lv) ||
        !lower_expr(g, items[5], &ot, &ov) ||
        !atom_is(ht, "i64") || !atom_is(ft, "i64") || !atom_is(bt, "u64") ||
        !atom_is(lt, "u32") || !atom_is(ot, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       is_read ? "os.io_uring_prep_read requires i64 handle, i64 fd, u64 buf_addr, u32 len, u64 offset"
                               : "os.io_uring_prep_write requires i64 handle, i64 fd, u64 buf_addr, u32 len, u64 offset");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, is_read ? "os.io_uring_prep_read" : "os.io_uring_prep_write",
                         hv, fv, bv, lv, ov)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_prep_poll")) {
    if (len != 4) return fail(g->ctx, expr, "os.io_uring_prep_poll takes handle, fd and events");
    const anl_sexpr *ht = NULL, *ft = NULL, *et = NULL; size_t hv = 0, fv = 0, ev = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ft, &fv) ||
        !lower_expr(g, items[3], &et, &ev) ||
        !atom_is(ht, "i64") || !atom_is(ft, "i64") || !atom_is(et, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_prep_poll requires i64 handle, i64 fd, u32 events");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_prep_poll %%%zu %%%zu %%%zu))",
                         t, hv, fv, ev)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_prep_close")) {
    if (len != 3) return fail(g->ctx, expr, "os.io_uring_prep_close takes handle and fd");
    const anl_sexpr *ht = NULL, *ft = NULL; size_t hv = 0, fv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ft, &fv) ||
        !atom_is(ht, "i64") || !atom_is(ft, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_prep_close requires i64 handle and i64 fd");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_prep_close %%%zu %%%zu))",
                         t, hv, fv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_prep_accept")) {
    if (len != 4) return fail(g->ctx, expr, "os.io_uring_prep_accept takes handle, fd and flags");
    const anl_sexpr *ht = NULL, *ft = NULL, *glt = NULL; size_t hv = 0, fv = 0, gv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ft, &fv) ||
        !lower_expr(g, items[3], &glt, &gv) ||
        !atom_is(ht, "i64") || !atom_is(ft, "i64") || !atom_is(glt, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_prep_accept requires i64 handle, i64 fd, u32 flags");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_prep_accept %%%zu %%%zu %%%zu))",
                         t, hv, fv, gv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_prep_connect")) {
    if (len != 5) return fail(g->ctx, expr, "os.io_uring_prep_connect takes handle, fd, ip and port");
    const anl_sexpr *ht = NULL, *ft = NULL, *it = NULL, *pt = NULL;
    size_t hv = 0, fv = 0, iv = 0, pv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &ft, &fv) ||
        !lower_expr(g, items[3], &it, &iv) || !lower_expr(g, items[4], &pt, &pv) ||
        !atom_is(ht, "i64") || !atom_is(ft, "i64") || !atom_is(it, "string") ||
        !atom_is(pt, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_prep_connect requires i64 handle, i64 fd, string ip, u32 port");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_prep_connect %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, fv, iv, pv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_submit")) {
    if (len != 4) return fail(g->ctx, expr, "os.io_uring_submit takes handle, min_complete and timeout_ms");
    const anl_sexpr *ht = NULL, *mt = NULL, *tt = NULL; size_t hv = 0, mv = 0, tv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &mt, &mv) ||
        !lower_expr(g, items[3], &tt, &tv) ||
        !atom_is(ht, "i64") || !atom_is(mt, "i64") || !atom_is(tt, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_submit requires i64 handle, i64 min_complete, i64 timeout_ms");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_submit %%%zu %%%zu %%%zu))",
                         t, hv, mv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_peek")) {
    if (len != 3) return fail(g->ctx, expr, "os.io_uring_peek takes handle and max_events");
    const anl_sexpr *ht = NULL, *mt = NULL; size_t hv = 0, mv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &mt, &mv) ||
        !atom_is(ht, "i64") || !atom_is(mt, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_peek requires i64 handle and u32 max_events");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_peek %%%zu %%%zu))", t, hv, mv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_result")) {
    if (len != 3) return fail(g->ctx, expr, "os.io_uring_result takes handle and index");
    const anl_sexpr *ht = NULL, *it = NULL; size_t hv = 0, iv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &it, &iv) ||
        !atom_is(ht, "i64") || !atom_is(it, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_result requires i64 handle and u64 index");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_result %%%zu %%%zu))", t, hv, iv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_user_data")) {
    if (len != 3) return fail(g->ctx, expr, "os.io_uring_user_data takes handle and index");
    const anl_sexpr *ht = NULL, *it = NULL; size_t hv = 0, iv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !lower_expr(g, items[2], &it, &iv) ||
        !atom_is(ht, "i64") || !atom_is(it, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_user_data requires i64 handle and u64 index");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_user_data %%%zu %%%zu))", t, hv, iv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.io_uring_destroy")) {
    if (len != 2) return fail(g->ctx, expr, "os.io_uring_destroy takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.io_uring_destroy requires i64 handle");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.io_uring_destroy %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.kqueue_create")) {
    if (len != 1) return fail(g->ctx, expr, "os.kqueue_create takes no operands");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.kqueue_create))", t)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.kqueue_close")) {
    if (len != 2) return fail(g->ctx, expr, "os.kqueue_close takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.kqueue_close requires i64 handle");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.kqueue_close %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.kqueue_add")) {
    if (len != 8) return fail(g->ctx, expr, "os.kqueue_add takes handle, fd, filter, flags, fflags, data and token");
    const anl_sexpr *ht = NULL, *fdt = NULL, *flt = NULL, *fgt = NULL,
                    *fft = NULL, *dt = NULL, *tt = NULL;
    size_t hv = 0, fdv = 0, flv = 0, fgv = 0, ffv = 0, dv = 0, tv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) ||
        !lower_expr(g, items[2], &fdt, &fdv) ||
        !lower_expr(g, items[3], &flt, &flv) ||
        !lower_expr(g, items[4], &fgt, &fgv) ||
        !lower_expr(g, items[5], &fft, &ffv) ||
        !lower_expr(g, items[6], &dt, &dv) ||
        !lower_expr(g, items[7], &tt, &tv) ||
        !atom_is(ht, "i64") || !atom_is(fdt, "i64") || !atom_is(flt, "i32") ||
        !atom_is(fgt, "u32") || !atom_is(fft, "u32") || !atom_is(dt, "i64") ||
        !atom_is(tt, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.kqueue_add requires i64 handle, i64 fd, i32 filter, u32 flags, u32 fflags, i64 data, u64 token");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.kqueue_add %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, fdv, flv, fgv, ffv, dv, tv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.kqueue_remove")) {
    if (len != 4) return fail(g->ctx, expr, "os.kqueue_remove takes handle, fd and filter");
    const anl_sexpr *ht = NULL, *fdt = NULL, *flt = NULL;
    size_t hv = 0, fdv = 0, flv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) ||
        !lower_expr(g, items[2], &fdt, &fdv) ||
        !lower_expr(g, items[3], &flt, &flv) ||
        !atom_is(ht, "i64") || !atom_is(fdt, "i64") || !atom_is(flt, "i32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.kqueue_remove requires i64 handle, i64 fd, i32 filter");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.kqueue_remove %%%zu %%%zu %%%zu))",
                         t, hv, fdv, flv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.kqueue_wait")) {
    if (len != 4) return fail(g->ctx, expr, "os.kqueue_wait takes handle, cap and timeout_ms");
    const anl_sexpr *ht = NULL, *ct = NULL, *tt = NULL;
    size_t hv = 0, cv = 0, tv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) ||
        !lower_expr(g, items[2], &ct, &cv) ||
        !lower_expr(g, items[3], &tt, &tv) ||
        !atom_is(ht, "i64") || !atom_is(ct, "u32") || !atom_is(tt, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.kqueue_wait requires i64 handle, u32 cap, i64 timeout_ms");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.kqueue_wait %%%zu %%%zu %%%zu))",
                         t, hv, cv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.kqueue_event_token") ||
      atom_is(head, "os.kqueue_event_filter") ||
      atom_is(head, "os.kqueue_event_flags") ||
      atom_is(head, "os.kqueue_event_data")) {
    const char *ret_name =
        atom_is(head, "os.kqueue_event_token") ? "u64" :
        atom_is(head, "os.kqueue_event_filter") ? "i32" :
        atom_is(head, "os.kqueue_event_flags") ? "u32" : "i64";
    if (len != 2) return fail(g->ctx, expr, "os.kqueue_event_* takes index");
    const anl_sexpr *it = NULL; size_t iv = 0;
    if (!lower_expr(g, items[1], &it, &iv) || !atom_is(it, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.kqueue_event_* requires u64 index");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t,
                         atom_is(head, "os.kqueue_event_token") ? "os.kqueue_event_token" :
                         atom_is(head, "os.kqueue_event_filter") ? "os.kqueue_event_filter" :
                         atom_is(head, "os.kqueue_event_flags") ? "os.kqueue_event_flags" :
                         "os.kqueue_event_data", iv)) return false;
    *out_type = make_type_atom(ret_name); *out_temp = t; return true;
  }
  if (atom_is(head, "os.kqueue_timer_set")) {
    if (len != 5) return fail(g->ctx, expr, "os.kqueue_timer_set takes handle, token, timeout_ms and interval_ms");
    const anl_sexpr *ht = NULL, *tk = NULL, *tt = NULL, *it = NULL;
    size_t hv = 0, tkv = 0, tv = 0, iv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) ||
        !lower_expr(g, items[2], &tk, &tkv) ||
        !lower_expr(g, items[3], &tt, &tv) ||
        !lower_expr(g, items[4], &it, &iv) ||
        !atom_is(ht, "i64") || !atom_is(tk, "u64") ||
        !atom_is(tt, "i64") || !atom_is(it, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.kqueue_timer_set requires i64 handle, u64 token, i64 timeout_ms, i64 interval_ms");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.kqueue_timer_set %%%zu %%%zu %%%zu %%%zu))",
                         t, hv, tkv, tv, iv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.kqueue_user_trigger")) {
    if (len != 3) return fail(g->ctx, expr, "os.kqueue_user_trigger takes handle and token");
    const anl_sexpr *ht = NULL, *tk = NULL; size_t hv = 0, tkv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) ||
        !lower_expr(g, items[2], &tk, &tkv) ||
        !atom_is(ht, "i64") || !atom_is(tk, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.kqueue_user_trigger requires i64 handle and u64 token");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.kqueue_user_trigger %%%zu %%%zu))",
                         t, hv, tkv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.iocp_create")) {
    if (len != 2) return fail(g->ctx, expr, "os.iocp_create takes concurrency");
    const anl_sexpr *ct = NULL; size_t cv = 0;
    if (!lower_expr(g, items[1], &ct, &cv) || !atom_is(ct, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.iocp_create requires u32 concurrency");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.iocp_create %%%zu))", t, cv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.iocp_associate")) {
    if (len != 4) return fail(g->ctx, expr, "os.iocp_associate takes iocp, handle and key");
    const anl_sexpr *it = NULL, *ht = NULL, *kt = NULL;
    size_t iv = 0, hv = 0, kv = 0;
    if (!lower_expr(g, items[1], &it, &iv) ||
        !lower_expr(g, items[2], &ht, &hv) ||
        !lower_expr(g, items[3], &kt, &kv) ||
        !atom_is(it, "i64") || !atom_is(ht, "i64") || !atom_is(kt, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.iocp_associate requires i64 iocp, i64 handle, u64 key");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.iocp_associate %%%zu %%%zu %%%zu))",
                         t, iv, hv, kv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.iocp_post")) {
    if (len != 4) return fail(g->ctx, expr, "os.iocp_post takes iocp, key and bytes");
    const anl_sexpr *it = NULL, *kt = NULL, *bt = NULL;
    size_t iv = 0, kv = 0, bv = 0;
    if (!lower_expr(g, items[1], &it, &iv) ||
        !lower_expr(g, items[2], &kt, &kv) ||
        !lower_expr(g, items[3], &bt, &bv) ||
        !atom_is(it, "i64") || !atom_is(kt, "u64") || !atom_is(bt, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.iocp_post requires i64 iocp, u64 key, u64 bytes");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.iocp_post %%%zu %%%zu %%%zu))",
                         t, iv, kv, bv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.iocp_cancel")) {
    if (len != 2) return fail(g->ctx, expr, "os.iocp_cancel takes handle");
    const anl_sexpr *ht = NULL; size_t hv = 0;
    if (!lower_expr(g, items[1], &ht, &hv) || !atom_is(ht, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.iocp_cancel requires i64 handle");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.iocp_cancel %%%zu))", t, hv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.iocp_wait")) {
    if (len != 3) return fail(g->ctx, expr, "os.iocp_wait takes iocp and timeout_ms");
    const anl_sexpr *it = NULL, *tt = NULL; size_t iv = 0, tv = 0;
    if (!lower_expr(g, items[1], &it, &iv) ||
        !lower_expr(g, items[2], &tt, &tv) ||
        !atom_is(it, "i64") || !atom_is(tt, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.iocp_wait requires i64 iocp and i64 timeout_ms");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.iocp_wait %%%zu %%%zu))", t, iv, tv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.iocp_event_key") ||
      atom_is(head, "os.iocp_event_bytes") ||
      atom_is(head, "os.iocp_event_status") ||
      atom_is(head, "os.iocp_event_token")) {
    if (len != 2) return fail(g->ctx, expr, "os.iocp_event_* takes index");
    const anl_sexpr *it = NULL; size_t iv = 0;
    if (!lower_expr(g, items[1], &it, &iv) || !atom_is(it, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.iocp_event_* requires u64 index");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t,
                         atom_is(head, "os.iocp_event_key") ? "os.iocp_event_key" :
                         atom_is(head, "os.iocp_event_bytes") ? "os.iocp_event_bytes" :
                         atom_is(head, "os.iocp_event_status") ? "os.iocp_event_status" :
                         "os.iocp_event_token", iv)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.iocp_close")) {
    if (len != 2) return fail(g->ctx, expr, "os.iocp_close takes iocp");
    const anl_sexpr *it = NULL; size_t iv = 0;
    if (!lower_expr(g, items[1], &it, &iv) || !atom_is(it, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.iocp_close requires i64 iocp");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.iocp_close %%%zu))", t, iv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.iocp_overlapped_recv")) {
    if (len != 4) return fail(g->ctx, expr, "os.iocp_overlapped_recv takes iocp, fd and max_len");
    const anl_sexpr *it = NULL, *ft = NULL, *mt = NULL;
    size_t iv = 0, fv = 0, mv = 0;
    if (!lower_expr(g, items[1], &it, &iv) ||
        !lower_expr(g, items[2], &ft, &fv) ||
        !lower_expr(g, items[3], &mt, &mv) ||
        !atom_is(it, "i64") || !atom_is(ft, "i64") || !atom_is(mt, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.iocp_overlapped_recv requires i64 iocp, i64 fd, u64 max_len");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.iocp_overlapped_recv %%%zu %%%zu %%%zu))",
                         t, iv, fv, mv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.iocp_overlapped_send")) {
    if (len != 4) return fail(g->ctx, expr, "os.iocp_overlapped_send takes iocp, fd and data");
    const anl_sexpr *it = NULL, *ft = NULL, *dt = NULL;
    size_t iv = 0, fv = 0, dv = 0;
    if (!lower_expr(g, items[1], &it, &iv) ||
        !lower_expr(g, items[2], &ft, &fv) ||
        !lower_expr(g, items[3], &dt, &dv) ||
        !atom_is(it, "i64") || !atom_is(ft, "i64") || !atom_is(dt, "string"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.iocp_overlapped_send requires i64 iocp, i64 fd, string data");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.iocp_overlapped_send %%%zu %%%zu %%%zu))",
                         t, iv, fv, dv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.iocp_overlapped_accept")) {
    if (len != 3) return fail(g->ctx, expr, "os.iocp_overlapped_accept takes iocp and listen_fd");
    const anl_sexpr *it = NULL, *lt = NULL; size_t iv = 0, lv = 0;
    if (!lower_expr(g, items[1], &it, &iv) ||
        !lower_expr(g, items[2], &lt, &lv) ||
        !atom_is(it, "i64") || !atom_is(lt, "i64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.iocp_overlapped_accept requires i64 iocp and i64 listen_fd");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.iocp_overlapped_accept %%%zu %%%zu))",
                         t, iv, lv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.iocp_overlapped_connect")) {
    if (len != 5) return fail(g->ctx, expr, "os.iocp_overlapped_connect takes iocp, fd, ip and port");
    const anl_sexpr *it = NULL, *ft = NULL, *ipt = NULL, *pt = NULL;
    size_t iv = 0, fv = 0, ipv = 0, pv = 0;
    if (!lower_expr(g, items[1], &it, &iv) ||
        !lower_expr(g, items[2], &ft, &fv) ||
        !lower_expr(g, items[3], &ipt, &ipv) ||
        !lower_expr(g, items[4], &pt, &pv) ||
        !atom_is(it, "i64") || !atom_is(ft, "i64") ||
        !atom_is(ipt, "string") || !atom_is(pt, "u32"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.iocp_overlapped_connect requires i64 iocp, i64 fd, string ip, u32 port");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.iocp_overlapped_connect %%%zu %%%zu %%%zu %%%zu))",
                         t, iv, fv, ipv, pv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.iocp_event_fd")) {
    if (len != 2) return fail(g->ctx, expr, "os.iocp_event_fd takes index");
    const anl_sexpr *it = NULL; size_t iv = 0;
    if (!lower_expr(g, items[1], &it, &iv) || !atom_is(it, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.iocp_event_fd requires u64 index");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.iocp_event_fd %%%zu))", t, iv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "os.iocp_recv_data")) {
    if (len != 2) return fail(g->ctx, expr, "os.iocp_recv_data takes index");
    const anl_sexpr *it = NULL; size_t iv = 0;
    if (!lower_expr(g, items[1], &it, &iv) || !atom_is(it, "u64"))
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                       "os.iocp_recv_data requires u64 index");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (os.iocp_recv_data %%%zu))", t, iv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "args.count")) {
    if (len != 1) return fail(g->ctx, expr, "args.count takes no operands");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (args.count))", t)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "args.get")) {
    if (len != 2) return fail(g->ctx, expr, "args.get takes u64 index");
    const anl_sexpr *nt = NULL; size_t nv = 0;
    if (!lower_expr(g, items[1], &nt, &nv) || !atom_is(nt, "u64")) return fail(g->ctx, expr, "args.get requires u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (args.get %%%zu))", t, nv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "env.get")) {
    if (len != 2) return fail(g->ctx, expr, "env.get takes string name");
    const anl_sexpr *nt = NULL; size_t nv = 0;
    if (!lower_expr(g, items[1], &nt, &nv) || !atom_is(nt, "string")) return fail(g->ctx, expr, "env.get requires string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (env.get %%%zu))", t, nv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "env.has")) {
    if (len != 2) return fail(g->ctx, expr, "env.has takes string name");
    const anl_sexpr *nt = NULL; size_t nv = 0;
    if (!lower_expr(g, items[1], &nt, &nv) || !atom_is(nt, "string")) return fail(g->ctx, expr, "env.has requires string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (env.has %%%zu))", t, nv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "env.unset")) {
    if (len != 2) return fail(g->ctx, expr, "env.unset takes string name");
    const anl_sexpr *nt = NULL; size_t nv = 0;
    if (!lower_expr(g, items[1], &nt, &nv) || !atom_is(nt, "string")) return fail(g->ctx, expr, "env.unset requires string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (env.unset %%%zu))", t, nv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "env.set")) {
    if (len != 3) return fail(g->ctx, expr, "env.set takes name and value");
    const anl_sexpr *nt = NULL, *vt = NULL; size_t nv = 0, vv = 0;
    if (!lower_expr(g, items[1], &nt, &nv) || !lower_expr(g, items[2], &vt, &vv)) return false;
    if (!atom_is(nt, "string") || !atom_is(vt, "string")) return fail(g->ctx, expr, "env.set requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (env.set %%%zu %%%zu))", t, nv, vv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "env.count")) {
    if (len != 1) return fail(g->ctx, expr, "env.count takes no operands");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (env.count))", t)) return false;
    *out_type = make_type_atom("u64"); *out_temp = t; return true;
  }
  if (atom_is(head, "env.entry_at")) {
    if (len != 2) return fail(g->ctx, expr, "env.entry_at takes u64 index");
    const anl_sexpr *nt = NULL; size_t nv = 0;
    if (!lower_expr(g, items[1], &nt, &nv) || !atom_is(nt, "u64")) return fail(g->ctx, expr, "env.entry_at requires u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (env.entry_at %%%zu))", t, nv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.open")) {
    if (len != 3) return fail(g->ctx, expr, "file.open takes path and mode");
    const anl_sexpr *pt = NULL, *mt = NULL; size_t pv = 0, mv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !lower_expr(g, items[2], &mt, &mv)) return false;
    if (!atom_is(pt, "string") || !atom_is(mt, "string")) return fail(g->ctx, expr, "file.open requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (file.open %%%zu %%%zu))", t, pv, mv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.read")) {
    if (len != 3) return fail(g->ctx, expr, "file.read takes fd and count");
    const anl_sexpr *ft = NULL, *nt = NULL; size_t fv = 0, nv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &nt, &nv)) return false;
    if (!atom_is(ft, "i64") || !atom_is(nt, "u64")) return fail(g->ctx, expr, "file.read requires i64 fd and u64 count");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (file.read %%%zu %%%zu))", t, fv, nv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.write")) {
    if (len != 3) return fail(g->ctx, expr, "file.write takes fd and data");
    const anl_sexpr *ft = NULL, *dt = NULL; size_t fv = 0, dv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &dt, &dv)) return false;
    if (!atom_is(ft, "i64") || !atom_is(dt, "string")) return fail(g->ctx, expr, "file.write requires i64 fd and string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (file.write %%%zu %%%zu))", t, fv, dv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.flush") || atom_is(head, "file.close")) {
    if (len != 2) return fail(g->ctx, expr, "file.flush/close takes fd");
    const anl_sexpr *ft = NULL; size_t fv = 0;
    if (!lower_expr(g, items[1], &ft, &fv)) return false;
    if (!atom_is(ft, "i64")) return fail(g->ctx, expr, "file.flush/close requires i64 fd");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t, atom_is(head, "file.flush") ? "file.flush" : "file.close", fv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.seek")) {
    if (len != 4) return fail(g->ctx, expr, "file.seek takes fd, offset, whence");
    const anl_sexpr *ft = NULL, *ot = NULL, *wt = NULL; size_t fv = 0, ov = 0, wv = 0;
    if (!lower_expr(g, items[1], &ft, &fv) || !lower_expr(g, items[2], &ot, &ov) || !lower_expr(g, items[3], &wt, &wv)) return false;
    if (!atom_is(ft, "i64") || !atom_is(ot, "i64") || !atom_is(wt, "u32"))
      return fail(g->ctx, expr, "file.seek requires i64 fd, i64 offset, u32 whence");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (file.seek %%%zu %%%zu %%%zu))", t, fv, ov, wv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.read_all")) {
    if (len != 2) return fail(g->ctx, expr, "file.read_all takes path");
    const anl_sexpr *pt = NULL; size_t pv = 0;
    if (!lower_expr(g, items[1], &pt, &pv)) return false;
    if (!atom_is(pt, "string")) return fail(g->ctx, expr, "file.read_all requires string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (file.read_all %%%zu))", t, pv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.write_all") || atom_is(head, "file.append_all")) {
    if (len != 3) return fail(g->ctx, expr, "file write_all takes path and data");
    const anl_sexpr *pt = NULL, *dt = NULL; size_t pv = 0, dv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !lower_expr(g, items[2], &dt, &dv)) return false;
    if (!atom_is(pt, "string") || !atom_is(dt, "string")) return fail(g->ctx, expr, "file write_all requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu %%%zu))", t, atom_is(head, "file.write_all") ? "file.write_all" : "file.append_all", pv, dv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.last_error")) {
    if (len != 1) return fail(g->ctx, expr, "file.last_error takes no operands");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (file.last_error))", t)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.mkdir") || atom_is(head, "file.rmdir")) {
    if (len != 2) return fail(g->ctx, expr, "file.mkdir/rmdir takes path");
    const anl_sexpr *pt = NULL; size_t pv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !atom_is(pt, "string")) return fail(g->ctx, expr, "file.mkdir/rmdir requires string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s %%%zu))", t,
                         atom_is(head, "file.mkdir") ? "file.mkdir" : "file.rmdir", pv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.remove")) {
    if (len != 2) return fail(g->ctx, expr, "file.remove takes path");
    const anl_sexpr *pt = NULL; size_t pv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !atom_is(pt, "string")) return fail(g->ctx, expr, "file.remove requires string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (file.remove %%%zu))", t, pv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.rename")) {
    if (len != 3) return fail(g->ctx, expr, "file.rename takes old and new path");
    const anl_sexpr *at = NULL, *bt = NULL; size_t av = 0, bv = 0;
    if (!lower_expr(g, items[1], &at, &av) || !lower_expr(g, items[2], &bt, &bv)) return false;
    if (!atom_is(at, "string") || !atom_is(bt, "string")) return fail(g->ctx, expr, "file.rename requires strings");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (file.rename %%%zu %%%zu))", t, av, bv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.size")) {
    if (len != 2) return fail(g->ctx, expr, "file.size takes path");
    const anl_sexpr *pt = NULL; size_t pv = 0;
    if (!lower_expr(g, items[1], &pt, &pv) || !atom_is(pt, "string")) return fail(g->ctx, expr, "file.size requires string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (file.size %%%zu))", t, pv)) return false;
    *out_type = make_type_atom("i64"); *out_temp = t; return true;
  }
  if (atom_is(head, "file.exists")) {
    if (len != 2) return fail(g->ctx, expr, "file.exists takes path");
    const anl_sexpr *pt = NULL; size_t pv = 0;
    if (!lower_expr(g, items[1], &pt, &pv)) return false;
    if (!atom_is(pt, "string")) return fail(g->ctx, expr, "file.exists requires string");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (file.exists %%%zu))", t, pv)) return false;
    *out_type = make_type_atom("bool"); *out_temp = t; return true;
  }
  if (atom_is(head, "stdin.read")) {
    if (len != 2) return fail(g->ctx, expr, "stdin.read takes count");
    const anl_sexpr *nt = NULL; size_t nv = 0;
    if (!lower_expr(g, items[1], &nt, &nv) || !atom_is(nt, "u64")) return fail(g->ctx, expr, "stdin.read requires u64");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (stdin.read %%%zu))", t, nv)) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "stdin.read_line") || atom_is(head, "stdin.read_all")) {
    if (len != 1) return fail(g->ctx, expr, "stdin read takes no operands");
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (%s))", t, atom_is(head, "stdin.read_line") ? "stdin.read_line" : "stdin.read_all")) return false;
    *out_type = make_type_atom("string"); *out_temp = t; return true;
  }
  if (atom_is(head, "print") || atom_is(head, "println") ||
      atom_is(head, "eprint") || atom_is(head, "eprintln")) {
    if (len != 2) return fail(g->ctx, expr, "print/println/eprint/eprintln requires one operand");
    const bool is_err = atom_is(head, "eprint") || atom_is(head, "eprintln");
    if (items[1]->kind == ANL_SEXPR_STRING) {
      anl_buf line; anl_buf_init(&line);
      bool ok = emit_str(g->ctx, &line, is_err ? "(eprint " : "(print ") &&
                 write_sexpr(g->ctx, &line, items[1]) &&
                 emit_str(g->ctx, &line, ")");
      if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
    } else {
      const anl_sexpr *ptype = NULL; size_t ptemp = 0;
      if (!lower_expr(g, items[1], &ptype, &ptemp)) return false;
      if (type_contains_fn_expr(ptype)) {
        return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "ANL",
                         "print does not support function values");
      }
      if (type_contains_closure_expr(ptype)) {
        return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "ANL",
                         "print does not support closure values");
      }
      if (!emit_block_line(g, is_err ? "(eprint %%%zu)" : "(print %%%zu)", ptemp)) return false;
    }
    if (atom_is(head, "println") || atom_is(head, "eprintln")) {
      if (!emit_block_line(g, is_err ? "(eprint \"\\n\")" : "(print \"\\n\")")) return false;
    }
    const size_t ut = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const unit))", ut)) return false;
    *out_type = make_type_atom("unit");
    *out_temp = ut;
    return true;
  }

  if (atom_is(head, "get")) {
    if (len != 3 || !is_atom(items[1]) || !is_atom(items[2])) {
      return fail(g->ctx, expr, "get takes a variable and a field");
    }
    anl_var *var = find_var(g, items[1]);
    anl_type_app var_app;
    if (var != NULL && var->is_borrow_capture) {
      if (!is_list(var->type) || var->type->as.list.len != 3u ||
          !atom_is(var->type->as.list.items[0], "ref") ||
          !type_expr_app_info(var->type->as.list.items[2], &var_app)) {
        return fail(g->ctx, expr, "get requires a struct variable");
      }
      const anl_sexpr *inn = var->type->as.list.items[2];
      const anl_sexpr *bdecl = find_type_decl(g->ctx, var_app.name);
      if (bdecl == NULL) {
        return fail(g->ctx, expr, "get requires a struct variable");
      }
      const anl_sexpr *field_type = NULL;
      size_t field_index = 0;
      if (!find_type_field(bdecl, items[2], &field_type, &field_index)) {
        return fail(g->ctx, items[2], "unknown struct field");
      }
      (void)field_index;
      field_type = subst_type_for_decl(g->ctx, bdecl, inn, field_type);
      if (field_type == NULL) return false;
      if (!type_is_copy_expr(field_type)) {
        return fail_fmt(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "ANL",
                        "cannot mutate shared borrow capture %.*s",
                        (int)items[1]->as.atom.len, items[1]->as.atom.data);
      }
      const size_t t = g->temp_counter++;
      if (!emit_block_line(g, "(let %%%zu (copy (field (deref $%.*s) %.*s)))",
                           t, (int)var->core_name->as.atom.len,
                           var->core_name->as.atom.data,
                           (int)items[2]->as.atom.len,
                           items[2]->as.atom.data)) {
        return false;
      }
      *out_type = field_type;
      *out_temp = t;
      return true;
    }
    if (var != NULL && var->is_borrow_mut_capture) {
      if (!is_list(var->type) || var->type->as.list.len != 3u ||
          !atom_is(var->type->as.list.items[0], "ref-mut") ||
          !type_expr_app_info(var->type->as.list.items[2], &var_app)) {
        return fail(g->ctx, expr, "get requires a struct variable");
      }
      const anl_sexpr *inn = var->type->as.list.items[2];
      const anl_sexpr *bdecl = find_type_decl(g->ctx, var_app.name);
      if (bdecl == NULL) {
        return fail(g->ctx, expr, "get requires a struct variable");
      }
      const anl_sexpr *field_type = NULL;
      size_t field_index = 0;
      if (!find_type_field(bdecl, items[2], &field_type, &field_index)) {
        return fail(g->ctx, items[2], "unknown struct field");
      }
      (void)field_index;
      field_type = subst_type_for_decl(g->ctx, bdecl, inn, field_type);
      if (field_type == NULL) return false;
      if (!type_is_copy_expr(field_type)) {
        return fail_fmt(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                        "moving out of borrow-mut closure capture %.*s is "
                        "not supported in this version",
                        (int)items[1]->as.atom.len, items[1]->as.atom.data);
      }
      const size_t t = g->temp_counter++;
      if (!emit_block_line(g, "(let %%%zu (copy (field (deref %%%zu) %.*s)))",
                           t, var->temp_id,
                           (int)items[2]->as.atom.len,
                           items[2]->as.atom.data)) {
        return false;
      }
      *out_type = field_type;
      *out_temp = t;
      return true;
    }
    if (var != NULL && var->is_temp &&
        var->borrow_source != (size_t)-1 &&
        var->borrow_source < g->var_count &&
        g->vars[var->borrow_source].is_borrow_mut_capture) {
      const anl_var *src = &g->vars[var->borrow_source];
      if (!is_list(var->type) || var->type->as.list.len != 3u ||
          (!atom_is(var->type->as.list.items[0], "ref") &&
           !atom_is(var->type->as.list.items[0], "ref-mut")) ||
          !type_expr_app_info(var->type->as.list.items[2], &var_app)) {
        return fail(g->ctx, expr, "get requires a struct variable");
      }
      const anl_sexpr *inn = var->type->as.list.items[2];
      const anl_sexpr *bdecl = find_type_decl(g->ctx, var_app.name);
      if (bdecl == NULL) {
        return fail(g->ctx, expr, "get requires a struct variable");
      }
      const anl_sexpr *field_type = NULL;
      size_t field_index = 0;
      if (!find_type_field(bdecl, items[2], &field_type, &field_index)) {
        return fail(g->ctx, items[2], "unknown struct field");
      }
      (void)field_index;
      field_type = subst_type_for_decl(g->ctx, bdecl, inn, field_type);
      if (field_type == NULL) return false;
      if (!type_is_copy_expr(field_type)) {
        return fail_fmt(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                        "moving out of borrow-mut closure capture %.*s is "
                        "not supported in this version",
                        (int)src->name->as.atom.len, src->name->as.atom.data);
      }
      const size_t t = g->temp_counter++;
      if (!emit_block_line(g, "(let %%%zu (copy (field (deref %%%zu) %.*s)))",
                           t, var->temp_id,
                           (int)items[2]->as.atom.len,
                           items[2]->as.atom.data)) {
        return false;
      }
      *out_type = field_type;
      *out_temp = t;
      return true;
    }
    if (var != NULL && var->borrow_mut_loan_count > 0u) {
      return fail_code(g->ctx, expr, ANL_DIAG_E_LOAN_CONFLICT, "ANL",
                       "place conflicts with an active loan");
    }
    if (var == NULL || !type_expr_app_info(var->type, &var_app)) {
      return fail(g->ctx, expr, "get requires a struct variable");
    }
    const anl_sexpr *decl = find_type_decl(g->ctx, var_app.name);
    if (decl == NULL) {
      return fail(g->ctx, expr, "get requires a struct variable");
    }
    const anl_sexpr *field_type = NULL;
    size_t field_index = 0;
    if (!find_type_field(decl, items[2], &field_type, &field_index)) {
      return fail(g->ctx, items[2], "unknown struct field");
    }
    (void)field_index;
    field_type = subst_type_for_decl(g->ctx, decl, var->type, field_type);
    if (field_type == NULL) return false;
    const bool fcopy = type_is_copy_expr(field_type);
    if (var->is_move_capture && !fcopy) {
      return fail_code(g->ctx, expr, ANL_DIAG_TYPE_INVALID, "ANL",
                       "cannot move out of owned closure capture; use set "
                       "or return a copied value");
    }
    if (!fcopy && var->borrow_loan_count > 0u) {
      return fail_code(g->ctx, expr, ANL_DIAG_E_LOAN_CONFLICT, "ANL",
                       "place conflicts with an active loan");
    }
    const size_t field_bmut_count =
        fcopy ? 0u : type_borrow_mut_closure_count(g->ctx, field_type, 0);
    const size_t var_bmut_count =
        field_bmut_count > 0u
            ? type_borrow_mut_closure_count(g->ctx, var->type, 0)
            : 0u;
    if (field_bmut_count > 0u &&
        field_bmut_count != var_bmut_count) {
      return fail_code(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "moving a borrow-mut closure out of an aggregate "
                       "holding multiple borrow-mut closures is not "
                       "supported in this version");
    }
    /* A field projection is only a partial move of the aggregate. Keep the
     * variable eligible for its scope/return cleanup in templates so the
     * concrete instance can drop the remaining fields (or the whole value
     * when the specialized field type is Copy). Non-generic lowering keeps
     * its existing byte-identical consumption behavior. */
    if (!fcopy && !var->is_move_capture &&
        g->ctx->cur_type_params == NULL) var->consumed = true;
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0 &&
                             anl_layout_contains_rawptr(g->ctx->module,
                                                        var->type);
    const size_t t = g->temp_counter++;
    if (!emit_block_line(g,
                         wrap_unsafe
                             ? "(let %%%zu (unsafe (%s (field $%.*s %.*s))))"
                             : "(let %%%zu (%s (field $%.*s %.*s)))",
                         t, fcopy ? "copy" : "move",
                         (int)var->core_name->as.atom.len,
                         var->core_name->as.atom.data,
                         (int)items[2]->as.atom.len,
                         items[2]->as.atom.data)) {
      return false;
    }
    if (field_bmut_count > 0u && var->borrowed_source_count > 0u &&
        !transfer_var_borrows_to_temp(g, var, t)) {
      return false;
    }
    *out_type = field_type;
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "make")) {
    if (len < 2) {
      return fail(g->ctx, expr, "make takes a type name");
    }
    const anl_sexpr *type_expr = items[1];
    if (!validate_type_expr(g->ctx, type_expr)) {
      return false;
    }
    anl_type_app app;
    if (!type_expr_app_info(type_expr, &app)) {
      return fail(g->ctx, expr, "make takes a type name");
    }
    const anl_sexpr *edecl = find_enum_decl(g->ctx, app.name);
    if (edecl != NULL) {
      if (len < 3 || !is_atom(items[2]))
        return fail(g->ctx, expr, "enum make needs a variant name");
      size_t vidx = 0; const anl_sexpr *variant = NULL;
      if (!find_enum_variant(edecl, items[2], &vidx, &variant))
        return fail(g->ctx, items[2], "unknown enum variant");
      size_t vfields = variant->as.list.len - 2u;
      if (len - 3u != vfields)
        return fail(g->ctx, expr, "enum variant field count mismatch");
      const size_t t = g->temp_counter++;
      size_t enum_borrow_sources[ANL_MAX_CLOSURE_CAPTURES];
      bool enum_borrow_sources_mut[ANL_MAX_CLOSURE_CAPTURES];
      size_t enum_borrow_count = 0u;
      anl_buf line; anl_buf_init(&line);
      bool ok = emitf(g->ctx, &line, "(let %%%zu (make.enum ", t) &&
                 write_core_type(g->ctx, &line, type_expr) &&
                 emit_str(g->ctx, &line, " ") &&
                 write_sexpr(g->ctx, &line, items[2]);
      for (size_t i = 3; ok && i < len; ++i) {
        const anl_sexpr *f = items[i];
        if (!is_list(f) || f->as.list.len != 3 ||
            !atom_is(f->as.list.items[0], "field") ||
            !is_atom(f->as.list.items[1])) {
          anl_buf_free(&line);
          return fail(g->ctx, f, "enum field must be (field NAME EXPR)");
        }
        bool exists = false;
        for (size_t j = 2; j < variant->as.list.len; ++j) {
          const anl_sexpr *vf = variant->as.list.items[j];
          if (is_list(vf) && vf->as.list.len == 3 &&
              atoms_equal(vf->as.list.items[1], f->as.list.items[1])) exists = true;
        }
        if (!exists) { anl_buf_free(&line); return fail(g->ctx, f->as.list.items[1], "unknown enum field"); }
        const anl_sexpr *vt = NULL; size_t vtemp = 0;
        if (!lower_expr(g, f->as.list.items[2], &vt, &vtemp)) { anl_buf_free(&line); return false; }
        append_temp_borrows(g, vtemp, enum_borrow_sources,
                            enum_borrow_sources_mut, &enum_borrow_count);
        ok = emit_str(g->ctx, &line, " (field ") &&
             write_sexpr(g->ctx, &line, f->as.list.items[1]) &&
             emitf(g->ctx, &line, " %%%zu)", vtemp);
      }
      ok = ok && emit_str(g->ctx, &line, "))");
      if (!ok || !emit_line_buf(g, &line)) { anl_buf_free(&line); return false; }
      if (enum_borrow_count > 0u &&
          !record_temp_borrow(g, t, enum_borrow_sources,
                              enum_borrow_sources_mut, enum_borrow_count)) {
        return false;
      }
      *out_type = type_expr;
      *out_temp = t;
      return true;
    }
    const anl_sexpr *decl = find_type_decl(g->ctx, app.name);
    if (decl == NULL) {
      return fail(g->ctx, type_expr, "unknown struct type");
    }
    const size_t result_temp = g->temp_counter++;
    size_t agg_borrow_sources[ANL_MAX_CLOSURE_CAPTURES];
    bool agg_borrow_sources_mut[ANL_MAX_CLOSURE_CAPTURES];
    size_t agg_borrow_count = 0u;
    const bool wrap_unsafe = !g->is_unsafe_fn && g->unsafe_depth > 0 &&
                             anl_layout_contains_rawptr(g->ctx->module,
                                                        type_expr);
    anl_buf line;
    anl_buf_init(&line);
    if (!emitf(g->ctx, &line,
               wrap_unsafe ? "(let %%%zu (unsafe (make.struct "
                           : "(let %%%zu (make.struct ",
               result_temp)) {
      anl_buf_free(&line);
      return false;
    }
    if (!write_core_type(g->ctx, &line, type_expr)) {
      anl_buf_free(&line);
      return false;
    }
    for (size_t i = 2; i < len; ++i) {
      const anl_sexpr *field = items[i];
      if (!is_list(field) || field->as.list.len != 3 ||
          !is_atom(field->as.list.items[1])) {
        anl_buf_free(&line);
        return fail(g->ctx, field, "make field must be (field NAME EXPR)");
      }
      const anl_sexpr *field_type = NULL;
      size_t field_index = 0;
      if (!find_type_field(decl, field->as.list.items[1], &field_type,
                           &field_index)) {
        anl_buf_free(&line);
        return fail(g->ctx, field->as.list.items[1], "unknown struct field");
      }
      (void)field_index;
      field_type = subst_type_for_decl(g->ctx, decl, type_expr, field_type);
      if (field_type == NULL) {
        anl_buf_free(&line);
        return false;
      }
      const anl_sexpr *value_type = NULL;
      size_t value_temp = 0;
      if (!lower_expr(g, field->as.list.items[2], &value_type, &value_temp)) {
        anl_buf_free(&line);
        return false;
      }
      if (!type_assignable_expr(value_type, field_type)) {
        anl_buf_free(&line);
        if (type_involves_rawptr(g->ctx, field_type) ||
            type_involves_rawptr(g->ctx, value_type)) {
          return fail_code(g->ctx, field, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                           "make field raw pointer type mismatch");
        }
        if (type_contains_closure_expr(field_type) ||
            type_contains_closure_expr(value_type)) {
          return fail_code(g->ctx, field, ANL_DIAG_TYPE_MISMATCH, "ANL",
                           "field value type mismatch");
        }
        return fail(g->ctx, field, "field value type mismatch");
      }
      if (!emitf(g->ctx, &line, " (field %.*s %%%zu)",
                 (int)field->as.list.items[1]->as.atom.len,
                 field->as.list.items[1]->as.atom.data, value_temp)) {
        anl_buf_free(&line);
        return false;
      }
      append_temp_borrows(g, value_temp, agg_borrow_sources,
                          agg_borrow_sources_mut, &agg_borrow_count);
    }
    if (!emit_append(g->ctx, &line, wrap_unsafe ? ")))" : "))",
                    wrap_unsafe ? 3u : 2u) ||
        !anl_buf_append(&g->blocks[g->current_block].code, "          ", 10) ||
        !anl_buf_append(&g->blocks[g->current_block].code, line.data,
                       line.len) ||
        !block_line_end(g)) {
      anl_buf_free(&line);
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    anl_buf_free(&line);
    if (agg_borrow_count > 0u &&
        !record_temp_borrow(g, result_temp, agg_borrow_sources,
                            agg_borrow_sources_mut, agg_borrow_count)) {
      return false;
    }
    *out_type = type_expr;
    *out_temp = result_temp;
    return true;
  }

  if (atom_is(head, "closure")) {
    return lower_closure_expr(g, expr, out_type, out_temp);
  }

  if (atom_is(head, "fnref")) {
    if (len == 2 && is_list(items[1])) {
      const anl_sexpr *target = items[1];
      if (!is_form(target, "inst") || target->as.list.len < 2 ||
          !is_atom(target->as.list.items[1])) {
        return fail_fmt(g->ctx, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "inst must be (inst NAME TYPE...)");
      }
      const anl_sexpr *name = target->as.list.items[1];
      anl_fn_info *info = find_fn_info(g->ctx, name);
      if (info == NULL) {
        return fail_fmt(g->ctx, name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown function %.*s", (int)name->as.atom.len,
                        name->as.atom.data);
      }
      if (info->type_params == NULL) {
        return fail_fmt(g->ctx, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "function %.*s is not generic",
                        (int)name->as.atom.len, name->as.atom.data);
      }
      const anl_sexpr *params_inner = type_params_inner(info->type_params);
      const size_t arity = is_list(params_inner)
          ? params_inner->as.list.len : 0u;
      const size_t actual = target->as.list.len - 2u;
      if (actual != arity) {
        return fail_fmt(
            g->ctx, target, ANL_DIAG_TYPE_MISMATCH, "TYPE",
            "function %.*s expects %zu type argument%s, got %zu",
            (int)name->as.atom.len, name->as.atom.data, arity,
            arity == 1 ? "" : "s", actual);
      }
      for (size_t i = 2; i < target->as.list.len; ++i) {
        if (!validate_type_expr_flags(g->ctx, target->as.list.items[i],
                                      g->ctx->cur_type_params, true,
                                      false)) {
          return false;
        }
      }
      const anl_sexpr *fn_type = make_fn_type_from_info(g, info);
      if (fn_type == NULL) {
        return false;
      }
      fn_type = subst_type_for_fn(g->ctx, info->type_params, target, fn_type);
      if (fn_type == NULL) {
        return false;
      }
      const size_t t = g->temp_counter++;
      anl_buf line;
      anl_buf_init(&line);
      bool ok = emitf(g->ctx, &line, "(let %%%zu (fnref ", t) &&
                 write_core_type(g->ctx, &line, target) &&
                 emit_str(g->ctx, &line, "))");
      if (!ok) {
        anl_buf_free(&line);
        g->ctx->oom = true;
        g->ctx->failed = true;
        return false;
      }
      if (!emit_line_buf(g, &line)) {
        return false;
      }
      *out_type = fn_type;
      *out_temp = t;
      return true;
    }
    if (len != 2 || !is_atom(items[1])) {
      return fail(g->ctx, expr, "fnref takes a function name");
    }
    anl_fn_info *info = find_fn_info(g->ctx, items[1]);
    if (info == NULL) {
      if (find_var(g, items[1]) != NULL ||
          find_type_decl(g->ctx, items[1]) != NULL ||
          find_enum_decl(g->ctx, items[1]) != NULL) {
        return fail(g->ctx, items[1], "fnref target is not a function");
      }
      return fail_code(g->ctx, items[1], ANL_DIAG_UNKNOWN_NAME, "ANL",
                       "function is not visible");
    }
    if (info->type_params != NULL) {
      return fail_fmt(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "generic function %.*s cannot be used as a function value",
                      (int)items[1]->as.atom.len, items[1]->as.atom.data);
    }
    const anl_sexpr *fn_type = make_fn_type_from_info(g, info);
    if (fn_type == NULL) {
      return false;
    }
    const size_t t = g->temp_counter++;
    anl_buf line;
    anl_buf_init(&line);
    bool ok = emitf(g->ctx, &line, "(let %%%zu (fnref ", t) &&
               write_sexpr(g->ctx, &line, items[1]) &&
               emit_str(g->ctx, &line, "))");
    if (!ok) {
      anl_buf_free(&line);
      g->ctx->oom = true;
      g->ctx->failed = true;
      return false;
    }
    if (!emit_line_buf(g, &line)) {
      return false;
    }
    *out_type = fn_type;
    *out_temp = t;
    return true;
  }

  if (atom_is(head, "call.fn")) {
    return lower_indirect_call(g, expr, out_type, out_temp, false, NULL);
  }

  if (atom_is(head, "dyn.make")) {
    return lower_dyn_make(g, expr, out_type, out_temp);
  }

  if (atom_is(head, "call.dyn")) {
    return lower_call_dyn(g, expr, out_type, out_temp, false);
  }

  if (atom_is(head, "method")) {
    return lower_method_value(g, expr, out_type, out_temp);
  }

  if (atom_is(head, "call.trait")) {
    return lower_call_trait(g, expr, out_type, out_temp, false, NULL);
  }

  if (atom_is(head, "const.trait")) {
    return lower_const_trait(g, expr, out_type, out_temp);
  }

  if (atom_is(head, "call")) {
    return lower_call(g, expr, out_type, out_temp, false, NULL);
  }

  if (is_atom(head) && head->as.atom.len >= 5 &&
      memcmp(head->as.atom.data, "sync.", 5) == 0) {
    return fail_code(g->ctx, head, ANL_DIAG_UNKNOWN_NAME, "NAME",
                     "unknown sync builtin");
  }
  if (is_atom(head) && head->as.atom.len >= 7 &&
      memcmp(head->as.atom.data, "thread.", 7) == 0) {
    return fail_code(g->ctx, head, ANL_DIAG_UNKNOWN_NAME, "NAME",
                     "unknown thread builtin");
  }
  if (is_mutable_global_form_anl(expr)) {
    return fail_code(g->ctx, expr, ANL_DIAG_UNSUPPORTED, "ANL",
                     "mutable global declarations are not supported in AnLang 1.x");
  }
  return fail(g->ctx, expr, "unknown expression form");
}

static bool lower_stmt_inner(anl_fn_gen *g, const anl_sexpr *stmt,
                             bool *terminated);

static bool lower_stmt(anl_fn_gen *g, const anl_sexpr *stmt, bool *terminated) {
  const anl_sexpr *saved = g->cur_src;
  g->cur_src = stmt;
  const bool ok = lower_stmt_inner(g, stmt, terminated);
  g->cur_src = saved;
  return ok;
}

static bool lower_stmt_inner(anl_fn_gen *g, const anl_sexpr *stmt,
                             bool *terminated) {
  *terminated = false;
  if (!is_list(stmt) || stmt->as.list.len == 0 ||
      !is_atom(stmt->as.list.items[0])) {
    return fail(g->ctx, stmt, "invalid statement");
  }
  const anl_sexpr **items = (const anl_sexpr **)stmt->as.list.items;
  const size_t len = stmt->as.list.len;
  const anl_sexpr *head = items[0];
  if (atom_is(head, "let")) {
    if (len != 3 || !is_atom(items[1])) {
      return fail(g->ctx, stmt, "let must be (let NAME EXPR)");
    }
    if (name_is_local(g, items[1])) {
      return fail(g->ctx, items[1], "duplicate local name");
    }
    const anl_sexpr *type = NULL;
    size_t temp = 0;
    if (!lower_expr(g, items[2], &type, &temp)) {
      return false;
    }
    if (type_is_synthetic(type)) {
      return add_temp_var(g, items[1], type, temp);
    }
    if (!add_var(g, items[1], type) || !add_local_decl(g, items[1], type)) {
      return false;
    }
    g->vars[g->var_count - 1u].auto_drop = (g->branch_depth == 0);
    if (!assign_var_borrows(g, temp, &g->vars[g->var_count - 1u])) {
      return false;
    }
    return emit_block_line(g, "(store $%.*s %%%zu)",
                           (int)items[1]->as.atom.len,
                           items[1]->as.atom.data, temp);
  }
  if (atom_is(head, "drop")) {
    if (len != 2 || !is_atom(items[1])) {
      return fail(g->ctx, stmt, "drop takes one variable");
    }
    anl_var *dvar = find_var(g, items[1]);
    if (dvar == NULL) {
      return fail(g->ctx, items[1], "unknown variable");
    }
    if (dvar->borrow_mut_loan_count > 0u) {
      return fail_code(g->ctx, items[1], ANL_DIAG_E_LOAN_CONFLICT, "ANL",
                       "place conflicts with an active loan");
    }
    if (dvar->is_borrow_mut_capture) {
      return fail_fmt(g->ctx, items[1], ANL_DIAG_UNSUPPORTED, "TYPE",
                      "dropping borrow-mut closure capture %.*s is not "
                      "supported in this version",
                      (int)items[1]->as.atom.len,
                      items[1]->as.atom.data);
    }
    if (dvar->is_borrow_capture) {
      return fail_fmt(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "ANL",
                      "cannot mutate shared borrow capture %.*s",
                      (int)items[1]->as.atom.len,
                      items[1]->as.atom.data);
    }
    if (dvar->is_copy_capture) {
      return fail_fmt(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "ANL",
                      "cannot mutate copy capture %.*s",
                      (int)items[1]->as.atom.len,
                      items[1]->as.atom.data);
    }
    if (dvar->is_move_capture) {
      return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "ANL",
                       "cannot move out of owned closure capture; use set "
                       "or return a copied value");
    }
    if (dvar->borrow_loan_count > 0u) {
      return fail_code(g->ctx, items[1], ANL_DIAG_E_LOAN_CONFLICT, "ANL",
                       "place conflicts with an active loan");
    }
    dvar->consumed = true;
    if (type_is_closure_expr(dvar->type)) {
      if (!emit_block_line(g, "(closure.drop $%.*s)",
                           (int)dvar->core_name->as.atom.len,
                           dvar->core_name->as.atom.data)) {
        return false;
      }
      release_var_borrows(g, dvar);
      return true;
    }
    if (!emit_block_line(g, "(drop $%.*s)",
                         (int)items[1]->as.atom.len,
                         items[1]->as.atom.data)) {
      return false;
    }
    release_var_borrows(g, dvar);
    return true;
  }
  if (atom_is(head, "defer")) {
    return lower_defer_stmt(g, stmt);
  }
  if (atom_is(head, "return")) {
    if (len == 1) {
      if (!type_is_unit_expr(g->info->ret_form->as.list.items[1])) {
        return fail(g->ctx, stmt, "return needs a value");
      }
      if (!emit_auto_drops(g) || !emit_capture_restores(g) ||
          !emit_block_line(g, "(return)")) {
        return false;
      }
      *terminated = true;
      return true;
    }
    if (len != 2) {
      return fail(g->ctx, stmt, "invalid return");
    }
    const anl_sexpr *type = NULL;
    size_t temp = 0;
    if (!lower_expr(g, items[1], &type, &temp)) {
      return false;
    }
    const anl_sexpr *escape_region =
        type_first_borrow_closure_region(g->ctx, type, 0);
    if (escape_region != NULL) {
      return fail_fmt(g->ctx, stmt, ANL_DIAG_E_REGION_ESCAPE, "REGION",
                      "closure escapes captured region %.*s",
                      (int)escape_region->as.atom.len,
                      escape_region->as.atom.data);
    }
    if (!type_assignable_expr(type, g->info->ret_form->as.list.items[1])) {
      if (type_involves_rawptr(g->ctx, type) ||
          type_involves_rawptr(g->ctx,
                               g->info->ret_form->as.list.items[1])) {
        return fail_code(g->ctx, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "return raw pointer type mismatch");
      }
      if (type_contains_closure_expr(type) ||
          type_contains_closure_expr(g->info->ret_form->as.list.items[1])) {
        return fail_code(g->ctx, stmt, ANL_DIAG_TYPE_MISMATCH, "ANL",
                         "return type mismatch");
      }
      return fail(g->ctx, stmt, "return type mismatch");
    }
    if (!emit_auto_drops(g)) return false;
    if (!emit_capture_restores(g)) return false;
    if (!emit_block_line(g, "(return %%%zu)", temp)) {
      return false;
    }
    *terminated = true;
    return true;
  }
  if (atom_is(head, "write")) {
    if (len != 3 || !is_atom(items[1])) {
      return fail(g->ctx, stmt, "write must be (write REF EXPR)");
    }
    anl_var *ref = find_var(g, items[1]);
    if (ref != NULL && ref->is_borrow_capture) {
      return fail_fmt(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "ANL",
                      "cannot mutate shared borrow capture %.*s",
                      (int)items[1]->as.atom.len, items[1]->as.atom.data);
    }
    if (ref == NULL || !ref->is_temp || !is_list(ref->type) ||
        ref->type->as.list.len != 3 ||
        !atom_is(ref->type->as.list.items[0], "ref-mut")) {
      return fail(g->ctx, items[1], "write requires a mutable reference");
    }
    const anl_sexpr *value_type = NULL;
    size_t value_temp = 0;
    if (!lower_expr(g, items[2], &value_type, &value_temp)) {
      return false;
    }
    if (!sexpr_equal(value_type, ref->type->as.list.items[2])) {
      return fail(g->ctx, stmt, "write value type mismatch");
    }
    if (!emit_block_line(g, "(store (deref %%%zu) %%%zu)", ref->temp_id,
                         value_temp)) {
      return false;
    }
    const size_t unit_temp = g->temp_counter++;
    return emit_block_line(g, "(let %%%zu (const unit))", unit_temp);
  }
  if (atom_is(head, "set")) {
    if (len != 3 || !is_atom(items[1])) {
      return fail(g->ctx, stmt, "set must be (set NAME EXPR)");
    }
    anl_var *var = find_var(g, items[1]);
    if (var == NULL) {
      return fail(g->ctx, items[1], "unknown variable");
    }
    if (var->borrow_mut_loan_count > 0u) {
      return fail_code(g->ctx, items[1], ANL_DIAG_E_LOAN_CONFLICT, "ANL",
                       "place conflicts with an active loan");
    }
    if (var->is_borrow_mut_capture) {
      return fail_fmt(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "ANL",
                      "cannot reassign borrow-mut closure capture %.*s",
                      (int)items[1]->as.atom.len, items[1]->as.atom.data);
    }
    if (var->is_borrow_capture) {
      return fail_fmt(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "ANL",
                      "cannot mutate shared borrow capture %.*s",
                      (int)items[1]->as.atom.len, items[1]->as.atom.data);
    }
    if (var->is_copy_capture) {
      return fail_fmt(g->ctx, items[1], ANL_DIAG_TYPE_INVALID, "ANL",
                      "cannot mutate copy capture %.*s",
                      (int)items[1]->as.atom.len, items[1]->as.atom.data);
    }
    if (var->borrow_loan_count > 0u) {
      return fail_code(g->ctx, items[1], ANL_DIAG_E_LOAN_CONFLICT, "ANL",
                       "place conflicts with an active loan");
    }
    const anl_sexpr *value_type = NULL;
    size_t value_temp = 0;
    if (!lower_expr(g, items[2], &value_type, &value_temp)) {
      return false;
    }
    if (!type_assignable_expr(value_type, var->type)) {
      if (type_involves_rawptr(g->ctx, var->type) ||
          type_involves_rawptr(g->ctx, value_type)) {
        return fail_code(g->ctx, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "set raw pointer type mismatch");
      }
      return fail(g->ctx, stmt, "set value type mismatch");
    }
    if (g->closure_lift && var->is_move_capture &&
        type_contains_borrow_mut_closure(g->ctx, value_type, 0u)) {
      return fail_code(g->ctx, items[2], ANL_DIAG_UNSUPPORTED, "TYPE",
                       "nested closure captures of borrow-mut closures are "
                       "not supported in this version");
    }
    const size_t old_temp = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (move $%.*s))", old_temp,
                         (int)var->core_name->as.atom.len,
                         var->core_name->as.atom.data)) {
      return false;
    }
    if (!is_fn_type_form(var->type) &&
        !emit_block_line(g, "(drop %%%zu)", old_temp)) {
      return false;
    }
    if (!emit_block_line(g, "(store $%.*s %%%zu)",
                         (int)var->core_name->as.atom.len,
                         var->core_name->as.atom.data, value_temp)) {
      return false;
    }
    release_var_borrows(g, var);
    if (!assign_var_borrows(g, value_temp, var)) {
      return false;
    }
    var->consumed = false;
    return true;
  }
  if (atom_is(head, "while")) {
    if (len != 3 || !is_form(items[2], "do")) {
      return fail(g->ctx, stmt, "while must be (while COND (do ...))");
    }
    const size_t id = g->while_counter++;
    if (!emit_block_line(g, "(br @while_head%zu)", id) ||
        !start_block(g, "while_head%zu", id)) {
      return false;
    }
    const anl_sexpr *cond_type = NULL;
    size_t cond_temp = 0;
    if (!lower_expr(g, items[1], &cond_type, &cond_temp)) {
      free_gen_blocks(g);
      return false;
    }
    if (!type_is_bool_expr(cond_type)) {
      free_gen_blocks(g);
      return fail(g->ctx, items[1], "while condition must have type bool");
    }
    if (!emit_block_line(g,
                         "(switch %%%zu (case true @while_body%zu) "
                         "(case false @while_exit%zu))",
                         cond_temp, id, id) ||
        !start_block(g, "while_body%zu", id)) {
      free_gen_blocks(g);
      return false;
    }
    bool body_terminated = false;
    if (!push_scope(g, true)) {
      free_gen_blocks(g);
      return false;
    }
    g->branch_depth += 1;
    if (g->loop_depth < 16u) {
      g->loop_ids[g->loop_depth] = id;
      g->loop_is_for[g->loop_depth] = false;
    }
    g->loop_depth += 1;
    for (size_t i = 1; i < items[2]->as.list.len; ++i) {
      if (body_terminated) {
        g->loop_depth -= 1; g->branch_depth -= 1;
        free_gen_blocks(g);
        return fail(g->ctx, items[2]->as.list.items[i],
                    "statement after break/continue/return");
      }
      if (!lower_stmt(g, items[2]->as.list.items[i], &body_terminated)) {
        g->loop_depth -= 1; g->branch_depth -= 1;
        free_gen_blocks(g);
        return false;
      }
    }
    g->loop_depth -= 1;
    g->branch_depth -= 1;
    if (!body_terminated && !emit_current_scope_cleanup(g)) {
      free_gen_blocks(g);
      return false;
    }
    pop_scope(g);
    if (!body_terminated && !emit_block_line(g, "(br @while_head%zu)", id)) {
      free_gen_blocks(g);
      return false;
    }
    if (!start_block(g, "while_exit%zu", id)) {
      free_gen_blocks(g);
      return false;
    }
    return true;
  }
  if (atom_is(head, "loop")) {
    if (len != 2 || !is_form(items[1], "do")) {
      return fail(g->ctx, stmt, "loop must be (loop (do ...))");
    }
    const size_t id = g->while_counter++;
    const size_t cond = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const bool true))", cond) ||
        !emit_block_line(g, "(br @while_head%zu)", id) ||
        !start_block(g, "while_head%zu", id) ||
        !emit_block_line(g, "(switch %%%zu (case true @while_body%zu) "
                         "(case false @while_exit%zu))", cond, id, id) ||
        !start_block(g, "while_body%zu", id)) { free_gen_blocks(g); return false; }
    bool body_terminated = false;
    if (!push_scope(g, true)) { free_gen_blocks(g); return false; }
    g->branch_depth += 1;
    if (g->loop_depth < 16u) {
      g->loop_ids[g->loop_depth] = id;
      g->loop_is_for[g->loop_depth] = false;
    }
    g->loop_depth += 1;
    for (size_t i = 1; i < items[1]->as.list.len; ++i) {
      if (body_terminated) {
        g->loop_depth -= 1; g->branch_depth -= 1;
        free_gen_blocks(g);
        return fail(g->ctx, items[1]->as.list.items[i], "statement after break/continue/return");
      }
      if (!lower_stmt(g, items[1]->as.list.items[i], &body_terminated)) {
        g->loop_depth -= 1; g->branch_depth -= 1;
        free_gen_blocks(g); return false;
      }
    }
    g->loop_depth -= 1;
    g->branch_depth -= 1;
    if (!body_terminated && !emit_current_scope_cleanup(g)) { free_gen_blocks(g); return false; }
    pop_scope(g);
    if (!body_terminated && !emit_block_line(g, "(br @while_head%zu)", id)) { free_gen_blocks(g); return false; }
    if (!start_block(g, "while_exit%zu", id)) { free_gen_blocks(g); return false; }
    return true;
  }
  if (atom_is(head, "for")) {
    if (len != 5 || !is_atom(items[1]) || !is_form(items[4], "do")) {
      return fail(g->ctx, stmt, "for must be (for VAR START END (do ...))");
    }
    const anl_sexpr *st = NULL, *et = NULL;
    size_t sv = 0, ev = 0;
    if (!lower_expr(g, items[2], &st, &sv) || !lower_expr(g, items[3], &et, &ev)) return false;
    if (!is_atom(st) || (!atom_is(st, "u32") && !atom_is(st, "u64"))) {
      return fail(g->ctx, items[2], "for loop variable must be u32 or u64");
    }
    if (!sexpr_equal(st, et)) return fail(g->ctx, items[3], "for end type mismatch");
    if (!add_local_decl(g, items[1], st) || !add_var(g, items[1], st)) return false;
    const size_t one = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (const %.*s 1))", one,
                         (int)st->as.atom.len, st->as.atom.data)) return false;
    if (!emit_block_line(g, "(store $%.*s %%%zu)",
                         (int)items[1]->as.atom.len, items[1]->as.atom.data, sv)) return false;
    const size_t id = g->while_counter++;
    if (!emit_block_line(g, "(br @while_head%zu)", id) ||
        !start_block(g, "while_head%zu", id)) { free_gen_blocks(g); return false; }
    const size_t cur = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (copy $%.*s))", cur,
                         (int)items[1]->as.atom.len, items[1]->as.atom.data)) { free_gen_blocks(g); return false; }
    const size_t cond = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (cmp lt %.*s %%%zu %%%zu))", cond,
                         (int)st->as.atom.len, st->as.atom.data, cur, ev)) { free_gen_blocks(g); return false; }
    if (!emit_block_line(g, "(switch %%%zu (case true @while_body%zu) (case false @while_exit%zu))",
                         cond, id, id) ||
        !start_block(g, "while_body%zu", id)) { free_gen_blocks(g); return false; }
    bool body_terminated = false;
    if (!push_scope(g, true)) { free_gen_blocks(g); return false; }
    g->branch_depth += 1;
    if (g->loop_depth < 16u) {
      g->loop_ids[g->loop_depth] = id;
      g->loop_is_for[g->loop_depth] = true;
    }
    g->loop_depth += 1;
    for (size_t i = 1; i < items[4]->as.list.len; ++i) {
      if (body_terminated) {
        g->loop_depth -= 1; g->branch_depth -= 1;
        free_gen_blocks(g);
        return fail(g->ctx, items[4]->as.list.items[i], "statement after break/continue/return");
      }
      if (!lower_stmt(g, items[4]->as.list.items[i], &body_terminated)) {
        g->loop_depth -= 1; g->branch_depth -= 1;
        free_gen_blocks(g); return false;
      }
    }
    g->loop_depth -= 1;
    g->branch_depth -= 1;
    if (!body_terminated && !emit_current_scope_cleanup(g)) { free_gen_blocks(g); return false; }
    pop_scope(g);
    if (!body_terminated && !emit_block_line(g, "(br @for_inc%zu)", id)) { free_gen_blocks(g); return false; }
    if (!start_block(g, "for_inc%zu", id)) { free_gen_blocks(g); return false; }
    const size_t cur2 = g->temp_counter++;
    const size_t next = g->temp_counter++;
    const size_t old = g->temp_counter++;
    if (!emit_block_line(g, "(let %%%zu (copy $%.*s))", cur2,
                         (int)items[1]->as.atom.len, items[1]->as.atom.data) ||
        !emit_block_line(g, "(let %%%zu (arith wrap add %.*s %%%zu %%%zu))", next,
                         (int)st->as.atom.len, st->as.atom.data, cur2, one) ||
        !emit_block_line(g, "(let %%%zu (move $%.*s))", old,
                         (int)items[1]->as.atom.len, items[1]->as.atom.data) ||
        !emit_block_line(g, "(drop %%%zu)", old) ||
        !emit_block_line(g, "(store $%.*s %%%zu)",
                         (int)items[1]->as.atom.len, items[1]->as.atom.data, next) ||
        !emit_block_line(g, "(br @while_head%zu)", id)) { free_gen_blocks(g); return false; }
    if (!start_block(g, "while_exit%zu", id)) { free_gen_blocks(g); return false; }
    return true;
  }
  if (atom_is(head, "call.trait")) {
    const anl_sexpr *type = NULL;
    size_t temp = 0;
    if (!lower_call_trait(g, stmt, &type, &temp, true, NULL)) {
      return false;
    }
    (void)type;
    (void)temp;
    return true;
  }
  if (atom_is(head, "call.dyn")) {
    const anl_sexpr *type = NULL;
    size_t temp = 0;
    if (!lower_call_dyn(g, stmt, &type, &temp, true)) {
      return false;
    }
    (void)type;
    (void)temp;
    return true;
  }
  if (atom_is(head, "call")) {
    const anl_sexpr *type = NULL;
    size_t temp = 0;
    if (!lower_call(g, stmt, &type, &temp, true, NULL)) {
      return false;
    }
    (void)temp;
    return true;
  }
  if (atom_is(head, "call.fn")) {
    const anl_sexpr *type = NULL;
    size_t temp = 0;
    if (!lower_indirect_call(g, stmt, &type, &temp, true, NULL)) {
      return false;
    }
    (void)type;
    (void)temp;
    return true;
  }
  if (atom_is(head, "if")) {
    if (len != 4)
      return fail(g->ctx, stmt, "statement if must be (if COND (do ...) (do ...))");
    const anl_sexpr *ct = NULL; size_t c = 0;
    if (!lower_expr(g, items[1], &ct, &c)) return false;
    if (!type_is_bool_expr(ct))
      return fail(g->ctx, items[1], "if condition must have type bool");
    const size_t id = g->while_counter++; /* unique block id namespace */
    if (!emit_block_line(g, "(switch %%%zu (case true @sif_then%zu) "
                            "(case false @sif_else%zu))", c, id, id) ||
        !start_block(g, "sif_then%zu", id)) return false;
    bool then_term = false;
    if (!push_scope(g, false)) return false;
    if (is_form(items[2], "do")) {
      for (size_t i = 1; i < items[2]->as.list.len; ++i) {
        if (then_term) return fail(g->ctx, items[2]->as.list.items[i], "statement after terminator");
        if (!lower_stmt(g, items[2]->as.list.items[i], &then_term)) return false;
      }
    } else if (!lower_stmt(g, items[2], &then_term)) {
      return false;
    }
    if (!then_term && !emit_current_scope_cleanup(g)) return false;
    pop_scope(g);
    if (!then_term && !emit_block_line(g, "(br @sif_join%zu)", id)) return false;
    if (!start_block(g, "sif_else%zu", id)) return false;
    bool else_term = false;
    if (!push_scope(g, false)) return false;
    if (is_form(items[3], "do")) {
      for (size_t i = 1; i < items[3]->as.list.len; ++i) {
        if (else_term) return fail(g->ctx, items[3]->as.list.items[i], "statement after terminator");
        if (!lower_stmt(g, items[3]->as.list.items[i], &else_term)) return false;
      }
    } else if (!lower_stmt(g, items[3], &else_term)) {
      return false;
    }
    if (!else_term && !emit_current_scope_cleanup(g)) return false;
    pop_scope(g);
    if (!else_term && !emit_block_line(g, "(br @sif_join%zu)", id)) return false;
    if (!then_term || !else_term) {
      if (!start_block(g, "sif_join%zu", id)) return false;
      *terminated = false;
    } else {
      *terminated = true;
    }
    return true;
  }
  if (atom_is(head, "abort")) {
    if (len != 1) return fail(g->ctx, stmt, "abort takes no arguments");
    if (!emit_block_line(g, "(abort)")) return false;
    *terminated = true;
    return true;
  }
  if (atom_is(head, "yield")) {
    return fail_code(g->ctx, stmt, ANL_DIAG_UNSUPPORTED, "TYPE",
                     "yield is only allowed inside a (coro ...) body");
  }
  if (atom_is(head, "break") || atom_is(head, "continue")) {
    if (len != 1) return fail(g->ctx, stmt, "break/continue takes no arguments");
    if (g->loop_depth == 0) return fail(g->ctx, stmt, "break/continue outside loop");
    const size_t id = g->loop_ids[g->loop_depth - 1u];
    if (!emit_loop_exit_drops(g)) return false;
    if (atom_is(head, "break")) {
      if (!emit_block_line(g, "(br @while_exit%zu)", id)) return false;
    } else if (g->loop_is_for[g->loop_depth - 1u]) {
      if (!emit_block_line(g, "(br @for_inc%zu)", id)) return false;
    } else {
      if (!emit_block_line(g, "(br @while_head%zu)", id)) return false;
    }
    *terminated = true;
    return true;
  }
  {
    const anl_sexpr *type = NULL;
    size_t temp = 0;
    if (!lower_expr(g, stmt, &type, &temp)) {
      return false;
    }
    if (!type_is_unit_expr(type)) {
      return fail(g->ctx, stmt,
                  "expression statement must have unit type");
    }
    (void)temp;
    return true;
  }
}

static bool parse_fn_info(anl_ctx *ctx, const anl_sexpr *fn, size_t order) {
  if (!is_form(fn, "fn") || fn->as.list.len < 5 ||
      !is_atom(fn->as.list.items[1])) {
    return fail(ctx, fn, "function must be (fn NAME (params ...) (ret T) (effects ...) BODY)");
  }
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    if (trait_super_clause_item_anl(fn->as.list.items[i])) {
      return fail_code(ctx, fn->as.list.items[i], ANL_DIAG_TYPE_INVALID, "TYPE",
                       "supertrait clause is only allowed in trait declarations");
    }
  }
  const anl_sexpr *fn_name = fn->as.list.items[1];
  if (name_has_reserved_prefix(fn_name)) {
    return fail_fmt(ctx, fn_name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                    "name %.*s uses reserved prefix %s",
                    (int)fn_name->as.atom.len, fn_name->as.atom.data,
                    reserved_prefix_name(fn_name));
  }
  if (ctx->fn_count >= ANL_MAX_FUNCS) {
    return fail(ctx, fn, "too many functions");
  }
  size_t pos = 2;
  while (pos < fn->as.list.len &&
         (is_form(fn->as.list.items[pos], "private") ||
          is_form(fn->as.list.items[pos], "pub"))) {
    if (fn->as.list.items[pos]->as.list.len != 1)
      return fail(ctx, fn->as.list.items[pos], "visibility annotation takes no arguments");
    pos += 1;
  }
  const anl_sexpr *doc_form = NULL;
  const anl_sexpr *inline_form = NULL;
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "inline")) {
    if (fn->as.list.items[pos]->as.list.len != 1)
      return fail(ctx, fn->as.list.items[pos], "inline annotation takes no arguments");
    inline_form = fn->as.list.items[pos];
    pos += 1;
  }
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "doc")) {
    doc_form = fn->as.list.items[pos];
    pos += 1;
  }
  const anl_sexpr *type_params_form = NULL;
  const anl_sexpr *params_inner = NULL;
  if (pos < fn->as.list.len &&
      is_form(fn->as.list.items[pos], "type-params")) {
    type_params_form = fn->as.list.items[pos];
    params_inner = validate_type_params_form(ctx, type_params_form);
    if (params_inner == NULL) return false;
    pos += 1;
  }
  const anl_sexpr *saved_params = ctx->cur_type_params;
  ctx->cur_type_params = params_inner;
  const anl_sexpr *bounds_form = NULL;
  if (pos < fn->as.list.len &&
      (is_form(fn->as.list.items[pos], "bounds") ||
       is_form(fn->as.list.items[pos], "where"))) {
    bounds_form = fn->as.list.items[pos];
    if (!validate_bounds_clause_anl(ctx, bounds_form)) {
      ctx->cur_type_params = saved_params;
      return false;
    }
    pos += 1;
  }
  if (pos < fn->as.list.len &&
      (is_form(fn->as.list.items[pos], "bounds") ||
       is_form(fn->as.list.items[pos], "where"))) {
    ctx->cur_type_params = saved_params;
    return fail_code(ctx, fn->as.list.items[pos], ANL_DIAG_TYPE_INVALID, "TYPE",
                     "function cannot declare both bounds and where or duplicate clauses");
  }
  const anl_sexpr *regions_form = NULL;
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "regions")) {
    regions_form = validate_regions_form(ctx, fn->as.list.items[pos]);
    if (regions_form == NULL) return false;
    pos += 1;
  }
  const anl_sexpr *outlives_form = NULL;
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "outlives")) {
    outlives_form = validate_outlives_form(ctx, fn->as.list.items[pos]);
    if (outlives_form == NULL) return false;
    pos += 1;
  }
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *it = fn->as.list.items[i];
    if (is_form(it, "type-params") && it != type_params_form) {
      return fail(ctx, it,
                  "type-params must appear immediately after optional function annotations");
    }
    if (is_form(it, "regions") && it != regions_form) {
      return fail(ctx, it,
                  "regions must appear after type-params and before params");
    }
    if (is_form(it, "outlives") && it != outlives_form) {
      return fail(ctx, it, "outlives must appear after regions and before params");
    }
    if ((is_form(it, "bounds") || is_form(it, "where")) &&
        it != bounds_form) {
      ctx->cur_type_params = saved_params;
      return fail_code(ctx, it, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "bounds/where must appear after type-params and before regions");
    }
  }
  if (fn->as.list.len < pos + 3u) {
    ctx->cur_type_params = saved_params;
    return fail(ctx, fn, "function signature must start with params, ret, effects");
  }
  const anl_sexpr *params = fn->as.list.items[pos];
  const anl_sexpr *ret = fn->as.list.items[pos + 1u];
  const anl_sexpr *effects = fn->as.list.items[pos + 2u];
  if (!is_form(params, "params") || !is_form(ret, "ret") ||
      ret->as.list.len != 2 || !is_form(effects, "effects")) {
    ctx->cur_type_params = saved_params;
    return fail(ctx, fn, "function signature must start with params, ret, effects");
  }
  for (size_t i = 1; i < params->as.list.len; ++i) {
    const anl_sexpr *param = params->as.list.items[i];
    if (!is_list(param) || param->as.list.len != 2 ||
        !is_atom(param->as.list.items[0])) {
      ctx->cur_type_params = saved_params;
      return fail(ctx, param, "parameter must be (NAME TYPE)");
    }
    if (!validate_type_expr(ctx, param->as.list.items[1])) {
      ctx->cur_type_params = saved_params;
      return false;
    }
  }
  if (!validate_type_expr(ctx, ret->as.list.items[1])) {
    ctx->cur_type_params = saved_params;
    return false;
  }
  ctx->cur_type_params = saved_params;
  size_t idx = pos + 3u;
  const anl_sexpr *safety_form = NULL;
  bool is_unsafe_fn = false;
  if (idx < fn->as.list.len && is_form(fn->as.list.items[idx], "safety")) {
    safety_form = fn->as.list.items[idx];
    if (safety_form->as.list.len != 2 ||
        !is_atom(safety_form->as.list.items[1]) ||
        (!atom_is(safety_form->as.list.items[1], "safe") &&
         !atom_is(safety_form->as.list.items[1], "unsafe"))) {
      return fail(ctx, safety_form,
                  "safety annotation must be (safety safe|unsafe)");
    }
    is_unsafe_fn = atom_is(safety_form->as.list.items[1], "unsafe");
    idx += 1u;
  }
  if (!is_unsafe_fn) {
    for (size_t i = 1; i < params->as.list.len; ++i) {
      const anl_sexpr *ptype = params->as.list.items[i]->as.list.items[1];
      if (anl_layout_contains_rawptr_outside_unsafe_closure(ctx->module,
                                                             ptype)) {
        return fail(ctx, ptype,
                    "raw pointer types are not allowed in a safe function signature");
      }
    }
    if (anl_layout_contains_rawptr_outside_unsafe_closure(
            ctx->module, ret->as.list.items[1])) {
      return fail(ctx, ret->as.list.items[1],
                  "raw pointer types are not allowed in a safe function signature");
    }
  }
  anl_fn_info *info = &ctx->fns[ctx->fn_count++];
  info->decl = fn;
  info->name = fn->as.list.items[1];
  info->type_params = type_params_form;
  info->bounds_form = bounds_form;
  info->check_bounds_form = bounds_form;
  info->impl_type_params_form = NULL;
  info->regions_form = regions_form;
  info->outlives_form = outlives_form;
  info->params = params;
  info->ret_form = ret;
  info->effects = effects;
  info->doc_form = doc_form;
  info->export_form = NULL;
  info->inline_form = inline_form;
  info->safety_form = safety_form;
  info->is_unsafe_fn = is_unsafe_fn;
  info->is_import = false;
  info->body_start = idx;
  info->order = order;
  if (fn->as.list.len > info->body_start &&
      is_form(fn->as.list.items[info->body_start], "export")) {
    info->export_form = fn->as.list.items[info->body_start];
    info->body_start += 1u;
  }
  if (info->export_form != NULL) {
    if (type_params_form != NULL) {
      return fail_fmt(ctx, info->export_form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "generic function %.*s cannot be exported with (export c)",
                      (int)fn_name->as.atom.len, fn_name->as.atom.data);
    }
    if (bounds_form != NULL) {
      return fail_fmt(ctx, info->export_form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "trait-bounded function %.*s cannot be exported with (export c)",
                      (int)fn_name->as.atom.len, fn_name->as.atom.data);
    }
    if (type_contains_fn_expr(ret->as.list.items[1])) {
      return fail(ctx, ret->as.list.items[1],
                  "exported C function cannot return a function value");
    }
    if (type_contains_dyn_expr(ret->as.list.items[1])) {
      return fail_code(ctx, ret->as.list.items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                       "trait-object type is not allowed in C ABI signatures");
    }
    if (type_contains_closure_expr(ret->as.list.items[1])) {
      return fail_code(ctx, ret->as.list.items[1], ANL_DIAG_TYPE_INVALID,
                       "TYPE",
                       "closure type is not allowed in C ABI signatures");
    }
    for (size_t i = 1; i < params->as.list.len; ++i) {
      const anl_sexpr *ptype = params->as.list.items[i]->as.list.items[1];
      if (type_contains_fn_expr(ptype)) {
        return fail(ctx, ptype,
                    "exported C function cannot take a function value");
      }
      if (type_contains_dyn_expr(ptype)) {
        return fail_code(ctx, ptype, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "trait-object type is not allowed in C ABI signatures");
      }
      if (type_contains_closure_expr(ptype)) {
        return fail_code(ctx, ptype, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "closure type is not allowed in C ABI signatures");
      }
    }
  }
  return true;
}

static bool register_import_fn(anl_ctx *ctx, const anl_sexpr *fn) {
  if (!is_form(fn, "import-fn") || fn->as.list.len < 5u ||
      !is_atom(fn->as.list.items[1])) {
    return fail(ctx, fn, "import-fn requires a name and signature");
  }
  if (ctx->fn_count >= ANL_MAX_FUNCS) {
    return fail(ctx, fn, "too many functions");
  }
  const anl_sexpr *regions = NULL, *outlives = NULL;
  const anl_sexpr *params = NULL, *ret = NULL, *effects = NULL;
  const anl_sexpr *doc = NULL, *safety = NULL, *exp = NULL;
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *part = fn->as.list.items[i];
    if (is_form(part, "regions")) regions = part;
    else if (is_form(part, "outlives")) outlives = part;
    else if (is_form(part, "params")) params = part;
    else if (is_form(part, "ret")) ret = part;
    else if (is_form(part, "effects")) effects = part;
    else if (is_form(part, "doc")) doc = part;
    else if (is_form(part, "safety")) safety = part;
    else if (is_form(part, "export")) exp = part;
    else return fail(ctx, part, "unsupported field in import-fn");
  }
  if (params == NULL || ret == NULL || ret->as.list.len != 2 ||
      effects == NULL) {
    return fail(ctx, fn, "import-fn requires params, ret and effects");
  }
  bool is_unsafe_fn = false;
  if (safety != NULL) {
    if (safety->as.list.len != 2 ||
        !is_atom(safety->as.list.items[1]) ||
        (!atom_is(safety->as.list.items[1], "safe") &&
         !atom_is(safety->as.list.items[1], "unsafe"))) {
      return fail(ctx, safety, "safety must be (safety safe|unsafe)");
    }
    is_unsafe_fn = atom_is(safety->as.list.items[1], "unsafe");
  }
  for (size_t i = 1; i < params->as.list.len; ++i) {
    const anl_sexpr *param = params->as.list.items[i];
    if (!is_list(param) || param->as.list.len != 2 ||
        !is_atom(param->as.list.items[0])) {
      return fail(ctx, param, "import-fn parameter must be (NAME TYPE)");
    }
    if (!validate_type_expr(ctx, param->as.list.items[1])) return false;
    if (!is_unsafe_fn &&
        anl_layout_contains_rawptr_outside_unsafe_closure(
            ctx->module, param->as.list.items[1])) {
      return fail(ctx, param->as.list.items[1],
                  "raw pointer types are not allowed in a safe function "
                  "signature");
    }
  }
  if (!validate_type_expr(ctx, ret->as.list.items[1])) return false;
  if (!is_unsafe_fn &&
      anl_layout_contains_rawptr_outside_unsafe_closure(
          ctx->module, ret->as.list.items[1])) {
    return fail(ctx, ret->as.list.items[1],
                "raw pointer types are not allowed in a safe function "
                "signature");
  }
  anl_fn_info *info = &ctx->fns[ctx->fn_count++];
  memset(info, 0, sizeof *info);
  info->decl = fn;
  info->name = fn->as.list.items[1];
  info->regions_form = regions;
  info->outlives_form = outlives;
  info->params = params;
  info->ret_form = ret;
  info->effects = effects;
  info->doc_form = doc;
  info->safety_form = safety;
  info->export_form = exp;
  info->is_unsafe_fn = is_unsafe_fn;
  info->is_import = true;
  info->body_start = 0;
  info->order = 0;
  return true;
}

static void free_gen_blocks(anl_fn_gen *g) {
  for (size_t i = 0; i < g->block_count; ++i) {
    anl_buf_free(&g->blocks[i].code);
  }
}

static size_t count_newlines(const char *data, size_t len) {
  size_t n = 0;
  if (!data) return 0;
  for (size_t i = 0; i < len; ++i) if (data[i] == '\n') n += 1;
  return n;
}

static bool lower_one_function_ex_inner(anl_ctx *ctx, anl_fn_gen *g,
                                        anl_fn_info *info, anl_buf *out,
                                        const anl_closure_task *closure) {
  const anl_sexpr *saved_type_params = ctx->cur_type_params;
  ctx->cur_type_params = info->type_params != NULL
      ? type_params_inner(info->type_params)
      : info->impl_type_params_form != NULL
            ? type_params_inner(info->impl_type_params_form)
            : NULL;
  g->ctx = ctx;
  g->info = info;
  g->is_unsafe_fn = info->is_unsafe_fn;
  g->scopes[0].id = 0;
  g->scopes[0].is_loop = false;
  g->scope_depth = 1;
  g->next_scope_id = 1;
  if (!start_block(g, "entry")) {
    return false;
  }
  for (size_t i = 1; i < info->params->as.list.len; ++i) {
    const anl_sexpr *param = info->params->as.list.items[i];
    if (!add_var(g, param->as.list.items[0], param->as.list.items[1])) {
      free_gen_blocks(g);
      return false;
    }
    g->vars[g->var_count - 1u].auto_drop = true;
  }
  if (closure != NULL && closure->capture_count > 0u) {
    const anl_sexpr *env_name =
        info->params->as.list.items[1]->as.list.items[0];
    g->closure_lift = true;
    g->closure_env_name = env_name;
    for (size_t i = 0; i < closure->capture_count; ++i) {
      const anl_sexpr *cname = closure->captures[i].name;
      const anl_sexpr *ctype = closure->captures[i].type;
      const bool is_move = closure->captures[i].is_move;
      const bool is_borrow = closure->captures[i].is_borrow;
      const bool is_borrow_mut = closure->captures[i].is_borrow_mut;
      const anl_sexpr *bind_type = ctype;
      if (is_borrow || is_borrow_mut) {
        bind_type = make_type_list(g,
                                   is_borrow_mut ? "ref-mut" : "ref",
                                   closure->captures[i].region, ctype, 3);
        if (bind_type == NULL) {
          free_gen_blocks(g);
          return false;
        }
      }
      if (is_borrow_mut) {
        const size_t t = g->temp_counter++;
        if (!add_temp_var(g, cname, bind_type, t)) {
          free_gen_blocks(g);
          return false;
        }
        g->vars[g->var_count - 1u].is_borrow_mut_capture = true;
        g->vars[g->var_count - 1u].capture_slot = i;
        if (!emit_block_line(g, "(let %%%zu (capture.get $%.*s %zu))", t,
                             (int)env_name->as.atom.len,
                             env_name->as.atom.data, i)) {
          free_gen_blocks(g);
          return false;
        }
        continue;
      }
      if (!add_var(g, cname, bind_type)) {
        free_gen_blocks(g);
        return false;
      }
      if (is_move) {
        g->vars[g->var_count - 1u].is_move_capture = true;
        g->vars[g->var_count - 1u].capture_slot = i;
      } else if (is_borrow) {
        g->vars[g->var_count - 1u].is_borrow_capture = true;
        g->vars[g->var_count - 1u].capture_slot = i;
      } else {
        g->vars[g->var_count - 1u].is_copy_capture = true;
      }
      if (!add_local_decl(g, cname, bind_type)) {
        free_gen_blocks(g);
        return false;
      }
      const size_t t = g->temp_counter++;
      if (!emit_block_line(g, "(let %%%zu (capture.get $%.*s %zu))", t,
                           (int)env_name->as.atom.len,
                           env_name->as.atom.data, i) ||
          !emit_block_line(g, "(store $%.*s %%%zu)",
                           (int)cname->as.atom.len, cname->as.atom.data, t)) {
        free_gen_blocks(g);
        return false;
      }
    }
  }
  bool terminated = false;
  for (size_t i = info->body_start; i < info->decl->as.list.len; ++i) {
    if (terminated) {
      free_gen_blocks(g);
      return fail(ctx, info->decl->as.list.items[i], "statement after return");
    }
    if (!lower_stmt(g, info->decl->as.list.items[i], &terminated)) {
      free_gen_blocks(g);
      return false;
    }
  }
  if (!terminated) {
    if (!type_is_unit_expr(info->ret_form->as.list.items[1])) {
      free_gen_blocks(g);
      return fail(ctx, info->decl, "function is missing a return");
    }
    if (!emit_auto_drops(g) || !emit_capture_restores(g) ||
        !emit_block_line(g, "(return)")) {
      free_gen_blocks(g);
      return false;
    }
  }

  anl_buf fn_buf;
  anl_buf_init(&fn_buf);
  bool ok = emit_str(ctx, &fn_buf, "    (fn ") &&
            write_sexpr(ctx, &fn_buf, info->name);
  if (ok && info->type_params != NULL) {
    ok = emit_str(ctx, &fn_buf, "\n      ") &&
         write_sexpr(ctx, &fn_buf, info->type_params);
  }
  if (ok && info->bounds_form != NULL) {
    ok = emit_str(ctx, &fn_buf, "\n      ") &&
         write_sexpr(ctx, &fn_buf, info->bounds_form);
  }
  if (ok && info->regions_form != NULL) {
    ok = emit_str(ctx, &fn_buf, "\n      ") &&
         write_sexpr(ctx, &fn_buf, info->regions_form);
  }
  if (ok && info->outlives_form != NULL) {
    ok = emit_str(ctx, &fn_buf, "\n      ") &&
         write_sexpr(ctx, &fn_buf, info->outlives_form);
  }
  ok = ok &&
            emit_str(ctx, &fn_buf, "\n      ") &&
            write_core_type(ctx, &fn_buf, info->params) &&
            emit_str(ctx, &fn_buf, "\n      ") &&
            write_core_type(ctx, &fn_buf, info->ret_form) &&
            emit_str(ctx, &fn_buf, "\n      ") &&
            write_sexpr(ctx, &fn_buf, info->effects);
  if (ok && info->inline_form != NULL) {
    ok = emit_str(ctx, &fn_buf, "\n      ") &&
         write_sexpr(ctx, &fn_buf, info->inline_form);
  }
  if (ok && info->doc_form != NULL) {
    ok = emit_str(ctx, &fn_buf, "\n      ") &&
         write_sexpr(ctx, &fn_buf, info->doc_form);
  }
  if (ok && info->safety_form != NULL) {
    ok = emit_str(ctx, &fn_buf, "\n      ") &&
         write_sexpr(ctx, &fn_buf, info->safety_form);
  }
  if (ok && info->export_form != NULL) {
    ok = emit_str(ctx, &fn_buf, "\n      ") &&
         write_sexpr(ctx, &fn_buf, info->export_form);
  }
  if (ok) ok = emit_str(ctx, &fn_buf, "\n");
  if (ok && g->local_count > 0) {
    ok = emit_str(ctx, &fn_buf, "      (locals\n");
    for (size_t i = 0; ok && i < g->local_count; ++i) {
      ok = emit_str(ctx, &fn_buf, "        (") &&
           write_sexpr(ctx, &fn_buf, g->locals[i].name) &&
           emit_str(ctx, &fn_buf, " ") &&
           write_core_type(ctx, &fn_buf, g->locals[i].type) &&
           emit_str(ctx, &fn_buf, ")\n");
    }
    ok = ok && emit_str(ctx, &fn_buf, "      )\n");
  }
  ok = ok && emit_str(ctx, &fn_buf, "      (blocks\n");
  size_t rel_maps[4096];
  anl_span rel_spans[4096];
  size_t rel_count = 0;
  for (size_t i = 0; ok && i < g->block_count; ++i) {
    ok = emitf(ctx, &fn_buf, "        (block @%s\n", g->blocks[i].label);
    if (ok) {
      size_t first_line = count_newlines((const char *)fn_buf.data, fn_buf.len) + 1u;
      size_t sc = g->blocks[i].span_count;
      if (sc > 256u) sc = 256u;
      for (size_t k = 0; k < sc && rel_count < 4096u; ++k) {
        rel_maps[rel_count] = first_line + k;
        rel_spans[rel_count] = g->blocks[i].spans[k];
        rel_count += 1u;
      }
      ok = anl_buf_append(&fn_buf, g->blocks[i].code.data, g->blocks[i].code.len) &&
           emit_str(ctx, &fn_buf, "        )\n");
    }
  }
  ok = ok && emit_str(ctx, &fn_buf, "      ))\n");
  if (ok) {
    size_t base_line = count_newlines((const char *)out->data, out->len) + 1u;
    for (size_t i = 0; i < rel_count && ctx->map_count < 4096u; ++i) {
      ctx->maps[ctx->map_count].core_line = base_line + rel_maps[i] - 1u;
      ctx->maps[ctx->map_count].src_start = rel_spans[i].start;
      ctx->maps[ctx->map_count].src_end = rel_spans[i].end;
      ctx->map_count += 1u;
    }
    ok = anl_buf_append(out, fn_buf.data, fn_buf.len);
  }
  anl_buf_free(&fn_buf);
  free_gen_blocks(g);
  ctx->cur_type_params = saved_type_params;
  if (!ok) {
    ctx->oom = true;
    ctx->failed = true;
  }
  return ok;
}


static bool lower_one_function_ex(anl_ctx *ctx, anl_fn_info *info,
                                  anl_buf *out,
                                  const anl_closure_task *closure) {
  anl_fn_gen *g = (anl_fn_gen *)calloc(1u, sizeof(*g));
  if (g == NULL) {
    ctx->oom = true;
    ctx->failed = true;
    return false;
  }
  bool ok = lower_one_function_ex_inner(ctx, g, info, out, closure);
  free(g);
  return ok;
}
static bool lower_one_function(anl_ctx *ctx, anl_fn_info *info,
                                anl_buf *out) {
  return lower_one_function_ex(ctx, info, out, NULL);
}

static bool lower_closure_lift(anl_ctx *ctx, anl_closure_task *task,
                               anl_buf *out) {
  anl_fn_info info;
  memset(&info, 0, sizeof(info));
  info.decl = task->expr;
  info.name = task->lift_name;
  info.params = task->params;
  info.ret_form = task->ret_form;
  info.effects = task->effects;
  info.regions_form = task->regions_form;
  info.body_start = task->body_start;
  info.safety_form = task->safety_form;
  info.is_unsafe_fn = task->is_unsafe;
  return lower_one_function_ex(ctx, &info, out, task);
}

static bool lower_import_fn(anl_ctx *ctx, const anl_sexpr *item,
                            anl_buf *out) {
  if (!is_form(item, "import-fn") || item->as.list.len < 5u ||
      !is_atom(item->as.list.items[1])) {
    return fail(ctx, item, "import-fn requires a name and signature");
  }
  const anl_sexpr *name = item->as.list.items[1];
  const anl_sexpr *regions = NULL, *outlives = NULL;
  const anl_sexpr *params = NULL, *ret = NULL, *effects = NULL;
  const anl_sexpr *doc = NULL, *safety = NULL, *exp = NULL;
  for (size_t i = 2; i < item->as.list.len; ++i) {
    const anl_sexpr *part = item->as.list.items[i];
    if (is_form(part, "regions")) {
      if (regions != NULL) return fail(ctx, part, "duplicate import-fn regions");
      regions = part;
    } else if (is_form(part, "outlives")) {
      if (outlives != NULL) return fail(ctx, part, "duplicate import-fn outlives");
      outlives = part;
    } else if (is_form(part, "params")) {
      if (params != NULL) return fail(ctx, part, "duplicate import-fn params");
      params = part;
    } else if (is_form(part, "ret")) {
      if (ret != NULL) return fail(ctx, part, "duplicate import-fn ret");
      ret = part;
    } else if (is_form(part, "effects")) {
      if (effects != NULL) return fail(ctx, part, "duplicate import-fn effects");
      effects = part;
    } else if (is_form(part, "doc")) {
      if (doc != NULL) return fail(ctx, part, "duplicate import-fn doc");
      doc = part;
    } else if (is_form(part, "safety")) {
      if (safety != NULL) return fail(ctx, part, "duplicate import-fn safety");
      safety = part;
    } else if (is_form(part, "export")) {
      if (exp != NULL) return fail(ctx, part, "duplicate import-fn export");
      exp = part;
    } else {
      return fail(ctx, part, "unsupported field in import-fn");
    }
  }
  if (params == NULL || ret == NULL || effects == NULL ||
      ret->as.list.len != 2) {
    return fail(ctx, item, "import-fn requires params, ret and effects");
  }
  if (!emit_append(ctx, out, "    (fn ", 8) ||
      !write_sexpr(ctx, out, name) ||
      !emit_append(ctx, out, "\n", 1)) {
    return false;
  }
  if (regions != NULL &&
      (!emit_str(ctx, out, "      ") || !write_sexpr(ctx, out, regions) ||
       !emit_append(ctx, out, "\n", 1))) {
    return false;
  }
  if (outlives != NULL &&
      (!emit_str(ctx, out, "      ") || !write_sexpr(ctx, out, outlives) ||
       !emit_append(ctx, out, "\n", 1))) {
    return false;
  }
  if (!emit_str(ctx, out, "      (params")) return false;
  for (size_t i = 1; i < params->as.list.len; ++i) {
    const anl_sexpr *param = params->as.list.items[i];
    if (!is_list(param) || param->as.list.len != 2 ||
        !is_atom(param->as.list.items[0])) {
      return fail(ctx, param, "import-fn parameter must be (NAME TYPE)");
    }
    if (!emit_str(ctx, out, " (") || !write_sexpr(ctx, out, param->as.list.items[0]) ||
        !emit_str(ctx, out, " ") ||
        !write_core_type(ctx, out, param->as.list.items[1]) ||
        !emit_str(ctx, out, ")")) {
      return false;
    }
  }
  if (!emit_str(ctx, out, ")\n      (ret ") ||
      !write_core_type(ctx, out, ret->as.list.items[1]) ||
      !emit_str(ctx, out, ")\n      ") ||
      !write_sexpr(ctx, out, effects) ||
      !emit_append(ctx, out, "\n", 1)) {
    return false;
  }
  if (doc != NULL &&
      (!emit_str(ctx, out, "      ") || !write_sexpr(ctx, out, doc) ||
       !emit_append(ctx, out, "\n", 1))) {
    return false;
  }
  if (safety != NULL &&
      (!emit_str(ctx, out, "      ") || !write_sexpr(ctx, out, safety) ||
       !emit_append(ctx, out, "\n", 1))) {
    return false;
  }
  if (exp != NULL &&
      (!emit_str(ctx, out, "      ") || !write_sexpr(ctx, out, exp) ||
       !emit_append(ctx, out, "\n", 1))) {
    return false;
  }
  return emit_append(ctx, out, "    )\n", 6);
}

static bool parse_trait_method_info(anl_ctx *ctx, const anl_sexpr *fn,
                                    anl_fn_info *info) {
  memset(info, 0, sizeof(*info));
  if (!is_form(fn, "fn") || fn->as.list.len < 5u ||
      !is_ident_atom(fn->as.list.items[1])) {
    return fail_code(ctx, fn, ANL_DIAG_TYPE_INVALID, "TYPE",
                     "trait method must be (fn NAME (params ...) (ret T) (effects ...))");
  }
  const anl_sexpr *fn_name = fn->as.list.items[1];
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *part = fn->as.list.items[i];
    if (is_form(part, "type-params")) {
      return fail_code(ctx, part, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "generic trait methods are not supported in this version");
    }
    if (is_form(part, "bounds") || is_form(part, "where")) {
      return fail_code(ctx, part, ANL_DIAG_UNSUPPORTED, "TYPE",
                       "trait method bounds are not supported in this version");
    }
    if (trait_super_clause_item_anl(part)) {
      return fail_code(ctx, part, ANL_DIAG_TYPE_INVALID, "TYPE",
                       "supertrait clause is only allowed in trait declarations");
    }
    if (is_form(part, "export")) {
      return fail_fmt(ctx, part, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "trait method %.*s cannot be exported with (export c)",
                      (int)fn_name->as.atom.len, fn_name->as.atom.data);
    }
  }
  const anl_sexpr *saved_tp = ctx->cur_type_params;
  const bool saved_self = ctx->allow_self_type;
  ctx->cur_type_params = NULL;
  ctx->allow_self_type = true;
  const anl_sexpr *regions_form = NULL;
  const anl_sexpr *outlives_form = NULL;
  bool ok = false;
  size_t pos = 2;
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "regions")) {
    regions_form = validate_regions_form(ctx, fn->as.list.items[pos]);
    if (regions_form == NULL) goto done;
    pos += 1u;
  }
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "outlives")) {
    outlives_form = validate_outlives_form(ctx, fn->as.list.items[pos]);
    if (outlives_form == NULL) goto done;
    pos += 1u;
  }
  if (pos + 3u > fn->as.list.len ||
      !is_form(fn->as.list.items[pos], "params") ||
      !is_form(fn->as.list.items[pos + 1u], "ret") ||
      fn->as.list.items[pos + 1u]->as.list.len != 2u ||
      !is_form(fn->as.list.items[pos + 2u], "effects")) {
    fail_code(ctx, fn, ANL_DIAG_TYPE_INVALID, "TYPE",
              "trait method signature must be regions/outlives/params/ret/effects");
    goto done;
  }
  const anl_sexpr *params = fn->as.list.items[pos];
  const anl_sexpr *ret = fn->as.list.items[pos + 1u];
  const anl_sexpr *effects = fn->as.list.items[pos + 2u];
  if (!validate_effects_form_anl(ctx, effects)) goto done;
  for (size_t i = 1; i < params->as.list.len; ++i) {
    const anl_sexpr *param = params->as.list.items[i];
    if (!is_list(param) || param->as.list.len != 2u ||
        !is_atom(param->as.list.items[0])) {
      fail(ctx, param, "parameter must be (NAME TYPE)");
      goto done;
    }
    if (!is_ident_atom(param->as.list.items[0])) {
      fail(ctx, param->as.list.items[0], "invalid parameter name");
      goto done;
    }
    if (!validate_type_expr(ctx, param->as.list.items[1])) goto done;
  }
  if (!validate_type_expr(ctx, ret->as.list.items[1])) goto done;
  if (!reject_closure_trait_signature(ctx, params, ret)) goto done;
  size_t idx = pos + 3u;
  const anl_sexpr *safety_form = NULL;
  bool is_unsafe = false;
  if (idx < fn->as.list.len && is_form(fn->as.list.items[idx], "safety")) {
    safety_form = fn->as.list.items[idx];
    if (safety_form->as.list.len != 2u ||
        !is_atom(safety_form->as.list.items[1]) ||
        (!atom_is(safety_form->as.list.items[1], "safe") &&
         !atom_is(safety_form->as.list.items[1], "unsafe"))) {
      fail(ctx, safety_form, "safety annotation must be (safety safe|unsafe)");
      goto done;
    }
    is_unsafe = atom_is(safety_form->as.list.items[1], "unsafe");
    idx += 1u;
  }
  if (!is_unsafe) {
    for (size_t i = 1; i < params->as.list.len; ++i) {
      const anl_sexpr *ptype = params->as.list.items[i]->as.list.items[1];
      if (anl_layout_contains_rawptr_outside_unsafe_closure(ctx->module,
                                                             ptype)) {
        fail(ctx, ptype,
             "raw pointer types are not allowed in a safe function signature");
        goto done;
      }
    }
    if (anl_layout_contains_rawptr_outside_unsafe_closure(
            ctx->module, ret->as.list.items[1])) {
      fail(ctx, ret->as.list.items[1],
           "raw pointer types are not allowed in a safe function signature");
      goto done;
    }
  }
  info->decl = fn;
  info->name = fn_name;
  info->type_params = NULL;
  info->bounds_form = NULL;
  info->check_bounds_form = NULL;
  info->impl_type_params_form = NULL;
  info->regions_form = regions_form;
  info->outlives_form = outlives_form;
  info->params = params;
  info->ret_form = ret;
  info->effects = effects;
  info->doc_form = NULL;
  info->export_form = NULL;
  info->inline_form = NULL;
  info->safety_form = safety_form;
  info->is_unsafe_fn = is_unsafe;
  info->is_import = false;
  info->body_start = idx;
  ok = true;
done:
  ctx->cur_type_params = saved_tp;
  ctx->allow_self_type = saved_self;
  return ok;
}

static bool trait_default_effectful_builtin(const anl_sexpr *head) {
  if (!is_atom(head)) return false;
  static const char *const exact[] = {
      "print", "println", "eprint", "eprintln", "call.fn", "call.fnptr",
      "call.extern", "unsafe", "export.fnptr", "extern.global.get",
      "extern.global.set", "ffi.make", "ffi.get", "lib.open", "lib.symbol",
      "lib.close", "time.sleep_ms", "stdin.read", "stdin.read_line",
      "stdin.read_all", "alloc", "own.new", "own.take", "own.drop",
      "shared.new", "shared.clone", "shared.drop", "shared.borrow"};
  for (size_t i = 0; i < sizeof(exact) / sizeof(exact[0]); ++i) {
    if (atom_is(head, exact[i])) return true;
  }
  static const char *const prefixes[] = {
      "file.", "stdin.", "env.", "net.", "tls.", "process.", "os.",
      "sync.", "thread.", "lib.", "ffi.", "extern.global.", "coro."};
  for (size_t i = 0; i < sizeof(prefixes) / sizeof(prefixes[0]); ++i) {
    size_t n = strlen(prefixes[i]);
    if (head->as.atom.len >= n &&
        memcmp(head->as.atom.data, prefixes[i], n) == 0) {
      return true;
    }
  }
  return false;
}

static bool trait_default_expr_pure(anl_ctx *ctx, const anl_sexpr *e) {
  if (!is_list(e) || e->as.list.len == 0) return true;
  const anl_sexpr *head = e->as.list.items[0];
  if (atom_is(head, "call")) {
    const anl_sexpr *fname = e->as.list.len >= 2 ? e->as.list.items[1] : NULL;
    if (is_list(fname) && is_form(fname, "inst") &&
        fname->as.list.len >= 2 && is_atom(fname->as.list.items[1])) {
      fname = fname->as.list.items[1];
    }
    if (is_atom(fname)) {
      anl_fn_info *info = find_fn_info(ctx, fname);
      if (info != NULL && effects_mask_expr(info->effects) != 0u) {
        return fail_fmt(ctx, e, ANL_DIAG_E_EFFECT_MISMATCH, "EFFECT",
                        "trait default method body must only call pure "
                        "functions: %.*s declares effects",
                        (int)fname->as.atom.len, fname->as.atom.data);
      }
    }
  } else if (atom_is(head, "call.trait")) {
    const anl_sexpr *trait_name = NULL;
    const anl_sexpr *method_name = e->as.list.len >= 3
        ? e->as.list.items[2] : NULL;
    if (e->as.list.len >= 2 && is_atom(e->as.list.items[1])) {
      trait_name = e->as.list.items[1];
    } else if (e->as.list.len >= 2 && is_list(e->as.list.items[1]) &&
               e->as.list.items[1]->as.list.len == 2u &&
               is_atom(e->as.list.items[1]->as.list.items[0])) {
      trait_name = e->as.list.items[1]->as.list.items[0];
    }
    if (trait_name != NULL && is_atom(method_name)) {
      const anl_sexpr *trait = find_trait_decl_anl(ctx, trait_name);
      const anl_sexpr *method = trait != NULL
          ? trait_find_method_anl(trait, method_name) : NULL;
      const anl_sexpr *meff = method != NULL
          ? fn_find_field_anl(method, "effects") : NULL;
      if (meff != NULL && effects_mask_expr(meff) != 0u) {
        return fail_fmt(ctx, e, ANL_DIAG_E_EFFECT_MISMATCH, "EFFECT",
                        "trait default method body must only call pure "
                        "functions: %.*s.%.*s declares effects",
                        (int)trait_name->as.atom.len,
                        trait_name->as.atom.data,
                        (int)method_name->as.atom.len,
                        method_name->as.atom.data);
      }
    }
  } else if (trait_default_effectful_builtin(head)) {
    return fail_code(ctx, e, ANL_DIAG_E_EFFECT_MISMATCH, "EFFECT",
                     "trait default method body must only use Self, "
                     "parameters, and pure functions");
  }
  for (size_t i = 1; i < e->as.list.len; ++i) {
    if (!trait_default_expr_pure(ctx, e->as.list.items[i])) return false;
  }
  return true;
}

static bool validate_trait_default_body_pure(anl_ctx *ctx,
                                             const anl_sexpr *method,
                                             size_t body_start) {
  if (body_start >= method->as.list.len) return true;
  const bool saved_self = ctx->allow_self_type;
  ctx->allow_self_type = true;
  bool ok = true;
  for (size_t i = body_start; i < method->as.list.len; ++i) {
    if (!trait_default_expr_pure(ctx, method->as.list.items[i])) {
      ok = false;
      break;
    }
  }
  ctx->allow_self_type = saved_self;
  return ok;
}

static bool emit_trait_decl_body_frontend(anl_ctx *ctx, anl_buf *out,
                                          const anl_sexpr *decl) {
  for (size_t i = 2; i < decl->as.list.len; ++i) {
    const anl_sexpr *method = decl->as.list.items[i];
    if (trait_super_clause_item_anl(method)) {
      if (!emit_append(ctx, out, "\n      ", 7) ||
          !write_sexpr(ctx, out, method)) {
        return false;
      }
      continue;
    }
    if (is_form(method, "assoc")) {
      if (method->as.list.len >= 2u && is_atom(method->as.list.items[1]) &&
          atom_is(method->as.list.items[1], "const")) {
        const anl_sexpr *cname = NULL;
        const anl_sexpr *ctype = NULL;
        const anl_sexpr *cvalue = NULL;
        if (!validate_assoc_const_decl_anl(ctx, method, &cname, &ctype,
                                           &cvalue)) {
          return false;
        }
        anl_const_value v;
        if (!assoc_const_eval_value_frontend(ctx, cvalue, cname, ctype,
                                             cvalue, NULL, NULL, &v)) {
          return false;
        }
        char lit[64];
        assoc_const_literal_text(&v, lit, sizeof(lit));
        if (!emit_append(ctx, out, "\n      (assoc const ", 20) ||
            !write_sexpr(ctx, out, cname) ||
            !emit_append(ctx, out, " ", 1) ||
            !write_sexpr(ctx, out, ctype) ||
            !emit_append(ctx, out, " (const ", 8) ||
            !write_sexpr(ctx, out, ctype) ||
            !emit_append(ctx, out, " ", 1) ||
            !emit_str(ctx, out, lit) ||
            !emit_append(ctx, out, "))", 2)) {
          return false;
        }
        continue;
      }
      if ((method->as.list.len != 3u && method->as.list.len != 4u) ||
          !is_atom(method->as.list.items[1]) ||
          !atom_is(method->as.list.items[1], "type") ||
          !is_atom(method->as.list.items[2])) {
        return fail(ctx, method, "invalid associated type declaration");
      }
      if (!emit_append(ctx, out, "\n      (assoc type ", 19) ||
          !write_sexpr(ctx, out, method->as.list.items[2]) ||
          (method->as.list.len == 4u &&
           (!emit_append(ctx, out, " ", 1) ||
            !write_sexpr(ctx, out, method->as.list.items[3]))) ||
          !emit_append(ctx, out, ")", 1)) {
        return false;
      }
      continue;
    }
    if (!is_form(method, "fn") || method->as.list.len < 2u) {
      return fail(ctx, method, "invalid trait method declaration");
    }
    if (ctx->cur_trait_name != NULL &&
        trait_used_as_dyn_anl(ctx, ctx->cur_trait_name)) {
      bool has_tp = false;
      for (size_t mi = 2; mi < method->as.list.len; ++mi) {
        if (is_form(method->as.list.items[mi], "type-params")) has_tp = true;
      }
      if (has_tp) continue;
    }
    anl_fn_info trait_info;
    if (!parse_trait_method_info(ctx, method, &trait_info)) return false;
    if (trait_info.body_start < method->as.list.len) {
      if (!validate_trait_default_body_pure(ctx, method,
                                            trait_info.body_start)) {
        return false;
      }
      if (is_list(ctx->module)) {
        for (size_t mi = 2; mi < ctx->module->as.list.len; ++mi) {
          if (ctx->module->as.list.items[mi] == decl) {
            trait_info.order = mi;
            break;
          }
        }
      }
      if (!emit_append(ctx, out, "\n", 1)) return false;
      const bool saved_self = ctx->allow_self_type;
      ctx->allow_self_type = true;
      bool lok = lower_one_function(ctx, &trait_info, out);
      ctx->allow_self_type = saved_self;
      if (!lok) return false;
      continue;
    }
    if (!emit_append(ctx, out, "\n      (fn ", 11) ||
        !write_sexpr(ctx, out, method->as.list.items[1])) {
      return false;
    }
    const anl_sexpr *regions = fn_find_field_anl(method, "regions");
    const anl_sexpr *outlives = fn_find_field_anl(method, "outlives");
    const anl_sexpr *params = fn_find_field_anl(method, "params");
    const anl_sexpr *ret = fn_find_field_anl(method, "ret");
    const anl_sexpr *effects = fn_find_field_anl(method, "effects");
    const anl_sexpr *safety = fn_find_field_anl(method, "safety");
    if (params == NULL || ret == NULL || ret->as.list.len != 2u ||
        effects == NULL) {
      return fail(ctx, method, "malformed trait method signature");
    }
    if (regions != NULL &&
        (!emit_append(ctx, out, "\n        ", 9) ||
         !write_sexpr(ctx, out, regions))) {
      return false;
    }
    if (outlives != NULL &&
        (!emit_append(ctx, out, "\n        ", 9) ||
         !write_sexpr(ctx, out, outlives))) {
      return false;
    }
    if (!emit_append(ctx, out, "\n        (params", 16)) return false;
    for (size_t j = 1; j < params->as.list.len; ++j) {
      const anl_sexpr *param = params->as.list.items[j];
      if (!is_list(param) || param->as.list.len != 2u) {
        return fail(ctx, param, "malformed trait method parameter");
      }
      if (!emit_append(ctx, out, " (", 2) ||
          !write_sexpr(ctx, out, param->as.list.items[0]) ||
          !emit_append(ctx, out, " ", 1) ||
          !write_core_type(ctx, out, param->as.list.items[1]) ||
          !emit_append(ctx, out, ")", 1)) {
        return false;
      }
    }
    if (!emit_append(ctx, out, ")\n        (ret ", 15) ||
        !write_core_type(ctx, out, ret->as.list.items[1]) ||
        !emit_append(ctx, out, ")\n        ", 10) ||
        !write_sexpr(ctx, out, effects)) {
      return false;
    }
    if (safety != NULL &&
        (!emit_append(ctx, out, "\n        ", 9) ||
         !write_sexpr(ctx, out, safety))) {
      return false;
    }
    if (!emit_append(ctx, out, ")", 1)) return false;
  }
  return emit_append(ctx, out, ")\n", 2);
}

static bool emit_trait_decl_frontend(anl_ctx *ctx, anl_buf *out,
                                     const anl_sexpr *decl) {
  if (!is_form(decl, "trait") || decl->as.list.len < 3u) {
    return fail(ctx, decl, "invalid trait declaration");
  }
  if (!emit_append(ctx, out, "    (trait ", 11) ||
      !write_sexpr(ctx, out, decl->as.list.items[1])) {
    return false;
  }
  if (trait_has_type_params_anl(decl) &&
      trait_used_as_dyn_anl(ctx, decl->as.list.items[1])) {
    return emit_append(ctx, out, ")\n", 2);
  }
  const anl_sexpr *assoc_names[64];
  size_t assoc_count = trait_collect_assoc_anl(decl, assoc_names, 64u);
  if (assoc_count > 64u) assoc_count = 64u;
  const anl_sexpr *saved_assoc[64];
  size_t saved_count = ctx->cur_trait_assoc_count;
  const anl_sexpr *saved_trait_name = ctx->cur_trait_name;
  const anl_sexpr *saved_trait_decl = ctx->cur_trait_decl;
  if (saved_count > 64u) saved_count = 64u;
  for (size_t k = 0; k < saved_count; ++k) {
    saved_assoc[k] = ctx->cur_trait_assoc[k];
  }
  ctx->cur_trait_assoc_count = assoc_count;
  for (size_t k = 0; k < assoc_count; ++k) {
    ctx->cur_trait_assoc[k] = assoc_names[k];
  }
  ctx->cur_trait_name = decl->as.list.items[1];
  ctx->cur_trait_decl = decl;
  bool ok = emit_trait_decl_body_frontend(ctx, out, decl);
  ctx->cur_trait_assoc_count = saved_count;
  for (size_t k = 0; k < saved_count; ++k) {
    ctx->cur_trait_assoc[k] = saved_assoc[k];
  }
  ctx->cur_trait_name = saved_trait_name;
  ctx->cur_trait_decl = saved_trait_decl;
  return ok;
}

static bool emit_impl_decl_frontend(anl_ctx *ctx, anl_buf *out,
                                    const anl_sexpr *decl) {
  if (!is_form(decl, "impl") || decl->as.list.len < 3u) {
    return fail(ctx, decl, "invalid impl declaration");
  }
  const anl_sexpr **items = (const anl_sexpr **)decl->as.list.items;
  const size_t len = decl->as.list.len;
  size_t pos = 1;
  const anl_sexpr *type_params_form = NULL;
  if (pos < len && is_form(items[pos], "type-params")) {
    type_params_form = items[pos];
    pos += 1u;
  }
  const anl_sexpr *bounds_form = NULL;
  if (pos < len && (is_form(items[pos], "bounds") ||
                    is_form(items[pos], "where"))) {
    bounds_form = items[pos];
    pos += 1u;
  }
  if (pos + 2u > len) return fail(ctx, decl, "invalid impl declaration");
  const anl_sexpr *trait_name = items[pos];
  const anl_sexpr *target = items[pos + 1u];
  const size_t method_start = pos + 2u;
  if (!emit_append(ctx, out, "    (impl", 9)) return false;
  if (type_params_form != NULL) {
    if (!emit_append(ctx, out, " ", 1) ||
        !write_sexpr(ctx, out, type_params_form)) return false;
  }
  if (bounds_form != NULL) {
    if (!emit_append(ctx, out, " ", 1) ||
        !write_sexpr(ctx, out, bounds_form)) return false;
  }
  if (!emit_append(ctx, out, " ", 1) ||
      !write_sexpr(ctx, out, trait_name) ||
      !emit_append(ctx, out, " ", 1) ||
      !write_core_type(ctx, out, target) ||
      !emit_append(ctx, out, "\n", 1)) {
    return false;
  }
  size_t impl_order = 0;
  if (is_list(ctx->module)) {
    for (size_t i = 2; i < ctx->module->as.list.len; ++i) {
      if (ctx->module->as.list.items[i] == decl) {
        impl_order = i;
        break;
      }
    }
  }
  for (size_t i = method_start; i < len; ++i) {
    if (is_form(items[i], "assoc")) {
      const anl_sexpr *assoc = items[i];
      if (assoc->as.list.len >= 2u && is_atom(assoc->as.list.items[1]) &&
          atom_is(assoc->as.list.items[1], "const")) {
        if (assoc->as.list.len != 4u || !is_atom(assoc->as.list.items[2])) {
          return fail(ctx, assoc, "invalid associated const binding");
        }
        const anl_sexpr *cname = assoc->as.list.items[2];
        const anl_sexpr *trait = find_trait_decl_anl(ctx, trait_name);
        const anl_sexpr *cdecl = trait != NULL
            ? trait_find_assoc_const_decl_anl(trait, cname) : NULL;
        if (cdecl == NULL || cdecl->as.list.len != 5u) {
          return fail(ctx, assoc, "invalid associated const binding");
        }
        const anl_sexpr *ctype = cdecl->as.list.items[3];
        const char *trait_text = anl_type_text(ctx, trait_name);
        const char *target_text = anl_type_text(ctx, target);
        if (trait_text == NULL || target_text == NULL) return false;
        anl_const_value v;
        if (!assoc_const_eval_value_frontend(ctx, assoc, cname, ctype,
                                             assoc->as.list.items[3],
                                             trait_text, target_text, &v)) {
          return false;
        }
        char lit[64];
        assoc_const_literal_text(&v, lit, sizeof(lit));
        if (!emit_append(ctx, out, "\n      (assoc const ", 20) ||
            !write_sexpr(ctx, out, cname) ||
            !emit_append(ctx, out, " (const ", 8) ||
            !write_sexpr(ctx, out, ctype) ||
            !emit_append(ctx, out, " ", 1) ||
            !emit_str(ctx, out, lit) ||
            !emit_append(ctx, out, "))", 2) ||
            !emit_append(ctx, out, "\n", 1)) {
          return false;
        }
        continue;
      }
      if ((assoc->as.list.len != 4u && assoc->as.list.len != 5u) ||
          !is_atom(assoc->as.list.items[1]) ||
          !atom_is(assoc->as.list.items[1], "type") ||
          !is_atom(assoc->as.list.items[2])) {
        return fail(ctx, assoc, "invalid associated type binding");
      }
      const size_t type_index = assoc->as.list.len == 5u ? 4u : 3u;
      if (!emit_append(ctx, out, "\n      (assoc type ", 19) ||
          !write_sexpr(ctx, out, assoc->as.list.items[2]) ||
          (assoc->as.list.len == 5u &&
           (!emit_append(ctx, out, " ", 1) ||
            !write_sexpr(ctx, out, assoc->as.list.items[3]))) ||
          !emit_append(ctx, out, " ", 1) ||
          !write_core_type(ctx, out, assoc->as.list.items[type_index]) ||
          !emit_append(ctx, out, ")", 1) ||
          !emit_append(ctx, out, "\n", 1)) {
        return false;
      }
      continue;
    }
    anl_fn_info info;
    if (!parse_impl_method_info(ctx, items[i], type_params_form,
                                bounds_form, &info)) {
      return false;
    }
    info.order = impl_order;
    const anl_sexpr *saved_impl_trait = ctx->cur_impl_trait;
    const anl_sexpr *saved_impl_target = ctx->cur_impl_target;
    ctx->cur_impl_trait = trait_name;
    ctx->cur_impl_target = target;
    bool method_ok = lower_one_function(ctx, &info, out);
    ctx->cur_impl_trait = saved_impl_trait;
    ctx->cur_impl_target = saved_impl_target;
    if (!method_ok) return false;
  }
  return emit_append(ctx, out, "    )\n", 6);
}

static anl_status anl_lower_impl_inner(
    anl_ctx *ctx, anl_arena *arena, const anl_ffi_env *ffi,
    const char *source, size_t length, anl_buf *out_core,
    anl_anl_line_map *map_out, anl_export_const_list *consts_out,
    anl_diag_list *diags) {
  if (arena == NULL || source == NULL || out_core == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  anl_sexpr *root = NULL;
  anl_status status = anl_sexpr_parse_comments(arena, source, length, &root, diags);
  if (status != ANL_OK) {
    return status;
  }
  ctx->arena = arena;
  ctx->diags = diags;
  ctx->module = root;
  ctx->ffi = ffi;
  if (!is_list(root) || root->as.list.len < 2 ||
      !atom_is(root->as.list.items[0], "anl") ||
      !atom_is(root->as.list.items[1], "1")) {
    fail(ctx, root, "expected (anl 1 ...)");
    return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  const anl_sexpr *module_name = NULL;
  size_t type_count = 0;
  const anl_sexpr *import_fns[512];
  size_t import_fn_count = 0;
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (is_form(item, "trait")) {
      if (!validate_trait_decl_anl(ctx, item)) {
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
    }
  }
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (is_form(item, "module")) {
      if (module_name != NULL || item->as.list.len != 2 ||
          !is_qname_atom(item->as.list.items[1])) {
        fail(ctx, item, "invalid or duplicate module declaration");
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
      module_name = item->as.list.items[1];
    } else if (is_form(item, "type")) {
      if (!validate_type_decl(ctx, item)) {
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
      type_count += 1;
    } else if (is_form(item, "fn")) {
      if (!parse_fn_info(ctx, item, i)) {
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
    } else if (is_form(item, "const")) {
      if (!parse_const_decl(ctx, item, i)) {
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
    } else if (is_form(item, "import-fn")) {
      if (import_fn_count >= 512u) {
        fail(ctx, item, "too many imported function declarations");
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
      if (!register_import_fn(ctx, item)) {
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
      import_fns[import_fn_count++] = item;
    } else if (is_form(item, "doc")) {
      /* documentation attribute: consumed by tools, not lowered to Core */
    } else if (is_form(item, "trait")) {
      /* validated in the pre-scan pass */
    } else if (is_form(item, "impl")) {
      if (!validate_impl_block_anl(ctx, item)) {
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
    } else if (is_form(item, "where")) {
      fail_code(ctx, item, ANL_DIAG_UNSUPPORTED, "TYPE",
                "where clauses are not supported in this version");
      return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    } else if (trait_super_clause_item_anl(item)) {
      fail_code(ctx, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                "supertrait clause is only allowed in trait declarations");
      return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    } else if (is_mutable_global_form_anl(item)) {
      fail_code(ctx, item, ANL_DIAG_UNSUPPORTED, "ANL",
                "mutable global declarations are not supported in AnLang 1.x");
      return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    } else {
      fail(ctx, item, "unknown top-level anl item");
      return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    }
  }
  if (module_name == NULL || ctx->fn_count == 0) {
    fail(ctx, root, "anl requires a module and at least one function");
    return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  ctx->module_name = module_name;
  if (!const_check_duplicate_decls(ctx) ||
      !evaluate_top_level_consts(ctx) ||
      !validate_assoc_const_values_frontend(ctx)) {
    return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  out_core->len = 0;
  if (!emit_str(ctx, out_core, "(anlir 1\n  (module ") ||
      !write_sexpr(ctx, out_core, module_name) ||
      !emit_append(ctx, out_core, ")\n", 2)) {
    return ANL_ERR_OOM;
  }
  if (type_count > 0 || ctx->trait_count > 0 || ctx->impl_count > 0) {
    if (!emit_append(ctx, out_core, "  (types\n", 9)) {
      return ANL_ERR_OOM;
    }
    for (size_t i = 2; i < root->as.list.len; ++i) {
      const anl_sexpr *item = root->as.list.items[i];
      if (is_form(item, "type")) {
        if (!emit_append(ctx, out_core, "    (type", 9)) return ANL_ERR_OOM;
        for (size_t j = 1; j < item->as.list.len; ++j) {
          const anl_sexpr *part = item->as.list.items[j];
          if (is_form(part, "private") || is_form(part, "pub")) continue;
          if (!emit_append(ctx, out_core, " ", 1) ||
              !write_core_type(ctx, out_core, part)) return ANL_ERR_OOM;
        }
        if (!emit_append(ctx, out_core, ")\n", 2)) return ANL_ERR_OOM;
      }
    }
    for (size_t i = 0; i < ctx->trait_count; ++i) {
      if (!emit_trait_decl_frontend(ctx, out_core, ctx->traits[i])) {
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
    }
    for (size_t i = 0; i < ctx->impl_count; ++i) {
      if (!emit_impl_decl_frontend(ctx, out_core, ctx->impls[i])) {
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
    }
    if (!emit_append(ctx, out_core, "  )\n", 4)) {
      return ANL_ERR_OOM;
    }
  }
  if (import_fn_count > 0u) {
    if (!emit_append(ctx, out_core, "  (imports\n", 11)) {
      return ANL_ERR_OOM;
    }
    for (size_t i = 0; i < import_fn_count; ++i) {
      if (!lower_import_fn(ctx, import_fns[i], out_core)) {
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
    }
    if (!emit_append(ctx, out_core, "  )\n", 4)) {
      return ANL_ERR_OOM;
    }
  }
  if (!emit_append(ctx, out_core, "  (functions\n", 13)) {
    return ANL_ERR_OOM;
  }
  for (size_t i = 0; i < ctx->fn_count; ++i) {
    if (ctx->fns[i].is_import) continue;
    if (!lower_one_function(ctx, &ctx->fns[i], out_core)) {
      return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    }
  }
  for (size_t ci = 0; ci < ctx->closure_count; ++ci) {
    if (!lower_closure_lift(ctx, &ctx->closures[ci], out_core)) {
      return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    }
  }
  if (!emit_append(ctx, out_core, "  ))\n", 5)) {
    return ANL_ERR_OOM;
  }
  if (consts_out != NULL) {
    consts_out->items = NULL;
    consts_out->count = 0;
    size_t count = 0;
    for (size_t i = 0; i < ctx->const_count; ++i) {
      if (!ctx->consts[i].is_private) count++;
    }
    if (count > 0) {
      anl_export_const *items = (anl_export_const *)anl_arena_alloc(
          arena, count * sizeof(anl_export_const),
          _Alignof(anl_export_const));
      if (items == NULL) { ctx->oom = true; return ANL_ERR_OOM; }
      size_t k = 0;
      for (size_t i = 0; i < ctx->const_count; ++i) {
        const anl_const_entry *e = &ctx->consts[i];
        if (e->is_private) continue;
        anl_export_const *x = &items[k++];
        memset(x, 0, sizeof(*x));
        x->name = e->name->as.atom.data;
        x->name_len = e->name->as.atom.len;
        x->type = e->type->as.atom.data;
        x->type_len = e->type->as.atom.len;
        x->kind = (int)e->value.kind;
        x->bits = e->value.bits;
        x->is_signed = e->value.is_signed;
        x->raw = e->value.raw;
        x->f = e->value.f;
        x->b = e->value.b;
        x->data = e->value.data;
        x->len = e->value.len;
      }
      consts_out->items = items;
      consts_out->count = count;
    }
  }
  if (map_out != NULL) {
    map_out->count = ctx->map_count;
    map_out->entries = NULL;
    if (ctx->map_count > 0) {
      map_out->entries = (anl_anl_map_entry *)anl_arena_alloc(
          arena, ctx->map_count * sizeof(anl_anl_map_entry),
          _Alignof(anl_anl_map_entry));
      if (map_out->entries == NULL) { ctx->oom = true; return ANL_ERR_OOM; }
      memcpy(map_out->entries, ctx->maps,
             ctx->map_count * sizeof(anl_anl_map_entry));
    }
  }
  return ANL_OK;
}


static anl_status anl_lower_impl(anl_arena *arena, const anl_ffi_env *ffi,
                                const char *source, size_t length,
                                anl_buf *out_core, anl_anl_line_map *map_out,
                                anl_export_const_list *consts_out,
                                anl_diag_list *diags) {
  if (arena == NULL || source == NULL || out_core == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  anl_ctx *ctx = (anl_ctx *)calloc(1u, sizeof(*ctx));
  if (ctx == NULL) return ANL_ERR_OOM;
  anl_status status = anl_lower_impl_inner(
      ctx, arena, ffi, source, length, out_core, map_out, consts_out, diags);
  free(ctx->consts);
  free(ctx);
  return status;
}

anl_status anl_anl_lower(anl_arena *arena, const char *source, size_t length,
                       anl_buf *out_core, anl_diag_list *diags) {
  return anl_lower_impl(arena, NULL, source, length, out_core, NULL, NULL,
                        diags);
}

anl_status anl_anl_lower_ffi(anl_arena *arena, const anl_ffi_env *ffi,
                           const char *source, size_t length,
                           anl_buf *out_core, anl_diag_list *diags) {
  return anl_lower_impl(arena, ffi, source, length, out_core, NULL, NULL,
                        diags);
}

anl_status anl_anl_lower_mapped(anl_arena *arena, const char *source,
                              size_t length, anl_buf *out_core,
                              anl_anl_line_map *map, anl_diag_list *diags) {
  return anl_lower_impl(arena, NULL, source, length, out_core, map, NULL,
                        diags);
}

anl_status anl_anl_lower_mapped_consts(
    anl_arena *arena, const char *source, size_t length, anl_buf *out_core,
    anl_anl_line_map *map, anl_export_const_list *consts,
    anl_diag_list *diags) {
  if (consts != NULL) {
    consts->items = NULL;
    consts->count = 0;
  }
  return anl_lower_impl(arena, NULL, source, length, out_core, map, consts,
                        diags);
}
