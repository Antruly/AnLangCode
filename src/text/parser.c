#include "anlangc/core.h"
#include "anlangc/checked.h"
#include "anlangc/layout.h"

#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef enum core_dyn_gate_kind {
  CORE_DYN_GATE_NONE = 0,
  CORE_DYN_GATE_TYPE,
  CORE_DYN_GATE_DYN_MAKE,
  CORE_DYN_GATE_METHOD
} core_dyn_gate_kind;

typedef struct anl_core_parser {
  anl_arena *arena;
  anl_diag_list *diags;
  bool failed;
  bool oom;
  const anl_sexpr *root;
  const anl_sexpr *types_section;
  const anl_sexpr *imports_section;
  const anl_sexpr *functions_section;
  const anl_sexpr *cur_type_params;
  bool allow_self_type;
  const anl_sexpr *assoc_names[64];
  size_t assoc_arities[64];
  size_t assoc_count;
  const anl_sexpr *cur_trait_name;
  const anl_sexpr *cur_gat_type_params;
  const anl_sexpr *dyn_gate_expr;
  core_dyn_gate_kind dyn_gate_kind;
  const anl_sexpr *trait_decls[1024];
  size_t trait_decl_count;
  const anl_sexpr *impl_decls[1024];
  size_t impl_decl_count;
} anl_core_parser;

static bool core_trait_super_clause_item(const anl_sexpr *item);

static bool core_fail_code(anl_core_parser *p, anl_span span,
                           anl_diag_code code, const char *rule,
                           const char *message) {
  if (!p->failed && p->diags != NULL) {
    anl_diag diag = {.code = code,
                    .rule = rule,
                    .node = (size_t)-1,
                    .span = span,
                    .message = message};
    if (!anl_diag_list_push(p->diags, diag)) {
      p->oom = true;
    }
  }
  p->failed = true;
  return false;
}

static bool core_fail_span(anl_core_parser *p, anl_span span,
                           const char *message) {
  return core_fail_code(p, span, ANL_DIAG_FORMAT, "SYNTAX", message);
}

static bool core_fail_at_code(anl_core_parser *p, const anl_sexpr *expr,
                              anl_diag_code code, const char *rule,
                              const char *message) {
  anl_span span = expr != NULL ? expr->span : (anl_span){0, 0};
  return core_fail_code(p, span, code, rule, message);
}

static bool core_fail_fmt(anl_core_parser *p, const anl_sexpr *expr,
                          anl_diag_code code, const char *rule,
                          const char *fmt, ...) {
  char tmp[512];
  va_list args;
  va_start(args, fmt);
  int written = vsnprintf(tmp, sizeof(tmp), fmt, args);
  va_end(args);
  if (written < 0) written = 0;
  if ((size_t)written >= sizeof(tmp)) written = (int)sizeof(tmp) - 1;
  char *copy = (char *)anl_arena_alloc(p->arena, (size_t)written + 1u, 1);
  if (copy == NULL) {
    p->oom = true;
    p->failed = true;
    return false;
  }
  memcpy(copy, tmp, (size_t)written);
  copy[written] = '\0';
  return core_fail_at_code(p, expr, code, rule, copy);
}

static bool core_fail(anl_core_parser *p, const anl_sexpr *expr,
                      const char *message) {
  return core_fail_span(p, expr->span, message);
}

static bool core_fail_type(anl_core_parser *p, const anl_sexpr *expr,
                           const char *message) {
  if (!p->failed && p->diags != NULL) {
    anl_diag diag = {.code = ANL_DIAG_TYPE_INVALID,
                    .rule = "TYPE",
                    .node = (size_t)-1,
                    .span = expr->span,
                    .message = message};
    if (!anl_diag_list_push(p->diags, diag)) {
      p->oom = true;
    }
  }
  p->failed = true;
  return false;
}

static anl_sexpr *core_new_atom(anl_core_parser *p, const char *text,
                              size_t len, anl_span span) {
  char *copy = (char *)anl_arena_alloc(p->arena, len + 1u, 1);
  anl_sexpr *node = (anl_sexpr *)anl_arena_alloc(
      p->arena, sizeof(anl_sexpr), _Alignof(anl_sexpr));
  if (copy == NULL || node == NULL) {
    p->oom = true;
    p->failed = true;
    return NULL;
  }
  if (len > 0u) memcpy(copy, text, len);
  copy[len] = '\0';
  memset(node, 0, sizeof(*node));
  node->kind = ANL_SEXPR_ATOM;
  node->span = span;
  node->as.atom.data = copy;
  node->as.atom.len = len;
  return node;
}

static anl_sexpr *core_new_list(anl_core_parser *p,
                                const anl_sexpr *const *items, size_t len,
                                anl_span span) {
  anl_sexpr *node = (anl_sexpr *)anl_arena_alloc(
      p->arena, sizeof(anl_sexpr), _Alignof(anl_sexpr));
  anl_sexpr **copy = (anl_sexpr **)anl_arena_alloc(
      p->arena, (len > 0u ? len : 1u) * sizeof(anl_sexpr *),
      _Alignof(anl_sexpr *));
  if (node == NULL || copy == NULL) {
    p->oom = true;
    p->failed = true;
    return NULL;
  }
  memset(node, 0, sizeof(*node));
  node->kind = ANL_SEXPR_LIST;
  node->span = span;
  node->as.list.items = copy;
  node->as.list.len = len;
  for (size_t i = 0; i < len; ++i) copy[i] = (anl_sexpr *)items[i];
  return node;
}

static bool is_list(const anl_sexpr *expr) {
  return expr != NULL && expr->kind == ANL_SEXPR_LIST;
}

static bool is_atom(const anl_sexpr *expr) {
  return expr != NULL && expr->kind == ANL_SEXPR_ATOM;
}

static bool atom_eq_n(const anl_sexpr *expr, const char *text, size_t length) {
  return is_atom(expr) && expr->as.atom.len == length &&
         memcmp(expr->as.atom.data, text, length) == 0;
}

static bool core_fail_unknown_name(anl_core_parser *p,
                                   const anl_sexpr *expr,
                                   const char *message) {
  if (!p->failed && p->diags != NULL) {
    anl_diag diag = {.code = ANL_DIAG_UNKNOWN_NAME,
                    .rule = "NAME",
                    .node = (size_t)-1,
                    .span = expr->span,
                    .message = message};
    if (!anl_diag_list_push(p->diags, diag)) {
      p->oom = true;
    }
  }
  p->failed = true;
  return false;
}

static bool atom_is(const anl_sexpr *expr, const char *text) {
  return atom_eq_n(expr, text, strlen(text));
}

static bool atoms_equal(const anl_sexpr *a, const anl_sexpr *b) {
  return is_atom(a) && is_atom(b) && a->as.atom.len == b->as.atom.len &&
         memcmp(a->as.atom.data, b->as.atom.data, a->as.atom.len) == 0;
}

static size_t core_type_text_len(const anl_sexpr *e) {
  if (e == NULL) return 0u;
  if (is_atom(e)) return e->as.atom.len;
  if (!is_list(e)) return 0u;
  size_t n = 2u;
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (i > 0u) n += 1u;
    n += core_type_text_len(e->as.list.items[i]);
  }
  return n;
}

static void core_type_text_copy(const anl_sexpr *e, char **out) {
  if (e == NULL) return;
  if (is_atom(e)) {
    if (e->as.atom.len > 0u) memcpy(*out, e->as.atom.data, e->as.atom.len);
    *out += e->as.atom.len;
    return;
  }
  if (!is_list(e)) return;
  *(*out)++ = '(';
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (i > 0u) *(*out)++ = ' ';
    core_type_text_copy(e->as.list.items[i], out);
  }
  *(*out)++ = ')';
}

static const char *core_type_text(anl_core_parser *p, const anl_sexpr *e) {
  size_t len = core_type_text_len(e);
  char *buf = (char *)anl_arena_alloc(p->arena, len + 1u, 1);
  if (buf == NULL) {
    p->oom = true;
    p->failed = true;
    return "";
  }
  char *at = buf;
  core_type_text_copy(e, &at);
  *at = '\0';
  return buf;
}

static bool is_form(const anl_sexpr *expr, const char *name) {
  return is_list(expr) && expr->as.list.len > 0 &&
         atom_is(expr->as.list.items[0], name);
}

static bool is_lower(unsigned char c) {
  return c >= 'a' && c <= 'z';
}

static bool is_digit(unsigned char c) {
  return c >= '0' && c <= '9';
}

static bool is_ident_n(const char *text, size_t length) {
  if (length == 0 || !is_lower((unsigned char)text[0])) {
    return false;
  }
  for (size_t i = 1; i < length; ++i) {
    unsigned char c = (unsigned char)text[i];
    if (!is_lower(c) && !is_digit(c) && c != '_') {
      return false;
    }
  }
  return true;
}

static bool is_ident_atom(const anl_sexpr *expr) {
  return is_atom(expr) && is_ident_n(expr->as.atom.data, expr->as.atom.len);
}

static bool is_qname_atom(const anl_sexpr *expr) {
  if (!is_atom(expr) || expr->as.atom.len == 0) {
    return false;
  }
  const char *text = expr->as.atom.data;
  const size_t length = expr->as.atom.len;
  size_t start = 0;
  for (size_t i = 0; i <= length; ++i) {
    if (i == length || text[i] == '.') {
      if (!is_ident_n(text + start, i - start)) {
        return false;
      }
      start = i + 1;
    }
  }
  return true;
}

static bool is_temp_atom(const anl_sexpr *expr) {
  if (!is_atom(expr) || expr->as.atom.len < 2) {
    return false;
  }
  const char *text = expr->as.atom.data;
  if (text[0] != '%') {
    return false;
  }
  for (size_t i = 1; i < expr->as.atom.len; ++i) {
    if (!is_digit((unsigned char)text[i])) {
      return false;
    }
  }
  return true;
}

static bool is_block_label_atom(const anl_sexpr *expr) {
  if (!is_atom(expr) || expr->as.atom.len < 2) {
    return false;
  }
  const char *text = expr->as.atom.data;
  if (text[0] != '@') {
    return false;
  }
  return is_ident_n(text + 1, expr->as.atom.len - 1);
}

static bool parse_positive_size_atom(const anl_sexpr *expr, size_t *out) {
  if (!is_atom(expr) || expr->as.atom.len == 0) {
    return false;
  }
  size_t value = 0;
  for (size_t i = 0; i < expr->as.atom.len; ++i) {
    unsigned char c = (unsigned char)expr->as.atom.data[i];
    if (!is_digit(c)) {
      return false;
    }
    size_t multiplied = 0;
    size_t next = 0;
    if (!anl_size_mul(value, 10, &multiplied) ||
        !anl_size_add(multiplied, (size_t)(c - '0'), &next)) {
      return false;
    }
    value = next;
  }
  if (value == 0) {
    return false;
  }
  *out = value;
  return true;
}

static bool is_128bit_int_type_atom(const anl_sexpr *expr) {
  return atom_is(expr, "i128") || atom_is(expr, "u128");
}

static const anl_sexpr *find_128bit_type_atom(const anl_sexpr *expr) {
  if (expr == NULL) {
    return NULL;
  }
  if (is_atom(expr)) {
    return is_128bit_int_type_atom(expr) ? expr : NULL;
  }
  if (is_list(expr)) {
    for (size_t i = 1; i < expr->as.list.len; ++i) {
      const anl_sexpr *found = find_128bit_type_atom(expr->as.list.items[i]);
      if (found != NULL) {
        return found;
      }
    }
  }
  return NULL;
}

static bool is_primitive_type_atom(const anl_sexpr *expr) {
  static const char *const names[] = {
      "unit", "bool",     "i8",   "i16", "i32", "i64", "i128",
      "u8",   "u16",      "u32",  "u64", "u128", "f32", "f64",
      "string", "u8x16", "u8x32", "region-token"};
  const size_t count = sizeof(names) / sizeof(names[0]);
  for (size_t i = 0; i < count; ++i) {
    if (atom_is(expr, names[i])) {
      return true;
    }
  }
  return false;
}

static bool is_builtin_type_form_atom_core(const anl_sexpr *atom) {
  static const char *const names[] = {
      "ptr-const", "own", "shared", "result", "ptr", "ptr-mut",
      "rawptr", "rawptr-mut", "array", "ref", "ref-mut", "slice",
      "slice-mut", "ffi", "fn"};
  for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); ++i) {
    if (atom_is(atom, names[i])) return true;
  }
  return false;
}

static bool is_type_param_name_atom_core(const anl_sexpr *e) {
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

static bool is_type_name_atom_core(const anl_sexpr *e) {
  return is_type_param_name_atom_core(e);
}

static bool name_has_reserved_prefix_core(const anl_sexpr *e) {
  if (!is_atom(e) || e->as.atom.len < 9u) return false;
  return memcmp(e->as.atom.data, "anl_mono_", 9u) == 0 ||
         memcmp(e->as.atom.data, "anl_impl_", 9u) == 0;
}

static const char *reserved_prefix_name_core(const anl_sexpr *e) {
  if (is_atom(e) && e->as.atom.len >= 9u &&
      memcmp(e->as.atom.data, "anl_impl_", 9u) == 0) {
    return "anl_impl_";
  }
  return "anl_mono_";
}

static bool type_params_contains_core(const anl_sexpr *params_inner,
                                      const anl_sexpr *name) {
  if (!is_list(params_inner) || !is_atom(name)) return false;
  for (size_t i = 0; i < params_inner->as.list.len; ++i) {
    if (atoms_equal(params_inner->as.list.items[i], name)) return true;
  }
  return false;
}

static bool type_expr_mentions_param_named_core(const anl_sexpr *t,
                                               const anl_sexpr *name) {
  if (t == NULL) return false;
  if (is_atom(t)) return atoms_equal(t, name);
  if (!is_list(t)) return false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (type_expr_mentions_param_named_core(t->as.list.items[i], name)) {
      return true;
    }
  }
  return false;
}

static const anl_sexpr *core_type_params_form(const anl_sexpr *decl) {
  if (!is_list(decl) || decl->as.list.len <= 3u) return NULL;
  const anl_sexpr *p = decl->as.list.items[3];
  return is_form(p, "type-params") ? p : NULL;
}

static const anl_sexpr *core_type_params_inner(const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len != 2u) return NULL;
  const anl_sexpr *inner = form->as.list.items[1];
  return is_list(inner) ? inner : NULL;
}

static const anl_sexpr *core_find_type_decl(anl_core_parser *p,
                                            const anl_sexpr *name) {
  if (p->types_section == NULL || !is_atom(name)) return NULL;
  for (size_t i = 1; i < p->types_section->as.list.len; ++i) {
    const anl_sexpr *decl = p->types_section->as.list.items[i];
    if (is_list(decl) && decl->as.list.len >= 3u &&
        atom_is(decl->as.list.items[0], "type") &&
        atoms_equal(decl->as.list.items[2], name)) {
      return decl;
    }
  }
  return NULL;
}

static size_t core_type_decl_arity(const anl_sexpr *decl) {
  const anl_sexpr *inner =
      core_type_params_inner(core_type_params_form(decl));
  return is_list(inner) ? inner->as.list.len : 0u;
}

static const anl_sexpr *core_find_fn_decl(anl_core_parser *p,
                                          const anl_sexpr *name) {
  const anl_sexpr *sections[2] = {p->imports_section, p->functions_section};
  for (size_t s = 0; s < 2; ++s) {
    const anl_sexpr *section = sections[s];
    if (section == NULL) continue;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *fn = section->as.list.items[i];
      if (is_list(fn) && fn->as.list.len >= 2u &&
          atoms_equal(fn->as.list.items[1], name)) {
        return fn;
      }
    }
  }
  return NULL;
}

static const anl_sexpr *core_fn_type_params_form(const anl_sexpr *fn) {
  if (!is_list(fn) || fn->as.list.len <= 2u) return NULL;
  const anl_sexpr *form = fn->as.list.items[2];
  return is_form(form, "type-params") ? form : NULL;
}

static const anl_sexpr *validate_core_type_params_form(anl_core_parser *p,
                                                       const anl_sexpr *form) {
  if (!is_form(form, "type-params") || form->as.list.len != 2u ||
      !is_list(form->as.list.items[1])) {
    core_fail_at_code(p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "type-params must be (type-params (T ...))");
    return NULL;
  }
  const anl_sexpr *inner = form->as.list.items[1];
  if (inner->as.list.len == 0) {
    core_fail_at_code(p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "type-params must not be empty");
    return NULL;
  }
  for (size_t i = 0; i < inner->as.list.len; ++i) {
    const anl_sexpr *name = inner->as.list.items[i];
    if (!is_type_param_name_atom_core(name)) {
      core_fail_at_code(p, is_atom(name) ? name : form,
                        ANL_DIAG_TYPE_INVALID, "TYPE",
                        "invalid type parameter name");
      return NULL;
    }
    if (is_primitive_type_atom(name)) {
      core_fail_fmt(p, name, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "type parameter name %.*s collides with a primitive type",
                    (int)name->as.atom.len, name->as.atom.data);
      return NULL;
    }
    for (size_t j = 0; j < i; ++j) {
      if (atoms_equal(name, inner->as.list.items[j])) {
        core_fail_fmt(p, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                      "duplicate type parameter %.*s",
                      (int)name->as.atom.len, name->as.atom.data);
        return NULL;
      }
    }
  }
  return inner;
}

static bool validate_effects_field(anl_core_parser *p,
                                   const anl_sexpr *form);

static bool type_form_contains_rawptr_core(const anl_sexpr *expr) {
  if (!is_list(expr) || expr->as.list.len == 0 ||
      !is_atom(expr->as.list.items[0])) {
    return false;
  }
  const anl_sexpr *head = expr->as.list.items[0];
  if (atom_is(head, "ptr") || atom_is(head, "ptr-mut") ||
      atom_is(head, "rawptr") || atom_is(head, "rawptr-mut")) {
    return true;
  }
  for (size_t i = 1; i < expr->as.list.len; ++i) {
    if (type_form_contains_rawptr_core(expr->as.list.items[i])) {
      return true;
    }
  }
  return false;
}

static const anl_sexpr *core_find_trait_decl(anl_core_parser *p,
                                             const anl_sexpr *name);
static const anl_sexpr *trait_find_assoc_decl_core(const anl_sexpr *trait,
                                                    const anl_sexpr *name);
static size_t trait_assoc_arity_core(const anl_sexpr *decl);
static bool core_assoc_contains(const anl_core_parser *p,
                                const anl_sexpr *atom);

static int core_assoc_index(const anl_core_parser *p,
                            const anl_sexpr *atom) {
  if (!is_atom(atom)) return -1;
  for (size_t i = 0; i < p->assoc_count; ++i) {
    if (atoms_equal(p->assoc_names[i], atom)) return (int)i;
  }
  return -1;
}

static bool validate_type_flags(anl_core_parser *p, const anl_sexpr *expr,
                                const anl_sexpr *type_params,
                                bool inst_arg, bool in_type_app);
static bool core_require_trait_object_safe(anl_core_parser *p,
                                           const anl_sexpr *trait_name,
                                           const anl_sexpr *trait,
                                           const anl_sexpr *at);
static bool type_form_contains_dyn_core(const anl_sexpr *t) {
  if (is_list(t) && t->as.list.len >= 2u &&
      is_atom(t->as.list.items[0]) && atom_is(t->as.list.items[0], "dyn")) {
    return true;
  }
  if (is_list(t)) {
    for (size_t i = 0; i < t->as.list.len; ++i) {
      if (type_form_contains_dyn_core(t->as.list.items[i])) return true;
    }
  }
  return false;
}
static bool validate_type(anl_core_parser *p, const anl_sexpr *expr) {
  return validate_type_flags(p, expr, p->cur_type_params, false, false);
}

static bool validate_type_flags(anl_core_parser *p, const anl_sexpr *expr,
                                const anl_sexpr *type_params,
                                bool inst_arg, bool in_type_app) {
  if (is_atom(expr)) {
    if (atom_is(expr, "dyn")) {
      return core_fail_at_code(p, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "dyn type must be (dyn TRAIT)");
    }
    if (p->allow_self_type && atom_is(expr, "Self")) {
      return true;
    }
    if (core_assoc_contains(p, expr)) {
      int ai = core_assoc_index(p, expr);
      size_t arity = ai >= 0 ? p->assoc_arities[ai] : 0u;
      if (arity > 0u) {
        const anl_sexpr *tn = p->cur_trait_name;
        return core_fail_fmt(
            p, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
            "associated type %.*s.%.*s expects %zu type argument%s, got 0",
            tn != NULL ? (int)tn->as.atom.len : 0,
            tn != NULL ? tn->as.atom.data : "",
            (int)expr->as.atom.len, expr->as.atom.data, arity,
            arity == 1u ? "" : "s");
      }
      return true;
    }
    if (is_128bit_int_type_atom(expr)) {
      return core_fail_at_code(
          p, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
          "128-bit integer types (i128/u128) are not supported");
    }
    if (is_primitive_type_atom(expr)) {
      return true;
    }
    if (type_params_contains_core(type_params, expr)) {
      return true;
    }
    const anl_sexpr *decl = core_find_type_decl(p, expr);
    if (decl != NULL) {
      size_t arity = core_type_decl_arity(decl);
      if (arity > 0) {
        core_fail_fmt(p, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "type %.*s expects %zu type argument%s, got 0",
                      (int)expr->as.atom.len, expr->as.atom.data, arity,
                      arity == 1 ? "" : "s");
        return false;
      }
      return true;
    }
    if (inst_arg) {
      core_fail_fmt(p, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "type argument contains unbound type parameter %.*s",
                    (int)expr->as.atom.len, expr->as.atom.data);
      return false;
    }
    if (type_params != NULL || in_type_app ||
        (expr->as.atom.len > 0 && expr->as.atom.data[0] >= 'A' &&
         expr->as.atom.data[0] <= 'Z')) {
      core_fail_fmt(p, expr, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown type %.*s",
                    (int)expr->as.atom.len, expr->as.atom.data);
      return false;
    }
    if (is_ident_atom(expr)) return true;
    return core_fail(p, expr, "invalid type name");
  }
  if (!is_list(expr) || expr->as.list.len == 0) {
    return core_fail(p, expr, "invalid type expression");
  }

  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  const anl_sexpr *head = items[0];
  if (!is_atom(head)) {
    return core_fail(p, expr, "type form must start with an atom");
  }

  if (atom_is(head, "dyn")) {
    if (len == 1u) {
      return core_fail_at_code(p, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "dyn type must be (dyn TRAIT)");
    }
    if (len > 2u) {
      return core_fail_at_code(
          p, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
          "dyn type takes exactly one trait in this version");
    }
    if (!is_atom(items[1]) || !is_type_name_atom_core(items[1])) {
      return core_fail_at_code(p, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "dyn type must be (dyn TRAIT)");
    }
    const anl_sexpr *trait_decl = core_find_trait_decl(p, items[1]);
    if (trait_decl == NULL) {
      return core_fail_fmt(p, items[1], ANL_DIAG_UNKNOWN_NAME, "NAME",
                           "unknown trait %.*s",
                           (int)items[1]->as.atom.len,
                           items[1]->as.atom.data);
    }
    if (!core_require_trait_object_safe(p, items[1], trait_decl, expr)) {
      return false;
    }
    return true;
  }
  if (atom_is(head, "ptr-const")) {
    return core_fail_type(p, expr,
                          "ptr-const is only allowed in .anlbind bindings");
  }
  if (atom_is(head, "inst")) {
    return core_fail_at_code(
        p, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
        "(inst ...) is only allowed as a call target or fnref target");
  }
  if (atom_is(head, "own") || atom_is(head, "shared") ||
      atom_is(head, "result") || atom_is(head, "ptr") ||
      atom_is(head, "ptr-mut") || atom_is(head, "rawptr") ||
      atom_is(head, "rawptr-mut")) {
    if (len != 2) {
      return core_fail(p, expr, "type form takes one argument");
    }
    return validate_type_flags(p, items[1], type_params, inst_arg,
                               in_type_app);
  }

  if (atom_is(head, "array")) {
    if (len != 3) {
      return core_fail(p, expr, "array type takes an element type and length");
    }
    size_t length = 0;
    if (!validate_type_flags(p, items[1], type_params, inst_arg,
                             in_type_app) ||
        !parse_positive_size_atom(items[2], &length)) {
      if (!p->failed) {
        core_fail(p, items[2], "array length must be a positive integer");
      }
      return false;
    }
    (void)length;
    return true;
  }

  if (atom_is(head, "ref") || atom_is(head, "ref-mut") ||
      atom_is(head, "slice") || atom_is(head, "slice-mut")) {
    if (len != 3) {
      return core_fail(p, expr, "reference type takes a region and a type");
    }
    if (!is_ident_atom(items[1])) {
      return core_fail(p, items[1], "invalid region name");
    }
    return validate_type_flags(p, items[2], type_params, inst_arg,
                               in_type_app);
  }

  if (atom_is(head, "ffi")) {
    if (len != 3 || !is_qname_atom(items[1]) || !is_ident_atom(items[2])) {
      return core_fail(p, expr, "ffi type must be (ffi BINDING TYPE)");
    }
    return true;
  }
  if (atom_is(head, "assoc-type")) {
    if (len < 4u || !is_atom(items[1]) || !is_atom(items[2])) {
      return core_fail_at_code(p, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "assoc-type must be (assoc-type TRAIT ITEM TYPE)");
    }
    const anl_sexpr *ptrait = core_find_trait_decl(p, items[1]);
    if (ptrait == NULL) {
      return core_fail_fmt(p, items[1], ANL_DIAG_UNKNOWN_NAME, "NAME",
                           "unknown trait %.*s",
                           (int)items[1]->as.atom.len,
                           items[1]->as.atom.data);
    }
    const anl_sexpr *adecl = trait_find_assoc_decl_core(ptrait, items[2]);
    if (adecl == NULL) {
      return core_fail_fmt(p, items[2], ANL_DIAG_UNKNOWN_NAME, "NAME",
                           "unknown associated type %.*s.%.*s",
                           (int)items[1]->as.atom.len,
                           items[1]->as.atom.data,
                           (int)items[2]->as.atom.len,
                           items[2]->as.atom.data);
    }
    const size_t arity = trait_assoc_arity_core(adecl);
    const size_t got = len - 4u;
    if (arity == 0u) {
      if (len != 4u) {
        return core_fail_at_code(p, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "assoc-type must be (assoc-type TRAIT ITEM TYPE)");
      }
    } else {
      if (got != arity) {
        return core_fail_fmt(
            p, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
            "associated type %.*s.%.*s expects %zu type argument%s, got %zu",
            (int)items[1]->as.atom.len, items[1]->as.atom.data,
            (int)items[2]->as.atom.len, items[2]->as.atom.data, arity,
            arity == 1u ? "" : "s", got);
      }
    }
    if (!validate_type_flags(p, items[3], type_params, inst_arg,
                             in_type_app)) {
      return false;
    }
    for (size_t i = 4u; i < len; ++i) {
      if (!validate_type_flags(p, items[i], type_params, inst_arg, true)) {
        return false;
      }
    }
    return true;
  }

  if (atom_is(head, "closure") || atom_is(head, "capture-env")) {
    if (atom_is(head, "closure")) {
      size_t pos = 1u;
      bool unsafe = false;
      if (pos < len && is_form(items[pos], "safety")) {
        if (items[pos]->as.list.len != 2u ||
            !is_atom(items[pos]->as.list.items[1]) ||
            !atom_is(items[pos]->as.list.items[1], "unsafe")) {
          return core_fail_at_code(p, items[pos], ANL_DIAG_TYPE_INVALID,
                                   "TYPE", "malformed closure type");
        }
        unsafe = anl_safety_form_is_unsafe(items[pos]);
        pos += 1u;
      }
      if (pos < len && is_form(items[pos], "type-params")) {
        return core_fail_at_code(p, items[pos], ANL_DIAG_TYPE_INVALID,
                                 "TYPE",
                                 "closure types cannot declare type parameters");
      }
      if (pos < len && is_form(items[pos], "regions")) {
        for (size_t i = 1; i < items[pos]->as.list.len; ++i) {
          if (!is_ident_atom(items[pos]->as.list.items[i])) {
            return core_fail_at_code(p, items[pos], ANL_DIAG_TYPE_INVALID,
                                     "TYPE", "invalid region name");
          }
        }
        pos += 1u;
      }
      if (len - pos != 4u || !is_form(items[pos], "params") ||
          !is_form(items[pos + 1u], "ret") ||
          items[pos + 1u]->as.list.len != 2u ||
          !is_form(items[pos + 2u], "effects") ||
          !is_form(items[pos + 3u], "captures")) {
        return core_fail_at_code(p, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "malformed closure type");
      }
      const anl_sexpr *params = items[pos];
      const anl_sexpr *ret_form = items[pos + 1u];
      const anl_sexpr *effects_form = items[pos + 2u];
      const anl_sexpr *caps = items[pos + 3u];
      if (caps->as.list.len < 2u) {
        if (unsafe) {
          return core_fail_at_code(
              p, caps, ANL_DIAG_UNSUPPORTED, "TYPE",
              "unsafe closures without captures are not supported in this "
              "version");
        }
        return core_fail_at_code(p, caps, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "closure type captures must not be empty");
      }
      const bool rawptr_allowed = anl_safety_permits_rawptr(unsafe);
      for (size_t i = 1; i < params->as.list.len; ++i) {
        if (!validate_type_flags(p, params->as.list.items[i], type_params,
                                 inst_arg, in_type_app)) {
          return false;
        }
        if (!rawptr_allowed &&
            type_form_contains_rawptr_core(params->as.list.items[i])) {
          return core_fail_at_code(
              p, params->as.list.items[i], ANL_DIAG_TYPE_INVALID, "TYPE",
              "raw pointer types are not allowed in closure types");
        }
      }
      if (!validate_type_flags(p, ret_form->as.list.items[1], type_params,
                               inst_arg, in_type_app)) {
        return false;
      }
      if (!rawptr_allowed &&
          type_form_contains_rawptr_core(ret_form->as.list.items[1])) {
        return core_fail_at_code(
            p, ret_form->as.list.items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
            "raw pointer types are not allowed in closure types");
      }
      if (!validate_effects_field(p, effects_form)) return false;
      for (size_t i = 1; i < caps->as.list.len; ++i) {
        const anl_sexpr *cap = caps->as.list.items[i];
        if (!is_form(cap, "copy") && !is_form(cap, "move") &&
            !is_form(cap, "borrow") && !is_form(cap, "borrow-mut")) {
          return core_fail_at_code(p, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                                   "malformed closure capture");
        }
        const size_t want = (is_form(cap, "copy") || is_form(cap, "move"))
                                ? 2u : 3u;
        if (cap->as.list.len != want) {
          return core_fail_at_code(p, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                                   "malformed closure capture");
        }
        if (want == 3u && !is_ident_atom(cap->as.list.items[1])) {
          return core_fail_at_code(p, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                                   "invalid closure capture region");
        }
        if (!validate_type_flags(p, cap->as.list.items[want - 1u],
                                 type_params, inst_arg, in_type_app)) {
          return false;
        }
        if (!rawptr_allowed &&
            type_form_contains_rawptr_core(cap->as.list.items[want - 1u])) {
          return core_fail_at_code(
              p, cap->as.list.items[want - 1u], ANL_DIAG_TYPE_INVALID,
              "TYPE", "raw pointer types are not allowed in closure types");
        }
      }
      return true;
    }
    if (len < 2u) {
      return core_fail_at_code(p, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "malformed capture environment type");
    }
    for (size_t i = 1; i < len; ++i) {
      const anl_sexpr *cap = items[i];
      const bool is_copy = is_form(cap, "copy");
      const bool is_move = is_form(cap, "move");
      const bool is_borrow = is_form(cap, "borrow");
      const bool is_borrow_mut = is_form(cap, "borrow-mut");
      const size_t want = is_copy || is_move ? 2u : 3u;
      if ((!is_copy && !is_move && !is_borrow && !is_borrow_mut) ||
          cap->as.list.len != want) {
        return core_fail_at_code(p, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "malformed capture environment type");
      }
      if ((is_borrow || is_borrow_mut) &&
          !is_ident_atom(cap->as.list.items[1])) {
        return core_fail_at_code(p, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "invalid closure capture region");
      }
      const anl_sexpr *ty = cap->as.list.items[want - 1u];
      if (!validate_type_flags(p, ty, type_params, inst_arg, in_type_app)) {
        return false;
      }
    }
    return true;
  }

  if (atom_is(head, "fn")) {
    if (len >= 2 && is_form(items[1], "type-params")) {
      return core_fail_at_code(
          p, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
          "function types cannot declare type parameters");
    }
    if (len != 4 && len != 5) {
      return core_fail(
          p, expr,
          "function type must be (fn (params TYPE...) (ret TYPE) (effects ...))");
    }
    if (len == 5) {
      const anl_sexpr *mark = items[4];
      if (!is_form(mark, "method") || mark->as.list.len < 2u ||
          mark->as.list.len > 3u || !is_atom(mark->as.list.items[1]) ||
          (!atom_is(mark->as.list.items[1], "shared") &&
           !atom_is(mark->as.list.items[1], "linear")) ||
          (mark->as.list.len == 3u && !is_ident_atom(mark->as.list.items[2]))) {
        return core_fail_at_code(p, mark, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "malformed method value type marker");
      }
    }
    const anl_sexpr *params = items[1];
    if (!is_form(params, "params")) {
      return core_fail(p, params,
                       "function type params must be (params TYPE...)");
    }
    for (size_t i = 1; i < params->as.list.len; ++i) {
      if (!validate_type_flags(p, params->as.list.items[i], type_params,
                               inst_arg, in_type_app)) {
        return false;
      }
      if (type_form_contains_rawptr_core(params->as.list.items[i])) {
        return core_fail_at_code(
            p, params->as.list.items[i], ANL_DIAG_TYPE_INVALID, "TYPE",
            "raw pointer types are not allowed in function types");
      }
    }
    const anl_sexpr *ret = items[2];
    if (!is_form(ret, "ret") || ret->as.list.len != 2) {
      return core_fail(p, ret, "function type ret must be (ret TYPE)");
    }
    if (!validate_type_flags(p, ret->as.list.items[1], type_params,
                             inst_arg, in_type_app)) {
      return false;
    }
    if (type_form_contains_rawptr_core(ret->as.list.items[1])) {
      return core_fail_at_code(
          p, ret->as.list.items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
          "raw pointer types are not allowed in function types");
    }
    return validate_effects_field(p, items[3]);
  }

  if (type_params_contains_core(type_params, head)) {
    return core_fail_fmt(p, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "type parameter %.*s cannot be applied to type arguments",
                         (int)head->as.atom.len, head->as.atom.data);
  }
  int assoc_idx = core_assoc_index(p, head);
  if (assoc_idx >= 0) {
    const size_t arity = p->assoc_arities[assoc_idx];
    const size_t got = len - 1u;
    if (arity == 0u) {
      return core_fail_fmt(p, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                           "associated type %.*s cannot be applied to type arguments",
                           (int)head->as.atom.len, head->as.atom.data);
    }
    if (got != arity) {
      const anl_sexpr *tn = p->cur_trait_name;
      return core_fail_fmt(
          p, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
          "associated type %.*s.%.*s expects %zu type argument%s, got %zu",
          tn != NULL ? (int)tn->as.atom.len : 0,
          tn != NULL ? tn->as.atom.data : "",
          (int)head->as.atom.len, head->as.atom.data, arity,
          arity == 1u ? "" : "s", got);
    }
    for (size_t i = 1u; i < len; ++i) {
      if (!validate_type_flags(p, items[i], type_params, inst_arg, true)) {
        return false;
      }
    }
    return true;
  }
  const anl_sexpr *decl = core_find_type_decl(p, head);
  if (decl == NULL) {
    if (!inst_arg && !in_type_app && type_params == NULL) {
      return core_fail(p, expr, "unknown type form");
    }
    return core_fail_fmt(p, head, ANL_DIAG_UNKNOWN_NAME, "NAME",
                         "unknown type %.*s", (int)head->as.atom.len,
                         head->as.atom.data);
  }
  const size_t arity = core_type_decl_arity(decl);
  if (arity == 0) {
    return core_fail_fmt(p, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "type %.*s is not generic",
                         (int)head->as.atom.len, head->as.atom.data);
  }
  if (len - 1u != arity) {
    return core_fail_fmt(p, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "type %.*s expects %zu type argument%s, got %zu",
                         (int)head->as.atom.len, head->as.atom.data, arity,
                         arity == 1 ? "" : "s", len - 1u);
  }
  for (size_t i = 1; i < len; ++i) {
    if (!validate_type_flags(p, items[i], type_params, inst_arg, true)) {
      return false;
    }
  }
  return true;
}

static bool validate_field(anl_core_parser *p, const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len != 3 ||
      !atom_is(form->as.list.items[0], "field")) {
    return core_fail(p, form, "field must be (field NAME TYPE)");
  }
  if (!is_ident_atom(form->as.list.items[1])) {
    return core_fail(p, form->as.list.items[1], "invalid field name");
  }
  return validate_type(p, form->as.list.items[2]);
}

static bool fields_have_duplicate_name(const anl_sexpr *const *fields,
                                       size_t count) {
  for (size_t i = 0; i < count; ++i) {
    const anl_sexpr *a = fields[i]->as.list.items[1];
    for (size_t j = 0; j < i; ++j) {
      const anl_sexpr *b = fields[j]->as.list.items[1];
      if (atoms_equal(a, b)) {
        return true;
      }
    }
  }
  return false;
}

static bool validate_type_body(anl_core_parser *p, const anl_sexpr *decl) {
  const anl_sexpr **items = (const anl_sexpr **)decl->as.list.items;
  const size_t len = decl->as.list.len;
  const anl_sexpr *kind = items[1];
  const anl_sexpr *name = items[2];

  const anl_sexpr *saved_params = p->cur_type_params;
  const anl_sexpr *type_params_form = NULL;
  if (len > 3u && is_form(items[3], "type-params")) {
    type_params_form = items[3];
  }
  for (size_t i = 3; i < len; ++i) {
    if (core_trait_super_clause_item(items[i])) {
      return core_fail_at_code(p, items[i], ANL_DIAG_TYPE_INVALID, "TYPE",
                               "supertrait clause is only allowed in trait declarations");
    }
  }
  const anl_sexpr *params_inner = NULL;
  if (type_params_form != NULL) {
    params_inner = validate_core_type_params_form(p, type_params_form);
    if (params_inner == NULL) return false;
  }
  p->cur_type_params = params_inner;

  if (atom_is(kind, "struct")) {
    size_t start = 3;
    if (type_params_form != NULL) start = 4;
    bool has_repr = false;
    if (len > start && is_form(items[start], "repr")) {
      anl_repr_kind repr = ANL_REPR_NONE;
      if (!anl_layout_parse_repr(items[start], &repr)) {
        core_fail_type(p, items[start],
                       "repr must be (repr c) or (repr c packed)");
        return false;
      }
      has_repr = true;
      start += 1u;
    }
    for (size_t i = start; i < len; ++i) {
      if (is_form(items[i], "type-params")) {
        core_fail_at_code(p, items[i], ANL_DIAG_TYPE_INVALID, "TYPE",
                          "type-params must appear after the type name");
        return false;
      }
      if (is_form(items[i], "repr")) {
        core_fail_type(
            p, items[i],
            has_repr ? "duplicate repr annotation on struct"
                     : "repr annotation must appear before struct fields");
        return false;
      }
    }
    if (len <= start) {
      return core_fail(p, decl, "struct needs at least one field");
    }
    const anl_sexpr **fields = items + start;
    const size_t field_count = len - start;
    for (size_t i = 0; i < field_count; ++i) {
      if (!validate_field(p, fields[i])) {
        return false;
      }
    }
    if (fields_have_duplicate_name(fields, field_count)) {
      return core_fail(p, decl, "duplicate field name in struct");
    }
    p->cur_type_params = saved_params;
    return true;
  }

  if (!atom_is(kind, "struct")) {
    for (size_t i = 3; i < len; ++i) {
      if (is_form(items[i], "repr")) {
        return core_fail_type(p, items[i],
                              "repr annotation is only allowed on struct types");
      }
    }
  }

  if (atom_is(kind, "enum")) {
    size_t start = 3;
    if (type_params_form != NULL) start = 4;
    if (len <= start) {
      return core_fail(p, decl, "enum needs at least one variant");
    }
    for (size_t i = start; i < len; ++i) {
      const anl_sexpr *variant = items[i];
      if (is_form(variant, "type-params")) {
        core_fail_at_code(p, variant, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "type-params must appear after the type name");
        return false;
      }
      if (!is_list(variant) || variant->as.list.len < 2 ||
          !atom_is(variant->as.list.items[0], "variant")) {
        return core_fail(p, variant, "variant must be (variant NAME ...)");
      }
      if (!is_ident_atom(variant->as.list.items[1])) {
        return core_fail(p, variant->as.list.items[1],
                         "invalid variant name");
      }
      for (size_t j = start; j < i; ++j) {
        const anl_sexpr *previous = items[j];
        if (is_list(previous) && previous->as.list.len >= 2u &&
            atom_is(previous->as.list.items[0], "variant") &&
            atoms_equal(variant->as.list.items[1],
                        previous->as.list.items[1])) {
          return core_fail(p, variant, "duplicate variant name in enum");
        }
      }
      const anl_sexpr **fields = (const anl_sexpr **)variant->as.list.items + 2;
      const size_t field_count = variant->as.list.len - 2;
      for (size_t j = 0; j < field_count; ++j) {
        if (!validate_field(p, fields[j])) {
          return false;
        }
      }
      if (fields_have_duplicate_name(fields, field_count)) {
        return core_fail(p, variant, "duplicate field name in variant");
      }
    }
    p->cur_type_params = saved_params;
    return true;
  }

  if (atom_is(kind, "opaque")) {
    if (type_params_form != NULL) {
      core_fail_fmt(p, type_params_form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "opaque type %.*s cannot have type parameters",
                    (int)name->as.atom.len, name->as.atom.data);
      return false;
    }
    for (size_t i = 4; i < len; ++i) {
      if (is_form(items[i], "type-params")) {
        core_fail_at_code(p, items[i], ANL_DIAG_TYPE_INVALID, "TYPE",
                          "type-params must appear after the type name");
        return false;
      }
    }
    if (len != 3) {
      return core_fail(p, decl, "opaque type takes only a name");
    }
    p->cur_type_params = saved_params;
    return true;
  }

  return core_fail(p, items[1], "unknown type kind");
}

static bool validate_types_section(anl_core_parser *p, const anl_sexpr *section) {
  if (!is_form(section, "types")) {
    return core_fail(p, section, "expected (types ...)");
  }
  p->types_section = section;
  const anl_sexpr **items = (const anl_sexpr **)section->as.list.items;
  const size_t len = section->as.list.len;

  for (size_t i = 1; i < len; ++i) {
    const anl_sexpr *decl = items[i];
    if (is_form(decl, "trait") || is_form(decl, "impl")) {
      continue;
    }
    if (core_trait_super_clause_item(decl)) {
      return core_fail_at_code(p, decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "supertrait clause is only allowed in trait declarations");
    }
    if (!is_list(decl) || decl->as.list.len < 3 ||
        !atom_is(decl->as.list.items[0], "type")) {
      return core_fail(p, decl, "type declaration must be (type ...)");
    }
    const anl_sexpr *name = decl->as.list.items[2];
    if (!is_type_name_atom_core(name)) {
      return core_fail(p, name, "invalid type name");
    }
    if (name_has_reserved_prefix_core(name)) {
      core_fail_fmt(p, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                    "name %.*s uses reserved prefix %s",
                    (int)name->as.atom.len, name->as.atom.data,
                    reserved_prefix_name_core(name));
      return false;
    }
    if (is_primitive_type_atom(name) ||
        is_builtin_type_form_atom_core(name)) {
      core_fail_fmt(p, name, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "type name %.*s is reserved",
                    (int)name->as.atom.len, name->as.atom.data);
      return false;
    }
    for (size_t j = 1; j < len; ++j) {
      if (j == i) continue;
      const anl_sexpr *other = items[j];
      if (is_list(other) && other->as.list.len >= 3u &&
          atom_is(other->as.list.items[0], "type") &&
          atoms_equal(name, other->as.list.items[2])) {
        core_fail_fmt(p, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                      "duplicate type name %.*s",
                      (int)name->as.atom.len, name->as.atom.data);
        return false;
      }
    }
  }
  for (size_t i = 1; i < len; ++i) {
    if (is_form(items[i], "trait") || is_form(items[i], "impl")) {
      continue;
    }
    if (!validate_type_body(p, items[i])) {
      return false;
    }
  }
  return true;
}

static bool regions_contain_name(const anl_sexpr *regions_form,
                                 const anl_sexpr *name) {
  if (regions_form == NULL) {
    return false;
  }
  for (size_t i = 1; i < regions_form->as.list.len; ++i) {
    if (atoms_equal(regions_form->as.list.items[i], name)) {
      return true;
    }
  }
  return false;
}

static bool params_contain_name(const anl_sexpr *params_form,
                                const anl_sexpr *name) {
  if (params_form == NULL) {
    return false;
  }
  for (size_t i = 1; i < params_form->as.list.len; ++i) {
    const anl_sexpr *param = params_form->as.list.items[i];
    if (is_list(param) && param->as.list.len == 2 &&
        atoms_equal(param->as.list.items[0], name)) {
      return true;
    }
  }
  return false;
}

static bool validate_regions_field(anl_core_parser *p, const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len == 0 ||
      !atom_is(form->as.list.items[0], "regions")) {
    return core_fail(p, form, "malformed regions field");
  }
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  for (size_t i = 1; i < len; ++i) {
    if (!is_ident_atom(items[i]) || atom_is(items[i], "frame") ||
        atom_is(items[i], "static")) {
      return core_fail(p, items[i], "invalid region parameter name");
    }
    for (size_t j = 1; j < i; ++j) {
      if (atoms_equal(items[i], items[j])) {
        return core_fail(p, items[i], "duplicate region parameter");
      }
    }
  }
  return true;
}

static bool validate_outlives_field(anl_core_parser *p, const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len != 3 ||
      !atom_is(form->as.list.items[0], "outlives")) {
    return core_fail(p, form, "outlives must be (outlives LONGER SHORTER)");
  }
  if (!is_ident_atom(form->as.list.items[1]) ||
      !is_ident_atom(form->as.list.items[2])) {
    return core_fail(p, form, "outlives takes two region names");
  }
  return true;
}

static bool validate_binding_items(anl_core_parser *p, const anl_sexpr *form,
                                   const anl_sexpr *regions_form,
                                   const anl_sexpr *params_form,
                                   bool is_locals) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  for (size_t i = 1; i < len; ++i) {
    const anl_sexpr *binding = items[i];
    if (!is_list(binding) || binding->as.list.len != 2 ||
        !is_ident_atom(binding->as.list.items[0])) {
      return core_fail(p, binding, "binding must be (NAME TYPE)");
    }
    const anl_sexpr *name = binding->as.list.items[0];
    if (regions_contain_name(regions_form, name)) {
      return core_fail(p, name, "name collides with a region parameter");
    }
    if (is_locals && params_contain_name(params_form, name)) {
      return core_fail(p, name, "local name collides with a parameter");
    }
    for (size_t j = 1; j < i; ++j) {
      const anl_sexpr *previous = items[j];
      if (is_list(previous) && previous->as.list.len == 2 &&
          atoms_equal(name, previous->as.list.items[0])) {
        if (is_locals) {
          return core_fail(p, name, "duplicate local name");
        }
        return core_fail(p, name, "duplicate parameter name");
      }
    }
    if (!validate_type(p, binding->as.list.items[1])) {
      return false;
    }
  }
  return true;
}

static bool validate_effects_field(anl_core_parser *p,
                                   const anl_sexpr *form) {
  static const char *const allowed[] = {"io", "alloc", "abort", "task"};
  const size_t allowed_count = sizeof(allowed) / sizeof(allowed[0]);

  if (!is_list(form) || form->as.list.len == 0 ||
      !atom_is(form->as.list.items[0], "effects")) {
    return core_fail(p, form, "malformed effects field");
  }
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  for (size_t i = 1; i < len; ++i) {
    if (!is_atom(items[i])) {
      return core_fail(p, items[i], "effect name must be an atom");
    }
    bool known = false;
    for (size_t j = 0; j < allowed_count; ++j) {
      if (atom_is(items[i], allowed[j])) {
        known = true;
        break;
      }
    }
    if (!known) {
      return core_fail(p, items[i], "unknown effect");
    }
    for (size_t j = 1; j < i; ++j) {
      if (atoms_equal(items[i], items[j])) {
        return core_fail(p, items[i], "duplicate effect");
      }
    }
  }
  return true;
}

static bool validate_safety_field(anl_core_parser *p, const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len != 2 ||
      !atom_is(form->as.list.items[0], "safety")) {
    return core_fail(p, form, "safety must be (safety safe|unsafe)");
  }
  const anl_sexpr *value = form->as.list.items[1];
  if (!atom_is(value, "safe") && !atom_is(value, "unsafe")) {
    return core_fail(p, value, "safety must be safe or unsafe");
  }
  return true;
}

static const anl_sexpr *core_find_trait_decl(anl_core_parser *p,
                                             const anl_sexpr *name) {
  if (!is_atom(name)) return NULL;
  for (size_t i = 0; i < p->trait_decl_count; ++i) {
    const anl_sexpr *decl = p->trait_decls[i];
    if (is_list(decl) && decl->as.list.len >= 3u &&
        atoms_equal(decl->as.list.items[1], name)) {
      return decl;
    }
  }
  return NULL;
}

static const anl_sexpr *trait_find_method_core(const anl_sexpr *trait,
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

static bool core_trait_super_clause_item(const anl_sexpr *item) {
  return is_form(item, "supertrait") || is_form(item, "supertraits");
}

static bool core_trait_supertrait_reaches(anl_core_parser *p,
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
  const anl_sexpr *trait = core_find_trait_decl(p, current);
  if (trait == NULL) return false;
  visited[(*visited_count)++] = current;
  for (size_t i = 2; i < trait->as.list.len; ++i) {
    const anl_sexpr *item = trait->as.list.items[i];
    if (!core_trait_super_clause_item(item)) continue;
    for (size_t j = 1; j < item->as.list.len; ++j) {
      const anl_sexpr *sup = item->as.list.items[j];
      if (!is_atom(sup)) continue;
      if (core_trait_supertrait_reaches(p, sup, target, visited,
                                        visited_count)) {
        return true;
      }
    }
  }
  return false;
}

static const anl_sexpr *trait_find_assoc_decl_core(const anl_sexpr *trait,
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

static size_t trait_assoc_arity_core(const anl_sexpr *decl) {
  if (!is_list(decl) || decl->as.list.len < 4u) return 0u;
  const anl_sexpr *form = decl->as.list.items[3];
  if (!is_form(form, "type-params") || form->as.list.len != 2u) return 0u;
  const anl_sexpr *inner = form->as.list.items[1];
  return is_list(inner) ? inner->as.list.len : 0u;
}

static const anl_sexpr *trait_find_assoc_const_decl_core(const anl_sexpr *trait,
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

static const anl_sexpr *core_fn_field(const anl_sexpr *fn,
                                     const char *name) {
  if (!is_list(fn)) return NULL;
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    if (is_form(fn->as.list.items[i], name)) return fn->as.list.items[i];
  }
  return NULL;
}

static bool core_type_mentions_self(const anl_sexpr *t) {
  if (is_atom(t)) return atom_is(t, "Self");
  if (!is_list(t)) return false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (core_type_mentions_self(t->as.list.items[i])) return true;
  }
  return false;
}

static bool core_trait_object_problem(anl_core_parser *p,
                                      const anl_sexpr *trait,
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
    if (core_trait_super_clause_item(item)) {
      for (size_t j = 1; j < item->as.list.len; ++j) {
        const anl_sexpr *sup = item->as.list.items[j];
        if (!is_atom(sup)) continue;
        const anl_sexpr *parent = core_find_trait_decl(p, sup);
        if (parent == NULL) continue;
        char inner[512];
        inner[0] = '\0';
        if (!core_trait_object_problem(p, parent, sup, visited, visited_count,
                                       inner, sizeof(inner))) {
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
    const anl_sexpr *params = core_fn_field(item, "params");
    if (params != NULL && is_list(params)) {
      for (size_t pi = 1; pi < params->as.list.len; ++pi) {
        const anl_sexpr *param = params->as.list.items[pi];
        if (!is_list(param) || param->as.list.len != 2u) continue;
        const anl_sexpr *pt = param->as.list.items[1];
        if (!core_type_mentions_self(pt)) continue;
        if (pi == 1u) {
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
    const anl_sexpr *ret = core_fn_field(item, "ret");
    if (ret != NULL && is_list(ret) && ret->as.list.len == 2u &&
        core_type_mentions_self(ret->as.list.items[1])) {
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

static bool core_require_trait_object_safe(anl_core_parser *p,
                                           const anl_sexpr *trait_name,
                                           const anl_sexpr *trait,
                                           const anl_sexpr *at) {
  char msg[512];
  msg[0] = '\0';
  const anl_sexpr *visited[32];
  size_t visited_count = 0;
  if (core_trait_object_problem(p, trait, trait_name, visited,
                                &visited_count, msg, sizeof(msg))) {
    return true;
  }
  return core_fail_fmt(p, at, ANL_DIAG_E_TRAIT_OBJECT, "TYPE", "%s", msg);
}

static bool core_int_scalar_type_info(const anl_sexpr *t, unsigned *bits,
                                      bool *is_signed) {
  if (!is_atom(t)) return false;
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
      *bits = table[i].bits;
      *is_signed = table[i].is_signed;
      return true;
    }
  }
  return false;
}

static bool core_validate_assoc_const_type(anl_core_parser *p,
                                           const anl_sexpr *t,
                                           unsigned *bits, bool *is_signed) {
  if (!is_atom(t)) {
    return core_fail_at_code(
        p, t, ANL_DIAG_TYPE_INVALID, "TYPE",
        "associated constant type must be an integer scalar type");
  }
  if (is_128bit_int_type_atom(t)) {
    return core_fail_at_code(
        p, t, ANL_DIAG_UNSUPPORTED, "TYPE",
        "128-bit integer types (i128/u128) are not supported");
  }
  if (core_int_scalar_type_info(t, bits, is_signed)) return true;
  if (is_primitive_type_atom(t) || is_builtin_type_form_atom_core(t)) {
    return core_fail_at_code(
        p, t, ANL_DIAG_TYPE_INVALID, "TYPE",
        "associated constant type must be an integer scalar type");
  }
  if (is_type_name_atom_core(t) && t->as.atom.len > 0u &&
      t->as.atom.data[0] >= 'A' && t->as.atom.data[0] <= 'Z') {
    return core_fail_fmt(p, t, ANL_DIAG_UNKNOWN_NAME, "NAME",
                         "unknown type %.*s", (int)t->as.atom.len,
                         t->as.atom.data);
  }
  return core_fail_at_code(
      p, t, ANL_DIAG_TYPE_INVALID, "TYPE",
      "associated constant type must be an integer scalar type");
}

static bool core_parse_int_literal_for_type(const anl_sexpr *lit,
                                            unsigned bits, bool is_signed) {
  if (!is_atom(lit) || lit->as.atom.len == 0u) return false;
  const char *text = lit->as.atom.data;
  const size_t len = lit->as.atom.len;
  size_t start = 0;
  bool negative = false;
  if (text[0] == '-') {
    if (!is_signed || len == 1u) return false;
    negative = true;
    start = 1u;
  }
  uint64_t magnitude = 0;
  for (size_t i = start; i < len; ++i) {
    unsigned char c = (unsigned char)text[i];
    if (c < '0' || c > '9') return false;
    uint64_t digit = (uint64_t)(c - '0');
    if (magnitude > (UINT64_MAX - digit) / 10u) return false;
    magnitude = magnitude * 10u + digit;
  }
  if (is_signed) {
    uint64_t min_mag = bits == 64u ? ((uint64_t)1u << 63u)
                                   : ((uint64_t)1u << (bits - 1u));
    if (negative) return magnitude <= min_mag;
    return magnitude <= min_mag - 1u;
  }
  if (negative) return false;
  uint64_t max_mag = bits == 64u ? UINT64_MAX
                                 : (((uint64_t)1u << bits) - 1u);
  return magnitude <= max_mag;
}

static bool core_validate_assoc_const_value(
    anl_core_parser *p, const anl_sexpr *at, const anl_sexpr *type,
    const anl_sexpr *value, const anl_sexpr *name, bool is_impl,
    const anl_sexpr *trait_name, const char *target_text) {
  unsigned bits = 0;
  bool is_signed = false;
  if (!core_int_scalar_type_info(type, &bits, &is_signed)) {
    return core_fail_at_code(
        p, type, ANL_DIAG_TYPE_INVALID, "TYPE",
        "associated constant type must be an integer scalar type");
  }
  const anl_sexpr *lit = NULL;
  if (is_atom(value)) {
    lit = value;
  } else if (is_form(value, "const") && value->as.list.len == 3u &&
             is_atom(value->as.list.items[1]) &&
             is_atom(value->as.list.items[2]) &&
             atoms_equal(value->as.list.items[1], type)) {
    lit = value->as.list.items[2];
  }
  if (lit == NULL || !core_parse_int_literal_for_type(lit, bits, is_signed)) {
    if (is_impl && trait_name != NULL) {
      return core_fail_fmt(
          p, at, ANL_DIAG_TYPE_INVALID, "TYPE",
          "impl %.*s %s associated const %.*s value type mismatch",
          (int)trait_name->as.atom.len, trait_name->as.atom.data, target_text,
          (int)name->as.atom.len, name->as.atom.data);
    }
    return core_fail_fmt(p, at, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "associated const %.*s value type mismatch",
                         (int)name->as.atom.len, name->as.atom.data);
  }
  return true;
}

static bool core_assoc_contains(const anl_core_parser *p,
                                const anl_sexpr *atom) {
  return core_assoc_index(p, atom) >= 0;
}

static bool validate_blocks_field(anl_core_parser *p, const anl_sexpr *form);

static bool core_expr_uses_trait_as_dyn(const anl_sexpr *e,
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
    if (core_expr_uses_trait_as_dyn(e->as.list.items[i], trait_name)) {
      return true;
    }
  }
  return false;
}

static bool core_trait_used_as_dyn(anl_core_parser *p,
                                   const anl_sexpr *trait_name) {
  return p != NULL && p->root != NULL &&
         core_expr_uses_trait_as_dyn(p->root, trait_name);
}

static bool core_trait_has_type_params(const anl_sexpr *decl) {
  if (!is_list(decl)) return false;
  for (size_t i = 2; i < decl->as.list.len; ++i) {
    if (is_form(decl->as.list.items[i], "type-params")) return true;
  }
  return false;
}

static bool validate_trait_method_core(anl_core_parser *p,
                                       const anl_sexpr *fn) {
  if (!is_form(fn, "fn") || fn->as.list.len < 5u ||
      !is_ident_atom(fn->as.list.items[1])) {
    return core_fail_at_code(p, fn, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "trait method must be (fn NAME (params ...) (ret T) (effects ...))");
  }
  const anl_sexpr *name = fn->as.list.items[1];
  size_t pos = 2;
  if (p->cur_trait_name != NULL &&
      core_trait_used_as_dyn(p, p->cur_trait_name)) {
    for (size_t i = 2; i < fn->as.list.len; ++i) {
      if (is_form(fn->as.list.items[i], "type-params")) return true;
    }
  }
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *part = fn->as.list.items[i];
    if (is_form(part, "type-params")) {
      return core_fail_at_code(p, part, ANL_DIAG_UNSUPPORTED, "TYPE",
                               "generic trait methods are not supported in this version");
    }
    if (is_form(part, "bounds") || is_form(part, "where")) {
      return core_fail_at_code(p, part, ANL_DIAG_UNSUPPORTED, "TYPE",
                               "trait method bounds are not supported in this version");
    }
    if (core_trait_super_clause_item(part)) {
      return core_fail_at_code(p, part, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "supertrait clause is only allowed in trait declarations");
    }
    if (is_form(part, "export")) {
      return core_fail_fmt(p, part, ANL_DIAG_TYPE_INVALID, "TYPE",
                           "trait method %.*s cannot be exported with (export c)",
                           (int)name->as.atom.len, name->as.atom.data);
    }
  }
  const anl_sexpr *saved_tp = p->cur_type_params;
  const bool saved_self = p->allow_self_type;
  p->cur_type_params = NULL;
  p->allow_self_type = true;
  bool ok = false;
  const anl_sexpr *regions_form = NULL;
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "regions")) {
    if (!validate_regions_field(p, fn->as.list.items[pos])) {
      goto done;
    }
    regions_form = fn->as.list.items[pos];
    pos += 1u;
  }
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "outlives")) {
    if (!validate_outlives_field(p, fn->as.list.items[pos])) {
      goto done;
    }
    pos += 1u;
  }
  if (pos >= fn->as.list.len || !is_form(fn->as.list.items[pos], "params")) {
    core_fail_at_code(p, fn, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "expected (params ...) in trait method signature");
    goto done;
  }
  const anl_sexpr *params_form = fn->as.list.items[pos];
  if (!validate_binding_items(p, params_form, regions_form, NULL, false)) {
    goto done;
  }
  pos += 1u;
  if (pos >= fn->as.list.len || !is_form(fn->as.list.items[pos], "ret") ||
      fn->as.list.items[pos]->as.list.len != 2u) {
    core_fail_at_code(p, fn, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "expected (ret TYPE) in trait method signature");
    goto done;
  }
  const anl_sexpr *ret_form = fn->as.list.items[pos];
  if (!validate_type(p, ret_form->as.list.items[1])) {
    goto done;
  }
  pos += 1u;
  if (pos >= fn->as.list.len ||
      !validate_effects_field(p, fn->as.list.items[pos])) {
    if (!p->failed) {
      core_fail_at_code(p, fn, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "expected (effects ...) in trait method signature");
    }
    goto done;
  }
  pos += 1u;
  bool is_unsafe = false;
  if (pos < fn->as.list.len && is_form(fn->as.list.items[pos], "safety")) {
    if (!validate_safety_field(p, fn->as.list.items[pos])) {
      goto done;
    }
    is_unsafe = atom_is(fn->as.list.items[pos]->as.list.items[1], "unsafe");
    pos += 1u;
  }
  /* Optional default method body: (locals ...) (blocks ...). */
  if (pos < fn->as.list.len &&
      is_form(fn->as.list.items[pos], "locals")) {
    if (!validate_binding_items(p, fn->as.list.items[pos], regions_form,
                                params_form, true)) {
      goto done;
    }
    pos += 1u;
  }
  if (pos < fn->as.list.len) {
    if (!is_form(fn->as.list.items[pos], "blocks")) {
      core_fail_at_code(
          p, fn->as.list.items[pos], ANL_DIAG_TYPE_INVALID, "TYPE",
          "trait method body must be (locals ...) (blocks ...)");
      goto done;
    }
    if (!validate_blocks_field(p, fn->as.list.items[pos])) {
      goto done;
    }
    pos += 1u;
  }
  if (pos != fn->as.list.len) {
    core_fail_at_code(p, fn->as.list.items[pos], ANL_DIAG_TYPE_INVALID,
                      "TYPE", "unexpected field after trait method blocks");
    goto done;
  }
  if (!is_unsafe) {
    for (size_t i = 1; i < params_form->as.list.len; ++i) {
      const anl_sexpr *ptype = params_form->as.list.items[i]->as.list.items[1];
      if (type_form_contains_rawptr_core(ptype)) {
        core_fail_at_code(p, ptype, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "raw pointer types are not allowed in a safe function signature");
        goto done;
      }
    }
    if (type_form_contains_rawptr_core(ret_form->as.list.items[1])) {
      core_fail_at_code(p, ret_form->as.list.items[1], ANL_DIAG_TYPE_INVALID,
                        "TYPE",
                        "raw pointer types are not allowed in a safe function signature");
      goto done;
    }
  }
  ok = true;
done:
  p->cur_type_params = saved_tp;
  p->allow_self_type = saved_self;
  return ok;
}


static bool validate_core_assoc_type_params_decl(anl_core_parser *p,
                                                 const anl_sexpr *item) {
  const anl_sexpr *form = item->as.list.items[3];
  if (!is_form(form, "type-params") || form->as.list.len != 2u ||
      !is_list(form->as.list.items[1])) {
    return core_fail_at_code(p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "associated type type-params must be "
                             "(type-params (T ...))");
  }
  const anl_sexpr *inner = form->as.list.items[1];
  if (inner->as.list.len == 0u) {
    return core_fail_at_code(p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "associated type type-params must not be empty");
  }
  for (size_t i = 0; i < inner->as.list.len; ++i) {
    const anl_sexpr *param = inner->as.list.items[i];
    if (!is_atom(param)) {
      return core_fail_at_code(p, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "associated type type-params must be "
                               "(type-params (T ...))");
    }
    if (atom_is(param, "Self")) {
      return core_fail_at_code(
          p, param, ANL_DIAG_TYPE_INVALID, "TYPE",
          "associated type type parameter cannot be named Self");
    }
    if (!is_type_param_name_atom_core(param)) {
      return core_fail_at_code(p, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "invalid associated type type parameter name");
    }
    if (is_primitive_type_atom(param)) {
      return core_fail_fmt(
          p, param, ANL_DIAG_TYPE_INVALID, "TYPE",
          "associated type type parameter %.*s collides with a primitive type",
          (int)param->as.atom.len, param->as.atom.data);
    }
    if (name_has_reserved_prefix_core(param)) {
      return core_fail_fmt(p, param, ANL_DIAG_DUPLICATE_NAME, "NAME",
                           "name %.*s uses reserved prefix %s",
                           (int)param->as.atom.len, param->as.atom.data,
                           reserved_prefix_name_core(param));
    }
    for (size_t j = 0; j < i; ++j) {
      if (atoms_equal(param, inner->as.list.items[j])) {
        return core_fail_fmt(p, param, ANL_DIAG_DUPLICATE_NAME, "NAME",
                             "duplicate associated type type parameter %.*s",
                             (int)param->as.atom.len, param->as.atom.data);
      }
    }
  }
  return true;
}

static bool validate_core_assoc_binding_gat_params(
    anl_core_parser *p, const anl_sexpr *item, const anl_sexpr *aname,
    size_t trait_arity, const anl_sexpr **out_inner) {
  const anl_sexpr *form = item->as.list.items[3];
  if (!is_form(form, "type-params") || form->as.list.len != 2u ||
      !is_list(form->as.list.items[1])) {
    return core_fail_at_code(p, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "impl associated type binding must be (assoc "
                             "type NAME (type-params (T ...)) TYPE)");
  }
  const anl_sexpr *inner = form->as.list.items[1];
  for (size_t i = 0; i < inner->as.list.len; ++i) {
    const anl_sexpr *param = inner->as.list.items[i];
    if (!is_atom(param)) {
      return core_fail_at_code(p, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "impl associated type binding must be (assoc "
                               "type NAME (type-params (T ...)) TYPE)");
    }
    if (atom_is(param, "Self")) {
      return core_fail_at_code(
          p, param, ANL_DIAG_TYPE_INVALID, "TYPE",
          "associated type type parameter cannot be named Self");
    }
    if (!is_type_param_name_atom_core(param)) {
      return core_fail_at_code(p, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "invalid associated type type parameter name");
    }
    if (is_primitive_type_atom(param)) {
      return core_fail_fmt(
          p, param, ANL_DIAG_TYPE_INVALID, "TYPE",
          "associated type type parameter %.*s collides with a primitive type",
          (int)param->as.atom.len, param->as.atom.data);
    }
    if (name_has_reserved_prefix_core(param)) {
      return core_fail_fmt(p, param, ANL_DIAG_DUPLICATE_NAME, "NAME",
                           "name %.*s uses reserved prefix %s",
                           (int)param->as.atom.len, param->as.atom.data,
                           reserved_prefix_name_core(param));
    }
    for (size_t j = 0; j < i; ++j) {
      if (atoms_equal(param, inner->as.list.items[j])) {
        return core_fail_fmt(p, param, ANL_DIAG_DUPLICATE_NAME, "NAME",
                             "duplicate associated type type parameter %.*s",
                             (int)param->as.atom.len, param->as.atom.data);
      }
    }
    if (type_params_contains_core(p->cur_type_params, param)) {
      return core_fail_fmt(
          p, param, ANL_DIAG_TYPE_INVALID, "TYPE",
          "impl associated type binding type parameter %.*s shadows impl "
          "type parameter",
          (int)param->as.atom.len, param->as.atom.data);
    }
  }
  if (inner->as.list.len != trait_arity) {
    return core_fail_fmt(
        p, item, ANL_DIAG_TYPE_INVALID, "TYPE",
        "impl associated type binding for %.*s must declare %zu type "
        "parameter%s",
        (int)aname->as.atom.len, aname->as.atom.data, trait_arity,
        trait_arity == 1u ? "" : "s");
  }
  *out_inner = inner;
  return true;
}

static bool validate_trait_decl(anl_core_parser *p, const anl_sexpr *decl) {
  if (!is_form(decl, "trait") || decl->as.list.len < 3u ||
      !is_type_name_atom_core(decl->as.list.items[1])) {
    return core_fail_at_code(p, decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "trait must be (trait NAME (fn METHOD ...) ...)");
  }
  const anl_sexpr *name = decl->as.list.items[1];
  if (name_has_reserved_prefix_core(name)) {
    return core_fail_fmt(p, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                         "name %.*s uses reserved prefix %s",
                         (int)name->as.atom.len, name->as.atom.data,
                         reserved_prefix_name_core(name));
  }
  for (size_t i = 0; i < p->trait_decl_count; ++i) {
    const anl_sexpr *other = p->trait_decls[i];
    if (is_list(other) && other->as.list.len >= 3u &&
        atoms_equal(other->as.list.items[1], name)) {
      return core_fail_fmt(p, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                           "duplicate trait %.*s",
                           (int)name->as.atom.len, name->as.atom.data);
    }
  }
  if (p->trait_decl_count >= 1024u) {
    return core_fail(p, decl, "too many trait declarations");
  }
  if (core_trait_has_type_params(decl) &&
      core_trait_used_as_dyn(p, name)) {
    p->trait_decls[p->trait_decl_count++] = decl;
    return true;
  }
  const anl_sexpr *assoc_names[64];
  size_t assoc_arities_local[64];
  size_t assoc_count = 0;
  const anl_sexpr *super_names[64];
  size_t super_count = 0;
  const anl_sexpr *assoc_const_names[64];
  size_t assoc_const_count = 0;
  for (size_t i = 2; i < decl->as.list.len; ++i) {
    const anl_sexpr *item = decl->as.list.items[i];
    if (is_form(item, "type-params")) {
      return core_fail_at_code(p, item, ANL_DIAG_UNSUPPORTED, "TYPE",
                               "generic traits are not supported in this version");
    }
    if (is_form(item, "super")) {
      return core_fail_at_code(p, item, ANL_DIAG_UNSUPPORTED, "TYPE",
                               "supertraits are not supported in this version");
    }
    if (core_trait_super_clause_item(item)) {
      if (item->as.list.len < 2u) {
        return core_fail_at_code(p, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "supertrait clause must list trait names");
      }
      for (size_t j = 1; j < item->as.list.len; ++j) {
        const anl_sexpr *sup = item->as.list.items[j];
        if (!is_atom(sup) || !is_type_name_atom_core(sup)) {
          return core_fail_at_code(p, sup, ANL_DIAG_TYPE_INVALID, "TYPE",
                                   "supertrait clause must list trait names");
        }
        if (name_has_reserved_prefix_core(sup)) {
          return core_fail_fmt(p, sup, ANL_DIAG_DUPLICATE_NAME, "NAME",
                               "name %.*s uses reserved prefix %s",
                               (int)sup->as.atom.len, sup->as.atom.data,
                               reserved_prefix_name_core(sup));
        }
        for (size_t k = 0; k < super_count; ++k) {
          if (atoms_equal(super_names[k], sup)) {
            return core_fail_fmt(p, sup, ANL_DIAG_DUPLICATE_NAME, "NAME",
                                 "duplicate supertrait %.*s",
                                 (int)sup->as.atom.len, sup->as.atom.data);
          }
        }
        if (super_count >= 64u) {
          return core_fail(p, item, "too many supertraits");
        }
        super_names[super_count++] = sup;
      }
      continue;
    }
    if (is_form(item, "assoc")) {
      if (item->as.list.len < 2u || !is_atom(item->as.list.items[1])) {
        return core_fail_at_code(p, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "trait associated item must be (assoc type NAME)");
      }
      if (atom_is(item->as.list.items[1], "const")) {
        if (item->as.list.len != 5u || !is_atom(item->as.list.items[2])) {
          return core_fail_at_code(
              p, item, ANL_DIAG_TYPE_INVALID, "TYPE",
              "associated const declaration must be (assoc const NAME TYPE VALUE)");
        }
        const anl_sexpr *cname = item->as.list.items[2];
        if (!is_type_name_atom_core(cname)) {
          return core_fail_at_code(p, cname, ANL_DIAG_TYPE_INVALID, "TYPE",
                                   "invalid associated const name");
        }
        if (is_primitive_type_atom(cname)) {
          return core_fail_fmt(
              p, cname, ANL_DIAG_TYPE_INVALID, "TYPE",
              "associated const name %.*s collides with a primitive type",
              (int)cname->as.atom.len, cname->as.atom.data);
        }
        if (name_has_reserved_prefix_core(cname)) {
          return core_fail_fmt(p, cname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                               "name %.*s uses reserved prefix %s",
                               (int)cname->as.atom.len, cname->as.atom.data,
                               reserved_prefix_name_core(cname));
        }
        for (size_t j = 0; j < assoc_const_count; ++j) {
          if (atoms_equal(assoc_const_names[j], cname)) {
            return core_fail_fmt(p, cname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                                 "duplicate associated const %.*s",
                                 (int)cname->as.atom.len, cname->as.atom.data);
          }
        }
        for (size_t j = 0; j < assoc_count; ++j) {
          if (atoms_equal(assoc_names[j], cname)) {
            return core_fail_fmt(p, cname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                                 "duplicate associated const %.*s",
                                 (int)cname->as.atom.len, cname->as.atom.data);
          }
        }
        if (assoc_const_count >= 64u) {
          return core_fail(p, item, "too many associated const declarations");
        }
        unsigned cbits = 0;
        bool csigned = false;
        if (!core_validate_assoc_const_type(p, item->as.list.items[3],
                                            &cbits, &csigned)) {
          return false;
        }
        if (!core_validate_assoc_const_value(
                p, item, item->as.list.items[3], item->as.list.items[4],
                cname, false, NULL, NULL)) {
          return false;
        }
        assoc_const_names[assoc_const_count++] = cname;
        continue;
      }
      if (!atom_is(item->as.list.items[1], "type")) {
        return core_fail_at_code(p, item, ANL_DIAG_UNSUPPORTED, "TYPE",
                                 "trait associated items are not supported in this version");
      }
      if (item->as.list.len > 4u || item->as.list.len < 3u ||
          !is_atom(item->as.list.items[2])) {
        return core_fail_at_code(
            p, item, ANL_DIAG_TYPE_INVALID, "TYPE",
            "associated type declaration must be (assoc type NAME) or "
            "(assoc type NAME (type-params (T ...)))");
      }
      const anl_sexpr *aname = item->as.list.items[2];
      if (!is_type_name_atom_core(aname)) {
        return core_fail_at_code(p, aname, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "invalid associated type name");
      }
      if (is_primitive_type_atom(aname)) {
        return core_fail_fmt(p, aname, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "associated type name %.*s collides with a primitive type",
                             (int)aname->as.atom.len, aname->as.atom.data);
      }
      if (name_has_reserved_prefix_core(aname)) {
        return core_fail_fmt(p, aname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                             "name %.*s uses reserved prefix %s",
                             (int)aname->as.atom.len, aname->as.atom.data,
                             reserved_prefix_name_core(aname));
      }
      for (size_t j = 0; j < assoc_count; ++j) {
        if (atoms_equal(assoc_names[j], aname)) {
          return core_fail_fmt(p, aname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                               "duplicate associated type %.*s",
                               (int)aname->as.atom.len, aname->as.atom.data);
        }
      }
      for (size_t j = 0; j < assoc_const_count; ++j) {
        if (atoms_equal(assoc_const_names[j], aname)) {
          return core_fail_fmt(p, aname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                               "duplicate associated type %.*s",
                               (int)aname->as.atom.len, aname->as.atom.data);
        }
      }
      size_t assoc_arity = 0u;
      if (item->as.list.len == 4u) {
        if (!validate_core_assoc_type_params_decl(p, item)) return false;
        assoc_arity = trait_assoc_arity_core(item);
      }
      if (assoc_count >= 64u) {
        return core_fail(p, item, "too many associated type declarations");
      }
      assoc_names[assoc_count] = aname;
      assoc_arities_local[assoc_count] = assoc_arity;
      assoc_count++;
      continue;
    }
    if (!is_form(item, "fn")) {
      return core_fail_at_code(p, item, ANL_DIAG_UNSUPPORTED, "TYPE",
                               "trait associated items are not supported in this version");
    }
  }
  const anl_sexpr *saved_assoc[64];
  size_t saved_arities[64];
  size_t saved_count = p->assoc_count;
  if (saved_count > 64u) saved_count = 64u;
  for (size_t k = 0; k < saved_count; ++k) {
    saved_assoc[k] = p->assoc_names[k];
    saved_arities[k] = p->assoc_arities[k];
  }
  const anl_sexpr *saved_trait_name = p->cur_trait_name;
  p->assoc_count = assoc_count;
  for (size_t k = 0; k < assoc_count; ++k) {
    p->assoc_names[k] = assoc_names[k];
    p->assoc_arities[k] = assoc_arities_local[k];
  }
  p->cur_trait_name = name;
  p->trait_decls[p->trait_decl_count++] = decl;
  bool ok = true;
  for (size_t i = 2; i < decl->as.list.len && ok; ++i) {
    const anl_sexpr *method = decl->as.list.items[i];
    if (!is_form(method, "fn")) continue;
    const anl_sexpr *mname = method->as.list.len >= 2u
                                 ? method->as.list.items[1]
                                 : NULL;
    for (size_t j = 2; j < i; ++j) {
      const anl_sexpr *prev = decl->as.list.items[j];
      if (is_form(prev, "fn") && prev->as.list.len >= 2u &&
          atoms_equal(prev->as.list.items[1], mname)) {
        ok = core_fail_fmt(p, mname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                           "duplicate trait method %.*s",
                           (int)mname->as.atom.len, mname->as.atom.data);
        break;
      }
    }
    if (!ok) break;
    ok = validate_trait_method_core(p, method);
  }
  p->assoc_count = saved_count;
  for (size_t k = 0; k < saved_count; ++k) {
    p->assoc_names[k] = saved_assoc[k];
    p->assoc_arities[k] = saved_arities[k];
  }
  p->cur_trait_name = saved_trait_name;
  return ok;
}

static bool validate_trait_supertraits(anl_core_parser *p) {
  for (size_t i = 0; i < p->trait_decl_count; ++i) {
    const anl_sexpr *decl = p->trait_decls[i];
    if (!is_list(decl) || decl->as.list.len < 3u ||
        !is_atom(decl->as.list.items[1])) {
      continue;
    }
    const anl_sexpr *name = decl->as.list.items[1];
    const anl_sexpr *supers[64];
    size_t super_count = 0;
    for (size_t j = 2; j < decl->as.list.len; ++j) {
      const anl_sexpr *item = decl->as.list.items[j];
      if (!core_trait_super_clause_item(item)) continue;
      for (size_t k = 1; k < item->as.list.len; ++k) {
        const anl_sexpr *sup = item->as.list.items[k];
        if (!is_atom(sup)) continue;
        if (core_find_trait_decl(p, sup) == NULL) {
          return core_fail_fmt(p, sup, ANL_DIAG_UNKNOWN_NAME, "NAME",
                               "unknown trait %.*s",
                               (int)sup->as.atom.len, sup->as.atom.data);
        }
        if (super_count < 64u) supers[super_count++] = sup;
      }
    }
    for (size_t k = 0; k < super_count; ++k) {
      const anl_sexpr *visited[256];
      size_t visited_count = 0;
      if (core_trait_supertrait_reaches(p, supers[k], name, visited,
                                        &visited_count)) {
        return core_fail_fmt(p, decl, ANL_DIAG_E_TRAIT_BOUND, "TYPE",
                             "cyclic supertrait relationship involving trait %.*s",
                             (int)name->as.atom.len, name->as.atom.data);
      }
    }
  }
  return true;
}

static bool core_impl_target_allowed_named(anl_core_parser *p,
                                          const anl_sexpr *t,
                                          const char *invalid_message) {
  if (is_atom(t)) {
    if (is_128bit_int_type_atom(t)) {
      return core_fail_at_code(p, t, ANL_DIAG_UNSUPPORTED, "TYPE",
                               "128-bit integer types (i128/u128) are not supported");
    }
    if (is_primitive_type_atom(t)) return true;
    if (type_params_contains_core(p->cur_type_params, t)) return true;
    if (type_params_contains_core(p->cur_gat_type_params, t)) return true;
    if (atom_is(t, "Self") || !is_type_name_atom_core(t)) {
      return core_fail_at_code(p, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                               invalid_message);
    }
    const anl_sexpr *decl = core_find_type_decl(p, t);
    if (decl == NULL) {
      size_t arity = 0;
      if (t->as.atom.len > 0u && t->as.atom.data[0] >= 'A' &&
          t->as.atom.data[0] <= 'Z') {
        return core_fail_fmt(p, t, ANL_DIAG_UNKNOWN_NAME, "NAME",
                             "unknown type %.*s",
                             (int)t->as.atom.len, t->as.atom.data);
      }
      (void)arity;
      return core_fail_at_code(p, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                               invalid_message);
    }
    const size_t arity = core_type_decl_arity(decl);
    if (arity > 0u) {
      return core_fail_fmt(p, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                           "type %.*s expects %zu type argument%s, got 0",
                           (int)t->as.atom.len, t->as.atom.data, arity,
                           arity == 1u ? "" : "s");
    }
    return true;
  }
  if (!is_list(t) || t->as.list.len < 2u || !is_atom(t->as.list.items[0])) {
    return core_fail_at_code(p, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                             invalid_message);
  }
  const anl_sexpr *head = t->as.list.items[0];
  if (type_params_contains_core(p->cur_type_params, head) ||
      type_params_contains_core(p->cur_gat_type_params, head)) {
    return core_fail_fmt(p, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "type parameter %.*s cannot be applied to type arguments",
                         (int)head->as.atom.len, head->as.atom.data);
  }
  if (is_builtin_type_form_atom_core(head) || atom_is(head, "inst") ||
      atom_is(head, "Self") || atom_is(head, "ffi")) {
    return core_fail_at_code(p, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                             invalid_message);
  }
  const anl_sexpr *decl = core_find_type_decl(p, head);
  if (decl == NULL) {
    return core_fail_fmt(p, head, ANL_DIAG_UNKNOWN_NAME, "NAME",
                         "unknown type %.*s", (int)head->as.atom.len,
                         head->as.atom.data);
  }
  const size_t arity = core_type_decl_arity(decl);
  if (arity == 0u) {
    return core_fail_fmt(p, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                         "type %.*s is not generic",
                         (int)head->as.atom.len, head->as.atom.data);
  }
  if (t->as.list.len - 1u != arity) {
    return core_fail_fmt(p, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                         "type %.*s expects %zu type argument%s, got %zu",
                         (int)head->as.atom.len, head->as.atom.data, arity,
                         arity == 1u ? "" : "s", t->as.list.len - 1u);
  }
  for (size_t i = 1; i < t->as.list.len; ++i) {
    if (!core_impl_target_allowed_named(p, t->as.list.items[i], invalid_message)) {
      return false;
    }
  }
  return true;
}

static bool core_impl_target_allowed(anl_core_parser *p,
                                     const anl_sexpr *t) {
  return core_impl_target_allowed_named(
      p, t, "impl target type must be a concrete non-region type");
}

static bool core_assoc_binding_type_allowed(anl_core_parser *p,
                                            const anl_sexpr *t) {
  if (is_list(t) && t->as.list.len == 2u && is_atom(t->as.list.items[0]) &&
      atom_is(t->as.list.items[0], "result")) {
    return core_assoc_binding_type_allowed(p, t->as.list.items[1]);
  }
  if (is_list(t) && t->as.list.len == 3u && is_atom(t->as.list.items[0]) &&
      atom_is(t->as.list.items[0], "array")) {
    size_t length = 0;
    if (!parse_positive_size_atom(t->as.list.items[2], &length)) {
      return core_fail(p, t->as.list.items[2],
                       "array length must be a positive integer");
    }
    return core_assoc_binding_type_allowed(p, t->as.list.items[1]);
  }
  if (is_list(t) && t->as.list.len >= 4u && is_atom(t->as.list.items[0]) &&
      atom_is(t->as.list.items[0], "assoc-type")) {
    if (!is_atom(t->as.list.items[1]) || !is_atom(t->as.list.items[2])) {
      return core_fail_at_code(p, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "assoc-type must be (assoc-type TRAIT ITEM TYPE)");
    }
    const anl_sexpr *ptrait = core_find_trait_decl(p, t->as.list.items[1]);
    if (ptrait == NULL) {
      return core_fail_fmt(p, t->as.list.items[1], ANL_DIAG_UNKNOWN_NAME,
                           "NAME", "unknown trait %.*s",
                           (int)t->as.list.items[1]->as.atom.len,
                           t->as.list.items[1]->as.atom.data);
    }
    const anl_sexpr *adecl =
        trait_find_assoc_decl_core(ptrait, t->as.list.items[2]);
    if (adecl == NULL) {
      return core_fail_fmt(p, t->as.list.items[2], ANL_DIAG_UNKNOWN_NAME,
                           "NAME", "unknown associated type %.*s.%.*s",
                           (int)t->as.list.items[1]->as.atom.len,
                           t->as.list.items[1]->as.atom.data,
                           (int)t->as.list.items[2]->as.atom.len,
                           t->as.list.items[2]->as.atom.data);
    }
    const size_t arity = trait_assoc_arity_core(adecl);
    const size_t got = t->as.list.len - 4u;
    if (arity == 0u) {
      if (t->as.list.len != 4u) {
        return core_fail_at_code(p, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "assoc-type must be (assoc-type TRAIT ITEM TYPE)");
      }
    } else if (got != arity) {
      return core_fail_fmt(
          p, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
          "associated type %.*s.%.*s expects %zu type argument%s, got %zu",
          (int)t->as.list.items[1]->as.atom.len,
          t->as.list.items[1]->as.atom.data,
          (int)t->as.list.items[2]->as.atom.len,
          t->as.list.items[2]->as.atom.data, arity,
          arity == 1u ? "" : "s", got);
    }
    for (size_t i = 3u; i < t->as.list.len; ++i) {
      if (!core_assoc_binding_type_allowed(p, t->as.list.items[i])) {
        return false;
      }
    }
    return true;
  }
  return core_impl_target_allowed_named(
      p, t,
      "impl associated type binding must be a concrete non-region type");
}

static bool validate_function(anl_core_parser *p, const anl_sexpr *fn,
                              bool is_import);

static bool trait_method_has_body_core(const anl_sexpr *method) {
  if (!is_form(method, "fn")) return false;
  for (size_t i = 2; i < method->as.list.len; ++i) {
    if (is_form(method->as.list.items[i], "blocks")) return true;
  }
  return false;
}

static bool validate_bounds_clause_vector(anl_core_parser *p,
                                          const anl_sexpr *form);

static bool validate_impl_block_inner(anl_core_parser *p,
                                      const anl_sexpr *decl) {
  if (!is_form(decl, "impl") || decl->as.list.len < 3u) {
    return core_fail_at_code(p, decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "impl must be (impl TRAIT TYPE (fn METHOD ...) ...)");
  }
  const anl_sexpr **items = (const anl_sexpr **)decl->as.list.items;
  const size_t len = decl->as.list.len;
  size_t pos = 1;
  const anl_sexpr *type_params_form = NULL;
  const anl_sexpr *params_inner = NULL;
  if (pos < len && is_form(items[pos], "type-params")) {
    type_params_form = items[pos];
    params_inner = validate_core_type_params_form(p, type_params_form);
    if (params_inner == NULL) return false;
    pos += 1u;
  }
  p->cur_type_params = params_inner;
  const anl_sexpr *bounds_form = NULL;
  if (pos < len && (is_form(items[pos], "bounds") ||
                    is_form(items[pos], "where"))) {
    bounds_form = items[pos];
    if (!validate_bounds_clause_vector(p, bounds_form)) return false;
    pos += 1u;
  }
  if (pos < len && (is_form(items[pos], "bounds") ||
                    is_form(items[pos], "where"))) {
    return core_fail_at_code(p, items[pos], ANL_DIAG_TYPE_INVALID, "TYPE",
                             "impl cannot declare both bounds and where or duplicate clauses");
  }
  if (bounds_form != NULL && type_params_form == NULL) {
    return core_fail_at_code(p, bounds_form, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "impl bounds require type-params");
  }
  if (pos + 2u > len || !is_type_name_atom_core(items[pos])) {
    return core_fail_at_code(p, decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "impl must be (impl TRAIT TYPE (fn METHOD ...) ...)");
  }
  const anl_sexpr *trait_name = items[pos];
  const anl_sexpr *target = items[pos + 1u];
  const size_t method_start = pos + 2u;
  const anl_sexpr *trait = core_find_trait_decl(p, trait_name);
  if (trait == NULL) {
    return core_fail_fmt(p, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                         "unknown trait %.*s",
                         (int)trait_name->as.atom.len,
                         trait_name->as.atom.data);
  }
  if (!core_impl_target_allowed(p, target)) {
    return false;
  }
  if (params_inner != NULL) {
    for (size_t i = 0; i < params_inner->as.list.len; ++i) {
      const anl_sexpr *param = params_inner->as.list.items[i];
      if (!type_expr_mentions_param_named_core(target, param)) {
        return core_fail_fmt(p, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "impl type parameter %.*s is not used in target type",
                             (int)param->as.atom.len, param->as.atom.data);
      }
    }
  }
  const char *target_text = core_type_text(p, target);
  if (p->failed) return false;
  const anl_sexpr *bound_assoc[64];
  size_t bound_assoc_count = 0;
  const anl_sexpr *bound_assoc_const[64];
  size_t bound_assoc_const_count = 0;
  for (size_t i = method_start; i < len; ++i) {
    const anl_sexpr *item = items[i];
    if (!is_form(item, "assoc")) continue;
    if (item->as.list.len < 2u || !is_atom(item->as.list.items[1])) {
      return core_fail_at_code(p, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "impl associated item must be (assoc type NAME TYPE)");
    }
    if (atom_is(item->as.list.items[1], "const")) {
      if (item->as.list.len != 4u || !is_atom(item->as.list.items[2])) {
        return core_fail_at_code(
            p, item, ANL_DIAG_TYPE_INVALID, "TYPE",
            "impl associated const binding must be (assoc const NAME VALUE)");
      }
      const anl_sexpr *cname = item->as.list.items[2];
      if (!is_type_name_atom_core(cname)) {
        return core_fail_at_code(p, cname, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "invalid associated const name");
      }
      for (size_t j = 0; j < bound_assoc_const_count; ++j) {
        if (atoms_equal(bound_assoc_const[j], cname)) {
          return core_fail_fmt(
              p, cname, ANL_DIAG_E_IMPL_CONFLICT, "TYPE",
              "conflicting associated const %.*s in impl %.*s %s",
              (int)cname->as.atom.len, cname->as.atom.data,
              (int)trait_name->as.atom.len, trait_name->as.atom.data,
              target_text);
        }
      }
      const anl_sexpr *cdecl =
          trait_find_assoc_const_decl_core(trait, cname);
      if (cdecl == NULL) {
        return core_fail_fmt(
            p, cname, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
            "impl %.*s %s has extra associated const %.*s",
            (int)trait_name->as.atom.len, trait_name->as.atom.data,
            target_text, (int)cname->as.atom.len, cname->as.atom.data);
      }
      if (!core_validate_assoc_const_value(
              p, item, cdecl->as.list.items[3], item->as.list.items[3],
              cname, true, trait_name, target_text)) {
        return false;
      }
      if (bound_assoc_const_count >= 64u) {
        return core_fail(p, item, "too many associated const bindings");
      }
      bound_assoc_const[bound_assoc_const_count++] = cname;
      continue;
    }
    if (!atom_is(item->as.list.items[1], "type") ||
        item->as.list.len < 4u || item->as.list.len > 5u ||
        !is_atom(item->as.list.items[2])) {
      return core_fail_at_code(p, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "impl associated type binding must be (assoc type NAME TYPE)");
    }
    const anl_sexpr *aname = item->as.list.items[2];
    if (!is_type_name_atom_core(aname)) {
      return core_fail_at_code(p, aname, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "invalid associated type name");
    }
    for (size_t j = 0; j < bound_assoc_count; ++j) {
      if (atoms_equal(bound_assoc[j], aname)) {
        return core_fail_fmt(p, aname, ANL_DIAG_E_IMPL_CONFLICT, "TYPE",
                             "conflicting associated type %.*s in impl %.*s %s",
                             (int)aname->as.atom.len, aname->as.atom.data,
                             (int)trait_name->as.atom.len,
                             trait_name->as.atom.data, target_text);
      }
    }
    const anl_sexpr *trait_assoc = trait_find_assoc_decl_core(trait, aname);
    if (trait_assoc == NULL) {
      return core_fail_fmt(p, aname, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                           "impl %.*s %s has extra associated type %.*s",
                           (int)trait_name->as.atom.len,
                           trait_name->as.atom.data, target_text,
                           (int)aname->as.atom.len, aname->as.atom.data);
    }
    const size_t trait_arity = trait_assoc_arity_core(trait_assoc);
    if (trait_arity == 0u) {
      if (item->as.list.len != 4u) {
        return core_fail_at_code(p, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "impl associated type binding must be (assoc type NAME TYPE)");
      }
      if (!core_assoc_binding_type_allowed(p, item->as.list.items[3])) {
        return false;
      }
    } else {
      if (item->as.list.len != 5u ||
          !is_form(item->as.list.items[3], "type-params")) {
        return core_fail_at_code(
            p, item, ANL_DIAG_TYPE_INVALID, "TYPE",
            "impl associated type binding must be (assoc type NAME "
            "(type-params (T ...)) TYPE)");
      }
      const anl_sexpr *gat_inner = NULL;
      if (!validate_core_assoc_binding_gat_params(p, item, aname,
                                                  trait_arity,
                                                  &gat_inner)) {
        return false;
      }
      const anl_sexpr *saved_gat = p->cur_gat_type_params;
      p->cur_gat_type_params = gat_inner;
      bool binding_ok =
          core_assoc_binding_type_allowed(p, item->as.list.items[4]);
      p->cur_gat_type_params = saved_gat;
      if (!binding_ok) return false;
    }
    if (bound_assoc_count >= 64u) {
      return core_fail(p, item, "too many associated type bindings");
    }
    bound_assoc[bound_assoc_count++] = aname;
  }
  /* Validate method declarations and exact method-name set. */
  for (size_t i = method_start; i < len; ++i) {
    const anl_sexpr *method = items[i];
    if (is_form(method, "assoc")) continue;
    if (core_trait_super_clause_item(method)) {
      return core_fail_at_code(p, method, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "supertrait clause is only allowed in trait declarations");
    }
    if (!is_form(method, "fn") || method->as.list.len < 2u ||
        !is_ident_atom(method->as.list.items[1])) {
      return core_fail_at_code(p, method, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "impl method must be (fn NAME ...)");
    }
    const anl_sexpr *mname = method->as.list.items[1];
    for (size_t j = method_start; j < i; ++j) {
      const anl_sexpr *prev = items[j];
      if (is_form(prev, "fn") && prev->as.list.len >= 2u &&
          atoms_equal(prev->as.list.items[1], mname)) {
        return core_fail_fmt(p, mname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                             "duplicate impl method %.*s",
                             (int)mname->as.atom.len, mname->as.atom.data);
      }
    }
    for (size_t j = 2; j < method->as.list.len; ++j) {
      const anl_sexpr *part = method->as.list.items[j];
      if (is_form(part, "type-params")) {
        return core_fail_at_code(p, part, ANL_DIAG_UNSUPPORTED, "TYPE",
                                 "generic impl methods are not supported in this version");
      }
      if (is_form(part, "bounds") || is_form(part, "where")) {
        return core_fail_at_code(p, part, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "impl methods cannot declare trait bounds");
      }
      if (is_form(part, "export")) {
        return core_fail_fmt(p, part, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "impl method %.*s cannot be exported with (export c)",
                             (int)mname->as.atom.len, mname->as.atom.data);
      }
    }
    const anl_sexpr *trait_method = trait_find_method_core(trait, mname);
    if (trait_method == NULL) {
      char msg[512];
      int n = snprintf(msg, sizeof msg, "impl %.*s %s has extra method %.*s",
                       (int)trait_name->as.atom.len, trait_name->as.atom.data,
                       target_text,
                       (int)mname->as.atom.len, mname->as.atom.data);
      char *copy = (char *)anl_arena_alloc(p->arena,
                                           (size_t)(n < 0 ? 0 : n) + 1u, 1);
      if (copy == NULL) { p->oom = true; p->failed = true; return false; }
      if (n > 0) memcpy(copy, msg, (size_t)n);
      copy[n < 0 ? 0 : n] = '\0';
      return core_fail_at_code(p, mname, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                               copy);
    }
    if (!validate_function(p, method, false)) {
      return false;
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
      char msg[512];
      int n = snprintf(msg, sizeof msg,
                       "impl %.*s %s is missing associated type %.*s",
                       (int)trait_name->as.atom.len, trait_name->as.atom.data,
                       target_text,
                       (int)aname->as.atom.len, aname->as.atom.data);
      char *copy = (char *)anl_arena_alloc(p->arena,
                                           (size_t)(n < 0 ? 0 : n) + 1u, 1);
      if (copy == NULL) { p->oom = true; p->failed = true; return false; }
      if (n > 0) memcpy(copy, msg, (size_t)n);
      copy[n < 0 ? 0 : n] = '\0';
      return core_fail_at_code(p, decl, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                               copy);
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
      char msg[512];
      int n = snprintf(msg, sizeof msg,
                       "impl %.*s %s is missing associated const %.*s",
                       (int)trait_name->as.atom.len, trait_name->as.atom.data,
                       target_text,
                       (int)cname->as.atom.len, cname->as.atom.data);
      char *copy = (char *)anl_arena_alloc(p->arena,
                                           (size_t)(n < 0 ? 0 : n) + 1u, 1);
      if (copy == NULL) { p->oom = true; p->failed = true; return false; }
      if (n > 0) memcpy(copy, msg, (size_t)n);
      copy[n < 0 ? 0 : n] = '\0';
      return core_fail_at_code(p, decl, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                               copy);
    }
  }
  /* Every required trait method must be implemented. */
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
    if (!found && trait_method_has_body_core(trait_method)) {
      continue;
    }
    if (!found) {
      char msg[512];
      int n = snprintf(msg, sizeof msg, "impl %.*s %s is missing method %.*s",
                       (int)trait_name->as.atom.len, trait_name->as.atom.data,
                       target_text,
                       (int)mname->as.atom.len, mname->as.atom.data);
      char *copy = (char *)anl_arena_alloc(p->arena,
                                           (size_t)(n < 0 ? 0 : n) + 1u, 1);
      if (copy == NULL) { p->oom = true; p->failed = true; return false; }
      if (n > 0) memcpy(copy, msg, (size_t)n);
      copy[n < 0 ? 0 : n] = '\0';
      return core_fail_at_code(p, decl, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                               copy);
    }
  }
  if (p->impl_decl_count >= 1024u) {
    return core_fail(p, decl, "too many impl declarations");
  }
  p->impl_decls[p->impl_decl_count++] = decl;
  return true;
}

static bool validate_impl_block(anl_core_parser *p, const anl_sexpr *decl) {
  const anl_sexpr *saved = p->cur_type_params;
  bool ok = validate_impl_block_inner(p, decl);
  p->cur_type_params = saved;
  return ok;
}

static bool validate_bounds_clause_vector(anl_core_parser *p,
                                          const anl_sexpr *form) {
  if (!is_form(form, "bounds") && !is_form(form, "where")) {
    return core_fail_at_code(p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "bounds clause must be (bounds (TRAIT TYPE)...)");
  }
  if (form->as.list.len < 2u) {
    return core_fail_at_code(p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "bounds clause must list (TRAIT TYPE) obligations");
  }
  for (size_t i = 1; i < form->as.list.len; ++i) {
    const anl_sexpr *ob = form->as.list.items[i];
    if (!is_list(ob) || ob->as.list.len != 2u ||
        !is_type_name_atom_core(ob->as.list.items[0])) {
      return core_fail_at_code(p, ob, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "bounds obligation must be (TRAIT TYPE)");
    }
    if (core_find_trait_decl(p, ob->as.list.items[0]) == NULL) {
      return core_fail_fmt(p, ob->as.list.items[0], ANL_DIAG_UNKNOWN_NAME,
                           "NAME", "unknown trait %.*s",
                           (int)ob->as.list.items[0]->as.atom.len,
                           ob->as.list.items[0]->as.atom.data);
    }
    if (!validate_type(p, ob->as.list.items[1])) {
      return false;
    }
  }
  return true;
}

static bool is_terminator_head(const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len == 0 ||
      !is_atom(form->as.list.items[0])) {
    return false;
  }
  const anl_sexpr *head = form->as.list.items[0];
  return atom_is(head, "br") || atom_is(head, "switch") ||
         atom_is(head, "return") || atom_is(head, "abort");
}

static bool is_known_opcode(const anl_sexpr *head) {
  static const char *const opcodes[] = {
      "const", "copy", "move", "store", "drop", "defer",
      "sizeof", "alignof", "offsetof",
      "ptr.addr", "ptr.load", "ptr.store", "ptr.offset", "ptr.to_u64",
      "ptr.from_u64", "ptr.null", "ptr.is_null", "ptr.eq",
      "arith", "shift", "bit", "unary", "float", "cmp", "cast", "select",
      "make.struct", "make.enum", "make.array", "tag",
      "own.new", "own.take", "own.drop",
      "shared.new", "shared.clone", "shared.drop", "shared.borrow",
      "borrow.shared", "borrow.mut", "reborrow.shared", "reborrow.mut",
      "loan.end", "region.open", "region.alloc", "region.close",
      "index.checked.shared", "index.checked.mut",
      "index.proven.shared", "index.proven.mut",
      "bytes.borrow_elem.shared", "bytes.borrow_elem.mut",
      "result.is-ok", "result.take-ok", "result.take-err",
      "result.make-ok", "result.make-err", "call", "call.trait", "assoc-const", "call.extern", "call.fnptr", "fnref", "call.indirect", "capture.env", "capture.get", "capture.set", "closure.make", "call.closure", "closure.drop", "check.cond", "dyn.make", "call.dyn", "method",
      "extern.global.get", "extern.global.set",
      "ffi.make", "ffi.get", "export.fnptr",
      "slice.from.shared", "slice.from.mut", "slice.len",
      "lib.open", "lib.symbol", "lib.close", "print", "eprint",
      "file.open", "file.read", "file.write", "file.flush", "file.close",
      "file.seek", "file.read_all", "file.write_all", "file.append_all",
      "file.exists", "file.remove", "file.mkdir", "file.rmdir", "file.rename", "file.size", "file.last_error", "file.list_dir_or", "file.realpath_or", "file.kind", "file.mtime", "file.mode", "file.walk_or", "file.chmod", "file.symlink", "stdin.read", "stdin.read_line", "stdin.read_all",
      "args.count", "args.get", "env.get", "env.has", "env.set", "env.unset",
      "env.count", "env.entry_at",
      "time.unix_s", "time.monotonic_ns", "time.sleep_ms", "time.local_offset_minutes",
      "os.epoll_create", "os.epoll_add", "os.epoll_mod", "os.epoll_del", "os.epoll_wait",
      "os.epoll_event_token", "os.epoll_event_events", "os.eventfd_create",
      "os.eventfd_signal", "os.eventfd_drain", "os.fd_close", "os.fd_set_nonblock", "os.errno", "os.set_errno",
      "os.read", "os.write", "os.file_open_read", "os.file_open_write", "os.file_open_append",
      "os.file_open_rw", "os.file_open_exclusive", "os.file_open_dir",
      "os.pread", "os.pwrite", "os.ftruncate", "os.truncate", "os.fsync", "os.fdatasync",
      "os.chmod", "os.fchmod", "os.chown", "os.fchown", "os.flock", "os.fcntl_lock",
      "os.read_into", "os.write_from", "os.recv_into", "os.send_from",
      "os.seek", "os.socket_stream", "os.socket_dgram", "os.bind_v4", "os.listen", "os.accept",
      "os.connect_v4", "os.sendto_v4", "os.recvfrom_v4", "os.recvfrom_v4_into",
      "os.recvfrom_v4_peer_ip", "os.recvfrom_v4_peer_port",
      "os.send", "os.recv", "os.local_port", "os.set_reuseaddr",
      "os.setsockopt", "os.setsockopt_ip_mreq", "os.setsockopt_ip_u8",
      "os.getsockopt_ip_u8",
      "os.ipproto_ip", "os.ip_add_membership", "os.ip_drop_membership",
      "os.ip_multicast_ttl", "os.ip_multicast_loop",
      "os.sol_socket", "os.so_reuseaddr", "os.so_reuseport",
      "os.so_keepalive", "os.socket_error", "os.shutdown",
      "os.pipe", "os.pipe_write", "os.dup", "os.dup2", "os.fcntl",
      "os.stat_size", "os.stat_mode", "os.stat_mtime", "os.stat_kind",
      "os.fstat_size", "os.fstat_mode", "os.fstat_mtime", "os.fstat_kind",
      "os.rename", "os.unlink", "os.mkdir", "os.rmdir", "os.symlink",
      "os.io_uring_setup", "os.io_uring_enter", "os.io_uring_register",
      "os.io_uring_init", "os.io_uring_prep_nop", "os.io_uring_prep_timeout",
      "os.io_uring_prep_read", "os.io_uring_prep_write",
      "os.io_uring_prep_poll", "os.io_uring_prep_close",
      "os.io_uring_prep_accept", "os.io_uring_prep_connect",
      "os.io_uring_submit", "os.io_uring_peek", "os.io_uring_result",
      "os.io_uring_user_data", "os.io_uring_destroy",
      "os.kqueue_create", "os.kqueue_close", "os.kqueue_add",
      "os.kqueue_remove", "os.kqueue_wait",
      "os.kqueue_event_token", "os.kqueue_event_filter",
      "os.kqueue_event_flags", "os.kqueue_event_data",
      "os.kqueue_timer_set", "os.kqueue_user_trigger",
      "os.iocp_create", "os.iocp_associate", "os.iocp_post", "os.iocp_cancel",
      "os.iocp_wait",
      "os.iocp_event_key", "os.iocp_event_bytes",
      "os.iocp_event_status", "os.iocp_event_token",
      "os.iocp_close",
      "os.iocp_overlapped_recv", "os.iocp_overlapped_send",
      "os.iocp_overlapped_accept", "os.iocp_overlapped_connect",
      "os.iocp_event_fd", "os.iocp_recv_data",
      "os.mmap_shared", "os.munmap",
      "bit.popcount_u32", "bit.clz_u32", "bit.ctz_u32",
      "regex.compile", "regex.match", "regex.match_span", "regex.free",
      "zlib.compress_or", "zlib.decompress_or", "zlib.gzip_compress_or", "zlib.gzip_decompress_or",
      "crypto.sha256_hex_or", "crypto.hmac_sha256_hex_or", "crypto.random_bytes_or",
      "crypto.sha512_hex_or", "crypto.sha384_hex_or", "crypto.hmac_sha512_hex_or",
      "crypto.aes_gcm_encrypt_or", "crypto.aes_gcm_decrypt_or", "crypto.pbkdf2_sha256_hex_or",
      "crypto.sha1_hex_or", "crypto.hmac_sha1_hex_or",
      "crypto.chacha20_poly1305_encrypt_or", "crypto.chacha20_poly1305_decrypt_or",
      "crypto.hkdf_sha256_or", "crypto.hkdf_sha512_or", "crypto.ct_equal",
      "crypto.ed25519_keygen", "crypto.ed25519_key_from_seed",
      "crypto.ed25519_public_key_or", "crypto.ed25519_sign_or",
      "crypto.ed25519_verify", "crypto.ed25519_free",
      "crypto.x25519_keygen", "crypto.x25519_key_from_secret",
      "crypto.x25519_public_key_or", "crypto.x25519_shared_secret_or",
      "crypto.x25519_free",
      "backend.name", "backend.is",
      "net.tcp_connect", "net.tcp_listen", "net.tcp_accept", "net.udp_connect", "net.udp_bind",
      "net.udp_recvfrom_or", "net.udp_send_last", "net.local_port",
      "net.unix_listen", "net.unix_connect", "net.unix_accept",
      "net.unix_dgram_bind", "net.unix_dgram_connect", "net.unix_dgram_send_to",
      "time.iso8601_utc_or", "time.utc_part", "str.parse_f64_or", "tls.connect", "tls.listen", "tls.accept", "tls.send", "tls.recv_or", "tls.close",
      "tls.connect_ex", "tls.listen_alpn", "tls.query_string", "tls.query_int",
      "tls.x509_parse", "tls.x509_free", "tls.x509_verify", "tls.last_error",
      "tls.connect_session", "tls.client_new", "tls.server_ctx_new",
      "tls.server_ctx_free", "tls.server_new", "tls.handshake_step",
      "tls.read_step", "tls.write_step", "tls.take_out", "tls.handshake_done",
      "tls.set_deadline", "tls.deadline_remaining", "tls.session_ticket",
      "tls.session_set", "tls.listen_add_sni", "tls.listen_set_client_ca",
      "tls.server_ctx_add_sni", "tls.server_ctx_set_client_ca",
      "math.sin", "math.cos", "math.tan", "math.exp", "math.log", "math.log10", "math.atan2", "math.pow",
      "net.send", "net.recv_or", "net.wait_read", "net.wait_write", "net.close", "net.resolve_or", "net.fd",
      "net.wrap_fd",
      "async.new", "async.add", "async.remove", "async.wait",
      "async.ready_handle", "async.ready_events", "async.close",
      "async.wake_new", "async.wake", "async.stop", "async.stopped",
      "async.wake_close",
      "async.timer_new", "async.timer_read", "async.timer_close", "async.timer_fd",
      "sync.atomic_new_u64", "sync.atomic_new_u32", "sync.atomic_free",
      "sync.atomic_load_u64", "sync.atomic_load_u32",
      "sync.atomic_store_u64", "sync.atomic_store_u32",
      "sync.atomic_add_u64", "sync.atomic_add_u32",
      "sync.atomic_sub_u64", "sync.atomic_sub_u32",
      "sync.atomic_cas_u64", "sync.atomic_cas_u32",
      "sync.mutex_new", "sync.mutex_free", "sync.mutex_lock",
      "sync.mutex_try_lock", "sync.mutex_unlock",
      "sync.condvar_new", "sync.condvar_free", "sync.condvar_wait",
      "sync.condvar_signal", "sync.condvar_broadcast",
      "sync.thread_id", "sync.tls_get", "sync.tls_set",
      "thread.spawn", "thread.join",
      "coro.new", "coro.new_typed", "coro.free", "coro.state", "coro.set_state",
      "coro.slot_get", "coro.slot_get_typed", "coro.slot_set",
      "coro.slot_set_typed", "coro.slot_type", "coro.slot_width",
      "coro.slot_align", "coro.slot_offset", "coro.data_offset",
      "coro.data_size", "coro.done", "coro.set_done",
      "bit.popcount_u64", "bit.clz_u64", "bit.ctz_u64",
      "process.run", "process.pid", "process.cwd", "process.chdir",
      "process.spawn_argv", "process.result_error", "process.result_exit_code",
      "process.result_signal", "process.result_stdout", "process.result_stderr",
      "process.result_free", "process.spawn_child", "process.child_info",
      "process.child_close_io", "process.child_wait", "process.child_free",
      "process.kill_pid", "process.signal_set", "process.child_write",
      "vec.new_u32", "vec.push_u32", "vec.len_u32", "vec.get_u32", "vec.set_u32", "vec.pop_u32",
      "vec.clear_u32", "vec.reserve_u32", "vec.capacity_u32", "vec.shrink_u32", "vec.swap_u32", "vec.to_string_u32", "vec.free_u32",
      "vec.append_str_u32", "vec.slice_to_string_u32", "vec.append_u32_6",
      "vec.append_u32_2", "vec.pop_u32_2", "vec.set_u32_3",
      "vec.append_u32_5", "vec.set_u32_2", "vec.replace_u32_2",
      "vec.write_u32_5", "vec.exchange_u32_2", "vec.set_len_u32", "vec.append_u32_4",
      "vec.get_u32_unchecked", "vec.set_u32_unchecked", "vec.append_u32_unchecked",
      "vec.append_u32_4_unchecked", "vec.append_u32_5_unchecked",
      "vec.data_addr_u32", "bytes.data_addr",
      "bytes.new", "bytes.append_u8", "bytes.append2_u8", "bytes.append_str", "bytes.append_range",
      "bytes.append_range_u8", "bytes.append_range2_u8",
      "bytes.get_u8", "bytes.set_u8", "bytes.copy_within", "bytes.slice_to_string",
      "bytes.as_string", "bytes.truncate", "bytes.reserve", "bytes.set_len", "bytes.capacity",
      "bytes.len", "bytes.to_string", "bytes.take_string", "bytes.free", "bytes.zeroize", "bytes.is_live",
      "bytes.new_from_raw", "bytes.append_raw", "bytes.copy_to_raw",
      "bytes.xor_pattern", "bytes.xor_pattern_unchecked", "bytes.copy_from_str",
      "bytes.load_u64_le", "bytes.store_u64_le", "bytes.load_u32_le", "bytes.store_u32_le",
      "bytes.copy_within_unchecked", "bytes.copy_from_str_unchecked",
      "bytes.load_u64_le_unchecked", "bytes.store_u64_le_unchecked",
      "bytes.slice_to_string_unchecked",
      "vec.copy_within_u32", "vec.fill_u32",
      "string", "str.len", "str.eq", "str.concat", "str.slice", "str.find", "str.join", "str.replace", "str.repeat", "str.trim",
      "str.pin", "str.unpin", "str.pinned",
      "str.trim_start", "str.trim_end", "str.to_upper", "str.to_lower",
      "str.compare", "str.rfind", "str.byte_at", "str.load_u32_le", "str.load_u64_le",
      "str.load_u32_le_unchecked", "str.load_u64_le_unchecked", "str.load_u16_le_unchecked",
      "str.byte_at_unchecked", "str.slice_unchecked",
      "str.find_special", "str.find_special_slow", "str.parse_digits8", "str.scan_quoted",
      "str.count_digits8_unchecked", "str.parse_digits8_unchecked",
      "str.from_u64", "str.from_i64", "str.from_u64_hex", "str.from_f64",
      "slice.sum_u32", "slice.count_u32", "slice.max_u32", "slice.min_u32",
      "slice.fill_u32", "slice.copy_u32", "slice.set_u32", "slice.swap_u32",
      "slice.reverse_u32", "slice.sort_u32",
      "slice.index_of_u32", "slice.last_index_of_u32", "slice.binary_search_u32",
      "slice.rotate_left_u32", "slice.rotate_right_u32",
      "simd.splat_u8", "simd.splat_u8_32", "simd.load_str16", "simd.load_str32",
      "simd.load_str16_unchecked", "simd.load_str32_unchecked",
      "simd.eq", "simd.lt", "simd.gt",
      "simd.and", "simd.or", "simd.xor", "simd.not", "simd.movemask",
      "simd.shr_u8", "simd.shl_u8",
      "simd.sub_u8", "simd.add_u8",
      "simd.extract", "simd.shuffle_u8"};
  const size_t count = sizeof(opcodes) / sizeof(opcodes[0]);
  for (size_t i = 0; i < count; ++i) {
    if (atom_is(head, opcodes[i])) {
      return true;
    }
  }
  return false;
}

static bool is_place_local_atom(const anl_sexpr *expr) {
  return is_atom(expr) && expr->as.atom.len >= 2 &&
         expr->as.atom.data[0] == '$' &&
         is_ident_n(expr->as.atom.data + 1, expr->as.atom.len - 1);
}

static bool is_nonneg_index_atom(const anl_sexpr *expr) {
  if (!is_atom(expr) || expr->as.atom.len == 0) {
    return false;
  }
  for (size_t i = 0; i < expr->as.atom.len; ++i) {
    if (!is_digit((unsigned char)expr->as.atom.data[i])) {
      return false;
    }
  }
  return true;
}

static bool validate_core_place(anl_core_parser *p, const anl_sexpr *expr) {
  if (is_place_local_atom(expr)) {
    return true;
  }
  if (!is_list(expr) || expr->as.list.len == 0 ||
      !is_atom(expr->as.list.items[0])) {
    return core_fail_type(p, expr,
                          "ptr.addr requires a place ($name, field, or index)");
  }
  const anl_sexpr *head = expr->as.list.items[0];
  if (atom_is(head, "field")) {
    if (expr->as.list.len != 3 || !is_ident_atom(expr->as.list.items[2])) {
      return core_fail_type(p, expr,
                            "field place must be (field PLACE FIELD)");
    }
    return validate_core_place(p, expr->as.list.items[1]);
  }
  if (atom_is(head, "index")) {
    if (expr->as.list.len != 3 ||
        !is_nonneg_index_atom(expr->as.list.items[2])) {
      return core_fail_type(p, expr,
                            "index place must be (index PLACE N)");
    }
    return validate_core_place(p, expr->as.list.items[1]);
  }
  return core_fail_type(
      p, expr,
      "ptr.addr requires a place with a $name root (deref is not allowed)");
}

static bool validate_ptr_op(anl_core_parser *p, const anl_sexpr *form,
                            const anl_sexpr *head, bool bound_result) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (atom_is(head, "ptr.addr")) {
    if (len != 2 || !validate_core_place(p, items[1])) {
      if (!p->failed) {
        core_fail_type(p, form, "ptr.addr must be (ptr.addr PLACE)");
      }
      return false;
    }
    if (!bound_result) {
      return core_fail_type(p, form, "ptr.addr must be bound with let");
    }
    return true;
  }
  if (atom_is(head, "ptr.load") || atom_is(head, "ptr.to_u64") ||
      atom_is(head, "ptr.is_null")) {
    if (len != 2 || !is_temp_atom(items[1])) {
      return core_fail_type(p, form,
                            "ptr operation requires one %TEMP operand");
    }
    if (!bound_result) {
      return core_fail_type(p, form,
                            "value-producing ptr operation must be bound with let");
    }
    return true;
  }
  if (atom_is(head, "ptr.offset") || atom_is(head, "ptr.eq")) {
    if (len != 3 || !is_temp_atom(items[1]) || !is_temp_atom(items[2])) {
      return core_fail_type(p, form,
                            "ptr operation requires two %TEMP operands");
    }
    if (!bound_result) {
      return core_fail_type(p, form,
                            "value-producing ptr operation must be bound with let");
    }
    return true;
  }
  if (atom_is(head, "ptr.store")) {
    if (len != 3 || !is_temp_atom(items[1]) || !is_temp_atom(items[2])) {
      return core_fail_type(p, form,
                            "ptr.store requires two %TEMP operands");
    }
    if (bound_result) {
      return core_fail_type(p, form,
                            "ptr.store does not produce a value and cannot be bound with let");
    }
    return true;
  }
  if (atom_is(head, "ptr.from_u64")) {
    if (len != 3 || !validate_type(p, items[1]) ||
        !is_temp_atom(items[2])) {
      if (!p->failed) {
        core_fail_type(p, form,
                       "ptr.from_u64 must be (ptr.from_u64 TYPE %TEMP)");
      }
      return false;
    }
    if (!bound_result) {
      return core_fail_type(p, form, "ptr.from_u64 must be bound with let");
    }
    return true;
  }
  if (atom_is(head, "ptr.null")) {
    if (len != 2 || !validate_type(p, items[1])) {
      if (!p->failed) {
        core_fail_type(p, form, "ptr.null must be (ptr.null TYPE)");
      }
      return false;
    }
    if (!bound_result) {
      return core_fail_type(p, form, "ptr.null must be bound with let");
    }
    return true;
  }
  return core_fail_type(p, form, "invalid ptr.* instruction");
}

static bool validate_call_form(anl_core_parser *p, const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len < 2) {
    return true;
  }
  const anl_sexpr *target = form->as.list.items[1];
  if (is_list(target)) {
    if (!is_form(target, "inst")) {
      return core_fail_at_code(
          p, target, ANL_DIAG_TYPE_INVALID, "TYPE",
          "call target must be a function name or (inst NAME TYPE...)");
    }
    if (target->as.list.len < 2 || !is_ident_atom(target->as.list.items[1])) {
      return core_fail_at_code(p, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                               "inst must be (inst NAME TYPE...)");
    }
    const anl_sexpr *name = target->as.list.items[1];
    const anl_sexpr *decl = core_find_fn_decl(p, name);
    if (decl == NULL) {
      return core_fail_fmt(p, name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                           "unknown function %.*s",
                           (int)name->as.atom.len, name->as.atom.data);
    }
    const anl_sexpr *tparams_form = core_fn_type_params_form(decl);
    if (tparams_form == NULL) {
      return core_fail_fmt(p, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                           "function %.*s is not generic",
                           (int)name->as.atom.len, name->as.atom.data);
    }
    const anl_sexpr *inner = core_type_params_inner(tparams_form);
    const size_t arity = is_list(inner) ? inner->as.list.len : 0u;
    const size_t actual = target->as.list.len - 2u;
    if (actual != arity) {
      return core_fail_fmt(p, target, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                           "function %.*s expects %zu type argument%s, got %zu",
                           (int)name->as.atom.len, name->as.atom.data, arity,
                           arity == 1 ? "" : "s", actual);
    }
    for (size_t i = 2; i < target->as.list.len; ++i) {
      if (!validate_type_flags(p, target->as.list.items[i],
                               p->cur_type_params, true, false)) {
        return false;
      }
    }
    return true;
  }
  if (is_atom(target) && is_ident_atom(target)) {
    const anl_sexpr *decl = core_find_fn_decl(p, target);
    if (decl != NULL && core_fn_type_params_form(decl) != NULL) {
      return core_fail_fmt(
          p, target, ANL_DIAG_TYPE_INVALID, "TYPE",
          "function %.*s has type parameters; use (call (inst %.*s T...) ...)",
          (int)target->as.atom.len, target->as.atom.data,
          (int)target->as.atom.len, target->as.atom.data);
    }
  }
  return true;
}

static bool validate_call_trait_form(anl_core_parser *p,
                                     const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len < 3u) {
    return core_fail_at_code(p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "call.trait must be (call.trait TRAIT METHOD ARG...)");
  }
  const anl_sexpr *target = form->as.list.items[1];
  const anl_sexpr *method = form->as.list.items[2];
  const anl_sexpr *trait_name = NULL;
  if (is_atom(target)) {
    trait_name = target;
  } else if (is_list(target) && target->as.list.len == 2u &&
             is_atom(target->as.list.items[0]) &&
             is_type_name_atom_core(target->as.list.items[0])) {
    trait_name = target->as.list.items[0];
    if (!validate_type_flags(p, target->as.list.items[1], p->cur_type_params,
                             false, false)) {
      return false;
    }
  } else {
    return core_fail_at_code(
        p, target, ANL_DIAG_TYPE_INVALID, "TYPE",
        "call.trait target must be TRAIT or (TRAIT TYPE)");
  }
  const anl_sexpr *trait = core_find_trait_decl(p, trait_name);
  if (trait == NULL) {
    return core_fail_fmt(p, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                         "unknown trait %.*s",
                         (int)trait_name->as.atom.len,
                         trait_name->as.atom.data);
  }
  if (!is_ident_atom(method)) {
    return core_fail_at_code(p, method, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "call.trait method must be a method name");
  }
  if (trait_find_method_core(trait, method) == NULL) {
    return core_fail_fmt(p, method, ANL_DIAG_UNKNOWN_NAME, "NAME",
                         "unknown trait method %.*s.%.*s",
                         (int)trait_name->as.atom.len,
                         trait_name->as.atom.data,
                         (int)method->as.atom.len, method->as.atom.data);
  }
  return true;
}

static bool core_validate_dyn_make_form(anl_core_parser *p,
                                         const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len != 3u ||
      !is_atom(form->as.list.items[1]) ||
      !is_type_name_atom_core(form->as.list.items[1])) {
    return core_fail_at_code(p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "dyn.make must be (dyn.make TRAIT EXPR)");
  }
  const anl_sexpr *trait_name = form->as.list.items[1];
  const anl_sexpr *trait = core_find_trait_decl(p, trait_name);
  if (trait == NULL) {
    return core_fail_fmt(p, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                         "unknown trait %.*s",
                         (int)trait_name->as.atom.len,
                         trait_name->as.atom.data);
  }
  if (!core_require_trait_object_safe(p, trait_name, trait, form)) {
    return false;
  }
  return true;
}

static bool core_validate_call_dyn_form(anl_core_parser *p,
                                         const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len < 4u ||
      !is_atom(form->as.list.items[1]) ||
      !is_type_name_atom_core(form->as.list.items[1])) {
    return core_fail_at_code(
        p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
        "call.dyn must be (call.dyn TRAIT METHOD RECEIVER ARG...)");
  }
  const anl_sexpr *trait_name = form->as.list.items[1];
  const anl_sexpr *method_name = form->as.list.items[2];
  const anl_sexpr *trait = core_find_trait_decl(p, trait_name);
  if (trait == NULL) {
    return core_fail_fmt(p, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                         "unknown trait %.*s",
                         (int)trait_name->as.atom.len,
                         trait_name->as.atom.data);
  }
  if (!is_atom(method_name) || !is_ident_atom(method_name)) {
    return core_fail_at_code(p, method_name, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "call.dyn method must be a method name");
  }
  if (trait_find_method_core(trait, method_name) == NULL) {
    return core_fail_fmt(p, method_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                         "unknown trait method %.*s.%.*s",
                         (int)trait_name->as.atom.len,
                         trait_name->as.atom.data,
                         (int)method_name->as.atom.len,
                         method_name->as.atom.data);
  }
  if (!core_require_trait_object_safe(p, trait_name, trait, form)) {
    return false;
  }
  return true;
}

static bool core_validate_method_form(anl_core_parser *p,
                                      const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len < 3u) {
    return core_fail_at_code(p, form, ANL_DIAG_TYPE_INVALID, "ANL",
                             "unknown expression form");
  }
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  bool explicit_trait = false;
  const anl_sexpr *trait_name = NULL;
  const anl_sexpr *explicit_type = NULL;
  const anl_sexpr *method_name = NULL;
  bool has_receiver = false;
  if (len == 3u) {
    if (is_list(items[1]) && items[1]->as.list.len == 2u &&
        is_atom(items[1]->as.list.items[0])) {
      explicit_trait = true;
      trait_name = items[1]->as.list.items[0];
      explicit_type = items[1]->as.list.items[1];
      method_name = items[2];
    } else {
      return core_fail_at_code(p, form, ANL_DIAG_TYPE_INVALID, "ANL",
                               "unknown expression form");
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
      return core_fail_at_code(
          p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
          "method value must be (method (TRAIT TYPE) METHOD RECEIVER) or "
          "(method TRAIT METHOD RECEIVER)");
    }
    has_receiver = true;
  } else {
    return core_fail_at_code(
        p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
        "method value takes only a receiver; partial application is not "
        "supported in this version");
  }
  if (!is_atom(trait_name) || !is_type_name_atom_core(trait_name)) {
    return core_fail_at_code(p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "method value trait must be a trait name");
  }
  const anl_sexpr *trait = core_find_trait_decl(p, trait_name);
  if (trait == NULL) {
    return core_fail_fmt(p, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                         "unknown trait %.*s",
                         (int)trait_name->as.atom.len,
                         trait_name->as.atom.data);
  }
  if (!is_atom(method_name) || !is_ident_atom(method_name)) {
    return core_fail_at_code(p, method_name, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "method value method must be a method name");
  }
  if (trait_find_method_core(trait, method_name) == NULL) {
    return core_fail_fmt(p, method_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                         "unknown trait method %.*s.%.*s",
                         (int)trait_name->as.atom.len,
                         trait_name->as.atom.data,
                         (int)method_name->as.atom.len,
                         method_name->as.atom.data);
  }
  if (explicit_trait && explicit_type != NULL) {
    if (!validate_type_flags(p, explicit_type, p->cur_type_params, false,
                             false)) {
      return false;
    }
    if (!has_receiver && is_list(explicit_type) &&
        explicit_type->as.list.len == 2u &&
        is_atom(explicit_type->as.list.items[0]) &&
        atom_is(explicit_type->as.list.items[0], "dyn")) {
      return core_fail_at_code(p, form, ANL_DIAG_E_TRAIT_OBJECT, "TYPE",
                               "dyn method value requires a receiver");
    }
  }
  return true;
}

static bool validate_assoc_const_form(anl_core_parser *p,
                                      const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len != 4u) {
    return core_fail_at_code(
        p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
        "assoc-const must be (assoc-const TRAIT ITEM TYPE)");
  }
  const anl_sexpr *trait_name = form->as.list.items[1];
  const anl_sexpr *item_name = form->as.list.items[2];
  if (!is_atom(trait_name) || !is_atom(item_name)) {
    return core_fail_at_code(
        p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
        "assoc-const must be (assoc-const TRAIT ITEM TYPE)");
  }
  const anl_sexpr *trait = core_find_trait_decl(p, trait_name);
  if (trait == NULL) {
    return core_fail_fmt(p, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                         "unknown trait %.*s",
                         (int)trait_name->as.atom.len,
                         trait_name->as.atom.data);
  }
  if (trait_find_assoc_const_decl_core(trait, item_name) == NULL) {
    return core_fail_fmt(p, item_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                         "unknown associated const %.*s.%.*s",
                         (int)trait_name->as.atom.len,
                         trait_name->as.atom.data,
                         (int)item_name->as.atom.len,
                         item_name->as.atom.data);
  }
  return validate_type_flags(p, form->as.list.items[3], p->cur_type_params,
                             false, false);
}

static bool validate_op(anl_core_parser *p, const anl_sexpr *form,
                        bool allow_unsafe, bool bound_result) {
  if (!is_list(form) || form->as.list.len == 0 ||
      !is_atom(form->as.list.items[0])) {
    return core_fail(p, form, "instruction must start with an opcode");
  }
  const anl_sexpr *head = form->as.list.items[0];

  if (atom_is(head, "defer")) {
    if (form->as.list.len < 2) {
      return core_fail(p, form, "defer requires at least one instruction");
    }
    if (bound_result) {
      return core_fail(p, form, "defer cannot be bound with let");
    }
    for (size_t i = 1; i < form->as.list.len; ++i) {
      const anl_sexpr *item = form->as.list.items[i];
      if (is_list(item) && item->as.list.len > 0 &&
          atom_is(item->as.list.items[0], "defer")) {
        return core_fail(p, item, "nested defer is not allowed");
      }
      if (!validate_op(p, item, true, false)) {
        return false;
      }
    }
    return true;
  }
  if (atom_is(head, "unsafe")) {
    if (!allow_unsafe) {
      return core_fail(p, form, "nested unsafe wrapper");
    }
    if (form->as.list.len != 2 || !is_list(form->as.list.items[1])) {
      return core_fail(p, form, "unsafe must wrap exactly one instruction");
    }
    return validate_op(p, form->as.list.items[1], false, bound_result);
  }
  if (atom_is(head, "let")) {
    return core_fail(p, form, "let is not valid in this position");
  }
  if (is_terminator_head(form)) {
    return core_fail(p, form, "terminator is not allowed in this position");
  }
  if (atom_is(head, "inst")) {
    return core_fail_at_code(
        p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
        "(inst ...) is only allowed as a call target or fnref target");
  }
  if (atom_is(head, "var") || atom_is(head, "global") ||
      atom_is(head, "static") || atom_is(head, "mutable")) {
    return core_fail_at_code(
        p, form, ANL_DIAG_UNSUPPORTED, "ANL",
        "mutable global declarations are not supported in AnLang 1.x");
  }
  if (!is_known_opcode(head)) {
    if (is_atom(head) && head->as.atom.len >= 5 &&
        memcmp(head->as.atom.data, "sync.", 5) == 0) {
      return core_fail_unknown_name(p, head, "unknown sync builtin");
    }
    return core_fail(p, head, "unknown instruction");
  }
  if (atom_is(head, "ptr.addr") || atom_is(head, "ptr.load") ||
      atom_is(head, "ptr.store") || atom_is(head, "ptr.offset") ||
      atom_is(head, "ptr.to_u64") || atom_is(head, "ptr.from_u64") ||
      atom_is(head, "ptr.null") || atom_is(head, "ptr.is_null") ||
      atom_is(head, "ptr.eq")) {
    return validate_ptr_op(p, form, head, bound_result);
  }
  if (atom_is(head, "sizeof") || atom_is(head, "alignof")) {
    if (form->as.list.len != 2 || !validate_type(p, form->as.list.items[1])) {
      if (!p->failed) {
        core_fail_type(p, form, "sizeof/alignof must be (sizeof TYPE)");
      }
      return false;
    }
    if (!bound_result) {
      return core_fail_type(p, form,
                            "sizeof/alignof must be bound with let");
    }
    return true;
  }
  if (atom_is(head, "offsetof")) {
    if (form->as.list.len != 3 ||
        !validate_type(p, form->as.list.items[1]) ||
        !is_ident_atom(form->as.list.items[2])) {
      if (!p->failed) {
        core_fail_type(p, form,
                       "offsetof must be (offsetof TYPE FIELD)");
      }
      return false;
    }
    if (!bound_result) {
      return core_fail_type(p, form, "offsetof must be bound with let");
    }
    return true;
  }
  if (atom_is(head, "call")) {
    return validate_call_form(p, form);
  }
  if (atom_is(head, "call.trait")) {
    return validate_call_trait_form(p, form);
  }
  if (atom_is(head, "dyn.make")) {
    return core_validate_dyn_make_form(p, form);
  }
  if (atom_is(head, "call.dyn")) {
    return core_validate_call_dyn_form(p, form);
  }
  if (atom_is(head, "method")) {
    return core_validate_method_form(p, form);
  }
  if (atom_is(head, "assoc-const")) {
    return validate_assoc_const_form(p, form);
  }
  if (atom_is(head, "fnref")) {
    if (form->as.list.len == 2 && is_list(form->as.list.items[1])) {
      const anl_sexpr *target = form->as.list.items[1];
      if (!is_form(target, "inst") || target->as.list.len < 2 ||
          !is_ident_atom(target->as.list.items[1])) {
        return core_fail_at_code(p, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "inst must be (inst NAME TYPE...)");
      }
      const anl_sexpr *name = target->as.list.items[1];
      const anl_sexpr *decl = core_find_fn_decl(p, name);
      if (decl == NULL) {
        return core_fail_fmt(p, name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                             "unknown function %.*s",
                             (int)name->as.atom.len, name->as.atom.data);
      }
      const anl_sexpr *tparams_form = core_fn_type_params_form(decl);
      if (tparams_form == NULL) {
        return core_fail_fmt(p, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                             "function %.*s is not generic",
                             (int)name->as.atom.len, name->as.atom.data);
      }
      const anl_sexpr *inner = core_type_params_inner(tparams_form);
      const size_t arity = is_list(inner) ? inner->as.list.len : 0u;
      const size_t actual = target->as.list.len - 2u;
      if (actual != arity) {
        return core_fail_fmt(
            p, target, ANL_DIAG_TYPE_MISMATCH, "TYPE",
            "function %.*s expects %zu type argument%s, got %zu",
            (int)name->as.atom.len, name->as.atom.data, arity,
            arity == 1 ? "" : "s", actual);
      }
      for (size_t i = 2; i < target->as.list.len; ++i) {
        if (!validate_type_flags(p, target->as.list.items[i],
                                 p->cur_type_params, true, false)) {
          return false;
        }
      }
      if (!bound_result) {
        return core_fail(p, form, "fnref must be bound with let");
      }
      return true;
    }
    if (form->as.list.len != 2 || !is_atom(form->as.list.items[1]) ||
        form->as.list.items[1]->as.atom.len == 0) {
      return core_fail(p, form, "fnref must be (fnref FUNC)");
    }
    if (!bound_result) {
      return core_fail(p, form, "fnref must be bound with let");
    }
    const anl_sexpr *target = form->as.list.items[1];
    const anl_sexpr *decl = core_find_fn_decl(p, target);
    if (decl != NULL && core_fn_type_params_form(decl) != NULL) {
      return core_fail_fmt(
          p, target, ANL_DIAG_TYPE_INVALID, "TYPE",
          "generic function %.*s cannot be used as a function value",
          (int)target->as.atom.len, target->as.atom.data);
    }
  }
  if (atom_is(head, "call.indirect")) {
    if (form->as.list.len < 2) {
      return core_fail(p, form,
                       "call.indirect requires a %TEMP function value");
    }
    for (size_t i = 1; i < form->as.list.len; ++i) {
      if (!is_temp_atom(form->as.list.items[i])) {
        return core_fail(p, form->as.list.items[i],
                         "call.indirect operands must be %TEMP atoms");
      }
    }
  }
  if (atom_is(head, "capture.env")) {
    if (form->as.list.len < 2u) {
      return core_fail(p, form,
                       "capture.env requires at least one capture operand");
    }
    if (!bound_result) {
      return core_fail(p, form, "capture.env must be bound with let");
    }
    for (size_t i = 1; i < form->as.list.len; ++i) {
      const anl_sexpr *cap = form->as.list.items[i];
      if (!is_list(cap) || cap->as.list.len < 2u ||
          !is_atom(cap->as.list.items[0]) ||
          !(atom_is(cap->as.list.items[0], "copy") ||
            atom_is(cap->as.list.items[0], "move") ||
            atom_is(cap->as.list.items[0], "borrow") ||
            atom_is(cap->as.list.items[0], "borrow-mut"))) {
        return core_fail_at_code(p, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "malformed capture.env operand");
      }
      const size_t want = (atom_is(cap->as.list.items[0], "copy") ||
                           atom_is(cap->as.list.items[0], "move"))
                              ? 2u : 3u;
      if (cap->as.list.len != want) {
        return core_fail_at_code(p, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "malformed capture.env operand");
      }
      if (want == 3u && !is_ident_atom(cap->as.list.items[1])) {
        return core_fail_at_code(p, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "invalid closure capture region");
      }
      const anl_sexpr *place = cap->as.list.items[want - 1u];
      const bool is_loan_cap =
          atom_is(cap->as.list.items[0], "borrow") ||
          atom_is(cap->as.list.items[0], "borrow-mut");
      const bool deref_temp =
          is_loan_cap && is_list(place) && place->as.list.len == 2u &&
          is_atom(place->as.list.items[0]) &&
          atom_is(place->as.list.items[0], "deref") &&
          is_temp_atom(place->as.list.items[1]);
      if (!is_place_local_atom(place) && !deref_temp) {
        return core_fail_at_code(p, place, ANL_DIAG_TYPE_INVALID, "TYPE",
                                 "capture.env requires a local place operand");
      }
    }
    return true;
  }
  if (atom_is(head, "capture.get")) {
    if (form->as.list.len != 3u ||
        !(is_temp_atom(form->as.list.items[1]) ||
          is_place_local_atom(form->as.list.items[1])) ||
        !is_nonneg_index_atom(form->as.list.items[2])) {
      return core_fail(p, form,
                       "capture.get requires environment place and slot index");
    }
    if (!bound_result) {
      return core_fail(p, form, "capture.get must be bound with let");
    }
    return true;
  }
  if (atom_is(head, "capture.set")) {
    if (form->as.list.len != 4u ||
        !(is_temp_atom(form->as.list.items[1]) ||
          is_place_local_atom(form->as.list.items[1])) ||
        !is_nonneg_index_atom(form->as.list.items[2]) ||
        !is_temp_atom(form->as.list.items[3])) {
      return core_fail(p, form,
                       "capture.set requires environment, slot index and %TEMP");
    }
    if (bound_result) {
      return core_fail(p, form, "capture.set cannot be bound with let");
    }
    return true;
  }
  if (atom_is(head, "closure.make")) {
    if (form->as.list.len != 3u ||
        !(is_temp_atom(form->as.list.items[1]) ||
          is_place_local_atom(form->as.list.items[1])) ||
        !is_atom(form->as.list.items[2])) {
      return core_fail(p, form,
                       "closure.make requires environment and lift symbol");
    }
    if (!bound_result) {
      return core_fail(p, form, "closure.make must be bound with let");
    }
    return true;
  }
  if (atom_is(head, "call.closure")) {
    if (form->as.list.len < 2u ||
        !(is_temp_atom(form->as.list.items[1]) ||
          is_place_local_atom(form->as.list.items[1]) ||
          is_list(form->as.list.items[1]))) {
      return core_fail(p, form,
                       "call.closure requires a closure operand");
    }
    for (size_t i = 2; i < form->as.list.len; ++i) {
      if (!is_temp_atom(form->as.list.items[i])) {
        return core_fail(p, form->as.list.items[i],
                         "call.closure operands must be %TEMP atoms");
      }
    }
    return true;
  }
  if (atom_is(head, "closure.drop")) {
    if (form->as.list.len != 2u ||
        !(is_temp_atom(form->as.list.items[1]) ||
          is_place_local_atom(form->as.list.items[1]))) {
      return core_fail(p, form, "closure.drop requires one closure operand");
    }
    if (bound_result) {
      return core_fail(p, form, "closure.drop cannot be bound with let");
    }
    return true;
  }
  if (atom_is(head, "result.make-ok")) {
    if (form->as.list.len != 2 || !is_temp_atom(form->as.list.items[1])) {
      return core_fail(p, form,
                       "result.make-ok requires one %TEMP operand");
    }
    if (!bound_result) {
      return core_fail(p, form,
                       "result.make-ok must be bound with let");
    }
    return true;
  }
  if (atom_is(head, "result.make-err")) {
    if (form->as.list.len != 2 ||
        !validate_type(p, form->as.list.items[1])) {
      if (!p->failed) {
        core_fail_type(p, form,
                       "result.make-err requires a (result T) type");
      }
      return false;
    }
    if (!bound_result) {
      return core_fail(p, form,
                       "result.make-err must be bound with let");
    }
    return true;
  }
  {
    const anl_sexpr *type_slots[2] = {NULL, NULL};
    size_t slot_count = 0;
    if (atom_is(head, "const") || atom_is(head, "select") ||
        atom_is(head, "make.struct") || atom_is(head, "make.enum") ||
        atom_is(head, "make.array") || atom_is(head, "tag") ||
        atom_is(head, "ptr.from_u64") || atom_is(head, "ptr.null") ||
        atom_is(head, "bytes.borrow_elem.shared") ||
        atom_is(head, "bytes.borrow_elem.mut")) {
      if (form->as.list.len > 1) {
        type_slots[slot_count++] = form->as.list.items[1];
      }
    } else if (atom_is(head, "bit") || atom_is(head, "float") ||
               atom_is(head, "cmp")) {
      if (form->as.list.len > 2) {
        type_slots[slot_count++] = form->as.list.items[2];
      }
    } else if (atom_is(head, "arith") || atom_is(head, "shift")) {
      if (form->as.list.len > 3) {
        type_slots[slot_count++] = form->as.list.items[3];
      }
    } else if (atom_is(head, "unary")) {
      size_t idx = 3;
      if (form->as.list.len > 1 && is_atom(form->as.list.items[1]) &&
          (atom_is(form->as.list.items[1], "bitnot") ||
           atom_is(form->as.list.items[1], "fneg"))) {
        idx = 2;
      }
      if (form->as.list.len > idx) {
        type_slots[slot_count++] = form->as.list.items[idx];
      }
    } else if (atom_is(head, "cast")) {
      if (form->as.list.len > 2) {
        type_slots[slot_count++] = form->as.list.items[2];
      }
      if (form->as.list.len > 3) {
        type_slots[slot_count++] = form->as.list.items[3];
      }
    }
    for (size_t i = 0; i < slot_count; ++i) {
      const anl_sexpr *bad = find_128bit_type_atom(type_slots[i]);
      if (bad != NULL) {
        return core_fail_at_code(
            p, bad, ANL_DIAG_UNSUPPORTED, "TYPE",
            "128-bit integer types (i128/u128) are not supported");
      }
    }
  }
  return true;
}

static bool validate_instruction(anl_core_parser *p, const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len == 0 ||
      !is_atom(form->as.list.items[0])) {
    return core_fail(p, form, "instruction must be a list");
  }
  const anl_sexpr *head = form->as.list.items[0];
  if (atom_is(head, "let")) {
    if (form->as.list.len != 3) {
      return core_fail(p, form, "let must be (let %TEMP (OP ...))");
    }
    if (!is_temp_atom(form->as.list.items[1])) {
      return core_fail(p, form->as.list.items[1],
                       "let result must be a %TEMP atom");
    }
    if (!is_list(form->as.list.items[2])) {
      return core_fail(p, form->as.list.items[2],
                       "let right-hand side must be an instruction list");
    }
    return validate_op(p, form->as.list.items[2], true, true);
  }
  return validate_op(p, form, true, false);
}

static bool blocks_have_label(const anl_sexpr *blocks_form,
                              const anl_sexpr *label) {
  for (size_t i = 1; i < blocks_form->as.list.len; ++i) {
    const anl_sexpr *block = blocks_form->as.list.items[i];
    if (is_list(block) && block->as.list.len >= 2 &&
        atoms_equal(block->as.list.items[1], label)) {
      return true;
    }
  }
  return false;
}

static bool validate_target_label(anl_core_parser *p, const anl_sexpr *label,
                                  const anl_sexpr *blocks_form) {
  if (!is_block_label_atom(label)) {
    return core_fail(p, label, "expected a block label");
  }
  if (!blocks_have_label(blocks_form, label)) {
    return core_fail(p, label, "unknown block label");
  }
  return true;
}

static bool validate_terminator(anl_core_parser *p, const anl_sexpr *form,
                                const anl_sexpr *blocks_form) {
  if (!is_list(form) || form->as.list.len == 0 ||
      !is_atom(form->as.list.items[0])) {
    return core_fail(p, form, "expected a terminator");
  }
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];

  if (atom_is(head, "br")) {
    if (len != 2) {
      return core_fail(p, form, "br takes one block label");
    }
    return validate_target_label(p, items[1], blocks_form);
  }

  if (atom_is(head, "return")) {
    if (len > 2) {
      return core_fail(p, form, "return takes at most one value");
    }
    if (len == 2 && !is_temp_atom(items[1])) {
      return core_fail(p, items[1], "return value must be a %TEMP atom");
    }
    return true;
  }

  if (atom_is(head, "abort")) {
    if (len != 1) {
      return core_fail(p, form, "abort takes no arguments");
    }
    return true;
  }

  if (atom_is(head, "switch")) {
    if (len < 3 || !is_temp_atom(items[1])) {
      return core_fail(p, form,
                       "switch needs a %TEMP scrutinee and at least one branch");
    }
    bool seen_default = false;
    for (size_t i = 2; i < len; ++i) {
      const anl_sexpr *branch = items[i];
      if (!is_list(branch) || branch->as.list.len == 0 ||
          !is_atom(branch->as.list.items[0])) {
        return core_fail(p, branch, "switch branch must be a list");
      }
      const anl_sexpr *branch_head = branch->as.list.items[0];
      if (atom_is(branch_head, "case")) {
        if (seen_default) {
          return core_fail(p, branch, "default branch must be last");
        }
        if (branch->as.list.len != 3 || !is_atom(branch->as.list.items[1])) {
          return core_fail(p, branch, "case must be (case VALUE @LABEL)");
        }
        if (!validate_target_label(p, branch->as.list.items[2],
                                   blocks_form)) {
          return false;
        }
        continue;
      }
      if (atom_is(branch_head, "default")) {
        if (seen_default) {
          return core_fail(p, branch, "duplicate default branch");
        }
        if (branch->as.list.len != 2) {
          return core_fail(p, branch, "default must be (default @LABEL)");
        }
        if (!validate_target_label(p, branch->as.list.items[1],
                                   blocks_form)) {
          return false;
        }
        seen_default = true;
        continue;
      }
      return core_fail(p, branch_head, "unknown switch branch");
    }
    return true;
  }

  return core_fail(p, form, "unknown terminator");
}

static bool validate_blocks_field(anl_core_parser *p, const anl_sexpr *form) {
  if (!is_form(form, "blocks") || form->as.list.len < 2) {
    return core_fail(p, form, "blocks must contain at least one block");
  }
  const anl_sexpr **blocks = (const anl_sexpr **)form->as.list.items;

  for (size_t i = 1; i < form->as.list.len; ++i) {
    const anl_sexpr *block = blocks[i];
    if (!is_list(block) || block->as.list.len < 3 ||
        !atom_is(block->as.list.items[0], "block")) {
      return core_fail(p, block,
                       "block must be (block @LABEL INSTR... TERMINATOR)");
    }
    const anl_sexpr *label = block->as.list.items[1];
    if (!is_block_label_atom(label)) {
      return core_fail(p, label, "invalid block label");
    }
    if (i == 1 && !atom_is(label, "@entry")) {
      return core_fail(p, label, "first block must be @entry");
    }
    for (size_t j = 1; j < i; ++j) {
      const anl_sexpr *previous = blocks[j];
      if (atoms_equal(label, previous->as.list.items[1])) {
        return core_fail(p, label, "duplicate block label");
      }
    }
  }

  for (size_t i = 1; i < form->as.list.len; ++i) {
    const anl_sexpr *block = blocks[i];
    const anl_sexpr **items = (const anl_sexpr **)block->as.list.items;
    const size_t len = block->as.list.len;
    for (size_t j = 2; j + 1 < len; ++j) {
      if (!validate_instruction(p, items[j])) {
        return false;
      }
    }
    if (!validate_terminator(p, items[len - 1], form)) {
      return false;
    }
  }
  return true;
}

static bool validate_function(anl_core_parser *p, const anl_sexpr *fn,
                              bool is_import) {
  const anl_sexpr **items = (const anl_sexpr **)fn->as.list.items;
  const size_t len = fn->as.list.len;
  for (size_t i = 2; i < len; ++i) {
    if (core_trait_super_clause_item(items[i])) {
      return core_fail_at_code(p, items[i], ANL_DIAG_TYPE_INVALID, "TYPE",
                               "supertrait clause is only allowed in trait declarations");
    }
  }
  size_t pos = 2;
  const anl_sexpr *type_params_form = NULL;
  const anl_sexpr *params_inner = NULL;
  if (pos < len && is_form(items[pos], "type-params")) {
    type_params_form = items[pos];
    params_inner = validate_core_type_params_form(p, type_params_form);
    if (params_inner == NULL) return false;
    pos += 1;
  }
  const anl_sexpr *saved_type_params = p->cur_type_params;
  if (type_params_form != NULL) p->cur_type_params = params_inner;
  const anl_sexpr *bounds_form = NULL;
  if (pos < len && (is_form(items[pos], "bounds") ||
                    is_form(items[pos], "where"))) {
    bounds_form = items[pos];
    if (!validate_bounds_clause_vector(p, bounds_form)) {
      p->cur_type_params = saved_type_params;
      return false;
    }
    pos += 1;
  }
  if (pos < len && (is_form(items[pos], "bounds") ||
                    is_form(items[pos], "where"))) {
    p->cur_type_params = saved_type_params;
    return core_fail_at_code(
        p, items[pos], ANL_DIAG_TYPE_INVALID, "TYPE",
        "function cannot declare both bounds and where or duplicate clauses");
  }
  for (size_t i = 2; i < len; ++i) {
    const anl_sexpr *it = items[i];
    if (is_form(it, "type-params") && it != type_params_form) {
      p->cur_type_params = saved_type_params;
      return core_fail_at_code(
          p, it, ANL_DIAG_TYPE_INVALID, "TYPE",
          "type-params must appear immediately after the function name");
    }
    if ((is_form(it, "bounds") || is_form(it, "where")) &&
        it != bounds_form) {
      p->cur_type_params = saved_type_params;
      return core_fail_at_code(
          p, it, ANL_DIAG_TYPE_INVALID, "TYPE",
          "bounds/where must appear immediately after type-params");
    }
  }

  const anl_sexpr *regions_form = NULL;
  if (pos < len && is_form(items[pos], "regions")) {
    if (!validate_regions_field(p, items[pos])) {
      return false;
    }
    regions_form = items[pos];
    pos += 1;
  }

  while (pos < len && is_form(items[pos], "outlives")) {
    if (!validate_outlives_field(p, items[pos])) {
      return false;
    }
    pos += 1;
  }

  if (pos >= len || !is_form(items[pos], "params")) {
    return core_fail(p, fn, "expected (params ...) in function signature");
  }
  if (items[pos]->as.list.len > 0 &&
      !atom_is(items[pos]->as.list.items[0], "params")) {
    return core_fail(p, items[pos], "expected params");
  }
  const anl_sexpr *params_form = items[pos];
  if (!validate_binding_items(p, params_form, regions_form, NULL, false)) {
    return false;
  }
  pos += 1;

  if (pos >= len || !is_form(items[pos], "ret") ||
      items[pos]->as.list.len != 2) {
    return core_fail(p, fn, "expected (ret TYPE) in function signature");
  }
  if (!validate_type(p, items[pos]->as.list.items[1])) {
    return false;
  }
  pos += 1;

  if (pos >= len || !validate_effects_field(p, items[pos])) {
    if (!p->failed) {
      core_fail(p, fn, "expected (effects ...) in function signature");
    }
    return false;
  }
  pos += 1;

  if (pos < len && is_form(items[pos], "inline")) {
    if (items[pos]->as.list.len != 1) {
      return core_fail(p, items[pos], "inline annotation takes no arguments");
    }
    pos += 1;
  }

  if (pos < len && is_form(items[pos], "doc")) {
    if (items[pos]->as.list.len != 2 ||
        items[pos]->as.list.items[1]->kind != ANL_SEXPR_STRING) {
      return core_fail(p, items[pos], "doc must be (doc \"text\")");
    }
    pos += 1;
  }

  if (pos < len && is_form(items[pos], "safety")) {
    if (!validate_safety_field(p, items[pos])) {
      return false;
    }
    pos += 1;
  }

  if (pos < len && is_form(items[pos], "export")) {
    const anl_sexpr *form = items[pos];
    if (form->as.list.len != 2 || !atom_is(form->as.list.items[1], "c")) {
      return core_fail(p, form, "export must be (export c)");
    }
    if (params_inner != NULL) {
      const anl_sexpr *fname = items[1];
      core_fail_fmt(p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "generic function %.*s cannot be exported with (export c)",
                    (int)fname->as.atom.len, fname->as.atom.data);
      return false;
    }
    if (bounds_form != NULL) {
      const anl_sexpr *fname = items[1];
      core_fail_fmt(p, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "trait-bounded function %.*s cannot be exported with (export c)",
                    (int)fname->as.atom.len, fname->as.atom.data);
      return false;
    }
    const anl_sexpr *ret_form = NULL;
    for (size_t i = 2; i < len; ++i) {
      if (is_form(items[i], "ret") && items[i]->as.list.len == 2u) {
        ret_form = items[i];
        break;
      }
    }
    if (ret_form != NULL &&
        type_form_contains_dyn_core(ret_form->as.list.items[1])) {
      return core_fail_at_code(
          p, ret_form->as.list.items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
          "trait-object type is not allowed in C ABI signatures");
    }
    for (size_t i = 1; i < params_form->as.list.len; ++i) {
      const anl_sexpr *param = params_form->as.list.items[i];
      if (is_list(param) && param->as.list.len == 2u &&
          type_form_contains_dyn_core(param->as.list.items[1])) {
        return core_fail_at_code(
            p, param->as.list.items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
            "trait-object type is not allowed in C ABI signatures");
      }
    }
    pos += 1;
  }

  if (is_import) {
    if (pos != len) {
      return core_fail(p, fn, "unexpected field in imported function");
    }
    p->cur_type_params = saved_type_params;
    return true;
  }

  if (pos < len && is_form(items[pos], "locals")) {
    if (!validate_binding_items(p, items[pos], regions_form, params_form,
                                true)) {
      return false;
    }
    pos += 1;
  }

  if (pos >= len || !validate_blocks_field(p, items[pos])) {
    if (!p->failed) {
      core_fail(p, fn, "expected (blocks ...) in function definition");
    }
    return false;
  }
  pos += 1;

  if (pos != len) {
    return core_fail(p, items[pos], "unexpected field after function blocks");
  }
  p->cur_type_params = saved_type_params;
  return true;
}

static bool function_names_equal(const anl_sexpr *a, const anl_sexpr *b) {
  return is_list(a) && is_list(b) && a->as.list.len >= 2 &&
         b->as.list.len >= 2 &&
         atoms_equal(a->as.list.items[1], b->as.list.items[1]);
}

static bool section_has_function_name(const anl_sexpr *section,
                                      const anl_sexpr *name) {
  if (section == NULL) {
    return false;
  }
  for (size_t i = 1; i < section->as.list.len; ++i) {
    const anl_sexpr *fn = section->as.list.items[i];
    if (is_list(fn) && fn->as.list.len >= 2 &&
        atoms_equal(fn->as.list.items[1], name)) {
      return true;
    }
  }
  return false;
}

static bool validate_imports_section(anl_core_parser *p,
                                     const anl_sexpr *section) {
  if (!is_form(section, "imports")) {
    return core_fail(p, section, "expected (imports ...)");
  }
  p->imports_section = section;
  for (size_t i = 1; i < section->as.list.len; ++i) {
    const anl_sexpr *fn = section->as.list.items[i];
    if (!is_form(fn, "fn") || fn->as.list.len < 2 ||
        !is_ident_atom(fn->as.list.items[1])) {
      return core_fail(p, fn, "import must be (fn NAME ...)");
    }
    if (name_has_reserved_prefix_core(fn->as.list.items[1])) {
      return core_fail_fmt(p, fn->as.list.items[1],
                           ANL_DIAG_DUPLICATE_NAME, "NAME",
                           "name %.*s uses reserved prefix %s",
                           (int)fn->as.list.items[1]->as.atom.len,
                           fn->as.list.items[1]->as.atom.data,
                           reserved_prefix_name_core(fn->as.list.items[1]));
    }
    for (size_t j = 1; j < i; ++j) {
      const anl_sexpr *previous = section->as.list.items[j];
      if (atoms_equal(fn->as.list.items[1], previous->as.list.items[1])) {
        return core_fail(p, fn->as.list.items[1],
                         "duplicate imported function name");
      }
    }
    if (!validate_function(p, fn, true)) {
      return false;
    }
  }
  return true;
}

static bool validate_functions_section(anl_core_parser *p,
                                       const anl_sexpr *section,
                                       const anl_sexpr *imports_section) {
  if (!is_form(section, "functions") || section->as.list.len < 2) {
    return core_fail(p, section, "functions must contain at least one fn");
  }
  p->imports_section = imports_section;
  p->functions_section = section;
  for (size_t i = 1; i < section->as.list.len; ++i) {
    const anl_sexpr *fn = section->as.list.items[i];
    if (!is_form(fn, "fn") || fn->as.list.len < 2 ||
        !is_ident_atom(fn->as.list.items[1])) {
      return core_fail(p, fn, "function must be (fn NAME ...)");
    }
    const anl_sexpr *name = fn->as.list.items[1];
    if (name_has_reserved_prefix_core(name)) {
      return core_fail_fmt(p, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                           "name %.*s uses reserved prefix %s",
                           (int)name->as.atom.len, name->as.atom.data,
                           reserved_prefix_name_core(name));
    }
    if (section_has_function_name(imports_section, name)) {
      return core_fail(p, name, "function name collides with import");
    }
    for (size_t j = 1; j < i; ++j) {
      const anl_sexpr *previous = section->as.list.items[j];
      if (function_names_equal(fn, previous)) {
        return core_fail(p, name, "duplicate function name");
      }
    }
    if (!validate_function(p, fn, false)) {
      return false;
    }
  }
  return true;
}

static bool validate_module(anl_core_parser *p, anl_sexpr *root,
                            anl_core_module *module) {
  if (!is_list(root) || root->as.list.len < 4) {
    return core_fail(p, root, "expected (anlir 1 (module ...) ...)");
  }
  p->root = root;
  anl_sexpr **items = root->as.list.items;
  const size_t len = root->as.list.len;

  if (!atom_is(items[0], "anlir") || !atom_is(items[1], "1")) {
    return core_fail(p, root, "expected (anlir 1 ...)");
  }
  for (size_t i = 2; i < len; ++i) {
    if (is_form(items[i], "var") || is_form(items[i], "global") ||
        is_form(items[i], "static") || is_form(items[i], "mutable")) {
      return core_fail_at_code(
          p, items[i], ANL_DIAG_UNSUPPORTED, "ANL",
          "mutable global declarations are not supported in AnLang 1.x");
    }
  }
  size_t pos = 2;
  const anl_sexpr *raw_types = NULL;
  for (size_t i = 2; i < len; ++i) {
    if (is_form(items[i], "types")) {
      raw_types = items[i];
      break;
    }
  }
  p->types_section = raw_types;
  for (size_t i = 2; i < len; ++i) {
    if (is_form(items[i], "functions") && p->functions_section == NULL) {
      p->functions_section = items[i];
    }
    if (is_form(items[i], "imports") && p->imports_section == NULL) {
      p->imports_section = items[i];
    }
  }
  for (size_t i = 2; i < len; ++i) {
    if (is_form(items[i], "where")) {
      return core_fail_at_code(p, items[i], ANL_DIAG_UNSUPPORTED, "TYPE",
                               "where clauses are not supported in this version");
    }
    if (core_trait_super_clause_item(items[i])) {
      return core_fail_at_code(p, items[i], ANL_DIAG_TYPE_INVALID, "TYPE",
                               "supertrait clause is only allowed in trait declarations");
    }
    if (is_form(items[i], "trait")) {
      if (!validate_trait_decl(p, items[i])) return false;
    } else if (is_form(items[i], "types")) {
      for (size_t j = 1; j < items[i]->as.list.len; ++j) {
        const anl_sexpr *sub = items[i]->as.list.items[j];
        if (is_form(sub, "where")) {
          return core_fail_at_code(p, sub, ANL_DIAG_UNSUPPORTED, "TYPE",
                                   "where clauses are not supported in this version");
        }
        if (is_form(sub, "trait")) {
          if (!validate_trait_decl(p, sub)) return false;
        }
      }
    }
  }
  if (!validate_trait_supertraits(p)) return false;
  for (size_t i = 2; i < len; ++i) {
    if (is_form(items[i], "impl")) {
      if (!validate_impl_block(p, items[i])) return false;
    } else if (is_form(items[i], "types")) {
      for (size_t j = 1; j < items[i]->as.list.len; ++j) {
        const anl_sexpr *sub = items[i]->as.list.items[j];
        if (is_form(sub, "impl")) {
          if (!validate_impl_block(p, sub)) return false;
        }
      }
    }
  }

  if (pos >= len || !is_form(items[pos], "module") ||
      items[pos]->as.list.len != 2 ||
      !is_qname_atom(items[pos]->as.list.items[1])) {
    return core_fail(p, pos < len ? items[pos] : root,
                     "expected (module ID) with a qualified name");
  }
  module->span = root->span;
  module->id = items[pos]->as.list.items[1]->as.atom.data;
  module->id_len = items[pos]->as.list.items[1]->as.atom.len;
  pos += 1;
  while (pos < len && (is_form(items[pos], "trait") ||
                       is_form(items[pos], "impl"))) {
    pos += 1;
  }

  if (pos < len && is_form(items[pos], "types")) {
    if (!validate_types_section(p, items[pos])) {
      return false;
    }
    module->types = items[pos];
    pos += 1;
  }
  while (pos < len && (is_form(items[pos], "trait") ||
                       is_form(items[pos], "impl"))) {
    pos += 1;
  }

  if (pos < len && is_form(items[pos], "imports")) {
    if (!validate_imports_section(p, items[pos])) {
      return false;
    }
    module->imports = items[pos];
    pos += 1;
  }
  while (pos < len && (is_form(items[pos], "trait") ||
                       is_form(items[pos], "impl"))) {
    pos += 1;
  }

  if (pos >= len || !is_form(items[pos], "functions")) {
    return core_fail(p, pos < len ? items[pos] : root,
                     "expected (functions ...) section");
  }
  if (!validate_functions_section(p, items[pos], module->imports)) {
    return false;
  }
  module->functions = items[pos];
  pos += 1;
  while (pos < len && (is_form(items[pos], "trait") ||
                       is_form(items[pos], "impl"))) {
    pos += 1;
  }

  if (pos != len) {
    return core_fail(p, items[pos], "unexpected top-level field");
  }
  if (p->dyn_gate_expr != NULL) {
    switch (p->dyn_gate_kind) {
      case CORE_DYN_GATE_TYPE:
        return core_fail_at_code(p, p->dyn_gate_expr, ANL_DIAG_UNKNOWN_NAME,
                                 "NAME", "unknown type dyn");
      case CORE_DYN_GATE_METHOD:
        return core_fail_at_code(p, p->dyn_gate_expr,
                                 ANL_DIAG_TYPE_INVALID, "ANL",
                                 "unknown expression form");
      case CORE_DYN_GATE_NONE:
      default:
        break;
    }
  }
  /* Normalize trait/impl declarations out of the types section. */
  if (raw_types != NULL) {
    size_t type_count = 0;
    for (size_t i = 1; i < raw_types->as.list.len; ++i) {
      if (is_form(raw_types->as.list.items[i], "type")) type_count += 1u;
    }
    if (type_count > 0u) {
      const anl_sexpr **arr = (const anl_sexpr **)anl_arena_alloc(
          p->arena, (type_count + 1u) * sizeof(*arr),
          _Alignof(const anl_sexpr *));
      if (arr == NULL) {
        p->oom = true;
        p->failed = true;
        return false;
      }
      arr[0] = raw_types->as.list.items[0];
      size_t at = 1u;
      for (size_t i = 1; i < raw_types->as.list.len; ++i) {
        if (is_form(raw_types->as.list.items[i], "type")) {
          arr[at++] = raw_types->as.list.items[i];
        }
      }
      module->types = core_new_list(p, arr, at, raw_types->span);
      if (module->types == NULL) return false;
    } else {
      module->types = NULL;
    }
  }
  if (p->trait_decl_count > 0u) {
    const anl_sexpr **arr = (const anl_sexpr **)anl_arena_alloc(
        p->arena, (p->trait_decl_count + 1u) * sizeof(*arr),
        _Alignof(const anl_sexpr *));
    if (arr == NULL) { p->oom = true; p->failed = true; return false; }
    arr[0] = core_new_atom(p, "traits", 6u, root->span);
    if (arr[0] == NULL) return false;
    for (size_t i = 0; i < p->trait_decl_count; ++i) {
      arr[i + 1u] = p->trait_decls[i];
    }
    module->traits = core_new_list(p, arr, p->trait_decl_count + 1u,
                                   root->span);
    if (module->traits == NULL) return false;
  }
  if (p->impl_decl_count > 0u) {
    const anl_sexpr **arr = (const anl_sexpr **)anl_arena_alloc(
        p->arena, (p->impl_decl_count + 1u) * sizeof(*arr),
        _Alignof(const anl_sexpr *));
    if (arr == NULL) { p->oom = true; p->failed = true; return false; }
    arr[0] = core_new_atom(p, "impls", 5u, root->span);
    if (arr[0] == NULL) return false;
    for (size_t i = 0; i < p->impl_decl_count; ++i) {
      arr[i + 1u] = p->impl_decls[i];
    }
    module->impls = core_new_list(p, arr, p->impl_decl_count + 1u,
                                  root->span);
    if (module->impls == NULL) return false;
  }
  return true;
}

anl_status anl_core_parse(anl_arena *arena, const char *source, size_t length,
                        anl_core_module *out, anl_diag_list *diags) {
  if (arena == NULL || source == NULL || out == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  out->span.start = 0;
  out->span.end = 0;
  out->id = NULL;
  out->id_len = 0;
  out->types = NULL;
  out->imports = NULL;
  out->functions = NULL;
  out->traits = NULL;
  out->impls = NULL;

  anl_sexpr *root = NULL;
  anl_status status = anl_sexpr_parse(arena, source, length, &root, diags);
  if (status != ANL_OK) {
    return status;
  }

  anl_core_parser parser;
  memset(&parser, 0, sizeof(parser));
  parser.arena = arena;
  parser.diags = diags;

  anl_core_module module;
  module.span.start = 0;
  module.span.end = 0;
  module.id = NULL;
  module.id_len = 0;
  module.types = NULL;
  module.imports = NULL;
  module.functions = NULL;
  module.traits = NULL;
  module.impls = NULL;

  if (!validate_module(&parser, root, &module)) {
    return parser.oom ? ANL_ERR_OOM : ANL_ERR_FORMAT;
  }
  *out = module;
  return ANL_OK;
}
