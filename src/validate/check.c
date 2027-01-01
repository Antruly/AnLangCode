#include "anlangc/check.h"
#include "anlangc/checked.h"
#include "anlangc/buf.h"
#include "anlangc/layout.h"

#include "semantic.h"

#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct anl_gen_text anl_gen_text;

typedef struct anl_gen_instance {
  bool is_type;
  bool generated;
  const anl_sexpr *name;
  const anl_sexpr *decl;
  const anl_sexpr *tpl_decl;
  const anl_sexpr *tpl_name;
  const anl_sexpr *tpl_params;
  const anl_sexpr **args;
  const anl_gen_text *arg_texts;
  const char *region_shape;
  size_t region_shape_len;
  size_t arg_count;
  size_t *arg_sizes;
  char *display;
  char *short_display;
  size_t depth;
  struct anl_gen_instance *parent;
} anl_gen_instance;

/* Original parsed module retained for structural lookup of generic templates
 * during concrete checking (monomorphization elides template declarations). */
static _Thread_local const anl_core_module *check_original_module = NULL;

static bool is_list(const anl_sexpr *expr) {
  return expr != NULL && expr->kind == ANL_SEXPR_LIST;
}

static bool is_atom(const anl_sexpr *expr) {
  return expr != NULL && expr->kind == ANL_SEXPR_ATOM;
}

static bool is_string(const anl_sexpr *expr) {
  return expr != NULL && expr->kind == ANL_SEXPR_STRING;
}

static bool atom_is(const anl_sexpr *expr, const char *text) {
  if (!is_atom(expr)) {
    return false;
  }
  const size_t length = strlen(text);
  return expr->as.atom.len == length &&
         memcmp(expr->as.atom.data, text, length) == 0;
}

static bool atoms_equal(const anl_sexpr *a, const anl_sexpr *b) {
  return is_atom(a) && is_atom(b) && a->as.atom.len == b->as.atom.len &&
         memcmp(a->as.atom.data, b->as.atom.data, a->as.atom.len) == 0;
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

static bool is_type_symbol_atom(const anl_sexpr *expr) {
  if (!is_atom(expr) || expr->as.atom.len == 0) {
    return false;
  }
  const char *text = expr->as.atom.data;
  const size_t len = expr->as.atom.len;
  unsigned char first = (unsigned char)text[0];
  if (!(is_lower(first) || (first >= 'A' && first <= 'Z') || first == '_')) {
    return false;
  }
  for (size_t i = 1; i < len; ++i) {
    unsigned char c = (unsigned char)text[i];
    if (!(is_lower(c) || (c >= 'A' && c <= 'Z') || is_digit(c) ||
          c == '_' || c == '.')) {
      return false;
    }
  }
  return true;
}

/* Compiler-generated monomorphization symbols live in the reserved
 * anl_mono_ namespace and may contain escaped uppercase hex digits. */
static bool is_generated_symbol_atom(const anl_sexpr *expr) {
  if (!is_atom(expr) || expr->as.atom.len < 9u) {
    return false;
  }
  bool mono = memcmp(expr->as.atom.data, "anl_mono_", 9u) == 0;
  bool impl = expr->as.atom.len >= 9u &&
              memcmp(expr->as.atom.data, "anl_impl_", 9u) == 0;
  if (!mono && !impl) {
    return false;
  }
  for (size_t i = 9u; i < expr->as.atom.len; ++i) {
    unsigned char c = (unsigned char)expr->as.atom.data[i];
    if (!is_lower(c) && !is_digit(c) && c != '_' &&
        !(c >= 'A' && c <= 'Z')) {
      return false;
    }
  }
  return true;
}

static bool is_qname_atom(const anl_sexpr *expr) {
  if (!is_atom(expr) || expr->as.atom.len == 0) {
    return false;
  }
  const char *text = expr->as.atom.data;
  const size_t len = expr->as.atom.len;
  size_t start = 0;
  for (size_t i = 0; i <= len; ++i) {
    if (i == len || text[i] == '.') {
      if (!is_ident_n(text + start, i - start)) {
        return false;
      }
      start = i + 1;
    }
  }
  return true;
}

static bool is_sigil_ident(const anl_sexpr *expr, char sigil) {
  return is_atom(expr) && expr->as.atom.len >= 2 &&
         expr->as.atom.data[0] == sigil &&
         is_ident_n(expr->as.atom.data + 1, expr->as.atom.len - 1);
}

static bool is_temp_atom(const anl_sexpr *expr) {
  if (!is_atom(expr) || expr->as.atom.len < 2 ||
      expr->as.atom.data[0] != '%') {
    return false;
  }
  for (size_t i = 1; i < expr->as.atom.len; ++i) {
    if (!is_digit((unsigned char)expr->as.atom.data[i])) {
      return false;
    }
  }
  return true;
}

static bool parse_unsigned_atom(const anl_sexpr *expr, size_t *out) {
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
  *out = value;
  return true;
}

static bool chk_fail(anl_type_checker *chk, const anl_sexpr *at,
                     anl_diag_code code, const char *rule,
                     const char *message) {
  if (!chk->failed && chk->diags != NULL) {
    anl_diag diag = {.code = code,
                    .rule = rule,
                    .node = (size_t)-1,
                    .span = at->span,
                    .message = message};
    if (!anl_diag_list_push(chk->diags, diag)) {
      chk->oom = true;
    }
  }
  chk->failed = true;
  return false;
}

static void chk_oom(anl_type_checker *chk);

static bool chk_fail_fmt(anl_type_checker *chk, const anl_sexpr *at,
                         anl_diag_code code, const char *rule,
                         const char *fmt, ...) {
  char tmp[512];
  va_list args;
  va_start(args, fmt);
  int written = vsnprintf(tmp, sizeof(tmp), fmt, args);
  va_end(args);
  if (written < 0) written = 0;
  if ((size_t)written >= sizeof(tmp)) written = (int)sizeof(tmp) - 1;
  char *copy = (char *)anl_arena_alloc(chk->arena, (size_t)written + 1u, 1);
  if (copy == NULL) {
    chk_oom(chk);
    return false;
  }
  memcpy(copy, tmp, (size_t)written);
  copy[written] = '\0';
  return chk_fail(chk, at, code, rule, copy);
}

static void chk_oom(anl_type_checker *chk) {
  chk->failed = true;
  chk->oom = true;
}

static void *chk_alloc(anl_type_checker *chk, size_t count, size_t size,
                       size_t alignment) {
  size_t bytes = 0;
  if (!anl_size_mul(count, size, &bytes)) {
    chk_oom(chk);
    return NULL;
  }
  if (bytes == 0) {
    bytes = 1;
  }
  void *memory = anl_arena_alloc(chk->arena, bytes, alignment);
  if (memory == NULL) {
    chk_oom(chk);
    return NULL;
  }
  return memory;
}

static anl_sem_type *type_new(anl_type_checker *chk, anl_sem_kind kind) {
  anl_sem_type *type =
      (anl_sem_type *)anl_arena_alloc(chk->arena, sizeof(anl_sem_type),
                                    _Alignof(anl_sem_type));
  if (type == NULL) {
    chk_oom(chk);
    return NULL;
  }
  memset(type, 0, sizeof(*type));
  type->kind = kind;
  return type;
}

static anl_sem_type *type_basic(anl_type_checker *chk, anl_sem_kind kind,
                               unsigned bits, bool is_signed) {
  anl_sem_type *type = type_new(chk, kind);
  if (type != NULL) {
    type->bits = bits;
    type->is_signed = is_signed;
  }
  return type;
}

static anl_sem_type *type_dyn(anl_type_checker *chk,
                              const anl_sexpr *trait_name) {
  anl_sem_type *type = type_new(chk, ANL_SEM_DYN);
  if (type != NULL) {
    type->dyn_trait = trait_name;
  }
  return type;
}

static anl_sem_type *type_wrapped(anl_type_checker *chk, anl_sem_kind kind,
                                 anl_sem_type *inner) {
  anl_sem_type *type = type_new(chk, kind);
  if (type != NULL) {
    type->inner = inner;
  }
  return type;
}

static anl_sem_type *type_array(anl_type_checker *chk, anl_sem_type *element,
                               size_t length) {
  anl_sem_type *type = type_new(chk, ANL_SEM_ARRAY);
  if (type != NULL) {
    type->element = element;
    type->length = length;
  }
  return type;
}

static anl_sem_type *type_region_ref(anl_type_checker *chk, anl_sem_kind kind,
                                    const anl_sexpr *region,
                                    anl_sem_type *inner) {
  anl_sem_type *type = type_new(chk, kind);
  if (type != NULL) {
    type->region = region;
    type->inner = inner;
  }
  return type;
}

static anl_sem_type *type_named(anl_type_checker *chk, anl_named_type *named) {
  anl_sem_type *type = type_new(chk, ANL_SEM_NAMED);
  if (type != NULL) {
    type->named = named;
  }
  return type;
}

static anl_sem_type *type_library(anl_type_checker *chk, const anl_sexpr *region,
                                 const char *name, size_t name_len) {
  anl_sem_type *type = type_new(chk, ANL_SEM_LIBRARY);
  if (type != NULL) {
    type->region = region;
    type->library_name = name;
    type->library_name_len = name_len;
  }
  return type;
}

static anl_sem_type *type_extern_fn(anl_type_checker *chk,
                                   const anl_sexpr *region,
                                   const anl_ffi_function *ffi_fn) {
  anl_sem_type *type = type_new(chk, ANL_SEM_EXTERN_FN);
  if (type != NULL) {
    type->region = region;
    type->ffi_fn = ffi_fn;
  }
  return type;
}

static anl_sem_type *type_ffi_agg(anl_type_checker *chk,
                                 const anl_ffi_type_desc *desc, size_t size,
                                 size_t align) {
  anl_sem_type *type = type_new(chk, ANL_SEM_FFI_AGG);
  if (type != NULL) {
    type->ffi_desc = desc;
    type->ffi_size = size;
    type->ffi_align = align;
  }
  return type;
}

static anl_sem_type *type_callback_fn(anl_type_checker *chk,
                                     const anl_fn_entry *entry) {
  anl_sem_type *type = type_new(chk, ANL_SEM_CALLBACK_FN);
  if (type != NULL) {
    type->callback_fn = entry;
  }
  return type;
}

static anl_sem_type *type_fn(anl_type_checker *chk, anl_sem_type **params,
                             size_t param_count, anl_sem_type *ret,
                             unsigned effects) {
  anl_sem_type *type = type_new(chk, ANL_SEM_FN);
  if (type != NULL) {
    type->fn_params = params;
    type->fn_param_count = param_count;
    type->fn_ret = ret;
    type->fn_effects = effects;
  }
  return type;
}

static bool type_equal(const anl_sem_type *a, const anl_sem_type *b);

static anl_sem_type *type_closure(anl_type_checker *chk,
                                  anl_sem_type **params, size_t param_count,
                                  anl_sem_type *ret, unsigned effects,
                                  anl_sem_capture *captures,
                                  size_t capture_count,
                                  const anl_sexpr **regions,
                                  size_t region_count, bool unsafe) {
  anl_sem_type *type = type_new(chk, ANL_SEM_CLOSURE);
  if (type != NULL) {
    type->fn_params = params;
    type->fn_param_count = param_count;
    type->fn_ret = ret;
    type->fn_effects = effects;
    type->fn_unsafe = unsafe;
    type->captures = captures;
    type->capture_count = capture_count;
    type->closure_regions = regions;
    type->closure_region_count = region_count;
  }
  return type;
}

static anl_sem_type *type_capture_env(anl_type_checker *chk,
                                      anl_sem_capture *captures,
                                      size_t capture_count) {
  anl_sem_type *type = type_new(chk, ANL_SEM_CAPTURE_ENV);
  if (type != NULL) {
    type->captures = captures;
    type->capture_count = capture_count;
  }
  return type;
}

static size_t type_region_index(const anl_sem_type *type,
                                const anl_sexpr *region) {
  if (type == NULL || region == NULL || type->closure_regions == NULL) {
    return (size_t)-1;
  }
  for (size_t i = 0; i < type->closure_region_count; ++i) {
    if (atoms_equal(type->closure_regions[i], region)) return i;
  }
  return (size_t)-1;
}

static bool capture_region_equal(const anl_sem_type *a,
                                 const anl_sem_capture *ac,
                                 const anl_sem_type *b,
                                 const anl_sem_capture *bc,
                                 bool alpha) {
  if (ac->region == NULL || bc->region == NULL) {
    return ac->region == NULL && bc->region == NULL;
  }
  if (!alpha) return atoms_equal(ac->region, bc->region);
  const size_t ai = type_region_index(a, ac->region);
  const size_t bi = type_region_index(b, bc->region);
  if (ai != (size_t)-1 || bi != (size_t)-1) {
    return ai != (size_t)-1 && bi != (size_t)-1 && ai == bi;
  }
  return atoms_equal(ac->region, bc->region);
}

static bool capture_equal(const anl_sem_type *a, const anl_sem_capture *ac,
                          const anl_sem_type *b, const anl_sem_capture *bc,
                          bool alpha) {
  if (ac->kind != bc->kind || !type_equal(ac->type, bc->type)) return false;
  return capture_region_equal(a, ac, b, bc, alpha);
}

static bool type_equal(const anl_sem_type *a, const anl_sem_type *b) {
  if (a == b) {
    return true;
  }
  if (a == NULL || b == NULL || a->kind != b->kind) {
    return false;
  }
  switch (a->kind) {
    case ANL_SEM_UNIT:
    case ANL_SEM_BOOL:
    case ANL_SEM_STRING:
    case ANL_SEM_REGION_TOKEN:
      return true;
    case ANL_SEM_INT:
      return a->bits == b->bits && a->is_signed == b->is_signed;
    case ANL_SEM_FLOAT:
      return a->bits == b->bits;
    case ANL_SEM_NAMED:
      return a->named == b->named;
    case ANL_SEM_ARRAY:
      return a->length == b->length && type_equal(a->element, b->element);
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_RESULT:
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      return type_equal(a->inner, b->inner);
    case ANL_SEM_REF:
    case ANL_SEM_REF_MUT:
    case ANL_SEM_SLICE:
    case ANL_SEM_SLICE_MUT:
      return atoms_equal(a->region, b->region) &&
             type_equal(a->inner, b->inner);
    case ANL_SEM_LIBRARY:
      return atoms_equal(a->region, b->region) &&
             a->library_name_len == b->library_name_len &&
             memcmp(a->library_name, b->library_name,
                    a->library_name_len) == 0;
    case ANL_SEM_EXTERN_FN:
      return atoms_equal(a->region, b->region) && a->ffi_fn == b->ffi_fn;
    case ANL_SEM_FFI_AGG:
      return a->ffi_desc == b->ffi_desc && a->ffi_size == b->ffi_size &&
             a->ffi_align == b->ffi_align;
    case ANL_SEM_CALLBACK_FN:
      return a->callback_fn == b->callback_fn;
    case ANL_SEM_VECTOR:
      return a->bits == b->bits;
    case ANL_SEM_DYN:
      return atoms_equal(a->dyn_trait, b->dyn_trait);
    case ANL_SEM_FN: {
      if (a->fn_param_count != b->fn_param_count ||
          a->fn_effects != b->fn_effects ||
          !type_equal(a->fn_ret, b->fn_ret)) {
        return false;
      }
      for (size_t i = 0; i < a->fn_param_count; ++i) {
        if (!type_equal(a->fn_params[i], b->fn_params[i])) {
          return false;
        }
      }
      return true;
    }
    case ANL_SEM_CLOSURE:
    case ANL_SEM_CAPTURE_ENV: {
      if (a->kind == ANL_SEM_CLOSURE &&
          (a->fn_param_count != b->fn_param_count ||
           a->fn_effects != b->fn_effects ||
           a->fn_unsafe != b->fn_unsafe ||
           !type_equal(a->fn_ret, b->fn_ret))) {
        return false;
      }
      if (a->kind == ANL_SEM_CLOSURE) {
        for (size_t i = 0; i < a->fn_param_count; ++i) {
          if (!type_equal(a->fn_params[i], b->fn_params[i])) {
            return false;
          }
        }
      }
      if (a->capture_count != b->capture_count) {
        return false;
      }
      const bool alpha = a->kind == ANL_SEM_CLOSURE;
      if (alpha && a->closure_region_count != b->closure_region_count) {
        return false;
      }
      for (size_t i = 0; i < a->capture_count; ++i) {
        if (!capture_equal(a, &a->captures[i], b, &b->captures[i], alpha)) {
          return false;
        }
      }
      return true;
    }
  }
  return false;
}

static bool type_is_integer(const anl_sem_type *type) {
  return type != NULL && type->kind == ANL_SEM_INT;
}

static bool type_is_bool(const anl_sem_type *type) {
  return type != NULL && type->kind == ANL_SEM_BOOL;
}

static bool type_is_float(const anl_sem_type *type) {
  return type != NULL && type->kind == ANL_SEM_FLOAT;
}

static bool type_is_numeric(const anl_sem_type *type) {
  return type_is_integer(type) || type_is_float(type);
}

static bool type_is_copy(const anl_sem_type *type) {
  if (type == NULL) {
    return false;
  }
  switch (type->kind) {
    case ANL_SEM_UNIT:
    case ANL_SEM_BOOL:
    case ANL_SEM_INT:
    case ANL_SEM_FLOAT:
    case ANL_SEM_STRING:
    case ANL_SEM_REF:
    case ANL_SEM_SLICE:
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
    case ANL_SEM_VECTOR:
      return true;
    case ANL_SEM_FN:
      return !type->fn_linear;
    case ANL_SEM_CAPTURE_ENV:
      return true;
    case ANL_SEM_CLOSURE:
    default:
      return false;
  }
}

static unsigned type_bit_width(const anl_sem_type *type) {
  if (type == NULL) {
    return 0;
  }
  if (type->kind == ANL_SEM_INT || type->kind == ANL_SEM_FLOAT) {
    return type->bits;
  }
  return 0;
}

static bool abi_compatible_core_type(const anl_sem_type *type) {
  if (type == NULL) {
    return false;
  }
  switch (type->kind) {
    case ANL_SEM_UNIT:
    case ANL_SEM_BOOL:
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
    case ANL_SEM_FFI_AGG:
    case ANL_SEM_CALLBACK_FN:
      return true;
    case ANL_SEM_INT:
      return type->bits == 8 || type->bits == 16 || type->bits == 32 ||
             type->bits == 64;
    case ANL_SEM_FLOAT:
      return type->bits == 32 || type->bits == 64;
    default:
      return false;
  }
}

static bool function_exported_c(const anl_sexpr *fn) {
  if (!is_list(fn)) {
    return false;
  }
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *field = fn->as.list.items[i];
    if (is_form(field, "export") && field->as.list.len == 2 &&
        atom_is(field->as.list.items[1], "c")) {
      return true;
    }
  }
  return false;
}

static bool function_is_unsafe(const anl_sexpr *fn) {
  return anl_decl_is_unsafe(fn);
}

static const anl_sexpr *find_fn_field(const anl_sexpr *fn, const char *name) {
  if (!is_list(fn)) {
    return NULL;
  }
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *item = fn->as.list.items[i];
    if (is_form(item, name)) {
      return item;
    }
  }
  return NULL;
}

static const anl_sexpr *chk_find_trait_decl(anl_type_checker *chk,
                                            const anl_sexpr *name) {
  if (!is_atom(name)) return NULL;
  const anl_core_module *module = chk->module;
  if (module == NULL || module->traits == NULL ||
      !is_list(module->traits)) {
    return NULL;
  }
  for (size_t i = 1; i < module->traits->as.list.len; ++i) {
    const anl_sexpr *decl = module->traits->as.list.items[i];
    if (is_form(decl, "trait") && decl->as.list.len >= 3u &&
        atoms_equal(decl->as.list.items[1], name)) {
      return decl;
    }
  }
  return NULL;
}

static const anl_sexpr *chk_trait_find_method(const anl_sexpr *trait,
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

static bool chk_type_mentions_self(const anl_sexpr *t) {
  if (is_atom(t)) return atom_is(t, "Self");
  if (!is_list(t)) return false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (chk_type_mentions_self(t->as.list.items[i])) return true;
  }
  return false;
}

static bool chk_trait_object_problem(anl_type_checker *chk,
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
    if (is_form(item, "supertrait") || is_form(item, "supertraits")) {
      for (size_t j = 1; j < item->as.list.len; ++j) {
        const anl_sexpr *sup = item->as.list.items[j];
        if (!is_atom(sup)) continue;
        const anl_sexpr *parent = chk_find_trait_decl(chk, sup);
        if (parent == NULL) continue;
        char inner[512];
        inner[0] = '\0';
        if (!chk_trait_object_problem(chk, parent, sup, visited,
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
    const anl_sexpr *params = find_fn_field(item, "params");
    if (params != NULL && is_list(params)) {
      for (size_t pi = 1; pi < params->as.list.len; ++pi) {
        const anl_sexpr *param = params->as.list.items[pi];
        if (!is_list(param) || param->as.list.len != 2u) continue;
        const anl_sexpr *pt = param->as.list.items[1];
        if (!chk_type_mentions_self(pt)) continue;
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
    const anl_sexpr *ret = find_fn_field(item, "ret");
    if (ret != NULL && is_list(ret) && ret->as.list.len == 2u &&
        chk_type_mentions_self(ret->as.list.items[1])) {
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

static bool chk_require_trait_object_safe(anl_type_checker *chk,
                                          const anl_sexpr *trait_name,
                                          const anl_sexpr *trait,
                                          const anl_sexpr *at) {
  char msg[512];
  msg[0] = '\0';
  const anl_sexpr *visited[32];
  size_t visited_count = 0;
  if (chk_trait_object_problem(chk, trait, trait_name, visited,
                               &visited_count, msg, sizeof(msg))) {
    return true;
  }
  return chk_fail_fmt(chk, at, ANL_DIAG_E_TRAIT_OBJECT, "TYPE", "%s", msg);
}

static anl_named_type *find_named_type(anl_type_checker *chk,
                                      const anl_sexpr *name) {
  for (anl_named_type *named = chk->named_types; named != NULL;
       named = named->next) {
    if (atoms_equal(named->name, name)) {
      return named;
    }
  }
  return NULL;
}

static anl_fn_entry *find_function(anl_type_checker *chk, const anl_sexpr *name) {
  for (anl_fn_entry *entry = chk->functions; entry != NULL;
       entry = entry->next) {
    if (atoms_equal(entry->name, name)) {
      return entry;
    }
  }
  return NULL;
}

static bool region_name_known(const anl_region_scope *scope,
                              const anl_sexpr *name) {
  if (atom_is(name, "frame") || atom_is(name, "static")) {
    return true;
  }
  if (scope == NULL) {
    return true;
  }
  if (scope->regions_form != NULL) {
    for (size_t i = 1; i < scope->regions_form->as.list.len; ++i) {
      if (atoms_equal(scope->regions_form->as.list.items[i], name)) {
        return true;
      }
    }
  }
  for (const anl_region_binding *binding = scope->extra; binding != NULL;
       binding = binding->next) {
    if (atoms_equal(binding->name, name)) {
      return true;
    }
  }
  return false;
}

static bool is_128bit_int_type_atom_chk(const anl_sexpr *atom) {
  return atom_is(atom, "i128") || atom_is(atom, "u128");
}

static bool primitive_type_for_atom(anl_type_checker *chk,
                                    const anl_sexpr *atom,
                                    anl_sem_type **out) {
  if (is_128bit_int_type_atom_chk(atom)) {
    return chk_fail(chk, atom, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "128-bit integer types (i128/u128) are not supported");
  }
  static const struct {
    const char *name;
    anl_sem_kind kind;
    unsigned bits;
    bool is_signed;
  } primitives[] = {
      {"unit", ANL_SEM_UNIT, 0, false},
      {"bool", ANL_SEM_BOOL, 0, false},
      {"i8", ANL_SEM_INT, 8, true},
      {"i16", ANL_SEM_INT, 16, true},
      {"i32", ANL_SEM_INT, 32, true},
      {"i64", ANL_SEM_INT, 64, true},
      {"u8", ANL_SEM_INT, 8, false},
      {"u16", ANL_SEM_INT, 16, false},
      {"u32", ANL_SEM_INT, 32, false},
      {"u64", ANL_SEM_INT, 64, false},
      {"f32", ANL_SEM_FLOAT, 32, false},
      {"f64", ANL_SEM_FLOAT, 64, false},
      {"string", ANL_SEM_STRING, 0, false},
      {"u8x16", ANL_SEM_VECTOR, 128, false},
      {"u8x32", ANL_SEM_VECTOR, 256, false},
      {"region-token", ANL_SEM_REGION_TOKEN, 0, false},
  };
  const size_t count = sizeof(primitives) / sizeof(primitives[0]);
  for (size_t i = 0; i < count; ++i) {
    if (atom_is(atom, primitives[i].name)) {
      anl_sem_type *type = type_basic(chk, primitives[i].kind,
                                     primitives[i].bits,
                                     primitives[i].is_signed);
      if (type == NULL) {
        return false;
      }
      *out = type;
      return true;
    }
  }
  return false;
}

static bool resolve_type(anl_type_checker *chk, const anl_sexpr *expr,
                         const anl_region_scope *scope, anl_sem_type **out);

static bool type_is_shareable_rec(anl_type_checker *chk,
                                  const anl_sem_type *type,
                                  const anl_named_type **visited,
                                  size_t depth) {
  if (type == NULL || depth > 16) {
    return false;
  }
  switch (type->kind) {
    case ANL_SEM_UNIT:
    case ANL_SEM_BOOL:
    case ANL_SEM_INT:
    case ANL_SEM_FLOAT:
    case ANL_SEM_STRING:
    case ANL_SEM_VECTOR:
    case ANL_SEM_FN:
      return true;
    case ANL_SEM_REGION_TOKEN:
    case ANL_SEM_REF:
    case ANL_SEM_REF_MUT:
    case ANL_SEM_SLICE:
    case ANL_SEM_SLICE_MUT:
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
    case ANL_SEM_LIBRARY:
    case ANL_SEM_EXTERN_FN:
    case ANL_SEM_FFI_AGG:
    case ANL_SEM_CALLBACK_FN:
    case ANL_SEM_DYN:
      return false;
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_RESULT:
      return type_is_shareable_rec(chk, type->inner, visited, depth + 1);
    case ANL_SEM_ARRAY:
      return type_is_shareable_rec(chk, type->element, visited, depth + 1);
    case ANL_SEM_CLOSURE:
    case ANL_SEM_CAPTURE_ENV:
      return false;
    case ANL_SEM_NAMED: {
      const anl_named_type *named = type->named;
      if (named == NULL || named->kind == ANL_NAMED_OPAQUE) {
        return false;
      }
      for (size_t i = 0; i < depth && i < 16; ++i) {
        if (visited[i] == named) {
          return true;
        }
      }
      if (depth >= 16) {
        return false;
      }
      const anl_named_type *next_visited[16];
      for (size_t i = 0; i < depth; ++i) {
        next_visited[i] = visited[i];
      }
      next_visited[depth] = named;
      const anl_sexpr *decl = named->decl;
      if (named->kind == ANL_NAMED_STRUCT) {
        for (size_t i = 3; i < decl->as.list.len; ++i) {
          const anl_sexpr *field = decl->as.list.items[i];
          if (!is_form(field, "field") || field->as.list.len != 3) {
            continue;
          }
          anl_sem_type *field_type = NULL;
          if (!resolve_type(chk, field->as.list.items[2], NULL, &field_type) ||
              !type_is_shareable_rec(chk, field_type, next_visited,
                                     depth + 1)) {
            return false;
          }
        }
      } else {
        for (size_t i = 3; i < decl->as.list.len; ++i) {
          const anl_sexpr *variant = decl->as.list.items[i];
          for (size_t j = 2; j < variant->as.list.len; ++j) {
            const anl_sexpr *field = variant->as.list.items[j];
            anl_sem_type *field_type = NULL;
            if (!resolve_type(chk, field->as.list.items[2], NULL,
                              &field_type) ||
                !type_is_shareable_rec(chk, field_type, next_visited,
                                       depth + 1)) {
              return false;
            }
          }
        }
      }
      return true;
    }
  }
  return false;
}

static bool type_is_shareable(anl_type_checker *chk,
                              const anl_sem_type *type) {
  const anl_named_type *visited[16] = {NULL};
  return type_is_shareable_rec(chk, type, visited, 0);
}

static anl_repr_kind named_struct_repr_kind(const anl_named_type *named) {
  if (named == NULL || named->kind != ANL_NAMED_STRUCT) {
    return ANL_REPR_NONE;
  }
  anl_repr_kind kind = ANL_REPR_NONE;
  if (!anl_layout_decl_repr(named->decl, &kind)) {
    return ANL_REPR_NONE;
  }
  return kind;
}

static bool sem_ptr_target_valid(anl_type_checker *chk,
                                 const anl_sem_type *type, size_t depth) {
  if (type == NULL || depth > 16) {
    return false;
  }
  switch (type->kind) {
    case ANL_SEM_BOOL:
      return true;
    case ANL_SEM_INT:
      return type->bits == 8 || type->bits == 16 || type->bits == 32 ||
             type->bits == 64;
    case ANL_SEM_FLOAT:
      return type->bits == 32 || type->bits == 64;
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      return sem_ptr_target_valid(chk, type->inner, depth + 1);
    case ANL_SEM_ARRAY:
      return type->length > 0 &&
             sem_ptr_target_valid(chk, type->element, depth + 1);
    case ANL_SEM_NAMED:
      if (type->named == NULL) {
        return false;
      }
      if (type->named->kind == ANL_NAMED_OPAQUE) {
        return true;
      }
      return named_struct_repr_kind(type->named) != ANL_REPR_NONE;
    default:
      (void)chk;
      return false;
  }
}

static bool sem_type_contains_rawptr_rec(anl_type_checker *chk,
                                         const anl_sem_type *type,
                                         const anl_named_type **visited,
                                         size_t depth) {
  if (type == NULL || depth > 16) {
    return false;
  }
  switch (type->kind) {
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      return true;
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_RESULT:
    case ANL_SEM_REF:
    case ANL_SEM_REF_MUT:
    case ANL_SEM_SLICE:
    case ANL_SEM_SLICE_MUT:
      return sem_type_contains_rawptr_rec(chk, type->inner, visited,
                                          depth + 1);
    case ANL_SEM_ARRAY:
      return sem_type_contains_rawptr_rec(chk, type->element, visited,
                                          depth + 1);
    case ANL_SEM_CLOSURE:
      if (type->fn_unsafe) {
        return false;
      }
      /* fallthrough */
    case ANL_SEM_CAPTURE_ENV:
      for (size_t i = 0; i < type->capture_count; ++i) {
        if (sem_type_contains_rawptr_rec(chk, type->captures[i].type,
                                         visited, depth + 1)) {
          return true;
        }
      }
      if (type->kind == ANL_SEM_CLOSURE) {
        for (size_t i = 0; i < type->fn_param_count; ++i) {
          if (sem_type_contains_rawptr_rec(chk, type->fn_params[i], visited,
                                           depth + 1)) {
            return true;
          }
        }
        return sem_type_contains_rawptr_rec(chk, type->fn_ret, visited,
                                            depth + 1);
      }
      return false;
    case ANL_SEM_NAMED: {
      const anl_named_type *named = type->named;
      if (named == NULL || named->kind == ANL_NAMED_OPAQUE) {
        return false;
      }
      for (size_t i = 0; i < depth && i < 16; ++i) {
        if (visited[i] == named) {
          return false;
        }
      }
      if (depth >= 16) {
        return false;
      }
      const anl_named_type *next_visited[16];
      for (size_t i = 0; i < depth; ++i) {
        next_visited[i] = visited[i];
      }
      next_visited[depth] = named;
      const anl_sexpr *decl = named->decl;
      if (named->kind == ANL_NAMED_STRUCT) {
        for (size_t i = 3; i < decl->as.list.len; ++i) {
          const anl_sexpr *field = decl->as.list.items[i];
          if (!is_form(field, "field") || field->as.list.len != 3) {
            continue;
          }
          anl_sem_type *ft = NULL;
          if (!resolve_type(chk, field->as.list.items[2], NULL, &ft)) {
            return false;
          }
          if (sem_type_contains_rawptr_rec(chk, ft, next_visited,
                                           depth + 1)) {
            return true;
          }
        }
      } else {
        for (size_t i = 3; i < decl->as.list.len; ++i) {
          const anl_sexpr *variant = decl->as.list.items[i];
          if (!is_form(variant, "variant")) {
            continue;
          }
          for (size_t j = 2; j < variant->as.list.len; ++j) {
            const anl_sexpr *field = variant->as.list.items[j];
            if (!is_form(field, "field") || field->as.list.len != 3) {
              continue;
            }
            anl_sem_type *ft = NULL;
            if (!resolve_type(chk, field->as.list.items[2], NULL, &ft)) {
              return false;
            }
            if (sem_type_contains_rawptr_rec(chk, ft, next_visited,
                                             depth + 1)) {
              return true;
            }
          }
        }
      }
      return false;
    }
    default:
      return false;
  }
}

static bool sem_type_contains_rawptr(anl_type_checker *chk,
                                     const anl_sem_type *type) {
  const anl_named_type *visited[16] = {NULL};
  return sem_type_contains_rawptr_rec(chk, type, visited, 0);
}

static bool sem_type_contains_dyn_rec(anl_type_checker *chk,
                                      const anl_sem_type *type,
                                      const anl_named_type **visited,
                                      size_t depth) {
  if (type == NULL || depth > 16) return false;
  switch (type->kind) {
    case ANL_SEM_DYN:
      return true;
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_RESULT:
    case ANL_SEM_REF:
    case ANL_SEM_REF_MUT:
    case ANL_SEM_SLICE:
    case ANL_SEM_SLICE_MUT:
      return sem_type_contains_dyn_rec(chk, type->inner, visited, depth + 1);
    case ANL_SEM_ARRAY:
      return sem_type_contains_dyn_rec(chk, type->element, visited,
                                       depth + 1);
    case ANL_SEM_CLOSURE:
    case ANL_SEM_CAPTURE_ENV:
      for (size_t i = 0; i < type->capture_count; ++i) {
        if (sem_type_contains_dyn_rec(chk, type->captures[i].type, visited,
                                      depth + 1)) {
          return true;
        }
      }
      if (type->kind == ANL_SEM_CLOSURE) {
        for (size_t i = 0; i < type->fn_param_count; ++i) {
          if (sem_type_contains_dyn_rec(chk, type->fn_params[i], visited,
                                        depth + 1)) {
            return true;
          }
        }
        return sem_type_contains_dyn_rec(chk, type->fn_ret, visited,
                                         depth + 1);
      }
      return false;
    case ANL_SEM_NAMED: {
      const anl_named_type *named = type->named;
      if (named == NULL || named->kind == ANL_NAMED_OPAQUE) return false;
      for (size_t i = 0; i < depth && i < 16; ++i) {
        if (visited[i] == named) return false;
      }
      if (depth >= 16) return false;
      const anl_named_type *next[16];
      for (size_t i = 0; i < depth; ++i) next[i] = visited[i];
      next[depth] = named;
      const anl_sexpr *decl = named->decl;
      if (named->kind == ANL_NAMED_STRUCT) {
        for (size_t i = 3; i < decl->as.list.len; ++i) {
          const anl_sexpr *field = decl->as.list.items[i];
          if (!is_form(field, "field") || field->as.list.len != 3) continue;
          anl_sem_type *ft = NULL;
          if (!resolve_type(chk, field->as.list.items[2], NULL, &ft)) {
            return false;
          }
          if (sem_type_contains_dyn_rec(chk, ft, next, depth + 1)) return true;
        }
      } else {
        for (size_t i = 3; i < decl->as.list.len; ++i) {
          const anl_sexpr *variant = decl->as.list.items[i];
          if (!is_form(variant, "variant")) continue;
          for (size_t j = 2; j < variant->as.list.len; ++j) {
            const anl_sexpr *field = variant->as.list.items[j];
            if (!is_form(field, "field") || field->as.list.len != 3) continue;
            anl_sem_type *ft = NULL;
            if (!resolve_type(chk, field->as.list.items[2], NULL, &ft)) {
              return false;
            }
            if (sem_type_contains_dyn_rec(chk, ft, next, depth + 1))
              return true;
          }
        }
      }
      return false;
    }
    default:
      return false;
  }
}

static bool sem_type_contains_dyn(anl_type_checker *chk,
                                  const anl_sem_type *type) {
  const anl_named_type *visited[16] = {NULL};
  return sem_type_contains_dyn_rec(chk, type, visited, 0);
}

static bool sem_type_contains_closure_rec(anl_type_checker *chk,
                                          const anl_sem_type *type,
                                          const anl_named_type **visited,
                                          size_t depth) {
  if (type == NULL || depth > 16) return false;
  switch (type->kind) {
    case ANL_SEM_CLOSURE:
    case ANL_SEM_CAPTURE_ENV:
      return true;
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_RESULT:
    case ANL_SEM_REF:
    case ANL_SEM_REF_MUT:
    case ANL_SEM_SLICE:
    case ANL_SEM_SLICE_MUT:
      return sem_type_contains_closure_rec(chk, type->inner, visited,
                                           depth + 1);
    case ANL_SEM_ARRAY:
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      return sem_type_contains_closure_rec(chk, type->element != NULL
                                                    ? type->element
                                                    : type->inner,
                                           visited, depth + 1);
    case ANL_SEM_NAMED: {
      const anl_named_type *named = type->named;
      if (named == NULL || named->kind == ANL_NAMED_OPAQUE) return false;
      for (size_t i = 0; i < depth && i < 16; ++i) {
        if (visited[i] == named) return false;
      }
      if (depth >= 16) return false;
      const anl_named_type *next[16];
      for (size_t i = 0; i < depth; ++i) next[i] = visited[i];
      next[depth] = named;
      const anl_sexpr *decl = named->decl;
      if (named->kind == ANL_NAMED_STRUCT) {
        for (size_t i = 3; i < decl->as.list.len; ++i) {
          const anl_sexpr *field = decl->as.list.items[i];
          if (!is_form(field, "field") || field->as.list.len != 3) continue;
          anl_sem_type *ft = NULL;
          if (!resolve_type(chk, field->as.list.items[2], NULL, &ft)) {
            return false;
          }
          if (sem_type_contains_closure_rec(chk, ft, next, depth + 1)) {
            return true;
          }
        }
      } else {
        for (size_t i = 3; i < decl->as.list.len; ++i) {
          const anl_sexpr *variant = decl->as.list.items[i];
          if (!is_form(variant, "variant")) continue;
          for (size_t j = 2; j < variant->as.list.len; ++j) {
            const anl_sexpr *field = variant->as.list.items[j];
            if (!is_form(field, "field") || field->as.list.len != 3) continue;
            anl_sem_type *ft = NULL;
            if (!resolve_type(chk, field->as.list.items[2], NULL, &ft)) {
              return false;
            }
            if (sem_type_contains_closure_rec(chk, ft, next, depth + 1)) {
              return true;
            }
          }
        }
      }
      return false;
    }
    default:
      return false;
  }
}

static bool sem_type_contains_closure(anl_type_checker *chk,
                                      const anl_sem_type *type) {
  const anl_named_type *visited[16] = {NULL};
  return sem_type_contains_closure_rec(chk, type, visited, 0);
}

static bool sem_type_is_repr_field(const anl_sem_type *type) {
  if (type == NULL) {
    return false;
  }
  switch (type->kind) {
    case ANL_SEM_BOOL:
      return true;
    case ANL_SEM_INT:
      return type->bits == 8 || type->bits == 16 || type->bits == 32 ||
             type->bits == 64;
    case ANL_SEM_FLOAT:
      return type->bits == 32 || type->bits == 64;
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      return true;
    case ANL_SEM_ARRAY:
      return type->length > 0 && sem_type_is_repr_field(type->element);
    case ANL_SEM_NAMED:
      return type->named != NULL &&
             named_struct_repr_kind(type->named) != ANL_REPR_NONE;
    default:
      return false;
  }
}

static bool parse_effects_mask(anl_type_checker *chk, const anl_sexpr *form,
                               unsigned *out_mask) {
  if (!is_form(form, "effects")) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed effects field");
  }
  unsigned mask = 0;
  for (size_t i = 1; i < form->as.list.len; ++i) {
    const anl_sexpr *effect = form->as.list.items[i];
    if (!is_atom(effect)) {
      return chk_fail(chk, effect, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "effect name must be an atom");
    }
    unsigned bit = 0;
    if (atom_is(effect, "io")) {
      bit = ANL_EFFECT_IO;
    } else if (atom_is(effect, "alloc")) {
      bit = ANL_EFFECT_ALLOC;
    } else if (atom_is(effect, "abort")) {
      bit = ANL_EFFECT_ABORT;
    } else if (atom_is(effect, "task")) {
      bit = ANL_EFFECT_TASK;
    } else {
      return chk_fail(chk, effect, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "unknown effect");
    }
    if ((mask & bit) != 0) {
      return chk_fail(chk, effect, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "duplicate effect");
    }
    mask |= bit;
  }
  *out_mask = mask;
  return true;
}

static bool is_primitive_type_name_chk(const anl_sexpr *atom) {
  static const char *const names[] = {
      "unit", "bool", "i8", "i16", "i32", "i64", "i128",
      "u8", "u16", "u32", "u64", "u128", "f32", "f64",
      "string", "u8x16", "u8x32", "region-token"};
  for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); ++i) {
    if (atom_is(atom, names[i])) return true;
  }
  return false;
}

static bool is_type_param_name_chk(const anl_sexpr *e) {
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

static bool type_params_contains_chk(const anl_sexpr *params_inner,
                                     const anl_sexpr *name) {
  if (!is_list(params_inner) || !is_atom(name)) return false;
  for (size_t i = 0; i < params_inner->as.list.len; ++i) {
    if (atoms_equal(params_inner->as.list.items[i], name)) return true;
  }
  return false;
}

static const anl_sexpr *module_type_decl_chk(anl_type_checker *chk,
                                             const anl_sexpr *name) {
  if (chk->module == NULL || chk->module->types == NULL ||
      !is_atom(name)) {
    return NULL;
  }
  const anl_sexpr *section = chk->module->types;
  for (size_t i = 1; i < section->as.list.len; ++i) {
    const anl_sexpr *decl = section->as.list.items[i];
    if (is_list(decl) && decl->as.list.len >= 3u &&
        atoms_equal(decl->as.list.items[2], name)) {
      return decl;
    }
  }
  return NULL;
}

static const anl_sexpr *module_trait_decl_chk(anl_type_checker *chk,
                                              const anl_sexpr *name) {
  if (chk->module == NULL || chk->module->traits == NULL ||
      !is_atom(name)) {
    return NULL;
  }
  const anl_sexpr *section = chk->module->traits;
  for (size_t i = 1; i < section->as.list.len; ++i) {
    const anl_sexpr *decl = section->as.list.items[i];
    if (is_list(decl) && decl->as.list.len >= 3u &&
        atoms_equal(decl->as.list.items[1], name)) {
      return decl;
    }
  }
  return NULL;
}

static const anl_sexpr *trait_find_assoc_decl_chk(const anl_sexpr *trait,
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

static size_t trait_assoc_arity_chk(const anl_sexpr *decl) {
  if (!is_list(decl) || decl->as.list.len < 4u) return 0u;
  const anl_sexpr *form = decl->as.list.items[3];
  if (!is_form(form, "type-params") || form->as.list.len != 2u) return 0u;
  const anl_sexpr *inner = form->as.list.items[1];
  return is_list(inner) ? inner->as.list.len : 0u;
}

static const anl_sexpr *decl_type_params_form_chk(const anl_sexpr *decl) {
  if (!is_list(decl) || decl->as.list.len <= 3u) return NULL;
  const anl_sexpr *p = decl->as.list.items[3];
  return is_form(p, "type-params") ? p : NULL;
}

static const anl_sexpr *type_params_inner_chk(const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len != 2u) return NULL;
  const anl_sexpr *inner = form->as.list.items[1];
  return is_list(inner) ? inner : NULL;
}

static size_t type_decl_arity_chk(const anl_sexpr *decl) {
  const anl_sexpr *inner =
      type_params_inner_chk(decl_type_params_form_chk(decl));
  return is_list(inner) ? inner->as.list.len : 0u;
}

static const anl_sexpr *fn_type_params_form_chk(const anl_sexpr *fn) {
  if (!is_list(fn) || fn->as.list.len <= 2u) return NULL;
  const anl_sexpr *form = fn->as.list.items[2];
  return is_form(form, "type-params") ? form : NULL;
}

static const anl_sexpr *find_fn_decl_chk(anl_type_checker *chk,
                                         const anl_sexpr *name) {
  if (chk->module == NULL || !is_atom(name)) return NULL;
  const anl_sexpr *sections[2] = {chk->module->imports,
                                  chk->module->functions};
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

static const anl_sexpr *find_source_fn_decl(anl_type_checker *chk,
                                            const anl_sexpr *name) {
  const anl_core_module *module =
      check_original_module != NULL ? check_original_module : chk->module;
  if (module == NULL || !is_atom(name)) return NULL;
  const anl_sexpr *sections[2] = {module->imports, module->functions};
  for (size_t s = 0; s < 2u; ++s) {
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

static const anl_sexpr *check_template_params_form(anl_type_checker *chk,
                                                   const anl_sexpr *form) {
  if (!is_form(form, "type-params") || form->as.list.len != 2u ||
      !is_list(form->as.list.items[1])) {
    chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
             "type-params must be (type-params (T ...))");
    return NULL;
  }
  const anl_sexpr *inner = form->as.list.items[1];
  if (inner->as.list.len == 0) {
    chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
             "type-params must not be empty");
    return NULL;
  }
  for (size_t i = 0; i < inner->as.list.len; ++i) {
    const anl_sexpr *name = inner->as.list.items[i];
    if (!is_type_param_name_chk(name)) {
      chk_fail(chk, is_atom(name) ? name : form, ANL_DIAG_TYPE_INVALID,
               "TYPE", "invalid type parameter name");
      return NULL;
    }
    if (is_primitive_type_name_chk(name)) {
      chk_fail_fmt(chk, name, ANL_DIAG_TYPE_INVALID, "TYPE",
                   "type parameter name %.*s collides with a primitive type",
                   (int)name->as.atom.len, name->as.atom.data);
      return NULL;
    }
    for (size_t j = 0; j < i; ++j) {
      if (atoms_equal(name, inner->as.list.items[j])) {
        chk_fail_fmt(chk, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                     "duplicate type parameter %.*s",
                     (int)name->as.atom.len, name->as.atom.data);
        return NULL;
      }
    }
  }
  return inner;
}

static bool check_type_form_contains_rawptr(const anl_sexpr *expr) {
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
    if (check_type_form_contains_rawptr(expr->as.list.items[i])) {
      return true;
    }
  }
  return false;
}

static bool check_template_type(anl_type_checker *chk, const anl_sexpr *t,
                                const anl_sexpr *params_inner,
                                bool inst_arg, bool in_type_app) {
  if (is_atom(t)) {
    if (atom_is(t, "dyn")) {
      return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "dyn type must be (dyn TRAIT)");
    }
    if (is_128bit_int_type_atom_chk(t)) {
      return chk_fail(chk, t, ANL_DIAG_UNSUPPORTED, "TYPE",
                      "128-bit integer types (i128/u128) are not supported");
    }
    if (is_primitive_type_name_chk(t)) return true;
    if (type_params_contains_chk(params_inner, t)) {
      return true;
    }
    const anl_sexpr *decl = module_type_decl_chk(chk, t);
    if (decl != NULL) {
      size_t arity = type_decl_arity_chk(decl);
      if (arity > 0) {
        return chk_fail_fmt(chk, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                            "type %.*s expects %zu type argument%s, got 0",
                            (int)t->as.atom.len, t->as.atom.data, arity,
                            arity == 1 ? "" : "s");
      }
      return true;
    }
    if (inst_arg) {
      return chk_fail_fmt(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "type argument contains unbound type parameter %.*s",
                          (int)t->as.atom.len, t->as.atom.data);
    }
    if (params_inner != NULL || in_type_app ||
        (t->as.atom.len > 0 && t->as.atom.data[0] >= 'A' &&
         t->as.atom.data[0] <= 'Z')) {
      return chk_fail_fmt(chk, t, ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown type %.*s", (int)t->as.atom.len,
                          t->as.atom.data);
    }
    if (is_ident_atom(t)) return true;
    return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "invalid type atom");
  }
  if (!is_list(t) || t->as.list.len == 0 || !is_atom(t->as.list.items[0])) {
    return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "invalid type expression");
  }
  const anl_sexpr **items = (const anl_sexpr **)t->as.list.items;
  const size_t len = t->as.list.len;
  const anl_sexpr *head = items[0];
  if (atom_is(head, "dyn")) {
    if (len == 1u) {
      return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "dyn type must be (dyn TRAIT)");
    }
    if (len > 2u) {
      return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "dyn type takes exactly one trait in this version");
    }
    if (!is_atom(items[1]) || !is_type_param_name_chk(items[1])) {
      return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "dyn type must be (dyn TRAIT)");
    }
    const anl_sexpr *trait_decl = chk_find_trait_decl(chk, items[1]);
    if (trait_decl == NULL) {
      if (chk->module != NULL && chk->module->traits == NULL) {
        return true;
      }
      return chk_fail_fmt(chk, items[1], ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown trait %.*s",
                          (int)items[1]->as.atom.len,
                          items[1]->as.atom.data);
    }
    if (!chk_require_trait_object_safe(chk, items[1], trait_decl, t)) {
      return false;
    }
    return true;
  }
  if (atom_is(head, "ptr-const")) {
    return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "ptr-const is only allowed in .anlbind bindings");
  }
  if (atom_is(head, "closure")) {
    return chk_fail(chk, t, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "generic closures are not supported in this version");
  }
  if (atom_is(head, "capture-env")) {
    return chk_fail(chk, t, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "closure capture environments are not supported in "
                    "generic templates in this version");
  }
  if (atom_is(head, "inst")) {
    return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "(inst ...) is only allowed as a call target or fnref target");
  }
  if (atom_is(head, "own") || atom_is(head, "shared") ||
      atom_is(head, "result") || atom_is(head, "ptr") ||
      atom_is(head, "ptr-mut") || atom_is(head, "rawptr") ||
      atom_is(head, "rawptr-mut")) {
    if (len != 2) {
      return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "type form takes one argument");
    }
    return check_template_type(chk, items[1], params_inner, inst_arg,
                               in_type_app);
  }
  if (atom_is(head, "array")) {
    if (len != 3) {
      return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "array type takes an element type and length");
    }
    return check_template_type(chk, items[1], params_inner, inst_arg,
                               in_type_app);
  }
  if (atom_is(head, "ref") || atom_is(head, "ref-mut") ||
      atom_is(head, "slice") || atom_is(head, "slice-mut")) {
    if (len != 3 || !is_ident_atom(items[1])) {
      return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "reference type takes a region and a type");
    }
    return check_template_type(chk, items[2], params_inner, inst_arg,
                               in_type_app);
  }
  if (atom_is(head, "ffi")) {
    if (len != 3 || !is_qname_atom(items[1]) || !is_ident_atom(items[2])) {
      return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "ffi type must be (ffi BINDING TYPE)");
    }
    return true;
  }
  if (atom_is(head, "assoc-type")) {
    if (len < 4u || !is_atom(items[1]) || !is_atom(items[2])) {
      return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "assoc-type must be (assoc-type TRAIT ITEM TYPE)");
    }
    const anl_sexpr *trait = module_trait_decl_chk(chk, items[1]);
    if (trait == NULL) {
      return chk_fail_fmt(chk, items[1], ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown trait %.*s",
                          (int)items[1]->as.atom.len, items[1]->as.atom.data);
    }
    const anl_sexpr *adecl = trait_find_assoc_decl_chk(trait, items[2]);
    if (adecl == NULL) {
      return chk_fail_fmt(chk, items[2], ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown associated type %.*s.%.*s",
                          (int)items[1]->as.atom.len, items[1]->as.atom.data,
                          (int)items[2]->as.atom.len, items[2]->as.atom.data);
    }
    const size_t arity = trait_assoc_arity_chk(adecl);
    const size_t got = len - 4u;
    if (arity == 0u) {
      if (len != 4u) {
        return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "assoc-type must be (assoc-type TRAIT ITEM TYPE)");
      }
    } else if (got != arity) {
      return chk_fail_fmt(
          chk, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
          "associated type %.*s.%.*s expects %zu type argument%s, got %zu",
          (int)items[1]->as.atom.len, items[1]->as.atom.data,
          (int)items[2]->as.atom.len, items[2]->as.atom.data, arity,
          arity == 1u ? "" : "s", got);
    }
    if (!check_template_type(chk, items[3], params_inner, inst_arg,
                             in_type_app)) {
      return false;
    }
    for (size_t i = 4u; i < len; ++i) {
      if (!check_template_type(chk, items[i], params_inner, inst_arg, true)) {
        return false;
      }
    }
    return true;
  }
  if (atom_is(head, "fn")) {
    if (len >= 2 && is_form(items[1], "type-params")) {
      return chk_fail(chk, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "function types cannot declare type parameters");
    }
    if (len != 4 && len != 5) {
      return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "function type must be (fn (params TYPE...) (ret TYPE) (effects ...))");
    }
    if (len == 5 && (!is_form(items[4], "method") ||
                     items[4]->as.list.len < 2u ||
                     items[4]->as.list.len > 3u)) {
      return chk_fail(chk, items[4], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "malformed method value type marker");
    }
    const anl_sexpr *params = items[1];
    if (!is_form(params, "params")) {
      return chk_fail(chk, params, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "function type params must be (params TYPE...)");
    }
    for (size_t i = 1; i < params->as.list.len; ++i) {
      if (!check_template_type(chk, params->as.list.items[i], params_inner,
                               inst_arg, in_type_app)) {
        return false;
      }
      if (check_type_form_contains_rawptr(params->as.list.items[i])) {
        return chk_fail(chk, params->as.list.items[i], ANL_DIAG_TYPE_INVALID,
                        "TYPE",
                        "raw pointer types are not allowed in function types");
      }
    }
    const anl_sexpr *ret = items[2];
    if (!is_form(ret, "ret") || ret->as.list.len != 2) {
      return chk_fail(chk, ret, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "function type ret must be (ret TYPE)");
    }
    if (!check_template_type(chk, ret->as.list.items[1], params_inner,
                             inst_arg, in_type_app)) {
      return false;
    }
    if (check_type_form_contains_rawptr(ret->as.list.items[1])) {
      return chk_fail(chk, ret->as.list.items[1], ANL_DIAG_TYPE_INVALID,
                      "TYPE",
                      "raw pointer types are not allowed in function types");
    }
    unsigned mask = 0;
    return parse_effects_mask(chk, items[3], &mask);
  }
  if (type_params_contains_chk(params_inner, head)) {
    return chk_fail_fmt(chk, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "type parameter %.*s cannot be applied to type arguments",
                        (int)head->as.atom.len, head->as.atom.data);
  }
  const anl_sexpr *decl = module_type_decl_chk(chk, head);
  if (decl == NULL) {
    if (inst_arg) {
      return chk_fail_fmt(chk, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "type argument contains unbound type parameter %.*s",
                          (int)head->as.atom.len, head->as.atom.data);
    }
    if (params_inner != NULL || in_type_app) {
      return chk_fail_fmt(chk, head, ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown type %.*s", (int)head->as.atom.len,
                          head->as.atom.data);
    }
    return chk_fail(chk, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "unknown type form");
  }
  const size_t arity = type_decl_arity_chk(decl);
  if (arity == 0) {
    return chk_fail_fmt(chk, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "type %.*s is not generic",
                        (int)head->as.atom.len, head->as.atom.data);
  }
  if (len - 1u != arity) {
    return chk_fail_fmt(chk, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "type %.*s expects %zu type argument%s, got %zu",
                        (int)head->as.atom.len, head->as.atom.data, arity,
                        arity == 1 ? "" : "s", len - 1u);
  }
  for (size_t i = 1; i < len; ++i) {
    if (!check_template_type(chk, items[i], params_inner, inst_arg, true)) {
      return false;
    }
  }
  return true;
}

static bool check_template_inst_target(anl_type_checker *chk,
                                       const anl_sexpr *target,
                                       const anl_sexpr *params_inner,
                                       const anl_sexpr **out_decl) {
  if (out_decl != NULL) *out_decl = NULL;
  if (!is_form(target, "inst") || target->as.list.len < 2 ||
      !is_ident_atom(target->as.list.items[1])) {
    return chk_fail(chk, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "inst must be (inst NAME TYPE...)");
  }
  const anl_sexpr *name = target->as.list.items[1];
  const anl_sexpr *decl = find_fn_decl_chk(chk, name);
  if (decl == NULL) {
    return chk_fail_fmt(chk, name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown function %.*s",
                        (int)name->as.atom.len, name->as.atom.data);
  }
  const anl_sexpr *tparams_form = fn_type_params_form_chk(decl);
  if (tparams_form == NULL) {
    return chk_fail_fmt(chk, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "function %.*s is not generic",
                        (int)name->as.atom.len, name->as.atom.data);
  }
  const anl_sexpr *inner = type_params_inner_chk(tparams_form);
  const size_t arity = is_list(inner) ? inner->as.list.len : 0u;
  const size_t actual = target->as.list.len - 2u;
  if (actual != arity) {
    return chk_fail_fmt(chk, target, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "function %.*s expects %zu type argument%s, got %zu",
                        (int)name->as.atom.len, name->as.atom.data, arity,
                        arity == 1 ? "" : "s", actual);
  }
  for (size_t i = 2; i < target->as.list.len; ++i) {
    if (!check_template_type(chk, target->as.list.items[i], params_inner,
                             true, false)) {
      return false;
    }
  }
  if (out_decl != NULL) *out_decl = decl;
  return true;
}

static bool check_template_call(anl_type_checker *chk, const anl_sexpr *form,
                                const anl_sexpr *params_inner) {
  if (!is_list(form) || form->as.list.len < 2) return true;
  const anl_sexpr *target = form->as.list.items[1];
  if (is_list(target)) {
    return check_template_inst_target(chk, target, params_inner, NULL);
  }
  if (is_atom(target) && is_ident_atom(target)) {
    const anl_sexpr *decl = find_fn_decl_chk(chk, target);
    if (decl != NULL && fn_type_params_form_chk(decl) != NULL) {
      return chk_fail_fmt(
          chk, target, ANL_DIAG_TYPE_INVALID, "TYPE",
          "function %.*s has type parameters; use (call (inst %.*s T...) ...)",
          (int)target->as.atom.len, target->as.atom.data,
          (int)target->as.atom.len, target->as.atom.data);
    }
  }
  return true;
}

static bool check_template_instruction(anl_type_checker *chk,
                                       const anl_sexpr *form,
                                       const anl_sexpr *params_inner) {
  if (!is_list(form) || form->as.list.len == 0 ||
      !is_atom(form->as.list.items[0])) {
    return true;
  }
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];
  if (atom_is(head, "unsafe")) {
    if (len == 2 && is_list(items[1])) {
      return check_template_instruction(chk, items[1], params_inner);
    }
    return true;
  }
  if (atom_is(head, "defer")) {
    for (size_t i = 1; i < len; ++i) {
      if (!check_template_instruction(chk, items[i], params_inner)) {
        return false;
      }
    }
    return true;
  }
  if (atom_is(head, "let")) {
    if (len == 3 && is_list(items[2])) {
      return check_template_instruction(chk, items[2], params_inner);
    }
    return true;
  }
  if (atom_is(head, "call")) {
    return check_template_call(chk, form, params_inner);
  }
  if (atom_is(head, "assoc-const")) {
    if (len != 4u || !is_atom(items[1]) || !is_atom(items[2])) {
      return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "assoc-const must be (assoc-const TRAIT ITEM TYPE)");
    }
    return check_template_type(chk, items[3], params_inner, false, false);
  }
  if (atom_is(head, "fnref")) {
    if (len == 2 && is_list(items[1])) {
      const anl_sexpr *target = items[1];
      const anl_sexpr *decl = NULL;
      if (!check_template_inst_target(chk, target, params_inner, &decl)) {
        return false;
      }
      const anl_sexpr *name = target->as.list.items[1];
      if (decl != NULL && function_is_unsafe(decl)) {
        return chk_fail(chk, name, ANL_DIAG_UNSUPPORTED, "TYPE",
                        "fnref of an unsafe function is not supported");
      }
      const anl_sexpr *regions =
          decl != NULL ? find_fn_field(decl, "regions") : NULL;
      if (regions != NULL && regions->as.list.len > 1) {
        return chk_fail(
            chk, name, ANL_DIAG_UNSUPPORTED, "TYPE",
            "fnref of a function with region parameters is not supported");
      }
      return true;
    }
    if (len == 2 && is_atom(items[1])) {
      const anl_sexpr *decl = find_fn_decl_chk(chk, items[1]);
      if (decl != NULL && fn_type_params_form_chk(decl) != NULL) {
        return chk_fail_fmt(
            chk, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
            "generic function %.*s cannot be used as a function value",
            (int)items[1]->as.atom.len, items[1]->as.atom.data);
      }
    }
    return true;
  }
  size_t type_idx = 0;
  bool has_type = false;
  if (atom_is(head, "const") || atom_is(head, "select") ||
      atom_is(head, "make.struct") || atom_is(head, "make.enum") ||
      atom_is(head, "make.array") || atom_is(head, "tag") ||
      atom_is(head, "ptr.from_u64") || atom_is(head, "ptr.null") ||
      atom_is(head, "sizeof") || atom_is(head, "alignof") ||
      atom_is(head, "offsetof") ||
      atom_is(head, "bytes.borrow_elem.shared") ||
      atom_is(head, "bytes.borrow_elem.mut")) {
    type_idx = 1;
    has_type = true;
  } else if (atom_is(head, "bit") || atom_is(head, "float") ||
             atom_is(head, "cmp")) {
    type_idx = 2;
    has_type = true;
  } else if (atom_is(head, "arith") || atom_is(head, "shift")) {
    type_idx = 3;
    has_type = true;
  } else if (atom_is(head, "unary")) {
    if (len > 2 && atom_is(items[1], "bitnot")) {
      type_idx = 2;
    } else {
      type_idx = 3;
    }
    has_type = true;
  } else if (atom_is(head, "cast")) {
    if (len > 2 && !check_template_type(chk, items[2], params_inner, false,
                                        false)) {
      return false;
    }
    if (len > 3) {
      return check_template_type(chk, items[3], params_inner, false,
                                 false);
    }
    return true;
  }
  if (has_type) {
    if (type_idx >= len) {
      return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "missing type operand in template instruction");
    }
    if (!check_template_type(chk, items[type_idx], params_inner, false,
                             false)) {
      return false;
    }
  }
  return true;
}

static bool check_template_type_decl(anl_type_checker *chk,
                                     const anl_sexpr *decl) {
  const anl_sexpr *tparams_form = decl_type_params_form_chk(decl);
  if (tparams_form == NULL) return true;
  const anl_sexpr *name = decl->as.list.items[2];
  if (is_atom(decl->as.list.items[1]) &&
      atom_is(decl->as.list.items[1], "opaque")) {
    return chk_fail_fmt(chk, tparams_form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "opaque type %.*s cannot have type parameters",
                        (int)name->as.atom.len, name->as.atom.data);
  }
  const anl_sexpr *params_inner = check_template_params_form(chk, tparams_form);
  if (params_inner == NULL) return false;
  const size_t start = 4u;
  if (is_atom(decl->as.list.items[1]) &&
      atom_is(decl->as.list.items[1], "struct")) {
    for (size_t i = start; i < decl->as.list.len; ++i) {
      const anl_sexpr *field = decl->as.list.items[i];
      if (!is_form(field, "field") || field->as.list.len != 3) continue;
      if (!check_template_type(chk, field->as.list.items[2], params_inner,
                               false, false)) {
        return false;
      }
    }
  } else {
    for (size_t i = start; i < decl->as.list.len; ++i) {
      const anl_sexpr *variant = decl->as.list.items[i];
      if (!is_form(variant, "variant")) continue;
      for (size_t j = 2; j < variant->as.list.len; ++j) {
        const anl_sexpr *field = variant->as.list.items[j];
        if (!is_form(field, "field") || field->as.list.len != 3) continue;
        if (!check_template_type(chk, field->as.list.items[2], params_inner,
                                 false, false)) {
          return false;
        }
      }
    }
  }
  return true;
}

static bool check_template_fn(anl_type_checker *chk, const anl_sexpr *fn) {
  const anl_sexpr *tparams_form = fn_type_params_form_chk(fn);
  if (tparams_form == NULL) return true;
  const anl_sexpr *params_inner = check_template_params_form(chk, tparams_form);
  if (params_inner == NULL) return false;
  if (function_exported_c(fn)) {
    const anl_sexpr *name = fn->as.list.items[1];
    return chk_fail_fmt(
        chk, fn, ANL_DIAG_TYPE_INVALID, "TYPE",
        "generic function %.*s cannot be exported with (export c)",
        (int)name->as.atom.len, name->as.atom.data);
  }
  const anl_sexpr *params_form = find_fn_field(fn, "params");
  if (params_form != NULL) {
    for (size_t i = 1; i < params_form->as.list.len; ++i) {
      const anl_sexpr *param = params_form->as.list.items[i];
      if (!is_list(param) || param->as.list.len != 2) continue;
      if (!check_template_type(chk, param->as.list.items[1], params_inner,
                               false, false)) {
        return false;
      }
    }
  }
  const anl_sexpr *ret_form = find_fn_field(fn, "ret");
  if (ret_form != NULL && ret_form->as.list.len == 2) {
    if (!check_template_type(chk, ret_form->as.list.items[1], params_inner,
                             false, false)) {
      return false;
    }
  }
  const anl_sexpr *locals_form = find_fn_field(fn, "locals");
  if (locals_form != NULL) {
    for (size_t i = 1; i < locals_form->as.list.len; ++i) {
      const anl_sexpr *local = locals_form->as.list.items[i];
      if (!is_list(local) || local->as.list.len != 2) continue;
      if (!check_template_type(chk, local->as.list.items[1], params_inner,
                               false, false)) {
        return false;
      }
    }
  }
  const anl_sexpr *blocks_form = find_fn_field(fn, "blocks");
  if (blocks_form != NULL) {
    for (size_t i = 1; i < blocks_form->as.list.len; ++i) {
      const anl_sexpr *block = blocks_form->as.list.items[i];
      if (!is_list(block) || block->as.list.len < 3) continue;
      for (size_t j = 2; j + 1 < block->as.list.len; ++j) {
        if (!check_template_instruction(chk, block->as.list.items[j],
                                        params_inner)) {
          return false;
        }
      }
    }
  }
  return true;
}

static bool check_templates_structural(anl_type_checker *chk) {
  if (chk->module != NULL) {
    const anl_sexpr *sections[3] = {chk->module->types, chk->module->imports,
                                    chk->module->functions};
    if (sections[0] != NULL) {
      const anl_sexpr *types = sections[0];
      for (size_t i = 1; i < types->as.list.len; ++i) {
        if (!check_template_type_decl(chk, types->as.list.items[i])) {
          return false;
        }
      }
    }
    for (size_t s = 1; s < 3; ++s) {
      const anl_sexpr *section = sections[s];
      if (section == NULL) continue;
      for (size_t i = 1; i < section->as.list.len; ++i) {
        if (!check_template_fn(chk, section->as.list.items[i])) {
          return false;
        }
      }
    }
  }
  return true;
}

static bool resolve_type_atom(anl_type_checker *chk, const anl_sexpr *atom,
                              anl_sem_type **out) {
  if (atom_is(atom, "dyn")) {
    return chk_fail(chk, atom, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "dyn type must be (dyn TRAIT)");
  }
  anl_sem_type *primitive = NULL;
  if (primitive_type_for_atom(chk, atom, &primitive)) {
    *out = primitive;
    return true;
  }
  if (chk->failed) {
    return false;
  }
  anl_named_type *named = find_named_type(chk, atom);
  if (named == NULL) {
    const anl_sexpr *decl = module_type_decl_chk(chk, atom);
    if (decl != NULL && decl_type_params_form_chk(decl) != NULL) {
      size_t arity = type_decl_arity_chk(decl);
      return chk_fail_fmt(chk, atom, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                          "type %.*s expects %zu type argument%s, got 0",
                          (int)atom->as.atom.len, atom->as.atom.data, arity,
                          arity == 1 ? "" : "s");
    }
  }
  if (!is_ident_atom(atom) && !is_type_param_name_chk(atom)) {
    return chk_fail(chk, atom, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "invalid type atom");
  }
  if (named == NULL) {
    return chk_fail(chk, atom, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown type name");
  }
  anl_sem_type *type = type_named(chk, named);
  if (type == NULL) {
    return false;
  }
  *out = type;
  return true;
}

static bool resolve_type(anl_type_checker *chk, const anl_sexpr *expr,
                         const anl_region_scope *scope, anl_sem_type **out) {
  *out = NULL;
  if (is_atom(expr)) {
    return resolve_type_atom(chk, expr, out);
  }
  if (!is_list(expr) || expr->as.list.len == 0) {
    return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "invalid type expression");
  }
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  const anl_sexpr *head = items[0];
  if (!is_atom(head)) {
    return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "type form must start with an atom");
  }
  if (atom_is(head, "inst")) {
    return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "(inst ...) is only allowed as a call target or fnref target");
  }

  if (atom_is(head, "dyn")) {
    if (len == 1u) {
      return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "dyn type must be (dyn TRAIT)");
    }
    if (len > 2u) {
      return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "dyn type takes exactly one trait in this version");
    }
    if (!is_atom(items[1]) || !is_type_param_name_chk(items[1])) {
      return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "dyn type must be (dyn TRAIT)");
    }
    const anl_sexpr *trait_decl = chk_find_trait_decl(chk, items[1]);
    if (trait_decl != NULL &&
        !chk_require_trait_object_safe(chk, items[1], trait_decl, expr)) {
      return false;
    }
    anl_sem_type *type = type_dyn(chk, items[1]);
    if (type == NULL) return false;
    *out = type;
    return true;
  }

  if (atom_is(head, "own") || atom_is(head, "shared") ||
      atom_is(head, "result") || atom_is(head, "ptr") ||
      atom_is(head, "ptr-mut")) {
    if (len != 2) {
      return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "type form takes one argument");
    }
    anl_sem_type *inner = NULL;
    if (!resolve_type(chk, items[1], scope, &inner)) {
      return false;
    }
    anl_sem_kind kind = ANL_SEM_OWN;
    if (atom_is(head, "shared")) {
      if (!type_is_shareable(chk, inner)) {
        if (chk->failed) {
          return false;
        }
        return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "shared payload cannot contain references or raw pointers");
      }
      kind = ANL_SEM_SHARED;
    } else if (atom_is(head, "result")) {
      if (sem_type_contains_rawptr(chk, inner)) {
        if (chk->failed) {
          return false;
        }
        return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "raw pointer types are not allowed in result");
      }
      kind = ANL_SEM_RESULT;
    } else if (atom_is(head, "ptr")) {
      kind = ANL_SEM_PTR;
    } else if (atom_is(head, "ptr-mut")) {
      kind = ANL_SEM_PTR_MUT;
    }
    if ((kind == ANL_SEM_PTR || kind == ANL_SEM_PTR_MUT) &&
        !sem_ptr_target_valid(chk, inner, 0)) {
      if (chk->failed) {
        return false;
      }
      return chk_fail(chk, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "invalid raw pointer target type");
    }
    anl_sem_type *type = type_wrapped(chk, kind, inner);
    if (type == NULL) {
      return false;
    }
    *out = type;
    return true;
  }

  if (atom_is(head, "array")) {
    if (len != 3) {
      return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "array type takes an element type and length");
    }
    size_t length = 0;
    if (!parse_unsigned_atom(items[2], &length) || length == 0) {
      return chk_fail(chk, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "array length must be a positive integer");
    }
    anl_sem_type *element = NULL;
    if (!resolve_type(chk, items[1], scope, &element)) {
      return false;
    }
    anl_sem_type *type = type_array(chk, element, length);
    if (type == NULL) {
      return false;
    }
    *out = type;
    return true;
  }

  if (atom_is(head, "ref") || atom_is(head, "ref-mut") ||
      atom_is(head, "slice") || atom_is(head, "slice-mut")) {
    if (len != 3) {
      return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "reference type takes a region and a type");
    }
    if (!is_ident_atom(items[1])) {
      return chk_fail(chk, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "invalid region name");
    }
    if (scope != NULL && !region_name_known(scope, items[1])) {
      return chk_fail(chk, items[1], ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown region");
    }
    anl_sem_type *inner = NULL;
    if (!resolve_type(chk, items[2], scope, &inner)) {
      return false;
    }
    if (sem_type_contains_rawptr(chk, inner)) {
      if (chk->failed) {
        return false;
      }
      return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "raw pointer types are not allowed in reference or slice types");
    }
    anl_sem_kind kind = ANL_SEM_REF;
    if (atom_is(head, "ref-mut")) {
      kind = ANL_SEM_REF_MUT;
    } else if (atom_is(head, "slice")) {
      kind = ANL_SEM_SLICE;
    } else if (atom_is(head, "slice-mut")) {
      kind = ANL_SEM_SLICE_MUT;
    }
    anl_sem_type *type = type_region_ref(chk, kind, items[1], inner);
    if (type == NULL) {
      return false;
    }
    *out = type;
    return true;
  }

  if (atom_is(head, "ffi")) {
    if (len != 3 || !is_qname_atom(items[1]) || !is_ident_atom(items[2])) {
      return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "FFI aggregate type must be (ffi BINDING TYPE)");
    }
    if (chk->ffi == NULL) {
      return chk_fail(chk, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                      "FFI aggregate type requires a binding environment");
    }
    const anl_ffi_binding *binding = anl_ffi_find_binding(
        chk->ffi, items[1]->as.atom.data, items[1]->as.atom.len);
    if (binding == NULL) {
      return chk_fail(chk, items[1], ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown FFI binding");
    }
    const anl_ffi_type_desc *desc = anl_ffi_find_type_desc(
        binding, items[2]->as.atom.data, items[2]->as.atom.len);
    anl_ffi_type ffi_type;
    if (desc == NULL || !anl_ffi_type_desc_info(desc, &ffi_type) ||
        ffi_type.size == 0) {
      return chk_fail(chk, items[2], ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown or incomplete FFI aggregate type");
    }
    anl_sem_type *type = type_ffi_agg(chk, desc, ffi_type.size, ffi_type.align);
    if (type == NULL) {
      return false;
    }
    *out = type;
    return true;
  }

  if (atom_is(head, "fn")) {
    if (len >= 2 && is_form(items[1], "type-params")) {
      return chk_fail(chk, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "function types cannot declare type parameters");
    }
    if (len != 4 && len != 5) {
      return chk_fail(
          chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
          "function type must be (fn (params TYPE...) (ret TYPE) (effects ...))");
    }
    const anl_sexpr *marker = len == 5 ? items[4] : NULL;
    bool method_marker = false;
    bool method_linear = false;
    const anl_sexpr *method_region = NULL;
    if (marker != NULL) {
      if (!is_form(marker, "method") || marker->as.list.len < 2u ||
          marker->as.list.len > 3u || !is_atom(marker->as.list.items[1]) ||
          (!atom_is(marker->as.list.items[1], "shared") &&
           !atom_is(marker->as.list.items[1], "linear")) ||
          (marker->as.list.len == 3u &&
           !is_ident_atom(marker->as.list.items[2]))) {
        return chk_fail(chk, marker, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "malformed method value type marker");
      }
      method_marker = true;
      method_linear = atom_is(marker->as.list.items[1], "linear");
      method_region = marker->as.list.len == 3u ? marker->as.list.items[2]
                                                : NULL;
    }
    const anl_sexpr *params = items[1];
    if (!is_form(params, "params")) {
      return chk_fail(chk, params, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "function type params must be (params TYPE...)");
    }
    const anl_sexpr *ret_form = items[2];
    if (!is_form(ret_form, "ret") || ret_form->as.list.len != 2) {
      return chk_fail(chk, ret_form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "function type ret must be (ret TYPE)");
    }
    unsigned effects = 0;
    if (!parse_effects_mask(chk, items[3], &effects)) {
      return false;
    }
    const size_t param_count = params->as.list.len - 1u;
    anl_sem_type **fn_params = NULL;
    if (param_count > 0) {
      fn_params = (anl_sem_type **)chk_alloc(
          chk, param_count, sizeof(anl_sem_type *), _Alignof(anl_sem_type *));
      if (fn_params == NULL) {
        return false;
      }
    }
    for (size_t i = 0; i < param_count; ++i) {
      anl_sem_type *param_type = NULL;
      if (!resolve_type(chk, params->as.list.items[i + 1u], NULL,
                        &param_type)) {
        return false;
      }
      if (sem_type_contains_rawptr(chk, param_type)) {
        if (chk->failed) {
          return false;
        }
        return chk_fail(chk, params->as.list.items[i + 1u],
                        ANL_DIAG_TYPE_INVALID, "TYPE",
                        "raw pointer types are not allowed in function types");
      }
      fn_params[i] = param_type;
    }
    anl_sem_type *ret_type = NULL;
    if (!resolve_type(chk, ret_form->as.list.items[1], NULL, &ret_type)) {
      return false;
    }
    if (sem_type_contains_rawptr(chk, ret_type)) {
      if (chk->failed) {
        return false;
      }
      return chk_fail(chk, ret_form->as.list.items[1],
                      ANL_DIAG_TYPE_INVALID, "TYPE",
                      "raw pointer types are not allowed in function types");
    }
    anl_sem_type *type =
        type_fn(chk, fn_params, param_count, ret_type, effects);
    if (type == NULL) {
      return false;
    }
    type->fn_method = method_marker;
    type->fn_linear = method_linear;
    type->fn_method_region = method_region;
    *out = type;
    return true;
  }

  if (atom_is(head, "closure") || atom_is(head, "capture-env")) {
    const bool is_closure = atom_is(head, "closure");
    if (is_closure) {
      size_t pos = 1u;
      bool unsafe = false;
      if (pos < len && is_form(items[pos], "safety")) {
        const anl_sexpr *s = items[pos];
        if (s->as.list.len != 2u || !is_atom(s->as.list.items[1]) ||
            !atom_is(s->as.list.items[1], "unsafe")) {
          return chk_fail(chk, s, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "malformed closure type");
        }
        unsafe = true;
        pos += 1u;
      }
      if (pos < len && is_form(items[pos], "type-params")) {
        return chk_fail(chk, items[pos], ANL_DIAG_UNSUPPORTED, "TYPE",
                        "generic closures are not supported in this version");
      }
      const anl_sexpr *closure_regions[64];
      size_t closure_region_count = 0u;
      if (pos < len && is_form(items[pos], "regions")) {
        const anl_sexpr *rf = items[pos];
        for (size_t ri = 1; ri < rf->as.list.len; ++ri) {
          const anl_sexpr *rname = rf->as.list.items[ri];
          if (!is_ident_atom(rname) || atom_is(rname, "frame") ||
              atom_is(rname, "static")) {
            return chk_fail(chk, rname, ANL_DIAG_TYPE_INVALID, "TYPE",
                            "invalid region parameter name");
          }
          for (size_t rj = 1; rj < ri; ++rj) {
            if (atoms_equal(rname, rf->as.list.items[rj])) {
              return chk_fail_fmt(chk, rname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                                  "duplicate region %.*s",
                                  (int)rname->as.atom.len,
                                  rname->as.atom.data);
            }
          }
          if (closure_region_count >= 64u) {
            return chk_fail(chk, rf, ANL_DIAG_TYPE_INVALID, "TYPE",
                            "too many closure regions");
          }
          closure_regions[closure_region_count++] = rname;
        }
        pos += 1u;
      }
      if (len - pos != 4u || !is_form(items[pos], "params") ||
          !is_form(items[pos + 1u], "ret") ||
          !is_form(items[pos + 2u], "effects") ||
          !is_form(items[pos + 3u], "captures")) {
        return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "malformed closure type");
      }
      const anl_sexpr *params = items[pos];
      const anl_sexpr *ret_form = items[pos + 1u];
      const anl_sexpr *effects_form = items[pos + 2u];
      const anl_sexpr *caps_form = items[pos + 3u];
      if (ret_form->as.list.len != 2u) {
        return chk_fail(chk, ret_form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "malformed closure type");
      }
      if (caps_form->as.list.len < 2u) {
        if (unsafe) {
          return chk_fail(
              chk, caps_form, ANL_DIAG_UNSUPPORTED, "TYPE",
              "unsafe closures without captures are not supported in this "
              "version");
        }
        return chk_fail(chk, caps_form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "closure type captures must not be empty");
      }
      const bool rawptr_allowed = anl_safety_permits_rawptr(unsafe);
      unsigned effects = 0;
      if (!parse_effects_mask(chk, effects_form, &effects)) return false;
      const size_t param_count = params->as.list.len - 1u;
      anl_sem_type **fn_params = NULL;
      if (param_count > 0u) {
        fn_params = (anl_sem_type **)chk_alloc(chk, param_count,
                                               sizeof(anl_sem_type *),
                                               _Alignof(anl_sem_type *));
        if (fn_params == NULL) return false;
      }
      for (size_t i = 0; i < param_count; ++i) {
        if (!resolve_type(chk, params->as.list.items[i + 1u], scope,
                          &fn_params[i])) {
          return false;
        }
        if (!rawptr_allowed && sem_type_contains_rawptr(chk, fn_params[i])) {
          return chk_fail(chk, params->as.list.items[i + 1u],
                          ANL_DIAG_TYPE_INVALID, "TYPE",
                          "raw pointer types are not allowed in closure types");
        }
      }
      anl_sem_type *ret_type = NULL;
      if (!resolve_type(chk, ret_form->as.list.items[1], scope, &ret_type)) {
        return false;
      }
      if (!rawptr_allowed && sem_type_contains_rawptr(chk, ret_type)) {
        return chk_fail(chk, ret_form->as.list.items[1],
                        ANL_DIAG_TYPE_INVALID, "TYPE",
                        "raw pointer types are not allowed in closure types");
      }
      const size_t capture_count = caps_form->as.list.len - 1u;
      anl_sem_capture *captures = (anl_sem_capture *)chk_alloc(
          chk, capture_count, sizeof(anl_sem_capture),
          _Alignof(anl_sem_capture));
      if (captures == NULL) return false;
      memset(captures, 0, capture_count * sizeof(anl_sem_capture));
      for (size_t i = 0; i < capture_count; ++i) {
        const anl_sexpr *cap = caps_form->as.list.items[i + 1u];
        if (!is_form(cap, "copy") && !is_form(cap, "move") &&
            !is_form(cap, "borrow") && !is_form(cap, "borrow-mut")) {
          return chk_fail(chk, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "malformed closure capture");
        }
        const bool is_copy = is_form(cap, "copy");
        const bool is_move = is_form(cap, "move");
        const bool is_borrow = is_form(cap, "borrow");
        const bool is_borrow_mut = is_form(cap, "borrow-mut");
        const size_t want = is_copy || is_move ? 2u : 3u;
        if (cap->as.list.len != want) {
          return chk_fail(chk, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "malformed closure capture");
        }
        const anl_sexpr *ty_expr = cap->as.list.items[want - 1u];
        anl_sem_type *cap_type = NULL;
        if (!resolve_type(chk, ty_expr, scope, &cap_type)) return false;
        if (!rawptr_allowed && sem_type_contains_rawptr(chk, cap_type)) {
          return chk_fail(chk, ty_expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "raw pointer types are not allowed in closure types");
        }
        if (is_copy) {
          if (!type_is_copy(cap_type)) {
            return chk_fail(chk, ty_expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                            "closure copy capture requires a Copy type");
          }
          captures[i].kind = ANL_CAPTURE_COPY;
        } else if (is_move) {
          captures[i].kind = ANL_CAPTURE_MOVE;
        } else {
          if (!is_ident_atom(cap->as.list.items[1])) {
            return chk_fail(chk, cap->as.list.items[1],
                            ANL_DIAG_TYPE_INVALID, "TYPE",
                            "malformed closure capture");
          }
          bool declared = false;
          for (size_t ri = 0; ri < closure_region_count; ++ri) {
            if (atoms_equal(closure_regions[ri], cap->as.list.items[1])) {
              declared = true;
              break;
            }
          }
          if (!declared) {
            return chk_fail(chk, cap->as.list.items[1],
                            ANL_DIAG_UNKNOWN_NAME, "NAME", "unknown region");
          }
          if (is_borrow_mut && cap_type->kind == ANL_SEM_SHARED) {
            return chk_fail(chk, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                            "cannot mutably borrow shared handle");
          }
          captures[i].kind =
              is_borrow_mut ? ANL_CAPTURE_BORROW_MUT : ANL_CAPTURE_BORROW;
          captures[i].region = cap->as.list.items[1];
          (void)is_borrow;
        }
        captures[i].type = cap_type;
      }
      const anl_sexpr **stored_regions = NULL;
      if (closure_region_count > 0u) {
        stored_regions = (const anl_sexpr **)chk_alloc(
            chk, closure_region_count, sizeof(const anl_sexpr *),
            _Alignof(const anl_sexpr *));
        if (stored_regions == NULL) return false;
        memcpy(stored_regions, closure_regions,
               closure_region_count * sizeof(const anl_sexpr *));
      }
      anl_sem_type *type = type_closure(chk, fn_params, param_count, ret_type,
                                        effects, captures, capture_count,
                                        stored_regions,
                                        closure_region_count, unsafe);
      if (type == NULL) return false;
      *out = type;
      return true;
    }
    if (len < 2u) {
      return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "malformed capture environment type");
    }
    const size_t capture_count = len - 1u;
    anl_sem_capture *captures = (anl_sem_capture *)chk_alloc(
        chk, capture_count, sizeof(anl_sem_capture), _Alignof(anl_sem_capture));
    if (captures == NULL) return false;
    memset(captures, 0, capture_count * sizeof(anl_sem_capture));
    for (size_t i = 0; i < capture_count; ++i) {
      const anl_sexpr *cap = items[i + 1u];
      const bool is_copy = is_form(cap, "copy");
      const bool is_move = is_form(cap, "move");
      const bool is_borrow = is_form(cap, "borrow");
      const bool is_borrow_mut = is_form(cap, "borrow-mut");
      const size_t want = is_copy || is_move ? 2u : 3u;
      if ((!is_copy && !is_move && !is_borrow && !is_borrow_mut) ||
          cap->as.list.len != want) {
        return chk_fail(chk, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "malformed capture environment type");
      }
      if ((is_borrow || is_borrow_mut) &&
          !is_ident_atom(cap->as.list.items[1])) {
        return chk_fail(chk, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "invalid region name");
      }
      const anl_sexpr *ty_expr = cap->as.list.items[want - 1u];
      anl_sem_type *cap_type = NULL;
      if (!resolve_type(chk, ty_expr, scope, &cap_type)) {
        return false;
      }
      if (is_copy && !type_is_copy(cap_type)) {
        return chk_fail(chk, ty_expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "closure copy capture requires a Copy type");
      }
      if (is_borrow_mut && cap_type->kind == ANL_SEM_SHARED) {
        return chk_fail(chk, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "cannot mutably borrow shared handle");
      }
      if (is_borrow || is_borrow_mut) {
        captures[i].kind = is_borrow_mut ? ANL_CAPTURE_BORROW_MUT
                                         : ANL_CAPTURE_BORROW;
        captures[i].region = cap->as.list.items[1];
      } else {
        captures[i].kind = is_move ? ANL_CAPTURE_MOVE : ANL_CAPTURE_COPY;
      }
      captures[i].type = cap_type;
    }
    anl_sem_type *type = type_capture_env(chk, captures, capture_count);
    if (type == NULL) return false;
    *out = type;
    return true;
  }

  const anl_sexpr *decl = module_type_decl_chk(chk, head);
  if (decl != NULL) {
    if (decl_type_params_form_chk(decl) == NULL) {
      return chk_fail_fmt(chk, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "type %.*s is not generic",
                          (int)head->as.atom.len, head->as.atom.data);
    }
    const size_t arity = type_decl_arity_chk(decl);
    if (len - 1u != arity) {
      return chk_fail_fmt(chk, expr, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                          "type %.*s expects %zu type argument%s, got %zu",
                          (int)head->as.atom.len, head->as.atom.data, arity,
                          arity == 1 ? "" : "s", len - 1u);
    }
    for (size_t i = 1; i < len; ++i) {
      if (!check_template_type(chk, items[i], NULL, false, true)) {
        return false;
      }
    }
    return chk_fail(chk, expr, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "generic type application requires monomorphization");
  }
  if (is_type_param_name_chk(head) &&
      head->as.atom.len > 0 && head->as.atom.data[0] >= 'A' &&
      head->as.atom.data[0] <= 'Z') {
    return chk_fail_fmt(chk, head, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown type %.*s", (int)head->as.atom.len,
                        head->as.atom.data);
  }
  return chk_fail(chk, expr, ANL_DIAG_TYPE_INVALID, "TYPE",
                  "unknown type form");
}

static bool function_signature_type(anl_type_checker *chk,
                                    const anl_fn_entry *entry,
                                    anl_sem_type **out) {
  *out = NULL;
  const anl_sexpr *regions = find_fn_field(entry->decl, "regions");
  const anl_sexpr *params = find_fn_field(entry->decl, "params");
  const anl_sexpr *ret_form = find_fn_field(entry->decl, "ret");
  const anl_sexpr *effects_form = find_fn_field(entry->decl, "effects");
  if (params == NULL || ret_form == NULL || ret_form->as.list.len != 2 ||
      effects_form == NULL) {
    return chk_fail(chk, entry->decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed function signature");
  }
  anl_region_scope scope = {.regions_form = regions, .extra = NULL};
  unsigned effects = 0;
  if (!parse_effects_mask(chk, effects_form, &effects)) {
    return false;
  }
  const size_t param_count = params->as.list.len - 1u;
  anl_sem_type **fn_params = NULL;
  if (param_count > 0) {
    fn_params = (anl_sem_type **)chk_alloc(
        chk, param_count, sizeof(anl_sem_type *), _Alignof(anl_sem_type *));
    if (fn_params == NULL) {
      return false;
    }
  }
  for (size_t i = 0; i < param_count; ++i) {
    const anl_sexpr *param = params->as.list.items[i + 1u];
    if (!is_list(param) || param->as.list.len != 2) {
      return chk_fail(chk, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "malformed function parameter");
    }
    if (!resolve_type(chk, param->as.list.items[1], &scope, &fn_params[i])) {
      return false;
    }
  }
  anl_sem_type *ret_type = NULL;
  if (!resolve_type(chk, ret_form->as.list.items[1], &scope, &ret_type)) {
    return false;
  }
  anl_sem_type *type =
      type_fn(chk, fn_params, param_count, ret_type, effects);
  if (type == NULL) {
    return false;
  }
  *out = type;
  return true;
}

static const anl_sexpr *check_new_list(anl_type_checker *chk,
                                       const anl_sexpr *like,
                                       const anl_sexpr *const *items,
                                       size_t len) {
  anl_sexpr *node = (anl_sexpr *)chk_alloc(chk, 1u, sizeof(anl_sexpr),
                                           _Alignof(anl_sexpr));
  anl_sexpr **copy = (anl_sexpr **)chk_alloc(
      chk, len > 0u ? len : 1u, sizeof(anl_sexpr *),
      _Alignof(anl_sexpr *));
  if (node == NULL || copy == NULL) {
    return NULL;
  }
  memset(node, 0, sizeof(*node));
  node->kind = ANL_SEXPR_LIST;
  node->span = like != NULL ? like->span : (anl_span){0, 0};
  node->as.list.items = copy;
  node->as.list.len = len;
  for (size_t i = 0; i < len; ++i) {
    copy[i] = (anl_sexpr *)items[i];
  }
  return node;
}

static const anl_sexpr *check_subst_type(anl_type_checker *chk,
                                         const anl_sexpr *t,
                                         const anl_sexpr *params_inner,
                                         const anl_sexpr *const *args,
                                         size_t arg_count) {
  if (params_inner == NULL || t == NULL) return t;
  if (is_atom(t)) {
    for (size_t i = 0; i < params_inner->as.list.len; ++i) {
      if (atoms_equal(params_inner->as.list.items[i], t)) {
        return i < arg_count ? args[i] : t;
      }
    }
    return t;
  }
  if (!is_list(t) || t->as.list.len == 0u ||
      !is_atom(t->as.list.items[0])) {
    return t;
  }
  const anl_sexpr *const *items = (const anl_sexpr *const *)t->as.list.items;
  const size_t len = t->as.list.len;
  const anl_sexpr *head = items[0];
  if (atom_is(head, "effects") || atom_is(head, "ffi")) return t;
  if (atom_is(head, "ref") || atom_is(head, "ref-mut") ||
      atom_is(head, "slice") || atom_is(head, "slice-mut")) {
    if (len != 3u) return t;
    const anl_sexpr *inner =
        check_subst_type(chk, items[2], params_inner, args, arg_count);
    if (inner == NULL || inner == items[2]) return t;
    const anl_sexpr *parts[3] = {head, items[1], inner};
    return check_new_list(chk, t, parts, 3u);
  }
  if (atom_is(head, "array")) {
    if (len != 3u) return t;
    const anl_sexpr *elem =
        check_subst_type(chk, items[1], params_inner, args, arg_count);
    if (elem == NULL || elem == items[1]) return t;
    const anl_sexpr *parts[3] = {head, elem, items[2]};
    return check_new_list(chk, t, parts, 3u);
  }
  if (atom_is(head, "params")) {
    const anl_sexpr **out = (const anl_sexpr **)chk_alloc(
        chk, len > 0u ? len : 1u, sizeof(anl_sexpr *),
        _Alignof(anl_sexpr *));
    if (out == NULL) return NULL;
    out[0] = head;
    for (size_t i = 1; i < len; ++i) {
      out[i] = check_subst_type(chk, items[i], params_inner, args, arg_count);
      if (out[i] == NULL) return NULL;
    }
    return check_new_list(chk, t, out, len);
  }
  if (atom_is(head, "ret") && len == 2u) {
    const anl_sexpr *inner =
        check_subst_type(chk, items[1], params_inner, args, arg_count);
    if (inner == NULL || inner == items[1]) return t;
    const anl_sexpr *parts[2] = {head, inner};
    return check_new_list(chk, t, parts, 2u);
  }
  if (atom_is(head, "fn") && (len == 4u || len == 5u)) {
    const anl_sexpr *new_params =
        check_subst_type(chk, items[1], params_inner, args, arg_count);
    const anl_sexpr *new_ret =
        check_subst_type(chk, items[2], params_inner, args, arg_count);
    if (new_params == NULL || new_ret == NULL) return NULL;
    if (new_params == items[1] && new_ret == items[2]) return t;
    if (len == 5u) {
      const anl_sexpr *parts[5] = {head, new_params, new_ret, items[3],
                                   items[4]};
      return check_new_list(chk, t, parts, 5u);
    }
    const anl_sexpr *parts[4] = {head, new_params, new_ret, items[3]};
    return check_new_list(chk, t, parts, 4u);
  }
  const anl_sexpr **out = (const anl_sexpr **)chk_alloc(
      chk, len, sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (out == NULL) return NULL;
  out[0] = head;
  bool changed = false;
  for (size_t i = 1; i < len; ++i) {
    out[i] = check_subst_type(chk, items[i], params_inner, args, arg_count);
    if (out[i] == NULL) return NULL;
    if (out[i] != items[i]) changed = true;
  }
  if (!changed) return t;
  return check_new_list(chk, t, out, len);
}

static bool function_signature_type_subst(anl_type_checker *chk,
                                          const anl_sexpr *decl,
                                          const anl_sexpr *params_inner,
                                          const anl_sexpr *const *args,
                                          size_t arg_count,
                                          anl_sem_type **out) {
  *out = NULL;
  const anl_sexpr *regions = find_fn_field(decl, "regions");
  const anl_sexpr *params = find_fn_field(decl, "params");
  const anl_sexpr *ret_form = find_fn_field(decl, "ret");
  const anl_sexpr *effects_form = find_fn_field(decl, "effects");
  if (params == NULL || ret_form == NULL || ret_form->as.list.len != 2 ||
      effects_form == NULL) {
    return chk_fail(chk, decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed function signature");
  }
  anl_region_scope scope = {.regions_form = regions, .extra = NULL};
  unsigned effects = 0;
  if (!parse_effects_mask(chk, effects_form, &effects)) {
    return false;
  }
  const size_t param_count = params->as.list.len - 1u;
  anl_sem_type **fn_params = NULL;
  if (param_count > 0) {
    fn_params = (anl_sem_type **)chk_alloc(
        chk, param_count, sizeof(anl_sem_type *), _Alignof(anl_sem_type *));
    if (fn_params == NULL) {
      return false;
    }
  }
  for (size_t i = 0; i < param_count; ++i) {
    const anl_sexpr *param = params->as.list.items[i + 1u];
    if (!is_list(param) || param->as.list.len != 2) {
      return chk_fail(chk, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "malformed function parameter");
    }
    const anl_sexpr *ptype = check_subst_type(
        chk, param->as.list.items[1], params_inner, args, arg_count);
    if (ptype == NULL ||
        !resolve_type(chk, ptype, &scope, &fn_params[i])) {
      return false;
    }
  }
  const anl_sexpr *rtype = check_subst_type(
      chk, ret_form->as.list.items[1], params_inner, args, arg_count);
  anl_sem_type *ret_type = NULL;
  if (rtype == NULL || !resolve_type(chk, rtype, &scope, &ret_type)) {
    return false;
  }
  anl_sem_type *type = type_fn(chk, fn_params, param_count, ret_type, effects);
  if (type == NULL) {
    return false;
  }
  *out = type;
  return true;
}

/* Named type field helpers. */static const anl_sexpr *field_form_name(const anl_sexpr *field) {
  return field->as.list.items[1];
}

static const anl_sexpr *field_form_type(const anl_sexpr *field) {
  return field->as.list.items[2];
}

static const anl_sexpr *find_struct_field(const anl_named_type *named,
                                         const anl_sexpr *field_name) {
  const anl_sexpr *decl = named->decl;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (!is_form(field, "field") || field->as.list.len != 3) {
      continue;
    }
    if (atoms_equal(field_form_name(field), field_name)) {
      return field;
    }
  }
  return NULL;
}

static size_t struct_field_count(const anl_named_type *named) {
  size_t count = 0;
  const anl_sexpr *decl = named->decl;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (is_form(field, "field") && field->as.list.len == 3) {
      count += 1;
    }
  }
  return count;
}

static const anl_sexpr *find_variant(const anl_named_type *named,
                                    const anl_sexpr *variant_name) {
  const anl_sexpr *decl = named->decl;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *variant = decl->as.list.items[i];
    if (atoms_equal(variant->as.list.items[1], variant_name)) {
      return variant;
    }
  }
  return NULL;
}

static const anl_sexpr *find_variant_field(const anl_sexpr *variant,
                                          const anl_sexpr *field_name) {
  for (size_t i = 2; i < variant->as.list.len; ++i) {
    const anl_sexpr *field = variant->as.list.items[i];
    if (atoms_equal(field_form_name(field), field_name)) {
      return field;
    }
  }
  return NULL;
}

static size_t variant_field_count(const anl_sexpr *variant) {
  return variant->as.list.len - 2;
}

static bool resolve_named_field_type(anl_type_checker *chk,
                                     const anl_sexpr *field,
                                     anl_sem_type **out) {
  if (!resolve_type(chk, field_form_type(field), NULL, out)) {
    return false;
  }
  if (*out != NULL && (*out)->kind == ANL_SEM_VECTOR) {
    return chk_fail(chk, field, ANL_DIAG_TYPE_INVALID, "TYPE",
                    (*out)->bits == 256
                        ? "u8x32 is not allowed as a struct or enum field type"
                        : "u8x16 is not allowed as a struct or enum field type");
  }
  return true;
}

/* Module table construction. */

static bool build_named_types(anl_type_checker *chk) {
  const anl_sexpr *section = chk->module->types;
  if (section == NULL) {
    return true;
  }
  for (size_t i = 1; i < section->as.list.len; ++i) {
    const anl_sexpr *decl = section->as.list.items[i];
    if (decl_type_params_form_chk(decl) != NULL) {
      continue;
    }
    const anl_sexpr **items = (const anl_sexpr **)decl->as.list.items;
    anl_named_type *named = (anl_named_type *)anl_arena_alloc(
        chk->arena, sizeof(anl_named_type), _Alignof(anl_named_type));
    if (named == NULL) {
      chk_oom(chk);
      return false;
    }
    named->name = items[2];
    named->decl = decl;
    if (atom_is(items[1], "struct")) {
      named->kind = ANL_NAMED_STRUCT;
    } else if (atom_is(items[1], "enum")) {
      named->kind = ANL_NAMED_ENUM;
    } else {
      named->kind = ANL_NAMED_OPAQUE;
    }
    named->next = chk->named_types;
    chk->named_types = named;
  }
  return true;
}

static void gen_annotate_instance_diag(anl_type_checker *chk,
                                       const anl_gen_instance *inst);
static const char *gen_instance_context(anl_type_checker *chk,
                                        const anl_gen_instance *inst);

static bool check_named_type_fields_one(anl_type_checker *chk,
                                        anl_named_type *named) {
    if (named->kind == ANL_NAMED_STRUCT) {
      anl_repr_kind repr = ANL_REPR_NONE;
      if (!anl_layout_decl_repr(named->decl, &repr)) {
        return chk_fail(chk, named->decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "invalid or duplicate repr annotation on struct");
      }
      for (size_t i = 3; i < named->decl->as.list.len; ++i) {
        const anl_sexpr *field = named->decl->as.list.items[i];
        if (!is_form(field, "field") || field->as.list.len != 3) {
          continue;
        }
        anl_sem_type *type = NULL;
        if (!resolve_named_field_type(chk, field, &type)) {
          return false;
        }
        if (repr != ANL_REPR_NONE) {
          if (!sem_type_is_repr_field(type)) {
            return chk_fail(chk, field->as.list.items[2],
                            ANL_DIAG_TYPE_INVALID, "TYPE",
                            "invalid field type in repr(C) struct");
          }
        } else if (sem_type_contains_rawptr(chk, type)) {
          if (chk->failed) {
            return false;
          }
          return chk_fail(chk, field->as.list.items[2],
                          ANL_DIAG_TYPE_INVALID, "TYPE",
                          "raw pointer types are not allowed in ordinary struct fields");
        }
      }
      if (repr != ANL_REPR_NONE) {
        const anl_sexpr *types = chk->module->types;
        size_t sz = 0;
        size_t al = 0;
        if (!anl_layout_size_align(types, named->name, &sz, &al)) {
          return chk_fail(chk, named->name, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "invalid repr(C) struct layout");
        }
      }
    } else if (named->kind == ANL_NAMED_ENUM) {
      for (size_t i = 3; i < named->decl->as.list.len; ++i) {
        const anl_sexpr *variant = named->decl->as.list.items[i];
        if (!is_form(variant, "variant")) {
          continue;
        }
        for (size_t j = 2; j < variant->as.list.len; ++j) {
          anl_sem_type *type = NULL;
          if (!resolve_named_field_type(chk, variant->as.list.items[j],
                                        &type)) {
            return false;
          }
          if (sem_type_contains_rawptr(chk, type)) {
            if (chk->failed) {
              return false;
            }
            return chk_fail(chk, variant->as.list.items[j]->as.list.items[2],
                            ANL_DIAG_TYPE_INVALID, "TYPE",
                            "raw pointer types are not allowed in enum payloads");
          }
        }
      }
    }
  return true;
}

static bool check_named_type_fields(anl_type_checker *chk,
                                    anl_gen_instance **insts,
                                    size_t inst_count) {
  for (anl_named_type *named = chk->named_types; named != NULL;
       named = named->next) {
    if (!check_named_type_fields_one(chk, named)) {
      for (size_t i = 0; i < inst_count; ++i) {
        if (insts[i] != NULL && insts[i]->is_type &&
            insts[i]->decl == named->decl) {
          gen_annotate_instance_diag(chk, insts[i]);
          break;
        }
      }
      return false;
    }
  }
  return true;
}

static bool build_functions(anl_type_checker *chk) {
  const anl_sexpr *sections[2] = {chk->module->imports, chk->module->functions};
  const bool flags[2] = {true, false};
  for (size_t s = 0; s < 2; ++s) {
    const anl_sexpr *section = sections[s];
    if (section == NULL) {
      continue;
    }
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *decl = section->as.list.items[i];
      anl_fn_entry *entry = (anl_fn_entry *)anl_arena_alloc(
          chk->arena, sizeof(anl_fn_entry), _Alignof(anl_fn_entry));
      if (entry == NULL) {
        chk_oom(chk);
        return false;
      }
      entry->decl = decl;
      entry->name = decl->as.list.items[1];
      entry->is_import = flags[s];
      entry->next = chk->functions;
      chk->functions = entry;
    }
  }
  return true;
}

/* Function checking. */

static anl_local_binding *find_local(anl_fn_ctx *fc, const char *name,
                                    size_t length) {
  for (anl_local_binding *local = fc->locals; local != NULL;
       local = local->next) {
    if (local->name->as.atom.len == length &&
        memcmp(local->name->as.atom.data, name, length) == 0) {
      return local;
    }
  }
  return NULL;
}

static bool add_local(anl_fn_ctx *fc, const anl_sexpr *name, anl_sem_type *type,
                      bool is_param) {
  if (find_local(fc, name->as.atom.data, name->as.atom.len) != NULL) {
    return chk_fail(fc->checker, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                    "duplicate local name");
  }
  anl_local_binding *binding = (anl_local_binding *)anl_arena_alloc(
      fc->checker->arena, sizeof(anl_local_binding),
      _Alignof(anl_local_binding));
  if (binding == NULL) {
    chk_oom(fc->checker);
    return false;
  }
  binding->name = name;
  binding->type = type;
  binding->is_param = is_param;
  binding->next = fc->locals;
  fc->locals = binding;
  return true;
}

static anl_temp_binding *find_temp(anl_fn_ctx *fc, const anl_sexpr *name) {
  for (anl_temp_binding *temp = fc->temps; temp != NULL; temp = temp->next) {
    if (atoms_equal(temp->name, name)) {
      return temp;
    }
  }
  return NULL;
}

static bool block_dominates(const anl_fn_ctx *fc, size_t def, size_t use) {
  if (def == use) {
    return true;
  }
  if (fc->dom == NULL || def >= fc->block_count || use >= fc->block_count) {
    return false;
  }
  const uint64_t word = fc->dom[use * fc->words + def / 64];
  return (word & ((uint64_t)1 << (def % 64))) != 0;
}

static bool declare_loan(anl_fn_ctx *fc, const anl_sexpr *name) {
  if (!is_sigil_ident(name, '!')) {
    return chk_fail(fc->checker, name, ANL_DIAG_TYPE_INVALID, "NAME",
                    "loan id must be !name");
  }
  for (anl_loan_binding *loan = fc->loans; loan != NULL; loan = loan->next) {
    if (atoms_equal(loan->name, name)) {
      return chk_fail(fc->checker, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                      "duplicate loan id");
    }
  }
  anl_loan_binding *binding = (anl_loan_binding *)anl_arena_alloc(
      fc->checker->arena, sizeof(anl_loan_binding),
      _Alignof(anl_loan_binding));
  if (binding == NULL) {
    chk_oom(fc->checker);
    return false;
  }
  binding->name = name;
  binding->next = fc->loans;
  fc->loans = binding;
  return true;
}

static bool require_loan(anl_fn_ctx *fc, const anl_sexpr *name) {
  if (!is_sigil_ident(name, '!')) {
    return chk_fail(fc->checker, name, ANL_DIAG_TYPE_INVALID, "NAME",
                    "loan id must be !name");
  }
  for (anl_loan_binding *loan = fc->loans; loan != NULL; loan = loan->next) {
    if (atoms_equal(loan->name, name)) {
      return true;
    }
  }
  return chk_fail(fc->checker, name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                  "unknown loan id");
}

static bool lookup_temp(anl_fn_ctx *fc, const anl_sexpr *expr,
                        anl_sem_type **out) {
  *out = NULL;
  if (!is_temp_atom(expr)) {
    return chk_fail(fc->checker, expr, ANL_DIAG_TYPE_INVALID, "NAME",
                    "expected a %TEMP operand");
  }
  anl_temp_binding *temp = find_temp(fc, expr);
  if (temp == NULL) {
    return chk_fail(fc->checker, expr, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown temporary");
  }
  if (!block_dominates(fc, temp->block, fc->current_block)) {
    return chk_fail(fc->checker, expr, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "temporary is not defined in a dominating block");
  }
  *out = temp->type;
  return true;
}

static bool define_temp(anl_fn_ctx *fc, const anl_sexpr *name, anl_sem_type *type) {
  if (find_temp(fc, name) != NULL) {
    return chk_fail(fc->checker, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                    "duplicate temporary definition");
  }
  anl_temp_binding *binding = (anl_temp_binding *)anl_arena_alloc(
      fc->checker->arena, sizeof(anl_temp_binding),
      _Alignof(anl_temp_binding));
  if (binding == NULL) {
    chk_oom(fc->checker);
    return false;
  }
  binding->name = name;
  binding->type = type;
  binding->block = fc->current_block;
  binding->next = fc->temps;
  fc->temps = binding;
  return true;
}

static bool resolve_place(anl_fn_ctx *fc, const anl_sexpr *expr,
                          anl_sem_type **out);

static bool resolve_deref_operand(anl_fn_ctx *fc, const anl_sexpr *expr,
                                  anl_sem_type **out) {
  if (is_atom(expr) && is_temp_atom(expr)) {
    return lookup_temp(fc, expr, out);
  }
  return resolve_place(fc, expr, out);
}

static bool resolve_place(anl_fn_ctx *fc, const anl_sexpr *expr,
                          anl_sem_type **out) {
  *out = NULL;
  if (is_atom(expr)) {
    if (!is_sigil_ident(expr, '$')) {
      return chk_fail(fc->checker, expr, ANL_DIAG_PLACE_INVALID, "TYPE",
                      "place root must be a $local");
    }
    anl_local_binding *local =
        find_local(fc, expr->as.atom.data + 1, expr->as.atom.len - 1);
    if (local == NULL) {
      return chk_fail(fc->checker, expr, ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown local");
    }
    *out = local->type;
    return true;
  }

  if (!is_list(expr) || expr->as.list.len == 0 ||
      !is_atom(expr->as.list.items[0])) {
    return chk_fail(fc->checker, expr, ANL_DIAG_PLACE_INVALID, "TYPE",
                    "invalid place expression");
  }
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  const anl_sexpr *head = items[0];

  if (atom_is(head, "field")) {
    if (len != 3 || !is_ident_atom(items[2])) {
      return chk_fail(fc->checker, expr, ANL_DIAG_PLACE_INVALID, "TYPE",
                      "field place must be (field PLACE FIELD)");
    }
    anl_sem_type *base = NULL;
    if (!resolve_place(fc, items[1], &base)) {
      return false;
    }
    if (base->kind != ANL_SEM_NAMED ||
        base->named->kind != ANL_NAMED_STRUCT) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_PLACE_INVALID, "TYPE",
                      "field projection requires a struct place");
    }
    const anl_sexpr *field = find_struct_field(base->named, items[2]);
    if (field == NULL) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown struct field");
    }
    return resolve_named_field_type(fc->checker, field, out);
  }

  if (atom_is(head, "index")) {
    if (len != 3) {
      return chk_fail(fc->checker, expr, ANL_DIAG_PLACE_INVALID, "TYPE",
                      "index place must be (index PLACE N)");
    }
    size_t index = 0;
    if (!parse_unsigned_atom(items[2], &index)) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_PLACE_INVALID, "TYPE",
                      "index place needs a constant unsigned index");
    }
    anl_sem_type *base = NULL;
    if (!resolve_place(fc, items[1], &base)) {
      return false;
    }
    if (base->kind != ANL_SEM_ARRAY) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_PLACE_INVALID, "TYPE",
                      "constant index place requires an array");
    }
    if (index >= base->length) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_PLACE_INVALID, "TYPE",
                      "constant index is out of bounds");
    }
    *out = base->element;
    return true;
  }

  if (atom_is(head, "deref")) {
    if (len != 2) {
      return chk_fail(fc->checker, expr, ANL_DIAG_PLACE_INVALID, "TYPE",
                      "deref place takes one operand");
    }
    anl_sem_type *operand = NULL;
    if (!resolve_deref_operand(fc, items[1], &operand)) {
      return false;
    }
    switch (operand->kind) {
      case ANL_SEM_OWN:
      case ANL_SEM_SHARED:
      case ANL_SEM_REF:
      case ANL_SEM_REF_MUT:
      case ANL_SEM_PTR:
      case ANL_SEM_PTR_MUT:
        *out = operand->inner;
        return true;
      default:
        return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                        "dereference requires a pointer, handle, or reference");
    }
  }

  if (atom_is(head, "variant")) {
    if (len != 4 || !is_ident_atom(items[2]) || !is_ident_atom(items[3])) {
      return chk_fail(fc->checker, expr, ANL_DIAG_PLACE_INVALID, "TYPE",
                      "variant place must be (variant PLACE VARIANT FIELD)");
    }
    anl_sem_type *base = NULL;
    if (!resolve_place(fc, items[1], &base)) {
      return false;
    }
    if (base->kind != ANL_SEM_NAMED ||
        base->named->kind != ANL_NAMED_ENUM) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_PLACE_INVALID, "TYPE",
                      "variant projection requires an enum place");
    }
    const anl_sexpr *variant = find_variant(base->named, items[2]);
    if (variant == NULL) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown enum variant");
    }
    const anl_sexpr *field = find_variant_field(variant, items[3]);
    if (field == NULL) {
      return chk_fail(fc->checker, items[3], ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown variant field");
    }
    return resolve_named_field_type(fc->checker, field, out);
  }

  if (atom_is(head, "result.ok-place")) {
    if (len != 2) {
      return chk_fail(fc->checker, expr, ANL_DIAG_PLACE_INVALID, "TYPE",
                      "result place must be (result.ok-place PLACE)");
    }
    anl_sem_type *base = NULL;
    if (!resolve_place(fc, items[1], &base)) {
      return false;
    }
    if (base->kind != ANL_SEM_RESULT) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_PLACE_INVALID, "TYPE",
                      "result payload projection requires a result place");
    }
    *out = base->inner;
    return true;
  }

  return chk_fail(fc->checker, expr, ANL_DIAG_PLACE_INVALID, "TYPE",
                  "unknown place form");
}

static bool resolve_operand_value(anl_fn_ctx *fc, const anl_sexpr *expr,
                                  anl_sem_type **out) {
  if (is_atom(expr) && is_temp_atom(expr)) {
    return lookup_temp(fc, expr, out);
  }
  return resolve_place(fc, expr, out);
}

typedef enum anl_place_mut_kind {
  ANL_PLACE_MUT_OK = 0,
  ANL_PLACE_MUT_SHARED,
  ANL_PLACE_MUT_IMMUT_REF,
  ANL_PLACE_MUT_IMMUT_SLICE,
  ANL_PLACE_MUT_IMMUT_PTR
} anl_place_mut_kind;

typedef enum anl_place_life_kind {
  ANL_PLACE_LIFE_UNKNOWN = 0,
  ANL_PLACE_LIFE_FRAME,
  ANL_PLACE_LIFE_REGION
} anl_place_life_kind;

static anl_place_mut_kind place_mut_kind(anl_fn_ctx *fc,
                                         const anl_sexpr *place) {
  const anl_sexpr *cur = place;
  while (is_list(cur) && cur->as.list.len >= 2 &&
         is_atom(cur->as.list.items[0])) {
    const anl_sexpr *h = cur->as.list.items[0];
    if (atom_is(h, "field") || atom_is(h, "index") ||
        atom_is(h, "variant") ||
        (atom_is(h, "result.ok-place") && cur->as.list.len == 2)) {
      cur = cur->as.list.items[1];
      continue;
    }
    if (atom_is(h, "deref") && cur->as.list.len == 2) {
      anl_sem_type *op = NULL;
      if (!resolve_deref_operand(fc, cur->as.list.items[1], &op) ||
          op == NULL) {
        return ANL_PLACE_MUT_OK;
      }
      switch (op->kind) {
        case ANL_SEM_SHARED:
          return ANL_PLACE_MUT_SHARED;
        case ANL_SEM_REF:
          return ANL_PLACE_MUT_IMMUT_REF;
        case ANL_SEM_SLICE:
          return ANL_PLACE_MUT_IMMUT_SLICE;
        case ANL_SEM_PTR:
          return ANL_PLACE_MUT_IMMUT_PTR;
        default:
          return ANL_PLACE_MUT_OK;
      }
    }
    return ANL_PLACE_MUT_OK;
  }
  return ANL_PLACE_MUT_OK;
}

static bool check_place_writable(anl_fn_ctx *fc, const anl_sexpr *place,
                                 const anl_sexpr *at, bool for_move) {
  const anl_place_mut_kind kind = place_mut_kind(fc, place);
  if (kind == ANL_PLACE_MUT_OK) {
    return true;
  }
  const char *msg = "shared payload is immutable";
  if (kind == ANL_PLACE_MUT_SHARED) {
    msg = for_move ? "cannot move out of shared payload"
                   : "shared payload is immutable";
  } else if (kind == ANL_PLACE_MUT_IMMUT_REF) {
    msg = for_move ? "cannot move out of an immutable reference"
                   : "cannot mutate through an immutable reference";
  } else if (kind == ANL_PLACE_MUT_IMMUT_SLICE) {
    msg = for_move ? "cannot move out of an immutable slice"
                   : "cannot mutate through an immutable slice";
  } else {
    msg = for_move ? "cannot move out of an immutable pointer"
                   : "cannot mutate through an immutable pointer";
  }
  return chk_fail(fc->checker, at, ANL_DIAG_TYPE_INVALID, "TYPE", msg);
}

static anl_place_life_kind place_lifetime_region(anl_fn_ctx *fc,
                                                const anl_sexpr *place,
                                                const anl_sexpr **out_region) {
  if (out_region != NULL) *out_region = NULL;
  const anl_sexpr *cur = place;
  while (is_list(cur) && cur->as.list.len >= 2 &&
         is_atom(cur->as.list.items[0])) {
    const anl_sexpr *h = cur->as.list.items[0];
    if (atom_is(h, "field") || atom_is(h, "index") ||
        atom_is(h, "variant") ||
        (atom_is(h, "result.ok-place") && cur->as.list.len == 2)) {
      cur = cur->as.list.items[1];
      continue;
    }
    if (atom_is(h, "deref") && cur->as.list.len == 2) {
      anl_sem_type *op = NULL;
      if (!resolve_deref_operand(fc, cur->as.list.items[1], &op) ||
          op == NULL) {
        return ANL_PLACE_LIFE_UNKNOWN;
      }
      if (op->kind == ANL_SEM_REF || op->kind == ANL_SEM_REF_MUT ||
          op->kind == ANL_SEM_SLICE || op->kind == ANL_SEM_SLICE_MUT) {
        if (out_region != NULL) *out_region = op->region;
        return op->region != NULL ? ANL_PLACE_LIFE_REGION
                                  : ANL_PLACE_LIFE_UNKNOWN;
      }
      if (op->kind == ANL_SEM_OWN || op->kind == ANL_SEM_SHARED) {
        return ANL_PLACE_LIFE_FRAME;
      }
      return ANL_PLACE_LIFE_UNKNOWN;
    }
    return ANL_PLACE_LIFE_UNKNOWN;
  }
  if (is_atom(cur) && is_sigil_ident(cur, '$')) {
    return ANL_PLACE_LIFE_FRAME;
  }
  return ANL_PLACE_LIFE_UNKNOWN;
}

static anl_sexpr atom_view(const char *text) {
  anl_sexpr e;
  memset(&e, 0, sizeof(e));
  e.kind = ANL_SEXPR_ATOM;
  e.as.atom.data = text;
  e.as.atom.len = strlen(text);
  return e;
}

static bool check_region_atom(anl_fn_ctx *fc, const anl_sexpr *atom) {
  if (!is_ident_atom(atom)) {
    return chk_fail(fc->checker, atom, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "invalid region name");
  }
  if (!region_name_known(&fc->scope, atom)) {
    return chk_fail(fc->checker, atom, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown region");
  }
  return true;
}

static bool resolve_inline_type(anl_fn_ctx *fc, const anl_sexpr *expr,
                                anl_sem_type **out) {
  return resolve_type(fc->checker, expr, &fc->scope, out);
}

static bool check_int_literal(const anl_sexpr *atom, bool is_signed) {
  if (!is_atom(atom) || atom->as.atom.len == 0) {
    return false;
  }
  const char *text = atom->as.atom.data;
  const size_t len = atom->as.atom.len;
  size_t start = 0;
  if (text[0] == '-') {
    if (!is_signed || len == 1) {
      return false;
    }
    start = 1;
  }
  for (size_t i = start; i < len; ++i) {
    if (!is_digit((unsigned char)text[i])) {
      return false;
    }
  }
  return true;
}

static bool check_float_literal(const anl_sexpr *atom) {
  if (!is_atom(atom) || atom->as.atom.len == 0) {
    return false;
  }
  bool has_digit = false;
  for (size_t i = 0; i < atom->as.atom.len; ++i) {
    unsigned char c = (unsigned char)atom->as.atom.data[i];
    if (is_digit(c)) {
      has_digit = true;
    } else if (c != '+' && c != '-' && c != '.' && c != 'e' && c != 'E') {
      return false;
    }
  }
  return has_digit;
}

/* Instruction checking. */

static bool expect_type(anl_fn_ctx *fc, const anl_sexpr *at,
                        const anl_sem_type *actual,
                        const anl_sem_type *expected) {
  if (!type_equal(actual, expected)) {
    return chk_fail(fc->checker, at, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "operand type does not match");
  }
  return true;
}

static bool type_is_raw_ptr_type(const anl_sem_type *type) {
  return type != NULL &&
         (type->kind == ANL_SEM_PTR || type->kind == ANL_SEM_PTR_MUT);
}

static bool type_is_raw_u8_ptr(const anl_sem_type *type, bool require_mut) {
  if (type == NULL) {
    return false;
  }
  if (type->kind != ANL_SEM_PTR && type->kind != ANL_SEM_PTR_MUT) {
    return false;
  }
  if (require_mut && type->kind != ANL_SEM_PTR_MUT) {
    return false;
  }
  return type->inner != NULL && type->inner->kind == ANL_SEM_INT &&
         type->inner->bits == 8 && !type->inner->is_signed;
}

/* One-way weakening: (ptr-mut T) is assignable to (ptr T). */
static bool type_is_assignable(const anl_sem_type *actual,
                               const anl_sem_type *expected) {
  if (type_equal(actual, expected)) {
    return true;
  }
  if (actual != NULL && expected != NULL &&
      actual->kind == ANL_SEM_PTR_MUT && expected->kind == ANL_SEM_PTR) {
    return type_equal(actual->inner, expected->inner);
  }
  return false;
}

static bool expect_assignable(anl_fn_ctx *fc, const anl_sexpr *at,
                              const anl_sem_type *actual,
                              const anl_sem_type *expected) {
  if (!type_is_assignable(actual, expected)) {
    return chk_fail(fc->checker, at, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "operand type does not match");
  }
  return true;
}

static bool ptr_load_store_target_valid(const anl_sem_type *type) {
  if (type == NULL) {
    return false;
  }
  switch (type->kind) {
    case ANL_SEM_BOOL:
      return true;
    case ANL_SEM_INT:
      return type->bits == 8 || type->bits == 16 || type->bits == 32 ||
             type->bits == 64;
    case ANL_SEM_FLOAT:
      return type->bits == 32 || type->bits == 64;
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      return true;
    default:
      return false;
  }
}

static bool is_core_addr_place_expr(const anl_sexpr *expr) {
  if (is_atom(expr)) {
    return is_sigil_ident(expr, '$');
  }
  if (!is_list(expr) || expr->as.list.len != 3 ||
      !is_atom(expr->as.list.items[0])) {
    return false;
  }
  const anl_sexpr *head = expr->as.list.items[0];
  if (atom_is(head, "field")) {
    return is_ident_atom(expr->as.list.items[2]) &&
           is_core_addr_place_expr(expr->as.list.items[1]);
  }
  if (atom_is(head, "index")) {
    size_t index = 0;
    return parse_unsigned_atom(expr->as.list.items[2], &index) &&
           is_core_addr_place_expr(expr->as.list.items[1]);
  }
  return false;
}

typedef struct anl_region_map_entry {
  const anl_sexpr *formal;
  const anl_sexpr *actual;
} anl_region_map_entry;

typedef struct anl_region_map {
  anl_region_map_entry *entries;
  size_t len;
  size_t cap;
} anl_region_map;

static bool formal_region_index(const anl_sexpr *regions_form,
                                const anl_sexpr *name, size_t *out) {
  if (regions_form == NULL) {
    return false;
  }
  for (size_t i = 1; i < regions_form->as.list.len; ++i) {
    if (atoms_equal(regions_form->as.list.items[i], name)) {
      *out = i;
      return true;
    }
  }
  return false;
}

static bool region_map_lookup(const anl_region_map *map, const anl_sexpr *formal,
                              const anl_sexpr **out) {
  for (size_t i = 0; i < map->len; ++i) {
    if (atoms_equal(map->entries[i].formal, formal)) {
      *out = map->entries[i].actual;
      return true;
    }
  }
  return false;
}

static bool region_map_bind(anl_fn_ctx *fc, const anl_sexpr *regions_form,
                            anl_region_map *map, const anl_sexpr *formal,
                            const anl_sexpr *actual, const anl_sexpr *at) {
  (void)regions_form;
  const anl_sexpr *existing = NULL;
  if (region_map_lookup(map, formal, &existing)) {
    if (atoms_equal(existing, actual)) {
      return true;
    }
    return chk_fail(fc->checker, at, ANL_DIAG_E_REGION_RELATION, "V12",
                    "region parameter maps to different actual regions");
  }
  if (map->len == map->cap) {
    return chk_fail(fc->checker, at, ANL_DIAG_INTERNAL, "TYPE",
                    "region map overflow");
  }
  map->entries[map->len].formal = formal;
  map->entries[map->len].actual = actual;
  map->len += 1;
  return true;
}

static bool type_match_regions(anl_fn_ctx *fc, const anl_sexpr *regions_form,
                               const anl_sem_type *formal,
                               const anl_sem_type *actual, anl_region_map *map,
                               const anl_sexpr *at) {
  if (formal->kind == ANL_SEM_PTR && actual->kind == ANL_SEM_PTR_MUT) {
    if (!type_equal(formal->inner, actual->inner)) {
      return chk_fail(fc->checker, at, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "raw pointer target type does not match");
    }
    return true;
  }
  if (formal->kind != actual->kind) {
    return chk_fail(fc->checker, at, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "operand type does not match");
  }
  switch (formal->kind) {
    case ANL_SEM_UNIT:
    case ANL_SEM_BOOL:
    case ANL_SEM_STRING:
    case ANL_SEM_REGION_TOKEN:
      return true;
    case ANL_SEM_INT:
      if (formal->bits != actual->bits ||
          formal->is_signed != actual->is_signed) {
        return chk_fail(fc->checker, at, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "integer type does not match");
      }
      return true;
    case ANL_SEM_FLOAT:
      if (formal->bits != actual->bits) {
        return chk_fail(fc->checker, at, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "float type does not match");
      }
      return true;
    case ANL_SEM_NAMED:
      if (formal->named != actual->named) {
        return chk_fail(fc->checker, at, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "named type does not match");
      }
      return true;
    case ANL_SEM_ARRAY:
      if (formal->length != actual->length) {
        return chk_fail(fc->checker, at, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "array length does not match");
      }
      return type_match_regions(fc, regions_form, formal->element,
                                actual->element, map, at);
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_RESULT:
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      return type_match_regions(fc, regions_form, formal->inner,
                                actual->inner, map, at);
    case ANL_SEM_LIBRARY:
      return atoms_equal(formal->region, actual->region) &&
             formal->library_name_len == actual->library_name_len &&
             memcmp(formal->library_name, actual->library_name,
                    formal->library_name_len) == 0;
    case ANL_SEM_EXTERN_FN:
      return atoms_equal(formal->region, actual->region) &&
             formal->ffi_fn == actual->ffi_fn;
    case ANL_SEM_FFI_AGG:
      return formal->ffi_desc == actual->ffi_desc &&
             formal->ffi_size == actual->ffi_size &&
             formal->ffi_align == actual->ffi_align;
    case ANL_SEM_CALLBACK_FN:
      return formal->callback_fn == actual->callback_fn;
    case ANL_SEM_VECTOR:
      return formal->bits == actual->bits;
    case ANL_SEM_DYN:
      if (!atoms_equal(formal->dyn_trait, actual->dyn_trait)) {
        return chk_fail(fc->checker, at, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "operand type does not match");
      }
      return true;
    case ANL_SEM_FN:
      if (!type_equal(formal, actual)) {
        return chk_fail(fc->checker, at, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "function type does not match");
      }
      return true;
    case ANL_SEM_CLOSURE:
    case ANL_SEM_CAPTURE_ENV:
      if (!type_equal(formal, actual)) {
        return chk_fail(fc->checker, at, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "closure type does not match");
      }
      return true;
    case ANL_SEM_REF:
    case ANL_SEM_REF_MUT:
    case ANL_SEM_SLICE:
    case ANL_SEM_SLICE_MUT:
      if (!type_match_regions(fc, regions_form, formal->inner, actual->inner,
                              map, at)) {
        return false;
      }
      if (atoms_equal(formal->region, actual->region)) {
        return true;
      }
      if (formal_region_index(regions_form, formal->region, &(size_t){0})) {
        return region_map_bind(fc, regions_form, map, formal->region,
                               actual->region, at);
      }
      if (regions_form == NULL) {
        return chk_fail(fc->checker, at, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "reference region does not match");
      }
      return chk_fail(fc->checker, at, ANL_DIAG_E_REGION_RELATION, "V12",
                      "reference region does not match declared parameter");
  }
  return false;
}

static bool type_substitute_regions(anl_type_checker *chk,
                                    const anl_sexpr *regions_form,
                                    const anl_region_map *map,
                                    const anl_sem_type *type,
                                    const anl_sexpr *at, anl_sem_type **out) {
  switch (type->kind) {
    case ANL_SEM_UNIT:
    case ANL_SEM_BOOL:
    case ANL_SEM_INT:
    case ANL_SEM_FLOAT:
    case ANL_SEM_STRING:
    case ANL_SEM_NAMED:
    case ANL_SEM_REGION_TOKEN:
    case ANL_SEM_LIBRARY:
    case ANL_SEM_EXTERN_FN:
    case ANL_SEM_FFI_AGG:
    case ANL_SEM_CALLBACK_FN:
    case ANL_SEM_VECTOR:
    case ANL_SEM_FN:
    case ANL_SEM_DYN:
    case ANL_SEM_CLOSURE:
    case ANL_SEM_CAPTURE_ENV:
      *out = (anl_sem_type *)type;
      return true;
    case ANL_SEM_ARRAY: {
      anl_sem_type *element = NULL;
      if (!type_substitute_regions(chk, regions_form, map, type->element, at,
                                   &element)) {
        return false;
      }
      *out = type_array(chk, element, type->length);
      return *out != NULL;
    }
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_RESULT:
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT: {
      anl_sem_type *inner = NULL;
      if (!type_substitute_regions(chk, regions_form, map, type->inner, at,
                                   &inner)) {
        return false;
      }
      anl_sem_kind kind = type->kind;
      *out = type_wrapped(chk, kind, inner);
      return *out != NULL;
    }
    case ANL_SEM_REF:
    case ANL_SEM_REF_MUT:
    case ANL_SEM_SLICE:
    case ANL_SEM_SLICE_MUT: {
      const anl_sexpr *actual_region = type->region;
      const anl_sexpr *mapped = NULL;
      if (region_map_lookup(map, type->region, &mapped)) {
        actual_region = mapped;
      } else if (formal_region_index(regions_form, type->region,
                                     &(size_t){0})) {
        return chk_fail(chk, at, ANL_DIAG_E_REGION_RELATION, "V12",
                        "return region parameter cannot be inferred");
      }
      anl_sem_type *inner = NULL;
      if (!type_substitute_regions(chk, regions_form, map, type->inner, at,
                                   &inner)) {
        return false;
      }
      *out = type_region_ref(chk, type->kind, actual_region, inner);
      return *out != NULL;
    }
  }
  return false;
}

static bool region_atom_index(anl_fn_ctx *fc, const anl_sexpr *name,
                               size_t *out) {
  if (atom_is(name, "frame")) {
    *out = 0;
    return true;
  }
  if (atom_is(name, "static")) {
    *out = 1;
    return true;
  }
  if (fc->regions_form != NULL) {
    for (size_t i = 1; i < fc->regions_form->as.list.len; ++i) {
      if (atoms_equal(fc->regions_form->as.list.items[i], name)) {
        *out = i + 1u;
        return true;
      }
    }
  }
  size_t idx = 2u + (fc->regions_form != NULL
                         ? fc->regions_form->as.list.len - 1u
                         : 0u);
  for (const anl_region_binding *r = fc->scope.extra; r != NULL; r = r->next) {
    if (atoms_equal(r->name, name)) {
      *out = idx;
      return true;
    }
  }
  return false;
}

static bool region_outlives_in_caller(anl_fn_ctx *fc, const anl_sexpr *longer,
                                      const anl_sexpr *shorter) {
  const size_t param_count =
      fc->regions_form != NULL ? fc->regions_form->as.list.len - 1u : 0u;
  size_t dyn_count = 0;
  for (const anl_region_binding *r = fc->scope.extra; r != NULL; r = r->next) {
    dyn_count += 1;
  }
  const size_t total = 2u + param_count + dyn_count;
  uint8_t *matrix =
      (uint8_t *)chk_alloc(fc->checker, total, total, 1);
  if (matrix == NULL) {
    return false;
  }
  memset(matrix, 0, total * total);

  for (size_t i = 0; i < total; ++i) {
    matrix[i * total + i] = 1;
    matrix[1u * total + i] = 1; /* static outlives every region */
  }
  for (size_t p = 0; p < param_count; ++p) {
    matrix[(p + 2u) * total + 0u] = 1; /* parameter outlives frame */
    for (size_t d = 0; d < dyn_count; ++d) {
      matrix[(p + 2u) * total + (2u + param_count + d)] = 1;
    }
  }
  for (size_t d = 0; d < dyn_count; ++d) {
    matrix[0u * total + (2u + param_count + d)] = 1;
  }

  for (size_t i = 2; i < fc->fn->as.list.len; ++i) {
    const anl_sexpr *field = fc->fn->as.list.items[i];
    if (!is_form(field, "outlives") || field->as.list.len != 3) {
      continue;
    }
    size_t a = 0;
    size_t b = 0;
    if (region_atom_index(fc, field->as.list.items[1], &a) &&
        region_atom_index(fc, field->as.list.items[2], &b)) {
      matrix[a * total + b] = 1;
    }
  }
  for (size_t k = 0; k < total; ++k) {
    for (size_t i = 0; i < total; ++i) {
      if (matrix[i * total + k] == 0) {
        continue;
      }
      for (size_t j = 0; j < total; ++j) {
        if (matrix[k * total + j] != 0) {
          matrix[i * total + j] = 1;
        }
      }
    }
  }
  size_t a = 0;
  size_t b = 0;
  if (!region_atom_index(fc, longer, &a) ||
      !region_atom_index(fc, shorter, &b)) {
    return false;
  }
  return matrix[a * total + b] != 0;
}

static bool mapped_region(const anl_sexpr *regions_form,
                          const anl_region_map *map, const anl_sexpr *formal,
                          const anl_sexpr **out) {
  if (region_map_lookup(map, formal, out)) {
    return true;
  }
  if (formal_region_index(regions_form, formal, &(size_t){0})) {
    return false;
  }
  *out = formal;
  return true;
}

static bool check_call(anl_fn_ctx *fc, const anl_sexpr *form,
                       anl_sem_type **result_type, bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len >= 2 && is_list(items[1])) {
    const anl_sexpr *target = items[1];
    if (!is_form(target, "inst") || target->as.list.len < 2 ||
        !is_ident_atom(target->as.list.items[1])) {
      return chk_fail(fc->checker, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "inst must be (inst NAME TYPE...)");
    }
    const anl_sexpr *name = target->as.list.items[1];
    anl_fn_entry *entry = find_function(fc->checker, name);
    if (entry == NULL) {
      return chk_fail(fc->checker, name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown function");
    }
    const anl_sexpr *tparams_form = fn_type_params_form_chk(entry->decl);
    if (tparams_form == NULL) {
      return chk_fail_fmt(fc->checker, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "function %.*s is not generic",
                          (int)name->as.atom.len, name->as.atom.data);
    }
    const anl_sexpr *inner = type_params_inner_chk(tparams_form);
    const size_t arity = is_list(inner) ? inner->as.list.len : 0u;
    const size_t actual = target->as.list.len - 2u;
    if (actual != arity) {
      return chk_fail_fmt(
          fc->checker, target, ANL_DIAG_TYPE_MISMATCH, "TYPE",
          "function %.*s expects %zu type argument%s, got %zu",
          (int)name->as.atom.len, name->as.atom.data, arity,
          arity == 1 ? "" : "s", actual);
    }
    for (size_t i = 2; i < target->as.list.len; ++i) {
      if (!check_template_type(fc->checker, target->as.list.items[i], NULL,
                               true, false)) {
        return false;
      }
    }
    return chk_fail(fc->checker, target, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "generic function instantiation requires monomorphization");
  }
  if (len < 2 ||
      (!is_ident_atom(items[1]) && !is_generated_symbol_atom(items[1]))) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "call must be (call NAME ARG...)");
  }
  anl_fn_entry *entry = find_function(fc->checker, items[1]);
  if (entry == NULL) {
    return chk_fail(fc->checker, items[1], ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown function");
  }
  if (fn_type_params_form_chk(entry->decl) != NULL) {
    return chk_fail_fmt(
        fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
        "function %.*s has type parameters; use (call (inst %.*s T...) ...)",
        (int)items[1]->as.atom.len, items[1]->as.atom.data,
        (int)items[1]->as.atom.len, items[1]->as.atom.data);
  }

  const anl_sexpr *callee_regions = find_fn_field(entry->decl, "regions");
  const anl_sexpr *callee_params = find_fn_field(entry->decl, "params");
  const anl_sexpr *callee_ret = find_fn_field(entry->decl, "ret");
  anl_region_scope callee_scope = {.regions_form = callee_regions,
                                  .extra = NULL};
  anl_region_map map;
  memset(&map, 0, sizeof(map));
  const size_t region_count =
      callee_regions != NULL ? callee_regions->as.list.len - 1u : 0u;
  map.cap = region_count;
  if (region_count > 0) {
    map.entries = (anl_region_map_entry *)chk_alloc(
        fc->checker, region_count, sizeof(anl_region_map_entry),
        _Alignof(anl_region_map_entry));
    if (map.entries == NULL) {
      return false;
    }
  }
  const size_t param_count = callee_params->as.list.len - 1;
  if (len - 2 != param_count) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "call argument count does not match function signature");
  }
  for (size_t i = 0; i < param_count; ++i) {
    const anl_sexpr *param = callee_params->as.list.items[i + 1];
    anl_sem_type *param_type = NULL;
    if (!resolve_type(fc->checker, param->as.list.items[1], &callee_scope,
                      &param_type)) {
      return false;
    }
    anl_sem_type *arg_type = NULL;
    if (!lookup_temp(fc, items[i + 2], &arg_type)) {
      return false;
    }
    if (!type_match_regions(fc, callee_regions, param_type, arg_type, &map,
                            items[i + 2])) {
      return false;
    }
  }

  for (size_t i = 2; i < entry->decl->as.list.len; ++i) {
    const anl_sexpr *field = entry->decl->as.list.items[i];
    if (!is_form(field, "outlives") || field->as.list.len != 3) {
      continue;
    }
    const anl_sexpr *actual_long = NULL;
    const anl_sexpr *actual_short = NULL;
    if (!mapped_region(callee_regions, &map, field->as.list.items[1],
                       &actual_long) ||
        !mapped_region(callee_regions, &map, field->as.list.items[2],
                       &actual_short)) {
      return chk_fail(fc->checker, form, ANL_DIAG_E_REGION_RELATION, "V12",
                      "callee outlives constraint mentions an unbound region");
    }
    if (!region_outlives_in_caller(fc, actual_long, actual_short)) {
      return chk_fail(fc->checker, form, ANL_DIAG_E_REGION_RELATION, "V12",
                      "caller regions do not satisfy callee outlives constraint");
    }
  }

  anl_sem_type *ret_type = NULL;
  if (!resolve_type(fc->checker, callee_ret->as.list.items[1], &callee_scope,
                    &ret_type)) {
    return false;
  }
  anl_sem_type *substituted = NULL;
  if (!type_substitute_regions(fc->checker, callee_regions, &map, ret_type,
                               form, &substituted)) {
    return false;
  }
  ret_type = substituted;
  *result_type = ret_type;
  *produces = ret_type->kind != ANL_SEM_UNIT;
  return true;
}

static bool check_fnref(anl_fn_ctx *fc, const anl_sexpr *form,
                        anl_sem_type **result_type, bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len == 2 && is_list(items[1])) {
    const anl_sexpr *target = items[1];
    if (!is_form(target, "inst") || target->as.list.len < 2 ||
        !is_atom(target->as.list.items[1]) ||
        !is_qname_atom(target->as.list.items[1])) {
      return chk_fail(fc->checker, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "inst must be (inst NAME TYPE...)");
    }
    const anl_sexpr *name = target->as.list.items[1];
    const anl_sexpr *decl = find_source_fn_decl(fc->checker, name);
    if (decl == NULL) {
      return chk_fail_fmt(fc->checker, name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown function %.*s",
                          (int)name->as.atom.len, name->as.atom.data);
    }
    const anl_sexpr *tparams_form = fn_type_params_form_chk(decl);
    if (tparams_form == NULL) {
      return chk_fail_fmt(fc->checker, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "function %.*s is not generic",
                          (int)name->as.atom.len, name->as.atom.data);
    }
    const anl_sexpr *inner = type_params_inner_chk(tparams_form);
    const size_t arity = is_list(inner) ? inner->as.list.len : 0u;
    const size_t actual = target->as.list.len - 2u;
    if (actual != arity) {
      return chk_fail_fmt(
          fc->checker, target, ANL_DIAG_TYPE_MISMATCH, "TYPE",
          "function %.*s expects %zu type argument%s, got %zu",
          (int)name->as.atom.len, name->as.atom.data, arity,
          arity == 1 ? "" : "s", actual);
    }
    if (function_is_unsafe(decl)) {
      return chk_fail(fc->checker, name, ANL_DIAG_UNSUPPORTED, "TYPE",
                      "fnref of an unsafe function is not supported");
    }
    const anl_sexpr *regions = find_fn_field(decl, "regions");
    if (regions != NULL && regions->as.list.len > 1) {
      return chk_fail(
          fc->checker, name, ANL_DIAG_UNSUPPORTED, "TYPE",
          "fnref of a function with region parameters is not supported");
    }
    const anl_sexpr *const *args =
        (const anl_sexpr *const *)(target->as.list.items + 2);
    anl_sem_type *sig = NULL;
    if (!function_signature_type_subst(fc->checker, decl, inner, args, actual,
                                       &sig)) {
      return false;
    }
    sig->fn_name = name;
    sig->fn_target = NULL;
    *result_type = sig;
    *produces = true;
    return true;
  }
  if (len != 2 || !is_atom(items[1]) || items[1]->as.atom.len == 0 ||
      (!is_qname_atom(items[1]) && !is_generated_symbol_atom(items[1]))) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "fnref must be (fnref FUNC)");
  }
  const anl_sexpr *name = items[1];
  anl_fn_entry *entry = find_function(fc->checker, name);
  if (entry == NULL) {
    if (find_local(fc, name->as.atom.data, name->as.atom.len) != NULL ||
        find_named_type(fc->checker, name) != NULL) {
      return chk_fail(fc->checker, name, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "fnref target is not a function");
    }
    return chk_fail(fc->checker, name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "function is not visible");
  }
  if (fn_type_params_form_chk(entry->decl) != NULL) {
    return chk_fail_fmt(
        fc->checker, name, ANL_DIAG_TYPE_INVALID, "TYPE",
        "generic function %.*s cannot be used as a function value",
        (int)name->as.atom.len, name->as.atom.data);
  }
  if (function_is_unsafe(entry->decl)) {
    return chk_fail(fc->checker, name, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "fnref of an unsafe function is not supported");
  }
  const anl_sexpr *regions = find_fn_field(entry->decl, "regions");
  if (regions != NULL && regions->as.list.len > 1) {
    return chk_fail(fc->checker, name, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "fnref of a function with region parameters is not supported");
  }
  anl_sem_type *sig = NULL;
  if (!function_signature_type(fc->checker, entry, &sig)) {
    return false;
  }
  sig->fn_name = name;
  sig->fn_target = entry;
  *result_type = sig;
  *produces = true;
  return true;
}

static bool check_indirect_call(anl_fn_ctx *fc, const anl_sexpr *form,
                                anl_sem_type **result_type, bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len < 2) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "call.indirect requires a function value temporary");
  }
  anl_sem_type *fn_type = NULL;
  if (!lookup_temp(fc, items[1], &fn_type)) {
    return false;
  }
  if (fn_type->kind != ANL_SEM_FN) {
    return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "call.indirect requires a function value");
  }
  if (len - 2u != fn_type->fn_param_count) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "call.fn argument count does not match function signature");
  }
  for (size_t i = 0; i < fn_type->fn_param_count; ++i) {
    anl_sem_type *arg_type = NULL;
    if (!lookup_temp(fc, items[i + 2u], &arg_type) ||
        !expect_type(fc, items[i + 2u], arg_type, fn_type->fn_params[i])) {
      return false;
    }
  }
  *result_type = fn_type->fn_ret;
  *produces = fn_type->fn_ret->kind != ANL_SEM_UNIT;
  return true;
}

static bool ffi_core_type(anl_type_checker *chk, const anl_ffi_type *ffi_type,
                          anl_sem_type **out) {
  *out = NULL;
  switch (ffi_type->kind) {
    case ANL_FFI_INT:
      if (ffi_type->bits != 8 && ffi_type->bits != 16 &&
          ffi_type->bits != 32 && ffi_type->bits != 64) {
        return false;
      }
      *out = type_basic(chk, ANL_SEM_INT, ffi_type->bits,
                        ffi_type->is_signed);
      return *out != NULL;
    case ANL_FFI_FLOAT:
      if (ffi_type->bits != 32 && ffi_type->bits != 64) {
        return false;
      }
      *out = type_basic(chk, ANL_SEM_FLOAT, ffi_type->bits, false);
      return *out != NULL;
    case ANL_FFI_BOOL:
      *out = type_basic(chk, ANL_SEM_BOOL, 0, false);
      return *out != NULL;
    case ANL_FFI_POINTER: {
      if (ffi_type->sig != NULL) {
        return false;
      }
      anl_sem_type *byte = type_basic(chk, ANL_SEM_INT, 8, false);
      if (byte == NULL) {
        return false;
      }
      *out = type_wrapped(chk, ANL_SEM_PTR, byte);
      return *out != NULL;
    }
    case ANL_FFI_AGGREGATE:
      if (ffi_type->desc == NULL) {
        if (ffi_type->array_element == NULL || ffi_type->array_count == 0u ||
            ffi_type->size == 0u) {
          return false;
        }
        anl_sem_type *element = NULL;
        if (!ffi_core_type(chk, ffi_type->array_element, &element)) {
          return false;
        }
        *out = type_array(chk, element, ffi_type->array_count);
        return *out != NULL;
      }
      if (ffi_type->size == 0 || ffi_type->align == 0) {
        return false;
      }
      *out = type_ffi_agg(chk, ffi_type->desc, ffi_type->size,
                          ffi_type->align);
      return *out != NULL;
    default:
      return false;
  }
}

static bool callback_signature_matches(anl_fn_ctx *fc,
                                       const anl_fn_entry *entry,
                                       const anl_ffi_sig *sig, size_t depth);

static bool core_type_matches_ffi(anl_fn_ctx *fc, const anl_sem_type *core,
                                  const anl_ffi_type *ffi, size_t depth) {
  if (depth > 8) {
    return false;
  }
  if (ffi->kind == ANL_FFI_POINTER && ffi->sig != NULL) {
    return core->kind == ANL_SEM_CALLBACK_FN && core->callback_fn != NULL &&
           callback_signature_matches(
               fc, (const anl_fn_entry *)core->callback_fn, ffi->sig, depth + 1);
  }
  if (ffi->kind == ANL_FFI_POINTER && ffi->sig == NULL) {
    return core->kind == ANL_SEM_PTR || core->kind == ANL_SEM_PTR_MUT;
  }
  anl_sem_type *expected = NULL;
  if (!ffi_core_type(fc->checker, ffi, &expected)) {
    return false;
  }
  return type_equal(core, expected);
}

static bool callback_signature_matches(anl_fn_ctx *fc,
                                       const anl_fn_entry *entry,
                                       const anl_ffi_sig *sig, size_t depth) {
  if (entry == NULL || sig == NULL || depth > 8) {
    return false;
  }
  const anl_sexpr *regions = find_fn_field(entry->decl, "regions");
  const anl_sexpr *params = find_fn_field(entry->decl, "params");
  const anl_sexpr *ret = find_fn_field(entry->decl, "ret");
  if (params == NULL || ret == NULL || ret->as.list.len != 2 ||
      params->as.list.len - 1u != sig->param_count) {
    return false;
  }
  anl_region_scope scope = {.regions_form = regions, .extra = NULL};
  for (size_t i = 0; i < sig->param_count; ++i) {
    anl_sem_type *core_param = NULL;
    if (!resolve_type(fc->checker,
                      params->as.list.items[i + 1]->as.list.items[1], &scope,
                      &core_param) ||
        !core_type_matches_ffi(fc, core_param, &sig->params[i], depth + 1)) {
      return false;
    }
  }
  if (sig->ret.kind == ANL_FFI_VOID) {
    anl_sem_type *unit = type_basic(fc->checker, ANL_SEM_UNIT, 0, false);
    anl_sem_type *core_ret = NULL;
    return unit != NULL &&
           resolve_type(fc->checker, ret->as.list.items[1], &scope,
                        &core_ret) &&
           type_equal(core_ret, unit);
  }
  anl_sem_type *core_ret = NULL;
  if (!resolve_type(fc->checker, ret->as.list.items[1], &scope, &core_ret)) {
    return false;
  }
  return core_type_matches_ffi(fc, core_ret, &sig->ret, depth + 1);
}

static bool require_unsafe_context(anl_fn_ctx *fc, const anl_sexpr *form,
                                   bool allow_unsafe) {
  if (fc->is_unsafe_fn || !allow_unsafe) {
    return true;
  }
  return chk_fail(fc->checker, form, ANL_DIAG_E_EXTERN_UNSAFE, "V16",
                  "unsafe operation requires an unsafe block or function");
}

static bool check_ffi_args(anl_fn_ctx *fc, const anl_sexpr *form,
                           const anl_ffi_function *ffi_fn, size_t arg_start,
                           anl_sem_type **result_type, bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const size_t arg_count = len - arg_start;
  if ((!ffi_fn->variadic && arg_count != ffi_fn->param_count) ||
      (ffi_fn->variadic && arg_count < ffi_fn->param_count)) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "FFI argument count does not match binding");
  }
  for (size_t i = 0; i < ffi_fn->param_count; ++i) {
    anl_sem_type *arg_type = NULL;
    if (!lookup_temp(fc, items[arg_start + i], &arg_type)) {
      return false;
    }
    const anl_ffi_type *ffi_type = &ffi_fn->params[i];
    if (ffi_type->kind == ANL_FFI_POINTER) {
      if (ffi_type->sig != NULL) {
        if (arg_type->kind != ANL_SEM_CALLBACK_FN ||
            arg_type->callback_fn == NULL ||
            !callback_signature_matches(
                fc, (const anl_fn_entry *)arg_type->callback_fn, ffi_type->sig,
                0)) {
          return chk_fail(fc->checker, items[arg_start + i],
                          ANL_DIAG_TYPE_MISMATCH, "TYPE",
                          "callback signature does not match binding");
        }
        continue;
      }
      if (arg_type->kind != ANL_SEM_PTR && arg_type->kind != ANL_SEM_PTR_MUT) {
        return chk_fail(fc->checker, items[arg_start + i],
                        ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "FFI pointer argument requires a raw pointer");
      }
      continue;
    }
    anl_sem_type *expected = NULL;
    if (!ffi_core_type(fc->checker, ffi_type, &expected)) {
      return chk_fail(fc->checker, items[arg_start + i],
                      ANL_DIAG_UNSUPPORTED, "V16",
                      "FFI by-value parameter type is not supported");
    }
    if (!expect_type(fc, items[arg_start + i], arg_type, expected)) {
      return false;
    }
  }
  for (size_t i = ffi_fn->param_count; i < arg_count; ++i) {
    anl_sem_type *arg_type = NULL;
    if (!lookup_temp(fc, items[arg_start + i], &arg_type)) {
      return false;
    }
    bool ok = false;
    if (arg_type->kind == ANL_SEM_BOOL ||
        (arg_type->kind == ANL_SEM_INT && arg_type->bits >= 8u &&
         arg_type->bits <= 64u) ||
        (arg_type->kind == ANL_SEM_FLOAT &&
         (arg_type->bits == 32u || arg_type->bits == 64u)) ||
        arg_type->kind == ANL_SEM_PTR || arg_type->kind == ANL_SEM_PTR_MUT) {
      ok = true;
    } else if (arg_type->kind == ANL_SEM_FFI_AGG &&
               arg_type->ffi_desc != NULL) {
      anl_ffi_type info;
      anl_sem_type *expected = NULL;
      ok = anl_ffi_type_desc_info(arg_type->ffi_desc, &info) &&
           info.size != 0u &&
           ffi_core_type(fc->checker, &info, &expected) &&
           type_equal(arg_type, expected);
    }
    if (arg_type->kind == ANL_SEM_CALLBACK_FN) {
      /* Variadic callback arguments are exported C function pointers passed
       * through the variadic GP/stack slots; defer signature support limits
       * to the callback trampoline / interpreter call planning. */
      if (arg_type->callback_fn == NULL) {
        return chk_fail(fc->checker, items[arg_start + i],
                        ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "variadic FFI argument type is not supported");
      }
      ok = true;
    }
    if (!ok) {
      return chk_fail(fc->checker, items[arg_start + i],
                      ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "variadic FFI argument type is not supported");
    }
  }
  if (ffi_fn->ret.kind == ANL_FFI_VOID) {
    *produces = false;
    return true;
  }
  anl_sem_type *ret_type = NULL;
  if (!ffi_core_type(fc->checker, &ffi_fn->ret, &ret_type)) {
    return chk_fail(fc->checker, form, ANL_DIAG_UNSUPPORTED, "V16",
                    "FFI by-value return type is not supported");
  }
  *result_type = ret_type;
  *produces = true;
  return true;
}

static bool check_extern_call(anl_fn_ctx *fc, const anl_sexpr *form,
                              bool allow_unsafe, anl_sem_type **result_type,
                              bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (!require_unsafe_context(fc, form, allow_unsafe)) {
    return false;
  }
  if (len < 3 || !is_atom(items[1]) || !is_atom(items[2])) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "call.extern must be (call.extern BINDING FN ARGS...)");
  }
  if (fc->checker->ffi == NULL) {
    return chk_fail(fc->checker, form, ANL_DIAG_UNSUPPORTED, "V16",
                    "C FFI checking requires a binding environment");
  }
  const anl_sexpr *binding_atom = items[1];
  const anl_sexpr *fn_atom = items[2];
  const anl_ffi_binding *binding = anl_ffi_find_binding(
      fc->checker->ffi, binding_atom->as.atom.data, binding_atom->as.atom.len);
  if (binding == NULL) {
    return chk_fail(fc->checker, binding_atom, ANL_DIAG_UNKNOWN_NAME, "V16",
                    "unknown FFI binding");
  }
  const anl_ffi_function *ffi_fn = anl_ffi_find_function(
      binding, fn_atom->as.atom.data, fn_atom->as.atom.len);
  if (ffi_fn == NULL) {
    return chk_fail(fc->checker, fn_atom, ANL_DIAG_UNKNOWN_NAME, "V16",
                    "unknown FFI binding function");
  }
  return check_ffi_args(fc, form, ffi_fn, 3, result_type, produces);
}

static bool check_fnptr_call(anl_fn_ctx *fc, const anl_sexpr *form,
                             bool allow_unsafe, anl_sem_type **result_type,
                             bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  if (form->as.list.len < 2) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "call.fnptr requires a function pointer temporary");
  }
  if (!require_unsafe_context(fc, form, allow_unsafe)) {
    return false;
  }
  anl_sem_type *fn_type = NULL;
  if (!lookup_temp(fc, items[1], &fn_type)) {
    return false;
  }
  if (fn_type->kind != ANL_SEM_EXTERN_FN || fn_type->ffi_fn == NULL) {
    return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "call.fnptr requires an extern function pointer");
  }
  return check_ffi_args(fc, form, fn_type->ffi_fn, 2, result_type, produces);
}

static bool native_module_path_suffix(const char *s, size_t n) {
  return s != NULL && n >= 7u && memcmp(s + n - 7u, ".anl.so", 7u) == 0;
}

static bool check_lib_op(anl_fn_ctx *fc, const anl_sexpr *form,
                         bool allow_unsafe, anl_sem_type **result_type,
                         bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];
  if (!require_unsafe_context(fc, form, allow_unsafe)) {
    return false;
  }
  if (atom_is(head, "lib.open")) {
    if (len != 3 || !is_ident_atom(items[1]) ||
        !is_string(items[2])) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "lib.open must be (lib.open REGION \"NAME\")");
    }
    const bool native =
        native_module_path_suffix(items[2]->as.string.data,
                                  items[2]->as.string.len);
    if (!native && fc->checker->ffi == NULL) {
      return chk_fail(fc->checker, form, ANL_DIAG_UNSUPPORTED, "V16",
                      "runtime library checking requires a binding environment");
    }
    if (fc->checker->ffi != NULL &&
        !anl_ffi_library_allowed(fc->checker->ffi, items[2]->as.string.data,
                                items[2]->as.string.len)) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_E_FFI_ABI, "V16",
                      "library is not allowed by project manifest");
    }
    anl_sem_type *type = type_library(fc->checker, items[1],
                                      items[2]->as.string.data,
                                      items[2]->as.string.len);
    if (type != NULL) type->native_module = native;
    *result_type = type;
    *produces = *result_type != NULL;
    return *produces;
  }
  if (atom_is(head, "lib.symbol") && len == 5 &&
      items[3]->kind == ANL_SEXPR_STRING) {
    if (!is_ident_atom(items[1]) || !is_list(items[4])) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "lib.symbol must be (lib.symbol REGION %LIB \"SYMBOL\" "
                      "(fn ...))");
    }
    anl_sem_type *handle = NULL;
    if (!lookup_temp(fc, items[2], &handle)) {
      return false;
    }
    if (handle->kind != ANL_SEM_LIBRARY ||
        !atoms_equal(handle->region, items[1])) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_E_FFI_ABI, "V16",
                      "library handle region does not match lib.symbol");
    }
    if (!handle->native_module) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_E_FFI_ABI, "V16",
                      "lib.symbol typed lookup requires a native .anl.so "
                      "handle");
    }
    const anl_sexpr *sym = items[3];
    if (sym->as.string.len == 0 || sym->as.string.len >= 512u) {
      return chk_fail(fc->checker, sym, ANL_DIAG_E_FFI_ABI, "V16",
                      "invalid native module symbol name");
    }
    anl_ffi_function *fn = NULL;
    char err[256];
    err[0] = '\0';
    anl_status st = anl_ffi_function_parse_type(
        fc->checker->arena, "native", 6u, sym->as.string.data,
        sym->as.string.len, items[4], &fn, err, sizeof err);
    if (st != ANL_OK) {
      return chk_fail_fmt(fc->checker, items[4], ANL_DIAG_UNSUPPORTED, "V16",
                          "native module symbol type: %s",
                          err[0] != '\0' ? err : "invalid signature");
    }
    *result_type = type_extern_fn(fc->checker, items[1], fn);
    if (*result_type != NULL) (*result_type)->native_module = true;
    *produces = *result_type != NULL;
    return *produces;
  }
  if (atom_is(head, "lib.symbol")) {
    if (len != 5 || !is_ident_atom(items[1]) || !is_atom(items[3]) ||
        !is_atom(items[4])) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "lib.symbol must be (lib.symbol REGION %LIB BINDING FN)");
    }
    if (fc->checker->ffi == NULL) {
      return chk_fail(fc->checker, form, ANL_DIAG_UNSUPPORTED, "V16",
                      "runtime library checking requires a binding environment");
    }
    anl_sem_type *handle = NULL;
    if (!lookup_temp(fc, items[2], &handle)) {
      return false;
    }
    if (handle->kind != ANL_SEM_LIBRARY ||
        !atoms_equal(handle->region, items[1])) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_E_FFI_ABI, "V16",
                      "library handle region does not match lib.symbol");
    }
    const anl_ffi_binding *binding = anl_ffi_find_binding(
        fc->checker->ffi, items[3]->as.atom.data, items[3]->as.atom.len);
    if (binding == NULL) {
      return chk_fail(fc->checker, items[3], ANL_DIAG_UNKNOWN_NAME, "V16",
                      "unknown FFI binding");
    }
    if (binding->runtime_name_len != handle->library_name_len ||
        memcmp(binding->runtime_name, handle->library_name,
               handle->library_name_len) != 0) {
      return chk_fail(fc->checker, items[3], ANL_DIAG_E_FFI_ABI, "V16",
                      "library does not match binding runtime name");
    }
    const anl_ffi_function *ffi_fn = anl_ffi_find_function(
        binding, items[4]->as.atom.data, items[4]->as.atom.len);
    if (ffi_fn == NULL) {
      return chk_fail(fc->checker, items[4], ANL_DIAG_UNKNOWN_NAME, "V16",
                      "unknown FFI binding function");
    }
    *result_type = type_extern_fn(fc->checker, items[1], ffi_fn);
    *produces = *result_type != NULL;
    return *produces;
  }
  if (len != 2) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "lib.close takes one library handle");
  }
  anl_sem_type *handle = NULL;
  if (!lookup_temp(fc, items[1], &handle)) {
    return false;
  }
  if (handle->kind != ANL_SEM_LIBRARY) {
    return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "lib.close requires a library handle");
  }
  return true;
}

static bool check_global_access(anl_fn_ctx *fc, const anl_sexpr *form,
                                bool allow_unsafe, anl_sem_type **result_type,
                                bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];
  if (!require_unsafe_context(fc, form, allow_unsafe)) {
    return false;
  }
  if (len < 3 || !is_atom(items[1]) || !is_atom(items[2])) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "extern.global must name a binding and a global");
  }
  if (fc->checker->ffi == NULL) {
    return chk_fail(fc->checker, form, ANL_DIAG_UNSUPPORTED, "V16",
                    "C FFI checking requires a binding environment");
  }
  const anl_ffi_binding *binding = anl_ffi_find_binding(
      fc->checker->ffi, items[1]->as.atom.data, items[1]->as.atom.len);
  if (binding == NULL) {
    return chk_fail(fc->checker, items[1], ANL_DIAG_UNKNOWN_NAME, "V16",
                    "unknown FFI binding");
  }
  const anl_ffi_global *global = anl_ffi_find_global(
      binding, items[2]->as.atom.data, items[2]->as.atom.len);
  if (global == NULL) {
    return chk_fail(fc->checker, items[2], ANL_DIAG_UNKNOWN_NAME, "V16",
                    "unknown FFI global");
  }
  anl_sem_type *core_type = NULL;
  if (!ffi_core_type(fc->checker, &global->type, &core_type)) {
    return chk_fail(fc->checker, form, ANL_DIAG_UNSUPPORTED, "V16",
                    "FFI global type is not supported by Core");
  }
  if (atom_is(head, "extern.global.get")) {
    if (len != 3) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "extern.global.get takes binding and global names");
    }
    *result_type = core_type;
    *produces = true;
    return true;
  }
  if (len != 4) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "extern.global.set takes binding, global, and value");
  }
  if (!global->mutable_value) {
    return chk_fail(fc->checker, items[2], ANL_DIAG_TYPE_INVALID, "V16",
                    "cannot write an immutable FFI global");
  }
  anl_sem_type *value_type = NULL;
  if (!lookup_temp(fc, items[3], &value_type)) {
    return false;
  }
  if (!expect_type(fc, items[3], value_type, core_type)) {
    return false;
  }
  return true;
}

static bool check_aggregate_ffi_op(anl_fn_ctx *fc, const anl_sexpr *form,
                                   anl_sem_type **result_type,
                                   bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];
  if (fc->checker->ffi == NULL) {
    return chk_fail(fc->checker, form, ANL_DIAG_UNSUPPORTED, "V16",
                    "FFI aggregate operations require a binding environment");
  }
  if (atom_is(head, "ffi.get")) {
    if (len != 3 || !is_atom(items[2])) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "ffi.get must be (ffi.get %TEMP FIELD)");
    }
    anl_sem_type *agg = NULL;
    if (!lookup_temp(fc, items[1], &agg)) {
      return false;
    }
    if (agg->kind != ANL_SEM_FFI_AGG || agg->ffi_desc == NULL ||
        !is_ident_atom(items[2])) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "ffi.get requires an FFI aggregate temporary and field");
    }
    const size_t count = anl_ffi_type_desc_field_count(agg->ffi_desc);
    for (size_t i = 0; i < count; ++i) {
      const anl_ffi_field_info *field =
          anl_ffi_type_desc_field(agg->ffi_desc, i);
      if (field != NULL && field->name_len == items[2]->as.atom.len &&
          memcmp(field->name, items[2]->as.atom.data,
                 field->name_len) == 0) {
        anl_sem_type *field_type = NULL;
        if (!ffi_core_type(fc->checker, &field->type, &field_type)) {
          return chk_fail(fc->checker, form, ANL_DIAG_UNSUPPORTED, "V16",
                          "FFI field type is not supported by Core");
        }
        *result_type = field_type;
        *produces = true;
        return true;
      }
    }
    return chk_fail(fc->checker, items[2], ANL_DIAG_UNKNOWN_NAME, "V16",
                    "unknown FFI aggregate field");
  }

  if (len < 3 || !is_qname_atom(items[1]) || !is_ident_atom(items[2])) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "ffi.make must be (ffi.make BINDING TYPE (field ...))");
  }
  const anl_ffi_binding *binding = anl_ffi_find_binding(
      fc->checker->ffi, items[1]->as.atom.data, items[1]->as.atom.len);
  if (binding == NULL) {
    return chk_fail(fc->checker, items[1], ANL_DIAG_UNKNOWN_NAME, "V16",
                    "unknown FFI binding");
  }
  const anl_ffi_type_desc *desc = anl_ffi_find_type_desc(
      binding, items[2]->as.atom.data, items[2]->as.atom.len);
  anl_ffi_type desc_type;
  if (desc == NULL || !anl_ffi_type_desc_info(desc, &desc_type) ||
      desc_type.size == 0) {
    return chk_fail(fc->checker, items[2], ANL_DIAG_UNKNOWN_NAME, "V16",
                    "unknown FFI aggregate type");
  }
  const size_t field_count = anl_ffi_type_desc_field_count(desc);
  for (size_t i = 3; i < len; ++i) {
    const anl_sexpr *field_form = items[i];
    if (!is_list(field_form) || field_form->as.list.len != 3 ||
        !atom_is(field_form->as.list.items[0], "field") ||
        !is_atom(field_form->as.list.items[1])) {
      return chk_fail(fc->checker, field_form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "ffi.make field must be (field NAME %TEMP)");
    }
    const anl_sexpr *name = field_form->as.list.items[1];
    const anl_ffi_field_info *found = NULL;
    for (size_t j = 0; j < field_count; ++j) {
      const anl_ffi_field_info *candidate =
          anl_ffi_type_desc_field(desc, j);
      if (candidate != NULL && candidate->name_len == name->as.atom.len &&
          memcmp(candidate->name, name->as.atom.data,
                 name->as.atom.len) == 0) {
        found = candidate;
        break;
      }
    }
    if (found == NULL) {
      return chk_fail(fc->checker, name, ANL_DIAG_UNKNOWN_NAME, "V16",
                      "unknown FFI aggregate field");
    }
    for (size_t j = 3; j < i; ++j) {
      const anl_sexpr *previous = items[j];
      if (is_list(previous) && previous->as.list.len == 3 &&
          atoms_equal(previous->as.list.items[1], name)) {
        return chk_fail(fc->checker, name, ANL_DIAG_DUPLICATE_NAME, "V16",
                        "duplicate field in ffi.make");
      }
    }
    anl_sem_type *value_type = NULL;
    anl_sem_type *expected = NULL;
    if (!lookup_temp(fc, field_form->as.list.items[2], &value_type) ||
        !ffi_core_type(fc->checker, &found->type, &expected) ||
        !expect_type(fc, field_form->as.list.items[2], value_type, expected)) {
      return false;
    }
  }
  if (anl_ffi_type_desc_is_union(desc)) {
    if (len <= 3u) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "ffi.make union requires at least one field");
    }
    if (len - 3u > field_count) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "ffi.make union has too many fields");
    }
  } else if (len - 3 != field_count) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "ffi.make must supply every aggregate field");
  }
  *result_type = type_ffi_agg(fc->checker, desc, desc_type.size,
                              desc_type.align);
  *produces = *result_type != NULL;
  return *produces;
}

static bool check_export_fnptr(anl_fn_ctx *fc, const anl_sexpr *form,
                               bool allow_unsafe, anl_sem_type **result_type,
                               bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  if (!require_unsafe_context(fc, form, allow_unsafe)) {
    return false;
  }
  if (form->as.list.len != 2 || !is_ident_atom(items[1])) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "export.fnptr takes a function name");
  }
  anl_fn_entry *entry = find_function(fc->checker, items[1]);
  if (entry == NULL) {
    return chk_fail(fc->checker, items[1], ANL_DIAG_UNKNOWN_NAME, "V16",
                    "unknown exported function");
  }
  if (!function_exported_c(entry->decl)) {
    return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "V16",
                    "function is not exported with C ABI");
  }
  *result_type = type_callback_fn(fc->checker, entry);
  *produces = *result_type != NULL;
  return *produces;
}

static bool parse_slice_index_atom(const anl_sexpr *atom, size_t *out) {
  if (!is_atom(atom) || atom->as.atom.len == 0) {
    return false;
  }
  size_t value = 0;
  for (size_t i = 0; i < atom->as.atom.len; ++i) {
    char c = atom->as.atom.data[i];
    if (c < '0' || c > '9') {
      return false;
    }
    size_t digit = (size_t)(c - '0');
    if (value > (SIZE_MAX - digit) / 10u) {
      return false;
    }
    value = value * 10u + digit;
  }
  *out = value;
  return true;
}

static bool check_slice_op(anl_fn_ctx *fc, const anl_sexpr *form,
                           anl_sem_type **result_type, bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];
  if (atom_is(head, "slice.len")) {
    if (len != 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "slice.len takes one temporary");
    }
    anl_sem_type *slice = NULL;
    if (!lookup_temp(fc, items[1], &slice)) {
      return false;
    }
    if (slice->kind != ANL_SEM_SLICE && slice->kind != ANL_SEM_SLICE_MUT) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "slice.len requires a slice");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = *result_type != NULL;
    return *produces;
  }
  if (len != 6 || !is_ident_atom(items[1])) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "slice.from must be (slice.from OP REGION !LOAN PLACE START LEN)");
  }
  if (!declare_loan(fc, items[2])) {
    return false;
  }
  anl_sem_type *array = NULL;
  if (!resolve_place(fc, items[3], &array)) {
    return false;
  }
  if (array->kind != ANL_SEM_ARRAY) {
    return chk_fail(fc->checker, items[3], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "slice.from requires a fixed array place");
  }
  size_t start = 0;
  size_t count = 0;
  bool start_dynamic = false;
  bool count_dynamic = false;
  if (is_temp_atom(items[4])) {
    anl_sem_type *bound_type = NULL;
    if (!lookup_temp(fc, items[4], &bound_type)) {
      return false;
    }
    if (!type_is_integer(bound_type)) {
      return chk_fail(fc->checker, items[4], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "slice bounds must be integers");
    }
    start_dynamic = true;
  } else if (!parse_slice_index_atom(items[4], &start)) {
    return chk_fail(fc->checker, items[4], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "slice bounds are out of range");
  }
  if (is_temp_atom(items[5])) {
    anl_sem_type *bound_type = NULL;
    if (!lookup_temp(fc, items[5], &bound_type)) {
      return false;
    }
    if (!type_is_integer(bound_type)) {
      return chk_fail(fc->checker, items[5], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "slice bounds must be integers");
    }
    count_dynamic = true;
  } else if (!parse_slice_index_atom(items[5], &count)) {
    return chk_fail(fc->checker, items[5], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "slice bounds are out of range");
  }
  if ((!start_dynamic && start > array->length) ||
      (!count_dynamic && count > array->length) ||
      (!start_dynamic && !count_dynamic &&
       count > array->length - start)) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "slice bounds are out of range");
  }
  const bool is_mut = atom_is(head, "slice.from.mut");
  if (is_mut && !check_place_writable(fc, items[3], items[3], false)) {
    return false;
  }
  *result_type = type_region_ref(
      fc->checker, is_mut ? ANL_SEM_SLICE_MUT : ANL_SEM_SLICE, items[1],
      array->element);
  *produces = *result_type != NULL;
  return *produces;
}

static bool check_result_op(anl_fn_ctx *fc, const anl_sexpr *form,
                            const char *op, anl_sem_type **result_type,
                            bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  if (form->as.list.len != 2) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "result operation takes one temporary");
  }
  const anl_sexpr *head = items[0];
  if (atom_is(head, "result.make-ok")) {
    anl_sem_type *input = NULL;
    if (!lookup_temp(fc, items[1], &input)) {
      return false;
    }
    *result_type = type_wrapped(fc->checker, ANL_SEM_RESULT, input);
    *produces = *result_type != NULL;
    return *result_type != NULL;
  }
  if (atom_is(head, "result.make-err")) {
    anl_sem_type *rt = NULL;
    if (!resolve_inline_type(fc, items[1], &rt)) {
      return false;
    }
    if (rt == NULL || rt->kind != ANL_SEM_RESULT) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "result.make-err requires a (result T) type");
    }
    *result_type = rt;
    *produces = true;
    return true;
  }
  anl_sem_type *input = NULL;
  if (atom_is(head, "result.is-ok")) {
    if (!resolve_operand_value(fc, items[1], &input)) {
      return false;
    }
  } else if (!lookup_temp(fc, items[1], &input)) {
    return false;
  }
  if (input->kind != ANL_SEM_RESULT) {
    return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "result operation requires a result value");
  }
  if (atom_is(form->as.list.items[0], "result.is-ok")) {
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true;
    return result_type != NULL;
  }
  if (atom_is(form->as.list.items[0], "result.take-ok")) {
    *result_type = input->inner;
    *produces = true;
    return true;
  }
  (void)op;
  *produces = false;
  return true;
}

static bool check_aggregate_ctor(anl_fn_ctx *fc, const anl_sexpr *form,
                                 anl_sem_type **result_type, bool *produces);
static bool check_owned_op(anl_fn_ctx *fc, const anl_sexpr *form,
                           anl_sem_type **result_type, bool *produces);
static bool check_region_index(anl_fn_ctx *fc, const anl_sexpr *form,
                               anl_sem_type **result_type, bool *produces);
static bool check_bytes_borrow_elem(anl_fn_ctx *fc, const anl_sexpr *form,
                                    anl_sem_type **result_type,
                                    bool *produces);
static bool check_numeric_op(anl_fn_ctx *fc, const anl_sexpr *form,
                             anl_sem_type **result_type, bool *produces);
static bool check_borrow_op(anl_fn_ctx *fc, const anl_sexpr *form,
                            anl_sem_type **result_type, bool *produces);

static bool check_ptr_op(anl_fn_ctx *fc, const anl_sexpr *form,
                         anl_sem_type **result_type, bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];
  *result_type = NULL;
  *produces = false;

  if (atom_is(head, "ptr.addr")) {
    if (len != 2 || !is_core_addr_place_expr(items[1])) {
      return chk_fail(fc->checker, form, ANL_DIAG_PLACE_INVALID, "TYPE",
                      "ptr.addr requires a place");
    }
    anl_sem_type *place_type = NULL;
    if (!resolve_place(fc, items[1], &place_type)) {
      return false;
    }
    if (!check_place_writable(fc, items[1], items[1], false)) {
      return false;
    }
    if (!sem_ptr_target_valid(fc->checker, place_type, 0)) {
      if (fc->checker->failed) {
        return false;
      }
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "invalid raw pointer target type");
    }
    *result_type = type_wrapped(fc->checker, ANL_SEM_PTR_MUT, place_type);
    *produces = *result_type != NULL;
    return *produces;
  }

  if (atom_is(head, "ptr.load")) {
    if (len != 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "ptr.load takes one temporary");
    }
    anl_sem_type *ptr = NULL;
    if (!lookup_temp(fc, items[1], &ptr)) {
      return false;
    }
    if (!type_is_raw_ptr_type(ptr)) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "ptr.load requires a raw pointer");
    }
    if (!ptr_load_store_target_valid(ptr->inner)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "ptr.load target type is not supported");
    }
    *result_type = ptr->inner;
    *produces = true;
    return true;
  }

  if (atom_is(head, "ptr.store")) {
    if (len != 3) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "ptr.store takes a pointer and a value");
    }
    anl_sem_type *ptr = NULL;
    anl_sem_type *value = NULL;
    if (!lookup_temp(fc, items[1], &ptr) ||
        !lookup_temp(fc, items[2], &value)) {
      return false;
    }
    if (!type_is_raw_ptr_type(ptr) || ptr->kind != ANL_SEM_PTR_MUT) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "ptr.store requires a mutable raw pointer");
    }
    if (!ptr_load_store_target_valid(ptr->inner)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "ptr.store target type is not supported");
    }
    if (!expect_assignable(fc, items[2], value, ptr->inner)) {
      return false;
    }
    *produces = false;
    return true;
  }

  if (atom_is(head, "ptr.offset")) {
    if (len != 3) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "ptr.offset takes a pointer and an offset");
    }
    anl_sem_type *ptr = NULL;
    anl_sem_type *offset = NULL;
    if (!lookup_temp(fc, items[1], &ptr) ||
        !lookup_temp(fc, items[2], &offset)) {
      return false;
    }
    if (!type_is_raw_ptr_type(ptr)) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "ptr.offset requires a raw pointer");
    }
    if (!type_is_integer(offset) || offset->bits != 64 ||
        !offset->is_signed) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "ptr.offset requires an i64 offset");
    }
    *result_type = ptr;
    *produces = true;
    return true;
  }

  if (atom_is(head, "ptr.to_u64")) {
    if (len != 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "ptr.to_u64 takes one temporary");
    }
    anl_sem_type *ptr = NULL;
    if (!lookup_temp(fc, items[1], &ptr)) {
      return false;
    }
    if (!type_is_raw_ptr_type(ptr)) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "ptr.to_u64 requires a raw pointer");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = *result_type != NULL;
    return *produces;
  }

  if (atom_is(head, "ptr.from_u64")) {
    if (len != 3) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "ptr.from_u64 takes a target type and a temporary");
    }
    anl_sem_type *target = NULL;
    if (!resolve_inline_type(fc, items[1], &target)) {
      return false;
    }
    if (!sem_ptr_target_valid(fc->checker, target, 0)) {
      if (fc->checker->failed) {
        return false;
      }
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "invalid raw pointer target type");
    }
    anl_sem_type *addr = NULL;
    if (!lookup_temp(fc, items[2], &addr)) {
      return false;
    }
    if (!type_is_integer(addr) || addr->bits != 64 || addr->is_signed) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "ptr.from_u64 requires a u64 address");
    }
    *result_type = type_wrapped(fc->checker, ANL_SEM_PTR_MUT, target);
    *produces = *result_type != NULL;
    return *produces;
  }

  if (atom_is(head, "ptr.null")) {
    if (len != 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "ptr.null takes one target type");
    }
    anl_sem_type *target = NULL;
    if (!resolve_inline_type(fc, items[1], &target)) {
      return false;
    }
    if (!sem_ptr_target_valid(fc->checker, target, 0)) {
      if (fc->checker->failed) {
        return false;
      }
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "invalid raw pointer target type");
    }
    *result_type = type_wrapped(fc->checker, ANL_SEM_PTR_MUT, target);
    *produces = *result_type != NULL;
    return *produces;
  }

  if (atom_is(head, "ptr.is_null")) {
    if (len != 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "ptr.is_null takes one temporary");
    }
    anl_sem_type *ptr = NULL;
    if (!lookup_temp(fc, items[1], &ptr)) {
      return false;
    }
    if (!type_is_raw_ptr_type(ptr)) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "ptr.is_null requires a raw pointer");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = *result_type != NULL;
    return *produces;
  }

  if (atom_is(head, "ptr.eq")) {
    if (len != 3) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "ptr.eq takes two temporaries");
    }
    anl_sem_type *a = NULL;
    anl_sem_type *b = NULL;
    if (!lookup_temp(fc, items[1], &a) ||
        !lookup_temp(fc, items[2], &b)) {
      return false;
    }
    if (!type_is_raw_ptr_type(a) || !type_is_raw_ptr_type(b) ||
        !type_equal(a->inner, b->inner)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "ptr.eq requires raw pointers with the same target type");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = *result_type != NULL;
    return *produces;
  }

  return chk_fail(fc->checker, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                  "unknown ptr instruction");
}

static bool sem_is_int_width(const anl_sem_type *type, unsigned bits,
                             bool is_signed) {
  return type != NULL && type->kind == ANL_SEM_INT && type->bits == bits &&
         type->is_signed == is_signed;
}

static bool sync_ordering_range_ok(anl_fn_ctx *fc, const anl_sexpr *form,
                                   const anl_sexpr *ord) {
  for (size_t i = 0; i < fc->block_count; ++i) {
    const anl_sexpr *block = fc->blocks[i].form;
    if (!is_list(block)) {
      continue;
    }
    for (size_t j = 2; j + 1 < block->as.list.len; ++j) {
      const anl_sexpr *instr = block->as.list.items[j];
      if (!is_form(instr, "let") || instr->as.list.len != 3 ||
          !atoms_equal(instr->as.list.items[1], ord)) {
        continue;
      }
      const anl_sexpr *rhs = instr->as.list.items[2];
      if (!is_form(rhs, "const") || rhs->as.list.len != 3) {
        return true;
      }
      const anl_sexpr *lit = rhs->as.list.items[2];
      if (!is_atom(lit) || lit->as.atom.len == 0) {
        return true;
      }
      uint64_t val = 0;
      bool out_of_range = false;
      for (size_t k = 0; k < lit->as.atom.len; ++k) {
        const unsigned char c = (unsigned char)lit->as.atom.data[k];
        if (!is_digit(c)) {
          return true;
        }
        val = val * 10u + (uint64_t)(c - '0');
        if (val > 4u) {
          out_of_range = true;
          break;
        }
      }
      if (out_of_range) {
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "memory ordering constant must be in 0..4");
      }
      return true;
    }
  }
  return true;
}

static bool check_sync_atomic(anl_fn_ctx *fc, const anl_sexpr *form,
                              const anl_sexpr *head, size_t len,
                              const anl_sexpr **items,
                              anl_sem_type **result_type, bool *produces) {
  const bool is_new = atom_is(head, "sync.atomic_new_u64") ||
                      atom_is(head, "sync.atomic_new_u32");
  const bool is_free = atom_is(head, "sync.atomic_free");
  const bool is_load = atom_is(head, "sync.atomic_load_u64") ||
                       atom_is(head, "sync.atomic_load_u32");
  const bool is_store = atom_is(head, "sync.atomic_store_u64") ||
                        atom_is(head, "sync.atomic_store_u32");
  const bool is_addsub = atom_is(head, "sync.atomic_add_u64") ||
                         atom_is(head, "sync.atomic_add_u32") ||
                         atom_is(head, "sync.atomic_sub_u64") ||
                         atom_is(head, "sync.atomic_sub_u32");
  const bool is_cas = atom_is(head, "sync.atomic_cas_u64") ||
                      atom_is(head, "sync.atomic_cas_u32");
  const bool u64 = atom_is(head, "sync.atomic_new_u64") ||
                   atom_is(head, "sync.atomic_load_u64") ||
                   atom_is(head, "sync.atomic_store_u64") ||
                   atom_is(head, "sync.atomic_add_u64") ||
                   atom_is(head, "sync.atomic_sub_u64") ||
                   atom_is(head, "sync.atomic_cas_u64");
  const unsigned width = u64 ? 64u : 32u;
  const size_t want = (is_new || is_free) ? 2u
                      : is_load             ? 3u
                      : (is_store || is_addsub) ? 4u
                                                : 5u;
  if (len != want) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "sync atomic operation has the wrong shape");
  }
  anl_sem_type *h = NULL, *v = NULL, *e = NULL, *d = NULL, *o = NULL;
  if (is_new) {
    if (!lookup_temp(fc, items[1], &v)) {
      return false;
    }
    if (!sem_is_int_width(v, width, false)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "sync atomic value width mismatch");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true;
    return true;
  }
  if (!lookup_temp(fc, items[1], &h)) {
    return false;
  }
  if (!sem_is_int_width(h, 64, true)) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "sync atomic handle requires i64");
  }
  if (is_free) {
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true;
    return true;
  }
  if (is_load) {
    if (!lookup_temp(fc, items[2], &o)) {
      return false;
    }
    if (!sem_is_int_width(o, 32, false)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "sync atomic ordering requires u32");
    }
    if (!sync_ordering_range_ok(fc, form, items[2])) {
      return false;
    }
    *result_type = type_basic(fc->checker, ANL_SEM_INT, width, false);
    *produces = true;
    return true;
  }
  if (is_store || is_addsub) {
    if (!lookup_temp(fc, items[2], &v)) {
      return false;
    }
    if (!sem_is_int_width(v, width, false)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "sync atomic value width mismatch");
    }
    if (!lookup_temp(fc, items[3], &o)) {
      return false;
    }
    if (!sem_is_int_width(o, 32, false)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "sync atomic ordering requires u32");
    }
    if (!sync_ordering_range_ok(fc, form, items[3])) {
      return false;
    }
    *result_type = is_store
                       ? type_basic(fc->checker, ANL_SEM_BOOL, 0, false)
                       : type_basic(fc->checker, ANL_SEM_INT, width, false);
    *produces = true;
    return true;
  }
  if (!is_cas) {
    return chk_fail(fc->checker, head, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown sync builtin");
  }
  if (!lookup_temp(fc, items[2], &e) || !lookup_temp(fc, items[3], &d)) {
    return false;
  }
  if (!sem_is_int_width(e, width, false) ||
      !sem_is_int_width(d, width, false)) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "sync atomic value width mismatch");
  }
  if (!lookup_temp(fc, items[4], &o)) {
    return false;
  }
  if (!sem_is_int_width(o, 32, false)) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "sync atomic ordering requires u32");
  }
  if (!sync_ordering_range_ok(fc, form, items[4])) {
    return false;
  }
  *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
  *produces = true;
  return true;
}

static bool check_sync_context(anl_fn_ctx *fc, const anl_sexpr *form,
                               const anl_sexpr *head, size_t len,
                               const anl_sexpr **items,
                               anl_sem_type **result_type, bool *produces) {
  const bool is_mutex_new = atom_is(head, "sync.mutex_new");
  const bool is_condvar_new = atom_is(head, "sync.condvar_new");
  const bool is_thread_id = atom_is(head, "sync.thread_id");
  const bool is_free = atom_is(head, "sync.mutex_free") ||
                       atom_is(head, "sync.condvar_free");
  const bool is_handle_op = atom_is(head, "sync.mutex_lock") ||
                            atom_is(head, "sync.mutex_try_lock") ||
                            atom_is(head, "sync.mutex_unlock") ||
                            atom_is(head, "sync.condvar_signal") ||
                            atom_is(head, "sync.condvar_broadcast");
  const bool is_condvar_wait = atom_is(head, "sync.condvar_wait");
  const bool is_tls_get = atom_is(head, "sync.tls_get");
  const bool is_tls_set = atom_is(head, "sync.tls_set");
  const size_t want = (is_mutex_new || is_condvar_new || is_thread_id) ? 1u
                      : (is_free || is_handle_op || is_tls_get)       ? 2u
                      : (is_condvar_wait || is_tls_set)                ? 3u
                                                                       : 0u;
  if (want == 0u || len != want) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "sync builtin has the wrong shape");
  }
  if (is_mutex_new || is_condvar_new) {
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true;
    return true;
  }
  if (is_thread_id) {
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true;
    return true;
  }
  anl_sem_type *a = NULL;
  if (!lookup_temp(fc, items[1], &a)) {
    return false;
  }
  if (is_tls_get) {
    if (!sem_is_int_width(a, 32, false)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "sync tls slot requires u32");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true;
    return true;
  }
  if (is_tls_set) {
    anl_sem_type *v = NULL;
    if (!lookup_temp(fc, items[2], &v)) {
      return false;
    }
    if (!sem_is_int_width(a, 32, false)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "sync tls slot requires u32");
    }
    if (!sem_is_int_width(v, 64, false)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "sync tls value requires u64");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true;
    return true;
  }
  if (!sem_is_int_width(a, 64, true)) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "sync mutex/condvar handle requires i64");
  }
  if (is_condvar_wait) {
    anl_sem_type *m = NULL;
    if (!lookup_temp(fc, items[2], &m)) {
      return false;
    }
    if (!sem_is_int_width(m, 64, true)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "sync condvar/mutex handle requires i64");
    }
  }
  *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
  *produces = true;
  return true;
}

static void chk_buf_append_n(char *buf, size_t cap, size_t *len,
                             const char *text, size_t text_len) {
  if (buf == NULL || cap == 0u || text == NULL || *len >= cap - 1u) {
    return;
  }
  size_t room = cap - 1u - *len;
  if (text_len < room) {
    room = text_len;
  }
  memcpy(buf + *len, text, room);
  *len += room;
  buf[*len] = '\0';
}

static void chk_buf_append(char *buf, size_t cap, size_t *len,
                           const char *text) {
  if (text == NULL) {
    return;
  }
  chk_buf_append_n(buf, cap, len, text, strlen(text));
}

static void chk_buf_append_uint(char *buf, size_t cap, size_t *len,
                                unsigned value) {
  char digits[16];
  size_t n = 0;
  if (value == 0u) {
    chk_buf_append(buf, cap, len, "0");
    return;
  }
  while (value > 0u && n < sizeof(digits)) {
    digits[n++] = (char)('0' + (int)(value % 10u));
    value /= 10u;
  }
  char out[16];
  size_t on = 0;
  while (n > 0) {
    out[on++] = digits[--n];
  }
  out[on] = '\0';
  chk_buf_append(buf, cap, len, out);
}

static void chk_format_type(const anl_sem_type *type, char *buf, size_t cap,
                            size_t *len) {
  if (type == NULL) {
    chk_buf_append(buf, cap, len, "<unknown>");
    return;
  }
  switch (type->kind) {
    case ANL_SEM_UNIT:
      chk_buf_append(buf, cap, len, "unit");
      return;
    case ANL_SEM_BOOL:
      chk_buf_append(buf, cap, len, "bool");
      return;
    case ANL_SEM_STRING:
      chk_buf_append(buf, cap, len, "string");
      return;
    case ANL_SEM_INT:
      chk_buf_append(buf, cap, len, type->is_signed ? "i" : "u");
      chk_buf_append_uint(buf, cap, len, type->bits);
      return;
    case ANL_SEM_FLOAT:
      chk_buf_append(buf, cap, len, "f");
      chk_buf_append_uint(buf, cap, len, type->bits);
      return;
    case ANL_SEM_NAMED:
      if (type->named != NULL && type->named->name != NULL &&
          is_atom(type->named->name)) {
        chk_buf_append_n(buf, cap, len, type->named->name->as.atom.data,
                         type->named->name->as.atom.len);
      } else {
        chk_buf_append(buf, cap, len, "<named>");
      }
      return;
    case ANL_SEM_DYN:
      chk_buf_append(buf, cap, len, "(dyn ");
      if (type->dyn_trait != NULL && is_atom(type->dyn_trait)) {
        chk_buf_append_n(buf, cap, len, type->dyn_trait->as.atom.data,
                         type->dyn_trait->as.atom.len);
      }
      chk_buf_append(buf, cap, len, ")");
      return;
    case ANL_SEM_FN:
      chk_buf_append(buf, cap, len, "(fn (params");
      for (size_t i = 0; i < type->fn_param_count; ++i) {
        chk_buf_append(buf, cap, len, " ");
        chk_format_type(type->fn_params != NULL ? type->fn_params[i] : NULL,
                        buf, cap, len);
      }
      chk_buf_append(buf, cap, len, ") (ret ");
      chk_format_type(type->fn_ret, buf, cap, len);
      chk_buf_append(buf, cap, len, ") (effects");
      if ((type->fn_effects & ANL_EFFECT_IO) != 0u) {
        chk_buf_append(buf, cap, len, " io");
      }
      if ((type->fn_effects & ANL_EFFECT_ALLOC) != 0u) {
        chk_buf_append(buf, cap, len, " alloc");
      }
      if ((type->fn_effects & ANL_EFFECT_ABORT) != 0u) {
        chk_buf_append(buf, cap, len, " abort");
      }
      if ((type->fn_effects & ANL_EFFECT_TASK) != 0u) {
        chk_buf_append(buf, cap, len, " task");
      }
      chk_buf_append(buf, cap, len, "))");
      return;
    default:
      chk_buf_append(buf, cap, len, "<type>");
      return;
  }
}

static bool check_thread_op(anl_fn_ctx *fc, const anl_sexpr *form,
                            const anl_sexpr *head, size_t len,
                            const anl_sexpr **items,
                            anl_sem_type **result_type, bool *produces) {
  if (atom_is(head, "thread.spawn")) {
    if (len != 3u) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "thread.spawn takes a function value and u64");
    }
    anl_sem_type *f = NULL, *a = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &a)) {
      return false;
    }
    const bool sig_ok =
        f != NULL && f->kind == ANL_SEM_FN && f->fn_param_count == 1u &&
        f->fn_params != NULL && f->fn_params[0] != NULL &&
        sem_is_int_width(f->fn_params[0], 64u, false) &&
        sem_is_int_width(f->fn_ret, 64u, false) &&
        (f->fn_effects & ANL_EFFECT_TASK) != 0u;
    if (!sig_ok) {
      const size_t cap = 1024u;
      char *msg = (char *)anl_arena_alloc(fc->checker->arena, cap, 1u);
      if (msg == NULL) {
        chk_oom(fc->checker);
        return false;
      }
      size_t mlen = 0;
      msg[0] = '\0';
      chk_buf_append(msg, cap, &mlen,
                     "thread.spawn worker must be (fn (params u64) (ret u64) "
                     "(effects ... task)), got ");
      chk_format_type(f, msg, cap, &mlen);
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", msg);
    }
    if (!sem_is_int_width(a, 64u, false)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "thread.spawn argument requires u64");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64u, true);
    *produces = true;
    return true;
  }
  if (!atom_is(head, "thread.join")) {
    return chk_fail(fc->checker, head, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown thread builtin");
  }
  if (len != 2u) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "thread.join takes one handle");
  }
  anl_sem_type *h = NULL;
  if (!lookup_temp(fc, items[1], &h)) {
    return false;
  }
  if (!sem_is_int_width(h, 64u, true)) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "thread.join handle requires i64");
  }
  *result_type = type_basic(fc->checker, ANL_SEM_INT, 64u, false);
  *produces = true;
  return true;
}

static anl_sem_type *coro_scalar_sem_type(anl_type_checker *chk,
                                          const anl_sexpr *t) {
  if (!is_atom(t)) return NULL;
  if (atom_is(t, "bool")) return type_basic(chk, ANL_SEM_BOOL, 0, false);
  if (atom_is(t, "i8")) return type_basic(chk, ANL_SEM_INT, 8, true);
  if (atom_is(t, "i16")) return type_basic(chk, ANL_SEM_INT, 16, true);
  if (atom_is(t, "i32")) return type_basic(chk, ANL_SEM_INT, 32, true);
  if (atom_is(t, "i64")) return type_basic(chk, ANL_SEM_INT, 64, true);
  if (atom_is(t, "u8")) return type_basic(chk, ANL_SEM_INT, 8, false);
  if (atom_is(t, "u16")) return type_basic(chk, ANL_SEM_INT, 16, false);
  if (atom_is(t, "u32")) return type_basic(chk, ANL_SEM_INT, 32, false);
  if (atom_is(t, "u64")) return type_basic(chk, ANL_SEM_INT, 64, false);
  if (atom_is(t, "f32")) return type_basic(chk, ANL_SEM_FLOAT, 32, false);
  if (atom_is(t, "f64")) return type_basic(chk, ANL_SEM_FLOAT, 64, false);
  if (atom_is(t, "string")) return type_basic(chk, ANL_SEM_STRING, 0, false);
  return NULL;
}

static bool coro_sem_same_scalar(const anl_sem_type *a, const anl_sem_type *b) {
  return a != NULL && b != NULL && a->kind == b->kind && a->bits == b->bits &&
         a->is_signed == b->is_signed;
}

static bool check_dyn_make_op(anl_fn_ctx *fc, const anl_sexpr *form) {
  anl_type_checker *chk = fc->checker;
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  if (form->as.list.len != 3u || !is_atom(items[1]) ||
      !is_type_param_name_chk(items[1])) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "dyn.make must be (dyn.make TRAIT EXPR)");
  }
  const anl_sexpr *trait_name = items[1];
  const anl_sexpr *trait = chk_find_trait_decl(chk, trait_name);
  if (trait == NULL) {
    return chk_fail_fmt(chk, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown trait %.*s", (int)trait_name->as.atom.len,
                        trait_name->as.atom.data);
  }
  if (!chk_require_trait_object_safe(chk, trait_name, trait, form)) {
    return false;
  }
  return chk_fail_fmt(chk, form, ANL_DIAG_UNSUPPORTED, "TYPE",
                      "dyn.make is not supported in this version");
}

static bool check_dyn_make_concrete_op(anl_fn_ctx *fc, const anl_sexpr *form,
                                       anl_sem_type **result_type,
                                       bool *produces) {
  anl_type_checker *chk = fc->checker;
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len < 5u || !is_atom(items[1]) ||
      !is_type_param_name_chk(items[1])) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed dyn.make.concrete instruction");
  }
  const anl_sexpr *trait_name = items[1];
  anl_sem_type *concrete = NULL;
  if (!resolve_inline_type(fc, items[2], &concrete)) {
    return false;
  }
  if (!is_atom(items[3]) || !is_atom(items[4])) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed dyn.make.concrete instruction");
  }
  anl_sem_type *operand = NULL;
  if (!lookup_temp(fc, items[4], &operand)) {
    return false;
  }
  if (!type_equal(operand, concrete)) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "dyn.make operand type mismatch");
  }
  for (size_t i = 5u; i < len; ++i) {
    const anl_sexpr *slot = items[i];
    if (!is_list(slot) || slot->as.list.len != 4u ||
        !atom_is(slot->as.list.items[0], "slot") ||
        !is_atom(slot->as.list.items[1]) ||
        !is_atom(slot->as.list.items[2]) ||
        !is_atom(slot->as.list.items[3]) ||
        (!atom_is(slot->as.list.items[3], "yes") &&
         !atom_is(slot->as.list.items[3], "no"))) {
      return chk_fail(chk, slot, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "malformed dyn.make.concrete vtable slot");
    }
  }
  anl_sem_type *type = type_dyn(chk, trait_name);
  if (type == NULL) return false;
  *result_type = type;
  *produces = true;
  return true;
}

static bool check_call_dyn_concrete_op(anl_fn_ctx *fc, const anl_sexpr *form,
                                       anl_sem_type **result_type,
                                       bool *produces) {
  anl_type_checker *chk = fc->checker;
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len < 11u || !is_atom(items[1]) || !is_atom(items[2]) ||
      !is_atom(items[3]) || !is_atom(items[4]) || !is_atom(items[5]) ||
      !is_atom(items[6]) || !is_form(items[7], "effects") ||
      !is_form(items[8], "params")) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed call.dyn.concrete instruction");
  }
  for (size_t i = 0; i < items[3]->as.atom.len; ++i) {
    if (!is_digit((unsigned char)items[3]->as.atom.data[i])) {
      return chk_fail(chk, items[3], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "malformed call.dyn.concrete vtable slot");
    }
  }
  const bool recv_own = atom_is(items[4], "own");
  const bool recv_ref = atom_is(items[4], "ref");
  const bool recv_ref_mut = atom_is(items[4], "ref-mut");
  if (!recv_own && !recv_ref && !recv_ref_mut) {
    return chk_fail(chk, items[4], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed call.dyn.concrete receiver kind");
  }
  const bool method_mut = atom_is(items[5], "mut");
  if (!method_mut && !atom_is(items[5], "shared")) {
    return chk_fail(chk, items[5], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed call.dyn.concrete method receiver kind");
  }
  if (!atom_is(items[6], "yes") && !atom_is(items[6], "no")) {
    return chk_fail(chk, items[6], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed call.dyn.concrete safety flag");
  }
  const anl_sexpr *trait_name = items[1];
  const anl_sexpr *method_name = items[2];
  anl_sem_type *recv_type = NULL;
  if (!lookup_temp(fc, items[10], &recv_type)) {
    return false;
  }
  const anl_sem_type *dyn_type = NULL;
  if (recv_own) {
    if (recv_type->kind != ANL_SEM_DYN) {
      return chk_fail(chk, items[10], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "call.dyn receiver type mismatch");
    }
    dyn_type = recv_type;
  } else if (recv_ref) {
    if (recv_type->kind != ANL_SEM_REF || recv_type->inner == NULL ||
        recv_type->inner->kind != ANL_SEM_DYN) {
      return chk_fail(chk, items[10], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "call.dyn receiver type mismatch");
    }
    dyn_type = recv_type->inner;
  } else {
    if (recv_type->kind != ANL_SEM_REF_MUT || recv_type->inner == NULL ||
        recv_type->inner->kind != ANL_SEM_DYN) {
      return chk_fail(chk, items[10], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "call.dyn receiver type mismatch");
    }
    dyn_type = recv_type->inner;
  }
  if (dyn_type->dyn_trait == NULL ||
      !atoms_equal(dyn_type->dyn_trait, trait_name)) {
    return chk_fail(chk, items[10], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "call.dyn receiver type mismatch");
  }
  if (method_mut && recv_ref) {
    return chk_fail_fmt(chk, items[10], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "call.dyn mutable method requires a mutable trait "
                        "object borrow");
  }
  const anl_sexpr *params_form = items[8];
  const size_t arg_count = len - 11u;
  if (params_form->as.list.len - 1u != arg_count) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "call.dyn argument count does not match trait method "
                    "signature");
  }
  for (size_t i = 0; i < arg_count; ++i) {
    anl_sem_type *expected = NULL;
    if (!resolve_inline_type(fc, params_form->as.list.items[i + 1u],
                             &expected)) {
      return false;
    }
    anl_sem_type *actual = NULL;
    if (!lookup_temp(fc, items[11u + i], &actual)) {
      return false;
    }
    if (!type_equal(actual, expected)) {
      return chk_fail_fmt(chk, items[11u + i], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                          "call.dyn argument type mismatch");
    }
  }
  (void)method_name;
  anl_sem_type *ret_type = NULL;
  if (!resolve_inline_type(fc, items[9], &ret_type)) {
    return false;
  }
  *result_type = ret_type;
  *produces = ret_type->kind != ANL_SEM_UNIT;
  return true;
}

static bool check_call_dyn_op(anl_fn_ctx *fc, const anl_sexpr *form) {
  anl_type_checker *chk = fc->checker;
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  if (form->as.list.len < 4u || !is_atom(items[1]) ||
      !is_type_param_name_chk(items[1])) {
    return chk_fail_fmt(
        chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
        "call.dyn must be (call.dyn TRAIT METHOD RECEIVER ARG...)");
  }
  const anl_sexpr *trait_name = items[1];
  const anl_sexpr *method_name = items[2];
  const anl_sexpr *trait = chk_find_trait_decl(chk, trait_name);
  if (trait == NULL) {
    return chk_fail_fmt(chk, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown trait %.*s", (int)trait_name->as.atom.len,
                        trait_name->as.atom.data);
  }
  if (!is_atom(method_name) || !is_ident_atom(method_name)) {
    return chk_fail(chk, method_name, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "call.dyn method must be a method name");
  }
  if (chk_trait_find_method(trait, method_name) == NULL) {
    return chk_fail_fmt(chk, method_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown trait method %.*s.%.*s",
                        (int)trait_name->as.atom.len, trait_name->as.atom.data,
                        (int)method_name->as.atom.len,
                        method_name->as.atom.data);
  }
  if (!chk_require_trait_object_safe(chk, trait_name, trait, form)) {
    return false;
  }
  return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                  "call.dyn must be lowered before type checking");
}

static bool check_method_make_concrete_op(anl_fn_ctx *fc,
                                          const anl_sexpr *form,
                                          anl_sem_type **result_type,
                                          bool *produces) {
  anl_type_checker *chk = fc->checker;
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len < 6u || !is_atom(items[1]) || !is_atom(items[2]) ||
      !is_atom(items[3]) || !is_atom(items[4]) || !is_list(items[5])) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed method.make.concrete instruction");
  }
  const char *mode = items[4]->as.atom.data;
  const size_t mode_len = items[4]->as.atom.len;
  const bool is_static = mode_len == 6u && memcmp(mode, "static", 6u) == 0;
  const bool is_ref = mode_len == 3u && memcmp(mode, "ref", 3u) == 0;
  const bool is_ref_mut = mode_len == 7u && memcmp(mode, "ref-mut", 7u) == 0;
  const bool is_own = mode_len == 3u && memcmp(mode, "own", 3u) == 0;
  const bool is_capture_ref =
      mode_len == 11u && memcmp(mode, "capture-ref", 11u) == 0;
  if (!is_static && !is_ref && !is_ref_mut && !is_own && !is_capture_ref) {
    return chk_fail(chk, items[4], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed method.make.concrete mode");
  }
  if (is_static ? len != 6u : len != 7u) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed method.make.concrete instruction");
  }
  anl_sem_type *fn_type = NULL;
  if (!resolve_type(chk, items[5], NULL, &fn_type)) return false;
  if (fn_type->kind != ANL_SEM_FN || !fn_type->fn_method) {
    return chk_fail(chk, items[5], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "method.make.concrete requires a method value type");
  }
  if (!is_static) {
    anl_sem_type *recv_type = NULL;
    if (!lookup_temp(fc, items[6], &recv_type)) return false;
    if (is_ref && recv_type->kind != ANL_SEM_REF) {
      return chk_fail(chk, items[6], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "method value receiver does not match Self");
    }
    if (is_ref_mut && recv_type->kind != ANL_SEM_REF_MUT) {
      return chk_fail(chk, items[6], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "method value receiver does not match Self");
    }
  }
  *result_type = fn_type;
  *produces = true;
  return true;
}

static bool check_method_make_dyn_op(anl_fn_ctx *fc, const anl_sexpr *form,
                                     anl_sem_type **result_type,
                                     bool *produces) {
  anl_type_checker *chk = fc->checker;
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len != 8u || !is_atom(items[1]) || !is_atom(items[2]) ||
      !is_atom(items[3]) || !is_atom(items[4]) || !is_atom(items[5]) ||
      !is_list(items[6])) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed method.make.dyn instruction");
  }
  for (size_t i = 0; i < items[3]->as.atom.len; ++i) {
    if (!is_digit((unsigned char)items[3]->as.atom.data[i])) {
      return chk_fail(chk, items[3], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "malformed method.make.dyn vtable slot");
    }
  }
  const bool recv_ref = atom_is(items[4], "ref");
  const bool recv_ref_mut = atom_is(items[4], "ref-mut");
  if (!recv_ref && !recv_ref_mut) {
    return chk_fail(chk, items[4], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed method.make.dyn receiver kind");
  }
  const bool method_mut = atom_is(items[5], "mut");
  if (!method_mut && !atom_is(items[5], "shared")) {
    return chk_fail(chk, items[5], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed method.make.dyn receiver kind");
  }
  anl_sem_type *fn_type = NULL;
  if (!resolve_type(chk, items[6], NULL, &fn_type)) return false;
  if (fn_type->kind != ANL_SEM_FN || !fn_type->fn_method) {
    return chk_fail(chk, items[6], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "method.make.dyn requires a method value type");
  }
  anl_sem_type *recv_type = NULL;
  if (!lookup_temp(fc, items[7], &recv_type)) return false;
  if (recv_ref_mut && recv_type->kind != ANL_SEM_REF_MUT) {
    return chk_fail(chk, items[7], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "method value receiver does not match Self");
  }
  if (recv_ref && recv_type->kind != ANL_SEM_REF &&
      recv_type->kind != ANL_SEM_REF_MUT) {
    return chk_fail(chk, items[7], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "method value receiver does not match Self");
  }
  const anl_sem_type *inner = recv_type->inner;
  if (inner == NULL || inner->kind != ANL_SEM_DYN ||
      inner->dyn_trait == NULL || !atoms_equal(inner->dyn_trait, items[1])) {
    return chk_fail(chk, items[7], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "method value receiver does not match Self");
  }
  *result_type = fn_type;
  *produces = true;
  return true;
}

static bool check_method_op(anl_fn_ctx *fc, const anl_sexpr *form) {
  anl_type_checker *chk = fc->checker;
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len < 3u) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "ANL",
                    "unknown expression form");
  }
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
      return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "ANL",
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
      return chk_fail(
          chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
          "method value must be (method (TRAIT TYPE) METHOD RECEIVER) or "
          "(method TRAIT METHOD RECEIVER)");
    }
    has_receiver = true;
  } else {
    return chk_fail(
        chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
        "method value takes only a receiver; partial application is not "
        "supported in this version");
  }
  if (!is_atom(trait_name) || !is_type_param_name_chk(trait_name)) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "method value trait must be a trait name");
  }
  const anl_sexpr *trait = chk_find_trait_decl(chk, trait_name);
  if (trait == NULL) {
    return chk_fail_fmt(chk, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown trait %.*s", (int)trait_name->as.atom.len,
                        trait_name->as.atom.data);
  }
  if (!is_atom(method_name) || !is_ident_atom(method_name)) {
    return chk_fail(chk, method_name, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "method value method must be a method name");
  }
  if (chk_trait_find_method(trait, method_name) == NULL) {
    return chk_fail_fmt(chk, method_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown trait method %.*s.%.*s",
                        (int)trait_name->as.atom.len, trait_name->as.atom.data,
                        (int)method_name->as.atom.len,
                        method_name->as.atom.data);
  }
  if (explicit_trait && explicit_type != NULL) {
    if (!check_template_type(chk, explicit_type, NULL, false, false)) {
      return false;
    }
    if (!has_receiver && is_list(explicit_type) &&
        explicit_type->as.list.len == 2u &&
        is_atom(explicit_type->as.list.items[0]) &&
        atom_is(explicit_type->as.list.items[0], "dyn")) {
      return chk_fail(chk, form, ANL_DIAG_E_TRAIT_OBJECT, "TYPE",
                      "dyn method value requires a receiver");
    }
  }
  return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "ANL",
                  "unknown expression form");
}

static bool check_capture_env_op(anl_fn_ctx *fc, const anl_sexpr *form,
                                anl_sem_type **result_type, bool *produces) {
  anl_type_checker *chk = fc->checker;
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len < 2u || len - 1u > 64u) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "capture.env requires at least one capture");
  }
  const size_t count = len - 1u;
  anl_sem_capture *captures = (anl_sem_capture *)chk_alloc(
      chk, count, sizeof(anl_sem_capture), _Alignof(anl_sem_capture));
  if (captures == NULL) return false;
  memset(captures, 0, count * sizeof(anl_sem_capture));
  for (size_t i = 0; i < count; ++i) {
    const anl_sexpr *cap = items[i + 1u];
    const bool is_copy = is_form(cap, "copy");
    const bool is_move = is_form(cap, "move");
    const bool is_borrow = is_form(cap, "borrow");
    const bool is_borrow_mut = is_form(cap, "borrow-mut");
    const size_t want = is_copy || is_move ? 2u : 3u;
    if ((!is_copy && !is_move && !is_borrow && !is_borrow_mut) ||
        cap->as.list.len != want) {
      return chk_fail(chk, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "malformed capture.env operand");
    }
    if ((is_borrow || is_borrow_mut) &&
        !is_ident_atom(cap->as.list.items[1])) {
      return chk_fail(chk, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "invalid region name");
    }
    const anl_sexpr *place = cap->as.list.items[want - 1u];
    anl_sem_type *place_type = NULL;
    if (!resolve_place(fc, place, &place_type)) return false;
    if (is_copy && !type_is_copy(place_type)) {
      return chk_fail(chk, place, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "closure copy capture requires a Copy type");
    }
    const anl_sem_type *capture_type = place_type;
    /* S3b-h: `(borrow r $h)` / `(borrow-mut r $h)` on a handle local borrows
     * the handle's payload `T`, so the capture environment slot carries `T`
     * rather than `(own T)` / `(shared T)`. */
    if ((is_borrow || is_borrow_mut) && place_type != NULL &&
        (place_type->kind == ANL_SEM_OWN ||
         place_type->kind == ANL_SEM_SHARED)) {
      if (is_borrow_mut && place_type->kind == ANL_SEM_SHARED) {
        return chk_fail(chk, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "cannot mutably borrow shared handle");
      }
      capture_type = place_type->inner;
    }
    if (is_borrow_mut && is_list(place) && place->as.list.len == 2u &&
        atom_is(place->as.list.items[0], "deref") &&
        is_temp_atom(place->as.list.items[1])) {
      anl_sem_type *handle_type = NULL;
      if (!lookup_temp(fc, place->as.list.items[1], &handle_type)) {
        return false;
      }
      if (handle_type != NULL && handle_type->kind == ANL_SEM_SHARED) {
        return chk_fail(chk, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "cannot mutably borrow shared handle");
      }
    }
    if (is_borrow_mut &&
        !check_place_writable(fc, place, place, false)) {
      return false;
    }
    if (is_borrow || is_borrow_mut) {
      captures[i].kind = is_borrow_mut ? ANL_CAPTURE_BORROW_MUT
                                       : ANL_CAPTURE_BORROW;
      captures[i].region = cap->as.list.items[1];
    } else {
      captures[i].kind = is_move ? ANL_CAPTURE_MOVE : ANL_CAPTURE_COPY;
    }
    captures[i].type = (anl_sem_type *)capture_type;
  }
  anl_sem_type *env = type_capture_env(chk, captures, count);
  if (env == NULL) return false;
  *result_type = env;
  *produces = true;
  return true;
}

static bool check_capture_get_op(anl_fn_ctx *fc, const anl_sexpr *form,
                                 anl_sem_type **result_type, bool *produces) {
  anl_type_checker *chk = fc->checker;
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  if (form->as.list.len != 3u) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "capture.get requires environment and slot index");
  }
  anl_sem_type *env_type = NULL;
  if (!resolve_operand_value(fc, items[1], &env_type)) return false;
  if (env_type->kind != ANL_SEM_CAPTURE_ENV) {
    return chk_fail(chk, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "capture.get requires a capture environment");
  }
  size_t index = 0;
  if (!parse_unsigned_atom(items[2], &index) ||
      index >= env_type->capture_count) {
    return chk_fail(chk, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "capture slot index is out of range");
  }
  const anl_capture_kind kind = env_type->captures[index].kind;
  if (kind == ANL_CAPTURE_BORROW || kind == ANL_CAPTURE_BORROW_MUT) {
    anl_sem_type *ref = type_region_ref(
        chk, kind == ANL_CAPTURE_BORROW_MUT ? ANL_SEM_REF_MUT : ANL_SEM_REF,
        env_type->captures[index].region,
        env_type->captures[index].type);
    if (ref == NULL) return false;
    *result_type = ref;
  } else if (kind == ANL_CAPTURE_COPY || kind == ANL_CAPTURE_MOVE) {
    *result_type = env_type->captures[index].type;
  } else {
    return chk_fail(chk, form, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "closure capture mode is not supported in this version");
  }
  *produces = true;
  return true;
}

static bool check_capture_set_op(anl_fn_ctx *fc, const anl_sexpr *form) {
  anl_type_checker *chk = fc->checker;
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  if (form->as.list.len != 4u) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "capture.set requires environment, slot index and value");
  }
  anl_sem_type *env_type = NULL;
  if (!resolve_operand_value(fc, items[1], &env_type)) return false;
  if (env_type->kind != ANL_SEM_CAPTURE_ENV) {
    return chk_fail(chk, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "capture.set requires a capture environment");
  }
  size_t index = 0;
  if (!parse_unsigned_atom(items[2], &index) ||
      index >= env_type->capture_count) {
    return chk_fail(chk, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "capture slot index is out of range");
  }
  const anl_capture_kind kind = env_type->captures[index].kind;
  if (kind != ANL_CAPTURE_MOVE) {
    if (kind == ANL_CAPTURE_COPY) {
      return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "cannot mutate copy capture");
    }
    if (kind == ANL_CAPTURE_BORROW) {
      return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "cannot mutate shared borrow capture");
    }
    if (kind == ANL_CAPTURE_BORROW_MUT) {
      return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "cannot mutate borrow-mut capture");
    }
    return chk_fail(chk, form, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "closure capture mode is not supported in this version");
  }
  anl_sem_type *value_type = NULL;
  if (!resolve_operand_value(fc, items[3], &value_type)) return false;
  if (!expect_type(fc, items[3], value_type,
                   env_type->captures[index].type)) {
    return false;
  }
  return true;
}

static bool check_closure_make_op(anl_fn_ctx *fc, const anl_sexpr *form,
                                  anl_sem_type **result_type, bool *produces) {
  anl_type_checker *chk = fc->checker;
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  if (form->as.list.len != 3u || !is_atom(items[2])) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "closure.make requires environment and lift symbol");
  }
  anl_sem_type *env_type = NULL;
  if (!resolve_operand_value(fc, items[1], &env_type)) return false;
  if (env_type->kind != ANL_SEM_CAPTURE_ENV) {
    return chk_fail(chk, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "closure.make requires a capture environment");
  }
  if (items[2]->as.atom.len < 12u ||
      memcmp(items[2]->as.atom.data, "anl_closure_", 12u) != 0) {
    return chk_fail(chk, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "closure.make requires an internal closure lift symbol");
  }
  anl_sem_type *closure = NULL;
  if (!anl_check_closure_make_type(chk, env_type, items[2], &closure)) {
    return false;
  }
  *result_type = closure;
  *produces = true;
  return true;
}

static bool check_call_closure_op(anl_fn_ctx *fc, const anl_sexpr *form,
                                  bool allow_unsafe,
                                  anl_sem_type **result_type,
                                  bool *produces) {
  anl_type_checker *chk = fc->checker;
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len < 2u) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "call.closure requires a closure value");
  }
  anl_sem_type *closure = NULL;
  if (!resolve_operand_value(fc, items[1], &closure)) return false;
  if (closure->kind != ANL_SEM_CLOSURE) {
    return chk_fail(chk, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "call.closure requires a closure value");
  }
  if (closure->fn_unsafe && !fc->is_unsafe_fn && allow_unsafe) {
    return chk_fail(chk, items[1], ANL_DIAG_E_UNSAFE_CONTEXT, "UNSAFE",
                    "call to unsafe closure requires unsafe context");
  }
  if (len - 2u != closure->fn_param_count) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "call.fn argument count does not match closure signature");
  }
  for (size_t i = 0; i < closure->fn_param_count; ++i) {
    anl_sem_type *actual = NULL;
    if (!lookup_temp(fc, items[i + 2u], &actual) ||
        !expect_type(fc, items[i + 2u], actual, closure->fn_params[i])) {
      return false;
    }
  }
  *result_type = closure->fn_ret;
  *produces = closure->fn_ret->kind != ANL_SEM_UNIT;
  return true;
}

static bool check_closure_drop_op(anl_fn_ctx *fc, const anl_sexpr *form,
                                  anl_sem_type **result_type,
                                  bool *produces) {
  anl_type_checker *chk = fc->checker;
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  if (form->as.list.len != 2u) {
    return chk_fail(chk, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "closure.drop takes one closure operand");
  }
  anl_sem_type *closure = NULL;
  if (!resolve_operand_value(fc, items[1], &closure)) return false;
  if (closure->kind != ANL_SEM_CLOSURE) {
    return chk_fail(chk, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "closure.drop requires a closure value");
  }
  (void)result_type;
  *produces = false;
  return true;
}

static bool check_op(anl_fn_ctx *fc, const anl_sexpr *form, bool allow_unsafe,
                     anl_sem_type **result_type, bool *produces) {
  *result_type = NULL;
  *produces = false;
  if (!is_list(form) || form->as.list.len == 0 ||
      !is_atom(form->as.list.items[0])) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "instruction must start with an opcode");
  }
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];

  if (atom_is(head, "dyn.make")) {
    return check_dyn_make_op(fc, form);
  }
  if (atom_is(head, "dyn.make.concrete")) {
    return check_dyn_make_concrete_op(fc, form, result_type, produces);
  }
  if (atom_is(head, "call.dyn")) {
    return check_call_dyn_op(fc, form);
  }
  if (atom_is(head, "call.dyn.concrete")) {
    return check_call_dyn_concrete_op(fc, form, result_type, produces);
  }
  if (atom_is(head, "method.make.concrete")) {
    return check_method_make_concrete_op(fc, form, result_type, produces);
  }
  if (atom_is(head, "method.make.dyn")) {
    return check_method_make_dyn_op(fc, form, result_type, produces);
  }
  if (atom_is(head, "method")) {
    return check_method_op(fc, form);
  }
  if (atom_is(head, "capture.env")) {
    return check_capture_env_op(fc, form, result_type, produces);
  }
  if (atom_is(head, "capture.get")) {
    return check_capture_get_op(fc, form, result_type, produces);
  }
  if (atom_is(head, "capture.set")) {
    return check_capture_set_op(fc, form);
  }
  if (atom_is(head, "closure.make")) {
    return check_closure_make_op(fc, form, result_type, produces);
  }
  if (atom_is(head, "call.closure")) {
    return check_call_closure_op(fc, form, allow_unsafe, result_type,
                                 produces);
  }
  if (atom_is(head, "closure.drop")) {
    return check_closure_drop_op(fc, form, result_type, produces);
  }

  if (atom_is(head, "unsafe")) {
    if (!allow_unsafe) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "nested unsafe wrapper");
    }
    if (len != 2 || !is_list(items[1])) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "unsafe must wrap one instruction");
    }
    return check_op(fc, items[1], false, result_type, produces);
  }
  if (atom_is(head, "defer")) {
    if (len < 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "defer requires at least one instruction");
    }
    for (size_t i = 1; i < len; ++i) {
      const anl_sexpr *item = items[i];
      if (is_list(item) && item->as.list.len > 0 &&
          atom_is(item->as.list.items[0], "defer")) {
        return chk_fail(fc->checker, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "nested defer is not allowed");
      }
      anl_sem_type *item_type = NULL;
      bool item_produces = false;
      if (!check_op(fc, item, true, &item_type, &item_produces)) {
        return false;
      }
      if (item_produces) {
        return chk_fail(fc->checker, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "defer body instruction must not produce a value");
      }
    }
    *result_type = type_basic(fc->checker, ANL_SEM_UNIT, 0, false);
    *produces = false;
    return true;
  }
  if (atom_is(head, "let")) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "let is not valid in operand position");
  }

  if (atom_is(head, "const")) {
    if (len < 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "const requires a type");
    }
    anl_sem_type *type = NULL;
    if (!resolve_inline_type(fc, items[1], &type)) {
      return false;
    }
    if (type->kind == ANL_SEM_UNIT) {
      if (len != 2) {
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "unit constant takes no literal");
      }
    } else if (type->kind == ANL_SEM_BOOL) {
      if (len != 3 ||
          (!atom_is(items[2], "true") && !atom_is(items[2], "false"))) {
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "boolean constant must be true or false");
      }
    } else if (type->kind == ANL_SEM_INT) {
      if (len != 3 || !check_int_literal(items[2], type->is_signed)) {
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "invalid integer literal for type");
      }
    } else if (type->kind == ANL_SEM_FLOAT) {
      if (len != 3 || !check_float_literal(items[2])) {
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "invalid floating literal");
      }
    } else {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "constant type must be a scalar primitive");
    }
    *result_type = type;
    *produces = true;
    return true;
  }

  if (atom_is(head, "copy") || atom_is(head, "move")) {
    if (len != 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "copy/move takes one place");
    }
    anl_sem_type *type = NULL;
    if (!resolve_place(fc, items[1], &type)) {
      return false;
    }
    if (atom_is(head, "copy") && !type_is_copy(type)) {
      if (type != NULL && type->kind == ANL_SEM_CLOSURE) {
        return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "closure value is not Copy");
      }
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "copy requires a Copy type");
    }
    if (atom_is(head, "move") &&
        !check_place_writable(fc, items[1], items[1], true)) {
      return false;
    }
    *result_type = type;
    *produces = true;
    return true;
  }

  if (atom_is(head, "store")) {
    if (len != 3) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "store must be (store PLACE %TEMP)");
    }
    anl_sem_type *place_type = NULL;
    anl_sem_type *value_type = NULL;
    if (!resolve_place(fc, items[1], &place_type) ||
        !lookup_temp(fc, items[2], &value_type)) {
      return false;
    }
    if (!check_place_writable(fc, items[1], items[1], false)) {
      return false;
    }
    return expect_assignable(fc, items[2], value_type, place_type);
  }

  if (atom_is(head, "drop")) {
    if (len != 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "drop takes one operand");
    }
    anl_sem_type *type = NULL;
    return resolve_operand_value(fc, items[1], &type);
  }

  if (atom_is(head, "arith") || atom_is(head, "shift")) {
    return check_numeric_op(fc, form, result_type, produces);
  }

  if (atom_is(head, "bit")) {
    if (len != 5 || !is_ident_atom(items[1]) ||
        !is_ident_atom(items[2])) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "bit must be (bit OP TYPE %A %B)");
    }
    if (!atom_is(items[1], "and") && !atom_is(items[1], "or") &&
        !atom_is(items[1], "xor")) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "unknown bit operation");
    }
    anl_sem_type *type = NULL;
    if (!resolve_inline_type(fc, items[2], &type)) {
      return false;
    }
    if (!type_is_integer(type)) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "bit operation requires an integer type");
    }
    anl_sem_type *a = NULL;
    anl_sem_type *b = NULL;
    if (!lookup_temp(fc, items[3], &a) ||
        !lookup_temp(fc, items[4], &b) ||
        !expect_type(fc, items[3], a, type) ||
        !expect_type(fc, items[4], b, type)) {
      return false;
    }
    *result_type = type;
    *produces = true;
    return true;
  }

  if (atom_is(head, "unary")) {
    if (len < 2 || !is_atom(items[1])) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "unary requires an operation name");
    }
    if (atom_is(items[1], "bitnot")) {
      if (len != 4) {
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "bitnot must be (unary bitnot TYPE %A)");
      }
      anl_sem_type *type = NULL;
      if (!resolve_inline_type(fc, items[2], &type) ||
          !type_is_integer(type)) {
        if (!fc->checker->failed) {
          chk_fail(fc->checker, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                   "bitnot requires an integer type");
        }
        return false;
      }
      anl_sem_type *a = NULL;
      if (!lookup_temp(fc, items[3], &a) ||
          !expect_type(fc, items[3], a, type)) {
        return false;
      }
      *result_type = type;
      *produces = true;
      return true;
    }
    if (atom_is(items[1], "fneg")) {
      if (len != 4) {
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "fneg must be (unary fneg TYPE %A)");
      }
      anl_sem_type *type = NULL;
      if (!resolve_inline_type(fc, items[2], &type) ||
          !type_is_float(type)) {
        if (!fc->checker->failed) {
          chk_fail(fc->checker, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                   "fneg requires a float type");
        }
        return false;
      }
      anl_sem_type *a = NULL;
      if (!lookup_temp(fc, items[3], &a) ||
          !expect_type(fc, items[3], a, type)) {
        return false;
      }
      *result_type = type;
      *produces = true;
      return true;
    }
    if (atom_is(items[1], "neg")) {
      if (len != 5 || !is_atom(items[2])) {
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "neg must be (unary neg MODE TYPE %A)");
      }
      if (!atom_is(items[2], "wrap") && !atom_is(items[2], "sat") &&
          !atom_is(items[2], "checked") && !atom_is(items[2], "proven")) {
        return chk_fail(fc->checker, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                        "unknown arithmetic mode");
      }
      anl_sem_type *type = NULL;
      if (!resolve_inline_type(fc, items[3], &type) ||
          !type_is_integer(type)) {
        if (!fc->checker->failed) {
          chk_fail(fc->checker, items[3], ANL_DIAG_TYPE_INVALID, "TYPE",
                   "neg requires an integer type");
        }
        return false;
      }
      anl_sem_type *a = NULL;
      if (!lookup_temp(fc, items[4], &a) ||
          !expect_type(fc, items[4], a, type)) {
        return false;
      }
      *result_type =
          atom_is(items[2], "checked")
              ? type_wrapped(fc->checker, ANL_SEM_RESULT, type)
              : type;
      *produces = *result_type != NULL;
      return *result_type != NULL;
    }
    return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "unknown unary operation");
  }

  if (atom_is(head, "float")) {
    if (len != 5 || !is_ident_atom(items[1])) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "float must be (float OP TYPE %A %B)");
    }
    if (!atom_is(items[1], "add") && !atom_is(items[1], "sub") &&
        !atom_is(items[1], "mul") && !atom_is(items[1], "div")) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "unknown float operation");
    }
    anl_sem_type *type = NULL;
    if (!resolve_inline_type(fc, items[2], &type) || !type_is_float(type)) {
      if (!fc->checker->failed) {
        chk_fail(fc->checker, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                 "float operation requires f32 or f64");
      }
      return false;
    }
    anl_sem_type *a = NULL;
    anl_sem_type *b = NULL;
    if (!lookup_temp(fc, items[3], &a) ||
        !lookup_temp(fc, items[4], &b) ||
        !expect_type(fc, items[3], a, type) ||
        !expect_type(fc, items[4], b, type)) {
      return false;
    }
    *result_type = type;
    *produces = true;
    return true;
  }

  if (atom_is(head, "cmp")) {
    if (len != 5 || !is_ident_atom(items[1])) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "cmp must be (cmp OP TYPE %A %B)");
    }
    const anl_sexpr *op = items[1];
    if (!atom_is(op, "eq") && !atom_is(op, "ne") && !atom_is(op, "lt") &&
        !atom_is(op, "le") && !atom_is(op, "gt") && !atom_is(op, "ge")) {
      return chk_fail(fc->checker, op, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "unknown comparison operation");
    }
    anl_sem_type *type = NULL;
    if (!resolve_inline_type(fc, items[2], &type)) {
      return false;
    }
    if (!type_is_integer(type) && !type_is_float(type) &&
        !type_is_bool(type)) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "cmp requires an integer, float, or bool type");
    }
    if (type_is_bool(type) && !atom_is(op, "eq") && !atom_is(op, "ne")) {
      return chk_fail(fc->checker, op, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "bool comparison supports only eq and ne");
    }
    anl_sem_type *a = NULL;
    anl_sem_type *b = NULL;
    if (!lookup_temp(fc, items[3], &a) ||
        !lookup_temp(fc, items[4], &b) ||
        !expect_type(fc, items[3], a, type) ||
        !expect_type(fc, items[4], b, type)) {
      return false;
    }
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = *result_type != NULL;
    return *result_type != NULL;
  }

  if (atom_is(head, "cast")) {
    if (len != 5 || !is_atom(items[1])) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "cast must be (cast MODE FROM TO %A)");
    }
    const anl_sexpr *mode = items[1];
    anl_sem_type *from = NULL;
    anl_sem_type *to = NULL;
    if (!resolve_inline_type(fc, items[2], &from) ||
        !resolve_inline_type(fc, items[3], &to)) {
      return false;
    }
    if (!type_is_numeric(from) || !type_is_numeric(to)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "cast requires numeric source and target types");
    }
    anl_sem_type *arg = NULL;
    if (!lookup_temp(fc, items[4], &arg) ||
        !expect_type(fc, items[4], arg, from)) {
      return false;
    }
    if (atom_is(mode, "checked")) {
      *result_type = type_wrapped(fc->checker, ANL_SEM_RESULT, to);
    } else if (atom_is(mode, "wrap")) {
      if (!type_is_integer(from) || !type_is_integer(to)) {
        return chk_fail(fc->checker, mode, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "wrap cast requires integer types");
      }
      *result_type = to;
    } else if (atom_is(mode, "bits")) {
      if (type_bit_width(from) != type_bit_width(to) ||
          type_bit_width(from) == 0) {
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "bits cast requires equal bit widths");
      }
      *result_type = to;
    } else {
      return chk_fail(fc->checker, mode, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "unknown cast mode");
    }
    *produces = *result_type != NULL;
    return *result_type != NULL;
  }

  if (atom_is(head, "select")) {
    if (len != 5) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "select must be (select TYPE %COND %A %B)");
    }
    anl_sem_type *type = NULL;
    if (!resolve_inline_type(fc, items[1], &type)) {
      return false;
    }
    anl_sem_type *cond = NULL;
    anl_sem_type *a = NULL;
    anl_sem_type *b = NULL;
    if (!lookup_temp(fc, items[2], &cond) || !type_is_bool(cond)) {
      if (!fc->checker->failed) {
        chk_fail(fc->checker, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                 "select condition must be bool");
      }
      return false;
    }
    if (!lookup_temp(fc, items[3], &a) ||
        !lookup_temp(fc, items[4], &b) ||
        !expect_type(fc, items[3], a, type) ||
        !expect_type(fc, items[4], b, type)) {
      return false;
    }
    *result_type = type;
    *produces = true;
    return true;
  }

  if (atom_is(head, "make.struct") || atom_is(head, "make.enum") ||
      atom_is(head, "make.array") || atom_is(head, "tag")) {
    return check_aggregate_ctor(fc, form, result_type, produces);
  }

  if (atom_is(head, "result.is-ok") || atom_is(head, "result.take-ok") ||
      atom_is(head, "result.take-err") ||
      atom_is(head, "result.make-ok") || atom_is(head, "result.make-err")) {
    return check_result_op(fc, form, NULL, result_type, produces);
  }

  if (atom_is(head, "own.new") || atom_is(head, "own.take") ||
      atom_is(head, "own.drop") || atom_is(head, "shared.new") ||
      atom_is(head, "shared.clone") || atom_is(head, "shared.drop")) {
    return check_owned_op(fc, form, result_type, produces);
  }

  if (atom_is(head, "borrow.shared") || atom_is(head, "borrow.mut") ||
      atom_is(head, "reborrow.shared") || atom_is(head, "reborrow.mut") ||
      atom_is(head, "shared.borrow")) {
    return check_borrow_op(fc, form, result_type, produces);
  }

  if (atom_is(head, "loan.end")) {
    if (len != 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "loan.end takes one loan id");
    }
    return require_loan(fc, items[1]);
  }

  if (atom_is(head, "region.open") || atom_is(head, "region.alloc") ||
      atom_is(head, "region.close")) {
    return check_region_index(fc, form, result_type, produces);
  }

  if (atom_is(head, "index.checked.shared") ||
      atom_is(head, "index.checked.mut") ||
      atom_is(head, "index.proven.shared") ||
      atom_is(head, "index.proven.mut")) {
    return check_region_index(fc, form, result_type, produces);
  }

  if (atom_is(head, "bytes.borrow_elem.shared") ||
      atom_is(head, "bytes.borrow_elem.mut")) {
    return check_bytes_borrow_elem(fc, form, result_type, produces);
  }

  if (atom_is(head, "call")) {
    return check_call(fc, form, result_type, produces);
  }

  if (atom_is(head, "fnref")) {
    return check_fnref(fc, form, result_type, produces);
  }
  if (atom_is(head, "call.indirect")) {
    return check_indirect_call(fc, form, result_type, produces);
  }

  if (atom_is(head, "string")) {
    if (len != 2 || items[1]->kind != ANL_SEXPR_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "string instruction requires one string literal");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true;
    return true;
  }
  if (atom_is(head, "str.len")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.len takes one string");
    anl_sem_type *st = NULL;
    if (!lookup_temp(fc, items[1], &st) || st->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.len requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true;
    return true;
  }
  if (atom_is(head, "str.eq")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.eq takes two strings");
    anl_sem_type *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        a->kind != ANL_SEM_STRING || b->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.eq requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true;
    return true;
  }
  if (atom_is(head, "str.concat")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.concat takes two strings");
    anl_sem_type *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        a->kind != ANL_SEM_STRING || b->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.concat requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true;
    return true;
  }
  if (atom_is(head, "str.slice")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.slice takes string, start, len");
    anl_sem_type *s0 = NULL, *st = NULL, *ln = NULL;
    if (!lookup_temp(fc, items[1], &s0) || s0->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.slice requires string");
    if (!lookup_temp(fc, items[2], &st) || !lookup_temp(fc, items[3], &ln) ||
        st->kind != ANL_SEM_INT || st->bits != 64 || st->is_signed ||
        ln->kind != ANL_SEM_INT || ln->bits != 64 || ln->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.slice bounds must be u64");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true;
    return true;
  }
  if (atom_is(head, "str.pin")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.pin takes string");
    anl_sem_type *s = NULL;
    if (!lookup_temp(fc, items[1], &s) || s->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.pin requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "str.unpin")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.unpin takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.unpin requires i64 handle");
    *produces = false; return true;
  }
  if (atom_is(head, "str.pinned")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.pinned takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.pinned requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.find")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.find takes string, needle, start");
    anl_sem_type *a = NULL, *b = NULL, *c = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        !lookup_temp(fc, items[3], &c) ||
        a->kind != ANL_SEM_STRING || b->kind != ANL_SEM_STRING ||
        c->kind != ANL_SEM_INT || c->bits != 64 || c->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.find requires two strings and u64 start");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true;
    return true;
  }
  if (atom_is(head, "str.join")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.join takes parts slice and separator");
    anl_sem_type *parts = NULL, *sep = NULL;
    if (!lookup_temp(fc, items[1], &parts) || !lookup_temp(fc, items[2], &sep) ||
        (parts->kind != ANL_SEM_SLICE && parts->kind != ANL_SEM_SLICE_MUT) ||
        parts->inner == NULL || parts->inner->kind != ANL_SEM_STRING ||
        sep->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.join requires string slice and string separator");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true;
    return true;
  }
  if (atom_is(head, "str.replace")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.replace takes string, from, to");
    anl_sem_type *a = NULL, *b = NULL, *c = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        !lookup_temp(fc, items[3], &c) ||
        a->kind != ANL_SEM_STRING || b->kind != ANL_SEM_STRING || c->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.replace requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true;
    return true;
  }
  if (atom_is(head, "slice.sum_u32") || atom_is(head, "slice.count_u32") ||
      atom_is(head, "slice.max_u32") || atom_is(head, "slice.min_u32") ||
      atom_is(head, "slice.fill_u32") || atom_is(head, "slice.copy_u32") ||
      atom_is(head, "slice.set_u32")) {
    bool is_fill = atom_is(head, "slice.fill_u32");
    bool is_copy = atom_is(head, "slice.copy_u32");
    bool is_set = atom_is(head, "slice.set_u32");
    bool is_sum = atom_is(head, "slice.sum_u32");
    bool is_count = atom_is(head, "slice.count_u32");
    bool is_max = atom_is(head, "slice.max_u32");
    bool is_min = atom_is(head, "slice.min_u32");
    size_t need = is_sum ? 2u : (is_copy || is_fill || is_set ? 4u : 3u);
    if (len != need)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "invalid slice op arity");
    anl_sem_type *sl = NULL;
    if (!lookup_temp(fc, items[1], &sl) ||
        (sl->kind != ANL_SEM_SLICE && sl->kind != ANL_SEM_SLICE_MUT) ||
        sl->inner == NULL || sl->inner->kind != ANL_SEM_INT ||
        sl->inner->bits != 32 || sl->inner->is_signed)
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE", "slice op requires slice of u32");
    if ((is_fill || is_copy || is_set) && sl->kind != ANL_SEM_SLICE_MUT)
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE", "slice mutation requires slice-mut");
    if (is_count || is_max || is_min) {
      anl_sem_type *v = NULL;
      if (!lookup_temp(fc, items[2], &v) || v->kind != ANL_SEM_INT ||
          v->bits != 32 || v->is_signed)
        return chk_fail(fc->checker, items[2], ANL_DIAG_TYPE_MISMATCH, "TYPE", "slice op requires u32 value");
    }
    if (is_fill) {
      anl_sem_type *n = NULL, *v = NULL;
      if (!lookup_temp(fc, items[2], &n) || n->kind != ANL_SEM_INT ||
          n->bits != 64 || n->is_signed ||
          !lookup_temp(fc, items[3], &v) || v->kind != ANL_SEM_INT ||
          v->bits != 32 || v->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "slice.fill_u32 requires u64 n and u32 value");
    }
    if (is_set) {
      anl_sem_type *idx = NULL, *v = NULL;
      if (!lookup_temp(fc, items[2], &idx) || idx->kind != ANL_SEM_INT ||
          idx->bits != 64 || idx->is_signed ||
          !lookup_temp(fc, items[3], &v) || v->kind != ANL_SEM_INT ||
          v->bits != 32 || v->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "slice.set_u32 requires u64 idx and u32 value");
    }
    if (is_copy) {
      anl_sem_type *src = NULL, *n = NULL;
      if (!lookup_temp(fc, items[2], &src) ||
          (src->kind != ANL_SEM_SLICE && src->kind != ANL_SEM_SLICE_MUT) ||
          src->inner == NULL || src->inner->kind != ANL_SEM_INT ||
          src->inner->bits != 32 || src->inner->is_signed ||
          !lookup_temp(fc, items[3], &n) || n->kind != ANL_SEM_INT ||
          n->bits != 64 || n->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "slice.copy_u32 requires dst, src, u64 n");
    }
    if (is_fill || is_copy) { *produces = false; return true; }
    if (is_set) {
      *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
      *produces = true; return true;
    }
    if (is_sum || is_count) {
      *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    } else {
      *result_type = type_basic(fc->checker, ANL_SEM_INT, 32, false);
    }
    *produces = true;
    return true;
  }
  if (atom_is(head, "str.repeat")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.repeat takes string and u64");
    anl_sem_type *a = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &n) ||
        a->kind != ANL_SEM_STRING || n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.repeat requires string and u64");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true;
    return true;
  }
  if (atom_is(head, "str.trim")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.trim takes one string");
    anl_sem_type *a = NULL;
    if (!lookup_temp(fc, items[1], &a) || a->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.trim requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true;
    return true;
  }
  if (atom_is(head, "slice.swap_u32")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "slice.swap_u32 takes slice, i, j");
    anl_sem_type *sl = NULL, *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &sl) || sl->kind != ANL_SEM_SLICE_MUT ||
        sl->inner == NULL || sl->inner->kind != ANL_SEM_INT ||
        sl->inner->bits != 32 || sl->inner->is_signed ||
        !lookup_temp(fc, items[2], &a) || a->kind != ANL_SEM_INT || a->bits != 64 || a->is_signed ||
        !lookup_temp(fc, items[3], &b) || b->kind != ANL_SEM_INT || b->bits != 64 || b->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "slice.swap_u32 requires slice-mut and two u64 indices");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "slice.reverse_u32") || atom_is(head, "slice.sort_u32")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "slice mutation takes one slice");
    anl_sem_type *sl = NULL;
    if (!lookup_temp(fc, items[1], &sl) || sl->kind != ANL_SEM_SLICE_MUT ||
        sl->inner == NULL || sl->inner->kind != ANL_SEM_INT ||
        sl->inner->bits != 32 || sl->inner->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "slice mutation requires slice-mut of u32");
    *produces = false; return true;
  }
  if (atom_is(head, "str.trim_start") || atom_is(head, "str.trim_end") ||
      atom_is(head, "str.to_upper") || atom_is(head, "str.to_lower")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "string transform takes one string");
    anl_sem_type *a = NULL;
    if (!lookup_temp(fc, items[1], &a) || a->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "string transform requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.compare")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.compare takes two strings");
    anl_sem_type *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        a->kind != ANL_SEM_STRING || b->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.compare requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 32, true);
    *produces = true; return true;
  }
  if (atom_is(head, "str.rfind")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.rfind takes string, needle, start");
    anl_sem_type *a = NULL, *b = NULL, *s = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        !lookup_temp(fc, items[3], &s) || a->kind != ANL_SEM_STRING ||
        b->kind != ANL_SEM_STRING || s->kind != ANL_SEM_INT || s->bits != 64 || s->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.rfind requires two strings and u64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.byte_at")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.byte_at takes string and u64");
    anl_sem_type *a = NULL, *i = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &i) ||
        a->kind != ANL_SEM_STRING || i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.byte_at requires string and u64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 8, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.parse_digits8")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.parse_digits8 takes string and u64");
    anl_sem_type *a = NULL, *i = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &i) ||
        a->kind != ANL_SEM_STRING || i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.parse_digits8 requires string and u64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.count_digits8_unchecked")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "str.count_digits8_unchecked takes string and u64");
    anl_sem_type *a = NULL, *i = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &i) ||
        a->kind != ANL_SEM_STRING || i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "str.count_digits8_unchecked requires string and u64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.parse_digits8_unchecked")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "str.parse_digits8_unchecked takes string, offset and count u64");
    anl_sem_type *a = NULL, *o = NULL, *c = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &c) || a->kind != ANL_SEM_STRING ||
        o->kind != ANL_SEM_INT || o->bits != 64 || o->is_signed ||
        c->kind != ANL_SEM_INT || c->bits != 64 || c->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "str.parse_digits8_unchecked requires string, u64 and u64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.find_special_slow")) {
    if (len != 7) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.find_special_slow takes string, from u64, c1/c2/lo/hi u32");
    anl_sem_type *a = NULL, *i = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &i) ||
        a->kind != ANL_SEM_STRING || i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.find_special_slow requires string and u64");
    for (size_t k = 3; k < 7; ++k) {
      anl_sem_type *v = NULL;
      if (!lookup_temp(fc, items[k], &v) || v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.find_special_slow requires u32 class bytes");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.scan_quoted")) {
    if (len != 7) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.scan_quoted takes string, from u64, quote/escape/lo/hi u32");
    anl_sem_type *a = NULL, *i = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &i) ||
        a->kind != ANL_SEM_STRING || i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.scan_quoted requires string and u64");
    for (size_t k = 3; k < 7; ++k) {
      anl_sem_type *v = NULL;
      if (!lookup_temp(fc, items[k], &v) || v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.scan_quoted requires u32 class bytes");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "str.find_special")) {
    if (len != 7) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.find_special takes string, from u64, c1/c2/lo/hi u32");
    anl_sem_type *a = NULL, *i = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &i) ||
        a->kind != ANL_SEM_STRING || i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.find_special requires string and u64");
    for (size_t k = 3; k < 7; ++k) {
      anl_sem_type *v = NULL;
      if (!lookup_temp(fc, items[k], &v) || v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.find_special requires u32 class bytes");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.load_u32_le") || atom_is(head, "str.load_u64_le")) {
    const bool is64 = atom_is(head, "str.load_u64_le");
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", is64 ? "str.load_u64_le takes string and u64" : "str.load_u32_le takes string and u64");
    anl_sem_type *a = NULL, *i = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &i) ||
        a->kind != ANL_SEM_STRING || i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", is64 ? "str.load_u64_le requires string and u64" : "str.load_u32_le requires string and u64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, is64 ? 64 : 32, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.load_u32_le_unchecked") ||
      atom_is(head, "str.load_u64_le_unchecked") ||
      atom_is(head, "str.load_u16_le_unchecked")) {
    const bool is64 = atom_is(head, "str.load_u64_le_unchecked");
    const bool is16 = atom_is(head, "str.load_u16_le_unchecked");
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  is64 ? "str.load_u64_le_unchecked takes string and u64"
                                       : (is16 ? "str.load_u16_le_unchecked takes string and u64"
                                               : "str.load_u32_le_unchecked takes string and u64"));
    anl_sem_type *a = NULL, *i = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &i) ||
        a->kind != ANL_SEM_STRING || i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      is64 ? "str.load_u64_le_unchecked requires string and u64"
                           : "str.load_u32_le_unchecked requires string and u64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, is64 ? 64 : 32, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.byte_at_unchecked")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "str.byte_at_unchecked takes string and u64");
    anl_sem_type *a = NULL, *i = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &i) ||
        a->kind != ANL_SEM_STRING || i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "str.byte_at_unchecked requires string and u64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 32, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.slice_unchecked")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "str.slice_unchecked takes string, start and end");
    anl_sem_type *s0 = NULL, *st = NULL, *en = NULL;
    if (!lookup_temp(fc, items[1], &s0) || s0->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "str.slice_unchecked requires string");
    if (!lookup_temp(fc, items[2], &st) || !lookup_temp(fc, items[3], &en) ||
        st->kind != ANL_SEM_INT || st->bits != 64 || st->is_signed ||
        en->kind != ANL_SEM_INT || en->bits != 64 || en->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "str.slice_unchecked bounds must be u64");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "slice.index_of_u32") ||
      atom_is(head, "slice.last_index_of_u32") ||
      atom_is(head, "slice.binary_search_u32")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "slice search takes slice and key");
    anl_sem_type *sl = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &sl) ||
        (sl->kind != ANL_SEM_SLICE && sl->kind != ANL_SEM_SLICE_MUT) ||
        sl->inner == NULL || sl->inner->kind != ANL_SEM_INT ||
        sl->inner->bits != 32 || sl->inner->is_signed ||
        !lookup_temp(fc, items[2], &v) || v->kind != ANL_SEM_INT ||
        v->bits != 32 || v->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "slice search requires slice of u32 and u32 key");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.from_u64")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.from_u64 takes one u64");
    anl_sem_type *n = NULL;
    if (!lookup_temp(fc, items[1], &n) || n->kind != ANL_SEM_INT ||
        n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.from_u64 requires u64");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.from_f64")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.from_f64 takes f64 and u32 precision");
    anl_sem_type *f = NULL, *p = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &p) ||
        f->kind != ANL_SEM_FLOAT || p->kind != ANL_SEM_INT ||
        p->bits != 32 || p->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.from_f64 requires f64 and u32");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.from_u64_hex")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.from_u64_hex takes one u64");
    anl_sem_type *n = NULL;
    if (!lookup_temp(fc, items[1], &n) || n->kind != ANL_SEM_INT ||
        n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.from_u64_hex requires u64");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "str.from_i64")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.from_i64 takes one i64");
    anl_sem_type *n = NULL;
    if (!lookup_temp(fc, items[1], &n) || n->kind != ANL_SEM_INT ||
        n->bits != 64 || !n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.from_i64 requires i64");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "slice.rotate_left_u32") || atom_is(head, "slice.rotate_right_u32")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "slice rotate takes slice and u64");
    anl_sem_type *sl = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &sl) || sl->kind != ANL_SEM_SLICE_MUT ||
        sl->inner == NULL || sl->inner->kind != ANL_SEM_INT ||
        sl->inner->bits != 32 || sl->inner->is_signed ||
        !lookup_temp(fc, items[2], &n) || n->kind != ANL_SEM_INT ||
        n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "slice rotate requires slice-mut of u32 and u64");
    *produces = false; return true;
  }
  if (atom_is(head, "bytes.new")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.new takes capacity");
    anl_sem_type *n = NULL;
    if (!lookup_temp(fc, items[1], &n) || n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.new requires u64 capacity");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.new_from_raw")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.new_from_raw takes pointer and u64 length");
    anl_sem_type *p = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &p) || !lookup_temp(fc, items[2], &n) ||
        !type_is_raw_u8_ptr(p, false) ||
        n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "bytes.new_from_raw requires (rawptr u8) and u64 length");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.append_raw")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.append_raw takes handle, pointer and u64 length");
    anl_sem_type *h = NULL, *p = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &p) ||
        !lookup_temp(fc, items[3], &n) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        !type_is_raw_u8_ptr(p, false) ||
        n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "bytes.append_raw requires i64, (rawptr u8), u64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.copy_to_raw")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.copy_to_raw takes handle, offset, pointer and u64 length");
    anl_sem_type *h = NULL, *o = NULL, *p = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &p) || !lookup_temp(fc, items[4], &n) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || o->is_signed ||
        !type_is_raw_u8_ptr(p, true) ||
        n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "bytes.copy_to_raw requires i64, u64, (rawptr-mut u8), u64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.append_u8")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.append_u8 takes handle and u32");
    anl_sem_type *h = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &v) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.append_u8 requires i64 handle and u32 value");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.append2_u8")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.append2_u8 takes handle and two u32");
    anl_sem_type *h = NULL, *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &a) || !lookup_temp(fc, items[3], &b) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        a->kind != ANL_SEM_INT || a->bits != 32 || a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 32 || b->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.append2_u8 requires i64, u32, u32");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.append_str")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.append_str takes handle and string");
    anl_sem_type *h = NULL, *s = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &s) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        s->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.append_str requires i64 handle and string");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.append_range")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.append_range takes handle, string, start, end");
    anl_sem_type *h = NULL, *s = NULL, *a = NULL, *e = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &s) ||
        !lookup_temp(fc, items[3], &a) || !lookup_temp(fc, items[4], &e) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        s->kind != ANL_SEM_STRING ||
        a->kind != ANL_SEM_INT || a->bits != 64 || a->is_signed ||
        e->kind != ANL_SEM_INT || e->bits != 64 || e->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.append_range requires i64, string, u64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.append_range_u8") || atom_is(head, "bytes.append_range2_u8")) {
    const bool two = atom_is(head, "bytes.append_range2_u8");
    size_t arity = two ? 7u : 6u;
    if (len != arity) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes range u8 append arity");
    anl_sem_type *h = NULL, *s = NULL, *a = NULL, *b = NULL, *c = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &s) ||
        !lookup_temp(fc, items[3], &a) || !lookup_temp(fc, items[4], &b) ||
        !lookup_temp(fc, items[5], &c) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        s->kind != ANL_SEM_STRING ||
        a->kind != ANL_SEM_INT || a->bits != 64 || a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 64 || b->is_signed ||
        c->kind != ANL_SEM_INT || c->bits != 32 || c->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes range u8 append requires i64, string, u64, u64, u32");
    if (two) {
      anl_sem_type *d = NULL;
      if (!lookup_temp(fc, items[6], &d) || d->kind != ANL_SEM_INT || d->bits != 32 || d->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.append_range2_u8 requires second u32");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.len")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.len takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.len requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.is_live")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.is_live takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.is_live requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.to_string")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.to_string takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.to_string requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.take_string")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.take_string takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.take_string requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.free")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.free takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.free requires i64 handle");
    *produces = false; return true;
  }
  if (atom_is(head, "bytes.get_u8")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.get_u8 takes handle, index, fallback");
    anl_sem_type *h = NULL, *i = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &i) ||
        !lookup_temp(fc, items[3], &f) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed ||
        f->kind != ANL_SEM_INT || f->bits != 32 || f->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.get_u8 requires i64, u64, u32");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 32, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.set_u8")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.set_u8 takes handle, index, value");
    anl_sem_type *h = NULL, *i = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &i) ||
        !lookup_temp(fc, items[3], &v) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed ||
        v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.set_u8 requires i64, u64, u32");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.copy_within")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.copy_within takes handle, dst, src, n");
    anl_sem_type *h = NULL, *d = NULL, *s = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &d) ||
        !lookup_temp(fc, items[3], &s) || !lookup_temp(fc, items[4], &n) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        d->kind != ANL_SEM_INT || d->bits != 64 || d->is_signed ||
        s->kind != ANL_SEM_INT || s->bits != 64 || s->is_signed ||
        n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.copy_within requires i64, u64, u64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.copy_within_unchecked")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "bytes.copy_within_unchecked takes handle, dst, src, n");
    anl_sem_type *h = NULL, *d = NULL, *s = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &d) ||
        !lookup_temp(fc, items[3], &s) || !lookup_temp(fc, items[4], &n) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        d->kind != ANL_SEM_INT || d->bits != 64 || d->is_signed ||
        s->kind != ANL_SEM_INT || s->bits != 64 || s->is_signed ||
        n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "bytes.copy_within_unchecked requires i64, u64, u64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.copy_from_str_unchecked")) {
    if (len != 6) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "bytes.copy_from_str_unchecked takes handle, dst, string, start, len");
    anl_sem_type *h = NULL, *d = NULL, *s = NULL, *a = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &d) ||
        !lookup_temp(fc, items[3], &s) || !lookup_temp(fc, items[4], &a) ||
        !lookup_temp(fc, items[5], &n) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        d->kind != ANL_SEM_INT || d->bits != 64 || d->is_signed ||
        s->kind != ANL_SEM_STRING ||
        a->kind != ANL_SEM_INT || a->bits != 64 || a->is_signed ||
        n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "bytes.copy_from_str_unchecked requires i64, u64, string, u64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.load_u64_le_unchecked")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "bytes.load_u64_le_unchecked takes handle and off");
    anl_sem_type *h = NULL, *o = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &o) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || o->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "bytes.load_u64_le_unchecked requires i64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.store_u64_le_unchecked")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "bytes.store_u64_le_unchecked takes handle, off and value");
    anl_sem_type *h = NULL, *o = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &v) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || o->is_signed ||
        v->kind != ANL_SEM_INT || v->bits != 64 || v->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "bytes.store_u64_le_unchecked requires i64, u64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.slice_to_string_unchecked")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "bytes.slice_to_string_unchecked takes handle, off and len");
    anl_sem_type *h = NULL, *o = NULL, *ln = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &ln) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || o->is_signed ||
        ln->kind != ANL_SEM_INT || ln->bits != 64 || ln->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "bytes.slice_to_string_unchecked requires i64, u64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.xor_pattern") || atom_is(head, "bytes.xor_pattern_unchecked")) {
    const bool unchecked = atom_is(head, "bytes.xor_pattern_unchecked");
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  unchecked ? "bytes.xor_pattern_unchecked takes handle, off, len, pattern"
                                            : "bytes.xor_pattern takes handle, off, len, pattern");
    anl_sem_type *h = NULL, *o = NULL, *n = NULL, *p = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &n) || !lookup_temp(fc, items[4], &p) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || o->is_signed ||
        n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed ||
        p->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      unchecked ? "bytes.xor_pattern_unchecked requires i64, u64, u64, string"
                                : "bytes.xor_pattern requires i64, u64, u64, string");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.copy_from_str")) {
    if (len != 6) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.copy_from_str takes handle, dst, string, start, end");
    anl_sem_type *h = NULL, *d = NULL, *s = NULL, *a = NULL, *e = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &d) ||
        !lookup_temp(fc, items[3], &s) || !lookup_temp(fc, items[4], &a) ||
        !lookup_temp(fc, items[5], &e) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        d->kind != ANL_SEM_INT || d->bits != 64 || d->is_signed ||
        s->kind != ANL_SEM_STRING ||
        a->kind != ANL_SEM_INT || a->bits != 64 || a->is_signed ||
        e->kind != ANL_SEM_INT || e->bits != 64 || e->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.copy_from_str requires i64, u64, string, u64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.load_u64_le")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.load_u64_le takes handle, off, default");
    anl_sem_type *h = NULL, *o = NULL, *d = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &d) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || o->is_signed ||
        d->kind != ANL_SEM_INT || d->bits != 64 || d->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.load_u64_le requires i64, u64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.store_u64_le")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.store_u64_le takes handle, off, value");
    anl_sem_type *h = NULL, *o = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &v) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || o->is_signed ||
        v->kind != ANL_SEM_INT || v->bits != 64 || v->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.store_u64_le requires i64, u64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.load_u32_le")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.load_u32_le takes handle, off, default");
    anl_sem_type *h = NULL, *o = NULL, *d = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &d) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || o->is_signed ||
        d->kind != ANL_SEM_INT || d->bits != 64 || d->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.load_u32_le requires i64, u64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.store_u32_le")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.store_u32_le takes handle, off, value");
    anl_sem_type *h = NULL, *o = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &v) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || o->is_signed ||
        v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.store_u32_le requires i64, u64, u32");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.slice_to_string") || atom_is(head, "bytes.as_string")) {
    const bool is_view = atom_is(head, "bytes.as_string");
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  is_view ? "bytes.as_string takes handle, start, len"
                                          : "bytes.slice_to_string takes handle, start, len");
    anl_sem_type *h = NULL, *st = NULL, *ln = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &st) ||
        !lookup_temp(fc, items[3], &ln) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        st->kind != ANL_SEM_INT || st->bits != 64 || st->is_signed ||
        ln->kind != ANL_SEM_INT || ln->bits != 64 || ln->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      is_view ? "bytes.as_string requires i64, u64, u64"
                              : "bytes.slice_to_string requires i64, u64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.truncate") || atom_is(head, "bytes.reserve") ||
      atom_is(head, "bytes.set_len")) {
    const bool is_trunc = atom_is(head, "bytes.truncate");
    const bool is_reserve = atom_is(head, "bytes.reserve");
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  is_trunc ? "bytes.truncate takes handle and newlen"
                                           : (is_reserve ? "bytes.reserve takes handle and cap"
                                                         : "bytes.set_len takes handle and newlen"));
    anl_sem_type *h = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &n) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      is_trunc ? "bytes.truncate requires i64 handle and u64 newlen"
                               : (is_reserve ? "bytes.reserve requires i64 handle and u64 cap"
                                             : "bytes.set_len requires i64 handle and u64 newlen"));
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.capacity")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bytes.capacity takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bytes.capacity requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.data_addr")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "bytes.data_addr takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT ||
        h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "bytes.data_addr requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bytes.zeroize")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "bytes.zeroize takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT ||
        h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "bytes.zeroize requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.new_u32")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.new_u32 takes capacity");
    anl_sem_type *n = NULL;
    if (!lookup_temp(fc, items[1], &n) || n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.new_u32 requires u64 capacity");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.push_u32")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.push_u32 takes handle and u32");
    anl_sem_type *h = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &v) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.push_u32 requires i64 handle and u32 value");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.len_u32")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.len_u32 takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.len_u32 requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.data_addr_u32")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "vec.data_addr_u32 takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT ||
        h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "vec.data_addr_u32 requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.get_u32")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.get_u32 takes handle, index, fallback");
    anl_sem_type *h = NULL, *i = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &i) || !lookup_temp(fc, items[3], &f) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed ||
        f->kind != ANL_SEM_INT || f->bits != 32 || f->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.get_u32 requires i64, u64, u32");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 32, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.set_u32")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.set_u32 takes handle, index, value");
    anl_sem_type *h = NULL, *i = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &i) || !lookup_temp(fc, items[3], &v) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed ||
        v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.set_u32 requires i64, u64, u32");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.get_u32_unchecked")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "vec.get_u32_unchecked takes handle and index");
    anl_sem_type *h = NULL, *i = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &i) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "vec.get_u32_unchecked requires i64 and u64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 32, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.set_u32_unchecked")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "vec.set_u32_unchecked takes handle, index and value");
    anl_sem_type *h = NULL, *i = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &i) ||
        !lookup_temp(fc, items[3], &v) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed ||
        v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "vec.set_u32_unchecked requires i64, u64, u32");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.append_u32_unchecked")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "vec.append_u32_unchecked takes handle and value");
    anl_sem_type *h = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &v) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "vec.append_u32_unchecked requires i64 and u32");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.append_u32_4_unchecked")) {
    if (len != 6) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "vec.append_u32_4_unchecked takes handle and four u32");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "vec.append_u32_4_unchecked requires i64 handle");
    for (size_t k = 2; k < 6; ++k) {
      anl_sem_type *v = NULL;
      if (!lookup_temp(fc, items[k], &v) || v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "vec.append_u32_4_unchecked requires u32 values");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.append_u32_5_unchecked")) {
    if (len != 7) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                                  "vec.append_u32_5_unchecked takes handle and five u32");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "vec.append_u32_5_unchecked requires i64 handle");
    for (size_t k = 2; k < 7; ++k) {
      anl_sem_type *v = NULL;
      if (!lookup_temp(fc, items[k], &v) || v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "vec.append_u32_5_unchecked requires u32 values");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.pop_u32")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.pop_u32 takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.pop_u32 requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 32, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.clear_u32")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.clear_u32 takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.clear_u32 requires i64 handle");
    *produces = false; return true;
  }
  if (atom_is(head, "vec.reserve_u32")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.reserve_u32 takes handle and capacity");
    anl_sem_type *h = NULL, *c = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &c) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        c->kind != ANL_SEM_INT || c->bits != 64 || c->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.reserve_u32 requires i64 handle and u64 cap");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.swap_u32")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.swap_u32 takes two handles");
    anl_sem_type *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        a->kind != ANL_SEM_INT || a->bits != 64 || !a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 64 || !b->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.swap_u32 requires i64 handles");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.capacity_u32")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.capacity_u32 takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.capacity_u32 requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.shrink_u32")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.shrink_u32 takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.shrink_u32 requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.copy_within_u32")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.copy_within_u32 takes handle, dst, src, n");
    anl_sem_type *h = NULL, *d = NULL, *s = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &d) ||
        !lookup_temp(fc, items[3], &s) || !lookup_temp(fc, items[4], &n) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        d->kind != ANL_SEM_INT || d->bits != 64 || d->is_signed ||
        s->kind != ANL_SEM_INT || s->bits != 64 || s->is_signed ||
        n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.copy_within_u32 requires i64, u64, u64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.fill_u32")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.fill_u32 takes handle, dst, value, n");
    anl_sem_type *h = NULL, *d = NULL, *v = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &d) ||
        !lookup_temp(fc, items[3], &v) || !lookup_temp(fc, items[4], &n) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        d->kind != ANL_SEM_INT || d->bits != 64 || d->is_signed ||
        v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed ||
        n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.fill_u32 requires i64, u64, u32, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.to_string_u32")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.to_string_u32 takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.to_string_u32 requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.append_str_u32")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.append_str_u32 takes handle and string");
    anl_sem_type *h = NULL, *s = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &s) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        s->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.append_str_u32 requires i64 handle and string");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.slice_to_string_u32")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.slice_to_string_u32 takes handle, start, len");
    anl_sem_type *h = NULL, *st = NULL, *ln = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &st) ||
        !lookup_temp(fc, items[3], &ln) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        st->kind != ANL_SEM_INT || st->bits != 64 || st->is_signed ||
        ln->kind != ANL_SEM_INT || ln->bits != 64 || ln->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.slice_to_string_u32 requires i64, u64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.append_u32_2")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.append_u32_2 takes handle and two u32");
    anl_sem_type *h = NULL, *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &a) || !lookup_temp(fc, items[3], &b) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        a->kind != ANL_SEM_INT || a->bits != 32 || a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 32 || b->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.append_u32_2 requires i64, u32, u32");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.pop_u32_2")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.pop_u32_2 takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.pop_u32_2 requires i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.set_u32_3")) {
    if (len != 6) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.set_u32_3 takes handle, index, three u32");
    anl_sem_type *h = NULL, *i = NULL, *a = NULL, *b = NULL, *c = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &i) ||
        !lookup_temp(fc, items[3], &a) || !lookup_temp(fc, items[4], &b) || !lookup_temp(fc, items[5], &c) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed ||
        a->kind != ANL_SEM_INT || a->bits != 32 || a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 32 || b->is_signed ||
        c->kind != ANL_SEM_INT || c->bits != 32 || c->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.set_u32_3 requires i64, u64, u32, u32, u32");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.append_u32_5")) {
    if (len != 7) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.append_u32_5 takes handle and five u32");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.append_u32_5 requires i64 handle");
    for (size_t k = 2; k < 7; ++k) {
      anl_sem_type *v = NULL;
      if (!lookup_temp(fc, items[k], &v) || v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.append_u32_5 requires u32 values");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.set_u32_2")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.set_u32_2 takes handle, index, two u32");
    anl_sem_type *h = NULL, *i = NULL, *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &i) ||
        !lookup_temp(fc, items[3], &a) || !lookup_temp(fc, items[4], &b) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed ||
        a->kind != ANL_SEM_INT || a->bits != 32 || a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 32 || b->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.set_u32_2 requires i64, u64, u32, u32");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.replace_u32_2")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.replace_u32_2 takes handle, index, two u32");
    anl_sem_type *h = NULL, *i = NULL, *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &i) ||
        !lookup_temp(fc, items[3], &a) || !lookup_temp(fc, items[4], &b) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed ||
        a->kind != ANL_SEM_INT || a->bits != 32 || a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 32 || b->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.replace_u32_2 requires i64, u64, u32, u32");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.write_u32_5")) {
    if (len != 8) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.write_u32_5 takes handle, index and five u32");
    anl_sem_type *h = NULL, *i = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &i) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.write_u32_5 requires i64 and u64");
    for (size_t k = 3; k < 8; ++k) {
      anl_sem_type *v = NULL;
      if (!lookup_temp(fc, items[k], &v) || v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.write_u32_5 requires u32 values");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.exchange_u32_2")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.exchange_u32_2 takes handle, index, two u32");
    anl_sem_type *h = NULL, *i = NULL, *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &i) ||
        !lookup_temp(fc, items[3], &a) || !lookup_temp(fc, items[4], &b) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed ||
        a->kind != ANL_SEM_INT || a->bits != 32 || a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 32 || b->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.exchange_u32_2 requires i64, u64, u32, u32");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.set_len_u32")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.set_len_u32 takes handle and u64");
    anl_sem_type *h = NULL, *l = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &l) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        l->kind != ANL_SEM_INT || l->bits != 64 || l->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.set_len_u32 requires i64 and u64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.append_u32_4")) {
    if (len != 6) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.append_u32_4 takes handle and four u32");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.append_u32_4 requires i64 handle");
    for (size_t k = 2; k < 6; ++k) {
      anl_sem_type *v = NULL;
      if (!lookup_temp(fc, items[k], &v) || v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.append_u32_4 requires u32 values");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.append_u32_6")) {
    if (len != 8) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.append_u32_6 takes handle and six u32");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.append_u32_6 requires i64 handle");
    for (size_t k = 2; k < 8; ++k) {
      anl_sem_type *v = NULL;
      if (!lookup_temp(fc, items[k], &v) || v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.append_u32_6 requires u32 values");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "vec.free_u32")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "vec.free_u32 takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "vec.free_u32 requires i64 handle");
    *produces = false; return true;
  }
  if (atom_is(head, "process.run")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "process.run takes command string");
    anl_sem_type *c = NULL;
    if (!lookup_temp(fc, items[1], &c) || c->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "process.run requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "process.pid")) {
    if (len != 1) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "process.pid takes no operands");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "process.cwd")) {
    if (len != 1) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "process.cwd takes no operands");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "process.chdir")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "process.chdir takes path string");
    anl_sem_type *p = NULL;
    if (!lookup_temp(fc, items[1], &p) || p->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "process.chdir requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "process.spawn_argv")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "process.spawn_argv takes argv, input, max_output, timeout_ms");
    anl_sem_type *a = NULL, *in = NULL, *m = NULL, *to = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &in) ||
        !lookup_temp(fc, items[3], &m) || !lookup_temp(fc, items[4], &to) ||
        a->kind != ANL_SEM_STRING || in->kind != ANL_SEM_STRING ||
        m->kind != ANL_SEM_INT || m->bits != 64 || m->is_signed ||
        to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "process.spawn_argv requires string, string, u64, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "process.result_error") || atom_is(head, "process.result_exit_code") ||
      atom_is(head, "process.result_signal")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "process result accessor takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "process result accessor requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "process.result_stdout") || atom_is(head, "process.result_stderr")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "process result string takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "process result string requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "process.result_free")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "process.result_free takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "process.result_free requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "process.spawn_child")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "process.spawn_child takes argv, workdir, env, env_mode");
    anl_sem_type *a = NULL, *w = NULL, *e = NULL, *m = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &w) ||
        !lookup_temp(fc, items[3], &e) || !lookup_temp(fc, items[4], &m) ||
        a->kind != ANL_SEM_STRING || w->kind != ANL_SEM_STRING ||
        e->kind != ANL_SEM_STRING ||
        m->kind != ANL_SEM_INT || m->bits != 64 || !m->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "process.spawn_child requires string, string, string, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "process.child_info") || atom_is(head, "process.child_wait") ||
      atom_is(head, "process.kill_pid") || atom_is(head, "process.signal_set")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "process child/signal op takes two i64");
    anl_sem_type *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        a->kind != ANL_SEM_INT || a->bits != 64 || !a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 64 || !b->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "process child/signal op requires i64, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "process.child_close_io")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "process.child_close_io takes handle and stream");
    anl_sem_type *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        a->kind != ANL_SEM_INT || a->bits != 64 || !a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 64 || !b->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "process.child_close_io requires i64, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "process.child_free")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "process.child_free takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "process.child_free requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "process.child_write")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "process.child_write takes handle, data, timeout_ms");
    anl_sem_type *h = NULL, *d = NULL, *t = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &d) ||
        !lookup_temp(fc, items[3], &t) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        d->kind != ANL_SEM_STRING ||
        t->kind != ANL_SEM_INT || t->bits != 64 || !t->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "process.child_write requires i64 handle, string data, i64 timeout_ms");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "bit.popcount_u32") || atom_is(head, "bit.clz_u32") || atom_is(head, "bit.ctz_u32")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bit intrinsic takes u32");
    anl_sem_type *n = NULL;
    if (!lookup_temp(fc, items[1], &n) || n->kind != ANL_SEM_INT || n->bits != 32 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bit intrinsic requires u32");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 32, false);
    *produces = true; return true;
  }
  if (atom_is(head, "bit.popcount_u64") || atom_is(head, "bit.clz_u64") || atom_is(head, "bit.ctz_u64")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "bit intrinsic takes u64");
    anl_sem_type *n = NULL;
    if (!lookup_temp(fc, items[1], &n) || n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "bit intrinsic requires u64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "coro.new_typed")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "coro.new_typed takes state, slots and type descriptor");
    anl_sem_type *st = NULL, *n = NULL, *d = NULL;
    if (!lookup_temp(fc, items[1], &st) || !lookup_temp(fc, items[2], &n) ||
        !lookup_temp(fc, items[3], &d) ||
        st->kind != ANL_SEM_INT || st->bits != 64 || !st->is_signed ||
        n->kind != ANL_SEM_INT || n->bits != 32 || n->is_signed ||
        d->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "coro.new_typed requires i64 state, u32 slots and string type descriptor");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "coro.slot_get_typed") || atom_is(head, "coro.slot_set_typed")) {
    const bool setop = atom_is(head, "coro.slot_set_typed");
    if (len != (setop ? 5u : 4u) || !is_atom(items[3]))
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "invalid coro typed slot op");
    anl_sem_type *slot_type = coro_scalar_sem_type(fc->checker, items[3]);
    if (slot_type == NULL)
      return chk_fail(fc->checker, items[3], ANL_DIAG_TYPE_INVALID, "TYPE", "coro typed slots require a Copy scalar type");
    anl_sem_type *h = NULL, *ix = NULL, *vv = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &ix) ||
        (setop && !lookup_temp(fc, items[4], &vv)) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        ix->kind != ANL_SEM_INT || ix->bits != 32 || ix->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "coro typed slot op requires i64 handle and u32 index");
    if (setop && !coro_sem_same_scalar(slot_type, vv))
      return chk_fail(fc->checker, items[4], ANL_DIAG_TYPE_MISMATCH, "TYPE", "coro.slot_set_typed value type mismatch");
    /* Owned string slots consume/move their linear operand; scalar slots
     * keep Copy semantics. */
    if (setop && atom_is(items[3], "string") && vv->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, items[4], ANL_DIAG_TYPE_MISMATCH, "TYPE", "coro.slot_set_typed value type mismatch");
    *result_type = setop ? type_basic(fc->checker, ANL_SEM_BOOL, 0, false)
                         : slot_type;
    *produces = true; return true;
  }
  if (atom_is(head, "coro.slot_type") || atom_is(head, "coro.slot_width") ||
      atom_is(head, "coro.slot_align") || atom_is(head, "coro.slot_offset")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "coro slot layout query takes handle and index");
    anl_sem_type *h = NULL, *ix = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &ix) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        ix->kind != ANL_SEM_INT || ix->bits != 32 || ix->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "coro slot layout query requires i64 handle and u32 index");
    *result_type = atom_is(head, "coro.slot_offset")
        ? type_basic(fc->checker, ANL_SEM_INT, 64, false)
        : type_basic(fc->checker, ANL_SEM_INT, 32, false);
    *produces = true; return true;
  }
  if (atom_is(head, "coro.data_offset") || atom_is(head, "coro.data_size")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "coro handle layout query takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "coro handle layout query requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "coro.new")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "coro.new takes state and slots");
    anl_sem_type *st = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &st) || !lookup_temp(fc, items[2], &n) ||
        st->kind != ANL_SEM_INT || st->bits != 64 || !st->is_signed ||
        n->kind != ANL_SEM_INT || n->bits != 32 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "coro.new requires i64 state and u32 slots");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "coro.free") || atom_is(head, "coro.state") || atom_is(head, "coro.done")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "coro handle op takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "coro handle op requires i64");
    if (atom_is(head, "coro.free")) { *produces = false; return true; }
    *result_type = atom_is(head, "coro.done") ? type_basic(fc->checker, ANL_SEM_BOOL, 0, false)
                                              : type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "coro.slot_get") || atom_is(head, "coro.slot_set")) {
    const bool setop = atom_is(head, "coro.slot_set");
    if (len != (setop ? 4u : 3u)) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "invalid coro slot op");
    anl_sem_type *h = NULL, *ix = NULL, *vv = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &ix) ||
        (setop && !lookup_temp(fc, items[3], &vv)) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        ix->kind != ANL_SEM_INT || ix->bits != 32 || ix->is_signed ||
        (setop && (vv->kind != ANL_SEM_INT || vv->bits != 64 || !vv->is_signed)))
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "coro slot op requires i64, u32, i64");
    *result_type = setop ? type_basic(fc->checker, ANL_SEM_BOOL, 0, false)
                         : type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "coro.set_state") || atom_is(head, "coro.set_done")) {
    const bool doneop = atom_is(head, "coro.set_done");
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "coro setter takes handle and value");
    anl_sem_type *h = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &v) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        (doneop ? v->kind != ANL_SEM_BOOL : (v->kind != ANL_SEM_INT || v->bits != 64 || !v->is_signed)))
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "invalid coro setter args");
    *produces = false; return true;
  }
  if (atom_is(head, "async.timer_new")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "async.timer_new takes delay and interval");
    anl_sem_type *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        a->kind != ANL_SEM_INT || a->bits != 64 || !a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 64 || !b->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "async.timer_new requires i64 args");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "async.timer_read") || atom_is(head, "async.timer_fd")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "async timer query takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "async timer query requires i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "async.timer_close")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "async.timer_close takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "async.timer_close requires i64");
    *produces = false; return true;
  }
  if (atom_is(head, "async.new")) {
    if (len != 1) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "async.new takes no args");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "async.add")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "async.add takes loop, handle, events");
    anl_sem_type *l = NULL, *h = NULL, *e = NULL;
    if (!lookup_temp(fc, items[1], &l) || !lookup_temp(fc, items[2], &h) || !lookup_temp(fc, items[3], &e) ||
        l->kind != ANL_SEM_INT || l->bits != 64 || !l->is_signed || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        e->kind != ANL_SEM_INT || e->bits != 32 || e->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "async.add requires i64, i64, u32");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "async.remove")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "async.remove takes loop and handle");
    anl_sem_type *l = NULL, *h = NULL;
    if (!lookup_temp(fc, items[1], &l) || !lookup_temp(fc, items[2], &h) ||
        l->kind != ANL_SEM_INT || l->bits != 64 || !l->is_signed || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "async.remove requires i64 handles");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "async.ready_events")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "async.ready_events takes loop and index");
    anl_sem_type *l = NULL, *ix = NULL;
    if (!lookup_temp(fc, items[1], &l) || !lookup_temp(fc, items[2], &ix) ||
        l->kind != ANL_SEM_INT || l->bits != 64 || !l->is_signed || ix->kind != ANL_SEM_INT || ix->bits != 64 || !ix->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "async.ready_events requires i64 args");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 32, false);
    *produces = true; return true;
  }
  if (atom_is(head, "async.wait") || atom_is(head, "async.ready_handle")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "async op takes loop and i64");
    anl_sem_type *l = NULL, *x = NULL;
    if (!lookup_temp(fc, items[1], &l) || !lookup_temp(fc, items[2], &x) ||
        l->kind != ANL_SEM_INT || l->bits != 64 || !l->is_signed || x->kind != ANL_SEM_INT || x->bits != 64 || !x->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "async op requires i64 args");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "async.close")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "async.close takes loop");
    anl_sem_type *l = NULL;
    if (!lookup_temp(fc, items[1], &l) || l->kind != ANL_SEM_INT || l->bits != 64 || !l->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "async.close requires i64");
    *produces = false; return true;
  }
  if (atom_is(head, "async.wake_new")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "async.wake_new takes loop");
    anl_sem_type *l = NULL;
    if (!lookup_temp(fc, items[1], &l) || l->kind != ANL_SEM_INT || l->bits != 64 || !l->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "async.wake_new requires i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "async.wake") || atom_is(head, "async.stop") ||
      atom_is(head, "async.stopped") || atom_is(head, "async.wake_close")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "async wake op takes handle");
    anl_sem_type *w = NULL;
    if (!lookup_temp(fc, items[1], &w) || w->kind != ANL_SEM_INT || w->bits != 64 || !w->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "async wake op requires i64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "sync.atomic_new_u64") || atom_is(head, "sync.atomic_new_u32") ||
      atom_is(head, "sync.atomic_free") ||
      atom_is(head, "sync.atomic_load_u64") || atom_is(head, "sync.atomic_load_u32") ||
      atom_is(head, "sync.atomic_store_u64") || atom_is(head, "sync.atomic_store_u32") ||
      atom_is(head, "sync.atomic_add_u64") || atom_is(head, "sync.atomic_add_u32") ||
      atom_is(head, "sync.atomic_sub_u64") || atom_is(head, "sync.atomic_sub_u32") ||
      atom_is(head, "sync.atomic_cas_u64") || atom_is(head, "sync.atomic_cas_u32")) {
    return check_sync_atomic(fc, form, head, len, items, result_type, produces);
  }
  if (atom_is(head, "sync.mutex_new") || atom_is(head, "sync.mutex_free") ||
      atom_is(head, "sync.mutex_lock") || atom_is(head, "sync.mutex_try_lock") ||
      atom_is(head, "sync.mutex_unlock") ||
      atom_is(head, "sync.condvar_new") || atom_is(head, "sync.condvar_free") ||
      atom_is(head, "sync.condvar_wait") || atom_is(head, "sync.condvar_signal") ||
      atom_is(head, "sync.condvar_broadcast") ||
      atom_is(head, "sync.thread_id") ||
      atom_is(head, "sync.tls_get") || atom_is(head, "sync.tls_set")) {
    return check_sync_context(fc, form, head, len, items, result_type,
                              produces);
  }
  if (atom_is(head, "thread.spawn") || atom_is(head, "thread.join")) {
    return check_thread_op(fc, form, head, len, items, result_type, produces);
  }
  if (atom_is(head, "net.udp_bind")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net.udp_bind takes host and port");
    anl_sem_type *h = NULL, *p = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &p) ||
        h->kind != ANL_SEM_STRING || p->kind != ANL_SEM_INT || p->bits != 32 || p->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net.udp_bind requires string and u32");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "net.udp_send_last")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net.udp_send_last takes handle, data, timeout");
    anl_sem_type *h = NULL, *d = NULL, *to = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &d) || !lookup_temp(fc, items[3], &to) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed || d->kind != ANL_SEM_STRING ||
        to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net.udp_send_last requires handle, string, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "net.udp_recvfrom_or")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net.udp_recvfrom_or takes handle, max_len, timeout, fallback");
    anl_sem_type *h = NULL, *m = NULL, *to = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &m) || !lookup_temp(fc, items[3], &to) || !lookup_temp(fc, items[4], &f) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        m->kind != ANL_SEM_INT || m->bits != 64 || m->is_signed ||
        to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed || f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net.udp_recvfrom_or requires i64, u64, i64, string");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "net.udp_connect")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net.udp_connect takes host and port");
    anl_sem_type *h = NULL, *p = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &p) ||
        h->kind != ANL_SEM_STRING || p->kind != ANL_SEM_INT || p->bits != 32 || p->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net.udp_connect requires string and u32");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "net.resolve_or")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net.resolve_or takes host and fallback");
    anl_sem_type *h = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &f) || h->kind != ANL_SEM_STRING || f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net.resolve_or requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "net.unix_listen")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net.unix_listen takes path and backlog");
    anl_sem_type *path = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &path) || !lookup_temp(fc, items[2], &b) ||
        path->kind != ANL_SEM_STRING || b->kind != ANL_SEM_INT || b->bits != 32 || b->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net.unix_listen requires string and u32");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "net.unix_connect")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net.unix_connect takes path and timeout");
    anl_sem_type *path = NULL, *to = NULL;
    if (!lookup_temp(fc, items[1], &path) || !lookup_temp(fc, items[2], &to) ||
        path->kind != ANL_SEM_STRING || to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net.unix_connect requires string and i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "net.unix_accept")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net.unix_accept takes handle and timeout");
    anl_sem_type *h = NULL, *to = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &to) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net.unix_accept requires i64 handle and timeout");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "net.unix_dgram_bind") || atom_is(head, "net.unix_dgram_connect")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net unix dgram endpoint op takes path");
    anl_sem_type *path = NULL;
    if (!lookup_temp(fc, items[1], &path) || path->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net unix dgram endpoint op requires string path");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "net.unix_dgram_send_to")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net.unix_dgram_send_to takes handle, path, data, timeout");
    anl_sem_type *h = NULL, *path = NULL, *d = NULL, *to = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &path) ||
        !lookup_temp(fc, items[3], &d) || !lookup_temp(fc, items[4], &to) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        path->kind != ANL_SEM_STRING || d->kind != ANL_SEM_STRING ||
        to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net.unix_dgram_send_to requires i64, string, string, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.listen")) {
    if (len != 6) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.listen takes host, port, backlog, cert, key");
    anl_sem_type *h = NULL, *p = NULL, *b = NULL, *c = NULL, *k = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &p) || !lookup_temp(fc, items[3], &b) ||
        !lookup_temp(fc, items[4], &c) || !lookup_temp(fc, items[5], &k) ||
        h->kind != ANL_SEM_STRING || p->kind != ANL_SEM_INT || p->bits != 32 || p->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 32 || b->is_signed ||
        c->kind != ANL_SEM_STRING || k->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.listen requires string, u32, u32, string, string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.accept")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.accept takes listener and timeout");
    anl_sem_type *l = NULL, *to = NULL;
    if (!lookup_temp(fc, items[1], &l) || !lookup_temp(fc, items[2], &to) ||
        l->kind != ANL_SEM_INT || l->bits != 64 || !l->is_signed ||
        to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.accept requires i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "str.parse_f64_or")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "str.parse_f64_or takes string and fallback");
    anl_sem_type *s = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &s) || !lookup_temp(fc, items[2], &f) ||
        s->kind != ANL_SEM_STRING || f->kind != ANL_SEM_FLOAT)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "str.parse_f64_or requires string and f64");
    *result_type = type_basic(fc->checker, ANL_SEM_FLOAT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "time.utc_part")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "time.utc_part takes unix seconds and part id");
    anl_sem_type *t = NULL, *p = NULL;
    if (!lookup_temp(fc, items[1], &t) || !lookup_temp(fc, items[2], &p) ||
        t->kind != ANL_SEM_INT || t->bits != 64 || !t->is_signed ||
        p->kind != ANL_SEM_INT || p->bits != 32 || p->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "time.utc_part requires i64 and u32");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "time.iso8601_utc_or")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "time.iso8601_utc_or takes unix seconds and fallback");
    anl_sem_type *t = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &t) || !lookup_temp(fc, items[2], &f) ||
        t->kind != ANL_SEM_INT || t->bits != 64 || !t->is_signed || f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "time.iso8601_utc_or requires i64 and string");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.connect")) {
    if (len != 6) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.connect takes host, port, timeout, ca_file, verify");
    anl_sem_type *h = NULL, *p = NULL, *to = NULL, *ca = NULL, *vf = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &p) || !lookup_temp(fc, items[3], &to) ||
        !lookup_temp(fc, items[4], &ca) || !lookup_temp(fc, items[5], &vf) ||
        h->kind != ANL_SEM_STRING || p->kind != ANL_SEM_INT || p->bits != 32 || p->is_signed ||
        to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed ||
        ca->kind != ANL_SEM_STRING || vf->kind != ANL_SEM_BOOL)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.connect requires string, u32, i64, string, bool");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.send")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.send takes handle, data, timeout");
    anl_sem_type *h = NULL, *d = NULL, *to = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &d) || !lookup_temp(fc, items[3], &to) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed || d->kind != ANL_SEM_STRING ||
        to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.send requires handle, string, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.recv_or")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.recv_or takes handle, max_len, timeout, fallback");
    anl_sem_type *h = NULL, *m = NULL, *to = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &m) || !lookup_temp(fc, items[3], &to) || !lookup_temp(fc, items[4], &f) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed || m->kind != ANL_SEM_INT || m->bits != 64 || m->is_signed ||
        to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed || f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.recv_or requires i64, u64, i64, string");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.close")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.close takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.close requires i64");
    *produces = false; return true;
  }
  if (atom_is(head, "tls.connect_ex")) {
    if (len != 7) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.connect_ex takes host, port, timeout, ca_file, verify, alpn");
    anl_sem_type *h = NULL, *p = NULL, *to = NULL, *ca = NULL, *vf = NULL, *alpn = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &p) || !lookup_temp(fc, items[3], &to) ||
        !lookup_temp(fc, items[4], &ca) || !lookup_temp(fc, items[5], &vf) || !lookup_temp(fc, items[6], &alpn) ||
        h->kind != ANL_SEM_STRING || p->kind != ANL_SEM_INT || p->bits != 32 || p->is_signed ||
        to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed ||
        ca->kind != ANL_SEM_STRING || vf->kind != ANL_SEM_BOOL || alpn->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.connect_ex requires string, u32, i64, string, bool, string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.listen_alpn")) {
    if (len != 7) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.listen_alpn takes host, port, backlog, cert, key, alpn");
    anl_sem_type *h = NULL, *p = NULL, *b = NULL, *c = NULL, *k = NULL, *alpn = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &p) || !lookup_temp(fc, items[3], &b) ||
        !lookup_temp(fc, items[4], &c) || !lookup_temp(fc, items[5], &k) || !lookup_temp(fc, items[6], &alpn) ||
        h->kind != ANL_SEM_STRING || p->kind != ANL_SEM_INT || p->bits != 32 || p->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 32 || b->is_signed ||
        c->kind != ANL_SEM_STRING || k->kind != ANL_SEM_STRING || alpn->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.listen_alpn requires string, u32, u32, string, string, string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.listen_add_sni") || atom_is(head, "tls.server_ctx_add_sni")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls server add_sni takes handle, hostname, cert, key");
    anl_sem_type *h = NULL, *hn = NULL, *c = NULL, *k = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &hn) ||
        !lookup_temp(fc, items[3], &c) || !lookup_temp(fc, items[4], &k) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        hn->kind != ANL_SEM_STRING || c->kind != ANL_SEM_STRING || k->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls server add_sni requires i64, string, string, string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.listen_set_client_ca") || atom_is(head, "tls.server_ctx_set_client_ca")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls server set_client_ca takes handle, ca_file, require");
    anl_sem_type *h = NULL, *ca = NULL, *rq = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &ca) ||
        !lookup_temp(fc, items[3], &rq) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        ca->kind != ANL_SEM_STRING || rq->kind != ANL_SEM_BOOL)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls server set_client_ca requires i64, string, bool");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.query_string") || atom_is(head, "tls.query_int")) {
    const bool is_str = atom_is(head, "tls.query_string");
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.query_* takes handle, kind, field, fallback");
    anl_sem_type *h = NULL, *k = NULL, *f = NULL, *fb = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &k) || !lookup_temp(fc, items[3], &f) ||
        !lookup_temp(fc, items[4], &fb) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        k->kind != ANL_SEM_INT || k->bits != 32 || k->is_signed ||
        f->kind != ANL_SEM_INT || f->bits != 32 || f->is_signed ||
        (is_str ? fb->kind != ANL_SEM_STRING
                : (fb->kind != ANL_SEM_INT || fb->bits != 64 || !fb->is_signed)))
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.query_* requires i64, u32, u32, fallback");
    *result_type = is_str ? type_basic(fc->checker, ANL_SEM_STRING, 0, false)
                          : type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.x509_parse")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.x509_parse takes data and format");
    anl_sem_type *d = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &d) || !lookup_temp(fc, items[2], &f) ||
        d->kind != ANL_SEM_STRING || f->kind != ANL_SEM_INT || f->bits != 32 || f->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.x509_parse requires string and u32");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.x509_free")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.x509_free takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.x509_free requires i64");
    *produces = false; return true;
  }
  if (atom_is(head, "tls.x509_verify")) {
    if (len != 7) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.x509_verify takes leaf, leaf_fmt, ca, ca_fmt, hostname, unix_time");
    anl_sem_type *lf = NULL, *lfmt = NULL, *ca = NULL, *cfmt = NULL, *host = NULL, *tm = NULL;
    if (!lookup_temp(fc, items[1], &lf) || !lookup_temp(fc, items[2], &lfmt) ||
        !lookup_temp(fc, items[3], &ca) || !lookup_temp(fc, items[4], &cfmt) ||
        !lookup_temp(fc, items[5], &host) || !lookup_temp(fc, items[6], &tm) ||
        lf->kind != ANL_SEM_STRING ||
        lfmt->kind != ANL_SEM_INT || lfmt->bits != 32 || lfmt->is_signed ||
        ca->kind != ANL_SEM_STRING ||
        cfmt->kind != ANL_SEM_INT || cfmt->bits != 32 || cfmt->is_signed ||
        host->kind != ANL_SEM_STRING ||
        tm->kind != ANL_SEM_INT || tm->bits != 64 || !tm->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.x509_verify requires string, u32, string, u32, string, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.last_error")) {
    if (len != 1) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.last_error takes no arguments");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.connect_session")) {
    if (len != 8) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.connect_session takes host, port, timeout, ca_file, verify, alpn, ticket");
    anl_sem_type *h = NULL, *p = NULL, *to = NULL, *ca = NULL, *vf = NULL, *alpn = NULL, *tick = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &p) || !lookup_temp(fc, items[3], &to) ||
        !lookup_temp(fc, items[4], &ca) || !lookup_temp(fc, items[5], &vf) ||
        !lookup_temp(fc, items[6], &alpn) || !lookup_temp(fc, items[7], &tick) ||
        h->kind != ANL_SEM_STRING || p->kind != ANL_SEM_INT || p->bits != 32 || p->is_signed ||
        to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed ||
        ca->kind != ANL_SEM_STRING || vf->kind != ANL_SEM_BOOL ||
        alpn->kind != ANL_SEM_STRING || tick->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.connect_session requires string, u32, i64, string, bool, string, string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.client_new")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.client_new takes host, ca_file, verify, alpn");
    anl_sem_type *h = NULL, *ca = NULL, *vf = NULL, *alpn = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &ca) ||
        !lookup_temp(fc, items[3], &vf) || !lookup_temp(fc, items[4], &alpn) ||
        h->kind != ANL_SEM_STRING || ca->kind != ANL_SEM_STRING ||
        vf->kind != ANL_SEM_BOOL || alpn->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.client_new requires string, string, bool, string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.server_ctx_new")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.server_ctx_new takes cert, key, alpn");
    anl_sem_type *c = NULL, *k = NULL, *alpn = NULL;
    if (!lookup_temp(fc, items[1], &c) || !lookup_temp(fc, items[2], &k) || !lookup_temp(fc, items[3], &alpn) ||
        c->kind != ANL_SEM_STRING || k->kind != ANL_SEM_STRING || alpn->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.server_ctx_new requires string, string, string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.server_ctx_free")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.server_ctx_free takes server context");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.server_ctx_free requires i64");
    *produces = false; return true;
  }
  if (atom_is(head, "tls.server_new")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.server_new takes server context");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.server_new requires i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.handshake_step") || atom_is(head, "tls.read_step") || atom_is(head, "tls.write_step")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls step takes handle and string");
    anl_sem_type *h = NULL, *d = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &d) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed || d->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls step requires i64, string");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.take_out") || atom_is(head, "tls.session_ticket")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls query string takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls query string requires i64");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.handshake_done") || atom_is(head, "tls.deadline_remaining")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls query int takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls query int requires i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.set_deadline")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.set_deadline takes handle and timeout");
    anl_sem_type *h = NULL, *t = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &t) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        t->kind != ANL_SEM_INT || t->bits != 64 || !t->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.set_deadline requires i64, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "tls.session_set")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "tls.session_set takes handle and ticket");
    anl_sem_type *h = NULL, *t = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &t) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed || t->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "tls.session_set requires i64, string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "math.sin") || atom_is(head, "math.cos") || atom_is(head, "math.tan") ||
      atom_is(head, "math.exp") || atom_is(head, "math.log") || atom_is(head, "math.log10")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "math op takes f64");
    anl_sem_type *x = NULL;
    if (!lookup_temp(fc, items[1], &x) || x->kind != ANL_SEM_FLOAT)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "math op requires f64");
    *result_type = type_basic(fc->checker, ANL_SEM_FLOAT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "math.atan2") || atom_is(head, "math.pow")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "math binary op takes two f64");
    anl_sem_type *x = NULL, *y = NULL;
    if (!lookup_temp(fc, items[1], &x) || !lookup_temp(fc, items[2], &y) ||
        x->kind != ANL_SEM_FLOAT || y->kind != ANL_SEM_FLOAT)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "math binary op requires f64");
    *result_type = type_basic(fc->checker, ANL_SEM_FLOAT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "net.tcp_connect") || atom_is(head, "net.tcp_listen")) {
    const bool listen = atom_is(head, "net.tcp_listen");
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net endpoint op takes 3 args");
    anl_sem_type *h = NULL, *p = NULL, *t = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &p) || !lookup_temp(fc, items[3], &t) ||
        h->kind != ANL_SEM_STRING || p->kind != ANL_SEM_INT || p->bits != 32 || p->is_signed ||
        (listen ? (t->kind != ANL_SEM_INT || t->bits != 32 || t->is_signed)
                : (t->kind != ANL_SEM_INT || t->bits != 64)))
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "invalid net endpoint arguments");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "net.tcp_accept") || atom_is(head, "net.send")) {
    if (atom_is(head, "net.tcp_accept")) {
      if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net.tcp_accept takes handle and timeout");
      anl_sem_type *h = NULL, *to = NULL;
      if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &to) ||
          h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed || to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net.tcp_accept requires i64 handle/timeout");
    } else {
      if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net.send takes handle, data, timeout");
      anl_sem_type *h = NULL, *d = NULL, *to = NULL;
      if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &d) || !lookup_temp(fc, items[3], &to) ||
          h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed || d->kind != ANL_SEM_STRING ||
          to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net.send requires handle, string, i64");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "net.local_port") || atom_is(head, "net.close") ||
      atom_is(head, "net.fd") || atom_is(head, "net.wrap_fd")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net handle op takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net op requires i64 handle");
    if (atom_is(head, "net.close")) { *produces = false; return true; }
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "net.recv_or")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net.recv_or takes handle, max_len, timeout, fallback");
    anl_sem_type *h = NULL, *m = NULL, *to = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &m) || !lookup_temp(fc, items[3], &to) || !lookup_temp(fc, items[4], &f) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        m->kind != ANL_SEM_INT || m->bits != 64 || m->is_signed ||
        to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed ||
        f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net.recv_or requires i64, u64, i64, string");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "net.wait_read") || atom_is(head, "net.wait_write")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "net.wait takes handle and timeout");
    anl_sem_type *h = NULL, *to = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &to) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed || to->kind != ANL_SEM_INT || to->bits != 64 || !to->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "net.wait requires i64 handle and timeout");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "file.walk_or")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file.walk_or takes root, max_depth, max_entries, fallback");
    anl_sem_type *r = NULL, *d = NULL, *e = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &r) || !lookup_temp(fc, items[2], &d) || !lookup_temp(fc, items[3], &e) || !lookup_temp(fc, items[4], &f) ||
        r->kind != ANL_SEM_STRING || f->kind != ANL_SEM_STRING ||
        d->kind != ANL_SEM_INT || d->bits != 32 || d->is_signed ||
        e->kind != ANL_SEM_INT || e->bits != 32 || e->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file.walk_or requires string, u32, u32, string");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "file.chmod")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file.chmod takes path and mode");
    anl_sem_type *p = NULL, *m = NULL;
    if (!lookup_temp(fc, items[1], &p) || !lookup_temp(fc, items[2], &m) ||
        p->kind != ANL_SEM_STRING || m->kind != ANL_SEM_INT || m->bits != 32 || m->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file.chmod requires string and u32");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "file.symlink")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file.symlink takes target and link path");
    anl_sem_type *t = NULL, *p = NULL;
    if (!lookup_temp(fc, items[1], &t) || !lookup_temp(fc, items[2], &p) ||
        t->kind != ANL_SEM_STRING || p->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file.symlink requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "file.kind") || atom_is(head, "file.mtime") || atom_is(head, "file.mode")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file metadata op takes path");
    anl_sem_type *p = NULL;
    if (!lookup_temp(fc, items[1], &p) || p->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file metadata op requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "file.list_dir_or") || atom_is(head, "file.realpath_or")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file path query takes path and fallback");
    anl_sem_type *p = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &p) || !lookup_temp(fc, items[2], &f) || p->kind != ANL_SEM_STRING || f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file path query requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "backend.name")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "backend.name takes provider");
    anl_sem_type *p = NULL;
    if (!lookup_temp(fc, items[1], &p) || p->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "backend.name requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "backend.is")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "backend.is takes provider and name");
    anl_sem_type *p = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &p) || !lookup_temp(fc, items[2], &n) || p->kind != ANL_SEM_STRING || n->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "backend.is requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.pbkdf2_sha256_hex_or")) {
    if (len != 6) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto.pbkdf2_sha256_hex_or takes password, salt, iterations, out_len, fallback");
    anl_sem_type *p = NULL, *s = NULL, *it = NULL, *ol = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &p) || !lookup_temp(fc, items[2], &s) || !lookup_temp(fc, items[3], &it) ||
        !lookup_temp(fc, items[4], &ol) || !lookup_temp(fc, items[5], &f) ||
        p->kind != ANL_SEM_STRING || s->kind != ANL_SEM_STRING || f->kind != ANL_SEM_STRING ||
        it->kind != ANL_SEM_INT || it->bits != 32 || it->is_signed ||
        ol->kind != ANL_SEM_INT || ol->bits != 32 || ol->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto.pbkdf2_sha256_hex_or requires strings and u32 values");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.aes_gcm_encrypt_or") || atom_is(head, "crypto.aes_gcm_decrypt_or")) {
    if (len != 6) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto aead op takes key, nonce, data, aad, fallback");
    bool all_str = true;
    for (size_t i = 1; i < 6; ++i) {
      anl_sem_type *t = NULL;
      if (!lookup_temp(fc, items[i], &t) || t->kind != ANL_SEM_STRING) all_str = false;
    }
    if (!all_str) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto aead op requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.sha512_hex_or") || atom_is(head, "crypto.sha384_hex_or")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto digest op takes data and fallback");
    anl_sem_type *d = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &d) || !lookup_temp(fc, items[2], &f) || d->kind != ANL_SEM_STRING || f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto digest op requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.hmac_sha512_hex_or")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto hmac op takes key, message, fallback");
    anl_sem_type *k = NULL, *m = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &k) || !lookup_temp(fc, items[2], &m) || !lookup_temp(fc, items[3], &f) ||
        k->kind != ANL_SEM_STRING || m->kind != ANL_SEM_STRING || f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto hmac op requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.sha256_hex_or")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto.sha256_hex_or takes data and fallback");
    anl_sem_type *d = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &d) || !lookup_temp(fc, items[2], &f) || d->kind != ANL_SEM_STRING || f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto.sha256_hex_or requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.hmac_sha256_hex_or")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto.hmac_sha256_hex_or takes key, message, fallback");
    anl_sem_type *k = NULL, *m = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &k) || !lookup_temp(fc, items[2], &m) || !lookup_temp(fc, items[3], &f) ||
        k->kind != ANL_SEM_STRING || m->kind != ANL_SEM_STRING || f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto.hmac_sha256_hex_or requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.random_bytes_or")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto.random_bytes_or takes len and fallback");
    anl_sem_type *n = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &n) || !lookup_temp(fc, items[2], &f) ||
        n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed || f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto.random_bytes_or requires u64 and string");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.sha1_hex_or")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto.sha1_hex_or takes data and fallback");
    anl_sem_type *d = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &d) || !lookup_temp(fc, items[2], &f) ||
        d->kind != ANL_SEM_STRING || f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto.sha1_hex_or requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.hmac_sha1_hex_or")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto.hmac_sha1_hex_or takes key, message, fallback");
    anl_sem_type *k = NULL, *m = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &k) || !lookup_temp(fc, items[2], &m) ||
        !lookup_temp(fc, items[3], &f) ||
        k->kind != ANL_SEM_STRING || m->kind != ANL_SEM_STRING || f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto.hmac_sha1_hex_or requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.chacha20_poly1305_encrypt_or") ||
      atom_is(head, "crypto.chacha20_poly1305_decrypt_or")) {
    if (len != 6) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto chacha op takes key, nonce, data, aad, fallback");
    bool all_str = true;
    for (size_t i = 1; i < 6; ++i) {
      anl_sem_type *t = NULL;
      if (!lookup_temp(fc, items[i], &t) || t->kind != ANL_SEM_STRING) all_str = false;
    }
    if (!all_str) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto chacha op requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.hkdf_sha256_or") || atom_is(head, "crypto.hkdf_sha512_or")) {
    if (len != 6) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto hkdf op takes ikm, salt, info, out_len, fallback");
    anl_sem_type *ikm = NULL, *salt = NULL, *info = NULL, *olen = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &ikm) || !lookup_temp(fc, items[2], &salt) ||
        !lookup_temp(fc, items[3], &info) || !lookup_temp(fc, items[4], &olen) ||
        !lookup_temp(fc, items[5], &f) ||
        ikm->kind != ANL_SEM_STRING || salt->kind != ANL_SEM_STRING ||
        info->kind != ANL_SEM_STRING || f->kind != ANL_SEM_STRING ||
        olen->kind != ANL_SEM_INT || olen->bits != 32 || olen->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto hkdf op requires strings and u32 out_len");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.ct_equal")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto.ct_equal takes two strings");
    anl_sem_type *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        a->kind != ANL_SEM_STRING || b->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto.ct_equal requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.ed25519_keygen") || atom_is(head, "crypto.x25519_keygen")) {
    if (len != 1) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto keygen takes no arguments");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.ed25519_key_from_seed") || atom_is(head, "crypto.x25519_key_from_secret")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto key import takes 32-byte string");
    anl_sem_type *seed = NULL;
    if (!lookup_temp(fc, items[1], &seed) || seed->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto key import requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.ed25519_public_key_or") || atom_is(head, "crypto.x25519_public_key_or")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto public key takes handle and fallback");
    anl_sem_type *h = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &f) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed || f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto public key requires i64 and string");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.ed25519_sign_or") || atom_is(head, "crypto.x25519_shared_secret_or")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto key op takes handle, string, fallback");
    anl_sem_type *h = NULL, *m = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &m) || !lookup_temp(fc, items[3], &f) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        m->kind != ANL_SEM_STRING || f->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto key op requires i64, string, string");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.ed25519_verify")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto.ed25519_verify takes public key, message, signature");
    for (size_t i = 1; i < 4; ++i) {
      anl_sem_type *t = NULL;
      if (!lookup_temp(fc, items[i], &t) || t->kind != ANL_SEM_STRING)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto.ed25519_verify requires strings");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "crypto.ed25519_free") || atom_is(head, "crypto.x25519_free")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "crypto key free takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "crypto key free requires i64");
    *produces = false; return true;
  }
  if (atom_is(head, "regex.compile")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "regex.compile takes string");
    anl_sem_type *s = NULL;
    if (!lookup_temp(fc, items[1], &s) || s->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "regex.compile requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "regex.match")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "regex.match takes handle and string");
    anl_sem_type *h = NULL, *s = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &s) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed || s->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "regex.match requires i64 and string");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "regex.match_span")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "regex.match_span takes handle, string, part");
    anl_sem_type *h = NULL, *s = NULL, *p = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &s) ||
        !lookup_temp(fc, items[3], &p) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        s->kind != ANL_SEM_STRING ||
        p->kind != ANL_SEM_INT || p->bits != 64 || !p->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "regex.match_span requires i64, string, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "regex.free")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "regex.free takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "regex.free requires i64 handle");
    *produces = false; return true;
  }
  if (atom_is(head, "zlib.compress_or") || atom_is(head, "zlib.decompress_or") || atom_is(head, "zlib.gzip_compress_or") || atom_is(head, "zlib.gzip_decompress_or")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "zlib op takes data, param, fallback");
    anl_sem_type *d = NULL, *p = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &d) || !lookup_temp(fc, items[2], &p) || !lookup_temp(fc, items[3], &f) ||
        d->kind != ANL_SEM_STRING || f->kind != ANL_SEM_STRING || p->kind != ANL_SEM_INT)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "zlib op requires string data, int param, string fallback");
    if (atom_is(head, "zlib.compress_or") || atom_is(head, "zlib.gzip_compress_or")) {
      if (p->bits != 64 || !p->is_signed)
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "zlib.compress_or requires i64 level");
    } else if (p->bits != 64 || p->is_signed) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "zlib.decompress_or requires u64 max_out");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "time.unix_s")) {
    if (len != 1) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "time.unix_s takes no operands");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "time.monotonic_ns")) {
    if (len != 1) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "time.monotonic_ns takes no operands");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "time.sleep_ms")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "time.sleep_ms takes u64");
    anl_sem_type *n = NULL;
    if (!lookup_temp(fc, items[1], &n) || n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "time.sleep_ms requires u64");
    *produces = false; return true;
  }
  if (atom_is(head, "time.local_offset_minutes")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "time.local_offset_minutes takes unix seconds and fallback");
    anl_sem_type *t = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &t) || !lookup_temp(fc, items[2], &f) ||
        t->kind != ANL_SEM_INT || t->bits != 64 || !t->is_signed ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "time.local_offset_minutes requires i64 and i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.epoll_create") || atom_is(head, "os.eventfd_create") ||
      atom_is(head, "os.errno") || atom_is(head, "os.pipe") ||
      atom_is(head, "os.pipe_write")) {
    if (len != 1) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os op takes no operands");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.set_errno")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.set_errno takes value");
    anl_sem_type *v = NULL;
    if (!lookup_temp(fc, items[1], &v) || v->kind != ANL_SEM_INT || v->bits != 64 || !v->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.set_errno requires i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.epoll_add") || atom_is(head, "os.epoll_mod")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.epoll_add/mod takes epfd, fd, events, token");
    anl_sem_type *a = NULL, *b = NULL, *c = NULL, *d = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        !lookup_temp(fc, items[3], &c) || !lookup_temp(fc, items[4], &d) ||
        a->kind != ANL_SEM_INT || a->bits != 64 || !a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 64 || !b->is_signed ||
        c->kind != ANL_SEM_INT || c->bits != 32 || c->is_signed ||
        d->kind != ANL_SEM_INT || d->bits != 64 || d->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.epoll_add/mod requires i64, i64, u32, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.epoll_del")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.epoll_del takes epfd and fd");
    anl_sem_type *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        a->kind != ANL_SEM_INT || a->bits != 64 || !a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 64 || !b->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.epoll_del requires i64, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.epoll_wait")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.epoll_wait takes epfd and timeout_ms");
    anl_sem_type *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        a->kind != ANL_SEM_INT || a->bits != 64 || !a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 64 || !b->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.epoll_wait requires i64, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.epoll_event_token") || atom_is(head, "os.epoll_event_events")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.epoll_event_* takes u64 index");
    anl_sem_type *a = NULL;
    if (!lookup_temp(fc, items[1], &a) || a->kind != ANL_SEM_INT || a->bits != 64 || a->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.epoll_event_* requires u64");
    *result_type = atom_is(head, "os.epoll_event_token")
                       ? type_basic(fc->checker, ANL_SEM_INT, 64, false)
                       : type_basic(fc->checker, ANL_SEM_INT, 32, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.eventfd_signal")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.eventfd_signal takes fd and value");
    anl_sem_type *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        a->kind != ANL_SEM_INT || a->bits != 64 || !a->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 64 || b->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.eventfd_signal requires i64, u64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.eventfd_drain")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.eventfd_drain takes fd");
    anl_sem_type *a = NULL;
    if (!lookup_temp(fc, items[1], &a) || a->kind != ANL_SEM_INT || a->bits != 64 || !a->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.eventfd_drain requires i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.fd_close") || atom_is(head, "os.fd_set_nonblock")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os fd op takes fd");
    anl_sem_type *a = NULL;
    if (!lookup_temp(fc, items[1], &a) || a->kind != ANL_SEM_INT || a->bits != 64 || !a->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os fd op requires i64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.read") || atom_is(head, "os.recv")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os read/recv takes fd and max_len");
    anl_sem_type *f = NULL, *m = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &m) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        m->kind != ANL_SEM_INT || m->bits != 64 || m->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os read/recv requires i64 fd and u64 max_len");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.write") || atom_is(head, "os.send")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os write/send takes fd and data");
    anl_sem_type *f = NULL, *d = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &d) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        d->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os write/send requires i64 fd and string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.read_into") || atom_is(head, "os.write_from") ||
      atom_is(head, "os.recv_into") || atom_is(head, "os.send_from") ||
      atom_is(head, "os.recvfrom_v4_into")) {
    if (len != 5)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "os zero-copy I/O takes fd, handle, off, len");
    anl_sem_type *f = NULL, *h = NULL, *o = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &h) ||
        !lookup_temp(fc, items[3], &o) || !lookup_temp(fc, items[4], &n) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || o->is_signed ||
        n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os zero-copy I/O requires i64 fd, i64 handle, u64 off, u64 len");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.file_open_read") || atom_is(head, "os.file_open_write") ||
      atom_is(head, "os.file_open_append")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os file open takes path");
    anl_sem_type *p = NULL;
    if (!lookup_temp(fc, items[1], &p) || p->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os file open requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.file_open_rw") || atom_is(head, "os.file_open_dir")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os file open rw/dir takes path");
    anl_sem_type *p = NULL;
    if (!lookup_temp(fc, items[1], &p) || p->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os file open rw/dir requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.file_open_exclusive")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.file_open_exclusive takes path and mode");
    anl_sem_type *p = NULL, *m = NULL;
    if (!lookup_temp(fc, items[1], &p) || !lookup_temp(fc, items[2], &m) ||
        p->kind != ANL_SEM_STRING ||
        m->kind != ANL_SEM_INT || m->bits != 32 || m->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.file_open_exclusive requires string and u32");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.pread")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.pread takes fd, offset, max_len");
    anl_sem_type *f = NULL, *o = NULL, *m = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &m) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || !o->is_signed ||
        m->kind != ANL_SEM_INT || m->bits != 64 || m->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.pread requires i64 fd, i64 offset, u64 max_len");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.pwrite")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.pwrite takes fd, offset, data");
    anl_sem_type *f = NULL, *o = NULL, *d = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &d) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || !o->is_signed ||
        d->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.pwrite requires i64 fd, i64 offset, string data");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.ftruncate")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.ftruncate takes fd and length");
    anl_sem_type *f = NULL, *l = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &l) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        l->kind != ANL_SEM_INT || l->bits != 64 || !l->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.ftruncate requires i64 fd and i64 length");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.truncate")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.truncate takes path and length");
    anl_sem_type *p = NULL, *l = NULL;
    if (!lookup_temp(fc, items[1], &p) || !lookup_temp(fc, items[2], &l) ||
        p->kind != ANL_SEM_STRING ||
        l->kind != ANL_SEM_INT || l->bits != 64 || !l->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.truncate requires string path and i64 length");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.fsync") || atom_is(head, "os.fdatasync")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os sync op takes fd");
    anl_sem_type *f = NULL;
    if (!lookup_temp(fc, items[1], &f) || f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os sync op requires i64 fd");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.chmod")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.chmod takes path and mode");
    anl_sem_type *p = NULL, *m = NULL;
    if (!lookup_temp(fc, items[1], &p) || !lookup_temp(fc, items[2], &m) ||
        p->kind != ANL_SEM_STRING ||
        m->kind != ANL_SEM_INT || m->bits != 32 || m->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.chmod requires string and u32");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.fchmod")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.fchmod takes fd and mode");
    anl_sem_type *f = NULL, *m = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &m) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        m->kind != ANL_SEM_INT || m->bits != 32 || m->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.fchmod requires i64 fd and u32 mode");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.chown")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.chown takes path, uid, gid");
    anl_sem_type *p = NULL, *u = NULL, *g = NULL;
    if (!lookup_temp(fc, items[1], &p) || !lookup_temp(fc, items[2], &u) ||
        !lookup_temp(fc, items[3], &g) ||
        p->kind != ANL_SEM_STRING ||
        u->kind != ANL_SEM_INT || u->bits != 64 || !u->is_signed ||
        g->kind != ANL_SEM_INT || g->bits != 64 || !g->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.chown requires string, i64, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.fchown")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.fchown takes fd, uid, gid");
    anl_sem_type *f = NULL, *u = NULL, *g = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &u) ||
        !lookup_temp(fc, items[3], &g) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        u->kind != ANL_SEM_INT || u->bits != 64 || !u->is_signed ||
        g->kind != ANL_SEM_INT || g->bits != 64 || !g->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.fchown requires i64, i64, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.flock")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.flock takes fd and op");
    anl_sem_type *f = NULL, *o = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &o) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 32 || o->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.flock requires i64 fd and u32 op");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.fcntl_lock")) {
    if (len != 7) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.fcntl_lock takes fd, cmd, kind, whence, start, len");
    anl_sem_type *f=NULL,*c=NULL,*k=NULL,*w=NULL,*s=NULL,*l=NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &c) ||
        !lookup_temp(fc, items[3], &k) || !lookup_temp(fc, items[4], &w) ||
        !lookup_temp(fc, items[5], &s) || !lookup_temp(fc, items[6], &l) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        c->kind != ANL_SEM_INT || c->bits != 32 || c->is_signed ||
        k->kind != ANL_SEM_INT || k->bits != 32 || k->is_signed ||
        w->kind != ANL_SEM_INT || w->bits != 32 || w->is_signed ||
        s->kind != ANL_SEM_INT || s->bits != 64 || !s->is_signed ||
        l->kind != ANL_SEM_INT || l->bits != 64 || !l->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.fcntl_lock requires i64, u32, u32, u32, i64, i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.seek")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.seek takes fd, offset, whence");
    anl_sem_type *f = NULL, *o = NULL, *w = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &o) || !lookup_temp(fc, items[3], &w) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || !o->is_signed ||
        w->kind != ANL_SEM_INT || w->bits != 32 || w->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.seek requires i64 fd, i64 offset, u32 whence");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.socket_stream") || atom_is(head, "os.socket_dgram")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os socket op takes domain");
    anl_sem_type *d = NULL;
    if (!lookup_temp(fc, items[1], &d) || d->kind != ANL_SEM_INT || d->bits != 32 || d->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os socket op requires u32 domain");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.bind_v4") || atom_is(head, "os.connect_v4")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os bind/connect_v4 takes fd, ip, port");
    anl_sem_type *f = NULL, *i = NULL, *p = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &i) || !lookup_temp(fc, items[3], &p) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        i->kind != ANL_SEM_STRING ||
        p->kind != ANL_SEM_INT || p->bits != 32 || p->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os bind/connect_v4 requires i64 fd, string ip, u32 port");
    *result_type = atom_is(head, "os.bind_v4")
                       ? type_basic(fc->checker, ANL_SEM_BOOL, 0, false)
                       : type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.sendto_v4")) {
    if (len != 5)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "os.sendto_v4 takes fd, data, ip, port");
    anl_sem_type *f = NULL, *d = NULL, *i = NULL, *p = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &d) ||
        !lookup_temp(fc, items[3], &i) || !lookup_temp(fc, items[4], &p) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        d->kind != ANL_SEM_STRING || i->kind != ANL_SEM_STRING ||
        p->kind != ANL_SEM_INT || p->bits != 32 || p->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.sendto_v4 requires i64 fd, string data, string ip, u32 port");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.recvfrom_v4")) {
    if (len != 3)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "os.recvfrom_v4 takes fd and max_len");
    anl_sem_type *f = NULL, *m = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &m) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        m->kind != ANL_SEM_INT || m->bits != 64 || m->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.recvfrom_v4 requires i64 fd and u64 max_len");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.recvfrom_v4_peer_ip")) {
    if (len != 1)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "os.recvfrom_v4_peer_ip takes no operands");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.recvfrom_v4_peer_port")) {
    if (len != 1)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "os.recvfrom_v4_peer_port takes no operands");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.listen") || atom_is(head, "os.shutdown")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os listen/shutdown takes fd and u32");
    anl_sem_type *f = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &v) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os listen/shutdown requires i64 fd and u32");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.accept") || atom_is(head, "os.local_port") ||
      atom_is(head, "os.socket_error")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os fd op takes fd");
    anl_sem_type *f = NULL;
    if (!lookup_temp(fc, items[1], &f) || f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os fd op requires i64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.dup")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.dup takes fd");
    anl_sem_type *f = NULL;
    if (!lookup_temp(fc, items[1], &f) || f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.dup requires i64 fd");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.dup2")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.dup2 takes oldfd and newfd");
    anl_sem_type *o = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &o) || !lookup_temp(fc, items[2], &n) ||
        o->kind != ANL_SEM_INT || o->bits != 64 || !o->is_signed ||
        n->kind != ANL_SEM_INT || n->bits != 64 || !n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.dup2 requires i64 oldfd and i64 newfd");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.fcntl")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.fcntl takes fd, cmd, arg");
    anl_sem_type *f = NULL, *c = NULL, *a = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &c) ||
        !lookup_temp(fc, items[3], &a) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        c->kind != ANL_SEM_INT || c->bits != 32 || c->is_signed ||
        a->kind != ANL_SEM_INT || a->bits != 64 || !a->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.fcntl requires i64 fd, u32 cmd, i64 arg");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.stat_size") || atom_is(head, "os.stat_mode") ||
      atom_is(head, "os.stat_mtime") || atom_is(head, "os.stat_kind")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.stat_* takes path");
    anl_sem_type *p = NULL;
    if (!lookup_temp(fc, items[1], &p) || p->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.stat_* requires string path");
    *result_type = atom_is(head, "os.stat_kind")
                       ? type_basic(fc->checker, ANL_SEM_INT, 32, false)
                       : type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.fstat_size") || atom_is(head, "os.fstat_mode") ||
      atom_is(head, "os.fstat_mtime") || atom_is(head, "os.fstat_kind")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.fstat_* takes fd");
    anl_sem_type *f = NULL;
    if (!lookup_temp(fc, items[1], &f) || f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.fstat_* requires i64 fd");
    *result_type = atom_is(head, "os.fstat_kind")
                       ? type_basic(fc->checker, ANL_SEM_INT, 32, false)
                       : type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.rename") || atom_is(head, "os.symlink")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os rename/symlink takes two paths");
    anl_sem_type *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        a->kind != ANL_SEM_STRING || b->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os rename/symlink requires two strings");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.unlink") || atom_is(head, "os.rmdir")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os unlink/rmdir takes path");
    anl_sem_type *p = NULL;
    if (!lookup_temp(fc, items[1], &p) || p->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os unlink/rmdir requires string path");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.mkdir")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.mkdir takes path and mode");
    anl_sem_type *p = NULL, *m = NULL;
    if (!lookup_temp(fc, items[1], &p) || !lookup_temp(fc, items[2], &m) ||
        p->kind != ANL_SEM_STRING ||
        m->kind != ANL_SEM_INT || m->bits != 32 || m->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.mkdir requires string path and u32 mode");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_setup")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_setup takes entries and params_addr");
    anl_sem_type *e = NULL, *p = NULL;
    if (!lookup_temp(fc, items[1], &e) || !lookup_temp(fc, items[2], &p) ||
        e->kind != ANL_SEM_INT || e->bits != 32 || e->is_signed ||
        p->kind != ANL_SEM_INT || p->bits != 64 || p->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_setup requires u32 entries and u64 params_addr");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_enter")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_enter takes fd, to_submit, min_complete, flags");
    anl_sem_type *f = NULL, *s = NULL, *m = NULL, *g = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &s) ||
        !lookup_temp(fc, items[3], &m) || !lookup_temp(fc, items[4], &g) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        s->kind != ANL_SEM_INT || s->bits != 32 || s->is_signed ||
        m->kind != ANL_SEM_INT || m->bits != 32 || m->is_signed ||
        g->kind != ANL_SEM_INT || g->bits != 32 || g->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_enter requires i64 fd, u32 to_submit, u32 min_complete, u32 flags");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_register")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_register takes fd, opcode, arg_addr, nr_args");
    anl_sem_type *f = NULL, *o = NULL, *a = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &a) || !lookup_temp(fc, items[4], &n) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 32 || o->is_signed ||
        a->kind != ANL_SEM_INT || a->bits != 64 || a->is_signed ||
        n->kind != ANL_SEM_INT || n->bits != 32 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_register requires i64 fd, u32 opcode, u64 arg_addr, u32 nr_args");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.mmap_shared")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.mmap_shared takes fd, offset, len");
    anl_sem_type *f = NULL, *o = NULL, *l = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &l) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || o->is_signed ||
        l->kind != ANL_SEM_INT || l->bits != 64 || l->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.mmap_shared requires i64 fd, u64 offset, u64 len");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.munmap")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.munmap takes addr and len");
    anl_sem_type *a = NULL, *l = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &l) ||
        a->kind != ANL_SEM_INT || a->bits != 64 || a->is_signed ||
        l->kind != ANL_SEM_INT || l->bits != 64 || l->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.munmap requires u64 addr and u64 len");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_init")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_init takes entries");
    anl_sem_type *e = NULL;
    if (!lookup_temp(fc, items[1], &e) || e->kind != ANL_SEM_INT ||
        e->bits != 32 || e->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_init requires u32 entries");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_prep_nop")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_prep_nop takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT ||
        h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_prep_nop requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_prep_timeout")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_prep_timeout takes handle and timeout_ms");
    anl_sem_type *h = NULL, *t = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &t) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        t->kind != ANL_SEM_INT || t->bits != 64 || t->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_prep_timeout requires i64 handle and u64 timeout_ms");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_prep_read") ||
      atom_is(head, "os.io_uring_prep_write")) {
    const bool is_read = atom_is(head, "os.io_uring_prep_read");
    if (len != 6)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      is_read ? "os.io_uring_prep_read takes handle, fd, buf_addr, len and offset"
                              : "os.io_uring_prep_write takes handle, fd, buf_addr, len and offset");
    anl_sem_type *h = NULL, *f = NULL, *b = NULL, *l = NULL, *o = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &f) ||
        !lookup_temp(fc, items[3], &b) || !lookup_temp(fc, items[4], &l) ||
        !lookup_temp(fc, items[5], &o) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        b->kind != ANL_SEM_INT || b->bits != 64 || b->is_signed ||
        l->kind != ANL_SEM_INT || l->bits != 32 || l->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || o->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      is_read ? "os.io_uring_prep_read requires i64 handle, i64 fd, u64 buf_addr, u32 len, u64 offset"
                              : "os.io_uring_prep_write requires i64 handle, i64 fd, u64 buf_addr, u32 len, u64 offset");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_prep_poll")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_prep_poll takes handle, fd and events");
    anl_sem_type *h = NULL, *f = NULL, *e = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &f) ||
        !lookup_temp(fc, items[3], &e) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        e->kind != ANL_SEM_INT || e->bits != 32 || e->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_prep_poll requires i64 handle, i64 fd, u32 events");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_prep_close")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_prep_close takes handle and fd");
    anl_sem_type *h = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &f) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_prep_close requires i64 handle and i64 fd");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_prep_accept")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_prep_accept takes handle, fd and flags");
    anl_sem_type *h = NULL, *f = NULL, *g = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &f) ||
        !lookup_temp(fc, items[3], &g) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        g->kind != ANL_SEM_INT || g->bits != 32 || g->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_prep_accept requires i64 handle, i64 fd, u32 flags");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_prep_connect")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_prep_connect takes handle, fd, ip and port");
    anl_sem_type *h = NULL, *f = NULL, *i = NULL, *p = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &f) ||
        !lookup_temp(fc, items[3], &i) || !lookup_temp(fc, items[4], &p) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        i->kind != ANL_SEM_STRING ||
        p->kind != ANL_SEM_INT || p->bits != 32 || p->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_prep_connect requires i64 handle, i64 fd, string ip, u32 port");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_submit")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_submit takes handle, min_complete and timeout_ms");
    anl_sem_type *h = NULL, *m = NULL, *t = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &m) ||
        !lookup_temp(fc, items[3], &t) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        m->kind != ANL_SEM_INT || m->bits != 64 || !m->is_signed ||
        t->kind != ANL_SEM_INT || t->bits != 64 || !t->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_submit requires i64 handle, i64 min_complete, i64 timeout_ms");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_peek")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_peek takes handle and max_events");
    anl_sem_type *h = NULL, *m = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &m) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        m->kind != ANL_SEM_INT || m->bits != 32 || m->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_peek requires i64 handle and u32 max_events");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_result")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_result takes handle and index");
    anl_sem_type *h = NULL, *i = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &i) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_result requires i64 handle and u64 index");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_user_data")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_user_data takes handle and index");
    anl_sem_type *h = NULL, *i = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &i) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        i->kind != ANL_SEM_INT || i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_user_data requires i64 handle and u64 index");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.io_uring_destroy")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.io_uring_destroy takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT ||
        h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.io_uring_destroy requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.set_reuseaddr")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.set_reuseaddr takes fd");
    anl_sem_type *f = NULL;
    if (!lookup_temp(fc, items[1], &f) || f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "os.set_reuseaddr requires i64");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.setsockopt")) {
    if (len != 5)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "os.setsockopt takes fd, level, optname, optval");
    anl_sem_type *f = NULL, *l = NULL, *o = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &l) ||
        !lookup_temp(fc, items[3], &o) || !lookup_temp(fc, items[4], &v) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        l->kind != ANL_SEM_INT || l->bits != 32 || l->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 32 || o->is_signed ||
        v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.setsockopt requires i64 fd, u32 level, u32 optname, u32 optval");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.setsockopt_ip_mreq")) {
    if (len != 5)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "os.setsockopt_ip_mreq takes fd, option, group_ip, iface_ip");
    anl_sem_type *f = NULL, *o = NULL, *g = NULL, *i = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &g) || !lookup_temp(fc, items[4], &i) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 32 || o->is_signed ||
        g->kind != ANL_SEM_STRING || i->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.setsockopt_ip_mreq requires i64 fd, u32 option, string group_ip, string iface_ip");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.setsockopt_ip_u8")) {
    if (len != 4)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "os.setsockopt_ip_u8 takes fd, option, value");
    anl_sem_type *f = NULL, *o = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &o) ||
        !lookup_temp(fc, items[3], &v) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 32 || o->is_signed ||
        v->kind != ANL_SEM_INT || v->bits != 32 || v->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.setsockopt_ip_u8 requires i64 fd, u32 option, u32 value");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.getsockopt_ip_u8")) {
    if (len != 3)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "os.getsockopt_ip_u8 takes fd and option");
    anl_sem_type *f = NULL, *o = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &o) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 32 || o->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.getsockopt_ip_u8 requires i64 fd and u32 option");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.sol_socket") || atom_is(head, "os.so_reuseaddr") ||
      atom_is(head, "os.so_reuseport") || atom_is(head, "os.so_keepalive") ||
      atom_is(head, "os.ipproto_ip") || atom_is(head, "os.ip_add_membership") ||
      atom_is(head, "os.ip_drop_membership") ||
      atom_is(head, "os.ip_multicast_ttl") ||
      atom_is(head, "os.ip_multicast_loop")) {
    if (len != 1)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "os socket constant op takes no operands");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 32, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.kqueue_create")) {
    if (len != 1) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.kqueue_create takes no operands");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.kqueue_close")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.kqueue_close takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT ||
        h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.kqueue_close requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.kqueue_add")) {
    if (len != 8) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.kqueue_add takes handle, fd, filter, flags, fflags, data and token");
    anl_sem_type *h = NULL, *fd = NULL, *fl = NULL, *fg = NULL,
                 *ff = NULL, *d = NULL, *tk = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &fd) ||
        !lookup_temp(fc, items[3], &fl) || !lookup_temp(fc, items[4], &fg) ||
        !lookup_temp(fc, items[5], &ff) || !lookup_temp(fc, items[6], &d) ||
        !lookup_temp(fc, items[7], &tk) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        fd->kind != ANL_SEM_INT || fd->bits != 64 || !fd->is_signed ||
        fl->kind != ANL_SEM_INT || fl->bits != 32 || !fl->is_signed ||
        fg->kind != ANL_SEM_INT || fg->bits != 32 || fg->is_signed ||
        ff->kind != ANL_SEM_INT || ff->bits != 32 || ff->is_signed ||
        d->kind != ANL_SEM_INT || d->bits != 64 || !d->is_signed ||
        tk->kind != ANL_SEM_INT || tk->bits != 64 || tk->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.kqueue_add requires i64 handle, i64 fd, i32 filter, u32 flags, u32 fflags, i64 data, u64 token");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.kqueue_remove")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.kqueue_remove takes handle, fd and filter");
    anl_sem_type *h = NULL, *fd = NULL, *fl = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &fd) ||
        !lookup_temp(fc, items[3], &fl) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        fd->kind != ANL_SEM_INT || fd->bits != 64 || !fd->is_signed ||
        fl->kind != ANL_SEM_INT || fl->bits != 32 || !fl->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.kqueue_remove requires i64 handle, i64 fd, i32 filter");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.kqueue_wait")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.kqueue_wait takes handle, cap and timeout_ms");
    anl_sem_type *h = NULL, *c = NULL, *t = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &c) ||
        !lookup_temp(fc, items[3], &t) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        c->kind != ANL_SEM_INT || c->bits != 32 || c->is_signed ||
        t->kind != ANL_SEM_INT || t->bits != 64 || !t->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.kqueue_wait requires i64 handle, u32 cap, i64 timeout_ms");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.kqueue_event_token") ||
      atom_is(head, "os.kqueue_event_filter") ||
      atom_is(head, "os.kqueue_event_flags") ||
      atom_is(head, "os.kqueue_event_data")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.kqueue_event_* takes u64 index");
    anl_sem_type *i = NULL;
    if (!lookup_temp(fc, items[1], &i) || i->kind != ANL_SEM_INT ||
        i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.kqueue_event_* requires u64 index");
    if (atom_is(head, "os.kqueue_event_token"))
      *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    else if (atom_is(head, "os.kqueue_event_filter"))
      *result_type = type_basic(fc->checker, ANL_SEM_INT, 32, true);
    else if (atom_is(head, "os.kqueue_event_flags"))
      *result_type = type_basic(fc->checker, ANL_SEM_INT, 32, false);
    else
      *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.kqueue_timer_set")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.kqueue_timer_set takes handle, token, timeout_ms and interval_ms");
    anl_sem_type *h = NULL, *tk = NULL, *t = NULL, *iv = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &tk) ||
        !lookup_temp(fc, items[3], &t) || !lookup_temp(fc, items[4], &iv) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        tk->kind != ANL_SEM_INT || tk->bits != 64 || tk->is_signed ||
        t->kind != ANL_SEM_INT || t->bits != 64 || !t->is_signed ||
        iv->kind != ANL_SEM_INT || iv->bits != 64 || !iv->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.kqueue_timer_set requires i64 handle, u64 token, i64 timeout_ms, i64 interval_ms");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.kqueue_user_trigger")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.kqueue_user_trigger takes handle and token");
    anl_sem_type *h = NULL, *tk = NULL;
    if (!lookup_temp(fc, items[1], &h) || !lookup_temp(fc, items[2], &tk) ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        tk->kind != ANL_SEM_INT || tk->bits != 64 || tk->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.kqueue_user_trigger requires i64 handle and u64 token");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.iocp_create")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.iocp_create takes concurrency");
    anl_sem_type *c = NULL;
    if (!lookup_temp(fc, items[1], &c) || c->kind != ANL_SEM_INT ||
        c->bits != 32 || c->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.iocp_create requires u32 concurrency");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.iocp_associate")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.iocp_associate takes iocp, handle and key");
    anl_sem_type *iocp = NULL, *h = NULL, *k = NULL;
    if (!lookup_temp(fc, items[1], &iocp) || !lookup_temp(fc, items[2], &h) ||
        !lookup_temp(fc, items[3], &k) ||
        iocp->kind != ANL_SEM_INT || iocp->bits != 64 || !iocp->is_signed ||
        h->kind != ANL_SEM_INT || h->bits != 64 || !h->is_signed ||
        k->kind != ANL_SEM_INT || k->bits != 64 || k->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.iocp_associate requires i64 iocp, i64 handle, u64 key");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.iocp_post")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.iocp_post takes iocp, key and bytes");
    anl_sem_type *iocp = NULL, *key = NULL, *bytes = NULL;
    if (!lookup_temp(fc, items[1], &iocp) || !lookup_temp(fc, items[2], &key) ||
        !lookup_temp(fc, items[3], &bytes) ||
        iocp->kind != ANL_SEM_INT || iocp->bits != 64 || !iocp->is_signed ||
        key->kind != ANL_SEM_INT || key->bits != 64 || key->is_signed ||
        bytes->kind != ANL_SEM_INT || bytes->bits != 64 || bytes->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.iocp_post requires i64 iocp, u64 key, u64 bytes");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.iocp_cancel")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.iocp_cancel takes handle");
    anl_sem_type *h = NULL;
    if (!lookup_temp(fc, items[1], &h) || h->kind != ANL_SEM_INT ||
        h->bits != 64 || !h->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.iocp_cancel requires i64 handle");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.iocp_wait")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.iocp_wait takes iocp and timeout_ms");
    anl_sem_type *iocp = NULL, *t = NULL;
    if (!lookup_temp(fc, items[1], &iocp) || !lookup_temp(fc, items[2], &t) ||
        iocp->kind != ANL_SEM_INT || iocp->bits != 64 || !iocp->is_signed ||
        t->kind != ANL_SEM_INT || t->bits != 64 || !t->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.iocp_wait requires i64 iocp and i64 timeout_ms");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.iocp_event_key") ||
      atom_is(head, "os.iocp_event_bytes") ||
      atom_is(head, "os.iocp_event_status") ||
      atom_is(head, "os.iocp_event_token")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.iocp_event_* takes u64 index");
    anl_sem_type *i = NULL;
    if (!lookup_temp(fc, items[1], &i) || i->kind != ANL_SEM_INT ||
        i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.iocp_event_* requires u64 index");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.iocp_close")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.iocp_close takes iocp");
    anl_sem_type *iocp = NULL;
    if (!lookup_temp(fc, items[1], &iocp) || iocp->kind != ANL_SEM_INT ||
        iocp->bits != 64 || !iocp->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.iocp_close requires i64 iocp");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.iocp_overlapped_recv")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.iocp_overlapped_recv takes iocp, fd and max_len");
    anl_sem_type *iocp = NULL, *f = NULL, *m = NULL;
    if (!lookup_temp(fc, items[1], &iocp) || !lookup_temp(fc, items[2], &f) ||
        !lookup_temp(fc, items[3], &m) ||
        iocp->kind != ANL_SEM_INT || iocp->bits != 64 || !iocp->is_signed ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        m->kind != ANL_SEM_INT || m->bits != 64 || m->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.iocp_overlapped_recv requires i64 iocp, i64 fd, u64 max_len");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.iocp_overlapped_send")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.iocp_overlapped_send takes iocp, fd and data");
    anl_sem_type *iocp = NULL, *f = NULL, *d = NULL;
    if (!lookup_temp(fc, items[1], &iocp) || !lookup_temp(fc, items[2], &f) ||
        !lookup_temp(fc, items[3], &d) ||
        iocp->kind != ANL_SEM_INT || iocp->bits != 64 || !iocp->is_signed ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        d->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.iocp_overlapped_send requires i64 iocp, i64 fd, string data");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.iocp_overlapped_accept")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.iocp_overlapped_accept takes iocp and listen_fd");
    anl_sem_type *iocp = NULL, *f = NULL;
    if (!lookup_temp(fc, items[1], &iocp) || !lookup_temp(fc, items[2], &f) ||
        iocp->kind != ANL_SEM_INT || iocp->bits != 64 || !iocp->is_signed ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.iocp_overlapped_accept requires i64 iocp and i64 listen_fd");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.iocp_overlapped_connect")) {
    if (len != 5) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.iocp_overlapped_connect takes iocp, fd, ip and port");
    anl_sem_type *iocp = NULL, *f = NULL, *ip = NULL, *p = NULL;
    if (!lookup_temp(fc, items[1], &iocp) || !lookup_temp(fc, items[2], &f) ||
        !lookup_temp(fc, items[3], &ip) || !lookup_temp(fc, items[4], &p) ||
        iocp->kind != ANL_SEM_INT || iocp->bits != 64 || !iocp->is_signed ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        ip->kind != ANL_SEM_STRING ||
        p->kind != ANL_SEM_INT || p->bits != 32 || p->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.iocp_overlapped_connect requires i64 iocp, i64 fd, string ip, u32 port");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "os.iocp_event_fd")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.iocp_event_fd takes u64 index");
    anl_sem_type *i = NULL;
    if (!lookup_temp(fc, items[1], &i) || i->kind != ANL_SEM_INT ||
        i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.iocp_event_fd requires u64 index");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "os.iocp_recv_data")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "os.iocp_recv_data takes u64 index");
    anl_sem_type *i = NULL;
    if (!lookup_temp(fc, items[1], &i) || i->kind != ANL_SEM_INT ||
        i->bits != 64 || i->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "os.iocp_recv_data requires u64 index");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "args.count")) {
    if (len != 1) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "args.count takes no operands");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "args.get")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "args.get takes a u64 index");
    anl_sem_type *n = NULL;
    if (!lookup_temp(fc, items[1], &n) || n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "args.get requires u64");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "env.get")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "env.get takes a name");
    anl_sem_type *n = NULL;
    if (!lookup_temp(fc, items[1], &n) || n->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "env.get requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "env.has")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "env.has takes a name");
    anl_sem_type *n = NULL;
    if (!lookup_temp(fc, items[1], &n) || n->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "env.has requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "env.unset")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "env.unset takes a name");
    anl_sem_type *n = NULL;
    if (!lookup_temp(fc, items[1], &n) || n->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "env.unset requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "env.set")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "env.set takes name and value");
    anl_sem_type *n = NULL, *v = NULL;
    if (!lookup_temp(fc, items[1], &n) || !lookup_temp(fc, items[2], &v) ||
        n->kind != ANL_SEM_STRING || v->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "env.set requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "env.count")) {
    if (len != 1) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "env.count takes no operands");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, false);
    *produces = true; return true;
  }
  if (atom_is(head, "env.entry_at")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "env.entry_at takes u64 index");
    anl_sem_type *n = NULL;
    if (!lookup_temp(fc, items[1], &n) || n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "env.entry_at requires u64");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "file.open")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file.open takes path and mode");
    anl_sem_type *p = NULL, *m = NULL;
    if (!lookup_temp(fc, items[1], &p) || !lookup_temp(fc, items[2], &m) ||
        p->kind != ANL_SEM_STRING || m->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file.open requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "file.read")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file.read takes fd and count");
    anl_sem_type *f = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &n) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file.read requires i64 fd and u64 count");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "file.write")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file.write takes fd and data");
    anl_sem_type *f = NULL, *d = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &d) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        d->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file.write requires i64 fd and string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "file.flush") || atom_is(head, "file.close")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file flush/close takes fd");
    anl_sem_type *f = NULL;
    if (!lookup_temp(fc, items[1], &f) || f->kind != ANL_SEM_INT ||
        f->bits != 64 || !f->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file flush/close requires i64 fd");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "file.seek")) {
    if (len != 4) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file.seek takes fd, offset, whence");
    anl_sem_type *f = NULL, *o = NULL, *w = NULL;
    if (!lookup_temp(fc, items[1], &f) || !lookup_temp(fc, items[2], &o) || !lookup_temp(fc, items[3], &w) ||
        f->kind != ANL_SEM_INT || f->bits != 64 || !f->is_signed ||
        o->kind != ANL_SEM_INT || o->bits != 64 || !o->is_signed ||
        w->kind != ANL_SEM_INT || w->bits != 32 || w->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file.seek requires i64 fd, i64 offset, u32 whence");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "file.read_all")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file.read_all takes path");
    anl_sem_type *p = NULL;
    if (!lookup_temp(fc, items[1], &p) || p->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file.read_all requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "file.write_all") || atom_is(head, "file.append_all")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file write_all takes path and data");
    anl_sem_type *p = NULL, *d = NULL;
    if (!lookup_temp(fc, items[1], &p) || !lookup_temp(fc, items[2], &d) ||
        p->kind != ANL_SEM_STRING || d->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file write_all requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "file.last_error")) {
    if (len != 1) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file.last_error takes no operands");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "file.mkdir") || atom_is(head, "file.rmdir")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file mkdir/rmdir takes path");
    anl_sem_type *p = NULL;
    if (!lookup_temp(fc, items[1], &p) || p->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file mkdir/rmdir requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "file.remove")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file.remove takes path");
    anl_sem_type *p = NULL;
    if (!lookup_temp(fc, items[1], &p) || p->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file.remove requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "file.rename")) {
    if (len != 3) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file.rename takes old and new path");
    anl_sem_type *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        a->kind != ANL_SEM_STRING || b->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file.rename requires strings");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "file.size")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file.size takes path");
    anl_sem_type *p = NULL;
    if (!lookup_temp(fc, items[1], &p) || p->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file.size requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 64, true);
    *produces = true; return true;
  }
  if (atom_is(head, "file.exists")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "file.exists takes path");
    anl_sem_type *p = NULL;
    if (!lookup_temp(fc, items[1], &p) || p->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "file.exists requires string");
    *result_type = type_basic(fc->checker, ANL_SEM_BOOL, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "stdin.read")) {
    if (len != 2) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "stdin.read takes count");
    anl_sem_type *n = NULL;
    if (!lookup_temp(fc, items[1], &n) || n->kind != ANL_SEM_INT || n->bits != 64 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE", "stdin.read requires u64");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "stdin.read_line") || atom_is(head, "stdin.read_all")) {
    if (len != 1) return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE", "stdin read takes no operands");
    *result_type = type_basic(fc->checker, ANL_SEM_STRING, 0, false);
    *produces = true; return true;
  }
  if (atom_is(head, "simd.splat_u8") || atom_is(head, "simd.splat_u8_32")) {
    const bool wide = atom_is(head, "simd.splat_u8_32");
    if (len != 2)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      wide ? "simd.splat_u8_32 takes one u32 value"
                           : "simd.splat_u8 takes one u32 value");
    anl_sem_type *x = NULL;
    if (!lookup_temp(fc, items[1], &x) || x->kind != ANL_SEM_INT ||
        x->bits != 32 || x->is_signed)
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      wide ? "simd.splat_u8_32 requires u32"
                           : "simd.splat_u8 requires u32");
    *result_type = type_basic(fc->checker, ANL_SEM_VECTOR, wide ? 256 : 128, false);
    *produces = true;
    return *result_type != NULL;
  }
  if (atom_is(head, "simd.load_str16") || atom_is(head, "simd.load_str32") ||
      atom_is(head, "simd.load_str16_unchecked") || atom_is(head, "simd.load_str32_unchecked")) {
    const bool unchecked = atom_is(head, "simd.load_str16_unchecked") ||
                           atom_is(head, "simd.load_str32_unchecked");
    const bool wide = atom_is(head, "simd.load_str32") ||
                      atom_is(head, "simd.load_str32_unchecked");
    if (len != 3)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      unchecked
                          ? (wide ? "simd.load_str32_unchecked takes string and u64 offset"
                                  : "simd.load_str16_unchecked takes string and u64 offset")
                          : (wide ? "simd.load_str32 takes string and u64 offset"
                                  : "simd.load_str16 takes string and u64 offset"));
    anl_sem_type *s = NULL, *off = NULL;
    if (!lookup_temp(fc, items[1], &s) || s->kind != ANL_SEM_STRING ||
        !lookup_temp(fc, items[2], &off) || off->kind != ANL_SEM_INT ||
        off->bits != 64 || off->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      unchecked
                          ? (wide ? "simd.load_str32_unchecked requires string and u64"
                                  : "simd.load_str16_unchecked requires string and u64")
                          : (wide ? "simd.load_str32 requires string and u64"
                                  : "simd.load_str16 requires string and u64"));
    *result_type = type_basic(fc->checker, ANL_SEM_VECTOR, wide ? 256 : 128, false);
    *produces = true;
    return *result_type != NULL;
  }
  if (atom_is(head, "simd.shr_u8") || atom_is(head, "simd.shl_u8")) {
    const bool is_shl = atom_is(head, "simd.shl_u8");
    if (len != 3)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      is_shl ? "simd.shl_u8 takes vector and u32 shift"
                             : "simd.shr_u8 takes vector and u32 shift");
    anl_sem_type *v = NULL, *n = NULL;
    if (!lookup_temp(fc, items[1], &v) || v->kind != ANL_SEM_VECTOR ||
        (v->bits != 128 && v->bits != 256) ||
        !lookup_temp(fc, items[2], &n) || n->kind != ANL_SEM_INT ||
        n->bits != 32 || n->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      is_shl ? "simd.shl_u8 requires u8x16/u8x32 and u32"
                             : "simd.shr_u8 requires u8x16/u8x32 and u32");
    *result_type = type_basic(fc->checker, ANL_SEM_VECTOR, v->bits, false);
    *produces = true;
    return *result_type != NULL;
  }
  if (atom_is(head, "simd.sub_u8") || atom_is(head, "simd.add_u8")) {
    const bool is_add = atom_is(head, "simd.add_u8");
    if (len != 3)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      is_add ? "simd.add_u8 takes vector and u32"
                             : "simd.sub_u8 takes vector and u32");
    anl_sem_type *v = NULL, *k = NULL;
    if (!lookup_temp(fc, items[1], &v) || v->kind != ANL_SEM_VECTOR ||
        (v->bits != 128 && v->bits != 256) ||
        !lookup_temp(fc, items[2], &k) || k->kind != ANL_SEM_INT ||
        k->bits != 32 || k->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      is_add ? "simd.add_u8 requires u8x16/u8x32 and u32"
                             : "simd.sub_u8 requires u8x16/u8x32 and u32");
    *result_type = type_basic(fc->checker, ANL_SEM_VECTOR, v->bits, false);
    *produces = true;
    return *result_type != NULL;
  }
  if (atom_is(head, "simd.eq") || atom_is(head, "simd.lt") ||
      atom_is(head, "simd.gt") || atom_is(head, "simd.and") ||
      atom_is(head, "simd.or") || atom_is(head, "simd.xor") ||
      atom_is(head, "simd.shuffle_u8")) {
    if (len != 3)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      atom_is(head, "simd.shuffle_u8")
                          ? "simd.shuffle_u8 takes two same-width vectors"
                          : "simd binary op takes two u8x16/u8x32 operands");
    anl_sem_type *a = NULL, *b = NULL;
    if (!lookup_temp(fc, items[1], &a) || !lookup_temp(fc, items[2], &b) ||
        a->kind != ANL_SEM_VECTOR || b->kind != ANL_SEM_VECTOR ||
        (a->bits != 128 && a->bits != 256) || a->bits != b->bits)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      atom_is(head, "simd.shuffle_u8")
                          ? "simd.shuffle_u8 requires matching u8x16 or u8x32 vectors"
                          : "simd binary op requires matching u8x16 or u8x32 operands");
    *result_type = type_basic(fc->checker, ANL_SEM_VECTOR, a->bits, false);
    *produces = true;
    return *result_type != NULL;
  }
  if (atom_is(head, "simd.not") || atom_is(head, "simd.movemask")) {
    const bool is_not = atom_is(head, "simd.not");
    if (len != 2)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      is_not ? "simd.not takes one u8x16/u8x32 operand"
                             : "simd.movemask takes one u8x16/u8x32 operand");
    anl_sem_type *v = NULL;
    if (!lookup_temp(fc, items[1], &v) || v->kind != ANL_SEM_VECTOR ||
        (v->bits != 128 && v->bits != 256))
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      is_not ? "simd.not requires u8x16 or u8x32"
                             : "simd.movemask requires u8x16 or u8x32");
    *result_type = is_not ? type_basic(fc->checker, ANL_SEM_VECTOR, v->bits, false)
                          : type_basic(fc->checker, ANL_SEM_INT, 32, false);
    *produces = true;
    return *result_type != NULL;
  }
  if (atom_is(head, "simd.extract")) {
    if (len != 3)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "simd.extract takes u8x16/u8x32 and u64 index");
    anl_sem_type *v = NULL, *idx = NULL;
    if (!lookup_temp(fc, items[1], &v) || v->kind != ANL_SEM_VECTOR ||
        (v->bits != 128 && v->bits != 256) || !lookup_temp(fc, items[2], &idx) ||
        idx->kind != ANL_SEM_INT || idx->bits != 64 || idx->is_signed)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "simd.extract requires u8x16/u8x32 and u64");
    *result_type = type_basic(fc->checker, ANL_SEM_INT, 32, false);
    *produces = true;
    return *result_type != NULL;
  }
  if (atom_is(head, "print") || atom_is(head, "eprint")) {
    if (len != 2)
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "print takes one operand");
    if (items[1]->kind == ANL_SEXPR_STRING) return true;
    anl_sem_type *pt = NULL;
    if (!lookup_temp(fc, items[1], &pt))
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "print operand must be a string or temporary scalar");
    if (pt->kind == ANL_SEM_FN) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "print does not support function values");
    }
    if (pt->kind != ANL_SEM_BOOL && pt->kind != ANL_SEM_INT &&
        pt->kind != ANL_SEM_FLOAT && pt->kind != ANL_SEM_STRING)
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "print only supports string, bool, int, or float");
    return true;
  }
  if (atom_is(head, "check.cond")) {
    if (len != 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "check.cond takes one bool");
    }
    anl_sem_type *cond = NULL;
    if (!lookup_temp(fc, items[1], &cond)) {
      return false;
    }
    if (!type_is_bool(cond)) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "check.cond requires bool");
    }
    return true;
  }

  if (atom_is(head, "ptr.addr") || atom_is(head, "ptr.load") ||
      atom_is(head, "ptr.store") || atom_is(head, "ptr.offset") ||
      atom_is(head, "ptr.to_u64") || atom_is(head, "ptr.from_u64") ||
      atom_is(head, "ptr.null") || atom_is(head, "ptr.is_null") ||
      atom_is(head, "ptr.eq")) {
    return check_ptr_op(fc, form, result_type, produces);
  }

  if (atom_is(head, "call.extern")) {
    return check_extern_call(fc, form, allow_unsafe, result_type, produces);
  }
  if (atom_is(head, "call.fnptr")) {
    return check_fnptr_call(fc, form, allow_unsafe, result_type, produces);
  }
  if (atom_is(head, "lib.open") || atom_is(head, "lib.symbol") ||
      atom_is(head, "lib.close")) {
    return check_lib_op(fc, form, allow_unsafe, result_type, produces);
  }
  if (atom_is(head, "extern.global.get") ||
      atom_is(head, "extern.global.set")) {
    return check_global_access(fc, form, allow_unsafe, result_type, produces);
  }
  if (atom_is(head, "ffi.make") || atom_is(head, "ffi.get")) {
    return check_aggregate_ffi_op(fc, form, result_type, produces);
  }
  if (atom_is(head, "export.fnptr")) {
    return check_export_fnptr(fc, form, allow_unsafe, result_type, produces);
  }
  if (atom_is(head, "slice.from.shared") || atom_is(head, "slice.from.mut") ||
      atom_is(head, "slice.len")) {
    return check_slice_op(fc, form, result_type, produces);
  }

  if (is_atom(head) && head->as.atom.len >= 5 &&
      memcmp(head->as.atom.data, "sync.", 5) == 0) {
    return chk_fail(fc->checker, head, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown sync builtin");
  }
  if (is_atom(head) && head->as.atom.len >= 7 &&
      memcmp(head->as.atom.data, "thread.", 7) == 0) {
    return chk_fail(fc->checker, head, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown thread builtin");
  }
  return chk_fail(fc->checker, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                  "unknown instruction");
}

static bool check_numeric_op(anl_fn_ctx *fc, const anl_sexpr *form,
                             anl_sem_type **result_type, bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len != 6 || !is_atom(items[1]) || !is_atom(items[2])) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "numeric operation has the wrong shape");
  }
  const bool is_arith = atom_is(items[0], "arith");
  const anl_sexpr *mode = items[1];
  const anl_sexpr *op = items[2];
  bool mode_ok = atom_is(mode, "wrap") || atom_is(mode, "checked") ||
                 atom_is(mode, "proven") ||
                 (is_arith && atom_is(mode, "sat"));
  if (!mode_ok) {
    return chk_fail(fc->checker, mode, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "invalid arithmetic mode");
  }
  if (is_arith) {
    if (!atom_is(op, "add") && !atom_is(op, "sub") &&
        !atom_is(op, "mul") && !atom_is(op, "div") &&
        !atom_is(op, "rem")) {
      return chk_fail(fc->checker, op, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "invalid arithmetic operation");
    }
    if ((atom_is(op, "div") || atom_is(op, "rem")) &&
        !atom_is(mode, "checked") && !atom_is(mode, "proven")) {
      return chk_fail(fc->checker, mode, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "division only supports checked and proven modes");
    }
  } else if (!atom_is(op, "shl") && !atom_is(op, "shr")) {
    return chk_fail(fc->checker, op, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "invalid shift operation");
  }

  anl_sem_type *type = NULL;
  if (!resolve_inline_type(fc, items[3], &type)) {
    return false;
  }
  if (!type_is_integer(type)) {
    return chk_fail(fc->checker, items[3], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "numeric operation requires an integer type");
  }
  anl_sem_type *a = NULL;
  anl_sem_type *b = NULL;
  if (!lookup_temp(fc, items[4], &a) ||
      !lookup_temp(fc, items[5], &b) ||
      !expect_type(fc, items[4], a, type) ||
      !expect_type(fc, items[5], b, type)) {
    return false;
  }
  if (atom_is(mode, "checked")) {
    *result_type = type_wrapped(fc->checker, ANL_SEM_RESULT, type);
  } else {
    *result_type = type;
  }
  *produces = *result_type != NULL;
  return *result_type != NULL;
}

static bool check_owned_op(anl_fn_ctx *fc, const anl_sexpr *form,
                           anl_sem_type **result_type, bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  if (form->as.list.len != 2) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "this operation takes one temporary");
  }
  anl_sem_type *input = NULL;
  if (!lookup_temp(fc, items[1], &input)) {
    return false;
  }
  const anl_sexpr *head = items[0];
  if (atom_is(head, "own.new")) {
    *result_type = type_wrapped(fc->checker, ANL_SEM_OWN, input);
    *produces = *result_type != NULL;
    return *result_type != NULL;
  }
  if (atom_is(head, "shared.new")) {
    *result_type = type_wrapped(fc->checker, ANL_SEM_SHARED, input);
    *produces = *result_type != NULL;
    return *result_type != NULL;
  }
  const bool want_own = atom_is(head, "own.take") || atom_is(head, "own.drop");
  const anl_sem_kind expected = want_own ? ANL_SEM_OWN : ANL_SEM_SHARED;
  if (input->kind != expected) {
    return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "handle kind does not match operation");
  }
  if (atom_is(head, "own.take")) {
    *result_type = input->inner;
    *produces = true;
    return true;
  }
  if (atom_is(head, "shared.clone")) {
    *result_type = input;
    *produces = true;
    return true;
  }
  *produces = false;
  return true;
}

static bool check_borrow_op(anl_fn_ctx *fc, const anl_sexpr *form,
                            anl_sem_type **result_type, bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  if (form->as.list.len != 4) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "borrow operation must be (OP !LOAN REGION OPERAND)");
  }
  const anl_sexpr *head = items[0];
  if (!declare_loan(fc, items[1]) || !check_region_atom(fc, items[2])) {
    return false;
  }

  if (atom_is(head, "shared.borrow")) {
    anl_sem_type *handle = NULL;
    if (!lookup_temp(fc, items[3], &handle)) {
      return false;
    }
    if (handle->kind != ANL_SEM_SHARED) {
      return chk_fail(fc->checker, items[3], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "shared.borrow requires a shared handle");
    }
    *result_type =
        type_region_ref(fc->checker, ANL_SEM_REF, items[2], handle->inner);
    *produces = *result_type != NULL;
    return *result_type != NULL;
  }

  if (atom_is(head, "borrow.shared") || atom_is(head, "borrow.mut")) {
    anl_sem_type *place_type = NULL;
    if (!resolve_place(fc, items[3], &place_type)) {
      return false;
    }
    const bool is_mut = atom_is(head, "borrow.mut");
    if (is_mut && !check_place_writable(fc, items[3], items[3], false)) {
      return false;
    }
    const anl_sexpr *life_region = NULL;
    const anl_place_life_kind life =
        place_lifetime_region(fc, items[3], &life_region);
    if (life == ANL_PLACE_LIFE_FRAME) {
      anl_sexpr frame_atom = atom_view("frame");
      if (!region_outlives_in_caller(fc, &frame_atom, items[2])) {
        return chk_fail(fc->checker, items[2],
                        ANL_DIAG_E_LOAN_OUTLIVES_REGION, "V7",
                        "borrow region outlives the borrowed place");
      }
    } else if (life == ANL_PLACE_LIFE_REGION && life_region != NULL) {
      if (!region_outlives_in_caller(fc, life_region, items[2])) {
        return chk_fail(fc->checker, items[2],
                        ANL_DIAG_E_LOAN_OUTLIVES_REGION, "V7",
                        "borrow region outlives the borrowed place");
      }
    }
    const anl_sem_kind kind =
        is_mut ? ANL_SEM_REF_MUT : ANL_SEM_REF;
    *result_type =
        type_region_ref(fc->checker, kind, items[2], place_type);
    *produces = *result_type != NULL;
    return *result_type != NULL;
  }

  anl_sem_type *source = NULL;
  if (!lookup_temp(fc, items[3], &source)) {
    return false;
  }
  const bool is_mut = atom_is(head, "reborrow.mut");
  if ((is_mut && source->kind != ANL_SEM_REF_MUT) ||
      (!is_mut && source->kind != ANL_SEM_REF &&
       source->kind != ANL_SEM_REF_MUT)) {
    return chk_fail(fc->checker, items[3], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "reborrow source has the wrong reference kind");
  }
  if (source->region == NULL ||
      !region_outlives_in_caller(fc, source->region, items[2])) {
    return chk_fail(fc->checker, items[2], ANL_DIAG_E_REGION_RELATION, "V7",
                    "reborrow region is not shorter than the source region");
  }
  *result_type = type_region_ref(fc->checker,
                                 is_mut ? ANL_SEM_REF_MUT : ANL_SEM_REF,
                                 items[2], source->inner);
  *produces = *result_type != NULL;
  return *result_type != NULL;
}

static bool check_region_index(anl_fn_ctx *fc, const anl_sexpr *form,
                               anl_sem_type **result_type, bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];

  if (atom_is(head, "region.open")) {
    if (len != 2 || !is_ident_atom(items[1])) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "region.open takes one region name");
    }
    if (!region_name_known(&fc->scope, items[1]) ||
        atom_is(items[1], "frame") || atom_is(items[1], "static")) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown or reserved dynamic region");
    }
    *result_type = type_basic(fc->checker, ANL_SEM_REGION_TOKEN, 0, false);
    *produces = *result_type != NULL;
    return *result_type != NULL;
  }

  if (atom_is(head, "region.alloc")) {
    if (len != 3 || !is_ident_atom(items[1])) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "region.alloc must be (region.alloc REGION %TEMP)");
    }
    if (!check_region_atom(fc, items[1])) {
      return false;
    }
    anl_sem_type *value = NULL;
    if (!lookup_temp(fc, items[2], &value)) {
      return false;
    }
    *result_type = type_region_ref(fc->checker, ANL_SEM_REF_MUT, items[1],
                                   value);
    *produces = *result_type != NULL;
    return *result_type != NULL;
  }

  if (atom_is(head, "region.close")) {
    if (len != 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "region.close takes one region token");
    }
    anl_sem_type *token = NULL;
    if (!lookup_temp(fc, items[1], &token)) {
      return false;
    }
    if (token->kind != ANL_SEM_REGION_TOKEN) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "region.close requires a region token");
    }
    return true;
  }

  if (len != 5 || !is_ident_atom(items[1])) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "index operation must be (index.OP REGION !LOAN PLACE %IDX)");
  }
  if (!check_region_atom(fc, items[1]) || !declare_loan(fc, items[2])) {
    return false;
  }
  anl_sem_type *container = NULL;
  if (!resolve_place(fc, items[3], &container)) {
    return false;
  }
  const bool is_mut = atom_is(head, "index.checked.mut") ||
                      atom_is(head, "index.proven.mut");
  const bool is_checked = atom_is(head, "index.checked.shared") ||
                          atom_is(head, "index.checked.mut");
  if (is_mut && !check_place_writable(fc, items[3], items[3], false)) {
    return false;
  }
  anl_sem_type *element = NULL;
  if (container->kind == ANL_SEM_ARRAY) {
    element = container->element;
  } else if (container->kind == ANL_SEM_SLICE && !is_mut) {
    element = container->inner;
  } else if (container->kind == ANL_SEM_SLICE_MUT && is_mut) {
    element = container->inner;
  } else {
    return chk_fail(fc->checker, items[3], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "index operation requires a compatible array or slice");
  }
  anl_sem_type *index = NULL;
  if (!lookup_temp(fc, items[4], &index)) {
    return false;
  }
  if (!type_is_integer(index)) {
    return chk_fail(fc->checker, items[4], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "index value must be an integer");
  }
  anl_sem_type *ref =
      type_region_ref(fc->checker, is_mut ? ANL_SEM_REF_MUT : ANL_SEM_REF,
                      items[1], element);
  if (ref == NULL) {
    return false;
  }
  if (is_checked) {
    *result_type = type_wrapped(fc->checker, ANL_SEM_RESULT, ref);
  } else {
    *result_type = ref;
  }
  *produces = *result_type != NULL;
  return *result_type != NULL;
}

static bool sexpr_atom_text_is(const anl_sexpr *e, const char *text) {
  if (!is_atom(e)) {
    return false;
  }
  const size_t n = strlen(text);
  return e->as.atom.len == n && memcmp(e->as.atom.data, text, n) == 0;
}

static const anl_sexpr *struct_field_named_text(const anl_named_type *named,
                                                const char *name) {
  const anl_sexpr *decl = named->decl;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (!is_form(field, "field") || field->as.list.len != 3) {
      continue;
    }
    if (sexpr_atom_text_is(field->as.list.items[1], name)) {
      return field;
    }
  }
  return NULL;
}

static bool check_bytes_borrow_elem(anl_fn_ctx *fc, const anl_sexpr *form,
                                    anl_sem_type **result_type,
                                    bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len != 6) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "bytes.borrow_elem must be (bytes.borrow_elem.OP TYPE REGION !LOAN SRC INDEX)");
  }
  const bool is_mut = atom_is(items[0], "bytes.borrow_elem.mut");
  anl_sem_type *elem = NULL;
  if (!resolve_inline_type(fc, items[1], &elem)) {
    return false;
  }
  if (elem->kind != ANL_SEM_INT || elem->is_signed ||
      (elem->bits != 8 && elem->bits != 32 && elem->bits != 64)) {
    return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "bytes.borrow_elem requires u8, u32 or u64 element type");
  }
  if (!check_region_atom(fc, items[2]) || !declare_loan(fc, items[3])) {
    return false;
  }
  anl_sem_type *src = NULL;
  if (!resolve_operand_value(fc, items[4], &src)) {
    return false;
  }
  const anl_sem_kind want = is_mut ? ANL_SEM_REF_MUT : ANL_SEM_REF;
  if (src->kind != want) {
    return chk_fail(fc->checker, items[4], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "bytes.borrow_elem source reference kind does not match");
  }
  if (!atoms_equal(src->region, items[2])) {
    return chk_fail(fc->checker, items[4], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "bytes.borrow_elem source region does not match");
  }
  if (src->inner == NULL || src->inner->kind != ANL_SEM_NAMED ||
      src->inner->named == NULL ||
      src->inner->named->kind != ANL_NAMED_STRUCT ||
      struct_field_count(src->inner->named) != 3) {
    return chk_fail(fc->checker, items[4], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "bytes.borrow_elem source must reference a Vec<T> value");
  }
  const anl_sexpr *buf_field = struct_field_named_text(src->inner->named, "buf");
  const anl_sexpr *len_field = struct_field_named_text(src->inner->named, "len");
  const anl_sexpr *cap_field = struct_field_named_text(src->inner->named, "cap");
  if (buf_field == NULL || len_field == NULL || cap_field == NULL) {
    return chk_fail(fc->checker, items[4], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "bytes.borrow_elem source must reference a Vec<T> value");
  }
  anl_sem_type *ft = NULL;
  if (!resolve_named_field_type(fc->checker, buf_field, &ft)) {
    return false;
  }
  if (ft->kind != ANL_SEM_INT || ft->bits != 64 || !ft->is_signed) {
    return chk_fail(fc->checker, buf_field, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "bytes.borrow_elem source Vec field buf must be i64");
  }
  if (!resolve_named_field_type(fc->checker, len_field, &ft)) {
    return false;
  }
  if (ft->kind != ANL_SEM_INT || ft->bits != 64 || ft->is_signed) {
    return chk_fail(fc->checker, len_field, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "bytes.borrow_elem source Vec field len must be u64");
  }
  if (!resolve_named_field_type(fc->checker, cap_field, &ft)) {
    return false;
  }
  if (ft->kind != ANL_SEM_INT || ft->bits != 64 || ft->is_signed) {
    return chk_fail(fc->checker, cap_field, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "bytes.borrow_elem source Vec field cap must be u64");
  }
  anl_sem_type *index = NULL;
  if (!lookup_temp(fc, items[5], &index)) {
    return false;
  }
  if (index->kind != ANL_SEM_INT || index->bits != 64 || index->is_signed) {
    return chk_fail(fc->checker, items[5], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "bytes.borrow_elem index must be u64");
  }
  anl_sem_type *ref =
      type_region_ref(fc->checker, want, items[2], elem);
  if (ref == NULL) {
    return false;
  }
  *result_type = type_wrapped(fc->checker, ANL_SEM_RESULT, ref);
  *produces = *result_type != NULL;
  return *produces;
}

static bool check_supplied_field_shape(anl_fn_ctx *fc, const anl_sexpr *field,
                                       const anl_sexpr **name,
                                       const anl_sexpr **value) {
  if (!is_list(field) || field->as.list.len != 3 ||
      !atom_is(field->as.list.items[0], "field") ||
      !is_ident_atom(field->as.list.items[1]) ||
      !is_temp_atom(field->as.list.items[2])) {
    return chk_fail(fc->checker, field, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "field constructor must be (field NAME %TEMP)");
  }
  *name = field->as.list.items[1];
  *value = field->as.list.items[2];
  return true;
}

static bool supplied_field_duplicate(const anl_sexpr **items, size_t start,
                                     size_t end) {
  for (size_t i = start; i < end; ++i) {
    const anl_sexpr *name = items[i]->as.list.items[1];
    for (size_t j = start; j < i; ++j) {
      if (atoms_equal(name, items[j]->as.list.items[1])) {
        return true;
      }
    }
  }
  return false;
}

static bool check_aggregate_ctor(anl_fn_ctx *fc, const anl_sexpr *form,
                                 anl_sem_type **result_type, bool *produces) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];

  if (atom_is(head, "make.struct")) {
    if (len < 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "make.struct requires a struct type");
    }
    anl_sem_type *type = NULL;
    if (!resolve_inline_type(fc, items[1], &type)) {
      return false;
    }
    if (type->kind != ANL_SEM_NAMED ||
        type->named->kind != ANL_NAMED_STRUCT) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "make.struct requires a named struct type");
    }
    for (size_t i = 2; i < len; ++i) {
      const anl_sexpr *name = NULL;
      const anl_sexpr *value = NULL;
      if (!check_supplied_field_shape(fc, items[i], &name, &value)) {
        return false;
      }
      const anl_sexpr *field = find_struct_field(type->named, name);
      if (field == NULL) {
        return chk_fail(fc->checker, name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown struct field in constructor");
      }
      anl_sem_type *field_type = NULL;
      anl_sem_type *value_type = NULL;
      if (!resolve_named_field_type(fc->checker, field, &field_type) ||
          !lookup_temp(fc, value, &value_type) ||
          !expect_assignable(fc, value, value_type, field_type)) {
        return false;
      }
    }
    if (supplied_field_duplicate(items, 2, len)) {
      return chk_fail(fc->checker, form, ANL_DIAG_DUPLICATE_NAME, "NAME",
                      "duplicate field in constructor");
    }
    if (len - 2 != struct_field_count(type->named)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "constructor does not supply every struct field");
    }
    *result_type = type;
    *produces = true;
    return true;
  }

  if (atom_is(head, "make.enum")) {
    if (len < 3) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "make.enum requires a type, a variant, and fields");
    }
    anl_sem_type *type = NULL;
    if (!resolve_inline_type(fc, items[1], &type)) {
      return false;
    }
    if (type->kind != ANL_SEM_NAMED || type->named->kind != ANL_NAMED_ENUM) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "make.enum requires a named enum type");
    }
    if (!is_ident_atom(items[2])) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "invalid enum variant name");
    }
    const anl_sexpr *variant = find_variant(type->named, items[2]);
    if (variant == NULL) {
      return chk_fail(fc->checker, items[2], ANL_DIAG_UNKNOWN_NAME, "NAME",
                      "unknown enum variant");
    }
    for (size_t i = 3; i < len; ++i) {
      const anl_sexpr *name = NULL;
      const anl_sexpr *value = NULL;
      if (!check_supplied_field_shape(fc, items[i], &name, &value)) {
        return false;
      }
      const anl_sexpr *field = find_variant_field(variant, name);
      if (field == NULL) {
        return chk_fail(fc->checker, name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown variant field in constructor");
      }
      anl_sem_type *field_type = NULL;
      anl_sem_type *value_type = NULL;
      if (!resolve_named_field_type(fc->checker, field, &field_type) ||
          !lookup_temp(fc, value, &value_type) ||
          !expect_assignable(fc, value, value_type, field_type)) {
        return false;
      }
    }
    if (supplied_field_duplicate(items, 3, len)) {
      return chk_fail(fc->checker, form, ANL_DIAG_DUPLICATE_NAME, "NAME",
                      "duplicate field in variant constructor");
    }
    if (len - 3 != variant_field_count(variant)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "constructor does not supply every variant field");
    }
    *result_type = type;
    *produces = true;
    return true;
  }

  if (atom_is(head, "make.array")) {
    if (len < 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "make.array requires an array type");
    }
    anl_sem_type *type = NULL;
    if (!resolve_inline_type(fc, items[1], &type)) {
      return false;
    }
    if (type->kind != ANL_SEM_ARRAY) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "make.array requires an array type");
    }
    if (len - 2 != type->length) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "array constructor element count does not match length");
    }
    for (size_t i = 2; i < len; ++i) {
      anl_sem_type *value_type = NULL;
      if (!lookup_temp(fc, items[i], &value_type) ||
          !expect_assignable(fc, items[i], value_type, type->element)) {
        return false;
      }
    }
    *result_type = type;
    *produces = true;
    return true;
  }

  if (len != 3 ||
      (!is_type_symbol_atom(items[1]) &&
       !is_generated_symbol_atom(items[1]))) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "tag must be (tag ENUM-TYPE OPERAND)");
  }
  anl_sem_type *type = NULL;
  if (!resolve_inline_type(fc, items[1], &type)) {
    return false;
  }
  if (type->kind != ANL_SEM_NAMED || type->named->kind != ANL_NAMED_ENUM) {
    return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "tag requires a named enum type");
  }
  anl_sem_type *operand = NULL;
  if (!resolve_operand_value(fc, items[2], &operand) ||
      !expect_type(fc, items[2], operand, type)) {
    return false;
  }
  *result_type = type_basic(fc->checker, ANL_SEM_INT, 32, false);
  *produces = *result_type != NULL;
  return *result_type != NULL;
}

static bool check_terminator(anl_fn_ctx *fc, const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len == 0 ||
      !is_atom(form->as.list.items[0])) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "invalid terminator");
  }
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];

  if (atom_is(head, "br") || atom_is(head, "abort")) {
    return true;
  }

  if (atom_is(head, "return")) {
    if (len == 1) {
      if (fc->return_type->kind != ANL_SEM_UNIT) {
        return chk_fail(fc->checker, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "return requires a value");
      }
      return true;
    }
    if (len != 2) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "return takes at most one temporary");
    }
    anl_sem_type *value = NULL;
    if (!lookup_temp(fc, items[1], &value)) {
      return false;
    }
    return expect_assignable(fc, items[1], value, fc->return_type);
  }

  if (atom_is(head, "switch")) {
    if (len < 3) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "switch needs a temporary and at least one branch");
    }
    anl_sem_type *scrutinee = NULL;
    if (!lookup_temp(fc, items[1], &scrutinee)) {
      return false;
    }
    if (!type_is_bool(scrutinee) && !type_is_integer(scrutinee)) {
      return chk_fail(fc->checker, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "switch scrutinee must be bool or an integer");
    }
    bool seen_true = false;
    bool seen_false = false;
    bool seen_default = false;
    for (size_t i = 2; i < len; ++i) {
      const anl_sexpr *branch = items[i];
      if (!is_list(branch) || branch->as.list.len == 0 ||
          !is_atom(branch->as.list.items[0])) {
        return chk_fail(fc->checker, branch, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "invalid switch branch");
      }
      if (atom_is(branch->as.list.items[0], "default")) {
        if (seen_default) {
          return chk_fail(fc->checker, branch, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "duplicate default branch");
        }
        seen_default = true;
        continue;
      }
      const anl_sexpr *value = branch->as.list.items[1];
      if (type_is_bool(scrutinee)) {
        if (atom_is(value, "true")) {
          if (seen_true) {
            return chk_fail(fc->checker, value, ANL_DIAG_TYPE_INVALID, "TYPE",
                            "duplicate switch case");
          }
          seen_true = true;
        } else if (atom_is(value, "false")) {
          if (seen_false) {
            return chk_fail(fc->checker, value, ANL_DIAG_TYPE_INVALID, "TYPE",
                            "duplicate switch case");
          }
          seen_false = true;
        } else {
          return chk_fail(fc->checker, value, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                          "switch case does not match bool scrutinee");
        }
      } else {
        if (!check_int_literal(value, scrutinee->is_signed)) {
          return chk_fail(fc->checker, value, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                          "switch case does not match integer scrutinee");
        }
        for (size_t j = 2; j < i; ++j) {
          const anl_sexpr *other = items[j];
          if (is_list(other) && other->as.list.len >= 2 &&
              atom_is(other->as.list.items[0], "case") &&
              atoms_equal(value, other->as.list.items[1])) {
            return chk_fail(fc->checker, value, ANL_DIAG_TYPE_INVALID, "TYPE",
                            "duplicate switch case");
          }
        }
      }
    }
    if (type_is_bool(scrutinee) && !seen_default &&
        !(seen_true && seen_false)) {
      return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "bool switch must cover true and false or have a default");
    }
    return true;
  }

  return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                  "unknown terminator");
}

static bool check_instruction(anl_fn_ctx *fc, const anl_sexpr *form) {
  if (is_form(form, "let")) {
    const anl_sexpr *name = form->as.list.items[1];
    if (find_temp(fc, name) != NULL) {
      return chk_fail(fc->checker, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                      "duplicate temporary definition");
    }
    anl_sem_type *type = NULL;
    bool produces = false;
    if (!check_op(fc, form->as.list.items[2], true, &type, &produces)) {
      return false;
    }
    if (!produces) {
      return chk_fail(fc->checker, form->as.list.items[2], ANL_DIAG_TYPE_INVALID,
                      "TYPE", "instruction does not produce a value");
    }
    return define_temp(fc, name, type);
  }

  anl_sem_type *type = NULL;
  bool produces = false;
  if (!check_op(fc, form, true, &type, &produces)) {
    return false;
  }
  if (produces) {
    return chk_fail(fc->checker, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "value-producing instruction must be bound with let");
  }
  return true;
}

/* CFG construction, region pre-scan, and dominators. */

static const anl_sexpr *instruction_op_form(const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len == 0) {
    return form;
  }
  if (is_form(form, "let") && form->as.list.len == 3 &&
      is_list(form->as.list.items[2])) {
    form = form->as.list.items[2];
  }
  if (is_form(form, "unsafe") && form->as.list.len == 2 &&
      is_list(form->as.list.items[1])) {
    form = form->as.list.items[1];
  }
  return form;
}

static size_t find_block_index(const anl_fn_ctx *fc, const anl_sexpr *label) {
  for (size_t i = 0; i < fc->block_count; ++i) {
    if (atoms_equal(fc->blocks[i].label, label)) {
      return i;
    }
  }
  return (size_t)-1;
}

static bool add_edge(anl_fn_ctx *fc, size_t from, const anl_sexpr *label) {
  const size_t to = find_block_index(fc, label);
  if (to == (size_t)-1) {
    return chk_fail(fc->checker, label, ANL_DIAG_UNKNOWN_NAME, "NAME",
                    "unknown block label");
  }
  fc->edges[from * fc->block_count + to] = 1;
  return true;
}

static bool build_edges(anl_fn_ctx *fc) {
  for (size_t i = 0; i < fc->block_count; ++i) {
    const anl_sexpr *block = fc->blocks[i].form;
    const anl_sexpr *term = block->as.list.items[block->as.list.len - 1];
    const anl_sexpr **items = (const anl_sexpr **)term->as.list.items;
    const size_t len = term->as.list.len;
    if (atom_is(items[0], "br")) {
      if (!add_edge(fc, i, items[1])) {
        return false;
      }
    } else if (atom_is(items[0], "switch")) {
      for (size_t j = 2; j < len; ++j) {
        const anl_sexpr *branch = items[j];
        const anl_sexpr **b = (const anl_sexpr **)branch->as.list.items;
        const anl_sexpr *target =
            atom_is(b[0], "default") ? b[1] : b[2];
        if (!add_edge(fc, i, target)) {
          return false;
        }
      }
    }
  }
  return true;
}

static bool build_blocks(anl_fn_ctx *fc) {
  const anl_sexpr *blocks_form = fc->blocks_form;
  if (blocks_form == NULL || blocks_form->as.list.len < 2) {
    return chk_fail(fc->checker, fc->fn, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "missing blocks");
  }
  const size_t count = blocks_form->as.list.len - 1;
  fc->block_count = count;
  fc->blocks = (anl_block_info *)chk_alloc(fc->checker, count,
                                          sizeof(anl_block_info),
                                          _Alignof(anl_block_info));
  if (fc->blocks == NULL) {
    return false;
  }
  for (size_t i = 0; i < count; ++i) {
    const anl_sexpr *block = blocks_form->as.list.items[i + 1];
    fc->blocks[i].form = block;
    fc->blocks[i].label = block->as.list.items[1];
  }
  fc->edges = (uint8_t *)chk_alloc(fc->checker, count, count, 1);
  if (fc->edges == NULL) {
    return false;
  }
  memset(fc->edges, 0, count * count);
  return build_edges(fc);
}

static bool add_dynamic_region(anl_fn_ctx *fc, const anl_sexpr *name) {
  if (!is_ident_atom(name)) {
    return chk_fail(fc->checker, name, ANL_DIAG_TYPE_INVALID, "NAME",
                    "invalid dynamic region name");
  }
  if (atom_is(name, "frame") || atom_is(name, "static")) {
    return chk_fail(fc->checker, name, ANL_DIAG_TYPE_INVALID, "NAME",
                    "reserved region name cannot be opened");
  }
  if (fc->regions_form != NULL) {
    for (size_t i = 1; i < fc->regions_form->as.list.len; ++i) {
      if (atoms_equal(fc->regions_form->as.list.items[i], name)) {
        return chk_fail(fc->checker, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                        "dynamic region collides with region parameter");
      }
    }
  }
  for (anl_region_binding *b = fc->scope.extra; b != NULL; b = b->next) {
    if (atoms_equal(b->name, name)) {
      return chk_fail(fc->checker, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                      "duplicate dynamic region name");
    }
  }
  anl_region_binding *binding = (anl_region_binding *)anl_arena_alloc(
      fc->checker->arena, sizeof(anl_region_binding),
      _Alignof(anl_region_binding));
  if (binding == NULL) {
    chk_oom(fc->checker);
    return false;
  }
  binding->name = name;
  binding->next = fc->scope.extra;
  fc->scope.extra = binding;
  return true;
}

static bool prescan_regions(anl_fn_ctx *fc) {
  for (size_t i = 0; i < fc->block_count; ++i) {
    const anl_sexpr *block = fc->blocks[i].form;
    const size_t len = block->as.list.len;
    for (size_t j = 2; j + 1 < len; ++j) {
      const anl_sexpr *op = instruction_op_form(block->as.list.items[j]);
      if (!is_list(op) || op->as.list.len < 2 ||
          !is_atom(op->as.list.items[0])) {
        continue;
      }
      const anl_sexpr *head = op->as.list.items[0];
      if ((atom_is(head, "region.open") || atom_is(head, "lib.open")) &&
          is_ident_atom(op->as.list.items[1])) {
        if (!add_dynamic_region(fc, op->as.list.items[1])) {
          return false;
        }
      }
    }
  }
  return true;
}

static size_t dom_bit_count(const anl_fn_ctx *fc, size_t block) {
  size_t count = 0;
  for (size_t b = 0; b < fc->block_count; ++b) {
    if ((fc->dom[block * fc->words + b / 64] &
         ((uint64_t)1 << (b % 64))) != 0) {
      count += 1;
    }
  }
  return count;
}

static bool build_dominators(anl_fn_ctx *fc) {
  const size_t n = fc->block_count;
  fc->reachable = (bool *)chk_alloc(fc->checker, n, sizeof(bool),
                                    _Alignof(bool));
  size_t *queue = (size_t *)chk_alloc(fc->checker, n, sizeof(size_t),
                                      _Alignof(size_t));
  if (fc->reachable == NULL || queue == NULL) {
    return false;
  }
  memset(fc->reachable, 0, n * sizeof(bool));

  size_t head = 0;
  size_t tail = 0;
  fc->reachable[0] = true;
  queue[tail++] = 0;
  while (head < tail) {
    const size_t from = queue[head++];
    for (size_t to = 0; to < n; ++to) {
      if (fc->edges[from * n + to] != 0 && !fc->reachable[to]) {
        fc->reachable[to] = true;
        queue[tail++] = to;
      }
    }
  }

  const size_t words = (n + 63u) / 64u;
  const size_t total_words = n * words;
  fc->words = words;
  fc->dom = (uint64_t *)chk_alloc(fc->checker, total_words, sizeof(uint64_t),
                                  _Alignof(uint64_t));
  uint64_t *next = (uint64_t *)chk_alloc(fc->checker, total_words,
                                         sizeof(uint64_t),
                                         _Alignof(uint64_t));
  if (fc->dom == NULL || next == NULL) {
    return false;
  }
  memset(fc->dom, 0, total_words * sizeof(uint64_t));
  for (size_t b = 0; b < n; ++b) {
    if (!fc->reachable[b]) {
      continue;
    }
    for (size_t w = 0; w < words; ++w) {
      fc->dom[b * words + w] = ~(uint64_t)0;
    }
  }
  for (size_t w = 0; w < words; ++w) {
    fc->dom[w] = 0;
  }
  fc->dom[0] = (uint64_t)1;

  bool changed = true;
  while (changed) {
    changed = false;
    for (size_t b = 1; b < n; ++b) {
      if (!fc->reachable[b]) {
        continue;
      }
      for (size_t w = 0; w < words; ++w) {
        next[b * words + w] = ~(uint64_t)0;
      }
      bool has_pred = false;
      for (size_t p = 0; p < n; ++p) {
        if (!fc->reachable[p] || fc->edges[p * n + b] == 0) {
          continue;
        }
        has_pred = true;
        for (size_t w = 0; w < words; ++w) {
          next[b * words + w] &= fc->dom[p * words + w];
        }
      }
      if (!has_pred) {
        for (size_t w = 0; w < words; ++w) {
          next[b * words + w] = 0;
        }
      }
      next[b * words + b / 64] |= (uint64_t)1 << (b % 64);
      bool same = true;
      for (size_t w = 0; w < words; ++w) {
        if (next[b * words + w] != fc->dom[b * words + w]) {
          same = false;
          break;
        }
      }
      if (!same) {
        for (size_t w = 0; w < words; ++w) {
          fc->dom[b * words + w] = next[b * words + w];
        }
        changed = true;
      }
    }
  }

  fc->order = (size_t *)chk_alloc(fc->checker, n, sizeof(size_t),
                                  _Alignof(size_t));
  if (fc->order == NULL) {
    return false;
  }
  fc->order_count = tail;
  for (size_t i = 0; i < tail; ++i) {
    fc->order[i] = queue[i];
  }
  for (size_t i = 1; i < fc->order_count; ++i) {
    size_t key = fc->order[i];
    size_t key_count = dom_bit_count(fc, key);
    size_t j = i;
    while (j > 0) {
      size_t prev = fc->order[j - 1];
      size_t prev_count = dom_bit_count(fc, prev);
      if (prev_count < key_count ||
          (prev_count == key_count && prev < key)) {
        break;
      }
      fc->order[j] = prev;
      j -= 1;
    }
    fc->order[j] = key;
  }
  return true;
}

static bool check_function(anl_type_checker *chk, const anl_sexpr *fn,
                           bool is_import, const anl_gen_instance *inst) {
  if (fn_type_params_form_chk(fn) != NULL) {
    return true;
  }
  anl_fn_ctx fc;
  memset(&fc, 0, sizeof(fc));
  fc.checker = chk;
  fc.fn = fn;
  fc.is_unsafe_fn = function_is_unsafe(fn);
  fc.is_exported_c = function_exported_c(fn);
  fc.instance_context = gen_instance_context(chk, inst);
  fc.regions_form = find_fn_field(fn, "regions");
  fc.params_form = find_fn_field(fn, "params");
  fc.blocks_form = find_fn_field(fn, "blocks");
  fc.scope.regions_form = fc.regions_form;
  fc.scope.extra = NULL;

  anl_region_scope signature_scope = {.regions_form = fc.regions_form,
                                     .extra = NULL};
  const anl_sexpr *ret_form = find_fn_field(fn, "ret");
  if (ret_form == NULL ||
      !resolve_type(chk, ret_form->as.list.items[1], &signature_scope,
                    &fc.return_type)) {
    if (!chk->failed) {
      chk_fail(chk, fn, ANL_DIAG_TYPE_INVALID, "TYPE",
               "missing return type");
    }
    return false;
  }

  if (!is_import) {
    if (!build_blocks(&fc) || !prescan_regions(&fc) ||
        !build_dominators(&fc)) {
      return false;
    }
  }

  if (!fc.is_unsafe_fn && sem_type_contains_rawptr(chk, fc.return_type)) {
    if (chk->failed) {
      return false;
    }
    return chk_fail(chk, ret_form->as.list.items[1],
                    ANL_DIAG_TYPE_INVALID, "TYPE",
                    fc.is_exported_c
                        ? "exported C function signature cannot contain raw pointer types"
                        : "raw pointer types are not allowed in a safe function signature");
  }
  if (fc.is_exported_c && sem_type_contains_dyn(chk, fc.return_type)) {
    if (chk->failed) return false;
    return chk_fail(chk, ret_form->as.list.items[1], ANL_DIAG_TYPE_INVALID,
                    "TYPE",
                    "trait-object type is not allowed in C ABI signatures");
  }
  if (fc.is_exported_c && sem_type_contains_closure(chk, fc.return_type)) {
    if (chk->failed) return false;
    return chk_fail(chk, ret_form->as.list.items[1], ANL_DIAG_TYPE_INVALID,
                    "TYPE",
                    "closure type is not allowed in C ABI signatures");
  }
  if (fc.is_exported_c && fc.regions_form != NULL &&
      fc.regions_form->as.list.len > 1) {
    return chk_fail(chk, fn, ANL_DIAG_TYPE_INVALID, "V16",
                    "exported C function cannot declare region parameters");
  }
  if (fc.is_exported_c && !abi_compatible_core_type(fc.return_type)) {
    return chk_fail(chk, fn, ANL_DIAG_TYPE_INVALID, "V16",
                    "exported C function has an ABI-incompatible return type");
  }

  for (size_t i = 1; i < fc.params_form->as.list.len; ++i) {
    const anl_sexpr *param = fc.params_form->as.list.items[i];
    anl_sem_type *param_type = NULL;
    if (!resolve_type(chk, param->as.list.items[1], &signature_scope,
                      &param_type)) {
      return false;
    }
    if (!fc.is_unsafe_fn && sem_type_contains_rawptr(chk, param_type)) {
      if (chk->failed) {
        return false;
      }
      return chk_fail(chk, param->as.list.items[1],
                      ANL_DIAG_TYPE_INVALID, "TYPE",
                      fc.is_exported_c
                          ? "exported C function signature cannot contain raw pointer types"
                          : "raw pointer types are not allowed in a safe function signature");
    }
    if (fc.is_exported_c && sem_type_contains_dyn(chk, param_type)) {
      if (chk->failed) return false;
      return chk_fail(chk, param->as.list.items[1], ANL_DIAG_TYPE_INVALID,
                      "TYPE",
                      "trait-object type is not allowed in C ABI signatures");
    }
    if (fc.is_exported_c && sem_type_contains_closure(chk, param_type)) {
      if (chk->failed) return false;
      return chk_fail(chk, param->as.list.items[1], ANL_DIAG_TYPE_INVALID,
                      "TYPE",
                      "closure type is not allowed in C ABI signatures");
    }
    if ((fc.is_exported_c && !abi_compatible_core_type(param_type)) ||
        !add_local(&fc, param->as.list.items[0], param_type, true)) {
      if (!chk->failed && fc.is_exported_c) {
        chk_fail(chk, param, ANL_DIAG_TYPE_INVALID, "V16",
                 "exported C function has an ABI-incompatible parameter type");
      }
      return false;
    }
  }

  if (is_import) {
    return true;
  }

  const anl_sexpr *locals_form = find_fn_field(fn, "locals");
  if (locals_form != NULL) {
    for (size_t i = 1; i < locals_form->as.list.len; ++i) {
      const anl_sexpr *local = locals_form->as.list.items[i];
      anl_sem_type *local_type = NULL;
      if (!resolve_type(chk, local->as.list.items[1], &fc.scope,
                        &local_type) ||
          !add_local(&fc, local->as.list.items[0], local_type, false)) {
        return false;
      }
    }
  }

  for (size_t oi = 0; oi < fc.order_count; ++oi) {
    const size_t b = fc.order[oi];
    fc.current_block = b;
    const anl_sexpr *block = fc.blocks[b].form;
    const size_t len = block->as.list.len;
    for (size_t j = 2; j + 1 < len; ++j) {
      if (!check_instruction(&fc, block->as.list.items[j])) {
        return false;
      }
    }
    if (!check_terminator(&fc, block->as.list.items[len - 1])) {
      return false;
    }
  }

  anl_fn_ctx *saved = (anl_fn_ctx *)anl_arena_alloc(
      chk->arena, sizeof(anl_fn_ctx), _Alignof(anl_fn_ctx));
  if (saved == NULL) {
    chk_oom(chk);
    return false;
  }
  *saved = fc;
  saved->next_checked = chk->checked_functions;
  chk->checked_functions = saved;
  return true;
}

static bool check_section_functions(anl_type_checker *chk,
                                    const anl_sexpr *section, bool is_import,
                                    anl_gen_instance **insts,
                                    size_t inst_count) {
  if (section == NULL) {
    return true;
  }
  for (size_t i = 1; i < section->as.list.len; ++i) {
    const anl_sexpr *fn = section->as.list.items[i];
    const anl_gen_instance *inst = NULL;
    for (size_t j = 0; j < inst_count; ++j) {
      if (insts[j] != NULL && !insts[j]->is_type &&
          insts[j]->decl == fn) {
        inst = insts[j];
        break;
      }
    }
    if (!check_function(chk, fn, is_import, inst)) {
      if (inst != NULL) gen_annotate_instance_diag(chk, inst);
      return false;
    }
  }
  return true;
}

/* Generic template extraction and on-demand monomorphization (phase 12(c)).
 * Templates are collected from the parsed Core module, explicit requests are
 * closed over deterministic concrete instances, and the resulting module is
 * handed to the ordinary checker/validator/evaluator pipeline. */

#define ANL_GEN_MAX_DEPTH 32u
#define ANL_GEN_MAX_INSTANCES 1024u

typedef struct anl_gen_type_tpl {
  const anl_sexpr *decl;
  const anl_sexpr *name;
  const anl_sexpr *params_inner;
} anl_gen_type_tpl;

typedef struct anl_gen_fn_tpl {
  const anl_sexpr *decl;
  const anl_sexpr *name;
  const anl_sexpr *params_inner;
} anl_gen_fn_tpl;

typedef struct anl_gen_subst {
  const anl_sexpr *params;
  const anl_sexpr **args;
  size_t arg_count;
} anl_gen_subst;

struct anl_gen_text {
  char *data;
  size_t len;
};

typedef struct anl_gen_local {
  const anl_sexpr *name;
  const anl_sexpr *type;
} anl_gen_local;

typedef struct anl_gen_temp_type {
  const anl_sexpr *name;
  const anl_sexpr *type;
} anl_gen_temp_type;

typedef struct anl_gen_impl_method {
  const anl_sexpr *name;
  const anl_sexpr *decl;
  const anl_sexpr *template_decl;
  const anl_sexpr *symbol_atom;
  char *symbol;
  bool is_default;
} anl_gen_impl_method;

typedef struct anl_gen_assoc_binding {
  const anl_sexpr *name;
  const anl_sexpr *type;
  const anl_sexpr *params_inner;
  size_t arity;
} anl_gen_assoc_binding;

typedef struct anl_gen_assoc_const_binding {
  const anl_sexpr *name;
  const anl_sexpr *type;
  const anl_sexpr *value;
} anl_gen_assoc_const_binding;

typedef struct anl_gen_impl {
  const anl_sexpr *decl;
  const anl_sexpr *trait_name;
  const anl_sexpr *target;
  char *type_key;
  size_t type_key_len;
  const anl_sexpr *type_params_form;
  const anl_sexpr *type_params_inner;
  const anl_sexpr *bounds_form;
  const anl_sexpr *inst_params;
  const anl_sexpr **inst_args;
  size_t inst_arg_count;
  bool is_template;
  bool generated;
  anl_gen_assoc_binding *assoc;
  size_t assoc_count;
  anl_gen_assoc_const_binding *assoc_consts;
  size_t assoc_const_count;
  anl_gen_impl_method *methods;
  size_t method_count;
  size_t method_cap;
} anl_gen_impl;

typedef struct anl_gen_impl_fn {
  const char *symbol;
  size_t symbol_len;
  const anl_sexpr *decl;
} anl_gen_impl_fn;

typedef struct anl_gen_ctx {
  anl_type_checker *chk;
  anl_arena *arena;
  anl_diag_list *diags;
  const anl_core_module *module;
  bool any_generic;
  bool failed;
  bool oom;
  const char *module_id;
  size_t module_id_len;
  anl_gen_type_tpl *type_tpls;
  size_t type_tpl_count;
  size_t type_tpl_cap;
  anl_gen_fn_tpl *fn_tpls;
  size_t fn_tpl_count;
  size_t fn_tpl_cap;
  anl_gen_instance **insts;
  size_t inst_count;
  size_t inst_cap;
  anl_gen_instance **stack;
  size_t stack_len;
  size_t stack_cap;
  anl_sexpr **orig_type_decls;
  size_t orig_type_count;
  size_t orig_type_cap;
  anl_sexpr **orig_fn_decls;
  size_t orig_fn_count;
  size_t orig_fn_cap;
  anl_sexpr **orig_import_decls;
  size_t orig_import_count;
  size_t orig_import_cap;
  anl_sexpr **layout_items;
  size_t layout_count;
  size_t layout_cap;
  anl_sexpr *layout_list;
  anl_gen_local *locals;
  size_t local_count;
  size_t local_cap;
  anl_gen_temp_type *temp_types;
  size_t temp_type_count;
  size_t temp_type_cap;
  bool has_traits;
  const anl_sexpr **trait_decls;
  size_t trait_decl_count;
  size_t trait_decl_cap;
  anl_gen_impl *impls;
  size_t impl_count;
  size_t impl_cap;
  anl_gen_impl_fn *impl_fns;
  size_t impl_fn_count;
  size_t impl_fn_cap;
  const char *impl_stack_keys[64];
  const anl_sexpr *impl_stack_traits[64];
  size_t impl_stack_len;
  size_t impl_resolve_depth;
  size_t projection_depth;
  char *projection_stack[64];
  size_t projection_stack_len;
} anl_gen_ctx;

static bool gen_rewrite_type(anl_gen_ctx *g, const anl_sexpr *t,
                             const anl_gen_subst *subst, bool arg_context,
                             anl_gen_instance *requester,
                             const anl_sexpr **out);
static bool gen_rewrite_op(anl_gen_ctx *g, const anl_sexpr *form,
                           const anl_gen_subst *subst,
                           anl_gen_instance *requester,
                           const anl_sexpr **out);
static bool gen_rewrite_instr(anl_gen_ctx *g, const anl_sexpr *form,
                              const anl_gen_subst *subst,
                              anl_gen_instance *requester,
                              const anl_sexpr **out);
static bool gen_request_type(anl_gen_ctx *g, const anl_gen_type_tpl *tpl,
                             const anl_sexpr **args, size_t arg_count,
                             anl_gen_instance *requester, anl_span at_span,
                             const anl_sexpr **out);
static bool gen_request_function(anl_gen_ctx *g, const anl_gen_fn_tpl *tpl,
                                 const anl_sexpr **args, size_t arg_count,
                                 anl_gen_instance *requester, anl_span at_span,
                                 const anl_sexpr **out);
static bool gen_collect_traits_impls(anl_gen_ctx *g);
static bool gen_generate_impl_fns(anl_gen_ctx *g);
static bool gen_check_instance_bounds(anl_gen_ctx *g, const anl_sexpr *tpl_decl,
                                      const anl_gen_subst *subst,
                                      anl_gen_instance *requester);
static bool gen_rewrite_fn(anl_gen_ctx *g, const anl_sexpr *decl,
                           const anl_gen_subst *subst,
                           anl_gen_instance *requester,
                           const anl_sexpr *new_name, bool include_body,
                           const anl_sexpr **out);
static bool gen_resolve_impl(anl_gen_ctx *g, const anl_sexpr *trait_name,
                             const anl_sexpr *concrete_type,
                             const anl_sexpr *at,
                             anl_gen_instance *requester,
                             const anl_gen_impl **out_impl);

static void *gen_alloc(anl_gen_ctx *g, size_t bytes, size_t align) {
  if (bytes == 0u) bytes = 1u;
  void *p = anl_arena_alloc(g->arena, bytes, align);
  if (p == NULL) {
    g->oom = true;
    g->failed = true;
  }
  return p;
}

static bool gen_reserve(anl_gen_ctx *g, void **items, size_t *cap,
                        size_t need, size_t elem_size, size_t align) {
  if (need <= *cap) return true;
  size_t next = *cap != 0u ? *cap : 8u;
  while (next < need) {
    if (next > SIZE_MAX / 2u) {
      g->oom = true;
      g->failed = true;
      return false;
    }
    next *= 2u;
  }
  size_t bytes = 0;
  if (!anl_size_mul(next, elem_size, &bytes)) {
    g->oom = true;
    g->failed = true;
    return false;
  }
  void *fresh = gen_alloc(g, bytes, align);
  if (fresh == NULL) return false;
  if (*items != NULL && *cap != 0u) {
    size_t old_bytes = 0;
    if (!anl_size_mul(*cap, elem_size, &old_bytes)) {
      g->oom = true;
      g->failed = true;
      return false;
    }
    memcpy(fresh, *items, old_bytes);
  }
  *items = fresh;
  *cap = next;
  return true;
}

static bool gen_diag(anl_gen_ctx *g, anl_span span, anl_diag_code code,
                     const char *rule, const char *message) {
  const char *final_message = message;
  if (g->stack_len > 0u && message != NULL &&
      strncmp(message, "in instance ", 12u) != 0 &&
      strncmp(message, "infinite generic instantiation:", 31u) != 0) {
    const anl_gen_instance *inst = g->stack[g->stack_len - 1u];
    if (inst->display != NULL) {
      anl_buf buf;
      anl_buf_init(&buf);
      bool ok = anl_buf_append(&buf, "in instance ", 12u) &&
                anl_buf_append(&buf, inst->display, strlen(inst->display));
      if (ok && inst->parent != NULL) {
        ok = anl_buf_append(&buf, " (from ", 7u);
        const anl_gen_instance *chain[16];
        size_t chain_count = 0;
        for (const anl_gen_instance *p = inst->parent;
             p != NULL && chain_count < 16u; p = p->parent) {
          chain[chain_count++] = p;
        }
        for (size_t i = chain_count; ok && i > 0u; --i) {
          const char *name = chain[i - 1u]->short_display;
          if (name == NULL) name = chain[i - 1u]->display;
          if (name != NULL) {
            ok = anl_buf_append(&buf, name, strlen(name));
          }
          if (i > 1u) ok = ok && anl_buf_append(&buf, " -> ", 4u);
        }
        ok = ok && anl_buf_append_byte(&buf, ')');
      }
      if (ok) {
        ok = anl_buf_append(&buf, ": ", 2u) &&
             anl_buf_append(&buf, message, strlen(message));
      }
      if (!ok) {
        g->oom = true;
        g->failed = true;
        anl_buf_free(&buf);
        return false;
      }
      char *copy = (char *)gen_alloc(g, buf.len + 1u, 1);
      if (copy != NULL) {
        memcpy(copy, buf.data, buf.len);
        copy[buf.len] = '\0';
        final_message = copy;
      }
      anl_buf_free(&buf);
      if (final_message == message) {
        g->oom = true;
        g->failed = true;
        return false;
      }
    }
  }
  if (!g->failed && g->diags != NULL) {
    anl_diag diag = {.code = code,
                    .rule = rule,
                    .node = (size_t)-1,
                    .span = span,
                    .message = final_message};
    if (!anl_diag_list_push(g->diags, diag)) {
      g->oom = true;
    }
  }
  g->failed = true;
  return false;
}

static bool gen_fail(anl_gen_ctx *g, const anl_sexpr *at,
                     anl_diag_code code, const char *rule,
                     const char *message) {
  anl_span span = at != NULL ? at->span : (anl_span){0, 0};
  return gen_diag(g, span, code, rule, message);
}

static bool gen_fail_fmt(anl_gen_ctx *g, const anl_sexpr *at,
                         anl_diag_code code, const char *rule,
                         const char *fmt, ...) {
  char tmp[1024];
  va_list args;
  va_start(args, fmt);
  int written = vsnprintf(tmp, sizeof(tmp), fmt, args);
  va_end(args);
  if (written < 0) written = 0;
  if ((size_t)written >= sizeof(tmp)) written = (int)sizeof(tmp) - 1;
  char *copy = (char *)gen_alloc(g, (size_t)written + 1u, 1);
  if (copy == NULL) return false;
  memcpy(copy, tmp, (size_t)written);
  copy[written] = '\0';
  return gen_fail(g, at, code, rule, copy);
}

static char *gen_buf_finish(anl_gen_ctx *g, anl_buf *buf, size_t *out_len) {
  char *copy = (char *)gen_alloc(g, buf->len + 1u, 1);
  if (copy == NULL) {
    anl_buf_free(buf);
    return NULL;
  }
  if (buf->len > 0u) memcpy(copy, buf->data, buf->len);
  copy[buf->len] = '\0';
  if (out_len != NULL) *out_len = buf->len;
  anl_buf_free(buf);
  return copy;
}

static anl_sexpr *gen_new_atom(anl_gen_ctx *g, const char *data, size_t len,
                               anl_span span) {
  char *copy = (char *)gen_alloc(g, len + 1u, 1);
  anl_sexpr *node = (anl_sexpr *)gen_alloc(g, sizeof(anl_sexpr),
                                           _Alignof(anl_sexpr));
  if (copy == NULL || node == NULL) return NULL;
  if (len > 0u) memcpy(copy, data, len);
  copy[len] = '\0';
  memset(node, 0, sizeof(*node));
  node->kind = ANL_SEXPR_ATOM;
  node->span = span;
  node->as.atom.data = copy;
  node->as.atom.len = len;
  return node;
}

static anl_sexpr *gen_new_list(anl_gen_ctx *g, const anl_sexpr *const *items,
                               size_t len, anl_span span) {
  anl_sexpr *node = (anl_sexpr *)gen_alloc(g, sizeof(anl_sexpr),
                                           _Alignof(anl_sexpr));
  anl_sexpr **copy = (anl_sexpr **)gen_alloc(
      g, (len > 0u ? len : 1u) * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (node == NULL || copy == NULL) return NULL;
  memset(node, 0, sizeof(*node));
  node->kind = ANL_SEXPR_LIST;
  node->span = span;
  node->as.list.items = copy;
  node->as.list.len = len;
  for (size_t i = 0; i < len; ++i) copy[i] = (anl_sexpr *)items[i];
  return node;
}

static bool gen_compact_text(anl_gen_ctx *g, anl_buf *buf,
                             const anl_sexpr *e) {
  if (e == NULL) return true;
  if (is_atom(e)) {
    if (!anl_buf_append(buf, e->as.atom.data, e->as.atom.len)) {
      g->oom = true;
      g->failed = true;
      return false;
    }
    return true;
  }
  if (is_string(e)) {
    if (!anl_buf_append_byte(buf, '"') ||
        !anl_buf_append(buf, e->as.string.data, e->as.string.len) ||
        !anl_buf_append_byte(buf, '"')) {
      g->oom = true;
      g->failed = true;
      return false;
    }
    return true;
  }
  if (!is_list(e)) return true;
  if (!anl_buf_append_byte(buf, '(')) {
    g->oom = true;
    g->failed = true;
    return false;
  }
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (i > 0u && !anl_buf_append_byte(buf, ' ')) {
      g->oom = true;
      g->failed = true;
      return false;
    }
    if (!gen_compact_text(g, buf, e->as.list.items[i])) return false;
  }
  if (!anl_buf_append_byte(buf, ')')) {
    g->oom = true;
    g->failed = true;
    return false;
  }
  return true;
}

static bool gen_append_decimal(anl_gen_ctx *g, anl_buf *buf, size_t value) {
  char tmp[32];
  int n = snprintf(tmp, sizeof(tmp), "%zu", value);
  if (n < 0 || (size_t)n >= sizeof(tmp)) {
    g->oom = true;
    g->failed = true;
    return false;
  }
  if (!anl_buf_append(buf, tmp, (size_t)n)) {
    g->oom = true;
    g->failed = true;
    return false;
  }
  return true;
}

static bool gen_encode_component(anl_gen_ctx *g, anl_buf *buf,
                                 const char *data, size_t len) {
  if (!gen_append_decimal(g, buf, len) || !anl_buf_append_byte(buf, '_')) {
    g->oom = true;
    g->failed = true;
    return false;
  }
  for (size_t i = 0; i < len; ++i) {
    unsigned char c = (unsigned char)data[i];
    bool alnum = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') ||
                 (c >= 'A' && c <= 'Z');
    if (alnum) {
      if (!anl_buf_append_byte(buf, c)) {
        g->oom = true;
        g->failed = true;
        return false;
      }
    } else {
      char hex[4];
      int n = snprintf(hex, sizeof(hex), "_%02X", (unsigned)c);
      if (n != 3 || !anl_buf_append(buf, hex, 3u)) {
        g->oom = true;
        g->failed = true;
        return false;
      }
    }
  }
  return true;
}

static bool gen_atom_is_name(const anl_sexpr *atom, const char *data,
                             size_t len) {
  return is_atom(atom) && atom->as.atom.len == len &&
         memcmp(atom->as.atom.data, data, len) == 0;
}

static const anl_gen_type_tpl *gen_find_type_tpl(anl_gen_ctx *g,
                                                 const anl_sexpr *name) {
  for (size_t i = 0; i < g->type_tpl_count; ++i) {
    if (atoms_equal(g->type_tpls[i].name, name)) return &g->type_tpls[i];
  }
  return NULL;
}

static const anl_gen_fn_tpl *gen_find_fn_tpl(anl_gen_ctx *g,
                                             const anl_sexpr *name) {
  for (size_t i = 0; i < g->fn_tpl_count; ++i) {
    if (atoms_equal(g->fn_tpls[i].name, name)) return &g->fn_tpls[i];
  }
  return NULL;
}

static const anl_sexpr *gen_find_non_generic_type(anl_gen_ctx *g,
                                                  const anl_sexpr *name) {
  if (g->module->types == NULL || !is_atom(name)) return NULL;
  const anl_sexpr *section = g->module->types;
  for (size_t i = 1; i < section->as.list.len; ++i) {
    const anl_sexpr *decl = section->as.list.items[i];
    if (!is_form(decl, "type") || decl->as.list.len < 3u) continue;
    if (decl_type_params_form_chk(decl) != NULL) continue;
    if (atoms_equal(decl->as.list.items[2], name)) return decl;
  }
  return NULL;
}

static bool gen_type_is_concrete(anl_gen_ctx *g, const anl_sexpr *name) {
  if (!is_atom(name)) return false;
  if (gen_find_non_generic_type(g, name) != NULL) return true;
  for (size_t i = 0; i < g->inst_count; ++i) {
    if (g->insts[i]->is_type && atoms_equal(g->insts[i]->name, name)) {
      return true;
    }
  }
  return false;
}

static const anl_sexpr *gen_find_non_generic_fn(anl_gen_ctx *g,
                                                const anl_sexpr *name) {
  const anl_sexpr *sections[2] = {g->module->imports, g->module->functions};
  for (size_t s = 0; s < 2u; ++s) {
    const anl_sexpr *section = sections[s];
    if (section == NULL) continue;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *fn = section->as.list.items[i];
      if (!is_form(fn, "fn") || fn->as.list.len < 2u) continue;
      if (fn_type_params_form_chk(fn) != NULL) continue;
      if (atoms_equal(fn->as.list.items[1], name)) return fn;
    }
  }
  return NULL;
}

static bool gen_collect_templates(anl_gen_ctx *g) {
  if (g->module->types != NULL) {
    const anl_sexpr *section = g->module->types;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *decl = section->as.list.items[i];
      if (!is_form(decl, "type") || decl->as.list.len < 3u) continue;
      const anl_sexpr *tp = decl_type_params_form_chk(decl);
      if (tp == NULL) continue;
      const anl_sexpr *inner = type_params_inner_chk(tp);
      if (!is_list(inner) || inner->as.list.len == 0u) {
        return gen_fail(g, tp, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "type-params must be (type-params (T ...))");
      }
      if (gen_find_type_tpl(g, decl->as.list.items[2]) != NULL) {
        return gen_fail_fmt(g, decl->as.list.items[2],
                            ANL_DIAG_DUPLICATE_NAME, "NAME",
                            "duplicate type name %.*s",
                            (int)decl->as.list.items[2]->as.atom.len,
                            decl->as.list.items[2]->as.atom.data);
      }
      if (!gen_reserve(g, (void **)&g->type_tpls, &g->type_tpl_cap,
                       g->type_tpl_count + 1u, sizeof(anl_gen_type_tpl),
                       _Alignof(anl_gen_type_tpl))) {
        return false;
      }
      anl_gen_type_tpl *slot = &g->type_tpls[g->type_tpl_count++];
      slot->decl = decl;
      slot->name = decl->as.list.items[2];
      slot->params_inner = inner;
      g->any_generic = true;
    }
  }
  const anl_sexpr *sections[2] = {g->module->imports, g->module->functions};
  for (size_t s = 0; s < 2u; ++s) {
    const anl_sexpr *section = sections[s];
    if (section == NULL) continue;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *fn = section->as.list.items[i];
      if (!is_form(fn, "fn") || fn->as.list.len < 2u) continue;
      const anl_sexpr *tp = fn_type_params_form_chk(fn);
      if (tp == NULL) continue;
      const anl_sexpr *inner = type_params_inner_chk(tp);
      if (!is_list(inner) || inner->as.list.len == 0u) {
        return gen_fail(g, tp, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "type-params must be (type-params (T ...))");
      }
      if (gen_find_fn_tpl(g, fn->as.list.items[1]) != NULL) {
        return gen_fail_fmt(g, fn->as.list.items[1],
                            ANL_DIAG_DUPLICATE_NAME, "NAME",
                            "duplicate function name %.*s",
                            (int)fn->as.list.items[1]->as.atom.len,
                            fn->as.list.items[1]->as.atom.data);
      }
      if (!gen_reserve(g, (void **)&g->fn_tpls, &g->fn_tpl_cap,
                       g->fn_tpl_count + 1u, sizeof(anl_gen_fn_tpl),
                       _Alignof(anl_gen_fn_tpl))) {
        return false;
      }
      anl_gen_fn_tpl *slot = &g->fn_tpls[g->fn_tpl_count++];
      slot->decl = fn;
      slot->name = fn->as.list.items[1];
      slot->params_inner = inner;
      g->any_generic = true;
    }
  }
  return true;
}

static bool gen_local_add(anl_gen_ctx *g, const anl_sexpr *name,
                          const anl_sexpr *type) {
  if (!gen_reserve(g, (void **)&g->locals, &g->local_cap,
                   g->local_count + 1u, sizeof(anl_gen_local),
                   _Alignof(anl_gen_local))) {
    return false;
  }
  g->locals[g->local_count].name = name;
  g->locals[g->local_count].type = type;
  g->local_count += 1u;
  return true;
}

static const anl_sexpr *gen_find_field_type(anl_gen_ctx *g,
                                            const anl_sexpr *type,
                                            const anl_sexpr *field_name);
static const anl_sexpr *gen_find_enum_field_type(anl_gen_ctx *g,
                                                 const anl_sexpr *type,
                                                 const anl_sexpr *variant_name,
                                                 const anl_sexpr *field_name);

static const anl_sexpr *gen_local_type_named(anl_gen_ctx *g,
                                             const char *data, size_t len) {
  for (size_t i = g->local_count; i > 0u; --i) {
    const anl_sexpr *name = g->locals[i - 1u].name;
    if (is_atom(name) && name->as.atom.len == len &&
        memcmp(name->as.atom.data, data, len) == 0) {
      return g->locals[i - 1u].type;
    }
  }
  return NULL;
}

static const anl_sexpr *gen_place_type(anl_gen_ctx *g,
                                       const anl_sexpr *place);

static const anl_sexpr *gen_pointee_type(const anl_sexpr *t) {
  if (!is_list(t) || t->as.list.len == 0u || !is_atom(t->as.list.items[0])) {
    return NULL;
  }
  const anl_sexpr *head = t->as.list.items[0];
  if ((atom_is(head, "ref") || atom_is(head, "ref-mut") ||
       atom_is(head, "slice") || atom_is(head, "slice-mut")) &&
      t->as.list.len == 3u) {
    return t->as.list.items[2];
  }
  if ((atom_is(head, "own") || atom_is(head, "shared") ||
       atom_is(head, "ptr") || atom_is(head, "ptr-mut")) &&
      t->as.list.len == 2u) {
    return t->as.list.items[1];
  }
  return NULL;
}

static bool gen_concrete_type_is_copy(const anl_sexpr *t) {
  if (is_atom(t)) {
    if (atom_is(t, "unit") || atom_is(t, "bool") || atom_is(t, "string") ||
        atom_is(t, "u8x16") || atom_is(t, "u8x32")) {
      return true;
    }
    if (t->as.atom.len >= 2u &&
        (t->as.atom.data[0] == 'i' || t->as.atom.data[0] == 'u' ||
         t->as.atom.data[0] == 'f')) {
      bool digits = true;
      for (size_t i = 1u; i < t->as.atom.len; ++i) {
        char c = t->as.atom.data[i];
        if (c < '0' || c > '9') {
          digits = false;
          break;
        }
      }
      if (digits) return true;
    }
    return false;
  }
  if (!is_list(t) || t->as.list.len == 0u || !is_atom(t->as.list.items[0])) {
    return false;
  }
  const anl_sexpr *head = t->as.list.items[0];
  if (atom_is(head, "fn") && t->as.list.len == 5u &&
      is_form(t->as.list.items[4], "method") &&
      t->as.list.items[4]->as.list.len >= 2u &&
      atom_is(t->as.list.items[4]->as.list.items[1], "linear")) {
    return false;
  }
  return atom_is(head, "fn") || atom_is(head, "ref") ||
         atom_is(head, "slice") || atom_is(head, "ptr") ||
         atom_is(head, "ptr-mut") || atom_is(head, "rawptr") ||
         atom_is(head, "rawptr-mut");
}

static const anl_sexpr *gen_place_type(anl_gen_ctx *g,
                                       const anl_sexpr *place) {
  if (is_atom(place) && place->as.atom.len > 1u &&
      place->as.atom.data[0] == '$') {
    return gen_local_type_named(g, place->as.atom.data + 1u,
                                place->as.atom.len - 1u);
  }
  if (is_atom(place) && place->as.atom.len > 1u &&
      place->as.atom.data[0] == '%') {
    for (size_t i = g->temp_type_count; i > 0u; --i) {
      if (atoms_equal(g->temp_types[i - 1u].name, place)) {
        return g->temp_types[i - 1u].type;
      }
    }
    return NULL;
  }
  if (is_form(place, "deref") && place->as.list.len == 2u) {
    const anl_sexpr *base = gen_place_type(g, place->as.list.items[1]);
    if (base == NULL) return NULL;
    return gen_pointee_type(base);
  }
  if (is_form(place, "field") && place->as.list.len == 3u) {
    const anl_sexpr *base = gen_place_type(g, place->as.list.items[1]);
    if (base == NULL) return NULL;
    return gen_find_field_type(g, base, place->as.list.items[2]);
  }
  if (is_form(place, "variant") && place->as.list.len == 4u) {
    const anl_sexpr *base = gen_place_type(g, place->as.list.items[1]);
    if (base == NULL) return NULL;
    return gen_find_enum_field_type(g, base, place->as.list.items[2],
                                    place->as.list.items[3]);
  }
  if (is_form(place, "result.ok-place") && place->as.list.len == 2u) {
    const anl_sexpr *base = gen_place_type(g, place->as.list.items[1]);
    if (base == NULL) return NULL;
    if (is_list(base) && base->as.list.len == 2u &&
        atom_is(base->as.list.items[0], "result")) {
      return base->as.list.items[1];
    }
    return NULL;
  }
  return NULL;
}

static const anl_sexpr *gen_find_field_type(anl_gen_ctx *g,
                                            const anl_sexpr *type,
                                            const anl_sexpr *field_name) {
  if (!is_atom(type) || !is_atom(field_name)) return NULL;
  const anl_sexpr *decl =
      anl_layout_find_type_decl(g->layout_list, type);
  if (decl == NULL || decl->as.list.len < 3u) return NULL;
  for (size_t i = 3u; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (is_form(field, "field") && field->as.list.len == 3u &&
        atoms_equal(field->as.list.items[1], field_name)) {
      return field->as.list.items[2];
    }
  }
  return NULL;
}

static const anl_sexpr *gen_find_enum_field_type(anl_gen_ctx *g,
                                                 const anl_sexpr *type,
                                                 const anl_sexpr *variant_name,
                                                 const anl_sexpr *field_name) {
  if (!is_atom(type) || !is_atom(variant_name) || !is_atom(field_name)) {
    return NULL;
  }
  const anl_sexpr *decl =
      anl_layout_find_type_decl(g->layout_list, type);
  if (decl == NULL || decl->as.list.len < 3u) return NULL;
  for (size_t i = 3u; i < decl->as.list.len; ++i) {
    const anl_sexpr *variant = decl->as.list.items[i];
    if (!is_form(variant, "variant") || variant->as.list.len < 2u ||
        !atoms_equal(variant->as.list.items[1], variant_name)) {
      continue;
    }
    for (size_t j = 2u; j < variant->as.list.len; ++j) {
      const anl_sexpr *field = variant->as.list.items[j];
      if (is_form(field, "field") && field->as.list.len == 3u &&
          atoms_equal(field->as.list.items[1], field_name)) {
        return field->as.list.items[2];
      }
    }
  }
  return NULL;
}

static bool gen_add_layout_type(anl_gen_ctx *g, const anl_sexpr *decl) {
  if (!gen_reserve(g, (void **)&g->layout_items, &g->layout_cap,
                   g->layout_count + 1u, sizeof(anl_sexpr *),
                   _Alignof(anl_sexpr *))) {
    return false;
  }
  g->layout_items[g->layout_count++] = (anl_sexpr *)decl;
  g->layout_list->as.list.items = g->layout_items;
  g->layout_list->as.list.len = g->layout_count;
  return true;
}

static bool gen_append_type_decl(anl_gen_ctx *g, anl_sexpr ***list,
                                 size_t *count, size_t *cap,
                                 const anl_sexpr *decl) {
  if (!gen_reserve(g, (void **)list, cap, *count + 1u, sizeof(anl_sexpr *),
                   _Alignof(anl_sexpr *))) {
    return false;
  }
  (*list)[(*count)++] = (anl_sexpr *)decl;
  return true;
}

static bool gen_sat_add(size_t a, size_t b, size_t *out) {
  if (a > SIZE_MAX - b) {
    *out = SIZE_MAX;
    return true;
  }
  *out = a + b;
  return true;
}

static const anl_gen_instance *gen_find_type_instance_atom(
    anl_gen_ctx *g, const anl_sexpr *name) {
  if (!is_atom(name)) return NULL;
  for (size_t i = 0; i < g->inst_count; ++i) {
    if (g->insts[i]->is_type && atoms_equal(g->insts[i]->name, name)) {
      return g->insts[i];
    }
  }
  return NULL;
}

static bool gen_canonical_type_text(anl_gen_ctx *g, anl_buf *buf,
                                    const anl_sexpr *e);

static bool gen_type_size(anl_gen_ctx *g, const anl_sexpr *t, size_t depth,
                          size_t *out) {
  if (depth > 64u) {
    *out = 1u;
    return true;
  }
  if (is_atom(t)) {
    const anl_gen_instance *inst = gen_find_type_instance_atom(g, t);
    if (inst != NULL) {
      size_t total = 1u;
      for (size_t i = 0; i < inst->arg_count; ++i) {
        size_t part = 0;
        if (!gen_type_size(g, inst->args[i], depth + 1u, &part)) {
          return false;
        }
        gen_sat_add(total, part, &total);
      }
      *out = total;
      return true;
    }
    *out = 1u;
    return true;
  }
  if (!is_list(t)) {
    *out = 1u;
    return true;
  }
  if (t->as.list.len == 0u || !is_atom(t->as.list.items[0])) {
    *out = 1u;
    return true;
  }
  const anl_sexpr **items = (const anl_sexpr **)t->as.list.items;
  const size_t len = t->as.list.len;
  const anl_sexpr *head = items[0];
  size_t total = 1u;
  if (atom_is(head, "own") || atom_is(head, "shared") ||
      atom_is(head, "result") || atom_is(head, "ptr") ||
      atom_is(head, "ptr-mut") || atom_is(head, "rawptr") ||
      atom_is(head, "rawptr-mut") || atom_is(head, "ptr-const")) {
    if (len >= 2u) {
      size_t part = 0;
      if (!gen_type_size(g, items[1], depth + 1u, &part)) return false;
      gen_sat_add(total, part, &total);
    }
  } else if (atom_is(head, "array")) {
    if (len >= 2u) {
      size_t part = 0;
      if (!gen_type_size(g, items[1], depth + 1u, &part)) return false;
      gen_sat_add(total, part, &total);
    }
  } else if (atom_is(head, "ref") || atom_is(head, "ref-mut") ||
             atom_is(head, "slice") || atom_is(head, "slice-mut")) {
    if (len >= 3u) {
      size_t part = 0;
      if (!gen_type_size(g, items[2], depth + 1u, &part)) return false;
      gen_sat_add(total, part, &total);
    }
  } else if (atom_is(head, "fn")) {
    if (len >= 3u) {
      const anl_sexpr *params = items[1];
      if (is_form(params, "params")) {
        for (size_t i = 1; i < params->as.list.len; ++i) {
          size_t part = 0;
          if (!gen_type_size(g, params->as.list.items[i], depth + 1u,
                             &part)) {
            return false;
          }
          gen_sat_add(total, part, &total);
        }
      }
      const anl_sexpr *ret = items[2];
      if (is_form(ret, "ret") && ret->as.list.len == 2u) {
        size_t part = 0;
        if (!gen_type_size(g, ret->as.list.items[1], depth + 1u, &part)) {
          return false;
        }
        gen_sat_add(total, part, &total);
      }
    }
  } else if (atom_is(head, "ffi")) {
    /* FFI aggregate types are layout-level atoms for sizing purposes. */
  } else {
    for (size_t i = 1; i < len; ++i) {
      size_t part = 0;
      if (!gen_type_size(g, items[i], depth + 1u, &part)) return false;
      gen_sat_add(total, part, &total);
    }
  }
  *out = total;
  return true;
}

static bool gen_canonical_type_text(anl_gen_ctx *g, anl_buf *buf,
                                    const anl_sexpr *e) {
  if (e == NULL) return true;
  if (is_atom(e)) {
    const anl_gen_instance *inst = gen_find_type_instance_atom(g, e);
    if (inst != NULL) {
      if (!anl_buf_append_byte(buf, '(') ||
          !anl_buf_append(buf, inst->tpl_name->as.atom.data,
                          inst->tpl_name->as.atom.len)) {
        g->oom = true;
        g->failed = true;
        return false;
      }
      for (size_t i = 0; i < inst->arg_count; ++i) {
        if (!anl_buf_append_byte(buf, ' ') ||
            !gen_canonical_type_text(g, buf, inst->args[i])) {
          g->oom = true;
          g->failed = true;
          return false;
        }
      }
      if (!anl_buf_append_byte(buf, ')')) {
        g->oom = true;
        g->failed = true;
        return false;
      }
      return true;
    }
    if (!anl_buf_append(buf, e->as.atom.data, e->as.atom.len)) {
      g->oom = true;
      g->failed = true;
      return false;
    }
    return true;
  }
  if (is_string(e)) {
    if (!anl_buf_append_byte(buf, '"') ||
        !anl_buf_append(buf, e->as.string.data, e->as.string.len) ||
        !anl_buf_append_byte(buf, '"')) {
      g->oom = true;
      g->failed = true;
      return false;
    }
    return true;
  }
  if (!is_list(e)) return true;
  if (!anl_buf_append_byte(buf, '(')) {
    g->oom = true;
    g->failed = true;
    return false;
  }
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (i > 0u && !anl_buf_append_byte(buf, ' ')) {
      g->oom = true;
      g->failed = true;
      return false;
    }
    if (!gen_canonical_type_text(g, buf, e->as.list.items[i])) return false;
  }
  if (!anl_buf_append_byte(buf, ')')) {
    g->oom = true;
    g->failed = true;
    return false;
  }
  return true;
}

static bool gen_canonical_type_key(anl_gen_ctx *g, const anl_sexpr *t,
                                   char **out, size_t *out_len) {
  anl_buf buf;
  anl_buf_init(&buf);
  if (!gen_canonical_type_text(g, &buf, t)) {
    anl_buf_free(&buf);
    return false;
  }
  char *key = gen_buf_finish(g, &buf, out_len);
  if (key == NULL) return false;
  *out = key;
  return true;
}

static bool gen_effect_mask_of(const anl_sexpr *effects, unsigned *out) {
  *out = 0u;
  if (!is_form(effects, "effects")) return false;
  unsigned mask = 0u;
  for (size_t i = 1; i < effects->as.list.len; ++i) {
    const anl_sexpr *eff = effects->as.list.items[i];
    unsigned bit = 0u;
    if (atom_is(eff, "io")) bit = 1u << 0;
    else if (atom_is(eff, "alloc")) bit = 1u << 1;
    else if (atom_is(eff, "abort")) bit = 1u << 2;
    else if (atom_is(eff, "task")) bit = 1u << 3;
    else return false;
    if ((mask & bit) != 0u) return false;
    mask |= bit;
  }
  *out = mask;
  return true;
}

static const anl_sexpr *gen_trait_find_method(const anl_sexpr *trait,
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

static const anl_sexpr *gen_trait_find_assoc_decl(const anl_sexpr *trait,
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

static size_t gen_trait_assoc_arity(const anl_sexpr *decl) {
  if (!is_list(decl) || decl->as.list.len < 4u) return 0u;
  const anl_sexpr *form = decl->as.list.items[3];
  if (!is_form(form, "type-params") || form->as.list.len != 2u) return 0u;
  const anl_sexpr *inner = form->as.list.items[1];
  return is_list(inner) ? inner->as.list.len : 0u;
}

static const anl_gen_assoc_binding *gen_impl_assoc_binding_entry(
    const anl_gen_impl *impl, const anl_sexpr *name) {
  if (impl == NULL || !is_atom(name)) return NULL;
  for (size_t i = 0; i < impl->assoc_count; ++i) {
    if (atoms_equal(impl->assoc[i].name, name)) return &impl->assoc[i];
  }
  return NULL;
}

static const anl_sexpr *gen_trait_find_assoc_const_decl(
    const anl_sexpr *trait, const anl_sexpr *name) {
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

static const anl_gen_assoc_const_binding *gen_impl_assoc_const_binding(
    const anl_gen_impl *impl, const anl_sexpr *name) {
  if (impl == NULL || !is_atom(name)) return NULL;
  for (size_t i = 0; i < impl->assoc_const_count; ++i) {
    if (atoms_equal(impl->assoc_consts[i].name, name)) {
      return &impl->assoc_consts[i];
    }
  }
  return NULL;
}

static bool gen_int_scalar_type_info(const anl_sexpr *t, unsigned *bits,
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

static bool gen_parse_assoc_int_literal(const anl_sexpr *lit, unsigned bits,
                                        bool is_signed) {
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
    return negative ? magnitude <= min_mag : magnitude <= min_mag - 1u;
  }
  if (negative) return false;
  uint64_t max_mag = bits == 64u ? UINT64_MAX
                                 : (((uint64_t)1u << bits) - 1u);
  return magnitude <= max_mag;
}

static const anl_sexpr *gen_assoc_const_literal_node(const anl_sexpr *type,
                                                     const anl_sexpr *value,
                                                     bool *ok) {
  *ok = false;
  if (!is_atom(type)) return NULL;
  unsigned bits = 0;
  bool is_signed = false;
  if (!gen_int_scalar_type_info(type, &bits, &is_signed)) return NULL;
  const anl_sexpr *lit = NULL;
  if (is_atom(value)) {
    lit = value;
  } else if (is_form(value, "const") && value->as.list.len == 3u &&
             is_atom(value->as.list.items[1]) &&
             is_atom(value->as.list.items[2]) &&
             atoms_equal(value->as.list.items[1], type)) {
    lit = value->as.list.items[2];
  }
  if (lit == NULL || !gen_parse_assoc_int_literal(lit, bits, is_signed)) {
    return NULL;
  }
  *ok = true;
  return lit;
}

static const anl_sexpr *gen_subst_params_expr(anl_gen_ctx *g,
                                              const anl_sexpr *t,
                                              const anl_sexpr *params_inner,
                                              const anl_sexpr **args,
                                              size_t arg_count) {
  if (t == NULL || !is_list(params_inner)) return t;
  if (is_atom(t)) {
    for (size_t i = 0; i < params_inner->as.list.len && i < arg_count; ++i) {
      if (atoms_equal(params_inner->as.list.items[i], t)) return args[i];
    }
    return t;
  }
  if (!is_list(t)) return t;
  const anl_sexpr **items = NULL;
  bool changed = false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    const anl_sexpr *sub = gen_subst_params_expr(g, t->as.list.items[i],
                                                 params_inner, args,
                                                 arg_count);
    if (g->failed || g->oom) return NULL;
    if (sub == NULL) return NULL;
    if (items == NULL && sub != t->as.list.items[i]) {
      items = (const anl_sexpr **)gen_alloc(
          g, t->as.list.len * sizeof(anl_sexpr *),
          _Alignof(anl_sexpr *));
      if (items == NULL) return NULL;
      for (size_t j = 0; j < i; ++j) items[j] = t->as.list.items[j];
      changed = true;
    }
    if (items != NULL) items[i] = sub;
  }
  if (!changed) return t;
  anl_sexpr *node = gen_new_list(g, items, t->as.list.len, t->span);
  return node;
}

static const anl_sexpr *gen_apply_assoc_binding(
    anl_gen_ctx *g, const anl_gen_assoc_binding *binding,
    const anl_sexpr *const *args, size_t arg_count) {
  if (binding == NULL) return NULL;
  if (binding->arity != arg_count) return NULL;
  if (arg_count == 0u) return binding->type;
  if (binding->params_inner == NULL) return NULL;
  return gen_subst_params_expr(g, binding->type, binding->params_inner,
                               (const anl_sexpr **)args, arg_count);
}

static const anl_sexpr *gen_find_trait_decl(anl_gen_ctx *g,
                                            const anl_sexpr *name) {
  if (!is_atom(name)) return NULL;
  for (size_t i = 0; i < g->trait_decl_count; ++i) {
    const anl_sexpr *decl = g->trait_decls[i];
    if (is_list(decl) && decl->as.list.len >= 3u &&
        atoms_equal(decl->as.list.items[1], name)) {
      return decl;
    }
  }
  return NULL;
}

static bool gen_trait_super_clause_item(const anl_sexpr *item) {
  return is_form(item, "supertrait") || is_form(item, "supertraits");
}

static bool gen_trait_append_direct_supertraits(anl_gen_ctx *g,
                                                const anl_sexpr *decl,
                                                const anl_sexpr **queue,
                                                size_t *tail, size_t cap) {
  if (!is_list(decl)) return true;
  for (size_t i = 2; i < decl->as.list.len; ++i) {
    const anl_sexpr *item = decl->as.list.items[i];
    if (!gen_trait_super_clause_item(item)) continue;
    for (size_t j = 1; j < item->as.list.len; ++j) {
      const anl_sexpr *sup = item->as.list.items[j];
      if (!is_atom(sup)) continue;
      if (*tail >= cap) {
        return gen_fail(g, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "too many supertraits");
      }
      queue[(*tail)++] = sup;
    }
  }
  return true;
}

static bool gen_trait_collect_supertraits(anl_gen_ctx *g,
                                          const anl_sexpr *trait,
                                          const anl_sexpr **out, size_t cap,
                                          size_t *out_count) {
  size_t count = 0;
  if (!is_list(trait)) {
    *out_count = 0;
    return true;
  }
  for (size_t i = 2; i < trait->as.list.len; ++i) {
    const anl_sexpr *item = trait->as.list.items[i];
    if (!gen_trait_super_clause_item(item)) continue;
    if (item->as.list.len < 2u) {
      return gen_fail(g, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "supertrait clause must list trait names");
    }
    for (size_t j = 1; j < item->as.list.len; ++j) {
      const anl_sexpr *sup = item->as.list.items[j];
      if (!is_atom(sup)) {
        return gen_fail(g, sup, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "supertrait clause must list trait names");
      }
      if (count >= cap) {
        return gen_fail(g, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "too many supertraits");
      }
      out[count++] = sup;
    }
  }
  *out_count = count;
  return true;
}

static bool gen_trait_supertrait_reaches(anl_gen_ctx *g,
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
  const anl_sexpr *trait = gen_find_trait_decl(g, current);
  if (trait == NULL) return false;
  visited[(*visited_count)++] = current;
  for (size_t i = 2; i < trait->as.list.len; ++i) {
    const anl_sexpr *item = trait->as.list.items[i];
    if (!gen_trait_super_clause_item(item)) continue;
    for (size_t j = 1; j < item->as.list.len; ++j) {
      const anl_sexpr *sup = item->as.list.items[j];
      if (!is_atom(sup)) continue;
      if (gen_trait_supertrait_reaches(g, sup, target, visited,
                                       visited_count)) {
        return true;
      }
    }
  }
  return false;
}

static bool gen_trait_extends_or_equals(anl_gen_ctx *g,
                                        const anl_sexpr *from,
                                        const anl_sexpr *to) {
  if (!is_atom(from) || !is_atom(to)) return false;
  if (atoms_equal(from, to)) return true;
  const anl_sexpr *visited[256];
  size_t visited_count = 0;
  return gen_trait_supertrait_reaches(g, from, to, visited, &visited_count);
}

static bool gen_trait_collect_transitive_supertraits(
    anl_gen_ctx *g, const anl_sexpr *trait_name, const anl_sexpr **out,
    size_t cap, size_t *out_count) {
  *out_count = 0;
  const anl_sexpr *decl = gen_find_trait_decl(g, trait_name);
  if (decl == NULL) return true;
  const anl_sexpr *queue[1024];
  size_t head = 0;
  size_t tail = 0;
  const anl_sexpr *seen[256];
  size_t seen_count = 0;
  if (!gen_trait_append_direct_supertraits(g, decl, queue, &tail, 1024u)) {
    return false;
  }
  while (head < tail) {
    const anl_sexpr *cur = queue[head++];
    bool already = false;
    for (size_t i = 0; i < seen_count; ++i) {
      if (atoms_equal(seen[i], cur)) {
        already = true;
        break;
      }
    }
    if (already) continue;
    if (seen_count >= cap) {
      return gen_fail(g, decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "too many supertraits");
    }
    out[seen_count] = cur;
    seen[seen_count++] = cur;
    const anl_sexpr *sub = gen_find_trait_decl(g, cur);
    if (sub == NULL) continue;
    if (!gen_trait_append_direct_supertraits(g, sub, queue, &tail, 1024u)) {
      return false;
    }
  }
  *out_count = seen_count;
  return true;
}

static bool gen_validate_traits(anl_gen_ctx *g) {
  for (size_t i = 0; i < g->trait_decl_count; ++i) {
    const anl_sexpr *decl = g->trait_decls[i];
    const anl_sexpr *name = decl->as.list.items[1];
    const anl_sexpr *supers[64];
    size_t super_count = 0;
    if (!gen_trait_collect_supertraits(g, decl, supers, 64u, &super_count)) {
      return false;
    }
    for (size_t k = 0; k < super_count; ++k) {
      const anl_sexpr *sup = supers[k];
      if (gen_find_trait_decl(g, sup) == NULL) {
        return gen_fail_fmt(g, sup, ANL_DIAG_UNKNOWN_NAME, "NAME",
                            "unknown trait %.*s",
                            (int)sup->as.atom.len, sup->as.atom.data);
      }
      for (size_t q = 0; q < k; ++q) {
        if (atoms_equal(supers[q], sup)) {
          return gen_fail_fmt(g, sup, ANL_DIAG_DUPLICATE_NAME, "NAME",
                              "duplicate supertrait %.*s",
                              (int)sup->as.atom.len, sup->as.atom.data);
        }
      }
    }
    for (size_t k = 0; k < super_count; ++k) {
      const anl_sexpr *visited[256];
      size_t visited_count = 0;
      if (gen_trait_supertrait_reaches(g, supers[k], name, visited,
                                       &visited_count)) {
        return gen_fail_fmt(g, decl, ANL_DIAG_E_TRAIT_BOUND, "TYPE",
                            "cyclic supertrait relationship involving trait %.*s",
                            (int)name->as.atom.len, name->as.atom.data);
      }
    }
  }
  return true;
}

static bool gen_impl_region_index(const anl_sexpr *regions,
                                  const anl_sexpr *name, size_t *out) {
  if (regions == NULL || !is_atom(name)) return false;
  for (size_t i = 1; i < regions->as.list.len; ++i) {
    if (atoms_equal(regions->as.list.items[i], name)) {
      *out = i;
      return true;
    }
  }
  return false;
}

static bool gen_type_keys_equal(anl_gen_ctx *g, const anl_sexpr *a,
                                const anl_sexpr *b, bool *equal);

static bool gen_impl_pattern_matches(anl_gen_ctx *g,
                                     const anl_gen_impl *impl,
                                     const anl_sexpr *concrete,
                                     const anl_sexpr ***out_args,
                                     size_t *out_arg_count, bool *matched);

static bool gen_transform_trait_type_depth(
    anl_gen_ctx *g, const anl_sexpr *t, const anl_sexpr *trait_decl,
    const anl_sexpr *trait_name, const anl_gen_impl *impl,
    const anl_sexpr *target, const anl_sexpr *trait_regions,
    const anl_sexpr *impl_regions, size_t depth, const anl_sexpr **out);

static bool gen_find_assoc_impl_matching(anl_gen_ctx *g,
                                         const anl_sexpr *trait_name,
                                         const anl_sexpr *target,
                                         const anl_gen_impl **out_impl,
                                         const anl_sexpr ***out_args,
                                         size_t *out_arg_count) {
  *out_impl = NULL;
  if (out_args != NULL) *out_args = NULL;
  if (out_arg_count != NULL) *out_arg_count = 0u;
  char *target_key = NULL;
  size_t target_key_len = 0u;
  if (!gen_canonical_type_key(g, target, &target_key, &target_key_len)) {
    return false;
  }
  for (size_t i = 0; i < g->impl_count; ++i) {
    const anl_gen_impl *impl = &g->impls[i];
    if (!atoms_equal(impl->trait_name, trait_name)) continue;
    if (!impl->is_template) {
      if (impl->type_key_len == target_key_len &&
          memcmp(impl->type_key, target_key, target_key_len) == 0) {
        *out_impl = impl;
        return true;
      }
      continue;
    }
    const anl_sexpr **margs = NULL;
    size_t mcount = 0u;
    bool matched = false;
    if (!gen_impl_pattern_matches(g, impl, target, &margs, &mcount,
                                  &matched)) {
      return false;
    }
    if (matched) {
      *out_impl = impl;
      if (out_args != NULL) *out_args = margs;
      if (out_arg_count != NULL) *out_arg_count = mcount;
      return true;
    }
  }
  /* Parent impls declared after the child impl are not in g->impls yet
   * during per-impl signature validation; build a temporary view directly
   * from the module declaration so resolution stays order-independent. */
  if (g->module->impls != NULL) {
    const anl_sexpr *section = g->module->impls;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *decl = section->as.list.items[i];
      if (!is_form(decl, "impl") || decl->as.list.len < 3u) continue;
      const anl_sexpr **items = (const anl_sexpr **)decl->as.list.items;
      const size_t len = decl->as.list.len;
      size_t pos = 1u;
      const anl_sexpr *tp_inner = NULL;
      if (pos < len && is_form(items[pos], "type-params")) {
        tp_inner = type_params_inner_chk(items[pos]);
        pos += 1u;
      }
      if (pos < len && (is_form(items[pos], "bounds") ||
                        is_form(items[pos], "where"))) {
        pos += 1u;
      }
      if (pos + 2u > len || !is_atom(items[pos])) continue;
      const anl_sexpr *tname = items[pos];
      const anl_sexpr *tgt = items[pos + 1u];
      if (!is_list(tp_inner) && tp_inner != NULL) continue;
      if (!atoms_equal(tname, trait_name)) continue;
      bool matched = false;
      const anl_sexpr **margs = NULL;
      size_t mcount = 0u;
      if (tp_inner == NULL) {
        char *decl_key = NULL;
        size_t decl_key_len = 0u;
        if (!gen_canonical_type_key(g, tgt, &decl_key, &decl_key_len)) {
          return false;
        }
        matched = decl_key_len == target_key_len &&
                  memcmp(decl_key, target_key, decl_key_len) == 0;
      } else {
        anl_gen_impl probe;
        memset(&probe, 0, sizeof(probe));
        probe.trait_name = tname;
        probe.target = tgt;
        probe.type_params_inner = tp_inner;
        probe.is_template = true;
        if (!gen_impl_pattern_matches(g, &probe, target, &margs, &mcount,
                                      &matched)) {
          return false;
        }
      }
      if (!matched) continue;
      size_t assoc_count = 0u;
      for (size_t j = pos + 2u; j < len; ++j) {
        const anl_sexpr *item = items[j];
        if (!is_form(item, "assoc") || item->as.list.len < 2u ||
            !is_atom(item->as.list.items[1]) ||
            !atom_is(item->as.list.items[1], "type") ||
            item->as.list.len < 4u || item->as.list.len > 5u) {
          continue;
        }
        assoc_count += 1u;
      }
      anl_gen_impl *view = (anl_gen_impl *)gen_alloc(
          g, sizeof(anl_gen_impl), _Alignof(anl_gen_impl));
      if (view == NULL) return false;
      memset(view, 0, sizeof(*view));
      view->decl = decl;
      view->trait_name = tname;
      view->target = tgt;
      view->type_params_inner = tp_inner;
      view->is_template = tp_inner != NULL;
      if (assoc_count > 0u) {
        anl_gen_assoc_binding *assoc =
            (anl_gen_assoc_binding *)gen_alloc(
                g, assoc_count * sizeof(anl_gen_assoc_binding),
                _Alignof(anl_gen_assoc_binding));
        if (assoc == NULL) return false;
        memset(assoc, 0, assoc_count * sizeof(anl_gen_assoc_binding));
        size_t at = 0u;
        for (size_t j = pos + 2u; j < len; ++j) {
          const anl_sexpr *item = items[j];
          if (!is_form(item, "assoc") || item->as.list.len < 2u ||
              !is_atom(item->as.list.items[1]) ||
              !atom_is(item->as.list.items[1], "type") ||
              item->as.list.len < 4u || item->as.list.len > 5u) {
            continue;
          }
          const anl_sexpr *params_inner = NULL;
          const anl_sexpr *btype = item->as.list.items[3];
          size_t arity = 0u;
          if (item->as.list.len == 5u) {
            params_inner = type_params_inner_chk(item->as.list.items[3]);
            if (!is_list(params_inner)) continue;
            arity = params_inner->as.list.len;
            btype = item->as.list.items[4];
          }
          if (tp_inner != NULL) {
            const anl_sexpr *sub = gen_subst_params_expr(
                g, btype, tp_inner, margs, mcount);
            if (sub == NULL) return false;
            btype = sub;
          }
          assoc[at].name = item->as.list.items[2];
          assoc[at].type = btype;
          assoc[at].params_inner = params_inner;
          assoc[at].arity = arity;
          at += 1u;
        }
        view->assoc = assoc;
        view->assoc_count = at;
      }
      view->type_params_inner = NULL;
      view->is_template = false;
      *out_impl = view;
      if (out_args != NULL) *out_args = NULL;
      if (out_arg_count != NULL) *out_arg_count = 0u;
      return true;
    }
  }
  return true;
}

/* Resolve a projection of a transitive supertrait during trait method
 * signature matching and default-body substitution. The parent GAT binding
 * always comes from the parent trait's own impl (possibly a generic impl
 * matched against the same Self target); it is never inherited from the
 * child impl. */
static bool gen_transform_supertrait_projection(
    anl_gen_ctx *g, const anl_sexpr *at, const anl_sexpr *pt_name,
    const anl_sexpr *item_name, const anl_sexpr *target,
    const anl_sexpr *const *args, size_t arity,
    const anl_sexpr *trait_regions, const anl_sexpr *impl_regions,
    size_t depth, const anl_sexpr **out, bool *resolved) {
  *resolved = false;
  const anl_sexpr *pt_decl = gen_find_trait_decl(g, pt_name);
  if (pt_decl == NULL) return true;
  const anl_sexpr *adecl = gen_trait_find_assoc_decl(pt_decl, item_name);
  if (adecl == NULL) return true;
  if (gen_trait_assoc_arity(adecl) != arity) return true;
  const anl_gen_impl *found = NULL;
  const anl_sexpr **match_args = NULL;
  size_t match_arg_count = 0u;
  if (!gen_find_assoc_impl_matching(g, pt_name, target, &found, &match_args,
                                    &match_arg_count)) {
    return false;
  }
  if (found == NULL) {
    char *target_key = NULL;
    size_t target_key_len = 0u;
    if (!gen_canonical_type_key(g, target, &target_key, &target_key_len)) {
      return false;
    }
    (void)target_key_len;
    return gen_fail_fmt(g, at, ANL_DIAG_E_TRAIT_BOUND, "TYPE",
                        "no impl of trait %.*s for type %s",
                        (int)pt_name->as.atom.len, pt_name->as.atom.data,
                        target_key);
  }
  anl_gen_impl view = *found;
  if (found->is_template) {
    if (found->assoc_count > 0u) {
      anl_gen_assoc_binding *eff = (anl_gen_assoc_binding *)gen_alloc(
          g, found->assoc_count * sizeof(anl_gen_assoc_binding),
          _Alignof(anl_gen_assoc_binding));
      if (eff == NULL) return false;
      memset(eff, 0, found->assoc_count * sizeof(anl_gen_assoc_binding));
      for (size_t i = 0; i < found->assoc_count; ++i) {
        eff[i] = found->assoc[i];
        if (found->type_params_inner != NULL) {
          const anl_sexpr *sub = gen_subst_params_expr(
              g, found->assoc[i].type, found->type_params_inner, match_args,
              match_arg_count);
          if (sub == NULL) return false;
          eff[i].type = sub;
        }
      }
      view.assoc = eff;
    }
    view.type_params_inner = NULL;
    view.is_template = false;
  }
  const anl_gen_assoc_binding *binding =
      gen_impl_assoc_binding_entry(&view, item_name);
  if (binding == NULL || binding->arity != arity) return true;
  const anl_sexpr *applied = gen_apply_assoc_binding(g, binding, args, arity);
  if (applied == NULL) return true;
  if (!gen_transform_trait_type_depth(g, applied, pt_decl, pt_name, &view,
                                      target, trait_regions, impl_regions,
                                      depth + 1u, out)) {
    return false;
  }
  *resolved = true;
  return true;
}

static bool gen_transform_trait_type_depth(
    anl_gen_ctx *g, const anl_sexpr *t, const anl_sexpr *trait_decl,
    const anl_sexpr *trait_name, const anl_gen_impl *impl,
    const anl_sexpr *target, const anl_sexpr *trait_regions,
    const anl_sexpr *impl_regions, size_t depth, const anl_sexpr **out) {
  if (t == NULL) {
    *out = NULL;
    return true;
  }
  if (depth > ANL_GEN_MAX_DEPTH) {
    return gen_fail(g, t, ANL_DIAG_E_TRAIT_BOUND, "TYPE",
                    "associated type projection depth limit (32) exceeded");
  }
  if (is_atom(t)) {
    if (atom_is(t, "Self")) {
      *out = target;
      return true;
    }
    if (trait_decl != NULL) {
      const anl_sexpr *decl = gen_trait_find_assoc_decl(trait_decl, t);
      if (decl != NULL) {
        const size_t arity = gen_trait_assoc_arity(decl);
        if (arity == 0u) {
          const anl_gen_assoc_binding *binding =
              gen_impl_assoc_binding_entry(impl, t);
          if (binding != NULL && binding->arity == 0u) {
            return gen_transform_trait_type_depth(
                g, binding->type, trait_decl, trait_name, impl, target,
                trait_regions, impl_regions, depth + 1u, out);
          }
          *out = t;
          return true;
        }
      }
    }
    *out = t;
    return true;
  }
  if (!is_list(t) || t->as.list.len == 0u) {
    *out = t;
    return true;
  }
  const anl_sexpr *head = t->as.list.items[0];
  if (is_atom(head) && atom_is(head, "assoc-type") &&
      t->as.list.len >= 4u && is_atom(t->as.list.items[1]) &&
      is_atom(t->as.list.items[2])) {
    const anl_sexpr *pt_name = t->as.list.items[1];
    const anl_sexpr *item_name = t->as.list.items[2];
    const anl_sexpr *self_t = NULL;
    if (!gen_transform_trait_type_depth(
            g, t->as.list.items[3], trait_decl, trait_name, impl, target,
            trait_regions, impl_regions, depth + 1u, &self_t)) {
      return false;
    }
    if (trait_decl != NULL && trait_name != NULL) {
      const bool pt_is_current =
          atoms_equal(pt_name, trait_decl->as.list.items[1]);
      const bool pt_is_supertrait =
          !pt_is_current && gen_find_trait_decl(g, pt_name) != NULL &&
          gen_trait_extends_or_equals(g, trait_name, pt_name);
      if (pt_is_current) {
        const anl_sexpr *decl = gen_trait_find_assoc_decl(trait_decl, item_name);
        if (decl != NULL) {
          const size_t arity = gen_trait_assoc_arity(decl);
          const size_t got = t->as.list.len - 4u;
          if (got == arity) {
            bool self_is_target = false;
            if (!gen_type_keys_equal(g, self_t, target, &self_is_target)) {
              return false;
            }
            if (self_is_target) {
              const anl_gen_assoc_binding *binding =
                  gen_impl_assoc_binding_entry(impl, item_name);
              if (binding != NULL && binding->arity == arity) {
                const anl_sexpr **args = NULL;
                if (arity > 0u) {
                  args = (const anl_sexpr **)gen_alloc(
                      g, arity * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
                  if (args == NULL) return false;
                  for (size_t i = 0; i < arity; ++i) {
                    if (!gen_transform_trait_type_depth(
                            g, t->as.list.items[4u + i], trait_decl,
                            trait_name, impl, target, trait_regions,
                            impl_regions, depth + 1u, &args[i])) {
                      return false;
                    }
                  }
                }
                const anl_sexpr *applied =
                    gen_apply_assoc_binding(g, binding, args, arity);
                if (applied == NULL) return false;
                return gen_transform_trait_type_depth(
                    g, applied, trait_decl, trait_name, impl, target,
                    trait_regions, impl_regions, depth + 1u, out);
              }
            }
          }
        }
      } else if (pt_is_supertrait) {
        const anl_sexpr *pt_decl = gen_find_trait_decl(g, pt_name);
        const anl_sexpr *decl =
            gen_trait_find_assoc_decl(pt_decl, item_name);
        if (decl != NULL) {
          const size_t arity = gen_trait_assoc_arity(decl);
          const size_t got = t->as.list.len - 4u;
          if (got == arity) {
            bool self_is_target = false;
            if (!gen_type_keys_equal(g, self_t, target, &self_is_target)) {
              return false;
            }
            if (self_is_target) {
              const anl_sexpr **args = NULL;
              if (arity > 0u) {
                args = (const anl_sexpr **)gen_alloc(
                    g, arity * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
                if (args == NULL) return false;
                for (size_t i = 0; i < arity; ++i) {
                  if (!gen_transform_trait_type_depth(
                          g, t->as.list.items[4u + i], trait_decl,
                          trait_name, impl, target, trait_regions,
                          impl_regions, depth + 1u, &args[i])) {
                    return false;
                  }
                }
              }
              const anl_sexpr *applied = NULL;
              bool resolved = false;
              if (!gen_transform_supertrait_projection(
                      g, t, pt_name, item_name, target, args, arity,
                      trait_regions, impl_regions, depth, &applied,
                      &resolved)) {
                return false;
              }
              if (resolved) {
                *out = applied;
                return true;
              }
            }
          }
        }
      }
    }
    const anl_sexpr **items = (const anl_sexpr **)gen_alloc(
        g, t->as.list.len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
    if (items == NULL) return false;
    items[0] = head;
    items[1] = pt_name;
    items[2] = item_name;
    items[3] = self_t;
    for (size_t i = 4u; i < t->as.list.len; ++i) {
      if (!gen_transform_trait_type_depth(
              g, t->as.list.items[i], trait_decl, trait_name, impl, target,
              trait_regions, impl_regions, depth + 1u, &items[i])) {
        return false;
      }
    }
    *out = gen_new_list(g, items, t->as.list.len, t->span);
    return *out != NULL;
  }
  if (is_atom(head) && trait_decl != NULL) {
    const anl_sexpr *decl = gen_trait_find_assoc_decl(trait_decl, head);
    if (decl != NULL) {
      const size_t arity = gen_trait_assoc_arity(decl);
      if (arity > 0u && t->as.list.len - 1u == arity) {
        const anl_gen_assoc_binding *binding =
            gen_impl_assoc_binding_entry(impl, head);
        if (binding != NULL && binding->arity == arity) {
          const anl_sexpr **args = (const anl_sexpr **)gen_alloc(
              g, arity * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
          if (args == NULL) return false;
          for (size_t i = 0; i < arity; ++i) {
            if (!gen_transform_trait_type_depth(
                    g, t->as.list.items[i + 1u], trait_decl, trait_name,
                    impl, target, trait_regions, impl_regions, depth + 1u,
                    &args[i])) {
              return false;
            }
          }
          const anl_sexpr *applied =
              gen_apply_assoc_binding(g, binding, args, arity);
          if (applied == NULL) return false;
          return gen_transform_trait_type_depth(
              g, applied, trait_decl, trait_name, impl, target, trait_regions,
              impl_regions, depth + 1u, out);
        }
      }
    }
  }
  if (t->as.list.len == 3u && is_atom(head) &&
      (atom_is(head, "ref") || atom_is(head, "ref-mut") ||
       atom_is(head, "slice") || atom_is(head, "slice-mut"))) {
    const anl_sexpr *region = t->as.list.items[1];
    size_t idx = 0;
    if (is_atom(region) &&
        gen_impl_region_index(trait_regions, region, &idx)) {
      if (impl_regions != NULL && idx < impl_regions->as.list.len) {
        region = impl_regions->as.list.items[idx];
      }
    }
    const anl_sexpr *inner = NULL;
    if (!gen_transform_trait_type_depth(
            g, t->as.list.items[2], trait_decl, trait_name, impl, target,
            trait_regions, impl_regions, depth + 1u, &inner)) {
      return false;
    }
    const anl_sexpr *parts[3] = {head, region, inner};
    *out = gen_new_list(g, parts, 3u, t->span);
    return *out != NULL;
  }
  const anl_sexpr **items = (const anl_sexpr **)gen_alloc(
      g, t->as.list.len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (items == NULL) return false;
  bool changed = false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    const anl_sexpr *sub = NULL;
    if (!gen_transform_trait_type_depth(
            g, t->as.list.items[i], trait_decl, trait_name, impl, target,
            trait_regions, impl_regions, depth + 1u, &sub)) {
      return false;
    }
    items[i] = sub;
    if (sub != t->as.list.items[i]) changed = true;
  }
  if (!changed) {
    *out = t;
    return true;
  }
  *out = gen_new_list(g, items, t->as.list.len, t->span);
  return *out != NULL;
}

static bool gen_transform_trait_type(anl_gen_ctx *g, const anl_sexpr *t,
                                     const anl_sexpr *trait_decl,
                                     const anl_gen_impl *impl,
                                     const anl_sexpr *target,
                                     const anl_sexpr *trait_regions,
                                     const anl_sexpr *impl_regions,
                                     const anl_sexpr **out) {
  const anl_sexpr *trait_name =
      is_list(trait_decl) && trait_decl->as.list.len >= 2u
          ? trait_decl->as.list.items[1] : NULL;
  return gen_transform_trait_type_depth(g, t, trait_decl, trait_name, impl,
                                        target, trait_regions, impl_regions,
                                        0u, out);
}

static bool gen_type_keys_equal(anl_gen_ctx *g, const anl_sexpr *a,
                                const anl_sexpr *b, bool *equal) {
  char *ka = NULL;
  char *kb = NULL;
  size_t la = 0;
  size_t lb = 0;
  if (!gen_canonical_type_key(g, a, &ka, &la) ||
      !gen_canonical_type_key(g, b, &kb, &lb)) {
    return false;
  }
  *equal = la == lb && memcmp(ka, kb, la) == 0;
  return true;
}

typedef struct gen_pat_binding {
  const anl_sexpr *param;
  const anl_sexpr *value;
} gen_pat_binding;

static bool gen_type_mentions_param_any(const anl_sexpr *t,
                                        const anl_sexpr *param) {
  if (t == NULL || param == NULL) return false;
  if (is_atom(t)) return atoms_equal(t, param);
  if (!is_list(t)) return false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (gen_type_mentions_param_any(t->as.list.items[i], param)) return true;
  }
  return false;
}

static bool gen_param_index(const anl_sexpr *params_inner,
                            const anl_sexpr *atom, size_t *out_idx) {
  if (!is_list(params_inner) || !is_atom(atom)) return false;
  for (size_t i = 0; i < params_inner->as.list.len; ++i) {
    if (atoms_equal(params_inner->as.list.items[i], atom)) {
      *out_idx = i;
      return true;
    }
  }
  return false;
}

static bool gen_pattern_bind_match(anl_gen_ctx *g, const anl_sexpr *pattern,
                                   const anl_sexpr *params_inner,
                                   const anl_sexpr *concrete,
                                   gen_pat_binding *binds, size_t bind_count) {
  if (is_atom(pattern)) {
    size_t idx = 0;
    if (gen_param_index(params_inner, pattern, &idx)) {
      if (idx >= bind_count) return false;
      if (binds[idx].value == NULL) {
        binds[idx].value = concrete;
        return true;
      }
      bool eq = false;
      if (!gen_type_keys_equal(g, binds[idx].value, concrete, &eq)) {
        return false;
      }
      return eq;
    }
    bool eq = false;
    if (!gen_type_keys_equal(g, pattern, concrete, &eq)) return false;
    return eq;
  }
  if (!is_list(pattern) || pattern->as.list.len < 2u ||
      !is_atom(pattern->as.list.items[0])) {
    return false;
  }
  const anl_sexpr *head = NULL;
  const anl_sexpr *const *args = NULL;
  size_t arg_count = 0u;
  if (is_list(concrete)) {
    if (concrete->as.list.len < 1u || !is_atom(concrete->as.list.items[0])) {
      return false;
    }
    head = concrete->as.list.items[0];
    args = (const anl_sexpr *const *)(concrete->as.list.items + 1u);
    arg_count = concrete->as.list.len - 1u;
  } else if (is_atom(concrete)) {
    const anl_gen_instance *inst = gen_find_type_instance_atom(g, concrete);
    if (inst == NULL) return false;
    head = inst->tpl_name;
    args = inst->args;
    arg_count = inst->arg_count;
  } else {
    return false;
  }
  if (!is_atom(head) || !atoms_equal(head, pattern->as.list.items[0])) {
    return false;
  }
  if (arg_count != pattern->as.list.len - 1u) return false;
  for (size_t i = 0; i < arg_count; ++i) {
    if (!gen_pattern_bind_match(g, pattern->as.list.items[i + 1u],
                                params_inner, args[i], binds, bind_count)) {
      return false;
    }
  }
  return true;
}

static bool gen_impl_pattern_matches(anl_gen_ctx *g,
                                     const anl_gen_impl *impl,
                                     const anl_sexpr *concrete,
                                     const anl_sexpr ***out_args,
                                     size_t *out_arg_count, bool *matched) {
  *matched = false;
  const anl_sexpr *params = impl->type_params_inner;
  if (!is_list(params)) return false;
  size_t count = params->as.list.len;
  gen_pat_binding *binds = (gen_pat_binding *)gen_alloc(
      g, (count > 0u ? count : 1u) * sizeof(gen_pat_binding),
      _Alignof(gen_pat_binding));
  if (binds == NULL) return false;
  memset(binds, 0, (count > 0u ? count : 1u) * sizeof(gen_pat_binding));
  for (size_t i = 0; i < count; ++i) {
    binds[i].param = params->as.list.items[i];
  }
  if (!gen_pattern_bind_match(g, impl->target, params, concrete, binds,
                              count)) {
    if (g->failed || g->oom) return false;
    return true;
  }
  const anl_sexpr **args = (const anl_sexpr **)gen_alloc(
      g, (count > 0u ? count : 1u) * sizeof(const anl_sexpr *),
      _Alignof(const anl_sexpr *));
  if (args == NULL) return false;
  for (size_t i = 0; i < count; ++i) {
    if (binds[i].value == NULL) return false;
    args[i] = binds[i].value;
  }
  *out_args = args;
  *out_arg_count = count;
  *matched = true;
  return true;
}

typedef struct gen_uterm {
  int side;
  const anl_sexpr *ast;
} gen_uterm;

typedef struct gen_ubind {
  int side;
  const anl_sexpr *var;
  gen_uterm val;
} gen_ubind;

static bool gen_term_is_var(gen_uterm t, const anl_sexpr *params_a,
                            const anl_sexpr *params_b) {
  size_t idx = 0;
  if (!is_atom(t.ast)) return false;
  if (t.side == 0) return gen_param_index(params_a, t.ast, &idx);
  if (t.side == 1) return gen_param_index(params_b, t.ast, &idx);
  return false;
}

static gen_uterm gen_u_deref(gen_uterm t, const anl_sexpr *params_a,
                             const anl_sexpr *params_b,
                             const gen_ubind *binds, size_t bind_count) {
  for (int guard = 0; guard < 64; ++guard) {
    if (!gen_term_is_var(t, params_a, params_b)) break;
    bool found = false;
    for (size_t i = 0; i < bind_count; ++i) {
      if (binds[i].side == t.side && atoms_equal(binds[i].var, t.ast)) {
        t = binds[i].val;
        found = true;
        break;
      }
    }
    if (!found) break;
  }
  return t;
}

static bool gen_u_occurs(gen_uterm t, int side, const anl_sexpr *var,
                         const anl_sexpr *params_a, const anl_sexpr *params_b,
                         const gen_ubind *binds, size_t bind_count,
                         int depth) {
  if (depth > 64) return true;
  t = gen_u_deref(t, params_a, params_b, binds, bind_count);
  if (gen_term_is_var(t, params_a, params_b)) {
    return t.side == side && atoms_equal(t.ast, var);
  }
  if (is_list(t.ast)) {
    for (size_t i = 0; i < t.ast->as.list.len; ++i) {
      gen_uterm child = {t.side, t.ast->as.list.items[i]};
      if (gen_u_occurs(child, side, var, params_a, params_b, binds,
                       bind_count, depth + 1)) {
        return true;
      }
    }
  }
  return false;
}

static bool gen_u_unify(anl_gen_ctx *g, gen_uterm a, gen_uterm b,
                        const anl_sexpr *params_a, const anl_sexpr *params_b,
                        gen_ubind *binds, size_t *bind_count,
                        size_t bind_cap) {
  (void)g;
  a = gen_u_deref(a, params_a, params_b, binds, *bind_count);
  b = gen_u_deref(b, params_a, params_b, binds, *bind_count);
  bool a_var = gen_term_is_var(a, params_a, params_b);
  bool b_var = gen_term_is_var(b, params_a, params_b);
  if (a_var && b_var) {
    if (a.side == b.side && atoms_equal(a.ast, b.ast)) return true;
    if (gen_u_occurs(b, a.side, a.ast, params_a, params_b, binds,
                     *bind_count, 0)) {
      return false;
    }
    if (*bind_count >= bind_cap) return false;
    binds[*bind_count].side = a.side;
    binds[*bind_count].var = a.ast;
    binds[*bind_count].val = b;
    *bind_count += 1u;
    return true;
  }
  if (a_var) {
    if (gen_u_occurs(b, a.side, a.ast, params_a, params_b, binds,
                     *bind_count, 0)) {
      return false;
    }
    if (*bind_count >= bind_cap) return false;
    binds[*bind_count].side = a.side;
    binds[*bind_count].var = a.ast;
    binds[*bind_count].val = b;
    *bind_count += 1u;
    return true;
  }
  if (b_var) {
    if (gen_u_occurs(a, b.side, b.ast, params_a, params_b, binds,
                     *bind_count, 0)) {
      return false;
    }
    if (*bind_count >= bind_cap) return false;
    binds[*bind_count].side = b.side;
    binds[*bind_count].var = b.ast;
    binds[*bind_count].val = a;
    *bind_count += 1u;
    return true;
  }
  if (is_list(a.ast) && is_list(b.ast)) {
    if (a.ast->as.list.len != b.ast->as.list.len) return false;
    for (size_t i = 0; i < a.ast->as.list.len; ++i) {
      gen_uterm ca = {a.side, a.ast->as.list.items[i]};
      gen_uterm cb = {b.side, b.ast->as.list.items[i]};
      if (!gen_u_unify(g, ca, cb, params_a, params_b, binds, bind_count,
                       bind_cap)) {
        return false;
      }
    }
    return true;
  }
  if (is_atom(a.ast) && is_atom(b.ast)) return atoms_equal(a.ast, b.ast);
  return false;
}

static bool gen_impl_patterns_overlap(anl_gen_ctx *g,
                                      const anl_gen_impl *a,
                                      const anl_gen_impl *b, bool *overlap) {
  const anl_sexpr *params_a = a->is_template ? a->type_params_inner : NULL;
  const anl_sexpr *params_b = b->is_template ? b->type_params_inner : NULL;
  size_t count_a = is_list(params_a) ? params_a->as.list.len : 0u;
  size_t count_b = is_list(params_b) ? params_b->as.list.len : 0u;
  size_t cap = count_a + count_b;
  if (cap == 0u) cap = 1u;
  gen_ubind *binds = (gen_ubind *)gen_alloc(
      g, cap * sizeof(gen_ubind), _Alignof(gen_ubind));
  if (binds == NULL) return false;
  memset(binds, 0, cap * sizeof(gen_ubind));
  size_t bind_count = 0u;
  gen_uterm ta = {a->is_template ? 0 : -1, a->target};
  gen_uterm tb = {b->is_template ? 1 : -1, b->target};
  *overlap = gen_u_unify(g, ta, tb, params_a, params_b, binds, &bind_count,
                         cap);
  return true;
}

static bool gen_collect_outlives(const anl_sexpr *fn,
                                 const anl_sexpr **longs,
                                 const anl_sexpr **shorts,
                                 size_t *count) {
  size_t n = 0;
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *field = fn->as.list.items[i];
    if (!is_form(field, "outlives")) continue;
    if (field->as.list.len != 3u || !is_atom(field->as.list.items[1]) ||
        !is_atom(field->as.list.items[2])) {
      return false;
    }
    if (n >= 32u) return false;
    longs[n] = field->as.list.items[1];
    shorts[n] = field->as.list.items[2];
    n += 1u;
  }
  *count = n;
  return true;
}

static bool gen_make_impl_symbol(anl_gen_ctx *g, const anl_sexpr *trait_name,
                                 const char *type_key, size_t type_key_len,
                                 const anl_sexpr *method_name, char **out,
                                 size_t *out_len) {
  anl_buf buf;
  anl_buf_init(&buf);
  bool ok = anl_buf_append(&buf, "anl_impl_", 9u) &&
            gen_encode_component(g, &buf, g->module_id, g->module_id_len) &&
            anl_buf_append(&buf, "__", 2u) &&
            gen_encode_component(g, &buf, trait_name->as.atom.data,
                                 trait_name->as.atom.len) &&
            anl_buf_append(&buf, "__", 2u) &&
            gen_encode_component(g, &buf, type_key, type_key_len) &&
            anl_buf_append(&buf, "__", 2u) &&
            gen_encode_component(g, &buf, method_name->as.atom.data,
                                 method_name->as.atom.len);
  if (!ok) {
    anl_buf_free(&buf);
    g->oom = true;
    g->failed = true;
    return false;
  }
  *out = gen_buf_finish(g, &buf, out_len);
  return *out != NULL;
}

static bool gen_name_has_double_underscore(const anl_sexpr *e) {
  if (!is_atom(e) || e->as.atom.len < 2u) return false;
  for (size_t i = 0; i + 1u < e->as.atom.len; ++i) {
    if (e->as.atom.data[i] == '_' && e->as.atom.data[i + 1u] == '_') {
      return true;
    }
  }
  return false;
}

static bool gen_sexpr_module_prefix(const anl_sexpr *e, const char **out,
                                    size_t *out_len) {
  if (!is_atom(e)) return false;
  size_t last = 0;
  bool found = false;
  for (size_t i = 0; i + 1u < e->as.atom.len; ++i) {
    if (e->as.atom.data[i] == '_' && e->as.atom.data[i + 1u] == '_') {
      last = i;
      found = true;
    }
  }
  if (!found) return false;
  *out = e->as.atom.data;
  *out_len = last;
  return true;
}

static bool gen_type_head_looks_foreign(const anl_sexpr *t) {
  if (is_atom(t)) {
    if (is_primitive_type_name_chk(t) || atom_is(t, "unit") ||
        atom_is(t, "bool") || atom_is(t, "string")) {
      return false; /* builtins are checked by the importer for root modules */
    }
    return gen_name_has_double_underscore(t);
  }
  if (is_list(t) && t->as.list.len >= 1u && is_atom(t->as.list.items[0])) {
    return gen_name_has_double_underscore(t->as.list.items[0]);
  }
  return false;
}

static bool gen_compare_impl_method_signature(anl_gen_ctx *g,
                                              const anl_sexpr *trait_name,
                                              const anl_sexpr *trait_decl,
                                              const anl_gen_impl *impl,
                                              const anl_sexpr *target,
                                              const anl_sexpr *trait_method,
                                              const anl_sexpr *impl_method,
                                              bool *types_ok,
                                              bool *effects_ok) {
  *types_ok = true;
  *effects_ok = true;
  const anl_sexpr *treg = find_fn_field(trait_method, "regions");
  const anl_sexpr *ireg = find_fn_field(impl_method, "regions");
  const size_t tcount = treg != NULL ? treg->as.list.len - 1u : 0u;
  const size_t icount = ireg != NULL ? ireg->as.list.len - 1u : 0u;
  if (tcount != icount) {
    *types_ok = false;
  }
  const anl_sexpr *tparams = find_fn_field(trait_method, "params");
  const anl_sexpr *iparams = find_fn_field(impl_method, "params");
  const anl_sexpr *tret = find_fn_field(trait_method, "ret");
  const anl_sexpr *iret = find_fn_field(impl_method, "ret");
  if (tparams == NULL || iparams == NULL || tret == NULL || iret == NULL ||
      tret->as.list.len != 2u || iret->as.list.len != 2u ||
      tparams->as.list.len != iparams->as.list.len) {
    *types_ok = false;
  } else if (*types_ok) {
    for (size_t i = 1; i < tparams->as.list.len && *types_ok; ++i) {
      const anl_sexpr *tp = tparams->as.list.items[i];
      const anl_sexpr *ip = iparams->as.list.items[i];
      if (!is_list(tp) || tp->as.list.len != 2u || !is_list(ip) ||
          ip->as.list.len != 2u) {
        *types_ok = false;
        break;
      }
      const anl_sexpr *mapped = NULL;
      if (!gen_transform_trait_type(g, tp->as.list.items[1], trait_decl,
                                    impl, target, treg, ireg, &mapped)) {
        return false;
      }
      bool eq = false;
      if (!gen_type_keys_equal(g, mapped, ip->as.list.items[1], &eq)) {
        return false;
      }
      if (!eq) *types_ok = false;
    }
    if (*types_ok) {
      const anl_sexpr *mapped = NULL;
      if (!gen_transform_trait_type(g, tret->as.list.items[1], trait_decl,
                                    impl, target, treg, ireg, &mapped)) {
        return false;
      }
      bool eq = false;
      if (!gen_type_keys_equal(g, mapped, iret->as.list.items[1], &eq)) {
        return false;
      }
      if (!eq) *types_ok = false;
    }
  }
  if (*types_ok && function_is_unsafe(trait_method) !=
                       function_is_unsafe(impl_method)) {
    *types_ok = false;
  }
  if (*types_ok) {
    const anl_sexpr *tlongs[32];
    const anl_sexpr *tshorts[32];
    const anl_sexpr *ilongs[32];
    const anl_sexpr *ishorts[32];
    size_t tn = 0;
    size_t in = 0;
    if (!gen_collect_outlives(trait_method, tlongs, tshorts, &tn) ||
        !gen_collect_outlives(impl_method, ilongs, ishorts, &in) ||
        tn != in) {
      *types_ok = false;
    } else {
      for (size_t i = 0; i < tn && *types_ok; ++i) {
        size_t idx = 0;
        const anl_sexpr *l = tlongs[i];
        const anl_sexpr *s = tshorts[i];
        if (gen_impl_region_index(treg, l, &idx)) {
          if (ireg == NULL || idx >= ireg->as.list.len) {
            *types_ok = false;
            break;
          }
          l = ireg->as.list.items[idx];
        }
        if (gen_impl_region_index(treg, s, &idx)) {
          if (ireg == NULL || idx >= ireg->as.list.len) {
            *types_ok = false;
            break;
          }
          s = ireg->as.list.items[idx];
        }
        bool found = false;
        for (size_t j = 0; j < in; ++j) {
          if (atoms_equal(ilongs[j], l) && atoms_equal(ishorts[j], s)) {
            found = true;
            break;
          }
        }
        if (!found) *types_ok = false;
      }
    }
  }
  unsigned teff = 0u;
  unsigned ieff = 0u;
  if (!gen_effect_mask_of(find_fn_field(trait_method, "effects"), &teff) ||
      !gen_effect_mask_of(find_fn_field(impl_method, "effects"), &ieff)) {
    return gen_fail_fmt(g, impl_method, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "malformed effects on impl method");
  }
  *effects_ok = teff == ieff;
  (void)trait_name;
  return true;
}

static bool gen_module_has_trait_features(anl_gen_ctx *g) {
  const anl_sexpr *sections[2] = {g->module->imports, g->module->functions};
  for (size_t s = 0; s < 2u; ++s) {
    const anl_sexpr *section = sections[s];
    if (section == NULL) continue;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *fn = section->as.list.items[i];
      if (!is_form(fn, "fn")) continue;
      if (find_fn_field(fn, "bounds") != NULL ||
          find_fn_field(fn, "where") != NULL) {
        return true;
      }
      const anl_sexpr *blocks = find_fn_field(fn, "blocks");
      if (blocks == NULL) continue;
      for (size_t bi = 1; bi < blocks->as.list.len; ++bi) {
        const anl_sexpr *block = blocks->as.list.items[bi];
        if (!is_list(block)) continue;
        for (size_t j = 2; j + 1u < block->as.list.len; ++j) {
          const anl_sexpr *instr = block->as.list.items[j];
          if (is_form(instr, "let") && instr->as.list.len == 3u) {
            instr = instr->as.list.items[2];
          }
          if (is_form(instr, "unsafe") && instr->as.list.len == 2u &&
              is_list(instr->as.list.items[1])) {
            instr = instr->as.list.items[1];
          }
          if (is_form(instr, "call.trait")) return true;
          if (is_form(instr, "assoc-const")) return true;
          if (is_form(instr, "defer")) {
            for (size_t k = 1; k < instr->as.list.len; ++k) {
              const anl_sexpr *item = instr->as.list.items[k];
              if (is_form(item, "unsafe") && item->as.list.len == 2u &&
                  is_list(item->as.list.items[1])) {
                item = item->as.list.items[1];
              }
              if (is_form(item, "call.trait")) return true;
              if (is_form(item, "assoc-const")) return true;
            }
          }
        }
      }
    }
  }
  return false;
}

static bool gen_trait_method_has_body(const anl_sexpr *method) {
  return find_fn_field(method, "blocks") != NULL;
}

static const anl_sexpr *gen_find_fn_decl_by_name(anl_gen_ctx *g,
                                                 const anl_sexpr *name) {
  if (!is_atom(name)) return NULL;
  const anl_sexpr *sections[2] = {g->module->imports, g->module->functions};
  for (size_t s = 0; s < 2u; ++s) {
    const anl_sexpr *section = sections[s];
    if (section == NULL) continue;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *fn = section->as.list.items[i];
      if (!is_form(fn, "fn") || fn->as.list.len < 2u) continue;
      if (atoms_equal(fn->as.list.items[1], name)) return fn;
    }
  }
  return NULL;
}

static bool gen_default_body_effectful_builtin(const anl_sexpr *head) {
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

static bool gen_check_trait_default_pure_expr(anl_gen_ctx *g,
                                              const anl_sexpr *e) {
  if (!is_list(e) || e->as.list.len == 0) return true;
  const anl_sexpr *head = e->as.list.items[0];
  if (atom_is(head, "call")) {
    const anl_sexpr *fname = e->as.list.len >= 2 ? e->as.list.items[1] : NULL;
    if (is_list(fname) && is_form(fname, "inst") &&
        fname->as.list.len >= 2 && is_atom(fname->as.list.items[1])) {
      fname = fname->as.list.items[1];
    }
    if (is_atom(fname)) {
      const anl_sexpr *decl = gen_find_fn_decl_by_name(g, fname);
      const anl_sexpr *eff = decl != NULL
          ? find_fn_field(decl, "effects") : NULL;
      unsigned mask = 0u;
      if (eff != NULL && gen_effect_mask_of(eff, &mask) && mask != 0u) {
        return gen_fail_fmt(g, e, ANL_DIAG_E_EFFECT_MISMATCH, "EFFECT",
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
      const anl_sexpr *trait = gen_find_trait_decl(g, trait_name);
      const anl_sexpr *method = trait != NULL
          ? gen_trait_find_method(trait, method_name) : NULL;
      const anl_sexpr *eff = method != NULL
          ? find_fn_field(method, "effects") : NULL;
      unsigned mask = 0u;
      if (eff != NULL && gen_effect_mask_of(eff, &mask) && mask != 0u) {
        return gen_fail_fmt(g, e, ANL_DIAG_E_EFFECT_MISMATCH, "EFFECT",
                            "trait default method body must only call pure "
                            "functions: %.*s.%.*s declares effects",
                            (int)trait_name->as.atom.len,
                            trait_name->as.atom.data,
                            (int)method_name->as.atom.len,
                            method_name->as.atom.data);
      }
    }
  } else if (gen_default_body_effectful_builtin(head)) {
    return gen_fail(g, e, ANL_DIAG_E_EFFECT_MISMATCH, "EFFECT",
                    "trait default method body must only use Self, "
                    "parameters, and pure functions");
  }
  for (size_t i = 1; i < e->as.list.len; ++i) {
    if (!gen_check_trait_default_pure_expr(g, e->as.list.items[i])) {
      return false;
    }
  }
  return true;
}

static bool gen_check_trait_default_pure(anl_gen_ctx *g,
                                         const anl_sexpr *method) {
  if (!gen_trait_method_has_body(method)) return true;
  const anl_sexpr *blocks = find_fn_field(method, "blocks");
  if (blocks == NULL) return true;
  return gen_check_trait_default_pure_expr(g, blocks);
}

static const anl_sexpr *gen_subst_default_expr_depth(
    anl_gen_ctx *g, const anl_sexpr *e, const anl_sexpr *target,
    const anl_sexpr *trait_decl, const anl_gen_assoc_binding *assoc,
    size_t assoc_count, size_t depth) {
  if (e == NULL) return NULL;
  if (depth > ANL_GEN_MAX_DEPTH) {
    gen_fail(g, e, ANL_DIAG_E_TRAIT_BOUND, "TYPE",
             "associated type projection depth limit (32) exceeded");
    return NULL;
  }
  if (is_atom(e)) {
    if (atom_is(e, "Self")) return target;
    if (trait_decl != NULL) {
      const anl_sexpr *decl = gen_trait_find_assoc_decl(trait_decl, e);
      if (decl != NULL && gen_trait_assoc_arity(decl) == 0u) {
        for (size_t i = 0; i < assoc_count; ++i) {
          if (atoms_equal(assoc[i].name, e)) {
            return gen_subst_default_expr_depth(
                g, assoc[i].type, target, trait_decl, assoc, assoc_count,
                depth + 1u);
          }
        }
      }
    }
    return e;
  }
  if (!is_list(e)) return e;
  if (e->as.list.len == 0u || !is_atom(e->as.list.items[0])) return e;
  const anl_sexpr *head = e->as.list.items[0];
  if (trait_decl != NULL) {
    const anl_sexpr *decl = gen_trait_find_assoc_decl(trait_decl, head);
    const size_t arity = decl != NULL ? gen_trait_assoc_arity(decl) : 0u;
    if (arity > 0u && e->as.list.len - 1u == arity) {
      const anl_sexpr **args = (const anl_sexpr **)gen_alloc(
          g, arity * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
      if (args == NULL) return NULL;
      for (size_t i = 0; i < arity; ++i) {
        args[i] = gen_subst_default_expr_depth(
            g, e->as.list.items[i + 1u], target, trait_decl, assoc,
            assoc_count, depth);
        if (args[i] == NULL) return NULL;
      }
      const anl_gen_assoc_binding *binding = NULL;
      for (size_t i = 0; i < assoc_count; ++i) {
        if (atoms_equal(assoc[i].name, head)) {
          binding = &assoc[i];
          break;
        }
      }
      if (binding != NULL && binding->arity == arity) {
        const anl_sexpr *applied =
            gen_apply_assoc_binding(g, binding, args, arity);
        if (applied == NULL) return NULL;
        return gen_subst_default_expr_depth(
            g, applied, target, trait_decl, assoc, assoc_count, depth + 1u);
      }
      const anl_sexpr **parts = (const anl_sexpr **)gen_alloc(
          g, (arity + 1u) * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
      if (parts == NULL) return NULL;
      parts[0] = head;
      for (size_t i = 0; i < arity; ++i) parts[i + 1u] = args[i];
      return gen_new_list(g, parts, arity + 1u, e->span);
    }
  }
  if (atom_is(head, "assoc-type") && e->as.list.len >= 4u &&
      is_atom(e->as.list.items[1]) && is_atom(e->as.list.items[2])) {
    const anl_sexpr *pt_name = e->as.list.items[1];
    const anl_sexpr *item_name = e->as.list.items[2];
    const anl_sexpr *new_self = gen_subst_default_expr_depth(
        g, e->as.list.items[3], target, trait_decl, assoc, assoc_count,
        depth);
    if (new_self == NULL) return NULL;
    const size_t got = e->as.list.len - 4u;
    if (got > 32u) {
      gen_fail(g, e, ANL_DIAG_TYPE_INVALID, "TYPE",
               "too many associated type projection arguments");
      return NULL;
    }
    const anl_sexpr *new_args[32];
    for (size_t i = 0; i < got; ++i) {
      new_args[i] = gen_subst_default_expr_depth(
          g, e->as.list.items[4u + i], target, trait_decl, assoc, assoc_count,
          depth);
      if (new_args[i] == NULL) return NULL;
    }
    if (trait_decl != NULL && atoms_equal(pt_name, trait_decl->as.list.items[1])) {
      const anl_sexpr *decl = gen_trait_find_assoc_decl(trait_decl, item_name);
      if (decl != NULL && gen_trait_assoc_arity(decl) == got) {
        bool self_is_target = false;
        if (!gen_type_keys_equal(g, new_self, target, &self_is_target)) {
          return NULL;
        }
        if (self_is_target) {
          const anl_gen_assoc_binding *binding = NULL;
          for (size_t i = 0; i < assoc_count; ++i) {
            if (atoms_equal(assoc[i].name, item_name)) {
              binding = &assoc[i];
              break;
            }
          }
          if (binding != NULL && binding->arity == got) {
            const anl_sexpr *applied =
                gen_apply_assoc_binding(g, binding, new_args, got);
            if (applied == NULL) return NULL;
            return gen_subst_default_expr_depth(
                g, applied, target, trait_decl, assoc, assoc_count,
                depth + 1u);
          }
        }
      }
    }
    const anl_sexpr **parts = (const anl_sexpr **)gen_alloc(
        g, (4u + got) * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
    if (parts == NULL) return NULL;
    parts[0] = head;
    parts[1] = pt_name;
    parts[2] = item_name;
    parts[3] = new_self;
    for (size_t i = 0; i < got; ++i) parts[4u + i] = new_args[i];
    return gen_new_list(g, parts, 4u + got, e->span);
  }
  const anl_sexpr **items = (const anl_sexpr **)gen_alloc(
      g, e->as.list.len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (items == NULL) return NULL;
  bool changed = false;
  for (size_t i = 0; i < e->as.list.len; ++i) {
    items[i] = gen_subst_default_expr_depth(
        g, e->as.list.items[i], target, trait_decl, assoc, assoc_count,
        depth);
    if (items[i] == NULL) return NULL;
    if (items[i] != e->as.list.items[i]) changed = true;
  }
  if (!changed) return e;
  return gen_new_list(g, items, e->as.list.len, e->span);
}

static const anl_sexpr *gen_subst_default_expr(
    anl_gen_ctx *g, const anl_sexpr *e, const anl_sexpr *target,
    const anl_sexpr *trait_decl, const anl_gen_assoc_binding *assoc,
    size_t assoc_count) {
  return gen_subst_default_expr_depth(g, e, target, trait_decl, assoc,
                                      assoc_count, 0u);
}

static bool gen_make_default_method_decl(
    anl_gen_ctx *g, const anl_sexpr *trait_decl,
    const anl_sexpr *trait_method, const anl_sexpr *target,
    const anl_gen_assoc_binding *assoc, size_t assoc_count,
    const anl_sexpr **out) {
  const anl_sexpr *decl = gen_subst_default_expr(
      g, trait_method, target, trait_decl, assoc, assoc_count);
  if (decl == NULL) return false;
  *out = decl;
  return true;
}

static bool gen_collect_traits_impls(anl_gen_ctx *g) {
  g->has_traits = false;
  if (g->module->traits != NULL) {
    const anl_sexpr *section = g->module->traits;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *decl = section->as.list.items[i];
      if (!is_form(decl, "trait") || decl->as.list.len < 3u ||
          !is_atom(decl->as.list.items[1])) {
        return gen_fail(g, decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "malformed trait declaration");
      }
      const anl_sexpr *name = decl->as.list.items[1];
      if (gen_find_trait_decl(g, name) != NULL) {
        return gen_fail_fmt(g, name, ANL_DIAG_DUPLICATE_NAME, "NAME",
                            "duplicate trait %.*s",
                            (int)name->as.atom.len, name->as.atom.data);
      }
      if (!gen_reserve(g, (void **)&g->trait_decls, &g->trait_decl_cap,
                       g->trait_decl_count + 1u,
                       sizeof(const anl_sexpr *),
                       _Alignof(const anl_sexpr *))) {
        return false;
      }
      g->trait_decls[g->trait_decl_count++] = decl;
      for (size_t j = 2; j < decl->as.list.len; ++j) {
        const anl_sexpr *m = decl->as.list.items[j];
        if (!is_form(m, "fn") || m->as.list.len < 2u) continue;
        if (!gen_check_trait_default_pure(g, m)) return false;
      }
      g->has_traits = true;
    }
  }
  if (!gen_validate_traits(g)) return false;
  if (g->module->impls != NULL) {
    const anl_sexpr *section = g->module->impls;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *decl = section->as.list.items[i];
      if (!is_form(decl, "impl") || decl->as.list.len < 3u) {
        return gen_fail(g, decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "malformed impl declaration");
      }
      const anl_sexpr **items = (const anl_sexpr **)decl->as.list.items;
      const size_t item_count = decl->as.list.len;
      size_t pos = 1;
      const anl_sexpr *type_params_form = NULL;
      const anl_sexpr *type_params_inner = NULL;
      if (pos < item_count && is_form(items[pos], "type-params")) {
        type_params_form = items[pos];
        type_params_inner = type_params_inner_chk(type_params_form);
        if (!is_list(type_params_inner) ||
            type_params_inner->as.list.len == 0u) {
          return gen_fail(g, type_params_form, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "type-params must be (type-params (T ...))");
        }
        pos += 1u;
      }
      const anl_sexpr *bounds_form = NULL;
      if (pos < item_count && (is_form(items[pos], "bounds") ||
                               is_form(items[pos], "where"))) {
        bounds_form = items[pos];
        pos += 1u;
      }
      if (bounds_form != NULL && type_params_form == NULL) {
        return gen_fail(g, bounds_form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "impl bounds require type-params");
      }
      if (pos + 2u > item_count || !is_atom(items[pos])) {
        return gen_fail(g, decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "malformed impl declaration");
      }
      const anl_sexpr *trait_name = items[pos];
      const anl_sexpr *target = items[pos + 1u];
      const size_t method_start = pos + 2u;
      const anl_sexpr *trait = gen_find_trait_decl(g, trait_name);
      if (trait == NULL) {
        return gen_fail_fmt(g, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                            "unknown trait %.*s",
                            (int)trait_name->as.atom.len,
                            trait_name->as.atom.data);
      }
      if (type_params_inner != NULL) {
        for (size_t j = 0; j < type_params_inner->as.list.len; ++j) {
          const anl_sexpr *param = type_params_inner->as.list.items[j];
          if (!gen_type_mentions_param_any(target, param)) {
            return gen_fail_fmt(
                g, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                "impl type parameter %.*s is not used in target type",
                (int)param->as.atom.len, param->as.atom.data);
          }
        }
      }
      char *type_key = NULL;
      size_t type_key_len = 0;
      if (!gen_canonical_type_key(g, target, &type_key, &type_key_len)) {
        return false;
      }
      anl_gen_impl current;
      memset(&current, 0, sizeof(current));
      current.trait_name = trait_name;
      current.target = target;
      current.type_key = type_key;
      current.type_key_len = type_key_len;
      current.type_params_form = type_params_form;
      current.type_params_inner = type_params_inner;
      current.bounds_form = bounds_form;
      current.is_template = type_params_inner != NULL;
      for (size_t k = 0; k < g->impl_count; ++k) {
        const anl_gen_impl *prev = &g->impls[k];
        if (!atoms_equal(prev->trait_name, trait_name)) continue;
        bool overlap = false;
        if (!gen_impl_patterns_overlap(g, prev, &current, &overlap)) {
          return false;
        }
        if (overlap) {
          return gen_fail_fmt(g, decl, ANL_DIAG_E_IMPL_CONFLICT, "TYPE",
                              "conflicting impl of trait %.*s for type %s (also declared earlier)",
                              (int)trait_name->as.atom.len,
                              trait_name->as.atom.data, type_key);
        }
      }
      bool trait_foreign = gen_name_has_double_underscore(trait_name);
      bool type_foreign = false;
      const anl_sexpr *thead = is_atom(target) ? target
          : (is_list(target) && target->as.list.len >= 1u
                 ? target->as.list.items[0] : NULL);
      if (thead != NULL && is_atom(thead) && type_params_inner != NULL) {
        size_t pidx = 0;
        if (gen_param_index(type_params_inner, thead, &pidx)) {
          type_foreign = true;
        } else {
          type_foreign = gen_type_head_looks_foreign(target);
        }
      } else {
        type_foreign = gen_type_head_looks_foreign(target);
      }
      if (trait_foreign && type_foreign) {
        const char *tp = NULL;
        const char *yp = NULL;
        size_t tl = 0;
        size_t yl = 0;
        bool same_module = gen_sexpr_module_prefix(trait_name, &tp, &tl) &&
                           gen_sexpr_module_prefix(thead, &yp, &yl) &&
                           tl == yl && memcmp(tp, yp, tl) == 0;
        if (same_module) trait_foreign = false;
      }
      if (trait_foreign && type_foreign) {
        return gen_fail_fmt(g, decl, ANL_DIAG_E_ORPHAN_IMPL, "TYPE",
                            "orphan impl of trait %.*s for foreign type %s",
                            (int)trait_name->as.atom.len,
                            trait_name->as.atom.data, type_key);
      }
      anl_gen_assoc_binding *assoc_bindings = NULL;
      size_t assoc_binding_count = 0;
      size_t assoc_binding_cap = 0;
      anl_gen_assoc_const_binding *assoc_const_bindings = NULL;
      size_t assoc_const_binding_count = 0;
      size_t assoc_const_binding_cap = 0;
      for (size_t j = method_start; j < item_count; ++j) {
        const anl_sexpr *item = items[j];
        if (!is_form(item, "assoc")) continue;
        if (item->as.list.len >= 2u && is_atom(item->as.list.items[1]) &&
            atom_is(item->as.list.items[1], "const")) {
          if (item->as.list.len != 4u || !is_atom(item->as.list.items[2])) {
            return gen_fail(
                g, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                "impl associated const binding must be (assoc const NAME VALUE)");
          }
          const anl_sexpr *cname = item->as.list.items[2];
          for (size_t q = 0; q < assoc_const_binding_count; ++q) {
            if (atoms_equal(assoc_const_bindings[q].name, cname)) {
              return gen_fail_fmt(
                  g, cname, ANL_DIAG_E_IMPL_CONFLICT, "TYPE",
                  "conflicting associated const %.*s in impl %.*s %s",
                  (int)cname->as.atom.len, cname->as.atom.data,
                  (int)trait_name->as.atom.len, trait_name->as.atom.data,
                  type_key);
            }
          }
          const anl_sexpr *cdecl =
              gen_trait_find_assoc_const_decl(trait, cname);
          if (cdecl == NULL) {
            return gen_fail_fmt(
                g, cname, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                "impl %.*s %s has extra associated const %.*s",
                (int)trait_name->as.atom.len, trait_name->as.atom.data,
                type_key, (int)cname->as.atom.len, cname->as.atom.data);
          }
          const anl_sexpr *ctype = cdecl->as.list.items[3];
          bool lit_ok = false;
          if (gen_assoc_const_literal_node(ctype, item->as.list.items[3],
                                           &lit_ok) == NULL ||
              !lit_ok) {
            return gen_fail_fmt(
                g, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                "impl %.*s %s associated const %.*s value type mismatch",
                (int)trait_name->as.atom.len, trait_name->as.atom.data,
                type_key, (int)cname->as.atom.len, cname->as.atom.data);
          }
          if (!gen_reserve(g, (void **)&assoc_const_bindings,
                           &assoc_const_binding_cap,
                           assoc_const_binding_count + 1u,
                           sizeof(anl_gen_assoc_const_binding),
                           _Alignof(anl_gen_assoc_const_binding))) {
            return false;
          }
          assoc_const_bindings[assoc_const_binding_count].name = cname;
          assoc_const_bindings[assoc_const_binding_count].type = ctype;
          assoc_const_bindings[assoc_const_binding_count].value =
              item->as.list.items[3];
          assoc_const_binding_count += 1u;
          continue;
        }
        if (!is_form(item, "assoc") || item->as.list.len < 4u ||
            !is_atom(item->as.list.items[1]) ||
            !atom_is(item->as.list.items[1], "type") ||
            !is_atom(item->as.list.items[2])) {
          return gen_fail(g, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "impl associated type binding must be (assoc type NAME TYPE)");
        }
        const anl_sexpr *aname = item->as.list.items[2];
        for (size_t q = 0; q < assoc_binding_count; ++q) {
          if (atoms_equal(assoc_bindings[q].name, aname)) {
            return gen_fail_fmt(
                g, aname, ANL_DIAG_E_IMPL_CONFLICT, "TYPE",
                "conflicting associated type %.*s in impl %.*s %s",
                (int)aname->as.atom.len, aname->as.atom.data,
                (int)trait_name->as.atom.len, trait_name->as.atom.data,
                type_key);
          }
        }
        const anl_sexpr *trait_assoc = gen_trait_find_assoc_decl(trait, aname);
        if (trait_assoc == NULL) {
          return gen_fail_fmt(
              g, aname, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
              "impl %.*s %s has extra associated type %.*s",
              (int)trait_name->as.atom.len, trait_name->as.atom.data,
              type_key, (int)aname->as.atom.len, aname->as.atom.data);
        }
        const size_t trait_arity = gen_trait_assoc_arity(trait_assoc);
        const anl_sexpr *params_inner = NULL;
        const anl_sexpr *binding_type = NULL;
        if (trait_arity == 0u) {
          if (item->as.list.len != 4u) {
            return gen_fail(g, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                            "impl associated type binding must be (assoc type NAME TYPE)");
          }
          binding_type = item->as.list.items[3];
        } else {
          if (item->as.list.len != 5u ||
              !is_form(item->as.list.items[3], "type-params")) {
            return gen_fail(
                g, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                "impl associated type binding must be (assoc type NAME "
                "(type-params (T ...)) TYPE)");
          }
          params_inner = type_params_inner_chk(item->as.list.items[3]);
          if (!is_list(params_inner) ||
              params_inner->as.list.len != trait_arity) {
            return gen_fail_fmt(
                g, item, ANL_DIAG_TYPE_INVALID, "TYPE",
                "impl associated type binding for %.*s must declare %zu "
                "type parameter%s",
                (int)aname->as.atom.len, aname->as.atom.data, trait_arity,
                trait_arity == 1u ? "" : "s");
          }
          binding_type = item->as.list.items[4];
        }
        if (!gen_reserve(g, (void **)&assoc_bindings, &assoc_binding_cap,
                         assoc_binding_count + 1u,
                         sizeof(anl_gen_assoc_binding),
                         _Alignof(anl_gen_assoc_binding))) {
          return false;
        }
        assoc_bindings[assoc_binding_count].name = aname;
        assoc_bindings[assoc_binding_count].type = binding_type;
        assoc_bindings[assoc_binding_count].params_inner = params_inner;
        assoc_bindings[assoc_binding_count].arity = trait_arity;
        assoc_binding_count += 1u;
      }
      for (size_t j = 2; j < trait->as.list.len; ++j) {
        const anl_sexpr *titem = trait->as.list.items[j];
        if (!is_form(titem, "assoc") ||
            (titem->as.list.len != 3u && titem->as.list.len != 4u) ||
            !is_atom(titem->as.list.items[1]) ||
            !atom_is(titem->as.list.items[1], "type") ||
            !is_atom(titem->as.list.items[2])) {
          continue;
        }
        const anl_sexpr *aname = titem->as.list.items[2];
        bool found = false;
        for (size_t q = 0; q < assoc_binding_count; ++q) {
          if (atoms_equal(assoc_bindings[q].name, aname)) {
            found = true;
            break;
          }
        }
        if (!found) {
          return gen_fail_fmt(
              g, decl, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
              "impl %.*s %s is missing associated type %.*s",
              (int)trait_name->as.atom.len, trait_name->as.atom.data,
              type_key, (int)aname->as.atom.len, aname->as.atom.data);
        }
      }
      for (size_t j = 2; j < trait->as.list.len; ++j) {
        const anl_sexpr *titem = trait->as.list.items[j];
        if (!is_form(titem, "assoc") || titem->as.list.len != 5u ||
            !is_atom(titem->as.list.items[1]) ||
            !atom_is(titem->as.list.items[1], "const") ||
            !is_atom(titem->as.list.items[2])) {
          continue;
        }
        const anl_sexpr *cname = titem->as.list.items[2];
        bool found = false;
        for (size_t q = 0; q < assoc_const_binding_count; ++q) {
          if (atoms_equal(assoc_const_bindings[q].name, cname)) {
            found = true;
            break;
          }
        }
        if (!found) {
          return gen_fail_fmt(
              g, decl, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
              "impl %.*s %s is missing associated const %.*s",
              (int)trait_name->as.atom.len, trait_name->as.atom.data,
              type_key, (int)cname->as.atom.len, cname->as.atom.data);
        }
      }
      if (!gen_reserve(g, (void **)&g->impls, &g->impl_cap,
                       g->impl_count + 1u, sizeof(anl_gen_impl),
                       _Alignof(anl_gen_impl))) {
        return false;
      }
      anl_gen_impl *impl = &g->impls[g->impl_count];
      memset(impl, 0, sizeof(*impl));
      impl->decl = decl;
      impl->trait_name = trait_name;
      impl->target = target;
      impl->type_key = type_key;
      impl->type_key_len = type_key_len;
      impl->type_params_form = type_params_form;
      impl->type_params_inner = type_params_inner;
      impl->bounds_form = bounds_form;
      impl->is_template = type_params_inner != NULL;
      impl->assoc = assoc_bindings;
      impl->assoc_count = assoc_binding_count;
      impl->assoc_consts = assoc_const_bindings;
      impl->assoc_const_count = assoc_const_binding_count;
      /* Method set and signature validation. */
      for (size_t j = method_start; j < item_count; ++j) {
        const anl_sexpr *method = items[j];
        if (is_form(method, "assoc")) continue;
        if (!is_form(method, "fn") || method->as.list.len < 2u ||
            !is_atom(method->as.list.items[1])) {
          return gen_fail(g, method, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "malformed impl method declaration");
        }
        const anl_sexpr *mname = method->as.list.items[1];
        for (size_t q = method_start; q < j; ++q) {
          const anl_sexpr *other = items[q];
          if (is_form(other, "fn") && other->as.list.len >= 2u &&
              atoms_equal(other->as.list.items[1], mname)) {
            return gen_fail_fmt(g, mname, ANL_DIAG_DUPLICATE_NAME, "NAME",
                                "duplicate impl method %.*s",
                                (int)mname->as.atom.len, mname->as.atom.data);
          }
        }
        const anl_sexpr *trait_method = gen_trait_find_method(trait, mname);
        if (trait_method == NULL) {
          return gen_fail_fmt(g, mname, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                              "impl %.*s %s has extra method %.*s",
                              (int)trait_name->as.atom.len,
                              trait_name->as.atom.data, type_key,
                              (int)mname->as.atom.len, mname->as.atom.data);
        }
        bool types_ok = true;
        bool effects_ok = true;
        if (!gen_compare_impl_method_signature(g, trait_name, trait, impl,
                                               target, trait_method, method,
                                               &types_ok, &effects_ok)) {
          return false;
        }
        if (!types_ok) {
          return gen_fail_fmt(g, method, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                              "method %.*s has incompatible signature",
                              (int)mname->as.atom.len, mname->as.atom.data);
        }
        if (!effects_ok) {
          return gen_fail(g, method, ANL_DIAG_E_EFFECT_MISMATCH, "EFFECT",
                          "operation effect is not allowed by function declaration");
        }
        char *symbol = NULL;
        size_t symbol_len = 0;
        anl_sexpr *symbol_atom = NULL;
        if (!impl->is_template) {
          if (!gen_make_impl_symbol(g, trait_name, type_key, type_key_len,
                                    mname, &symbol, &symbol_len)) {
            return false;
          }
          symbol_atom = gen_new_atom(g, symbol, symbol_len, method->span);
          if (symbol_atom == NULL) return false;
        }
        if (!gen_reserve(g, (void **)&impl->methods, &impl->method_cap,
                         impl->method_count + 1u,
                         sizeof(anl_gen_impl_method),
                         _Alignof(anl_gen_impl_method))) {
          return false;
        }
        anl_gen_impl_method *slot = &impl->methods[impl->method_count++];
        memset(slot, 0, sizeof(*slot));
        slot->name = mname;
        slot->decl = method;
        slot->template_decl = method;
        slot->symbol = symbol;
        slot->symbol_atom = symbol_atom;
      }
      for (size_t j = 2; j < trait->as.list.len; ++j) {
        const anl_sexpr *trait_method = trait->as.list.items[j];
        if (!is_form(trait_method, "fn") || trait_method->as.list.len < 2u) {
          continue;
        }
        const anl_sexpr *mname = trait_method->as.list.items[1];
        bool found = false;
        for (size_t k = 0; k < impl->method_count; ++k) {
          if (atoms_equal(impl->methods[k].name, mname)) {
            found = true;
            break;
          }
        }
        if (!found) {
          if (!gen_trait_method_has_body(trait_method)) {
            return gen_fail_fmt(g, decl, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                                "impl %.*s %s is missing method %.*s",
                                (int)trait_name->as.atom.len,
                                trait_name->as.atom.data, type_key,
                                (int)mname->as.atom.len, mname->as.atom.data);
          }
          char *symbol = NULL;
          size_t symbol_len = 0;
          anl_sexpr *symbol_atom = NULL;
          if (!impl->is_template) {
            if (!gen_make_impl_symbol(g, trait_name, type_key, type_key_len,
                                      mname, &symbol, &symbol_len)) {
              return false;
            }
            symbol_atom = gen_new_atom(g, symbol, symbol_len,
                                       trait_method->span);
            if (symbol_atom == NULL) return false;
          }
          if (!gen_reserve(g, (void **)&impl->methods, &impl->method_cap,
                           impl->method_count + 1u,
                           sizeof(anl_gen_impl_method),
                           _Alignof(anl_gen_impl_method))) {
            return false;
          }
          anl_gen_impl_method *slot = &impl->methods[impl->method_count++];
          memset(slot, 0, sizeof(*slot));
          slot->name = mname;
          slot->decl = trait_method;
          slot->template_decl = trait_method;
          slot->symbol = symbol;
          slot->symbol_atom = symbol_atom;
          slot->is_default = true;
        }
      }
      g->impl_count += 1u;
      g->has_traits = true;
    }
  }
  if (!g->has_traits && gen_module_has_trait_features(g)) {
    g->has_traits = true;
  }
  return true;
}

static const anl_gen_impl *gen_find_impl_by_key(anl_gen_ctx *g,
                                                const anl_sexpr *trait_name,
                                                const char *type_key,
                                                size_t type_key_len) {
  for (size_t i = 0; i < g->impl_count; ++i) {
    const anl_gen_impl *impl = &g->impls[i];
    if (impl->is_template) continue;
    if (atoms_equal(impl->trait_name, trait_name) &&
        impl->type_key_len == type_key_len &&
        memcmp(impl->type_key, type_key, type_key_len) == 0) {
      return impl;
    }
  }
  return NULL;
}

static const anl_gen_impl_method *gen_impl_find_method(
    const anl_gen_impl *impl, const anl_sexpr *name) {
  if (impl == NULL) return NULL;
  for (size_t i = 0; i < impl->method_count; ++i) {
    if (atoms_equal(impl->methods[i].name, name)) {
      return &impl->methods[i];
    }
  }
  return NULL;
}

static bool gen_bounds_imply_obligation(anl_gen_ctx *g,
                                        const anl_sexpr *bounds_form,
                                        const anl_sexpr *trait_name,
                                        const anl_sexpr *type,
                                        bool *implied) {
  *implied = false;
  if (bounds_form == NULL || !is_list(bounds_form)) return true;
  for (size_t i = 1; i < bounds_form->as.list.len; ++i) {
    const anl_sexpr *ob = bounds_form->as.list.items[i];
    if (!is_list(ob) || ob->as.list.len != 2u ||
        !is_atom(ob->as.list.items[0])) {
      continue;
    }
    bool eq = false;
    if (!gen_type_keys_equal(g, ob->as.list.items[1], type, &eq)) {
      return false;
    }
    if (!eq) continue;
    if (gen_trait_extends_or_equals(g, ob->as.list.items[0], trait_name)) {
      *implied = true;
      return true;
    }
  }
  return true;
}

static bool gen_type_mentions_param_list(const anl_sexpr *t,
                                         const anl_sexpr *params_inner) {
  if (t == NULL || !is_list(params_inner)) return false;
  if (is_atom(t)) return gen_param_index(params_inner, t, &(size_t){0});
  if (!is_list(t)) return false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (gen_type_mentions_param_list(t->as.list.items[i], params_inner)) {
      return true;
    }
  }
  return false;
}

static bool gen_type_contains_assoc_projection_form(const anl_sexpr *t) {
  if (t == NULL || !is_list(t)) return false;
  if (t->as.list.len >= 4u && is_atom(t->as.list.items[0]) &&
      atom_is(t->as.list.items[0], "assoc-type")) {
    return true;
  }
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (gen_type_contains_assoc_projection_form(t->as.list.items[i])) {
      return true;
    }
  }
  return false;
}

static bool gen_check_projection_bounds_walk(anl_gen_ctx *g,
                                             const anl_sexpr *e,
                                             const anl_sexpr *bounds_form,
                                             const anl_sexpr *params_inner) {
  if (!is_list(e) || e->as.list.len == 0u) return true;
  if (is_atom(e->as.list.items[0]) &&
      atom_is(e->as.list.items[0], "assoc-type") &&
      e->as.list.len >= 4u && is_atom(e->as.list.items[1]) &&
      is_atom(e->as.list.items[2])) {
    const anl_sexpr *trait_name = e->as.list.items[1];
    const anl_sexpr *assoc_name = e->as.list.items[2];
    const anl_sexpr *self_type = e->as.list.items[3];
    for (size_t i = 3u; i < e->as.list.len; ++i) {
      if (!gen_check_projection_bounds_walk(g, e->as.list.items[i],
                                            bounds_form, params_inner)) {
        return false;
      }
    }
    if (!gen_type_mentions_param_list(self_type, params_inner) ||
        gen_type_contains_assoc_projection_form(self_type)) {
      return true;
    }
    bool implied = false;
    if (!gen_bounds_imply_obligation(g, bounds_form, trait_name, self_type,
                                     &implied)) {
      return false;
    }
    if (!implied) {
      char *self_key = NULL;
      size_t self_key_len = 0u;
      if (!gen_canonical_type_key(g, self_type, &self_key, &self_key_len)) {
        return false;
      }
      (void)self_key_len;
      anl_buf buf;
      anl_buf_init(&buf);
      bool ok = anl_buf_append(&buf, "associated type ", 16u) &&
                anl_buf_append(&buf, trait_name->as.atom.data,
                               trait_name->as.atom.len) &&
                anl_buf_append_byte(&buf, '.') &&
                anl_buf_append(&buf, assoc_name->as.atom.data,
                               assoc_name->as.atom.len) &&
                anl_buf_append(&buf, " requires bound (", 17u) &&
                anl_buf_append(&buf, trait_name->as.atom.data,
                               trait_name->as.atom.len) &&
                anl_buf_append_byte(&buf, ' ') &&
                anl_buf_append(&buf, self_key, strlen(self_key)) &&
                anl_buf_append_byte(&buf, ')');
      if (!ok) {
        anl_buf_free(&buf);
        g->oom = true;
        g->failed = true;
        return false;
      }
      char *message = gen_buf_finish(g, &buf, NULL);
      if (message == NULL) return false;
      return gen_fail(g, e, ANL_DIAG_E_TRAIT_BOUND, "TYPE", message);
    }
    return true;
  }
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (!gen_check_projection_bounds_walk(g, e->as.list.items[i],
                                          bounds_form, params_inner)) {
      return false;
    }
  }
  return true;
}

static bool gen_check_template_projection_bounds(anl_gen_ctx *g,
                                                 const anl_sexpr *decl,
                                                 const anl_sexpr *params_inner) {
  const anl_sexpr *bounds = find_fn_field(decl, "bounds");
  if (bounds == NULL) bounds = find_fn_field(decl, "where");
  return gen_check_projection_bounds_walk(g, decl, bounds, params_inner);
}

static bool gen_obligation_try_cover(anl_gen_ctx *g,
                                     const anl_sexpr *bounds_form,
                                     const anl_sexpr *trait_name,
                                     const anl_sexpr *type_expr,
                                     int depth, bool *covered) {
  *covered = false;
  if (depth > 64) return true;
  bool implied = false;
  if (!gen_bounds_imply_obligation(g, bounds_form, trait_name, type_expr,
                                   &implied)) {
    return false;
  }
  if (implied) {
    *covered = true;
    return true;
  }
  char *key = NULL;
  size_t key_len = 0;
  if (!gen_canonical_type_key(g, type_expr, &key, &key_len)) return false;
  if (gen_find_impl_by_key(g, trait_name, key, key_len) != NULL) {
    *covered = true;
    return true;
  }
  const size_t impl_count = g->impl_count;
  for (size_t i = 0; i < impl_count; ++i) {
    const anl_gen_impl *impl = &g->impls[i];
    if (!impl->is_template) continue;
    if (!atoms_equal(impl->trait_name, trait_name)) continue;
    const anl_sexpr **args = NULL;
    size_t arg_count = 0u;
    bool matched = false;
    if (!gen_impl_pattern_matches(g, impl, type_expr, &args, &arg_count,
                                  &matched)) {
      return false;
    }
    if (!matched) continue;
    bool all = true;
    if (impl->bounds_form != NULL) {
      for (size_t k = 1; k < impl->bounds_form->as.list.len; ++k) {
        const anl_sexpr *ob = impl->bounds_form->as.list.items[k];
        if (!is_list(ob) || ob->as.list.len != 2u ||
            !is_atom(ob->as.list.items[0])) {
          all = false;
          break;
        }
        const anl_sexpr *sub = gen_subst_params_expr(
            g, ob->as.list.items[1], impl->type_params_inner, args,
            arg_count);
        if (sub == NULL) return false;
        bool sub_covered = false;
        if (!gen_obligation_try_cover(g, bounds_form, ob->as.list.items[0],
                                      sub, depth + 1, &sub_covered)) {
          return false;
        }
        if (!sub_covered) {
          all = false;
          break;
        }
      }
    }
    if (all) {
      *covered = true;
      return true;
    }
  }
  return true;
}

static bool gen_validate_impl_supertraits(anl_gen_ctx *g) {
  const size_t count = g->impl_count;
  for (size_t i = 0; i < count; ++i) {
    const anl_sexpr *decl = g->impls[i].decl;
    const anl_sexpr *trait_name = g->impls[i].trait_name;
    const anl_sexpr *target = g->impls[i].target;
    const anl_sexpr *bounds_form = g->impls[i].bounds_form;
    const bool is_template = g->impls[i].is_template;
    const anl_sexpr *supers[256];
    size_t sup_count = 0;
    if (!gen_trait_collect_transitive_supertraits(g, trait_name, supers, 256u,
                                                  &sup_count)) {
      return false;
    }
    for (size_t k = 0; k < sup_count; ++k) {
      const anl_sexpr *sup = supers[k];
      if (!is_template) {
        const anl_gen_impl *found = NULL;
        if (!gen_resolve_impl(g, sup, target, decl, NULL, &found)) {
          return false;
        }
      } else {
        bool covered = false;
        if (!gen_obligation_try_cover(g, bounds_form, sup, target, 0,
                                      &covered)) {
          return false;
        }
        if (!covered) {
          char *key = NULL;
          size_t key_len = 0;
          if (!gen_canonical_type_key(g, target, &key, &key_len)) {
            return false;
          }
          return gen_fail_fmt(g, decl, ANL_DIAG_E_TRAIT_BOUND, "TYPE",
                              "no impl of trait %.*s for type %s",
                              (int)sup->as.atom.len, sup->as.atom.data, key);
        }
      }
    }
  }
  return true;
}

static bool gen_resolve_impl(anl_gen_ctx *g, const anl_sexpr *trait_name,
                             const anl_sexpr *concrete_type,
                             const anl_sexpr *at,
                             anl_gen_instance *requester,
                             const anl_gen_impl **out_impl) {
  if (out_impl != NULL) *out_impl = NULL;
  char *key = NULL;
  size_t key_len = 0;
  if (!gen_canonical_type_key(g, concrete_type, &key, &key_len)) return false;
  const anl_gen_impl *concrete = gen_find_impl_by_key(
      g, trait_name, key, key_len);
  if (concrete != NULL) {
    if (out_impl != NULL) *out_impl = concrete;
    return true;
  }
  size_t match_idx = (size_t)-1;
  const anl_sexpr **match_args = NULL;
  size_t match_arg_count = 0u;
  for (size_t i = 0; i < g->impl_count; ++i) {
    const anl_gen_impl *impl = &g->impls[i];
    if (!impl->is_template) continue;
    if (!atoms_equal(impl->trait_name, trait_name)) continue;
    const anl_sexpr **args = NULL;
    size_t arg_count = 0u;
    bool matched = false;
    if (!gen_impl_pattern_matches(g, impl, concrete_type, &args, &arg_count,
                                  &matched)) {
      return false;
    }
    if (!matched) continue;
    match_idx = i;
    match_args = args;
    match_arg_count = arg_count;
    break;
  }
  if (match_idx == (size_t)-1) {
    return gen_fail_fmt(g, at, ANL_DIAG_E_TRAIT_BOUND, "TYPE",
                        "no impl of trait %.*s for type %s",
                        (int)trait_name->as.atom.len,
                        trait_name->as.atom.data, key);
  }
  if (g->impl_resolve_depth >= ANL_GEN_MAX_DEPTH ||
      g->impl_stack_len >= 64u) {
    anl_span span = at != NULL ? at->span : (anl_span){0, 0};
    return gen_diag(g, span, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "generic instantiation depth limit (32) exceeded");
  }
  for (size_t s = 0; s < g->impl_stack_len; ++s) {
    if (g->impl_stack_traits[s] != NULL &&
        atoms_equal(g->impl_stack_traits[s], trait_name) &&
        strcmp(g->impl_stack_keys[s], key) == 0) {
      return gen_fail_fmt(g, at, ANL_DIAG_E_TRAIT_BOUND, "TYPE",
                          "recursive impl of trait %.*s for type %s",
                          (int)trait_name->as.atom.len,
                          trait_name->as.atom.data, key);
    }
  }
  size_t stack_slot = g->impl_stack_len++;
  g->impl_stack_traits[stack_slot] = trait_name;
  g->impl_stack_keys[stack_slot] = key;
  g->impl_resolve_depth += 1u;
  anl_gen_impl tpl = g->impls[match_idx];
  anl_gen_subst subst;
  subst.params = tpl.type_params_inner;
  subst.args = match_args;
  subst.arg_count = match_arg_count;
  bool ok = true;
  if (tpl.bounds_form != NULL) {
    for (size_t i = 1; ok && i < tpl.bounds_form->as.list.len; ++i) {
      const anl_sexpr *ob = tpl.bounds_form->as.list.items[i];
      if (!is_list(ob) || ob->as.list.len != 2u ||
          !is_atom(ob->as.list.items[0])) {
        ok = gen_fail(g, ob, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "malformed trait bound obligation");
        break;
      }
      const anl_sexpr *bound_trait = ob->as.list.items[0];
      if (gen_find_trait_decl(g, bound_trait) == NULL) {
        ok = gen_fail_fmt(g, bound_trait, ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown trait %.*s",
                          (int)bound_trait->as.atom.len,
                          bound_trait->as.atom.data);
        break;
      }
      const anl_sexpr *bound_type = NULL;
      if (!gen_rewrite_type(g, ob->as.list.items[1], &subst, false,
                            requester, &bound_type)) {
        ok = false;
        break;
      }
      const anl_gen_impl *bound_impl = NULL;
      if (!gen_resolve_impl(g, bound_trait, bound_type, ob, requester,
                            &bound_impl)) {
        ok = false;
        break;
      }
    }
  }
  if (ok) {
    const anl_sexpr *supers[256];
    size_t sup_count = 0;
    if (!gen_trait_collect_transitive_supertraits(g, trait_name, supers, 256u,
                                                  &sup_count)) {
      ok = false;
    }
    for (size_t si = 0; ok && si < sup_count; ++si) {
      const anl_gen_impl *sup_impl = NULL;
      if (!gen_resolve_impl(g, supers[si], concrete_type, at, requester,
                            &sup_impl)) {
        ok = false;
      }
    }
  }
  const anl_sexpr *trait_decl = gen_find_trait_decl(g, trait_name);
  anl_gen_assoc_binding *eff_assoc = NULL;
  size_t eff_assoc_cap = 0u;
  for (size_t j = 0; ok && j < tpl.assoc_count; ++j) {
    const anl_sexpr *btype = tpl.assoc[j].type;
    if (tpl.type_params_inner != NULL) {
      btype = gen_subst_params_expr(g, btype, tpl.type_params_inner,
                                    match_args, match_arg_count);
      if (btype == NULL) {
        ok = false;
        break;
      }
    }
    if (!gen_reserve(g, (void **)&eff_assoc, &eff_assoc_cap, j + 1u,
                     sizeof(anl_gen_assoc_binding),
                     _Alignof(anl_gen_assoc_binding))) {
      ok = false;
      break;
    }
    eff_assoc[j].name = tpl.assoc[j].name;
    eff_assoc[j].type = btype;
    eff_assoc[j].params_inner = tpl.assoc[j].params_inner;
    eff_assoc[j].arity = tpl.assoc[j].arity;
  }
  anl_gen_impl_method *new_methods = NULL;
  size_t new_cap = 0u;
  size_t new_count = 0u;
  for (size_t j = 0; ok && j < tpl.method_count; ++j) {
    const anl_gen_impl_method tm = tpl.methods[j];
    char *symbol = NULL;
    size_t symbol_len = 0u;
    if (!gen_make_impl_symbol(g, trait_name, key, key_len, tm.name, &symbol,
                              &symbol_len)) {
      ok = false;
      break;
    }
    const anl_sexpr *tdecl = tm.template_decl != NULL
                                 ? tm.template_decl : tm.decl;
    anl_span mspan = tdecl != NULL ? tdecl->span : (anl_span){0, 0};
    anl_sexpr *symbol_atom = gen_new_atom(g, symbol, symbol_len, mspan);
    if (symbol_atom == NULL) {
      ok = false;
      break;
    }
    const anl_sexpr *sig_source = tdecl;
    const anl_sexpr *sig_out = NULL;
    bool sig_ok = true;
    if (tm.is_default) {
      if (!gen_make_default_method_decl(g, trait_decl, sig_source,
                                        concrete_type, eff_assoc,
                                        tpl.assoc_count, &sig_source)) {
        sig_ok = false;
      } else {
        sig_ok = gen_rewrite_fn(g, sig_source, NULL, requester, symbol_atom,
                                false, &sig_out);
      }
    } else {
      sig_ok = gen_rewrite_fn(g, sig_source, &subst, requester, symbol_atom,
                              false, &sig_out);
    }
    if (!sig_ok) {
      ok = false;
      break;
    }
    if (!gen_reserve(g, (void **)&new_methods, &new_cap, new_count + 1u,
                     sizeof(anl_gen_impl_method),
                     _Alignof(anl_gen_impl_method))) {
      ok = false;
      break;
    }
    anl_gen_impl_method *slot = &new_methods[new_count++];
    memset(slot, 0, sizeof(*slot));
    slot->name = tm.name;
    slot->decl = sig_out;
    slot->template_decl = tdecl;
    slot->symbol = symbol;
    slot->symbol_atom = symbol_atom;
    slot->is_default = tm.is_default;
  }
  if (ok && !gen_reserve(g, (void **)&g->impls, &g->impl_cap,
                         g->impl_count + 1u, sizeof(anl_gen_impl),
                         _Alignof(anl_gen_impl))) {
    ok = false;
  }
  g->impl_stack_len -= 1u;
  g->impl_resolve_depth -= 1u;
  if (!ok) return false;
  anl_gen_impl *impl = &g->impls[g->impl_count];
  memset(impl, 0, sizeof(*impl));
  impl->decl = tpl.decl;
  impl->trait_name = trait_name;
  impl->target = concrete_type;
  impl->type_key = key;
  impl->type_key_len = key_len;
  impl->inst_params = tpl.type_params_inner;
  impl->inst_args = match_args;
  impl->inst_arg_count = match_arg_count;
  impl->assoc = eff_assoc;
  impl->assoc_count = tpl.assoc_count;
  impl->assoc_consts = tpl.assoc_consts;
  impl->assoc_const_count = tpl.assoc_const_count;
  impl->methods = new_methods;
  impl->method_count = new_count;
  impl->method_cap = new_cap;
  g->impl_count += 1u;
  g->has_traits = true;
  if (out_impl != NULL) *out_impl = impl;
  return true;
}

static bool gen_check_instance_bounds(anl_gen_ctx *g, const anl_sexpr *tpl_decl,
                                      const anl_gen_subst *subst,
                                      anl_gen_instance *requester) {
  const anl_sexpr *bounds = find_fn_field(tpl_decl, "bounds");
  if (bounds == NULL) bounds = find_fn_field(tpl_decl, "where");
  if (bounds == NULL) return true;
  for (size_t i = 1; i < bounds->as.list.len; ++i) {
    const anl_sexpr *ob = bounds->as.list.items[i];
    if (!is_list(ob) || ob->as.list.len != 2u ||
        !is_atom(ob->as.list.items[0])) {
      return gen_fail(g, ob, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "malformed trait bound obligation");
    }
    const anl_sexpr *trait_name = ob->as.list.items[0];
    if (gen_find_trait_decl(g, trait_name) == NULL) {
      return gen_fail_fmt(g, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown trait %.*s",
                          (int)trait_name->as.atom.len,
                          trait_name->as.atom.data);
    }
    const anl_sexpr *concrete = NULL;
    if (!gen_rewrite_type(g, ob->as.list.items[1], subst, false, requester,
                          &concrete)) {
      return false;
    }
    const anl_gen_impl *found = NULL;
    if (!gen_resolve_impl(g, trait_name, concrete, ob, requester, &found)) {
      return false;
    }
  }
  return true;
}

static bool gen_generate_impl_fns(anl_gen_ctx *g) {
  for (size_t i = 0; i < g->impl_count; ++i) {
    if (g->impls[i].is_template || g->impls[i].generated) continue;
    g->impls[i].generated = true;
    size_t method_count = g->impls[i].method_count;
    const anl_sexpr *impl_target = g->impls[i].target;
    const anl_sexpr *inst_params = g->impls[i].inst_params;
    const anl_sexpr **inst_args = g->impls[i].inst_args;
    size_t inst_arg_count = g->impls[i].inst_arg_count;
    const anl_gen_assoc_binding *impl_assoc = g->impls[i].assoc;
    size_t impl_assoc_count = g->impls[i].assoc_count;
    const anl_sexpr *impl_trait_decl =
        gen_find_trait_decl(g, g->impls[i].trait_name);
    for (size_t j = 0; j < method_count; ++j) {
      const anl_gen_impl_method tm = g->impls[i].methods[j];
      const anl_sexpr *source = tm.template_decl != NULL
                                    ? tm.template_decl : tm.decl;
      const anl_sexpr *concrete = NULL;
      bool ok = true;
      if (tm.is_default) {
        if (!gen_make_default_method_decl(g, impl_trait_decl, source,
                                          impl_target, impl_assoc,
                                          impl_assoc_count, &source)) {
          return false;
        }
        ok = gen_rewrite_fn(g, source, NULL, NULL, tm.symbol_atom, true,
                            &concrete);
      } else if (inst_params != NULL) {
        anl_gen_subst subst;
        subst.params = inst_params;
        subst.args = inst_args;
        subst.arg_count = inst_arg_count;
        ok = gen_rewrite_fn(g, source, &subst, NULL, tm.symbol_atom, true,
                            &concrete);
      } else {
        ok = gen_rewrite_fn(g, source, NULL, NULL, tm.symbol_atom, true,
                            &concrete);
      }
      if (!ok) return false;
      if (!gen_reserve(g, (void **)&g->impl_fns, &g->impl_fn_cap,
                       g->impl_fn_count + 1u, sizeof(anl_gen_impl_fn),
                       _Alignof(anl_gen_impl_fn))) {
        return false;
      }
      anl_gen_impl_fn *slot = &g->impl_fns[g->impl_fn_count++];
      slot->symbol = tm.symbol;
      slot->symbol_len = strlen(tm.symbol);
      slot->decl = concrete;
    }
  }
  return true;
}

static bool gen_make_texts(anl_gen_ctx *g, const anl_sexpr **args,
                           size_t count, anl_gen_text **out) {
  anl_gen_text *texts = (anl_gen_text *)gen_alloc(
      g, (count > 0u ? count : 1u) * sizeof(anl_gen_text),
      _Alignof(anl_gen_text));
  if (texts == NULL) return false;
  memset(texts, 0, (count > 0u ? count : 1u) * sizeof(anl_gen_text));
  for (size_t i = 0; i < count; ++i) {
    anl_buf buf;
    anl_buf_init(&buf);
    if (!gen_canonical_type_text(g, &buf, args[i])) {
      anl_buf_free(&buf);
      return false;
    }
    size_t len = 0;
    char *data = gen_buf_finish(g, &buf, &len);
    if (data == NULL) return false;
    texts[i].data = data;
    texts[i].len = len;
  }
  *out = texts;
  return true;
}

static bool gen_make_symbol(anl_gen_ctx *g, bool is_type,
                            const anl_sexpr *tpl_name,
                            const anl_gen_text *texts, size_t count,
                            const char *region_text, size_t region_len,
                            char **out, size_t *out_len) {
  anl_buf buf;
  anl_buf_init(&buf);
  const char *prefix = is_type ? "anl_mono_t_" : "anl_mono_";
  bool ok = anl_buf_append(&buf, prefix, strlen(prefix)) &&
            gen_encode_component(g, &buf, g->module_id, g->module_id_len) &&
            anl_buf_append(&buf, "__", 2u) &&
            gen_encode_component(g, &buf, tpl_name->as.atom.data,
                                 tpl_name->as.atom.len) &&
            anl_buf_append(&buf, "__", 2u) &&
            gen_append_decimal(g, &buf, count);
  for (size_t i = 0; ok && i < count; ++i) {
    ok = anl_buf_append_byte(&buf, '_') &&
         gen_encode_component(g, &buf, texts[i].data, texts[i].len);
  }
  if (ok && region_text != NULL && region_len > 0u) {
    ok = anl_buf_append(&buf, "__r", 3u) &&
         gen_encode_component(g, &buf, region_text, region_len);
  }
  if (!ok) {
    g->oom = true;
    g->failed = true;
  }
  char *data = ok ? gen_buf_finish(g, &buf, out_len) : NULL;
  if (!ok) anl_buf_free(&buf);
  if (data == NULL) return false;
  *out = data;
  return true;
}

static bool gen_make_canonical_display(anl_gen_ctx *g,
                                       const anl_sexpr *tpl_name,
                                       const anl_gen_text *texts, size_t count,
                                       char **out, size_t *out_len) {
  anl_buf buf;
  anl_buf_init(&buf);
  bool ok = true;
  const char *name = tpl_name->as.atom.data;
  size_t name_len = tpl_name->as.atom.len;
  bool has_module_sep = false;
  for (size_t i = 0; i + 1u < name_len; ++i) {
    if (name[i] == '_' && name[i + 1u] == '_') {
      has_module_sep = true;
      break;
    }
  }
  if (has_module_sep) {
    /* Imported declarations are inlined by the import expander with their
     * module-qualified name mangled by replacing '.' with "__". */
    for (size_t i = 0; ok && i < name_len; ++i) {
      if (name[i] == '_' && i + 1u < name_len && name[i + 1u] == '_') {
        ok = anl_buf_append_byte(&buf, '.');
        i += 1u;
      } else {
        ok = anl_buf_append_byte(&buf, (unsigned char)name[i]);
      }
    }
  } else {
    if (g->module_id_len > 0u) {
      ok = anl_buf_append(&buf, g->module_id, g->module_id_len) &&
           anl_buf_append_byte(&buf, '.');
    }
    if (ok) ok = anl_buf_append(&buf, name, name_len);
  }
  if (ok) ok = anl_buf_append_byte(&buf, '<');
  for (size_t i = 0; ok && i < count; ++i) {
    if (i > 0u && !anl_buf_append_byte(&buf, ',')) {
      ok = false;
      break;
    }
    if (!anl_buf_append(&buf, texts[i].data, texts[i].len)) ok = false;
  }
  if (ok && !anl_buf_append_byte(&buf, '>')) ok = false;
  if (!ok) {
    g->oom = true;
    g->failed = true;
    anl_buf_free(&buf);
    return false;
  }
  char *data = gen_buf_finish(g, &buf, out_len);
  if (data == NULL) return false;
  *out = data;
  return true;
}

static bool gen_make_display(anl_gen_ctx *g, bool include_module,
                             const anl_sexpr *tpl_name,
                             const anl_gen_text *texts, size_t count,
                             char **out) {
  anl_buf buf;
  anl_buf_init(&buf);
  bool ok = true;
  if (include_module && g->module_id_len > 0u) {
    ok = anl_buf_append(&buf, g->module_id, g->module_id_len) &&
         anl_buf_append_byte(&buf, '.');
  }
  if (ok) {
    ok = anl_buf_append(&buf, tpl_name->as.atom.data,
                        tpl_name->as.atom.len) &&
         anl_buf_append_byte(&buf, '<');
  }
  for (size_t i = 0; ok && i < count; ++i) {
    if (i > 0u && !anl_buf_append_byte(&buf, ',')) {
      ok = false;
      break;
    }
    if (!anl_buf_append(&buf, texts[i].data, texts[i].len)) ok = false;
  }
  if (ok && !anl_buf_append_byte(&buf, '>')) ok = false;
  if (!ok) {
    g->oom = true;
    g->failed = true;
    anl_buf_free(&buf);
    return false;
  }
  char *data = gen_buf_finish(g, &buf, NULL);
  if (data == NULL) return false;
  *out = data;
  return true;
}

static anl_gen_instance *gen_find_instance(anl_gen_ctx *g, bool is_type,
                                           const char *symbol,
                                           size_t symbol_len) {
  for (size_t i = 0; i < g->inst_count; ++i) {
    anl_gen_instance *inst = g->insts[i];
    if (inst->is_type != is_type) continue;
    if (inst->name->as.atom.len == symbol_len &&
        memcmp(inst->name->as.atom.data, symbol, symbol_len) == 0) {
      return inst;
    }
  }
  return NULL;
}

static bool gen_symbol_conflicts_orig(anl_gen_ctx *g, const char *symbol,
                                      size_t symbol_len) {
  if (g->module->types != NULL) {
    const anl_sexpr *section = g->module->types;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *decl = section->as.list.items[i];
      if (!is_form(decl, "type") || decl->as.list.len < 3u) continue;
      const anl_sexpr *name = decl->as.list.items[2];
      if (is_atom(name) && gen_atom_is_name(name, symbol, symbol_len)) {
        return true;
      }
    }
  }
  const anl_sexpr *sections[2] = {g->module->imports, g->module->functions};
  for (size_t s = 0; s < 2u; ++s) {
    const anl_sexpr *section = sections[s];
    if (section == NULL) continue;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *fn = section->as.list.items[i];
      if (!is_form(fn, "fn") || fn->as.list.len < 2u) continue;
      const anl_sexpr *name = fn->as.list.items[1];
      if (is_atom(name) && gen_atom_is_name(name, symbol, symbol_len)) {
        return true;
      }
    }
  }
  return false;
}

static bool gen_tuple_strictly_less(const size_t *a, size_t ac,
                                    const size_t *b, size_t bc) {
  size_t n = ac < bc ? ac : bc;
  for (size_t i = 0; i < n; ++i) {
    if (a[i] != b[i]) return a[i] < b[i];
  }
  return ac < bc;
}

static bool gen_check_cycle(anl_gen_ctx *g, const anl_sexpr *tpl_decl,
                            anl_gen_instance *parent, const size_t *new_sizes,
                            size_t new_count, const char *new_short,
                            anl_span at_span) {
  if (parent == NULL || g->stack_len == 0u) return true;
  size_t start = g->stack_len;
  for (size_t i = g->stack_len; i > 0u; --i) {
    if (g->stack[i - 1u]->tpl_decl == tpl_decl) {
      start = i - 1u;
      break;
    }
  }
  if (start == g->stack_len) return true;
  bool all_decrease = true;
  for (size_t i = start; i < g->stack_len; ++i) {
    const anl_gen_instance *p = g->stack[i];
    const size_t *cs = NULL;
    size_t cc = 0;
    if (i + 1u < g->stack_len) {
      const anl_gen_instance *child = g->stack[i + 1u];
      cs = child->arg_sizes;
      cc = child->arg_count;
    } else {
      cs = new_sizes;
      cc = new_count;
    }
    if (!gen_tuple_strictly_less(cs, cc, p->arg_sizes, p->arg_count)) {
      all_decrease = false;
      break;
    }
  }
  if (all_decrease) return true;
  anl_buf buf;
  anl_buf_init(&buf);
  bool ok = anl_buf_append(&buf, "infinite generic instantiation: ",
                           strlen("infinite generic instantiation: "));
  for (size_t i = start; ok && i < g->stack_len; ++i) {
    const char *name = g->stack[i]->short_display;
    ok = anl_buf_append(&buf, name, strlen(name)) &&
         anl_buf_append(&buf, " -> ", 4u);
  }
  if (ok) {
    ok = anl_buf_append(&buf, new_short, strlen(new_short));
  }
  if (!ok) {
    g->oom = true;
    g->failed = true;
    anl_buf_free(&buf);
    return false;
  }
  char *message = gen_buf_finish(g, &buf, NULL);
  if (message == NULL) return false;
  return gen_diag(g, at_span, ANL_DIAG_TYPE_INVALID, "TYPE", message);
}

static bool gen_push_stack(anl_gen_ctx *g, anl_gen_instance *inst) {
  if (!gen_reserve(g, (void **)&g->stack, &g->stack_cap, g->stack_len + 1u,
                   sizeof(anl_gen_instance *), _Alignof(anl_gen_instance *))) {
    return false;
  }
  g->stack[g->stack_len++] = inst;
  return true;
}

static bool gen_register_instance(anl_gen_ctx *g, anl_gen_instance *inst) {
  if (!gen_reserve(g, (void **)&g->insts, &g->inst_cap, g->inst_count + 1u,
                   sizeof(anl_gen_instance *), _Alignof(anl_gen_instance *))) {
    return false;
  }
  g->insts[g->inst_count++] = inst;
  return true;
}

static bool gen_prepare_instance(anl_gen_ctx *g, bool is_type,
                                 const anl_sexpr *tpl_decl,
                                 const anl_sexpr *tpl_name,
                                 const anl_sexpr *tpl_params,
                                 const anl_sexpr **args, size_t arg_count,
                                 const char *symbol, size_t symbol_len,
                                 const char *display, const char *short_display,
                                 anl_gen_instance *parent, size_t depth,
                                 anl_span at_span, anl_gen_instance **out) {
  if (gen_symbol_conflicts_orig(g, symbol, symbol_len)) {
    char msg[256];
    int n = snprintf(msg, sizeof(msg),
                     "generated instance name %.*s conflicts with an existing "
                     "declaration", (int)symbol_len, symbol);
    if (n < 0) n = 0;
    if ((size_t)n >= sizeof(msg)) n = (int)sizeof(msg) - 1;
    char *copy = (char *)gen_alloc(g, (size_t)n + 1u, 1);
    if (copy == NULL) return false;
    memcpy(copy, msg, (size_t)n);
    copy[n] = '\0';
    gen_fail(g, NULL, ANL_DIAG_DUPLICATE_NAME, "NAME", copy);
    return false;
  }
  for (size_t i = 0; i < g->inst_count; ++i) {
    if (g->insts[i]->name->as.atom.len == symbol_len &&
        memcmp(g->insts[i]->name->as.atom.data, symbol, symbol_len) == 0) {
      gen_fail_fmt(g, NULL, ANL_DIAG_DUPLICATE_NAME, "NAME",
                   "generated instance name %.*s conflicts with an existing "
                   "declaration", (int)symbol_len, symbol);
      return false;
    }
  }
  if (depth > ANL_GEN_MAX_DEPTH) {
    return gen_diag(g, at_span, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "generic instantiation depth limit (32) exceeded");
  }
  if (g->inst_count >= ANL_GEN_MAX_INSTANCES) {
    return gen_diag(g, at_span, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "generic instance limit (1024) exceeded");
  }
  size_t *arg_sizes = (size_t *)gen_alloc(
      g, (arg_count > 0u ? arg_count : 1u) * sizeof(size_t),
      _Alignof(size_t));
  if (arg_sizes == NULL) return false;
  for (size_t i = 0; i < arg_count; ++i) {
    if (!gen_type_size(g, args[i], 0, &arg_sizes[i])) return false;
  }
  /* The generated symbol is an atom; its span points at the request site. */
  anl_gen_instance *inst = (anl_gen_instance *)gen_alloc(
      g, sizeof(anl_gen_instance), _Alignof(anl_gen_instance));
  if (inst == NULL) return false;
  memset(inst, 0, sizeof(*inst));
  inst->is_type = is_type;
  inst->generated = false;
  inst->name = gen_new_atom(g, symbol, symbol_len, at_span);
  if (inst->name == NULL) return false;
  inst->tpl_decl = tpl_decl;
  inst->tpl_name = tpl_name;
  inst->tpl_params = tpl_params;
  inst->arg_count = arg_count;
  if (arg_count > 0u) {
    const anl_sexpr **arg_copy = (const anl_sexpr **)gen_alloc(
        g, arg_count * sizeof(const anl_sexpr *), _Alignof(const anl_sexpr *));
    if (arg_copy == NULL) return false;
    for (size_t i = 0; i < arg_count; ++i) arg_copy[i] = args[i];
    inst->args = arg_copy;
  }
  inst->arg_sizes = arg_sizes;
  inst->display = (char *)display;
  inst->short_display = (char *)short_display;
  inst->depth = depth;
  inst->parent = parent;
  if (!gen_register_instance(g, inst)) return false;
  *out = inst;
  return true;
}

static bool gen_make_concrete_type(anl_gen_ctx *g, const anl_sexpr *decl,
                                   const anl_sexpr *new_name,
                                   bool is_template,
                                   const anl_gen_subst *subst,
                                   anl_gen_instance *requester,
                                   const anl_sexpr **out) {
  if (!is_form(decl, "type") || decl->as.list.len < 3u) {
    *out = decl;
    return true;
  }
  const anl_sexpr **src = (const anl_sexpr **)decl->as.list.items;
  const size_t src_len = decl->as.list.len;
  const anl_sexpr **items = (const anl_sexpr **)gen_alloc(
      g, (src_len + 1u) * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (items == NULL) return false;
  size_t count = 0;
  items[count++] = src[0];
  items[count++] = src[1];
  items[count++] = new_name != NULL ? new_name : src[2];
  size_t start = is_template ? 4u : 3u;
  for (size_t i = start; i < src_len; ++i) {
    const anl_sexpr *part = src[i];
    if (is_form(part, "type-params")) continue;
    if (is_form(part, "field") && part->as.list.len == 3u) {
      const anl_sexpr *field_type = NULL;
      if (!gen_rewrite_type(g, part->as.list.items[2], subst, false,
                            requester, &field_type)) {
        return false;
      }
      const anl_sexpr *field_items[3] = {part->as.list.items[0],
                                         part->as.list.items[1], field_type};
      anl_sexpr *field = gen_new_list(g, field_items, 3u, part->span);
      if (field == NULL) return false;
      items[count++] = field;
    } else if (is_form(part, "variant")) {
      const anl_sexpr **vsrc = (const anl_sexpr **)part->as.list.items;
      size_t vlen = part->as.list.len;
      const anl_sexpr **vitems = (const anl_sexpr **)gen_alloc(
          g, (vlen > 0u ? vlen : 1u) * sizeof(anl_sexpr *),
          _Alignof(anl_sexpr *));
      if (vitems == NULL) return false;
      size_t vcount = 0;
      for (size_t j = 0; j < vlen; ++j) {
        if (j >= 2u && is_form(vsrc[j], "field") &&
            vsrc[j]->as.list.len == 3u) {
          const anl_sexpr *field_type = NULL;
          if (!gen_rewrite_type(g, vsrc[j]->as.list.items[2], subst, false,
                                requester, &field_type)) {
            return false;
          }
          const anl_sexpr *field_items[3] = {vsrc[j]->as.list.items[0],
                                             vsrc[j]->as.list.items[1],
                                             field_type};
          anl_sexpr *field = gen_new_list(g, field_items, 3u, vsrc[j]->span);
          if (field == NULL) return false;
          vitems[vcount++] = field;
        } else {
          vitems[vcount++] = vsrc[j];
        }
      }
      anl_sexpr *variant =
          gen_new_list(g, vitems, vcount, part->span);
      if (variant == NULL) return false;
      items[count++] = variant;
    } else {
      items[count++] = part;
    }
  }
  anl_sexpr *result = gen_new_list(g, items, count, decl->span);
  if (result == NULL) return false;
  *out = result;
  return true;
}

static bool gen_request_type(anl_gen_ctx *g, const anl_gen_type_tpl *tpl,
                             const anl_sexpr **args, size_t arg_count,
                             anl_gen_instance *requester, anl_span at_span,
                             const anl_sexpr **out) {
  anl_gen_text *texts = NULL;
  if (!gen_make_texts(g, args, arg_count, &texts)) return false;
  char *symbol = NULL;
  size_t symbol_len = 0;
  if (!gen_make_symbol(g, true, tpl->name, texts, arg_count, NULL, 0u,
                       &symbol, &symbol_len)) {
    return false;
  }
  anl_gen_instance *existing = gen_find_instance(g, true, symbol, symbol_len);
  if (existing != NULL) {
    *out = existing->name;
    return true;
  }
  char *display = NULL;
  char *short_display = NULL;
  if (!gen_make_display(g, true, tpl->name, texts, arg_count, &display) ||
      !gen_make_display(g, false, tpl->name, texts, arg_count,
                        &short_display)) {
    return false;
  }
  size_t depth = requester != NULL ? requester->depth + 1u : 1u;
  if (requester != NULL) {
    size_t *sizes = (size_t *)gen_alloc(
        g, (arg_count > 0u ? arg_count : 1u) * sizeof(size_t),
        _Alignof(size_t));
    if (sizes == NULL) return false;
    for (size_t i = 0; i < arg_count; ++i) {
      if (!gen_type_size(g, args[i], 0, &sizes[i])) return false;
    }
    if (!gen_check_cycle(g, tpl->decl, requester, sizes, arg_count,
                         short_display, at_span)) {
      return false;
    }
  }
  if (depth > ANL_GEN_MAX_DEPTH) {
    return gen_diag(g, at_span, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "generic instantiation depth limit (32) exceeded");
  }
  if (g->inst_count >= ANL_GEN_MAX_INSTANCES) {
    return gen_diag(g, at_span, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "generic instance limit (1024) exceeded");
  }
  anl_gen_instance *inst = NULL;
  if (!gen_prepare_instance(g, true, tpl->decl, tpl->name, tpl->params_inner,
                            args, arg_count, symbol, symbol_len, display,
                            short_display, requester, depth, at_span, &inst)) {
    return false;
  }
  anl_gen_subst subst;
  subst.params = tpl->params_inner;
  subst.args = inst->args;
  subst.arg_count = inst->arg_count;
  if (!gen_push_stack(g, inst)) return false;
  const anl_sexpr *decl = NULL;
  bool ok = gen_make_concrete_type(g, tpl->decl, inst->name, true, &subst,
                                   inst, &decl);
  g->stack_len -= 1u;
  if (!ok) return false;
  inst->arg_texts = texts;
  inst->decl = decl;
  inst->generated = true;
  if (!gen_add_layout_type(g, decl)) return false;
  *out = inst->name;
  return true;
}

static bool gen_lookup_param(const anl_gen_subst *subst,
                             const anl_sexpr *atom, size_t *out_idx) {
  if (subst == NULL || subst->params == NULL || !is_atom(atom)) return false;
  const anl_sexpr *params = subst->params;
  if (!is_list(params)) return false;
  for (size_t i = 0; i < params->as.list.len; ++i) {
    if (atoms_equal(params->as.list.items[i], atom)) {
      *out_idx = i;
      return true;
    }
  }
  return false;
}

static bool gen_rewrite_type(anl_gen_ctx *g, const anl_sexpr *t,
                             const anl_gen_subst *subst, bool arg_context,
                             anl_gen_instance *requester,
                             const anl_sexpr **out) {
  if (t == NULL) {
    *out = NULL;
    return true;
  }
  if (is_atom(t)) {
    if (is_128bit_int_type_atom_chk(t)) {
      return gen_fail(g, t, ANL_DIAG_UNSUPPORTED, "TYPE",
                      "128-bit integer types (i128/u128) are not supported");
    }
    size_t idx = 0;
    if (gen_lookup_param(subst, t, &idx)) {
      if (idx >= subst->arg_count) {
        return gen_fail_fmt(g, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                            "type argument contains unbound type parameter %.*s",
                            (int)t->as.atom.len, t->as.atom.data);
      }
      *out = subst->args[idx];
      return true;
    }
    if (is_primitive_type_name_chk(t)) {
      *out = t;
      return true;
    }
    const anl_gen_type_tpl *tpl = gen_find_type_tpl(g, t);
    if (tpl != NULL) {
      size_t arity = tpl->params_inner->as.list.len;
      return gen_fail_fmt(g, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                          "type %.*s expects %zu type argument%s, got 0",
                          (int)t->as.atom.len, t->as.atom.data, arity,
                          arity == 1u ? "" : "s");
    }
    if (gen_type_is_concrete(g, t)) {
      *out = t;
      return true;
    }
    if (arg_context) {
      return gen_fail_fmt(g, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "type argument contains unbound type parameter %.*s",
                          (int)t->as.atom.len, t->as.atom.data);
    }
    return gen_fail_fmt(g, t, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown type %.*s", (int)t->as.atom.len,
                        t->as.atom.data);
  }
  if (!is_list(t) || t->as.list.len == 0u) {
    return gen_fail(g, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "invalid type expression");
  }
  const anl_sexpr **items = (const anl_sexpr **)t->as.list.items;
  const size_t len = t->as.list.len;
  const anl_sexpr *head = items[0];
  if (!is_atom(head)) {
    return gen_fail(g, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "type form must start with an atom");
  }
  if (atom_is(head, "dyn")) {
    if (len != 2u || !is_atom(items[1])) {
      return gen_fail(g, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "dyn type must be (dyn TRAIT)");
    }
    const anl_sexpr *trait_decl = gen_find_trait_decl(g, items[1]);
    if (trait_decl == NULL) {
      if (g->trait_decl_count > 0u) {
        return gen_fail_fmt(g, items[1], ANL_DIAG_UNKNOWN_NAME, "NAME",
                            "unknown trait %.*s",
                            (int)items[1]->as.atom.len,
                            items[1]->as.atom.data);
      }
      *out = t;
      return true;
    }
    if (!chk_require_trait_object_safe(g->chk, items[1], trait_decl, t)) {
      g->failed = true;
      return false;
    }
    *out = t;
    return true;
  }
  if (atom_is(head, "own") || atom_is(head, "shared") ||
      atom_is(head, "result") || atom_is(head, "ptr") ||
      atom_is(head, "ptr-mut") || atom_is(head, "rawptr") ||
      atom_is(head, "rawptr-mut")) {
    if (len != 2u) {
      return gen_fail(g, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "type form takes one argument");
    }
    const anl_sexpr *inner = NULL;
    if (!gen_rewrite_type(g, items[1], subst, arg_context, requester,
                          &inner)) {
      return false;
    }
    const anl_sexpr *parts[2] = {head, inner};
    *out = gen_new_list(g, parts, 2u, t->span);
    return *out != NULL;
  }
  if (atom_is(head, "array")) {
    if (len != 3u) {
      return gen_fail(g, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "array type takes an element type and length");
    }
    const anl_sexpr *elem = NULL;
    if (!gen_rewrite_type(g, items[1], subst, arg_context, requester,
                          &elem)) {
      return false;
    }
    const anl_sexpr *parts[3] = {head, elem, items[2]};
    *out = gen_new_list(g, parts, 3u, t->span);
    return *out != NULL;
  }
  if (atom_is(head, "ref") || atom_is(head, "ref-mut") ||
      atom_is(head, "slice") || atom_is(head, "slice-mut")) {
    if (len != 3u) {
      return gen_fail(g, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "reference type takes a region and a type");
    }
    const anl_sexpr *inner = NULL;
    if (!gen_rewrite_type(g, items[2], subst, arg_context, requester,
                          &inner)) {
      return false;
    }
    const anl_sexpr *parts[3] = {head, items[1], inner};
    *out = gen_new_list(g, parts, 3u, t->span);
    return *out != NULL;
  }
  if (atom_is(head, "ptr-const") || atom_is(head, "ffi")) {
    *out = t;
    return true;
  }
  if (atom_is(head, "closure") || atom_is(head, "capture-env")) {
    const bool is_closure = atom_is(head, "closure");
    const anl_sexpr **new_items = (const anl_sexpr **)gen_alloc(
        g, len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
    if (new_items == NULL) return false;
    for (size_t i = 0; i < len; ++i) new_items[i] = items[i];
    for (size_t i = 1; i < len; ++i) {
      const anl_sexpr *it = items[i];
      if (!is_closure) {
        if (!is_list(it) || it->as.list.len < 2u) continue;
        const anl_sexpr *cty = NULL;
        if (!gen_rewrite_type(g, it->as.list.items[it->as.list.len - 1u],
                              subst, false, requester, &cty)) {
          return false;
        }
        const anl_sexpr **cparts = (const anl_sexpr **)gen_alloc(
            g, it->as.list.len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
        if (cparts == NULL) return false;
        for (size_t j = 0; j < it->as.list.len; ++j) {
          cparts[j] = j + 1u == it->as.list.len ? cty : it->as.list.items[j];
        }
        new_items[i] = gen_new_list(g, cparts, it->as.list.len, it->span);
        if (new_items[i] == NULL) return false;
        continue;
      }
      if (is_form(it, "params")) {
        const anl_sexpr **pparts = (const anl_sexpr **)gen_alloc(
            g, it->as.list.len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
        if (pparts == NULL) return false;
        pparts[0] = it->as.list.items[0];
        for (size_t j = 1; j < it->as.list.len; ++j) {
          if (!gen_rewrite_type(g, it->as.list.items[j], subst, false,
                                requester, &pparts[j])) {
            return false;
          }
        }
        new_items[i] = gen_new_list(g, pparts, it->as.list.len, it->span);
        if (new_items[i] == NULL) return false;
      } else if (is_form(it, "ret") && it->as.list.len == 2u) {
        const anl_sexpr *rtype = NULL;
        if (!gen_rewrite_type(g, it->as.list.items[1], subst, false,
                              requester, &rtype)) {
          return false;
        }
        const anl_sexpr *rparts[2] = {it->as.list.items[0], rtype};
        new_items[i] = gen_new_list(g, rparts, 2u, it->span);
        if (new_items[i] == NULL) return false;
      } else if (is_form(it, "captures")) {
        const anl_sexpr **cap_parts = (const anl_sexpr **)gen_alloc(
            g, it->as.list.len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
        if (cap_parts == NULL) return false;
        cap_parts[0] = it->as.list.items[0];
        for (size_t j = 1; j < it->as.list.len; ++j) {
          const anl_sexpr *cap = it->as.list.items[j];
          if (!is_list(cap) || cap->as.list.len < 2u) {
            cap_parts[j] = cap;
            continue;
          }
          const anl_sexpr *cty = NULL;
          if (!gen_rewrite_type(g, cap->as.list.items[cap->as.list.len - 1u],
                                subst, false, requester, &cty)) {
            return false;
          }
          const anl_sexpr **cp = (const anl_sexpr **)gen_alloc(
              g, cap->as.list.len * sizeof(anl_sexpr *),
              _Alignof(anl_sexpr *));
          if (cp == NULL) return false;
          for (size_t k = 0; k < cap->as.list.len; ++k) {
            cp[k] = k + 1u == cap->as.list.len ? cty : cap->as.list.items[k];
          }
          cap_parts[j] = gen_new_list(g, cp, cap->as.list.len, cap->span);
          if (cap_parts[j] == NULL) return false;
        }
        new_items[i] = gen_new_list(g, cap_parts, it->as.list.len, it->span);
        if (new_items[i] == NULL) return false;
      }
    }
    *out = gen_new_list(g, new_items, len, t->span);
    return *out != NULL;
  }
  if (atom_is(head, "fn")) {
    if (len != 4u && len != 5u) {
      return gen_fail(g, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "function type must be (fn (params TYPE...) (ret TYPE) "
                      "(effects ...))");
    }
    if (len == 5u) {
      const anl_sexpr *mark = items[4];
      if (!is_form(mark, "method") || mark->as.list.len < 2u ||
          mark->as.list.len > 3u || !is_atom(mark->as.list.items[1]) ||
          (!atom_is(mark->as.list.items[1], "shared") &&
           !atom_is(mark->as.list.items[1], "linear")) ||
          (mark->as.list.len == 3u && !is_ident_atom(mark->as.list.items[2]))) {
        return gen_fail(g, mark, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "malformed method value type marker");
      }
    }
    const anl_sexpr *params_form = items[1];
    const anl_sexpr *ret_form = items[2];
    if (!is_form(params_form, "params") || !is_form(ret_form, "ret") ||
        ret_form->as.list.len != 2u) {
      return gen_fail(g, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "malformed function type");
    }
    const anl_sexpr **pitems = (const anl_sexpr **)gen_alloc(
        g, (params_form->as.list.len > 0u ? params_form->as.list.len : 1u) *
               sizeof(anl_sexpr *),
        _Alignof(anl_sexpr *));
    if (pitems == NULL) return false;
    pitems[0] = params_form->as.list.items[0];
    for (size_t i = 1; i < params_form->as.list.len; ++i) {
      const anl_sexpr *ptype = NULL;
      if (!gen_rewrite_type(g, params_form->as.list.items[i], subst,
                            arg_context, requester, &ptype)) {
        return false;
      }
      pitems[i] = ptype;
    }
    anl_sexpr *new_params = gen_new_list(g, pitems,
                                         params_form->as.list.len,
                                         params_form->span);
    if (new_params == NULL) return false;
    const anl_sexpr *ret_type = NULL;
    if (!gen_rewrite_type(g, ret_form->as.list.items[1], subst, arg_context,
                          requester, &ret_type)) {
      return false;
    }
    const anl_sexpr *ritems[2] = {ret_form->as.list.items[0], ret_type};
    anl_sexpr *new_ret = gen_new_list(g, ritems, 2u, ret_form->span);
    if (new_ret == NULL) return false;
    if (len == 5u) {
      const anl_sexpr *parts[5] = {head, new_params, new_ret, items[3],
                                   items[4]};
      *out = gen_new_list(g, parts, 5u, t->span);
      return *out != NULL;
    }
    const anl_sexpr *parts[4] = {head, new_params, new_ret, items[3]};
    *out = gen_new_list(g, parts, 4u, t->span);
    return *out != NULL;
  }
  if (atom_is(head, "assoc-type")) {
    if (len < 4u || !is_atom(items[1]) || !is_atom(items[2])) {
      return gen_fail(g, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "assoc-type must be (assoc-type TRAIT ITEM TYPE)");
    }
    const anl_sexpr *trait_name = items[1];
    const anl_sexpr *assoc_name = items[2];
    const anl_sexpr *trait_decl = gen_find_trait_decl(g, trait_name);
    if (trait_decl == NULL) {
      return gen_fail_fmt(g, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown trait %.*s",
                          (int)trait_name->as.atom.len,
                          trait_name->as.atom.data);
    }
    const anl_sexpr *assoc_decl =
        gen_trait_find_assoc_decl(trait_decl, assoc_name);
    if (assoc_decl == NULL) {
      return gen_fail_fmt(g, assoc_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown associated type %.*s.%.*s",
                          (int)trait_name->as.atom.len,
                          trait_name->as.atom.data,
                          (int)assoc_name->as.atom.len,
                          assoc_name->as.atom.data);
    }
    const size_t arity = gen_trait_assoc_arity(assoc_decl);
    const size_t got = len - 4u;
    if (arity == 0u) {
      if (len != 4u) {
        return gen_fail(g, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "assoc-type must be (assoc-type TRAIT ITEM TYPE)");
      }
    } else if (got != arity) {
      return gen_fail_fmt(
          g, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
          "associated type %.*s.%.*s expects %zu type argument%s, got %zu",
          (int)trait_name->as.atom.len, trait_name->as.atom.data,
          (int)assoc_name->as.atom.len, assoc_name->as.atom.data, arity,
          arity == 1u ? "" : "s", got);
    }
    const anl_sexpr *self_concrete = NULL;
    if (!gen_rewrite_type(g, items[3], subst, false, requester,
                          &self_concrete)) {
      return false;
    }
    const anl_sexpr **proj_args = NULL;
    if (arity > 0u) {
      proj_args = (const anl_sexpr **)gen_alloc(
          g, arity * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
      if (proj_args == NULL) return false;
      for (size_t i = 0; i < arity; ++i) {
        if (!gen_rewrite_type(g, items[4u + i], subst, true, requester,
                              &proj_args[i])) {
          return false;
        }
      }
    }
    anl_buf pbuf;
    anl_buf_init(&pbuf);
    bool pok = anl_buf_append(&pbuf, "(assoc-type ", 12u) &&
               anl_buf_append(&pbuf, trait_name->as.atom.data,
                              trait_name->as.atom.len) &&
               anl_buf_append_byte(&pbuf, ' ') &&
               anl_buf_append(&pbuf, assoc_name->as.atom.data,
                              assoc_name->as.atom.len) &&
               anl_buf_append_byte(&pbuf, ' ') &&
               gen_canonical_type_text(g, &pbuf, self_concrete);
    for (size_t i = 0; pok && i < arity; ++i) {
      pok = anl_buf_append_byte(&pbuf, ' ') &&
            gen_canonical_type_text(g, &pbuf, proj_args[i]);
    }
    if (pok) pok = anl_buf_append_byte(&pbuf, ')');
    if (!pok) {
      anl_buf_free(&pbuf);
      g->oom = true;
      g->failed = true;
      return false;
    }
    size_t pkey_len = 0u;
    char *pkey = gen_buf_finish(g, &pbuf, &pkey_len);
    if (pkey == NULL) return false;
    char *self_key = NULL;
    size_t self_key_len = 0u;
    if (!gen_canonical_type_key(g, self_concrete, &self_key, &self_key_len)) {
      return false;
    }
    for (size_t i = 0; i < g->projection_stack_len; ++i) {
      if (strcmp(g->projection_stack[i], pkey) == 0) {
        return gen_fail_fmt(g, t, ANL_DIAG_E_TRAIT_BOUND, "TYPE",
                            "recursive impl of trait %.*s for type %s",
                            (int)trait_name->as.atom.len,
                            trait_name->as.atom.data, self_key);
      }
    }
    if (g->projection_depth >= ANL_GEN_MAX_DEPTH ||
        g->projection_stack_len >= 64u) {
      return gen_fail(g, t, ANL_DIAG_E_TRAIT_BOUND, "TYPE",
                      "associated type projection depth limit (32) exceeded");
    }
    g->projection_stack[g->projection_stack_len++] = pkey;
    g->projection_depth += 1u;
    const anl_gen_impl *impl = NULL;
    bool ok = gen_resolve_impl(g, trait_name, self_concrete, t, requester,
                               &impl);
    const anl_sexpr *resolved = NULL;
    if (ok) {
      const anl_gen_assoc_binding *binding =
          gen_impl_assoc_binding_entry(impl, assoc_name);
      if (binding == NULL) {
        ok = gen_fail_fmt(g, t, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                          "impl %.*s is missing associated type %.*s",
                          (int)trait_name->as.atom.len,
                          trait_name->as.atom.data,
                          (int)assoc_name->as.atom.len,
                          assoc_name->as.atom.data);
      } else if (binding->arity != arity) {
        ok = gen_fail_fmt(
            g, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
            "associated type %.*s.%.*s expects %zu type argument%s, got %zu",
            (int)trait_name->as.atom.len, trait_name->as.atom.data,
            (int)assoc_name->as.atom.len, assoc_name->as.atom.data, arity,
            arity == 1u ? "" : "s", binding->arity);
      } else {
        const anl_sexpr *applied =
            gen_apply_assoc_binding(g, binding, proj_args, arity);
        if (applied == NULL) {
          ok = gen_fail_fmt(g, t, ANL_DIAG_TYPE_INVALID, "TYPE",
                            "impl associated type binding for %.*s must "
                            "declare %zu type parameter%s",
                            (int)assoc_name->as.atom.len,
                            assoc_name->as.atom.data, arity,
                            arity == 1u ? "" : "s");
        } else if (!gen_rewrite_type(g, applied, NULL, false, requester,
                                     &resolved)) {
          ok = false;
        }
      }
    }
    g->projection_depth -= 1u;
    g->projection_stack_len -= 1u;
    if (!ok) return false;
    *out = resolved;
    return true;
  }
  /* Type application (Ctor T...). */
  size_t param_idx = 0;
  if (gen_lookup_param(subst, head, &param_idx)) {
    (void)param_idx;
    return gen_fail_fmt(g, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "type parameter %.*s cannot be applied to type "
                        "arguments",
                        (int)head->as.atom.len, head->as.atom.data);
  }
  const anl_gen_type_tpl *tpl = gen_find_type_tpl(g, head);
  if (tpl == NULL) {
    if (gen_find_non_generic_type(g, head) != NULL ||
        gen_type_is_concrete(g, head)) {
      return gen_fail_fmt(g, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "type %.*s is not generic",
                          (int)head->as.atom.len, head->as.atom.data);
    }
    if (arg_context) {
      return gen_fail_fmt(g, head, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "type argument contains unbound type parameter %.*s",
                          (int)head->as.atom.len, head->as.atom.data);
    }
    return gen_fail_fmt(g, head, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown type %.*s", (int)head->as.atom.len,
                        head->as.atom.data);
  }
  size_t arity = tpl->params_inner->as.list.len;
  if (len - 1u != arity) {
    return gen_fail_fmt(g, t, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "type %.*s expects %zu type argument%s, got %zu",
                        (int)head->as.atom.len, head->as.atom.data, arity,
                        arity == 1u ? "" : "s", len - 1u);
  }
  const anl_sexpr **app_args = (const anl_sexpr **)gen_alloc(
      g, (arity > 0u ? arity : 1u) * sizeof(const anl_sexpr *),
      _Alignof(const anl_sexpr *));
  if (app_args == NULL) return false;
  for (size_t i = 0; i < arity; ++i) {
    if (!gen_rewrite_type(g, items[i + 1u], subst, true, requester,
                          &app_args[i])) {
      return false;
    }
  }
  const anl_sexpr *inst_name = NULL;
  if (!gen_request_type(g, tpl, app_args, arity, requester, t->span,
                        &inst_name)) {
    return false;
  }
  *out = inst_name;
  return true;
}

static bool gen_rewrite_call_inst(anl_gen_ctx *g, const anl_sexpr *target,
                                  const anl_gen_subst *subst,
                                  anl_gen_instance *requester,
                                  const anl_sexpr **out) {
  const anl_sexpr **items = (const anl_sexpr **)target->as.list.items;
  if (target->as.list.len < 2u || !is_atom(items[1])) {
    return gen_fail(g, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "inst must be (inst NAME TYPE...)");
  }
  const anl_sexpr *name = items[1];
  const anl_gen_fn_tpl *tpl = gen_find_fn_tpl(g, name);
  if (tpl == NULL) {
    if (gen_find_non_generic_fn(g, name) != NULL) {
      return gen_fail_fmt(g, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "function %.*s is not generic",
                          (int)name->as.atom.len, name->as.atom.data);
    }
    return gen_fail_fmt(g, name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown function %.*s", (int)name->as.atom.len,
                        name->as.atom.data);
  }
  size_t arity = tpl->params_inner->as.list.len;
  size_t actual = target->as.list.len - 2u;
  if (actual != arity) {
    return gen_fail_fmt(g, target, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "function %.*s expects %zu type argument%s, got %zu",
                        (int)name->as.atom.len, name->as.atom.data, arity,
                        arity == 1u ? "" : "s", actual);
  }
  const anl_sexpr **args = (const anl_sexpr **)gen_alloc(
      g, (arity > 0u ? arity : 1u) * sizeof(const anl_sexpr *),
      _Alignof(const anl_sexpr *));
  if (args == NULL) return false;
  for (size_t i = 0; i < arity; ++i) {
    if (!gen_rewrite_type(g, items[i + 2u], subst, true, requester,
                          &args[i])) {
      return false;
    }
  }
  const anl_sexpr *symbol = NULL;
  if (!gen_request_function(g, tpl, args, arity, requester, target->span,
                            &symbol)) {
    return false;
  }
  *out = symbol;
  return true;
}

static bool gen_const_u64(anl_gen_ctx *g, anl_span span, size_t value,
                          const anl_sexpr **out) {
  char num[32];
  int n = snprintf(num, sizeof(num), "%zu", value);
  if (n < 0 || (size_t)n >= sizeof(num)) {
    g->oom = true;
    g->failed = true;
    return false;
  }
  anl_sexpr *head = gen_new_atom(g, "const", 5u, span);
  anl_sexpr *type = gen_new_atom(g, "u64", 3u, span);
  anl_sexpr *lit = gen_new_atom(g, num, (size_t)n, span);
  if (head == NULL || type == NULL || lit == NULL) return false;
  const anl_sexpr *parts[3] = {head, type, lit};
  *out = gen_new_list(g, parts, 3u, span);
  return *out != NULL;
}

static bool gen_lookup_value_type_concrete(anl_gen_ctx *g,
                                            const anl_sexpr *atom,
                                            const anl_sexpr **out) {
  if (!is_atom(atom)) return false;
  if (atom->as.atom.len >= 2u && atom->as.atom.data[0] == '%') {
    for (size_t i = g->temp_type_count; i > 0u; --i) {
      const anl_gen_temp_type *tt = &g->temp_types[i - 1u];
      if (atoms_equal(tt->name, atom)) {
        *out = tt->type;
        return true;
      }
    }
    return false;
  }
  if (atom->as.atom.len >= 2u && atom->as.atom.data[0] == '$') {
    const char *nm = atom->as.atom.data + 1u;
    size_t nl = atom->as.atom.len - 1u;
    for (size_t i = g->local_count; i > 0u; --i) {
      const anl_sexpr *ln = g->locals[i - 1u].name;
      if (is_atom(ln) && ln->as.atom.len == nl &&
          memcmp(ln->as.atom.data, nm, nl) == 0) {
        *out = g->locals[i - 1u].type;
        return true;
      }
    }
  }
  return false;
}

static bool gen_place_type_concrete(anl_gen_ctx *g, const anl_sexpr *place,
                                    const anl_sexpr **out) {
  if (is_atom(place)) {
    return gen_lookup_value_type_concrete(g, place, out);
  }
  if (is_form(place, "deref") && place->as.list.len == 2u) {
    const anl_sexpr *base = NULL;
    if (!gen_place_type_concrete(g, place->as.list.items[1], &base)) {
      return false;
    }
    const anl_sexpr *inner = gen_pointee_type(base);
    if (inner == NULL) return false;
    *out = inner;
    return true;
  }
  if (is_form(place, "field") && place->as.list.len == 3u &&
      is_atom(place->as.list.items[2])) {
    const anl_sexpr *base = NULL;
    if (!gen_place_type_concrete(g, place->as.list.items[1], &base) ||
        !is_atom(base)) {
      return false;
    }
    const anl_sexpr *decl = anl_layout_find_type_decl(g->layout_list, base);
    if (decl == NULL) return false;
    for (size_t i = 3u; i < decl->as.list.len; ++i) {
      const anl_sexpr *field = decl->as.list.items[i];
      if (is_form(field, "field") && field->as.list.len == 3u &&
          atoms_equal(field->as.list.items[1], place->as.list.items[2])) {
        *out = field->as.list.items[2];
        return true;
      }
    }
  }
  return false;
}

static bool gen_find_fn_ret_type_concrete(anl_gen_ctx *g,
                                          const anl_sexpr *name,
                                          const anl_sexpr **out) {
  if (!is_atom(name)) return false;
  const anl_sexpr *sections[2] = {g->module->imports, g->module->functions};
  for (size_t s = 0; s < 2u; ++s) {
    const anl_sexpr *section = sections[s];
    if (section == NULL) continue;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *fn = section->as.list.items[i];
      if (!is_form(fn, "fn") || fn->as.list.len < 2u ||
          !atoms_equal(fn->as.list.items[1], name)) continue;
      const anl_sexpr *ret = find_fn_field(fn, "ret");
      if (ret != NULL && ret->as.list.len == 2u) {
        *out = ret->as.list.items[1];
        return true;
      }
    }
  }
  for (size_t i = 0; i < g->inst_count; ++i) {
    const anl_gen_instance *inst = g->insts[i];
    if (inst != NULL && !inst->is_type && inst->decl != NULL &&
        atoms_equal(inst->name, name)) {
      const anl_sexpr *ret = find_fn_field(inst->decl, "ret");
      if (ret != NULL && ret->as.list.len == 2u) {
        *out = ret->as.list.items[1];
        return true;
      }
    }
  }
  for (size_t i = 0; i < g->impl_count; ++i) {
    const anl_gen_impl *impl = &g->impls[i];
    if (impl->is_template) continue;
    for (size_t j = 0; j < impl->method_count; ++j) {
      const anl_gen_impl_method *m = &impl->methods[j];
      if (m->symbol_atom != NULL && atoms_equal(m->symbol_atom, name)) {
        const anl_sexpr *ret = find_fn_field(m->decl, "ret");
        if (ret != NULL && ret->as.list.len == 2u) {
          *out = ret->as.list.items[1];
          return true;
        }
      }
    }
  }
  return false;
}

static bool gen_infer_op_type_concrete(anl_gen_ctx *g, const anl_sexpr *expr,
                                       const anl_sexpr **out) {
  if (is_atom(expr)) {
    return gen_lookup_value_type_concrete(g, expr, out);
  }
  if (!is_list(expr) || expr->as.list.len == 0u ||
      !is_atom(expr->as.list.items[0])) {
    return false;
  }
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  const anl_sexpr *head = items[0];
  if (atom_is(head, "unsafe") && len == 2u && is_list(items[1])) {
    return gen_infer_op_type_concrete(g, items[1], out);
  }
  if ((atom_is(head, "dyn.make") || atom_is(head, "dyn.make.concrete")) &&
      len >= 2u && is_atom(items[1])) {
    const anl_sexpr *dyn_atom = gen_new_atom(g, "dyn", 3u, expr->span);
    if (dyn_atom == NULL) return false;
    const anl_sexpr *parts[2] = {dyn_atom, items[1]};
    *out = gen_new_list(g, parts, 2u, expr->span);
    return *out != NULL;
  }
  if (atom_is(head, "call.dyn.concrete") && len >= 10u) {
    *out = items[9];
    return true;
  }
  if (atom_is(head, "method.make.concrete") && len >= 6u) {
    *out = items[5];
    return true;
  }
  if (atom_is(head, "method.make.dyn") && len >= 7u) {
    *out = items[6];
    return true;
  }
  if ((atom_is(head, "borrow.shared") || atom_is(head, "borrow.mut") ||
       atom_is(head, "reborrow.shared") || atom_is(head, "reborrow.mut")) &&
      len == 4u && is_atom(items[2])) {
    const anl_sexpr *inner = NULL;
    if (atom_is(head, "borrow.shared") || atom_is(head, "borrow.mut")) {
      if (!gen_place_type_concrete(g, items[3], &inner)) return false;
    } else {
      const anl_sexpr *src = NULL;
      if (!gen_lookup_value_type_concrete(g, items[3], &src) ||
          !is_list(src) || src->as.list.len != 3u) {
        return false;
      }
      inner = src->as.list.items[2];
    }
    const bool is_mut = atom_is(head, "borrow.mut") ||
                        atom_is(head, "reborrow.mut");
    anl_sexpr *head_atom = gen_new_atom(g, is_mut ? "ref-mut" : "ref",
                                        is_mut ? 7u : 3u, expr->span);
    if (head_atom == NULL) return false;
    const anl_sexpr *parts[3] = {head_atom, items[2], inner};
    *out = gen_new_list(g, parts, 3u, expr->span);
    return *out != NULL;
  }
  if (atom_is(head, "shared.borrow") && len == 4u && is_atom(items[2])) {
    const anl_sexpr *handle = NULL;
    if (!gen_lookup_value_type_concrete(g, items[3], &handle) ||
        !is_list(handle) || handle->as.list.len != 2u) {
      return false;
    }
    anl_sexpr *head_atom = gen_new_atom(g, "ref", 3u, expr->span);
    if (head_atom == NULL) return false;
    const anl_sexpr *parts[3] = {head_atom, items[2],
                                 handle->as.list.items[1]};
    *out = gen_new_list(g, parts, 3u, expr->span);
    return *out != NULL;
  }
  if (atom_is(head, "const") && len >= 2u) {
    *out = items[1];
    return true;
  }
  if ((atom_is(head, "copy") || atom_is(head, "move")) && len == 2u) {
    return gen_place_type_concrete(g, items[1], out);
  }
  if ((atom_is(head, "make.struct") || atom_is(head, "make.enum") ||
       atom_is(head, "make.array")) && len >= 2u) {
    *out = items[1];
    return true;
  }
  if (atom_is(head, "array") && len >= 2u) {
    *out = items[1];
    return true;
  }
  if (atom_is(head, "call") && len >= 2u) {
    return gen_find_fn_ret_type_concrete(g, items[1], out);
  }
  if (atom_is(head, "arith") && len >= 4u) {
    *out = items[3];
    return true;
  }
  if ((atom_is(head, "bit") || atom_is(head, "float")) && len >= 3u) {
    *out = items[2];
    return true;
  }
  if (atom_is(head, "shift") && len >= 4u) {
    *out = items[3];
    return true;
  }
  if (atom_is(head, "unary") && len >= 3u) {
    size_t idx = (atom_is(items[1], "bitnot") || atom_is(items[1], "fneg"))
                     ? 2u : 3u;
    if (idx < len) {
      *out = items[idx];
      return true;
    }
  }
  if (atom_is(head, "cmp")) {
    *out = gen_new_atom(g, "bool", 4u, expr->span);
    return *out != NULL;
  }
  if (atom_is(head, "cast") && len >= 4u) {
    if (atom_is(items[1], "checked")) {
      const anl_sexpr *parts[2] = {
          gen_new_atom(g, "result", 6u, expr->span), items[3]};
      if (parts[0] == NULL || parts[1] == NULL) return false;
      *out = gen_new_list(g, parts, 2u, expr->span);
      return *out != NULL;
    }
    *out = items[3];
    return true;
  }
  if (atom_is(head, "select") && len >= 2u) {
    *out = items[1];
    return true;
  }
  if (atom_is(head, "string")) {
    *out = gen_new_atom(g, "string", 6u, expr->span);
    return *out != NULL;
  }
  if (atom_is(head, "str.len")) {
    *out = gen_new_atom(g, "u64", 3u, expr->span);
    return *out != NULL;
  }
  if (atom_is(head, "str.eq") || atom_is(head, "result.is-ok")) {
    *out = gen_new_atom(g, "bool", 4u, expr->span);
    return *out != NULL;
  }
  if (atom_is(head, "str.concat")) {
    *out = gen_new_atom(g, "string", 6u, expr->span);
    return *out != NULL;
  }
  if (atom_is(head, "tag")) {
    *out = gen_new_atom(g, "u32", 3u, expr->span);
    return *out != NULL;
  }
  return false;
}

static bool gen_record_temp_type(anl_gen_ctx *g, const anl_sexpr *instr) {
  if (!is_form(instr, "let") || instr->as.list.len != 3u ||
      !is_atom(instr->as.list.items[1])) {
    return true;
  }
  const anl_sexpr *type = NULL;
  if (!gen_infer_op_type_concrete(g, instr->as.list.items[2], &type) ||
      type == NULL) {
    return true;
  }
  if (!gen_reserve(g, (void **)&g->temp_types, &g->temp_type_cap,
                   g->temp_type_count + 1u, sizeof(anl_gen_temp_type),
                   _Alignof(anl_gen_temp_type))) {
    return false;
  }
  anl_gen_temp_type *slot = &g->temp_types[g->temp_type_count++];
  slot->name = instr->as.list.items[1];
  slot->type = type;
  return true;
}

static bool gen_infer_self_from_param(anl_gen_ctx *g,
                                      const anl_sexpr *param_t,
                                      const anl_sexpr *arg_t,
                                      const anl_sexpr **self_out,
                                      bool *conflict) {
  if (param_t == NULL || arg_t == NULL) return true;
  if (is_atom(param_t)) {
    if (atom_is(param_t, "Self")) {
      if (*self_out == NULL) {
        *self_out = arg_t;
        return true;
      }
      bool eq = false;
      if (!gen_type_keys_equal(g, *self_out, arg_t, &eq)) return false;
      if (!eq) *conflict = true;
    }
    return true;
  }
  if (!is_list(param_t) || !is_list(arg_t)) return true;
  const size_t n = param_t->as.list.len < arg_t->as.list.len
                       ? param_t->as.list.len : arg_t->as.list.len;
  for (size_t i = 0; i < n; ++i) {
    if (!gen_infer_self_from_param(g, param_t->as.list.items[i],
                                   arg_t->as.list.items[i], self_out,
                                   conflict)) {
      return false;
    }
    if (*conflict) return true;
  }
  return true;
}

static bool gen_rewrite_instruction_slots(anl_gen_ctx *g,
                                          const anl_sexpr *form,
                                          const anl_gen_subst *subst,
                                          anl_gen_instance *requester,
                                          bool *changed,
                                          const anl_sexpr **out) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len == 0u || !is_atom(items[0])) {
    *out = form;
    return true;
  }
  const anl_sexpr *head = items[0];
  size_t slots[2] = {0u, 0u};
  size_t slot_count = 0;
  if (atom_is(head, "const") || atom_is(head, "select") ||
      atom_is(head, "make.struct") || atom_is(head, "make.enum") ||
      atom_is(head, "make.array") || atom_is(head, "tag") ||
      atom_is(head, "ptr.from_u64") || atom_is(head, "ptr.null") ||
      atom_is(head, "result.make-err") ||
      atom_is(head, "bytes.borrow_elem.shared") ||
      atom_is(head, "bytes.borrow_elem.mut")) {
    if (len > 1u) slots[slot_count++] = 1u;
  } else if (atom_is(head, "bit") || atom_is(head, "float") ||
             atom_is(head, "cmp")) {
    if (len > 2u) slots[slot_count++] = 2u;
  } else if (atom_is(head, "arith") || atom_is(head, "shift")) {
    if (len > 3u) slots[slot_count++] = 3u;
  } else if (atom_is(head, "unary")) {
    size_t idx = 3u;
    if (len > 1u && is_atom(items[1]) &&
        (atom_is(items[1], "bitnot") || atom_is(items[1], "fneg"))) {
      idx = 2u;
    }
    if (idx < len) slots[slot_count++] = idx;
  } else if (atom_is(head, "cast")) {
    if (len > 2u) slots[slot_count++] = 2u;
    if (len > 3u) slots[slot_count++] = 3u;
  }
  if (slot_count == 0u) {
    *out = form;
    return true;
  }
  const anl_sexpr **new_items = (const anl_sexpr **)gen_alloc(
      g, len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (new_items == NULL) return false;
  for (size_t i = 0; i < len; ++i) new_items[i] = items[i];
  for (size_t s = 0; s < slot_count; ++s) {
    const anl_sexpr *replacement = NULL;
    if (!gen_rewrite_type(g, items[slots[s]], subst, false, requester,
                          &replacement)) {
      return false;
    }
    new_items[slots[s]] = replacement;
    if (replacement != items[slots[s]]) *changed = true;
  }
  if (!*changed) {
    *out = form;
    return true;
  }
  *out = gen_new_list(g, new_items, len, form->span);
  return *out != NULL;
}

static bool gen_is_hidden_local_move_keep(const anl_sexpr *e) {
  if (!is_atom(e) || e->as.atom.len < 2u || e->as.atom.data[0] != '$') {
    return false;
  }
  static const char *const prefixes[] = {"match_tmp", "if_tmp", "idx_tmp",
                                         "vec_tmp"};
  const char *s = e->as.atom.data + 1u;
  size_t n = e->as.atom.len - 1u;
  for (size_t i = 0; i < sizeof(prefixes) / sizeof(prefixes[0]); ++i) {
    size_t pl = strlen(prefixes[i]);
    if (n >= pl && memcmp(s, prefixes[i], pl) == 0) return true;
  }
  return false;
}

typedef struct gen_dyn_slot {
  const anl_sexpr *method;
  const anl_sexpr *symbol;
  bool has_receiver;
} gen_dyn_slot;

static bool gen_trait_method_receiver_info(const anl_sexpr *method,
                                           bool *out_mut,
                                           const anl_sexpr **out_region) {
  const anl_sexpr *params = find_fn_field(method, "params");
  if (params == NULL || !is_list(params) || params->as.list.len < 2u) {
    return false;
  }
  const anl_sexpr *param = params->as.list.items[1];
  if (!is_list(param) || param->as.list.len != 2u) return false;
  const anl_sexpr *pt = param->as.list.items[1];
  if (!is_list(pt) || pt->as.list.len != 3u ||
      !is_atom(pt->as.list.items[0]) ||
      (!atom_is(pt->as.list.items[0], "ref") &&
       !atom_is(pt->as.list.items[0], "ref-mut")) ||
      !is_atom(pt->as.list.items[1]) || !is_atom(pt->as.list.items[2]) ||
      !atom_is(pt->as.list.items[2], "Self")) {
    return false;
  }
  if (out_mut != NULL) *out_mut = atom_is(pt->as.list.items[0], "ref-mut");
  if (out_region != NULL) *out_region = pt->as.list.items[1];
  return true;
}

static bool gen_trait_method_receiver_is_self_ref(const anl_sexpr *method) {
  return gen_trait_method_receiver_info(method, NULL, NULL);
}

static bool gen_dyn_collect_slots(anl_gen_ctx *g,
                                  const anl_sexpr *trait_name,
                                  const anl_sexpr *concrete_type,
                                  const anl_sexpr *at,
                                  anl_gen_instance *requester,
                                  const anl_gen_impl *known_impl,
                                  const anl_sexpr **seen, size_t *seen_count,
                                  gen_dyn_slot **slots, size_t *slot_count,
                                  size_t *slot_cap) {
  if (!is_atom(trait_name)) {
    return gen_fail(g, at, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "invalid trait name in dyn.make");
  }
  for (size_t i = 0; i < *seen_count; ++i) {
    if (atoms_equal(seen[i], trait_name)) return true;
  }
  if (*seen_count >= 64u) {
    return gen_fail(g, at, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "too many supertraits in trait object vtable");
  }
  seen[(*seen_count)++] = trait_name;
  const anl_sexpr *trait = gen_find_trait_decl(g, trait_name);
  if (trait == NULL) {
    return gen_fail_fmt(g, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown trait %.*s", (int)trait_name->as.atom.len,
                        trait_name->as.atom.data);
  }
  const anl_sexpr *direct[64];
  size_t direct_count = 0;
  if (!gen_trait_collect_supertraits(g, trait, direct, 64u, &direct_count)) {
    return false;
  }
  for (size_t i = 0; i < direct_count; ++i) {
    if (!gen_dyn_collect_slots(g, direct[i], concrete_type, at, requester,
                               NULL, seen, seen_count, slots, slot_count,
                               slot_cap)) {
      return false;
    }
  }
  const anl_gen_impl *impl = known_impl;
  if (impl == NULL) {
    if (!gen_resolve_impl(g, trait_name, concrete_type, at, requester,
                          &impl)) {
      return false;
    }
  }
  if (impl == NULL) {
    return gen_fail_fmt(g, at, ANL_DIAG_E_TRAIT_BOUND, "TYPE",
                        "no impl of trait %.*s for type",
                        (int)trait_name->as.atom.len, trait_name->as.atom.data);
  }
  for (size_t i = 2; i < trait->as.list.len; ++i) {
    const anl_sexpr *method = trait->as.list.items[i];
    if (!is_form(method, "fn") || method->as.list.len < 2u ||
        !is_atom(method->as.list.items[1])) {
      continue;
    }
    const anl_sexpr *mname = method->as.list.items[1];
    const anl_gen_impl_method *im = gen_impl_find_method(impl, mname);
    if (im == NULL || im->symbol_atom == NULL) {
      return gen_fail_fmt(
          g, at, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
          "impl %.*s %s is missing method %.*s",
          (int)trait_name->as.atom.len, trait_name->as.atom.data,
          impl->type_key != NULL ? impl->type_key : "", 
          (int)mname->as.atom.len, mname->as.atom.data);
    }
    if (!gen_reserve(g, (void **)slots, slot_cap, *slot_count + 1u,
                     sizeof(gen_dyn_slot), _Alignof(gen_dyn_slot))) {
      return false;
    }
    gen_dyn_slot *slot = &(*slots)[(*slot_count)++];
    slot->method = mname;
    slot->symbol = im->symbol_atom;
    slot->has_receiver = gen_trait_method_receiver_is_self_ref(method);
  }
  return true;
}

typedef struct gen_dyn_region_bind {
  const anl_sexpr *formal;
  const anl_sexpr *actual;
} gen_dyn_region_bind;

static bool gen_dyn_formal_region(const anl_sexpr *regions_form,
                                  const anl_sexpr *atom) {
  if (!is_atom(atom) || !is_list(regions_form)) return false;
  for (size_t i = 1; i < regions_form->as.list.len; ++i) {
    if (atoms_equal(regions_form->as.list.items[i], atom)) return true;
  }
  return false;
}

static const anl_sexpr *gen_dyn_region_lookup(
    const gen_dyn_region_bind *binds, size_t count,
    const anl_sexpr *formal) {
  for (size_t i = 0; i < count; ++i) {
    if (atoms_equal(binds[i].formal, formal)) return binds[i].actual;
  }
  return NULL;
}

static void gen_dyn_region_map_bind(const anl_sexpr *regions_form,
                                    gen_dyn_region_bind *binds, size_t *count,
                                const anl_sexpr *formal,
                                const anl_sexpr *actual) {
  if (!gen_dyn_formal_region(regions_form, formal) || !is_atom(actual)) {
    return;
  }
  if (gen_dyn_region_lookup(binds, *count, formal) != NULL) return;
  if (*count >= 32u) return;
  binds[*count].formal = formal;
  binds[*count].actual = actual;
  *count += 1u;
}

static bool gen_dyn_bind_regions_type(const anl_sexpr *regions_form,
                                      gen_dyn_region_bind *binds,
                                      size_t *count,
                                      const anl_sexpr *formal,
                                      const anl_sexpr *actual) {
  if (formal == NULL || actual == NULL || !is_list(formal) ||
      !is_list(actual) || formal->as.list.len != actual->as.list.len ||
      formal->as.list.len == 0u) {
    return true;
  }
  const anl_sexpr *fhead = formal->as.list.items[0];
  const anl_sexpr *ahead = actual->as.list.items[0];
  if (!is_atom(fhead) || !is_atom(ahead) || !atoms_equal(fhead, ahead)) {
    return true;
  }
  if ((atom_is(fhead, "ref") || atom_is(fhead, "ref-mut") ||
       atom_is(fhead, "slice") || atom_is(fhead, "slice-mut")) &&
      formal->as.list.len == 3u) {
    gen_dyn_region_map_bind(regions_form, binds, count,
                            formal->as.list.items[1],
                            actual->as.list.items[1]);
    return gen_dyn_bind_regions_type(regions_form, binds, count,
                                     formal->as.list.items[2],
                                     actual->as.list.items[2]);
  }
  for (size_t i = 1; i < formal->as.list.len; ++i) {
    if (!gen_dyn_bind_regions_type(regions_form, binds, count,
                                   formal->as.list.items[i],
                                   actual->as.list.items[i])) {
      return false;
    }
  }
  return true;
}

static bool gen_dyn_subst_region_type(anl_gen_ctx *g,
                                      const anl_sexpr *regions_form,
                                      const gen_dyn_region_bind *binds,
                                      size_t count, const anl_sexpr *t,
                                      bool *unbound,
                                      const anl_sexpr **out) {
  if (t == NULL) {
    *out = t;
    return true;
  }
  if (is_atom(t) || !is_list(t) || t->as.list.len == 0u) {
    *out = t;
    return true;
  }
  const anl_sexpr **items = (const anl_sexpr **)t->as.list.items;
  const size_t len = t->as.list.len;
  const anl_sexpr *head = items[0];
  const bool is_ref = is_atom(head) &&
      (atom_is(head, "ref") || atom_is(head, "ref-mut") ||
       atom_is(head, "slice") || atom_is(head, "slice-mut")) &&
      len == 3u;
  const anl_sexpr **new_items = (const anl_sexpr **)gen_alloc(
      g, len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (new_items == NULL) return false;
  for (size_t i = 0; i < len; ++i) new_items[i] = items[i];
  if (is_ref) {
    const anl_sexpr *reg = items[1];
    const anl_sexpr *mapped = gen_dyn_region_lookup(binds, count, reg);
    if (mapped != NULL) {
      new_items[1] = mapped;
    } else if (gen_dyn_formal_region(regions_form, reg)) {
      *unbound = true;
    }
    const anl_sexpr *inner = NULL;
    if (!gen_dyn_subst_region_type(g, regions_form, binds, count, items[2],
                                   unbound, &inner)) {
      return false;
    }
    new_items[2] = inner;
  } else {
    for (size_t i = 1; i < len; ++i) {
      const anl_sexpr *child = NULL;
      if (!gen_dyn_subst_region_type(g, regions_form, binds, count,
                                     items[i], unbound, &child)) {
        return false;
      }
      new_items[i] = child;
    }
  }
  *out = gen_new_list(g, new_items, len, t->span);
  return *out != NULL;
}

static bool gen_dyn_find_slot_rec(anl_gen_ctx *g,
                                  const anl_sexpr *trait_name,
                                  const anl_sexpr *target_trait,
                                  const anl_sexpr *method_name,
                                  const anl_sexpr *at,
                                  const anl_sexpr **seen,
                                  size_t *seen_count, size_t *count,
                                  bool *found, size_t *out_slot,
                                  const anl_sexpr **out_method) {
  if (*found) return true;
  if (!is_atom(trait_name)) {
    return gen_fail(g, at, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "invalid trait name in call.dyn");
  }
  for (size_t i = 0; i < *seen_count; ++i) {
    if (atoms_equal(seen[i], trait_name)) return true;
  }
  if (*seen_count >= 64u) {
    return gen_fail(g, at, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "too many supertraits in trait object vtable");
  }
  seen[(*seen_count)++] = trait_name;
  const anl_sexpr *trait = gen_find_trait_decl(g, trait_name);
  if (trait == NULL) {
    return gen_fail_fmt(g, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown trait %.*s", (int)trait_name->as.atom.len,
                        trait_name->as.atom.data);
  }
  const anl_sexpr *direct[64];
  size_t direct_count = 0;
  if (!gen_trait_collect_supertraits(g, trait, direct, 64u,
                                     &direct_count)) {
    return false;
  }
  for (size_t i = 0; i < direct_count; ++i) {
    if (!gen_dyn_find_slot_rec(g, direct[i], target_trait, method_name, at,
                               seen, seen_count, count, found, out_slot,
                               out_method)) {
      return false;
    }
    if (*found) return true;
  }
  for (size_t i = 2; i < trait->as.list.len; ++i) {
    const anl_sexpr *method = trait->as.list.items[i];
    if (!is_form(method, "fn") || method->as.list.len < 2u ||
        !is_atom(method->as.list.items[1])) {
      continue;
    }
    if (atoms_equal(trait_name, target_trait) &&
        atoms_equal(method->as.list.items[1], method_name)) {
      *out_slot = *count;
      *out_method = method;
      *found = true;
      return true;
    }
    *count += 1u;
  }
  return true;
}

static bool gen_dyn_find_slot(anl_gen_ctx *g, const anl_sexpr *trait_name,
                              const anl_sexpr *method_name,
                              const anl_sexpr *at, size_t *out_slot,
                              const anl_sexpr **out_method) {
  const anl_sexpr *seen[64];
  size_t seen_count = 0;
  size_t count = 0;
  bool found = false;
  *out_slot = 0;
  *out_method = NULL;
  if (!gen_dyn_find_slot_rec(g, trait_name, trait_name, method_name, at,
                             seen, &seen_count, &count, &found, out_slot,
                             out_method)) {
    return false;
  }
  if (!found) {
    return gen_fail_fmt(g, method_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown trait method %.*s.%.*s",
                        (int)trait_name->as.atom.len, trait_name->as.atom.data,
                        (int)method_name->as.atom.len,
                        method_name->as.atom.data);
  }
  return true;
}

static bool gen_rewrite_call_dyn(anl_gen_ctx *g, const anl_sexpr *form,
                                 const anl_gen_subst *subst,
                                 anl_gen_instance *requester,
                                 const anl_sexpr **out) {
  (void)subst;
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len < 4u || !is_atom(items[1]) || !is_type_param_name_chk(items[1])) {
    return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "call.dyn must be (call.dyn TRAIT METHOD RECEIVER ARG...)");
  }
  const anl_sexpr *trait_name = items[1];
  const anl_sexpr *method_name = items[2];
  const anl_sexpr *trait = gen_find_trait_decl(g, trait_name);
  if (trait == NULL) {
    return gen_fail_fmt(g, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown trait %.*s", (int)trait_name->as.atom.len,
                        trait_name->as.atom.data);
  }
  if (!is_atom(method_name) || !is_ident_atom(method_name)) {
    return gen_fail(g, method_name, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "call.dyn method must be a method name");
  }
  const anl_sexpr *trait_method = gen_trait_find_method(trait, method_name);
  if (trait_method == NULL) {
    return gen_fail_fmt(g, method_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown trait method %.*s.%.*s",
                        (int)trait_name->as.atom.len, trait_name->as.atom.data,
                        (int)method_name->as.atom.len,
                        method_name->as.atom.data);
  }
  if (!chk_require_trait_object_safe(g->chk, trait_name, trait, form)) {
    g->failed = true;
    return false;
  }
  bool method_mut = false;
  const anl_sexpr *receiver_formal_region = NULL;
  if (!gen_trait_method_receiver_info(trait_method, &method_mut,
                                      &receiver_formal_region)) {
    return gen_fail_fmt(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "call.dyn method %.*s.%.*s has no Self receiver",
                        (int)trait_name->as.atom.len, trait_name->as.atom.data,
                        (int)method_name->as.atom.len,
                        method_name->as.atom.data);
  }
  const anl_sexpr *recv_type = NULL;
  if (!gen_lookup_value_type_concrete(g, items[3], &recv_type) ||
      recv_type == NULL) {
    return gen_fail(g, items[3], ANL_DIAG_TYPE_INVALID, "TYPE",
                    "call.dyn requires a trait object receiver temporary");
  }
  const char *recv_kind = NULL;
  const anl_sexpr *recv_region = NULL;
  const anl_sexpr *inner_dyn = NULL;
  if (is_list(recv_type) && recv_type->as.list.len == 2u &&
      is_atom(recv_type->as.list.items[0]) &&
      atom_is(recv_type->as.list.items[0], "dyn")) {
    recv_kind = "own";
    inner_dyn = recv_type;
  } else if (is_list(recv_type) && recv_type->as.list.len == 3u &&
             is_atom(recv_type->as.list.items[0]) &&
             (atom_is(recv_type->as.list.items[0], "ref") ||
              atom_is(recv_type->as.list.items[0], "ref-mut"))) {
    recv_kind = atom_is(recv_type->as.list.items[0], "ref-mut") ? "ref-mut"
                                                                : "ref";
    recv_region = recv_type->as.list.items[1];
    inner_dyn = recv_type->as.list.items[2];
  } else {
    return gen_fail(g, items[3], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "call.dyn receiver type mismatch");
  }
  if (!is_list(inner_dyn) || inner_dyn->as.list.len != 2u ||
      !is_atom(inner_dyn->as.list.items[0]) ||
      !atom_is(inner_dyn->as.list.items[0], "dyn") ||
      !is_atom(inner_dyn->as.list.items[1]) ||
      !atoms_equal(inner_dyn->as.list.items[1], trait_name)) {
    return gen_fail(g, items[3], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "call.dyn receiver type mismatch");
  }
  if (method_mut && strcmp(recv_kind, "ref") == 0) {
    return gen_fail(g, items[3], ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "call.dyn mutable method requires a mutable trait "
                    "object borrow");
  }
  const anl_sexpr *mparams = find_fn_field(trait_method, "params");
  if (mparams == NULL || !is_list(mparams) || mparams->as.list.len < 2u) {
    return gen_fail_fmt(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "trait method %.*s.%.*s has no valid parameters",
                        (int)trait_name->as.atom.len, trait_name->as.atom.data,
                        (int)method_name->as.atom.len,
                        method_name->as.atom.data);
  }
  const size_t expected_args = mparams->as.list.len - 2u;
  const size_t actual_args = len - 4u;
  if (actual_args != expected_args) {
    return gen_fail(g, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "call.dyn argument count does not match trait method "
                    "signature");
  }
  const anl_sexpr *regions_form = find_fn_field(trait_method, "regions");
  gen_dyn_region_bind binds[32];
  size_t bind_count = 0;
  if (recv_region != NULL && receiver_formal_region != NULL) {
    gen_dyn_region_map_bind(regions_form, binds, &bind_count,
                        receiver_formal_region, recv_region);
  }
  for (size_t i = 0; i < expected_args; ++i) {
    const anl_sexpr *formal_param = mparams->as.list.items[i + 2u];
    if (!is_list(formal_param) || formal_param->as.list.len != 2u) {
      return gen_fail(g, formal_param, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "malformed trait method parameter");
    }
    const anl_sexpr *arg_type = NULL;
    if (gen_lookup_value_type_concrete(g, items[4u + i], &arg_type) &&
        arg_type != NULL) {
      if (!gen_dyn_bind_regions_type(regions_form, binds, &bind_count,
                                     formal_param->as.list.items[1],
                                     arg_type)) {
        return false;
      }
    }
  }
  const anl_sexpr **new_params = (const anl_sexpr **)gen_alloc(
      g, (expected_args + 1u) * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (new_params == NULL) return false;
  new_params[0] = gen_new_atom(g, "params", 6u, form->span);
  if (new_params[0] == NULL) return false;
  bool unbound = false;
  for (size_t i = 0; i < expected_args; ++i) {
    const anl_sexpr *formal_param = mparams->as.list.items[i + 2u];
    const anl_sexpr *subst_type = NULL;
    if (!gen_dyn_subst_region_type(g, regions_form, binds, bind_count,
                                   formal_param->as.list.items[1],
                                   &unbound, &subst_type)) {
      return false;
    }
    const anl_sexpr *rewritten = NULL;
    if (!gen_rewrite_type(g, subst_type, NULL, false, requester,
                          &rewritten)) {
      return false;
    }
    new_params[i + 1u] = rewritten;
  }
  const anl_sexpr *mret = find_fn_field(trait_method, "ret");
  const anl_sexpr *raw_ret = NULL;
  if (mret != NULL && is_list(mret) && mret->as.list.len == 2u) {
    raw_ret = mret->as.list.items[1];
  } else {
    raw_ret = gen_new_atom(g, "unit", 4u, form->span);
    if (raw_ret == NULL) return false;
  }
  const anl_sexpr *subst_ret = NULL;
  if (!gen_dyn_subst_region_type(g, regions_form, binds, bind_count, raw_ret,
                                 &unbound, &subst_ret)) {
    return false;
  }
  if (unbound) {
    return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "call.dyn cannot infer trait method region");
  }
  const anl_sexpr *rewritten_ret = NULL;
  if (!gen_rewrite_type(g, subst_ret, NULL, false, requester,
                        &rewritten_ret)) {
    return false;
  }
  const anl_sexpr *effects = find_fn_field(trait_method, "effects");
  if (effects == NULL || !is_form(effects, "effects")) {
    return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "trait method is missing an effects declaration");
  }
  size_t slot_index = 0;
  const anl_sexpr *slot_method = NULL;
  if (!gen_dyn_find_slot(g, trait_name, method_name, form, &slot_index,
                         &slot_method)) {
    return false;
  }
  (void)slot_method;
  char slot_buf[32];
  int slot_n = snprintf(slot_buf, sizeof(slot_buf), "%zu", slot_index);
  if (slot_n < 0 || (size_t)slot_n >= sizeof(slot_buf)) {
    g->oom = true;
    g->failed = true;
    return false;
  }
  const anl_sexpr *params_form = gen_new_list(g, new_params, expected_args + 1u,
                                              form->span);
  if (params_form == NULL) return false;
  const anl_sexpr *new_len_items[11] = {
      gen_new_atom(g, "call.dyn.concrete", 17u, form->span),
      trait_name,
      method_name,
      gen_new_atom(g, slot_buf, (size_t)slot_n, form->span),
      gen_new_atom(g, recv_kind, strlen(recv_kind), form->span),
      gen_new_atom(g, method_mut ? "mut" : "shared", method_mut ? 3u : 6u,
                   form->span),
      gen_new_atom(g, function_is_unsafe(trait_method) ? "yes" : "no",
                   function_is_unsafe(trait_method) ? 3u : 2u, form->span),
      effects,
      params_form,
      rewritten_ret,
      items[3],
  };
  for (size_t i = 0; i < 11u; ++i) {
    if (new_len_items[i] == NULL) return false;
  }
  const size_t new_len = 11u + expected_args;
  const anl_sexpr **new_items = (const anl_sexpr **)gen_alloc(
      g, new_len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (new_items == NULL) return false;
  for (size_t i = 0; i < 11u; ++i) new_items[i] = new_len_items[i];
  for (size_t i = 0; i < expected_args; ++i) {
    new_items[11u + i] = items[4u + i];
  }
  *out = gen_new_list(g, new_items, new_len, form->span);
  return *out != NULL;
}

/* Internal method value lowering (stage 8D).  Method values are resolved
 * during monomorphization into method.make.concrete / method.make.dyn with a
 * carried (fn ... (method KIND [REGION])) type marker.  The marker is ignored
 * by function type equality so method values stay compatible with ordinary
 * (fn ...) signatures, while the validator/backend can track linear capture
 * and region escape. */
static bool gen_type_is_dyn_form(const anl_sexpr *t,
                                 const anl_sexpr **out_trait) {
  if (out_trait != NULL) *out_trait = NULL;
  if (!is_list(t) || t->as.list.len != 2u || !is_atom(t->as.list.items[0]) ||
      !atom_is(t->as.list.items[0], "dyn") || !is_atom(t->as.list.items[1])) {
    return false;
  }
  if (out_trait != NULL) *out_trait = t->as.list.items[1];
  return true;
}

/* Receiver kinds mirror the frontend helper. */
static bool gen_method_recv_kind(const anl_sexpr *method, int *kind,
                                 const anl_sexpr **formal_region) {
  *kind = 0;
  if (formal_region != NULL) *formal_region = NULL;
  const anl_sexpr *params = find_fn_field(method, "params");
  if (params == NULL || !is_list(params) || params->as.list.len < 2u) {
    return false;
  }
  const anl_sexpr *param = params->as.list.items[1];
  if (!is_list(param) || param->as.list.len != 2u) return false;
  const anl_sexpr *pt = param->as.list.items[1];
  if (is_atom(pt) && atom_is(pt, "Self")) {
    *kind = 0;
    return true;
  }
  if (is_list(pt) && pt->as.list.len == 2u && is_atom(pt->as.list.items[0]) &&
      atom_is(pt->as.list.items[0], "own") && is_atom(pt->as.list.items[1]) &&
      atom_is(pt->as.list.items[1], "Self")) {
    *kind = 1;
    return true;
  }
  if (is_list(pt) && pt->as.list.len == 3u && is_atom(pt->as.list.items[0]) &&
      is_atom(pt->as.list.items[1]) && is_atom(pt->as.list.items[2]) &&
      atom_is(pt->as.list.items[2], "Self") &&
      (atom_is(pt->as.list.items[0], "ref") ||
       atom_is(pt->as.list.items[0], "ref-mut"))) {
    *kind = atom_is(pt->as.list.items[0], "ref-mut") ? 3 : 2;
    if (formal_region != NULL) *formal_region = pt->as.list.items[1];
    return true;
  }
  return false;
}

static const anl_sexpr *gen_subst_self_type(anl_gen_ctx *g,
                                            const anl_sexpr *t,
                                            const anl_sexpr *self_type) {
  if (t == NULL) return NULL;
  if (is_atom(t)) return atom_is(t, "Self") ? self_type : t;
  if (!is_list(t) || t->as.list.len == 0u) return t;
  const anl_sexpr **out = (const anl_sexpr **)gen_alloc(
      g, t->as.list.len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (out == NULL) return NULL;
  bool changed = false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    const anl_sexpr *sub = gen_subst_self_type(g, t->as.list.items[i],
                                               self_type);
    if (sub == NULL) return NULL;
    out[i] = sub;
    if (sub != t->as.list.items[i]) changed = true;
  }
  if (!changed) return t;
  return gen_new_list(g, out, t->as.list.len, t->span);
}

static const anl_sexpr *gen_method_fn_type(anl_gen_ctx *g,
                                           const anl_sexpr *params_form,
                                           const anl_sexpr *ret_type,
                                           const anl_sexpr *effects,
                                           bool linear,
                                           const anl_sexpr *region,
                                           anl_span span) {
  const anl_sexpr *fn_head = gen_new_atom(g, "fn", 2u, span);
  const anl_sexpr *ret_head = gen_new_atom(g, "ret", 3u, span);
  const anl_sexpr *method_head = gen_new_atom(g, "method", 6u, span);
  const anl_sexpr *kind =
      gen_new_atom(g, linear ? "linear" : "shared",
                   linear ? 6u : 6u, span);
  if (fn_head == NULL || ret_head == NULL || method_head == NULL ||
      kind == NULL) {
    return NULL;
  }
  const anl_sexpr *ret_items[2] = {ret_head, ret_type};
  const anl_sexpr *ret_form = gen_new_list(g, ret_items, 2u, span);
  if (ret_form == NULL) return NULL;
  const anl_sexpr *marker = NULL;
  if (region != NULL) {
    const anl_sexpr *mitems[3] = {method_head, kind, region};
    marker = gen_new_list(g, mitems, 3u, span);
  } else {
    const anl_sexpr *mitems[2] = {method_head, kind};
    marker = gen_new_list(g, mitems, 2u, span);
  }
  if (marker == NULL) return NULL;
  const anl_sexpr *parts[5] = {fn_head, params_form, ret_form, effects,
                               marker};
  return gen_new_list(g, parts, 5u, span);
}

static bool gen_method_signature_parts(anl_gen_ctx *g,
                                       const anl_sexpr *trait_method,
                                       const anl_sexpr *self_type,
                                       bool skip_receiver,
                                       const anl_sexpr *formal_region,
                                       const anl_sexpr *actual_region,
                                       const anl_gen_subst *subst,
                                       anl_gen_instance *requester,
                                       const anl_sexpr *at,
                                       const anl_sexpr **out_params,
                                       const anl_sexpr **out_ret,
                                       const anl_sexpr **out_effects) {
  *out_params = NULL;
  *out_ret = NULL;
  *out_effects = NULL;
  const anl_sexpr *mparams = find_fn_field(trait_method, "params");
  const anl_sexpr *mret = find_fn_field(trait_method, "ret");
  const anl_sexpr *meffects = find_fn_field(trait_method, "effects");
  const anl_sexpr *mregions = find_fn_field(trait_method, "regions");
  if (mparams == NULL || !is_list(mparams) || mret == NULL ||
      !is_list(mret) || mret->as.list.len != 2u || meffects == NULL ||
      !is_form(meffects, "effects")) {
    return gen_fail(g, trait_method != NULL ? trait_method : at,
                    ANL_DIAG_TYPE_INVALID, "TYPE",
                    "trait method is missing a valid signature");
  }
  gen_dyn_region_bind binds[32];
  size_t bind_count = 0;
  if (formal_region != NULL && actual_region != NULL &&
      is_atom(formal_region) && is_atom(actual_region)) {
    gen_dyn_region_map_bind(mregions, binds, &bind_count, formal_region,
                            actual_region);
  } else if (mregions != NULL && is_list(mregions) &&
             mregions->as.list.len > 1u) {
    const anl_sexpr *frame = gen_new_atom(g, "frame", 5u,
                                          at != NULL ? at->span
                                                     : (anl_span){0, 0});
    if (frame == NULL) return false;
    for (size_t i = 1u; i < mregions->as.list.len; ++i) {
      const anl_sexpr *reg = mregions->as.list.items[i];
      if (is_atom(reg)) {
        gen_dyn_region_map_bind(mregions, binds, &bind_count, reg, frame);
      }
    }
  }
  const size_t first_param = skip_receiver ? 2u : 1u;
  const size_t param_count =
      mparams->as.list.len > first_param ? mparams->as.list.len - first_param
                                         : 0u;
  const anl_sexpr **pitems = (const anl_sexpr **)gen_alloc(
      g, (param_count + 1u) * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (pitems == NULL) return false;
  const anl_sexpr *params_head = gen_new_atom(
      g, "params", 6u, at != NULL ? at->span : (anl_span){0, 0});
  if (params_head == NULL) return false;
  pitems[0] = params_head;
  bool unbound = false;
  for (size_t i = first_param; i < mparams->as.list.len; ++i) {
    const anl_sexpr *param = mparams->as.list.items[i];
    if (!is_list(param) || param->as.list.len != 2u) {
      return gen_fail(g, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "malformed trait method parameter");
    }
    const anl_sexpr *ptype =
        gen_subst_self_type(g, param->as.list.items[1], self_type);
    if (ptype == NULL) return false;
    const anl_sexpr *reg_type = NULL;
    if (!gen_dyn_subst_region_type(g, mregions, binds, bind_count, ptype,
                                   &unbound, &reg_type)) {
      return false;
    }
    if (unbound) {
      return gen_fail(g, at, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "method value cannot infer trait method region");
    }
    const anl_sexpr *rewritten = NULL;
    if (!gen_rewrite_type(g, reg_type, subst, false, requester, &rewritten)) {
      return false;
    }
    pitems[i - first_param + 1u] = rewritten;
  }
  const anl_sexpr *params_form = gen_new_list(
      g, pitems, param_count + 1u,
      at != NULL ? at->span : (anl_span){0, 0});
  if (params_form == NULL) return false;
  const anl_sexpr *raw_ret = mret->as.list.items[1];
  const anl_sexpr *ret_sub = gen_subst_self_type(g, raw_ret, self_type);
  if (ret_sub == NULL) return false;
  unbound = false;
  const anl_sexpr *ret_reg = NULL;
  if (!gen_dyn_subst_region_type(g, mregions, binds, bind_count, ret_sub,
                                 &unbound, &ret_reg)) {
    return false;
  }
  if (unbound) {
    return gen_fail(g, at, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "method value cannot infer trait method region");
  }
  const anl_sexpr *ret_rewritten = NULL;
  if (!gen_rewrite_type(g, ret_reg, subst, false, requester,
                        &ret_rewritten)) {
    return false;
  }
  *out_params = params_form;
  *out_ret = ret_rewritten;
  *out_effects = meffects;
  return true;
}

static bool gen_rewrite_method(anl_gen_ctx *g, const anl_sexpr *form,
                               const anl_gen_subst *subst,
                               anl_gen_instance *requester,
                               const anl_sexpr **out) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len < 3u) {
    return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "ANL",
                    "unknown expression form");
  }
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
      return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "ANL",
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
      return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "method value must be (method (TRAIT TYPE) METHOD "
                      "RECEIVER) or (method TRAIT METHOD RECEIVER)");
    }
    receiver = items[3];
    has_receiver = true;
  } else {
    return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "method value takes only a receiver; partial application "
                    "is not supported in this version");
  }
  if (!is_atom(trait_name) || !is_type_param_name_chk(trait_name)) {
    return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "method value trait must be a trait name");
  }
  const anl_sexpr *trait = gen_find_trait_decl(g, trait_name);
  if (trait == NULL) {
    return gen_fail_fmt(g, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown trait %.*s", (int)trait_name->as.atom.len,
                        trait_name->as.atom.data);
  }
  if (!is_atom(method_name) || !is_ident_atom(method_name)) {
    return gen_fail(g, method_name, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "method value method must be a method name");
  }
  const anl_sexpr *trait_method = gen_trait_find_method(trait, method_name);
  if (trait_method == NULL) {
    return gen_fail_fmt(g, method_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown trait method %.*s.%.*s",
                        (int)trait_name->as.atom.len, trait_name->as.atom.data,
                        (int)method_name->as.atom.len,
                        method_name->as.atom.data);
  }
  if (function_is_unsafe(trait_method)) {
    return gen_fail(g, form, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "method values for unsafe methods are not supported in "
                    "this version");
  }
  int recv_kind = 0;
  const anl_sexpr *formal_region = NULL;
  if (!gen_method_recv_kind(trait_method, &recv_kind, &formal_region)) {
    return gen_fail_fmt(g, trait_method, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "trait method %.*s.%.*s has no Self receiver",
                        (int)trait_name->as.atom.len, trait_name->as.atom.data,
                        (int)method_name->as.atom.len,
                        method_name->as.atom.data);
  }
  const anl_sexpr *mregions = find_fn_field(trait_method, "regions");
  const bool has_regions =
      mregions != NULL && is_list(mregions) && mregions->as.list.len > 1u;
  if (!has_receiver) {
    if (has_regions || recv_kind == 2 || recv_kind == 3) {
      return gen_fail(g, form, ANL_DIAG_UNSUPPORTED, "TYPE",
                      "method values for methods with region parameters are "
                      "not supported in this version");
    }
    if (!explicit_trait || explicit_type == NULL) {
      return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "ANL",
                      "unknown expression form");
    }
    const anl_sexpr *self_type = NULL;
    if (!gen_rewrite_type(g, explicit_type, subst, false, requester,
                          &self_type)) {
      return false;
    }
    const anl_sexpr *dyn_trait = NULL;
    if (gen_type_is_dyn_form(self_type, &dyn_trait)) {
      return gen_fail(g, form, ANL_DIAG_E_TRAIT_OBJECT, "TYPE",
                      "dyn method value requires a receiver");
    }
    const anl_gen_impl *impl = NULL;
    if (!gen_resolve_impl(g, trait_name, self_type, form, requester, &impl)) {
      return false;
    }
    const anl_gen_impl_method *im =
        gen_impl_find_method(impl, method_name);
    if (im == NULL || im->symbol_atom == NULL) {
      return gen_fail_fmt(
          g, form, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
          "impl %.*s %s is missing method %.*s",
          (int)trait_name->as.atom.len, trait_name->as.atom.data,
          impl->type_key != NULL ? impl->type_key : "",
          (int)method_name->as.atom.len, method_name->as.atom.data);
    }
    const anl_sexpr *params_form = NULL;
    const anl_sexpr *ret_type = NULL;
    const anl_sexpr *effects = NULL;
    if (!gen_method_signature_parts(g, trait_method, self_type, false, NULL,
                                    NULL, subst, requester, form, &params_form,
                                    &ret_type, &effects)) {
      return false;
    }
    const anl_sexpr *fn_type = gen_method_fn_type(
        g, params_form, ret_type, effects, false, NULL, form->span);
    if (fn_type == NULL) return false;
    const anl_sexpr *op = gen_new_atom(g, "method.make.concrete",
                                       strlen("method.make.concrete"), form->span);
    const anl_sexpr *mode = gen_new_atom(g, "static", 6u, form->span);
    if (op == NULL || mode == NULL) return false;
    const anl_sexpr *parts[6] = {op, trait_name, method_name,
                                 im->symbol_atom, mode, fn_type};
    *out = gen_new_list(g, parts, 6u, form->span);
    return *out != NULL;
  }

  const anl_sexpr *recv_operand = receiver;
  const anl_sexpr *recv_type = NULL;
  if (!gen_lookup_value_type_concrete(g, recv_operand, &recv_type) ||
      recv_type == NULL) {
    return gen_fail(g, recv_operand, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "method value requires a receiver temporary");
  }
  const anl_sexpr *self_type = NULL;
  if (explicit_trait && explicit_type != NULL) {
    if (!gen_rewrite_type(g, explicit_type, subst, false, requester,
                          &self_type)) {
      return false;
    }
  } else if (recv_kind == 2 || recv_kind == 3) {
    if (is_list(recv_type) && recv_type->as.list.len == 3u &&
        is_atom(recv_type->as.list.items[0]) &&
        (atom_is(recv_type->as.list.items[0], "ref") ||
         atom_is(recv_type->as.list.items[0], "ref-mut"))) {
      const bool got_mut = atom_is(recv_type->as.list.items[0], "ref-mut");
      if (recv_kind == 3 && !got_mut) {
        return gen_fail(g, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "method value receiver does not match Self");
      }
      self_type = recv_type->as.list.items[2];
    } else {
      self_type = recv_type;
    }
  } else {
    self_type = recv_type;
  }
  if (self_type == NULL) {
    return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "cannot infer Self for method value; use (method (TRAIT "
                    "TYPE) METHOD RECEIVER)");
  }
  const anl_sexpr *dyn_trait = NULL;
  const bool self_dyn = gen_type_is_dyn_form(self_type, &dyn_trait);
  if (self_dyn) {
    if (!atoms_equal(dyn_trait, trait_name)) {
      return gen_fail(g, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "method value receiver does not match Self");
    }
    if (!chk_require_trait_object_safe(g->chk, trait_name, trait, form)) {
      g->failed = true;
      return false;
    }
  }

  const char *mode = NULL;
  const anl_sexpr *actual_region = NULL;
  if (self_dyn) {
    if (recv_kind != 2 && recv_kind != 3) {
      return gen_fail(g, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "method value receiver does not match Self");
    }
    if (!is_list(recv_type) || recv_type->as.list.len != 3u ||
        !is_atom(recv_type->as.list.items[0]) ||
        (!atom_is(recv_type->as.list.items[0], "ref") &&
         !atom_is(recv_type->as.list.items[0], "ref-mut")) ||
        !is_atom(recv_type->as.list.items[1])) {
      return gen_fail(g, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "method value receiver does not match Self");
    }
    const bool got_mut = atom_is(recv_type->as.list.items[0], "ref-mut");
    if (recv_kind == 3 && !got_mut) {
      return gen_fail(g, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "method value receiver does not match Self");
    }
    const anl_sexpr *inner_trait = NULL;
    if (!gen_type_is_dyn_form(recv_type->as.list.items[2], &inner_trait) ||
        !atoms_equal(inner_trait, trait_name)) {
      return gen_fail(g, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "method value receiver does not match Self");
    }
    actual_region = recv_type->as.list.items[1];
    mode = recv_kind == 3 ? "ref-mut" : "ref";
  } else if (recv_kind == 2 || recv_kind == 3) {
    if (is_list(recv_type) && recv_type->as.list.len == 3u &&
        is_atom(recv_type->as.list.items[0]) &&
        (atom_is(recv_type->as.list.items[0], "ref") ||
         atom_is(recv_type->as.list.items[0], "ref-mut"))) {
      const bool got_mut = atom_is(recv_type->as.list.items[0], "ref-mut");
      if (recv_kind == 3 && !got_mut) {
        return gen_fail(g, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "method value receiver does not match Self");
      }
      bool eq = false;
      if (!gen_type_keys_equal(g, recv_type->as.list.items[2], self_type,
                               &eq)) {
        return false;
      }
      if (!eq) {
        return gen_fail(g, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "method value receiver does not match Self");
      }
      actual_region = recv_type->as.list.items[1];
      mode = recv_kind == 3 ? "ref-mut" : "ref";
    } else {
      bool eq = false;
      if (!gen_type_keys_equal(g, recv_type, self_type, &eq)) return false;
      if (!eq || recv_kind == 3) {
        return gen_fail(g, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "method value receiver does not match Self");
      }
      actual_region = gen_new_atom(g, "frame", 5u, form->span);
      if (actual_region == NULL) return false;
      mode = "capture-ref";
    }
  } else {
    bool eq = false;
    if (!gen_type_keys_equal(g, recv_type, self_type, &eq)) return false;
    if (!eq) {
      return gen_fail(g, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "method value receiver does not match Self");
    }
    mode = "own";
  }

  const anl_sexpr *params_form = NULL;
  const anl_sexpr *ret_type = NULL;
  const anl_sexpr *effects = NULL;
  if (!gen_method_signature_parts(g, trait_method, self_type, true,
                                  formal_region, actual_region, subst,
                                  requester, form, &params_form, &ret_type,
                                  &effects)) {
    return false;
  }
  if (self_dyn) {
    size_t slot_index = 0;
    const anl_sexpr *slot_method = NULL;
    if (!gen_dyn_find_slot(g, trait_name, method_name, form, &slot_index,
                           &slot_method)) {
      return false;
    }
    (void)slot_method;
    char slot_buf[32];
    int slot_n = snprintf(slot_buf, sizeof(slot_buf), "%zu", slot_index);
    if (slot_n < 0 || (size_t)slot_n >= sizeof(slot_buf)) {
      g->oom = true;
      g->failed = true;
      return false;
    }
    const bool method_mut = recv_kind == 3;
    const bool linear = method_mut;
    const anl_sexpr *fn_type = gen_method_fn_type(
        g, params_form, ret_type, effects, linear, actual_region, form->span);
    if (fn_type == NULL) return false;
    const anl_sexpr *op = gen_new_atom(g, "method.make.dyn",
                                     strlen("method.make.dyn"), form->span);
    const anl_sexpr *slot_atom =
        gen_new_atom(g, slot_buf, (size_t)slot_n, form->span);
    const anl_sexpr *recv_mode =
        gen_new_atom(g, mode, strlen(mode), form->span);
    const anl_sexpr *mut_atom =
        gen_new_atom(g, method_mut ? "mut" : "shared",
                     method_mut ? 3u : 6u, form->span);
    if (op == NULL || slot_atom == NULL || recv_mode == NULL ||
        mut_atom == NULL) {
      return false;
    }
    const anl_sexpr *parts[8] = {op, trait_name, method_name, slot_atom,
                                 recv_mode, mut_atom, fn_type, recv_operand};
    *out = gen_new_list(g, parts, 8u, form->span);
    return *out != NULL;
  }
  const anl_gen_impl *impl = NULL;
  if (!gen_resolve_impl(g, trait_name, self_type, form, requester, &impl)) {
    return false;
  }
  const anl_gen_impl_method *im = gen_impl_find_method(impl, method_name);
  if (im == NULL || im->symbol_atom == NULL) {
    return gen_fail_fmt(g, form, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
                        "impl %.*s %s is missing method %.*s",
                        (int)trait_name->as.atom.len,
                        trait_name->as.atom.data,
                        impl->type_key != NULL ? impl->type_key : "",
                        (int)method_name->as.atom.len,
                        method_name->as.atom.data);
  }
  const bool linear = recv_kind == 2 || recv_kind == 3 ? recv_kind == 3 : true;
  const anl_sexpr *marker_region = NULL;
  if (strcmp(mode, "ref") == 0 || strcmp(mode, "ref-mut") == 0 ||
      strcmp(mode, "capture-ref") == 0) {
    marker_region = actual_region;
  }
  const anl_sexpr *fn_type = gen_method_fn_type(
      g, params_form, ret_type, effects, linear, marker_region, form->span);
  if (fn_type == NULL) return false;
  const anl_sexpr *op = gen_new_atom(g, "method.make.concrete",
                                     strlen("method.make.concrete"), form->span);
  const anl_sexpr *mode_atom =
      gen_new_atom(g, mode, strlen(mode), form->span);
  if (op == NULL || mode_atom == NULL) return false;
  const anl_sexpr *parts[7] = {op, trait_name, method_name, im->symbol_atom,
                               mode_atom, fn_type, recv_operand};
  *out = gen_new_list(g, parts, 7u, form->span);
  return *out != NULL;
}

static bool gen_rewrite_op(anl_gen_ctx *g, const anl_sexpr *form,
                           const anl_gen_subst *subst,
                           anl_gen_instance *requester,
                           const anl_sexpr **out) {
  if (!is_list(form) || form->as.list.len == 0u ||
      !is_atom(form->as.list.items[0])) {
    *out = form;
    return true;
  }
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];
  if (atom_is(head, "let")) {
    if (len == 3u && is_list(items[2])) {
      const anl_sexpr *rhs = NULL;
      if (!gen_rewrite_op(g, items[2], subst, requester, &rhs)) return false;
      const anl_sexpr *parts[3] = {items[0], items[1], rhs};
      *out = gen_new_list(g, parts, 3u, form->span);
      return *out != NULL;
    }
    *out = form;
    return true;
  }
  if (atom_is(head, "unsafe")) {
    if (len == 2u && is_list(items[1])) {
      const anl_sexpr *inner = NULL;
      if (!gen_rewrite_op(g, items[1], subst, requester, &inner)) return false;
      const anl_sexpr *parts[2] = {items[0], inner};
      *out = gen_new_list(g, parts, 2u, form->span);
      return *out != NULL;
    }
    *out = form;
    return true;
  }
  if (atom_is(head, "defer")) {
    if (len < 2u) {
      *out = form;
      return true;
    }
    const anl_sexpr **body = (const anl_sexpr **)gen_alloc(
        g, len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
    if (body == NULL) return false;
    body[0] = items[0];
    bool changed = false;
    for (size_t i = 1; i < len; ++i) {
      const anl_sexpr *rewritten = NULL;
      if (!gen_rewrite_op(g, items[i], subst, requester, &rewritten)) {
        return false;
      }
      body[i] = rewritten;
      if (rewritten != items[i]) changed = true;
    }
    *out = changed ? gen_new_list(g, body, len, form->span) : form;
    return *out != NULL;
  }
  if (atom_is(head, "call")) {
    if (len < 2u) {
      *out = form;
      return true;
    }
    const anl_sexpr *target = items[1];
    if (is_list(target)) {
      if (!is_form(target, "inst")) {
        return gen_fail(g, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                        "call target must be a function name or "
                        "(inst NAME TYPE...)");
      }
      const anl_sexpr *symbol = NULL;
      if (!gen_rewrite_call_inst(g, target, subst, requester, &symbol)) {
        return false;
      }
      const anl_sexpr **new_items = (const anl_sexpr **)gen_alloc(
          g, len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
      if (new_items == NULL) return false;
      for (size_t i = 0; i < len; ++i) new_items[i] = items[i];
      new_items[1] = symbol;
      *out = gen_new_list(g, new_items, len, form->span);
      return *out != NULL;
    }
    if (is_atom(target) && gen_find_fn_tpl(g, target) != NULL) {
      return gen_fail_fmt(g, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "function %.*s has type parameters; use (call "
                          "(inst %.*s T...) ...)",
                          (int)target->as.atom.len, target->as.atom.data,
                          (int)target->as.atom.len, target->as.atom.data);
    }
    *out = form;
    return true;
  }
  if (atom_is(head, "dyn.make")) {
    if (len != 3u || !is_atom(items[1]) ||
        !is_type_param_name_chk(items[1])) {
      return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "dyn.make must be (dyn.make TRAIT EXPR)");
    }
    const anl_sexpr *trait_name = items[1];
    const anl_sexpr *trait_decl = gen_find_trait_decl(g, trait_name);
    if (trait_decl == NULL) {
      return gen_fail_fmt(g, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown trait %.*s", (int)trait_name->as.atom.len,
                          trait_name->as.atom.data);
    }
    if (!chk_require_trait_object_safe(g->chk, trait_name, trait_decl, form)) {
      g->failed = true;
      return false;
    }
    const anl_sexpr *stype = NULL;
    if (!is_atom(items[2]) ||
        !gen_lookup_value_type_concrete(g, items[2], &stype) ||
        stype == NULL) {
      return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "dyn.make requires a concrete value temporary");
    }
    const anl_sexpr *concrete_type = NULL;
    if (!gen_rewrite_type(g, stype, subst, false, requester, &concrete_type)) {
      return false;
    }
    const anl_gen_impl *impl = NULL;
    if (!gen_resolve_impl(g, trait_name, concrete_type, form, requester,
                          &impl)) {
      return false;
    }
    const anl_sexpr *seen[64];
    size_t seen_count = 0;
    gen_dyn_slot *slots = NULL;
    size_t slot_count = 0;
    size_t slot_cap = 0;
    if (!gen_dyn_collect_slots(g, trait_name, concrete_type, form, requester,
                               impl, seen, &seen_count, &slots, &slot_count,
                               &slot_cap)) {
      return false;
    }
    if (impl->type_key == NULL) {
      return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "dyn.make impl has no type key");
    }
    const size_t new_len = 5u + slot_count;
    const anl_sexpr **new_items = (const anl_sexpr **)gen_alloc(
        g, new_len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
    if (new_items == NULL) return false;
    anl_sexpr *new_head = gen_new_atom(g, "dyn.make.concrete", 17u,
                                       head->span);
    anl_sexpr *type_key_atom = gen_new_atom(g, impl->type_key,
                                           impl->type_key_len, form->span);
    if (new_head == NULL || type_key_atom == NULL) return false;
    new_items[0] = new_head;
    new_items[1] = trait_name;
    new_items[2] = concrete_type;
    new_items[3] = type_key_atom;
    new_items[4] = items[2];
    for (size_t i = 0; i < slot_count; ++i) {
      anl_sexpr *slot_head = gen_new_atom(g, "slot", 4u, form->span);
      const anl_sexpr *recv_atom = gen_new_atom(
          g, slots[i].has_receiver ? "yes" : "no",
          slots[i].has_receiver ? 3u : 2u, form->span);
      if (slot_head == NULL || recv_atom == NULL) return false;
      const anl_sexpr *slot_parts[4] = {slot_head, slots[i].method,
                                        slots[i].symbol, recv_atom};
      new_items[5u + i] = gen_new_list(g, slot_parts, 4u, form->span);
      if (new_items[5u + i] == NULL) return false;
    }
    *out = gen_new_list(g, new_items, new_len, form->span);
    return *out != NULL;
  }
  if (atom_is(head, "method")) {
    return gen_rewrite_method(g, form, subst, requester, out);
  }
  if (atom_is(head, "call.dyn")) {
    return gen_rewrite_call_dyn(g, form, subst, requester, out);
  }
  if (atom_is(head, "call.trait")) {
    if (len < 3u) {
      return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "call.trait must be (call.trait TRAIT METHOD ARG...)");
    }
    const anl_sexpr *trait_name = NULL;
    const anl_sexpr *type_expr = NULL;
    const anl_sexpr *target = items[1];
    if (is_list(target) && target->as.list.len == 2u &&
        is_atom(target->as.list.items[0])) {
      trait_name = target->as.list.items[0];
      type_expr = target->as.list.items[1];
    } else if (is_atom(target)) {
      trait_name = target;
    } else {
      return gen_fail(g, target, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "call.trait target must be TRAIT or (TRAIT TYPE)");
    }
    const anl_sexpr *method_name = items[2];
    if (!is_atom(method_name)) {
      return gen_fail(g, method_name, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "call.trait method must be a method name");
    }
    const anl_sexpr *trait_decl = gen_find_trait_decl(g, trait_name);
    if (trait_decl == NULL) {
      return gen_fail_fmt(g, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown trait %.*s",
                          (int)trait_name->as.atom.len,
                          trait_name->as.atom.data);
    }
    const anl_sexpr *concrete_type = NULL;
    if (type_expr != NULL) {
      if (!gen_rewrite_type(g, type_expr, subst, false, requester,
                            &concrete_type)) {
        return false;
      }
    } else {
      const anl_sexpr *trait_method =
          gen_trait_find_method(trait_decl, method_name);
      if (trait_method == NULL) {
        return gen_fail_fmt(g, method_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                            "unknown trait method %.*s.%.*s",
                            (int)trait_name->as.atom.len,
                            trait_name->as.atom.data,
                            (int)method_name->as.atom.len,
                            method_name->as.atom.data);
      }
      const anl_sexpr *mparams = find_fn_field(trait_method, "params");
      if (mparams == NULL || len - 3u != mparams->as.list.len - 1u) {
        return gen_fail(g, form, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                        "call.trait argument count does not match trait method signature");
      }
      const anl_sexpr *inferred = NULL;
      bool conflict = false;
      for (size_t i = 0; i < len - 3u; ++i) {
        const anl_sexpr *arg_type = NULL;
        if (!gen_lookup_value_type_concrete(g, items[i + 3u],
                                            &arg_type)) {
          return gen_fail(
              g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
              "cannot infer Self for call.trait; use (call.trait (TRAIT TYPE) METHOD ...)");
        }
        const anl_sexpr *param = mparams->as.list.items[i + 1u];
        if (!is_list(param) || param->as.list.len != 2u) {
          return gen_fail(g, param, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "malformed trait method parameter");
        }
        if (!gen_infer_self_from_param(g, param->as.list.items[1],
                                       arg_type, &inferred, &conflict)) {
          return false;
        }
        if (conflict) {
          return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "conflicting Self types in call.trait arguments");
        }
      }
      if (inferred == NULL) {
        return gen_fail(
            g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
            "cannot infer Self for call.trait; use (call.trait (TRAIT TYPE) METHOD ...)");
      }
      concrete_type = inferred;
    }
    const anl_gen_impl *impl = NULL;
    if (!gen_resolve_impl(g, trait_name, concrete_type, form, requester,
                          &impl)) {
      return false;
    }
    const anl_gen_impl_method *im =
        gen_impl_find_method(impl, method_name);
    if (im == NULL) {
      return gen_fail_fmt(g, method_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown trait method %.*s.%.*s",
                          (int)trait_name->as.atom.len,
                          trait_name->as.atom.data,
                          (int)method_name->as.atom.len,
                          method_name->as.atom.data);
    }
    const size_t new_len = len - 1u;
    const anl_sexpr **new_items = (const anl_sexpr **)gen_alloc(
        g, new_len * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
    if (new_items == NULL) return false;
    anl_sexpr *call_head = gen_new_atom(g, "call", 4u, head->span);
    if (call_head == NULL) return false;
    new_items[0] = call_head;
    new_items[1] = im->symbol_atom;
    for (size_t i = 3u; i < len; ++i) {
      new_items[i - 1u] = items[i];
    }
    *out = gen_new_list(g, new_items, new_len, form->span);
    return *out != NULL;
  }
  if (atom_is(head, "assoc-const")) {
    if (len != 4u || !is_atom(items[1]) || !is_atom(items[2])) {
      return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "assoc-const must be (assoc-const TRAIT ITEM TYPE)");
    }
    const anl_sexpr *trait_name = items[1];
    const anl_sexpr *const_name = items[2];
    const anl_sexpr *trait_decl = gen_find_trait_decl(g, trait_name);
    if (trait_decl == NULL) {
      return gen_fail_fmt(g, trait_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown trait %.*s",
                          (int)trait_name->as.atom.len,
                          trait_name->as.atom.data);
    }
    const anl_sexpr *cdecl =
        gen_trait_find_assoc_const_decl(trait_decl, const_name);
    if (cdecl == NULL) {
      return gen_fail_fmt(g, const_name, ANL_DIAG_UNKNOWN_NAME, "NAME",
                          "unknown associated const %.*s.%.*s",
                          (int)trait_name->as.atom.len,
                          trait_name->as.atom.data,
                          (int)const_name->as.atom.len,
                          const_name->as.atom.data);
    }
    const anl_sexpr *concrete_type = NULL;
    if (!gen_rewrite_type(g, items[3], subst, false, requester,
                          &concrete_type)) {
      return false;
    }
    const anl_gen_impl *impl = NULL;
    if (!gen_resolve_impl(g, trait_name, concrete_type, form, requester,
                          &impl)) {
      return false;
    }
    const anl_gen_assoc_const_binding *binding =
        gen_impl_assoc_const_binding(impl, const_name);
    if (binding == NULL) {
      return gen_fail_fmt(
          g, form, ANL_DIAG_E_TRAIT_METHOD, "TYPE",
          "impl %.*s %s is missing associated const %.*s",
          (int)trait_name->as.atom.len, trait_name->as.atom.data,
          impl->type_key, (int)const_name->as.atom.len,
          const_name->as.atom.data);
    }
    const anl_sexpr *ctype = binding->type != NULL
                                 ? binding->type : cdecl->as.list.items[3];
    bool lit_ok = false;
    const anl_sexpr *lit =
        gen_assoc_const_literal_node(ctype, binding->value, &lit_ok);
    if (lit == NULL || !lit_ok) {
      return gen_fail_fmt(
          g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
          "impl %.*s %s associated const %.*s value type mismatch",
          (int)trait_name->as.atom.len, trait_name->as.atom.data,
          impl->type_key, (int)const_name->as.atom.len,
          const_name->as.atom.data);
    }
    anl_sexpr *const_head = gen_new_atom(g, "const", 5u, head->span);
    if (const_head == NULL) return false;
    const anl_sexpr *parts[3] = {const_head, ctype, lit};
    *out = gen_new_list(g, parts, 3u, form->span);
    return *out != NULL;
  }
  if (atom_is(head, "fnref")) {
    if (len == 2u && is_form(items[1], "inst")) {
      const anl_sexpr *symbol = NULL;
      if (!gen_rewrite_call_inst(g, items[1], subst, requester, &symbol)) {
        return false;
      }
      const anl_sexpr *fparts[2] = {head, symbol};
      *out = gen_new_list(g, fparts, 2u, form->span);
      return *out != NULL;
    }
    if (len == 2u && is_atom(items[1]) &&
        gen_find_fn_tpl(g, items[1]) != NULL) {
      return gen_fail_fmt(g, items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                          "generic function %.*s cannot be used as a function "
                          "value",
                          (int)items[1]->as.atom.len,
                          items[1]->as.atom.data);
    }
    *out = form;
    return true;
  }
  if ((atom_is(head, "move") || atom_is(head, "copy")) && len == 2u) {
    /* Frontend hidden result locals (match_tmp/if_tmp/idx_tmp/vec_tmp) are
       moved at their join point so a loop can store the same local again on
       the next iteration.  Keep the move when the concrete type is Copy so
       the source place stays MOVED instead of leaking INITIALIZED state. */
    if (atom_is(head, "move") && gen_is_hidden_local_move_keep(items[1])) {
      *out = form;
      return true;
    }
    const anl_sexpr *ptype = gen_place_type(g, items[1]);
    if (ptype != NULL) {
      const bool is_copy = gen_concrete_type_is_copy(ptype);
      if ((atom_is(head, "move") && is_copy) ||
          (atom_is(head, "copy") && !is_copy)) {
        anl_sexpr *new_head = gen_new_atom(
            g, is_copy ? "copy" : "move", 4u, head->span);
        if (new_head == NULL) return false;
        const anl_sexpr *parts[2] = {new_head, items[1]};
        *out = gen_new_list(g, parts, 2u, form->span);
        return *out != NULL;
      }
    }
    *out = form;
    return true;
  }
  if (atom_is(head, "sizeof") || atom_is(head, "alignof")) {
    if (len != 2u) {
      return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "sizeof/alignof takes one type");
    }
    const anl_sexpr *ty = NULL;
    if (!gen_rewrite_type(g, items[1], subst, false, requester, &ty)) {
      return false;
    }
    size_t size = 0;
    size_t align = 0;
    if (!anl_layout_size_align(g->layout_list, ty, &size, &align)) {
      return gen_fail_fmt(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "%.*s requires a sized type",
                          (int)head->as.atom.len, head->as.atom.data);
    }
    size_t value = atom_is(head, "sizeof") ? size : align;
    return gen_const_u64(g, form->span, value, out);
  }
  if (atom_is(head, "offsetof")) {
    if (len != 3u) {
      return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "offsetof takes a struct type and a field name");
    }
    const anl_sexpr *ty = NULL;
    if (!gen_rewrite_type(g, items[1], subst, false, requester, &ty)) {
      return false;
    }
    if (!is_atom(items[2])) {
      return gen_fail(g, items[2], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "offsetof field must be a field name");
    }
    size_t offset = 0;
    if (!anl_layout_field_offset(g->layout_list, ty, items[2], &offset,
                                 NULL)) {
      return gen_fail(g, form, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "offsetof requires a repr(C) struct type");
    }
    return gen_const_u64(g, form->span, offset, out);
  }
  bool changed = false;
  const anl_sexpr *rewritten = NULL;
  if (!gen_rewrite_instruction_slots(g, form, subst, requester, &changed,
                                     &rewritten)) {
    return false;
  }
  *out = rewritten;
  return true;
}

static bool gen_rewrite_instr(anl_gen_ctx *g, const anl_sexpr *form,
                              const anl_gen_subst *subst,
                              anl_gen_instance *requester,
                              const anl_sexpr **out) {
  if (is_form(form, "let") && form->as.list.len == 3u &&
      is_list(form->as.list.items[2])) {
    const anl_sexpr *rhs = NULL;
    if (!gen_rewrite_op(g, form->as.list.items[2], subst, requester, &rhs)) {
      return false;
    }
    if (rhs == form->as.list.items[2]) {
      *out = form;
      return true;
    }
    const anl_sexpr *parts[3] = {form->as.list.items[0],
                                 form->as.list.items[1], rhs};
    *out = gen_new_list(g, parts, 3u, form->span);
    return *out != NULL;
  }
  return gen_rewrite_op(g, form, subst, requester, out);
}

/* Frontend `(set name value)` clears the old binding with a `move` temp and
 * an explicit `drop` before storing the new value. Monomorphizing that move
 * to `copy` for a Copy type would leave the place initialized and the store
 * would be rejected as overwriting an initialized local, so preserve this
 * exact clear sequence (the validator accepts move/drop of Copy values). */
static bool gen_is_set_clear_start(const anl_sexpr *block, size_t j) {
  if (block == NULL || !is_list(block) || j + 2u >= block->as.list.len) {
    return false;
  }
  const anl_sexpr *let_form = block->as.list.items[j];
  const anl_sexpr *drop_form = block->as.list.items[j + 1u];
  const anl_sexpr *store_form = block->as.list.items[j + 2u];
  if (!is_form(let_form, "let") || let_form->as.list.len != 3u ||
      !is_form(drop_form, "drop") || drop_form->as.list.len != 2u ||
      !is_form(store_form, "store") || store_form->as.list.len != 3u) {
    return false;
  }
  const anl_sexpr *temp = let_form->as.list.items[1];
  const anl_sexpr *rhs = let_form->as.list.items[2];
  if (!is_atom(temp) || !is_form(rhs, "move") || rhs->as.list.len != 2u) {
    return false;
  }
  const anl_sexpr *place = rhs->as.list.items[1];
  if (!is_atom(place) || place->as.atom.len < 2u ||
      place->as.atom.data[0] != '$') {
    return false;
  }
  if (!atoms_equal(drop_form->as.list.items[1], temp)) return false;
  return atoms_equal(store_form->as.list.items[1], place);
}

static bool gen_rewrite_blocks(anl_gen_ctx *g, const anl_sexpr *blocks_form,
                               const anl_gen_subst *subst,
                               anl_gen_instance *requester,
                               const anl_sexpr **out) {
  if (!is_list(blocks_form) || blocks_form->as.list.len == 0u) {
    *out = blocks_form;
    return true;
  }
  const anl_sexpr **bitems = (const anl_sexpr **)gen_alloc(
      g, blocks_form->as.list.len * sizeof(anl_sexpr *),
      _Alignof(anl_sexpr *));
  if (bitems == NULL) return false;
  bitems[0] = blocks_form->as.list.items[0];
  for (size_t i = 1; i < blocks_form->as.list.len; ++i) {
    const anl_sexpr *block = blocks_form->as.list.items[i];
    if (!is_list(block) || block->as.list.len < 2u) {
      bitems[i] = block;
      continue;
    }
    const anl_sexpr **blk_items = (const anl_sexpr **)gen_alloc(
        g, block->as.list.len * sizeof(anl_sexpr *),
        _Alignof(anl_sexpr *));
    if (blk_items == NULL) return false;
    blk_items[0] = block->as.list.items[0];
    blk_items[1] = block->as.list.items[1];
    for (size_t j = 2; j < block->as.list.len; ++j) {
      if (gen_is_set_clear_start(block, j)) {
        blk_items[j] = block->as.list.items[j];
        continue;
      }
      const anl_sexpr *instr = NULL;
      if (!gen_rewrite_instr(g, block->as.list.items[j], subst, requester,
                             &instr)) {
        return false;
      }
      blk_items[j] = instr;
      if (!gen_record_temp_type(g, instr)) return false;
    }
    anl_sexpr *new_block = gen_new_list(g, blk_items, block->as.list.len,
                                        block->span);
    if (new_block == NULL) return false;
    bitems[i] = new_block;
  }
  *out = gen_new_list(g, bitems, blocks_form->as.list.len, blocks_form->span);
  return *out != NULL;
}

static bool gen_rewrite_fn(anl_gen_ctx *g, const anl_sexpr *decl,
                           const anl_gen_subst *subst,
                           anl_gen_instance *requester,
                           const anl_sexpr *new_name, bool include_body,
                           const anl_sexpr **out) {
  if (!is_form(decl, "fn") || decl->as.list.len < 2u) {
    *out = decl;
    return true;
  }
  anl_gen_local *prev_locals = g->locals;
  size_t prev_local_count = g->local_count;
  size_t prev_local_cap = g->local_cap;
  g->locals = NULL;
  g->local_count = 0u;
  g->local_cap = 0u;
  anl_gen_temp_type *prev_temps = g->temp_types;
  size_t prev_temp_count = g->temp_type_count;
  size_t prev_temp_cap = g->temp_type_cap;
  g->temp_types = NULL;
  g->temp_type_count = 0u;
  g->temp_type_cap = 0u;
  size_t max_items = decl->as.list.len + 2u;
  const anl_sexpr **items = (const anl_sexpr **)gen_alloc(
      g, max_items * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
  if (items == NULL) return false;
  size_t count = 0;
  for (size_t i = 0; i < decl->as.list.len; ++i) {
    const anl_sexpr *part = decl->as.list.items[i];
    if (i == 0u) {
      items[count++] = part;
      continue;
    }
    if (i == 1u) {
      items[count++] = new_name != NULL ? new_name : part;
      continue;
    }
    if (is_form(part, "type-params")) continue;
    if (is_form(part, "bounds") || is_form(part, "where")) continue;
    if (is_form(part, "params")) {
      const anl_sexpr **pitems = (const anl_sexpr **)gen_alloc(
          g, (part->as.list.len > 0u ? part->as.list.len : 1u) *
                 sizeof(anl_sexpr *),
          _Alignof(anl_sexpr *));
      if (pitems == NULL) return false;
      pitems[0] = part->as.list.items[0];
      for (size_t j = 1; j < part->as.list.len; ++j) {
        const anl_sexpr *param = part->as.list.items[j];
        if (!is_list(param) || param->as.list.len != 2u) {
          pitems[j] = param;
          continue;
        }
        const anl_sexpr *ptype = NULL;
        if (!gen_rewrite_type(g, param->as.list.items[1], subst, false,
                              requester, &ptype)) {
          return false;
        }
        const anl_sexpr *pair[2] = {param->as.list.items[0], ptype};
        pitems[j] = gen_new_list(g, pair, 2u, param->span);
        if (pitems[j] == NULL) return false;
        if (!gen_local_add(g, param->as.list.items[0], ptype)) return false;
      }
      items[count++] = gen_new_list(g, pitems, part->as.list.len, part->span);
      if (items[count - 1u] == NULL) return false;
      continue;
    }
    if (is_form(part, "ret")) {
      if (part->as.list.len != 2u) {
        items[count++] = part;
        continue;
      }
      const anl_sexpr *rtype = NULL;
      if (!gen_rewrite_type(g, part->as.list.items[1], subst, false,
                            requester, &rtype)) {
        return false;
      }
      const anl_sexpr *ritems[2] = {part->as.list.items[0], rtype};
      items[count++] = gen_new_list(g, ritems, 2u, part->span);
      if (items[count - 1u] == NULL) return false;
      continue;
    }
    if (is_form(part, "locals")) {
      if (!include_body) {
        items[count++] = part;
        continue;
      }
      const anl_sexpr **litems = (const anl_sexpr **)gen_alloc(
          g, (part->as.list.len > 0u ? part->as.list.len : 1u) *
                 sizeof(anl_sexpr *),
          _Alignof(anl_sexpr *));
      if (litems == NULL) return false;
      litems[0] = part->as.list.items[0];
      for (size_t j = 1; j < part->as.list.len; ++j) {
        const anl_sexpr *local = part->as.list.items[j];
        if (!is_list(local) || local->as.list.len != 2u) {
          litems[j] = local;
          continue;
        }
        const anl_sexpr *ltype = NULL;
        if (!gen_rewrite_type(g, local->as.list.items[1], subst, false,
                              requester, &ltype)) {
          return false;
        }
        const anl_sexpr *pair[2] = {local->as.list.items[0], ltype};
        litems[j] = gen_new_list(g, pair, 2u, local->span);
        if (litems[j] == NULL) return false;
        if (!gen_local_add(g, local->as.list.items[0], ltype)) return false;
      }
      items[count++] = gen_new_list(g, litems, part->as.list.len, part->span);
      if (items[count - 1u] == NULL) return false;
      continue;
    }
    if (is_form(part, "blocks")) {
      if (!include_body) {
        items[count++] = part;
        continue;
      }
      const anl_sexpr *new_blocks = NULL;
      if (!gen_rewrite_blocks(g, part, subst, requester, &new_blocks)) {
        return false;
      }
      items[count++] = new_blocks;
      continue;
    }
    items[count++] = part;
  }
  const anl_sexpr *result = gen_new_list(g, items, count, decl->span);
  g->locals = prev_locals;
  g->local_count = prev_local_count;
  g->local_cap = prev_local_cap;
  g->temp_types = prev_temps;
  g->temp_type_count = prev_temp_count;
  g->temp_type_cap = prev_temp_cap;
  if (result == NULL) return false;
  *out = result;
  return true;
}

static bool gen_request_function(anl_gen_ctx *g, const anl_gen_fn_tpl *tpl,
                                 const anl_sexpr **args, size_t arg_count,
                                 anl_gen_instance *requester, anl_span at_span,
                                 const anl_sexpr **out) {
  anl_gen_text *texts = NULL;
  if (!gen_make_texts(g, args, arg_count, &texts)) return false;
  char *region_text = NULL;
  size_t region_len = 0;
  const anl_sexpr *regions_form = find_fn_field(tpl->decl, "regions");
  if (regions_form != NULL && regions_form->as.list.len > 1u) {
    anl_buf rbuf;
    anl_buf_init(&rbuf);
    if (!gen_compact_text(g, &rbuf, regions_form)) {
      anl_buf_free(&rbuf);
      return false;
    }
    region_text = gen_buf_finish(g, &rbuf, &region_len);
    if (region_text == NULL) return false;
  }
  char *symbol = NULL;
  size_t symbol_len = 0;
  if (!gen_make_symbol(g, false, tpl->name, texts, arg_count, region_text,
                       region_len, &symbol, &symbol_len)) {
    return false;
  }
  anl_gen_instance *existing =
      gen_find_instance(g, false, symbol, symbol_len);
  if (existing != NULL) {
    *out = existing->name;
    return true;
  }
  char *display = NULL;
  char *short_display = NULL;
  if (!gen_make_display(g, true, tpl->name, texts, arg_count, &display) ||
      !gen_make_display(g, false, tpl->name, texts, arg_count,
                        &short_display)) {
    return false;
  }
  size_t depth = requester != NULL ? requester->depth + 1u : 1u;
  if (requester != NULL) {
    size_t *sizes = (size_t *)gen_alloc(
        g, (arg_count > 0u ? arg_count : 1u) * sizeof(size_t),
        _Alignof(size_t));
    if (sizes == NULL) return false;
    for (size_t i = 0; i < arg_count; ++i) {
      if (!gen_type_size(g, args[i], 0, &sizes[i])) return false;
    }
    if (!gen_check_cycle(g, tpl->decl, requester, sizes, arg_count,
                         short_display, at_span)) {
      return false;
    }
  }
  if (depth > ANL_GEN_MAX_DEPTH) {
    return gen_diag(g, at_span, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "generic instantiation depth limit (32) exceeded");
  }
  if (g->inst_count >= ANL_GEN_MAX_INSTANCES) {
    return gen_diag(g, at_span, ANL_DIAG_UNSUPPORTED, "TYPE",
                    "generic instance limit (1024) exceeded");
  }
  anl_gen_instance *inst = NULL;
  if (!gen_prepare_instance(g, false, tpl->decl, tpl->name, tpl->params_inner,
                            args, arg_count, symbol, symbol_len, display,
                            short_display, requester, depth, at_span, &inst)) {
    return false;
  }
  anl_gen_subst subst;
  subst.params = tpl->params_inner;
  subst.args = inst->args;
  subst.arg_count = inst->arg_count;
  if (!gen_push_stack(g, inst)) return false;
  if (!gen_check_instance_bounds(g, tpl->decl, &subst, inst)) {
    g->stack_len -= 1u;
    return false;
  }
  const anl_sexpr *decl = NULL;
  bool ok = gen_rewrite_fn(g, tpl->decl, &subst, inst, inst->name, true,
                           &decl);
  g->stack_len -= 1u;
  if (!ok) return false;
  inst->arg_texts = texts;
  inst->region_shape = region_text;
  inst->region_shape_len = region_len;
  inst->decl = decl;
  inst->generated = true;
  *out = inst->name;
  return true;
}

static const char *gen_instance_context(anl_type_checker *chk,
                                        const anl_gen_instance *inst) {
  if (inst == NULL || !inst->generated || inst->display == NULL) return NULL;
  const anl_gen_instance *chain[16];
  size_t chain_count = 0;
  for (const anl_gen_instance *p = inst->parent;
       p != NULL && chain_count < 16u; p = p->parent) {
    chain[chain_count++] = p;
  }
  anl_buf buf;
  anl_buf_init(&buf);
  bool ok = anl_buf_append(&buf, "in instance ", 12u) &&
            anl_buf_append(&buf, inst->display, strlen(inst->display));
  if (ok && chain_count > 0u) {
    ok = anl_buf_append(&buf, " (from ", 7u);
    for (size_t i = chain_count; ok && i > 0u; --i) {
      const char *name = chain[i - 1u]->short_display;
      if (name == NULL) name = chain[i - 1u]->display;
      ok = anl_buf_append(&buf, name, strlen(name));
      if (i > 1u) ok = ok && anl_buf_append(&buf, " -> ", 4u);
    }
    ok = ok && anl_buf_append_byte(&buf, ')');
  }
  if (!ok) {
    anl_buf_free(&buf);
    return NULL;
  }
  char *copy = (char *)anl_arena_alloc(chk->arena, buf.len + 1u, 1);
  if (copy != NULL) {
    memcpy(copy, buf.data, buf.len);
    copy[buf.len] = '\0';
  }
  anl_buf_free(&buf);
  return copy;
}

static void gen_annotate_instance_diag(anl_type_checker *chk,
                                       const anl_gen_instance *inst) {
  if (chk == NULL || chk->diags == NULL || chk->diags->len == 0u ||
      inst == NULL || !inst->generated || inst->display == NULL) {
    return;
  }
  anl_diag *diag = &chk->diags->items[chk->diags->len - 1u];
  if (diag->message != NULL &&
      strncmp(diag->message, "in instance ", 12u) == 0) {
    return;
  }
  const char *context = gen_instance_context(chk, inst);
  if (context == NULL) return;
  anl_buf buf;
  anl_buf_init(&buf);
  bool ok = anl_buf_append(&buf, context, strlen(context)) &&
            anl_buf_append(&buf, ": ", 2u) &&
            anl_buf_append(&buf, diag->message ? diag->message : "",
                           diag->message ? strlen(diag->message) : 0u);
  if (!ok) {
    anl_buf_free(&buf);
    return;
  }
  char *copy = (char *)anl_arena_alloc(chk->arena, buf.len + 1u, 1);
  if (copy != NULL) {
    memcpy(copy, buf.data, buf.len);
    copy[buf.len] = '\0';
    diag->message = copy;
  }
  anl_buf_free(&buf);
}

static int gen_instance_name_cmp(const void *a, const void *b) {
  const anl_gen_instance *ia = *(const anl_gen_instance *const *)a;
  const anl_gen_instance *ib = *(const anl_gen_instance *const *)b;
  size_t la = ia->name->as.atom.len;
  size_t lb = ib->name->as.atom.len;
  size_t n = la < lb ? la : lb;
  int cmp = memcmp(ia->name->as.atom.data, ib->name->as.atom.data, n);
  if (cmp != 0) return cmp;
  if (la < lb) return -1;
  if (la > lb) return 1;
  return 0;
}

static int gen_impl_fn_cmp(const void *a, const void *b) {
  const anl_gen_impl_fn *ia = (const anl_gen_impl_fn *)a;
  const anl_gen_impl_fn *ib = (const anl_gen_impl_fn *)b;
  size_t n = ia->symbol_len < ib->symbol_len ? ia->symbol_len : ib->symbol_len;
  int cmp = memcmp(ia->symbol, ib->symbol, n);
  if (cmp != 0) return cmp;
  if (ia->symbol_len < ib->symbol_len) return -1;
  if (ia->symbol_len > ib->symbol_len) return 1;
  return 0;
}

static bool gen_finish_module(anl_gen_ctx *g, anl_core_module *out) {
  size_t gen_type_count = 0;
  size_t gen_fn_count = 0;
  for (size_t i = 0; i < g->inst_count; ++i) {
    if (g->insts[i]->is_type) {
      gen_type_count += 1u;
    } else {
      gen_fn_count += 1u;
    }
  }
  anl_gen_instance **gen_types = NULL;
  anl_gen_instance **gen_fns = NULL;
  size_t gen_types_cap = 0u;
  size_t gen_fns_cap = 0u;
  if ((gen_type_count > 0u &&
       !gen_reserve(g, (void **)&gen_types, &gen_types_cap, gen_type_count,
                    sizeof(anl_gen_instance *),
                    _Alignof(anl_gen_instance *))) ||
      (gen_fn_count > 0u &&
       !gen_reserve(g, (void **)&gen_fns, &gen_fns_cap, gen_fn_count,
                    sizeof(anl_gen_instance *),
                    _Alignof(anl_gen_instance *)))) {
    return false;
  }
  size_t ti = 0;
  size_t fi = 0;
  for (size_t i = 0; i < g->inst_count; ++i) {
    anl_gen_instance *inst = g->insts[i];
    if (!inst->generated) continue;
    if (inst->is_type) {
      gen_types[ti++] = inst;
    } else {
      gen_fns[fi++] = inst;
    }
  }
  gen_type_count = ti;
  gen_fn_count = fi;
  if (gen_type_count > 1u) {
    qsort(gen_types, gen_type_count, sizeof(anl_gen_instance *),
          gen_instance_name_cmp);
  }
  if (gen_fn_count > 1u) {
    qsort(gen_fns, gen_fn_count, sizeof(anl_gen_instance *),
          gen_instance_name_cmp);
  }
  size_t total_types = g->orig_type_count + gen_type_count;
  anl_sexpr *out_types = NULL;
  if (total_types > 0u || g->module->types != NULL) {
    const anl_sexpr **items = (const anl_sexpr **)gen_alloc(
        g, (total_types + 1u) * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
    if (items == NULL) return false;
    items[0] = gen_new_atom(g, "types", 5u, g->module->span);
    if (items[0] == NULL) return false;
    size_t at = 1u;
    for (size_t i = 0; i < g->orig_type_count; ++i) {
      items[at++] = g->orig_type_decls[i];
    }
    for (size_t i = 0; i < gen_type_count; ++i) {
      items[at++] = gen_types[i]->decl;
    }
    out_types = gen_new_list(g, items, at, g->module->span);
    if (out_types == NULL) return false;
  }
  anl_sexpr *out_imports = NULL;
  if (g->module->imports != NULL) {
    const anl_sexpr **items = (const anl_sexpr **)gen_alloc(
        g, (g->orig_import_count + 1u) * sizeof(anl_sexpr *),
        _Alignof(anl_sexpr *));
    if (items == NULL) return false;
    items[0] = gen_new_atom(g, "imports", 7u, g->module->span);
    if (items[0] == NULL) return false;
    size_t at = 1u;
    for (size_t i = 0; i < g->orig_import_count; ++i) {
      items[at++] = g->orig_import_decls[i];
    }
    out_imports = gen_new_list(g, items, at, g->module->span);
    if (out_imports == NULL) return false;
  }
  if (g->impl_fn_count > 1u) {
    qsort(g->impl_fns, g->impl_fn_count, sizeof(anl_gen_impl_fn),
          gen_impl_fn_cmp);
  }
  const anl_sexpr **fitems = (const anl_sexpr **)gen_alloc(
      g, (g->orig_fn_count + gen_fn_count + g->impl_fn_count + 1u) *
             sizeof(anl_sexpr *),
      _Alignof(anl_sexpr *));
  if (fitems == NULL) return false;
  fitems[0] = gen_new_atom(g, "functions", 9u, g->module->span);
  if (fitems[0] == NULL) return false;
  size_t fat = 1u;
  for (size_t i = 0; i < g->orig_fn_count; ++i) {
    fitems[fat++] = g->orig_fn_decls[i];
  }
  for (size_t i = 0; i < gen_fn_count; ++i) {
    fitems[fat++] = gen_fns[i]->decl;
  }
  for (size_t i = 0; i < g->impl_fn_count; ++i) {
    fitems[fat++] = g->impl_fns[i].decl;
  }
  anl_sexpr *out_functions = gen_new_list(g, fitems, fat, g->module->span);
  if (out_functions == NULL) return false;
  *out = *g->module;
  out->types = out_types;
  out->imports = out_imports;
  out->traits = NULL;
  out->impls = NULL;
  out->functions = out_functions;
  return true;
}

static int gen_meta_symbol_cmp(const void *a, const void *b) {
  const anl_checked_instance *ia = (const anl_checked_instance *)a;
  const anl_checked_instance *ib = (const anl_checked_instance *)b;
  size_t n = ia->symbol_len < ib->symbol_len ? ia->symbol_len : ib->symbol_len;
  int cmp = memcmp(ia->symbol, ib->symbol, n);
  if (cmp != 0) return cmp;
  if (ia->symbol_len < ib->symbol_len) return -1;
  if (ia->symbol_len > ib->symbol_len) return 1;
  return 0;
}

static bool gen_collect_instance_meta(anl_gen_ctx *g,
                                      anl_checked_instance **out,
                                      size_t *out_count) {
  size_t count = 0;
  for (size_t i = 0; i < g->inst_count; ++i) {
    if (g->insts[i]->generated) count += 1u;
  }
  if (count == 0u) {
    *out = NULL;
    *out_count = 0u;
    return true;
  }
  anl_checked_instance *meta = (anl_checked_instance *)gen_alloc(
      g, count * sizeof(anl_checked_instance), _Alignof(anl_checked_instance));
  if (meta == NULL) return false;
  memset(meta, 0, count * sizeof(anl_checked_instance));
  size_t at = 0;
  for (size_t i = 0; i < g->inst_count; ++i) {
    const anl_gen_instance *inst = g->insts[i];
    if (!inst->generated) continue;
    const anl_gen_text *texts = inst->arg_texts;
    if (texts == NULL && inst->arg_count > 0u) {
      anl_gen_text *computed = NULL;
      if (!gen_make_texts(g, inst->args, inst->arg_count, &computed)) {
        return false;
      }
      texts = computed;
    }
    const char **arg_texts = NULL;
    if (inst->arg_count > 0u) {
      arg_texts = (const char **)gen_alloc(
          g, inst->arg_count * sizeof(const char *),
          _Alignof(const char *));
      if (arg_texts == NULL) return false;
      for (size_t j = 0; j < inst->arg_count; ++j) {
        arg_texts[j] = texts != NULL && texts[j].data != NULL
                           ? texts[j].data
                           : "";
      }
    }
    char *canonical_display = NULL;
    size_t canonical_display_len = 0u;
    if (!gen_make_canonical_display(g, inst->tpl_name, texts,
                                    inst->arg_count, &canonical_display,
                                    &canonical_display_len)) {
      return false;
    }
    anl_checked_instance *slot = &meta[at++];
    slot->symbol = inst->name->as.atom.data;
    slot->symbol_len = inst->name->as.atom.len;
    slot->is_type = inst->is_type;
    slot->tpl_name = inst->tpl_name->as.atom.data;
    slot->tpl_name_len = inst->tpl_name->as.atom.len;
    slot->tpl_decl = inst->tpl_decl;
    slot->arg_texts = arg_texts;
    slot->arg_count = inst->arg_count;
    slot->region_shape = inst->region_shape != NULL ? inst->region_shape : "";
    slot->region_shape_len =
        inst->region_shape != NULL ? inst->region_shape_len : 0u;
    slot->display = canonical_display;
    slot->display_len = canonical_display_len;
  }
  if (count > 1u) {
    qsort(meta, count, sizeof(anl_checked_instance), gen_meta_symbol_cmp);
  }
  *out = meta;
  *out_count = count;
  return true;
}

static bool gen_monomorphize_module(anl_type_checker *chk,
                                    const anl_core_module *module,
                                    const anl_core_module **out_module,
                                    anl_gen_instance ***out_insts,
                                    size_t *out_inst_count,
                                    anl_checked_instance **out_meta,
                                    size_t *out_meta_count) {
  anl_gen_ctx g;
  memset(&g, 0, sizeof(g));
  g.chk = chk;
  g.arena = chk->arena;
  g.diags = chk->diags;
  g.module = module;
  g.module_id = module->id != NULL ? module->id : "";
  g.module_id_len = module->id != NULL ? module->id_len : 0u;
  g.layout_list = (anl_sexpr *)gen_alloc(&g, sizeof(anl_sexpr),
                                         _Alignof(anl_sexpr));
  if (g.layout_list == NULL) {
    chk->oom = true;
    chk->failed = true;
    return false;
  }
  memset(g.layout_list, 0, sizeof(*g.layout_list));
  g.layout_list->kind = ANL_SEXPR_LIST;
  g.layout_list->span = module->span;
  if (!gen_collect_templates(&g)) {
    if (g.oom) chk->oom = true;
    chk->failed = true;
    return false;
  }
  if (!gen_collect_traits_impls(&g)) {
    if (g.oom) chk->oom = true;
    chk->failed = true;
    return false;
  }
  if (!gen_validate_impl_supertraits(&g)) {
    if (g.oom) chk->oom = true;
    chk->failed = true;
    return false;
  }
  for (size_t i = 0; i < g.fn_tpl_count; ++i) {
    if (!gen_check_template_projection_bounds(&g, g.fn_tpls[i].decl,
                                              g.fn_tpls[i].params_inner)) {
      if (g.oom) chk->oom = true;
      chk->failed = true;
      return false;
    }
  }
  if (!g.any_generic && !g.has_traits) {
    *out_module = module;
    *out_insts = NULL;
    *out_inst_count = 0u;
    *out_meta = NULL;
    *out_meta_count = 0u;
    return true;
  }
  if (module->types != NULL) {
    const anl_sexpr *section = module->types;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *decl = section->as.list.items[i];
      if (!is_form(decl, "type") || decl->as.list.len < 3u) continue;
      if (decl_type_params_form_chk(decl) != NULL) continue;
      const anl_sexpr *rewritten = NULL;
      if (!gen_make_concrete_type(&g, decl, NULL, false, NULL, NULL,
                                  &rewritten)) {
        if (g.oom) chk->oom = true;
        chk->failed = true;
        return false;
      }
      if (!gen_append_type_decl(&g, &g.orig_type_decls, &g.orig_type_count,
                                &g.orig_type_cap, rewritten) ||
          !gen_add_layout_type(&g, rewritten)) {
        if (g.oom) chk->oom = true;
        chk->failed = true;
        return false;
      }
    }
  }
  if (!gen_generate_impl_fns(&g)) {
    if (g.oom) chk->oom = true;
    chk->failed = true;
    return false;
  }
  if (module->imports != NULL) {
    const anl_sexpr *section = module->imports;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *fn = section->as.list.items[i];
      if (!is_form(fn, "fn") || fn->as.list.len < 2u) continue;
      if (fn_type_params_form_chk(fn) != NULL) continue;
      const anl_sexpr *rewritten = NULL;
      if (!gen_rewrite_fn(&g, fn, NULL, NULL, NULL, true, &rewritten)) {
        if (g.oom) chk->oom = true;
        chk->failed = true;
        return false;
      }
      if (!gen_reserve(&g, (void **)&g.orig_import_decls,
                       &g.orig_import_cap, g.orig_import_count + 1u,
                       sizeof(anl_sexpr *), _Alignof(anl_sexpr *))) {
        if (g.oom) chk->oom = true;
        chk->failed = true;
        return false;
      }
      g.orig_import_decls[g.orig_import_count++] = (anl_sexpr *)rewritten;
    }
  }
  if (module->functions != NULL) {
    const anl_sexpr *section = module->functions;
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *fn = section->as.list.items[i];
      if (!is_form(fn, "fn") || fn->as.list.len < 2u) continue;
      if (fn_type_params_form_chk(fn) != NULL) continue;
      const anl_sexpr *rewritten = NULL;
      if (!gen_rewrite_fn(&g, fn, NULL, NULL, NULL, true, &rewritten)) {
        if (g.oom) chk->oom = true;
        chk->failed = true;
        return false;
      }
      if (!gen_reserve(&g, (void **)&g.orig_fn_decls, &g.orig_fn_cap,
                       g.orig_fn_count + 1u, sizeof(anl_sexpr *),
                       _Alignof(anl_sexpr *))) {
        if (g.oom) chk->oom = true;
        chk->failed = true;
        return false;
      }
      g.orig_fn_decls[g.orig_fn_count++] = (anl_sexpr *)rewritten;
    }
  }
  if (!gen_generate_impl_fns(&g)) {
    if (g.oom) chk->oom = true;
    chk->failed = true;
    return false;
  }
  anl_core_module *concrete = (anl_core_module *)gen_alloc(
      &g, sizeof(anl_core_module), _Alignof(anl_core_module));
  if (concrete == NULL || !gen_finish_module(&g, concrete)) {
    if (g.oom) chk->oom = true;
    chk->failed = true;
    return false;
  }
  if (!gen_collect_instance_meta(&g, out_meta, out_meta_count)) {
    if (g.oom) chk->oom = true;
    chk->failed = true;
    return false;
  }
  *out_module = concrete;
  *out_insts = g.insts;
  *out_inst_count = g.inst_count;
  return true;
}

static anl_status check_program_impl(anl_arena *arena,
                                    const anl_core_module *module,
                                    const anl_ffi_env *ffi,
                                    anl_diag_list *diags,
                                    anl_checked_program **out) {
  if (out != NULL) {
    *out = NULL;
  }
  if (arena == NULL || module == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  anl_type_checker chk;
  memset(&chk, 0, sizeof(chk));
  chk.arena = arena;
  chk.module = module;
  chk.diags = diags;
  chk.ffi = ffi;

  if (!check_templates_structural(&chk)) {
    return chk.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  const anl_core_module *effective = module;
  anl_gen_instance **gen_insts = NULL;
  size_t gen_inst_count = 0;
  anl_checked_instance *gen_meta = NULL;
  size_t gen_meta_count = 0;
  if (!gen_monomorphize_module(&chk, module, &effective, &gen_insts,
                               &gen_inst_count, &gen_meta, &gen_meta_count)) {
    return chk.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  chk.module = effective;
  if (!build_named_types(&chk) ||
      !check_named_type_fields(&chk, gen_insts, gen_inst_count) ||
      !build_functions(&chk)) {
    return chk.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  check_original_module = module;
  const bool sections_ok =
      check_section_functions(&chk, effective->imports, true, gen_insts,
                              gen_inst_count) &&
      check_section_functions(&chk, effective->functions, false, gen_insts,
                              gen_inst_count);
  check_original_module = NULL;
  if (!sections_ok) {
    return chk.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }

  if (out != NULL) {
    anl_type_checker *saved = (anl_type_checker *)anl_arena_alloc(
        arena, sizeof(anl_type_checker), _Alignof(anl_type_checker));
    anl_checked_program *program = (anl_checked_program *)anl_arena_alloc(
        arena, sizeof(anl_checked_program), _Alignof(anl_checked_program));
    if (saved == NULL || program == NULL) {
      return ANL_ERR_OOM;
    }
    *saved = chk;
    for (anl_fn_ctx *fc = saved->checked_functions; fc != NULL;
         fc = fc->next_checked) {
      fc->checker = saved;
    }
    program->checker = saved;
    program->instances = gen_meta;
    program->instance_count = gen_meta_count;
    *out = program;
  }
  return ANL_OK;
}

anl_status anl_core_check_program(anl_arena *arena,
                                const anl_core_module *module,
                                anl_diag_list *diags,
                                anl_checked_program **out) {
  return check_program_impl(arena, module, NULL, diags, out);
}

anl_status anl_core_check_program_ffi(anl_arena *arena,
                                    const anl_core_module *module,
                                    const anl_ffi_env *ffi,
                                    anl_diag_list *diags,
                                    anl_checked_program **out) {
  return check_program_impl(arena, module, ffi, diags, out);
}

const anl_core_module *anl_checked_program_module(
    const anl_checked_program *program) {
  if (program == NULL || program->checker == NULL) {
    return NULL;
  }
  return program->checker->module;
}

const anl_checked_instance *anl_checked_program_instances(
    const anl_checked_program *program, size_t *out_count) {
  if (out_count != NULL) *out_count = 0u;
  if (program == NULL) return NULL;
  if (out_count != NULL) *out_count = program->instance_count;
  return program->instances;
}

anl_status anl_core_check_names_types(anl_arena *arena,
                                    const anl_core_module *module,
                                    anl_diag_list *diags) {
  return anl_core_check_program(arena, module, diags, NULL);
}

bool anl_sem_type_equal(const anl_sem_type *a, const anl_sem_type *b) {
  return type_equal(a, b);
}

bool anl_sem_type_is_copy(const anl_sem_type *type) {
  return type_is_copy(type);
}

bool anl_sem_type_is_integer(const anl_sem_type *type) {
  return type_is_integer(type);
}

bool anl_sem_type_requires_consumption(const anl_sem_type *type) {
  return type != NULL && !type_is_copy(type);
}

bool anl_sem_type_droppable(const anl_sem_type *type) {
  if (type == NULL) {
    return false;
  }
  switch (type->kind) {
    case ANL_SEM_UNIT:
    case ANL_SEM_BOOL:
    case ANL_SEM_INT:
    case ANL_SEM_FLOAT:
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_ARRAY:
    case ANL_SEM_RESULT:
    case ANL_SEM_FFI_AGG:
    case ANL_SEM_REF_MUT:
    case ANL_SEM_SLICE_MUT:
    case ANL_SEM_STRING:
    case ANL_SEM_VECTOR:
    case ANL_SEM_DYN:
      return true;
    case ANL_SEM_FN:
      return type->fn_method;
    case ANL_SEM_CLOSURE:
      return true;
    case ANL_SEM_NAMED:
      return type->named->kind != ANL_NAMED_OPAQUE;
    default:
      return false;
  }
}

bool anl_check_lookup_temp(anl_fn_ctx *fc, const anl_sexpr *expr,
                          anl_sem_type **out) {
  return lookup_temp(fc, expr, out);
}

bool anl_check_resolve_place(anl_fn_ctx *fc, const anl_sexpr *expr,
                            anl_sem_type **out) {
  return resolve_place(fc, expr, out);
}

bool anl_check_block_dominates(const anl_fn_ctx *fc, size_t def, size_t use) {
  return block_dominates(fc, def, use);
}

bool anl_check_region_known(const anl_fn_ctx *fc, const anl_sexpr *name) {
  return region_name_known(&fc->scope, name);
}

bool anl_check_resolve_fn_signature(anl_type_checker *chk,
                                    const anl_sexpr *name,
                                    anl_sem_type **out) {
  if (out != NULL) {
    *out = NULL;
  }
  if (chk == NULL || name == NULL) {
    return false;
  }
  anl_fn_entry *entry = find_function(chk, name);
  if (entry == NULL) {
    return false;
  }
  return function_signature_type(chk, entry, out);
}

bool anl_check_resolve_unscoped_type(anl_type_checker *chk,
                                    const anl_sexpr *expr,
                                    anl_sem_type **out) {
  return resolve_type(chk, expr, NULL, out);
}

bool anl_check_capture_env_type_full(anl_type_checker *chk,
                                     const anl_capture_kind *kinds,
                                     const anl_sexpr *const *regions,
                                     anl_sem_type *const *types, size_t count,
                                     anl_sem_type **out) {
  if (out != NULL) *out = NULL;
  if (chk == NULL || out == NULL || count == 0u) return false;
  anl_sem_capture *captures = (anl_sem_capture *)chk_alloc(
      chk, count, sizeof(anl_sem_capture), _Alignof(anl_sem_capture));
  if (captures == NULL) return false;
  memset(captures, 0, count * sizeof(anl_sem_capture));
  for (size_t i = 0; i < count; ++i) {
    const anl_capture_kind kind = kinds != NULL ? kinds[i] : ANL_CAPTURE_COPY;
    if (types[i] == NULL ||
        (kind != ANL_CAPTURE_COPY && kind != ANL_CAPTURE_MOVE &&
         kind != ANL_CAPTURE_BORROW && kind != ANL_CAPTURE_BORROW_MUT) ||
        ((kind == ANL_CAPTURE_BORROW || kind == ANL_CAPTURE_BORROW_MUT) &&
         (regions == NULL || regions[i] == NULL ||
          !is_ident_atom(regions[i])))) {
      chk_fail(chk, NULL, ANL_DIAG_TYPE_INVALID, "TYPE",
               "malformed capture environment");
      return false;
    }
    if (kind == ANL_CAPTURE_COPY && !type_is_copy(types[i])) {
      chk_fail(chk, NULL, ANL_DIAG_TYPE_INVALID, "TYPE",
               "closure capture requires a Copy type");
      return false;
    }
    if (kind == ANL_CAPTURE_BORROW_MUT && types[i]->kind == ANL_SEM_SHARED) {
      chk_fail(chk, NULL, ANL_DIAG_TYPE_INVALID, "TYPE",
               "cannot mutably borrow shared handle");
      return false;
    }
    captures[i].kind = kind;
    captures[i].type = types[i];
    if (kind == ANL_CAPTURE_BORROW || kind == ANL_CAPTURE_BORROW_MUT) {
      captures[i].region = regions[i];
    }
  }
  anl_sem_type *env = type_capture_env(chk, captures, count);
  if (env == NULL) return false;
  *out = env;
  return true;
}

bool anl_check_capture_env_type_kinds(anl_type_checker *chk,
                                      const anl_capture_kind *kinds,
                                      anl_sem_type *const *types, size_t count,
                                      anl_sem_type **out) {
  return anl_check_capture_env_type_full(chk, kinds, NULL, types, count, out);
}

bool anl_check_capture_env_type(anl_type_checker *chk,
                                anl_sem_type *const *types, size_t count,
                                anl_sem_type **out) {
  return anl_check_capture_env_type_kinds(chk, NULL, types, count, out);
}

bool anl_check_closure_make_type(anl_type_checker *chk,
                                 const anl_sem_type *env_type,
                                 const anl_sexpr *symbol,
                                 anl_sem_type **out) {
  if (out != NULL) *out = NULL;
  if (chk == NULL || env_type == NULL || out == NULL ||
      env_type->kind != ANL_SEM_CAPTURE_ENV || !is_atom(symbol)) {
    return false;
  }
  anl_fn_entry *entry = find_function(chk, symbol);
  if (entry == NULL) {
    return chk_fail_fmt(chk, symbol, ANL_DIAG_UNKNOWN_NAME, "NAME",
                        "unknown closure lift function %.*s",
                        (int)symbol->as.atom.len, symbol->as.atom.data);
  }
  const anl_sexpr *params = find_fn_field(entry->decl, "params");
  const anl_sexpr *ret_form = find_fn_field(entry->decl, "ret");
  const anl_sexpr *effects_form = find_fn_field(entry->decl, "effects");
  const bool lift_unsafe = anl_decl_is_unsafe(entry->decl);
  const bool rawptr_allowed = anl_safety_permits_rawptr(lift_unsafe);
  if (params == NULL || params->as.list.len < 2u ||
      ret_form == NULL || ret_form->as.list.len != 2u ||
      effects_form == NULL) {
    return chk_fail(chk, entry->decl, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed closure lift function signature");
  }
  const anl_sexpr *env_param = params->as.list.items[1];
  if (!is_list(env_param) || env_param->as.list.len != 2u) {
    return chk_fail(chk, env_param, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "malformed closure lift environment parameter");
  }
  anl_sem_type *lift_env = NULL;
  if (!resolve_type(chk, env_param->as.list.items[1], NULL, &lift_env)) {
    return false;
  }
  if (!type_equal(lift_env, env_type)) {
    return chk_fail(chk, env_param, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                    "closure lift environment type does not match");
  }
  unsigned effects = 0;
  if (!parse_effects_mask(chk, effects_form, &effects)) return false;
  anl_sem_type *ret_type = NULL;
  if (!resolve_type(chk, ret_form->as.list.items[1], NULL, &ret_type)) {
    return false;
  }
  if (!rawptr_allowed && sem_type_contains_rawptr(chk, ret_type)) {
    return chk_fail(chk, ret_form->as.list.items[1], ANL_DIAG_TYPE_INVALID,
                    "TYPE",
                    "raw pointer types are not allowed in closure types");
  }
  const size_t param_count = params->as.list.len - 2u;
  anl_sem_type **fn_params = NULL;
  if (param_count > 0u) {
    fn_params = (anl_sem_type **)chk_alloc(chk, param_count,
                                           sizeof(anl_sem_type *),
                                           _Alignof(anl_sem_type *));
    if (fn_params == NULL) return false;
  }
  for (size_t i = 0; i < param_count; ++i) {
    const anl_sexpr *p = params->as.list.items[i + 2u];
    if (!is_list(p) || p->as.list.len != 2u) {
      return chk_fail(chk, p, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "malformed closure lift parameter");
    }
    if (!resolve_type(chk, p->as.list.items[1], NULL, &fn_params[i])) {
      return false;
    }
    if (!rawptr_allowed && sem_type_contains_rawptr(chk, fn_params[i])) {
      return chk_fail(chk, p->as.list.items[1], ANL_DIAG_TYPE_INVALID, "TYPE",
                      "raw pointer types are not allowed in closure types");
    }
  }
  anl_sem_capture *captures = NULL;
  const anl_sexpr **regions = NULL;
  size_t region_count = 0u;
  if (env_type->capture_count > 0u) {
    captures = (anl_sem_capture *)chk_alloc(
        chk, env_type->capture_count, sizeof(anl_sem_capture),
        _Alignof(anl_sem_capture));
    if (captures == NULL) return false;
    memcpy(captures, env_type->captures,
           env_type->capture_count * sizeof(anl_sem_capture));
    if (!rawptr_allowed) {
      for (size_t i = 0; i < env_type->capture_count; ++i) {
        if (sem_type_contains_rawptr(chk, env_type->captures[i].type)) {
          return chk_fail(chk, symbol, ANL_DIAG_TYPE_INVALID, "TYPE",
                          "raw pointer types are not allowed in closure "
                          "types");
        }
      }
    }
    for (size_t i = 0; i < env_type->capture_count; ++i) {
      if ((env_type->captures[i].kind == ANL_CAPTURE_BORROW ||
           env_type->captures[i].kind == ANL_CAPTURE_BORROW_MUT) &&
          env_type->captures[i].region != NULL) {
        region_count += 1u;
      }
    }
    if (region_count > 0u) {
      regions = (const anl_sexpr **)chk_alloc(
          chk, region_count, sizeof(const anl_sexpr *),
          _Alignof(const anl_sexpr *));
      if (regions == NULL) return false;
      size_t ri = 0u;
      for (size_t i = 0; i < env_type->capture_count; ++i) {
        if ((env_type->captures[i].kind != ANL_CAPTURE_BORROW &&
             env_type->captures[i].kind != ANL_CAPTURE_BORROW_MUT) ||
            env_type->captures[i].region == NULL) {
          continue;
        }
        const anl_sexpr *r = env_type->captures[i].region;
        bool seen = false;
        for (size_t k = 0; k < ri; ++k) {
          if (atoms_equal(regions[k], r)) {
            seen = true;
            break;
          }
        }
        if (!seen) regions[ri++] = r;
      }
      region_count = ri;
    }
  }
  anl_sem_type *type = type_closure(chk, fn_params, param_count, ret_type,
                                    effects, captures,
                                    env_type->capture_count, regions,
                                    region_count, lift_unsafe);
  if (type == NULL) return false;
  *out = type;
  return true;
}
