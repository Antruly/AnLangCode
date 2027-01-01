#include "anlangc/validate.h"
#include "anlangc/buf.h"
#include "anlangc/checked.h"
#include "anlangc/layout.h"

#include "semantic.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef enum anl_place_state {
  ANL_PLACE_INHERIT = 0,
  ANL_PLACE_UNINIT,
  ANL_PLACE_INIT,
  ANL_PLACE_MOVED,
  ANL_PLACE_CONFLICT
} anl_place_state;

typedef enum anl_loan_status {
  ANL_LOAN_INACTIVE = 0,
  ANL_LOAN_ACTIVE,
  ANL_LOAN_MAYBE
} anl_loan_status;

typedef enum anl_temp_status {
  ANL_TEMP_ABSENT = 0,
  ANL_TEMP_LIVE,
  ANL_TEMP_CONSUMED,
  ANL_TEMP_MAYBE
} anl_temp_status;

typedef enum anl_region_status {
  ANL_REGION_NOT_OPEN = 0,
  ANL_REGION_OPEN,
  ANL_REGION_CLOSED,
  ANL_REGION_CONFLICT
} anl_region_status;

typedef struct anl_validator {
  anl_type_checker *checker;
  anl_diag_list *diags;
  const char *instance_context;
  bool failed;
  bool oom;
} anl_validator;

typedef struct anl_val_local {
  const anl_sexpr *name;
  anl_sem_type *type;
  bool is_param;
} anl_val_local;

typedef struct anl_loan_info {
  const anl_sexpr *id;
  bool is_mut;
  bool is_buffer;
  bool is_element;
  const anl_sexpr *region;
  const char *key;
  size_t key_len;
  const char *elem_key;
  size_t elem_key_len;
  size_t parent_loan;
} anl_loan_info;

typedef struct anl_region_info {
  const anl_sexpr *name;
} anl_region_info;

typedef enum anl_cmp_op {
  ANL_CMP_EQ = 0,
  ANL_CMP_NE,
  ANL_CMP_LT,
  ANL_CMP_LE,
  ANL_CMP_GT,
  ANL_CMP_GE
} anl_cmp_op;

typedef struct anl_cmp_info {
  anl_cmp_op op;
  size_t a;
  size_t b;
  size_t result_temp;
  anl_sem_type *type;
} anl_cmp_info;

typedef struct anl_cap_set {
  size_t count;
  size_t *loans;
} anl_cap_set;

typedef struct anl_temp_info {
  const anl_sexpr *name;
  anl_sem_type *type;
  size_t origin_loan;
  const anl_sexpr *token_region;
  bool has_const;
  int64_t const_sval;
  uint64_t const_uval;
  size_t cmp_index;
  bool frame_tainted;
  anl_cap_set *cap_loans;
} anl_temp_info;

typedef struct anl_place_info {
  const char *key;
  size_t len;
} anl_place_info;

typedef struct anl_place_node {
  const char *key;
  size_t len;
  struct anl_place_node *next;
} anl_place_node;

/* Provenance of i64 values that denote bytes handles (phase 12(f2b2) 4e-2).
 * FRESH: allocated by bytes.new/bytes.new_from_raw in this function.
 * ALIAS: derived from a buffer source; key_len == 0 is a wildcard alias
 * (source could not be attributed to a single buffer place). UNKNOWN covers
 * parameters, call results and control-flow merges that cannot be proven. */
typedef enum anl_prov_kind {
  ANL_PROV_UNKNOWN = 0,
  ANL_PROV_FRESH,
  ANL_PROV_ALIAS
} anl_prov_kind;

typedef struct anl_prov {
  uint8_t kind;
  const char *key;
  size_t key_len;
} anl_prov;

typedef struct anl_val_state {
  anl_place_state *places;
  uint8_t *loans;
  uint8_t *regions;
  uint8_t *temps;
  uint8_t *local_taint;
  anl_prov *temp_prov;
  anl_prov *local_prov;
  uint64_t *facts_true;
  uint64_t *facts_false;
  anl_cap_set **local_caps;
  anl_cap_set **temp_caps;
} anl_val_state;

typedef struct anl_fn_val {
  anl_validator *validator;
  anl_fn_ctx *fc;
  anl_val_local *locals;
  size_t local_count;
  anl_loan_info *loans;
  size_t loan_count;
  anl_region_info *regions;
  size_t region_count;
  anl_temp_info *temps;
  size_t temp_count;
  anl_cap_set **local_cap_loans;
  struct { const anl_sexpr *cap; size_t loan_index; } *cap_sites;
  size_t cap_site_count;
  size_t *local_origins;
  anl_cmp_info *cmps;
  size_t cmp_count;
  size_t fact_words;
  anl_place_info *places;
  size_t place_count;
  size_t *root_places;
  size_t live_words;
  uint64_t *live_in;
  uint64_t *live_out;
  uint64_t *block_use;
  uint64_t *block_def;
  anl_val_state **in_states;
} anl_fn_val;

static bool val_fail(anl_validator *val, const anl_sexpr *at,
                     anl_diag_code code, const char *rule,
                     const char *message) {
  if (!val->failed && val->diags != NULL) {
    const char *msg = message;
    if (val->instance_context != NULL && message != NULL &&
        strncmp(message, "in instance ", 12u) != 0) {
      size_t plen = strlen(val->instance_context);
      size_t mlen = strlen(message);
      char *copy = (char *)anl_arena_alloc(val->checker->arena,
                                           plen + 2u + mlen + 1u, 1);
      if (copy == NULL) {
        val->oom = true;
        val->failed = true;
        return false;
      }
      memcpy(copy, val->instance_context, plen);
      copy[plen] = ':';
      copy[plen + 1u] = ' ';
      memcpy(copy + plen + 2u, message, mlen);
      copy[plen + 2u + mlen] = '\0';
      msg = copy;
    }
    anl_diag diag = {.code = code,
                    .rule = rule,
                    .node = (size_t)-1,
                    .span = at->span,
                    .message = msg};
    if (!anl_diag_list_push(val->diags, diag)) {
      val->oom = true;
    }
  }
  val->failed = true;
  return false;
}

static void val_oom(anl_validator *val) {
  val->failed = true;
  val->oom = true;
}

static void *val_alloc(anl_validator *val, size_t count, size_t size,
                       size_t alignment) {
  size_t bytes = 0;
  if (!anl_size_mul(count, size, &bytes)) {
    val_oom(val);
    return NULL;
  }
  if (bytes == 0) {
    bytes = 1;
  }
  void *memory = anl_arena_alloc(val->checker->arena, bytes, alignment);
  if (memory == NULL) {
    val_oom(val);
  }
  return memory;
}

static bool is_list(const anl_sexpr *expr) {
  return expr != NULL && expr->kind == ANL_SEXPR_LIST;
}

static bool is_atom(const anl_sexpr *expr) {
  return expr != NULL && expr->kind == ANL_SEXPR_ATOM;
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

static bool is_temp_atom(const anl_sexpr *expr) {
  if (!is_atom(expr) || expr->as.atom.len < 2 ||
      expr->as.atom.data[0] != '%') {
    return false;
  }
  for (size_t i = 1; i < expr->as.atom.len; ++i) {
    char c = expr->as.atom.data[i];
    if (c < '0' || c > '9') {
      return false;
    }
  }
  return true;
}

static bool parse_nonneg_decimal_atom(const anl_sexpr *expr, size_t *out) {
  if (!is_atom(expr) || expr->as.atom.len == 0) return false;
  size_t value = 0;
  for (size_t i = 0; i < expr->as.atom.len; ++i) {
    char c = expr->as.atom.data[i];
    if (c < '0' || c > '9') return false;
    if (value > ((size_t)-1 - (size_t)(c - '0')) / 10u) return false;
    value = value * 10u + (size_t)(c - '0');
  }
  *out = value;
  return true;
}

static bool closure_has_move_captures(const anl_sem_type *type) {
  if (type == NULL || type->kind != ANL_SEM_CLOSURE) return false;
  for (size_t i = 0; i < type->capture_count; ++i) {
    if (type->captures[i].kind == ANL_CAPTURE_MOVE ||
        type->captures[i].kind == ANL_CAPTURE_BORROW_MUT) {
      return true;
    }
  }
  return false;
}

static bool type_contains_borrow_mut_closure(anl_type_checker *chk,
                                             const anl_sem_type *type,
                                             int depth) {
  if (type == NULL || depth > 16) return false;
  switch (type->kind) {
    case ANL_SEM_CLOSURE:
    case ANL_SEM_CAPTURE_ENV:
      for (size_t i = 0; i < type->capture_count; ++i) {
        if (type->captures[i].kind == ANL_CAPTURE_BORROW_MUT) return true;
        if (type_contains_borrow_mut_closure(chk, type->captures[i].type,
                                             depth + 1)) {
          return true;
        }
      }
      return false;
    case ANL_SEM_ARRAY:
      return type_contains_borrow_mut_closure(chk, type->element, depth + 1);
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_RESULT:
    case ANL_SEM_REF:
    case ANL_SEM_REF_MUT:
    case ANL_SEM_SLICE:
    case ANL_SEM_SLICE_MUT:
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      return type_contains_borrow_mut_closure(chk, type->inner, depth + 1);
    case ANL_SEM_NAMED: {
      const anl_named_type *named = type->named;
      if (chk == NULL || named == NULL || named->kind == ANL_NAMED_OPAQUE ||
          !is_list(named->decl)) {
        return false;
      }
      const anl_sexpr *decl = named->decl;
      if (named->kind == ANL_NAMED_STRUCT) {
        for (size_t i = 3; i < decl->as.list.len; ++i) {
          const anl_sexpr *field = decl->as.list.items[i];
          if (!is_form(field, "field") || field->as.list.len != 3) continue;
          anl_sem_type *ft = NULL;
          if (anl_check_resolve_unscoped_type(chk, field->as.list.items[2],
                                              &ft) &&
              type_contains_borrow_mut_closure(chk, ft, depth + 1)) {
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
            if (anl_check_resolve_unscoped_type(chk, field->as.list.items[2],
                                                &ft) &&
                type_contains_borrow_mut_closure(chk, ft, depth + 1)) {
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

static bool type_contains_loan_closure(anl_type_checker *chk,
                                       const anl_sem_type *type, int depth) {
  if (type == NULL || depth > 16) return false;
  switch (type->kind) {
    case ANL_SEM_CLOSURE:
    case ANL_SEM_CAPTURE_ENV:
      for (size_t i = 0; i < type->capture_count; ++i) {
        if (type->captures[i].kind == ANL_CAPTURE_BORROW ||
            type->captures[i].kind == ANL_CAPTURE_BORROW_MUT) {
          return true;
        }
        if (type_contains_loan_closure(chk, type->captures[i].type,
                                       depth + 1)) {
          return true;
        }
      }
      return false;
    case ANL_SEM_ARRAY:
      return type_contains_loan_closure(chk, type->element, depth + 1);
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_RESULT:
    case ANL_SEM_REF:
    case ANL_SEM_REF_MUT:
    case ANL_SEM_SLICE:
    case ANL_SEM_SLICE_MUT:
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      return type_contains_loan_closure(chk, type->inner, depth + 1);
    case ANL_SEM_NAMED: {
      const anl_named_type *named = type->named;
      if (chk == NULL || named == NULL || named->kind == ANL_NAMED_OPAQUE ||
          !is_list(named->decl)) {
        return false;
      }
      const anl_sexpr *decl = named->decl;
      if (named->kind == ANL_NAMED_STRUCT) {
        for (size_t i = 3; i < decl->as.list.len; ++i) {
          const anl_sexpr *field = decl->as.list.items[i];
          if (!is_form(field, "field") || field->as.list.len != 3) continue;
          anl_sem_type *ft = NULL;
          if (anl_check_resolve_unscoped_type(chk, field->as.list.items[2],
                                              &ft) &&
              type_contains_loan_closure(chk, ft, depth + 1)) {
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
            if (anl_check_resolve_unscoped_type(chk, field->as.list.items[2],
                                                &ft) &&
                type_contains_loan_closure(chk, ft, depth + 1)) {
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

static size_t type_loan_closure_count(anl_type_checker *chk,
                                      const anl_sem_type *type, int depth) {
  if (type == NULL || depth > 16) return 0;
  switch (type->kind) {
    case ANL_SEM_CLOSURE:
      return type_contains_loan_closure(chk, type, 0) ? 1u : 0u;
    case ANL_SEM_ARRAY: {
      const size_t n = type->length;
      const size_t per = type_loan_closure_count(chk, type->element,
                                                 depth + 1);
      if (n == 0u || per == 0u) return 0u;
      if (per > 10000u / n) return 10001u;
      return per * n;
    }
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_RESULT:
      return type_loan_closure_count(chk, type->inner, depth + 1);
    case ANL_SEM_NAMED: {
      const anl_named_type *named = type->named;
      if (chk == NULL || named == NULL || named->kind == ANL_NAMED_OPAQUE ||
          !is_list(named->decl)) {
        return 0u;
      }
      const anl_sexpr *decl = named->decl;
      if (named->kind == ANL_NAMED_STRUCT) {
        size_t total = 0u;
        for (size_t i = 3; i < decl->as.list.len; ++i) {
          const anl_sexpr *field = decl->as.list.items[i];
          if (!is_form(field, "field") || field->as.list.len != 3) continue;
          anl_sem_type *ft = NULL;
          if (anl_check_resolve_unscoped_type(chk, field->as.list.items[2],
                                              &ft)) {
            total += type_loan_closure_count(chk, ft, depth + 1);
          }
        }
        return total;
      }
      size_t best = 0u;
      for (size_t i = 3; i < decl->as.list.len; ++i) {
        const anl_sexpr *variant = decl->as.list.items[i];
        if (!is_form(variant, "variant")) continue;
        size_t vcount = 0u;
        for (size_t j = 2; j < variant->as.list.len; ++j) {
          const anl_sexpr *field = variant->as.list.items[j];
          if (!is_form(field, "field") || field->as.list.len != 3) continue;
          anl_sem_type *ft = NULL;
          if (anl_check_resolve_unscoped_type(chk, field->as.list.items[2],
                                              &ft)) {
            vcount += type_loan_closure_count(chk, ft, depth + 1);
          }
        }
        if (vcount > best) best = vcount;
      }
      return best;
    }
    default:
      return 0u;
  }
}

static const anl_sem_type *fn_ctx_operand_type(const anl_fn_ctx *fc,
                                              const anl_sexpr *name);

static bool validator_reject_borrow_mut_container(anl_fn_val *fnv,
                                                  const anl_sexpr *operand,
                                                  const char *message,
                                                  bool report) {
  const anl_sem_type *type = fn_ctx_operand_type(fnv->fc, operand);
  if (!type_contains_borrow_mut_closure(fnv->validator->checker, type, 0)) {
    return true;
  }
  if (type->kind == ANL_SEM_CLOSURE) return true;
  if (type->kind == ANL_SEM_ARRAY ||
      (type->kind == ANL_SEM_NAMED && type->named != NULL &&
       type->named->kind != ANL_NAMED_OPAQUE)) {
    return true;
  }
  if (report) {
    val_fail(fnv->validator, operand, ANL_DIAG_UNSUPPORTED, "TYPE",
             message);
  }
  return false;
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

static size_t find_loan_index(const anl_fn_val *fnv, const anl_sexpr *id) {
  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (atoms_equal(fnv->loans[i].id, id)) {
      return i;
    }
  }
  return (size_t)-1;
}

static size_t find_region_index(const anl_fn_val *fnv, const anl_sexpr *name) {
  for (size_t i = 0; i < fnv->region_count; ++i) {
    if (atoms_equal(fnv->regions[i].name, name)) {
      return i;
    }
  }
  return (size_t)-1;
}

static size_t find_temp_info(const anl_fn_val *fnv, const anl_sexpr *name) {
  for (size_t i = 0; i < fnv->temp_count; ++i) {
    if (atoms_equal(fnv->temps[i].name, name)) {
      return i;
    }
  }
  return (size_t)-1;
}

static bool instruction_is_unsafe(const anl_fn_ctx *fc,
                                  const anl_sexpr *form) {
  if (fc != NULL && fc->is_unsafe_fn) {
    return true;
  }
  if (is_form(form, "unsafe")) {
    return true;
  }
  if (is_form(form, "let") && form->as.list.len == 3 &&
      is_list(form->as.list.items[2]) &&
      is_form(form->as.list.items[2], "unsafe")) {
    return true;
  }
  return false;
}

static bool decl_is_unsafe_fn(const anl_sexpr *fn) {
  return anl_decl_is_unsafe(fn);
}

static anl_fn_entry *find_function_entry(anl_type_checker *chk,
                                        const anl_sexpr *name) {
  for (anl_fn_entry *entry = chk->functions; entry != NULL;
       entry = entry->next) {
    if (atoms_equal(entry->name, name)) {
      return entry;
    }
  }
  return NULL;
}

static bool type_is_raw_pointer(const anl_sem_type *type) {
  return type != NULL &&
         (type->kind == ANL_SEM_PTR || type->kind == ANL_SEM_PTR_MUT);
}

static bool val_type_contains_rawptr_rec(anl_validator *val,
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
      return val_type_contains_rawptr_rec(val, type->inner, visited,
                                          depth + 1);
    case ANL_SEM_ARRAY:
      return val_type_contains_rawptr_rec(val, type->element, visited,
                                          depth + 1);
    case ANL_SEM_CLOSURE:
      if (type->fn_unsafe) {
        return false;
      }
      /* fallthrough */
    case ANL_SEM_CAPTURE_ENV:
      for (size_t i = 0; i < type->capture_count; ++i) {
        if (val_type_contains_rawptr_rec(val, type->captures[i].type,
                                         visited, depth + 1)) {
          return true;
        }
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
          if (!anl_check_resolve_unscoped_type(val->checker,
                                               field->as.list.items[2], &ft)) {
            continue;
          }
          if (val_type_contains_rawptr_rec(val, ft, next_visited,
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
            if (!anl_check_resolve_unscoped_type(val->checker,
                                                 field->as.list.items[2], &ft)) {
              continue;
            }
            if (val_type_contains_rawptr_rec(val, ft, next_visited,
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

static bool val_type_contains_rawptr(anl_validator *val,
                                     const anl_sem_type *type) {
  const anl_named_type *visited[16] = {NULL};
  return val_type_contains_rawptr_rec(val, type, visited, 0);
}

static bool val_closure_type_rawptr_violation(anl_validator *val,
                                              const anl_sem_type *type,
                                              size_t depth) {
  if (type == NULL || depth > 16u) return false;
  if (type->kind == ANL_SEM_CLOSURE) {
    if (!anl_safety_permits_rawptr(type->fn_unsafe)) {
      for (size_t i = 0; i < type->fn_param_count; ++i) {
        if (val_type_contains_rawptr(val, type->fn_params[i])) return true;
      }
      if (val_type_contains_rawptr(val, type->fn_ret)) return true;
      for (size_t i = 0; i < type->capture_count; ++i) {
        if (val_type_contains_rawptr(val, type->captures[i].type)) return true;
      }
    }
    for (size_t i = 0; i < type->fn_param_count; ++i) {
      if (val_closure_type_rawptr_violation(val, type->fn_params[i],
                                            depth + 1u)) {
        return true;
      }
    }
    if (val_closure_type_rawptr_violation(val, type->fn_ret, depth + 1u)) {
      return true;
    }
    for (size_t i = 0; i < type->capture_count; ++i) {
      if (val_closure_type_rawptr_violation(val, type->captures[i].type,
                                            depth + 1u)) {
        return true;
      }
    }
    return false;
  }
  switch (type->kind) {
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_RESULT:
    case ANL_SEM_REF:
    case ANL_SEM_REF_MUT:
    case ANL_SEM_SLICE:
    case ANL_SEM_SLICE_MUT:
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      return val_closure_type_rawptr_violation(val, type->inner, depth + 1u);
    case ANL_SEM_ARRAY:
      return val_closure_type_rawptr_violation(val, type->element,
                                               depth + 1u);
    default:
      return false;
  }
}

static bool val_type_is_pointer_aggregate(anl_validator *val,
                                          const anl_sem_type *type) {
  if (type == NULL) {
    return false;
  }
  const bool aggregate =
      type->kind == ANL_SEM_ARRAY ||
      (type->kind == ANL_SEM_NAMED && type->named != NULL &&
       type->named->kind == ANL_NAMED_STRUCT);
  if (!aggregate) {
    return false;
  }
  return val_type_contains_rawptr(val, type);
}

static bool place_is_projection(const anl_sexpr *place) {
  if (!is_list(place) || place->as.list.len == 0 ||
      !is_atom(place->as.list.items[0])) {
    return false;
  }
  const anl_sexpr *head = place->as.list.items[0];
  return atom_is(head, "field") || atom_is(head, "index") ||
         atom_is(head, "variant") || atom_is(head, "result.ok-place");
}

static bool place_contains_deref(const anl_sexpr *place) {
  if (!is_list(place) || place->as.list.len == 0 ||
      !is_atom(place->as.list.items[0])) {
    return false;
  }
  const anl_sexpr *head = place->as.list.items[0];
  if (atom_is(head, "deref")) {
    return true;
  }
  if ((atom_is(head, "field") || atom_is(head, "index") ||
       atom_is(head, "variant") || atom_is(head, "result.ok-place")) &&
      place->as.list.len >= 2) {
    return place_contains_deref(place->as.list.items[1]);
  }
  return false;
}

/* A direct `(deref OPERAND)` place whose operand is a reference atom. */
static bool deref_place_operand(const anl_sexpr *place,
                                const anl_sexpr **out_operand) {
  if (out_operand != NULL) *out_operand = NULL;
  if (!is_list(place) || place->as.list.len != 2 ||
      !is_atom(place->as.list.items[0]) ||
      !atom_is(place->as.list.items[0], "deref")) {
    return false;
  }
  if (!is_atom(place->as.list.items[1])) {
    return false;
  }
  if (out_operand != NULL) *out_operand = place->as.list.items[1];
  return true;
}

static bool place_key_is_synthetic_move(const char *key, size_t len) {
  static const char loan_prefix[] = "@loanmove:";
  static const char op_prefix[] = "@derefop:";
  static const char elem_prefix[] = "@elem:";
  if (key == NULL) return false;
  if (len >= sizeof(loan_prefix) - 1u &&
      memcmp(key, loan_prefix, sizeof(loan_prefix) - 1u) == 0) {
    return true;
  }
  if (len >= sizeof(op_prefix) - 1u &&
      memcmp(key, op_prefix, sizeof(op_prefix) - 1u) == 0) {
    return true;
  }
  return len >= sizeof(elem_prefix) - 1u &&
         memcmp(key, elem_prefix, sizeof(elem_prefix) - 1u) == 0;
}

static bool place_access_requires_unsafe(anl_fn_val *fnv,
                                         const anl_sexpr *place) {
  if (!place_is_projection(place) || place->as.list.len < 2) {
    return false;
  }
  anl_sem_type *base_type = NULL;
  if (!anl_check_resolve_place(fnv->fc, place->as.list.items[1],
                               &base_type)) {
    return false;
  }
  return val_type_contains_rawptr(fnv->validator, base_type);
}

static bool make_type_requires_unsafe(anl_fn_val *fnv, const anl_sexpr *ty) {
  anl_sem_type *type = NULL;
  if (!anl_check_resolve_unscoped_type(fnv->validator->checker, ty, &type)) {
    return false;
  }
  return val_type_is_pointer_aggregate(fnv->validator, type) ||
         (type != NULL && type->kind == ANL_SEM_ARRAY &&
          val_type_contains_rawptr(fnv->validator, type));
}

static const char *ptr_op_name(const anl_sexpr *head) {
  static const char *const names[] = {
      "ptr.addr", "ptr.load", "ptr.store", "ptr.offset", "ptr.to_u64",
      "ptr.from_u64", "ptr.null", "ptr.is_null", "ptr.eq",
      "bytes.new_from_raw", "bytes.append_raw", "bytes.copy_to_raw"};
  static const char *const messages[] = {
      "raw pointer operation requires unsafe context: ptr.addr",
      "raw pointer operation requires unsafe context: ptr.load",
      "raw pointer operation requires unsafe context: ptr.store",
      "raw pointer operation requires unsafe context: ptr.offset",
      "raw pointer operation requires unsafe context: ptr.to_u64",
      "raw pointer operation requires unsafe context: ptr.from_u64",
      "raw pointer operation requires unsafe context: ptr.null",
      "raw pointer operation requires unsafe context: ptr.is_null",
      "raw pointer operation requires unsafe context: ptr.eq",
      "raw pointer operation requires unsafe context: bytes.new_from_raw",
      "raw pointer operation requires unsafe context: bytes.append_raw",
      "raw pointer operation requires unsafe context: bytes.copy_to_raw"};
  for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); ++i) {
    if (atom_is(head, names[i])) {
      return messages[i];
    }
  }
  return NULL;
}

static bool temp_is_frame_tainted(const anl_fn_val *fnv,
                                  const anl_sexpr *atom) {
  if (!is_atom(atom) || !is_temp_atom(atom)) {
    return false;
  }
  const size_t idx = find_temp_info(fnv, atom);
  return idx != (size_t)-1 && fnv->temps[idx].frame_tainted;
}

static const anl_sem_type *temp_type_for_taint(const anl_fn_val *fnv,
                                               const anl_sexpr *atom) {
  if (!is_atom(atom) || !is_temp_atom(atom)) {
    return NULL;
  }
  const size_t idx = find_temp_info(fnv, atom);
  return idx == (size_t)-1 ? NULL : fnv->temps[idx].type;
}

static void set_result_temp_taint(anl_fn_val *fnv, const anl_sexpr *form,
                                  bool tainted) {
  if (!is_form(form, "let") || form->as.list.len != 3 ||
      !is_temp_atom(form->as.list.items[1])) {
    return;
  }
  const size_t idx = find_temp_info(fnv, form->as.list.items[1]);
  if (idx != (size_t)-1) {
    fnv->temps[idx].frame_tainted = tainted;
  }
}

static size_t place_key_index(anl_fn_val *fnv, const anl_sexpr *expr);

static size_t local_index_for_place(anl_fn_val *fnv,
                                    const anl_sexpr *place) {
  if (!is_atom(place)) {
    if (place_is_projection(place) && place->as.list.len >= 2) {
      return local_index_for_place(fnv, place->as.list.items[1]);
    }
    return (size_t)-1;
  }
  const size_t idx = place_key_index(fnv, place);
  if (idx == (size_t)-1 || fnv->root_places == NULL) {
    return (size_t)-1;
  }
  for (size_t i = 0; i < fnv->local_count; ++i) {
    if (fnv->root_places[i] == idx) {
      return i;
    }
  }
  return (size_t)-1;
}

static anl_place_state place_effective(const anl_fn_val *fnv,
                                      const anl_val_state *state, size_t index);
static bool place_fully_initialized(const anl_fn_val *fnv,
                                    const anl_val_state *state, size_t index);

static bool type_is_owned_temp(const anl_sem_type *type) {
  if (type == NULL) {
    return false;
  }
  switch (type->kind) {
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_ARRAY:
    case ANL_SEM_RESULT:
    case ANL_SEM_LIBRARY:
    case ANL_SEM_FFI_AGG:
    case ANL_SEM_DYN:
      return true;
    case ANL_SEM_NAMED:
      return type->named->kind != ANL_NAMED_OPAQUE;
    case ANL_SEM_FN:
      return type->fn_linear;
    case ANL_SEM_CLOSURE:
    case ANL_SEM_CAPTURE_ENV:
      return true;
    default:
      return false;
  }
}

static bool consume_temp_operand(anl_fn_val *fnv, anl_val_state *state,
                                 const anl_sexpr *atom, bool report);

static bool consume_linear_string_operand(anl_fn_val *fnv,
                                          anl_val_state *state,
                                          const anl_sexpr *atom, bool report) {
  if (!is_atom(atom) || !is_temp_atom(atom)) return true;
  const size_t index = find_temp_info(fnv, atom);
  if (index == (size_t)-1 || fnv->temps[index].type == NULL ||
      fnv->temps[index].type->kind != ANL_SEM_STRING)
    return consume_temp_operand(fnv, state, atom, report);
  const uint8_t status = state->temps[index];
  if (status == (uint8_t)ANL_TEMP_LIVE || status == (uint8_t)ANL_TEMP_ABSENT) {
    state->temps[index] = (uint8_t)ANL_TEMP_CONSUMED;
    return true;
  }
  if (report) {
    if (status == (uint8_t)ANL_TEMP_CONSUMED) {
      val_fail(fnv->validator, atom, ANL_DIAG_E_INIT_READ, "V2",
               "temporary is already consumed");
    } else if (status == (uint8_t)ANL_TEMP_MAYBE) {
      val_fail(fnv->validator, atom, ANL_DIAG_E_INIT_READ, "V2",
               "temporary is consumed on only some paths");
    } else {
      val_fail(fnv->validator, atom, ANL_DIAG_E_INIT_READ, "V2",
               "temporary is not available");
    }
  }
  return false;
}

static bool consume_temp_operand(anl_fn_val *fnv, anl_val_state *state,
                                 const anl_sexpr *atom, bool report) {
  if (!is_atom(atom) || !is_temp_atom(atom)) {
    return true;
  }
  const size_t index = find_temp_info(fnv, atom);
  if (index == (size_t)-1 ||
      !type_is_owned_temp(fnv->temps[index].type)) {
    return true;
  }
  const uint8_t status = state->temps[index];
  if (status == (uint8_t)ANL_TEMP_LIVE) {
    state->temps[index] = (uint8_t)ANL_TEMP_CONSUMED;
    return true;
  }
  if (report) {
    if (status == (uint8_t)ANL_TEMP_CONSUMED) {
      val_fail(fnv->validator, atom, ANL_DIAG_E_INIT_READ, "V2",
               "temporary is already consumed");
    } else if (status == (uint8_t)ANL_TEMP_MAYBE) {
      val_fail(fnv->validator, atom, ANL_DIAG_E_INIT_READ, "V2",
               "temporary is consumed on only some paths");
    } else {
      val_fail(fnv->validator, atom, ANL_DIAG_E_INIT_READ, "V2",
               "temporary is not available");
    }
  }
  return false;
}

static bool require_place_initialized(anl_fn_val *fnv, const anl_sexpr *place,
                                      const anl_val_state *state, size_t index) {
  if (place_fully_initialized(fnv, state, index)) {
    return true;
  }
  const anl_place_state effective = place_effective(fnv, state, index);
  if (effective == ANL_PLACE_INIT) {
    return val_fail(fnv->validator, place, ANL_DIAG_E_PARTIAL_MOVE, "V1",
                    "place is only partially initialized");
  }
  if (effective == ANL_PLACE_CONFLICT) {
    return val_fail(fnv->validator, place, ANL_DIAG_E_PARTIAL_MOVE, "V1",
                    "place is initialized on only some paths");
  }
  const char *message = effective == ANL_PLACE_MOVED
                            ? "use of moved local"
                            : "read of uninitialized local";
  return val_fail(fnv->validator, place, ANL_DIAG_E_INIT_READ, "V1", message);
}

static bool drop_type_ok(anl_fn_val *fnv, const anl_sexpr *at,
                         const anl_sem_type *type) {
  if (!anl_sem_type_droppable(type)) {
    return val_fail(fnv->validator, at, ANL_DIAG_E_LINEAR_DROP, "V4",
                    "value cannot be dropped");
  }
  return true;
}

/* Place keys and loan conflict helpers. */

static bool key_append_atom(anl_fn_val *fnv, anl_buf *buf,
                            const anl_sexpr *atom) {
  if (!is_atom(atom)) {
    return false;
  }
  if (!anl_buf_append(buf, atom->as.atom.data, atom->as.atom.len)) {
    val_oom(fnv->validator);
    return false;
  }
  return true;
}

static bool build_place_key(anl_fn_val *fnv, const anl_sexpr *expr,
                            anl_buf *buf) {
  if (is_atom(expr)) {
    if (expr->as.atom.len < 2 || expr->as.atom.data[0] != '$') {
      return false;
    }
    return key_append_atom(fnv, buf, expr);
  }
  if (!is_list(expr) || expr->as.list.len == 0 ||
      !is_atom(expr->as.list.items[0])) {
    return false;
  }
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  if (atom_is(items[0], "field") && len == 3) {
    if (!build_place_key(fnv, items[1], buf)) {
      return false;
    }
    return anl_buf_append_byte(buf, (unsigned char)'.') &&
           key_append_atom(fnv, buf, items[2]);
  }
  if (atom_is(items[0], "index") && len == 3) {
    if (!build_place_key(fnv, items[1], buf)) {
      return false;
    }
    return anl_buf_append_byte(buf, (unsigned char)'[') &&
           key_append_atom(fnv, buf, items[2]) &&
           anl_buf_append_byte(buf, (unsigned char)']');
  }
  if (atom_is(items[0], "variant") && len == 4) {
    if (!build_place_key(fnv, items[1], buf)) {
      return false;
    }
    return anl_buf_append_byte(buf, (unsigned char)'?') &&
           key_append_atom(fnv, buf, items[2]) &&
           anl_buf_append_byte(buf, (unsigned char)'.') &&
           key_append_atom(fnv, buf, items[3]);
  }
  if (atom_is(items[0], "result.ok-place") && len == 2) {
    if (!build_place_key(fnv, items[1], buf)) {
      return false;
    }
    return anl_buf_append(buf, "?result-ok", 10);
  }
  if (atom_is(items[0], "deref") && len == 2) {
    const anl_sexpr *operand = items[1];
    if (!is_atom(operand)) {
      return false;
    }
    if (is_temp_atom(operand)) {
      return anl_buf_append(buf, "@handle:", 8) &&
             key_append_atom(fnv, buf, operand);
    }
    if (operand->as.atom.len >= 1 && operand->as.atom.data[0] == '$') {
      return build_place_key(fnv, operand, buf);
    }
    return false;
  }
  return false;
}

static bool place_key_copy(anl_fn_val *fnv, const anl_sexpr *expr,
                           const char **out, size_t *out_len) {
  anl_buf buf;
  anl_buf_init(&buf);
  bool ok = build_place_key(fnv, expr, &buf);
  if (!ok) {
    anl_buf_free(&buf);
    return false;
  }
  const size_t len = buf.len;
  char *copy = (char *)anl_arena_alloc(fnv->validator->checker->arena,
                                      len == 0 ? 1 : len, 1);
  if (copy == NULL) {
    anl_buf_free(&buf);
    val_oom(fnv->validator);
    return false;
  }
  if (len > 0) {
    memcpy(copy, buf.data, len);
  }
  anl_buf_free(&buf);
  *out = copy;
  *out_len = len;
  return true;
}

static bool key_copy_text(anl_fn_val *fnv, const char *prefix,
                          const anl_sexpr *atom, const char **out,
                          size_t *out_len) {
  anl_buf buf;
  anl_buf_init(&buf);
  const size_t prefix_len = strlen(prefix);
  bool ok = anl_buf_append(&buf, prefix, prefix_len) &&
            key_append_atom(fnv, &buf, atom);
  if (!ok) {
    anl_buf_free(&buf);
    val_oom(fnv->validator);
    return false;
  }
  char *copy = (char *)anl_arena_alloc(fnv->validator->checker->arena,
                                      buf.len == 0 ? 1 : buf.len, 1);
  if (copy == NULL) {
    anl_buf_free(&buf);
    val_oom(fnv->validator);
    return false;
  }
  memcpy(copy, buf.data, buf.len);
  *out_len = buf.len;
  anl_buf_free(&buf);
  *out = copy;
  return true;
}

static bool keys_overlap(const char *a, size_t a_len, const char *b,
                         size_t b_len) {
  const size_t shorter = a_len < b_len ? a_len : b_len;
  if (memcmp(a, b, shorter) != 0) {
    return false;
  }
  if (a_len == b_len) {
    return true;
  }
  const char next = a_len < b_len ? b[a_len] : a[b_len];
  return next == '.' || next == '[' || next == '?';
}

static bool key_is_prefix(const char *prefix, size_t prefix_len,
                          const char *key, size_t key_len) {
  if (prefix_len > key_len || memcmp(prefix, key, prefix_len) != 0) {
    return false;
  }
  if (prefix_len == key_len) {
    return true;
  }
  return key[prefix_len] == '.' || key[prefix_len] == '[' ||
         key[prefix_len] == '?';
}

static size_t find_place_index(const anl_fn_val *fnv, const char *key,
                               size_t len) {
  for (size_t i = 0; i < fnv->place_count; ++i) {
    if (fnv->places[i].len == len &&
        memcmp(fnv->places[i].key, key, len) == 0) {
      return i;
    }
  }
  return (size_t)-1;
}

static size_t place_key_index(anl_fn_val *fnv, const anl_sexpr *expr) {
  if (place_contains_deref(expr)) {
    return (size_t)-1;
  }
  anl_buf buf;
  anl_buf_init(&buf);
  if (!build_place_key(fnv, expr, &buf)) {
    anl_buf_free(&buf);
    return (size_t)-1;
  }
  const size_t index = find_place_index(
      fnv, (const char *)buf.data, buf.len);
  anl_buf_free(&buf);
  return index;
}

static anl_place_state place_effective(const anl_fn_val *fnv,
                                      const anl_val_state *state,
                                      size_t index) {
  size_t best_len = 0;
  bool found = false;
  uint8_t best = (uint8_t)ANL_PLACE_UNINIT;
  for (size_t j = 0; j < fnv->place_count; ++j) {
    if (state->places[j] == (uint8_t)ANL_PLACE_INHERIT) {
      continue;
    }
    if (!key_is_prefix(fnv->places[j].key, fnv->places[j].len,
                       fnv->places[index].key, fnv->places[index].len)) {
      continue;
    }
    if (!found || fnv->places[j].len > best_len) {
      found = true;
      best = (uint8_t)state->places[j];
      best_len = fnv->places[j].len;
    }
  }
  return (anl_place_state)best;
}

static bool place_fully_initialized(const anl_fn_val *fnv,
                                    const anl_val_state *state,
                                    size_t index) {
  if (place_effective(fnv, state, index) != ANL_PLACE_INIT) {
    return false;
  }
  for (size_t j = 0; j < fnv->place_count; ++j) {
    if (j == index || !key_is_prefix(fnv->places[index].key,
                                     fnv->places[index].len,
                                     fnv->places[j].key,
                                     fnv->places[j].len)) {
      continue;
    }
    if (place_effective(fnv, state, j) != ANL_PLACE_INIT) {
      return false;
    }
  }
  return true;
}

static bool place_can_store(const anl_fn_val *fnv, const anl_val_state *state,
                            size_t index) {
  const anl_place_state current = place_effective(fnv, state, index);
  if (current == ANL_PLACE_INIT || current == ANL_PLACE_CONFLICT) {
    return false;
  }
  for (size_t j = 0; j < fnv->place_count; ++j) {
    if (j == index || !key_is_prefix(fnv->places[index].key,
                                     fnv->places[index].len,
                                     fnv->places[j].key,
                                     fnv->places[j].len)) {
      continue;
    }
    const anl_place_state descendant = place_effective(fnv, state, j);
    if (descendant == ANL_PLACE_INIT || descendant == ANL_PLACE_CONFLICT) {
      return false;
    }
  }
  return true;
}

static void place_set_subtree(anl_fn_val *fnv, anl_val_state *state,
                              size_t index, anl_place_state value) {
  for (size_t j = 0; j < fnv->place_count; ++j) {
    if (j == index) {
      state->places[j] = (uint8_t)value;
    } else if (key_is_prefix(fnv->places[index].key, fnv->places[index].len,
                             fnv->places[j].key, fnv->places[j].len)) {
      state->places[j] = (uint8_t)ANL_PLACE_INHERIT;
    }
  }
}

static bool register_place_node(anl_fn_val *fnv, const char *key, size_t len,
                                anl_place_node **head, size_t *count) {
  for (anl_place_node *node = *head; node != NULL; node = node->next) {
    if (node->len == len && memcmp(node->key, key, len) == 0) {
      return true;
    }
  }
  anl_place_node *node = (anl_place_node *)val_alloc(
      fnv->validator, 1, sizeof(anl_place_node), _Alignof(anl_place_node));
  if (node == NULL) {
    return false;
  }
  node->key = key;
  node->len = len;
  node->next = *head;
  *head = node;
  *count += 1;
  return true;
}

static bool collect_place_operand(anl_fn_val *fnv, const anl_sexpr *place,
                                  anl_place_node **head, size_t *count) {
  if (place_contains_deref(place)) {
    return true;
  }
  const char *key = NULL;
  size_t len = 0;
  if (!place_key_copy(fnv, place, &key, &len)) {
    return true;
  }
  return register_place_node(fnv, key, len, head, count);
}

static bool build_place_infos(anl_fn_val *fnv) {
  anl_place_node *head = NULL;
  size_t count = 0;
  for (size_t i = 0; i < fnv->local_count; ++i) {
    const char *key = NULL;
    size_t len = 0;
    if (!key_copy_text(fnv, "$", fnv->locals[i].name, &key, &len) ||
        !register_place_node(fnv, key, len, &head, &count)) {
      return false;
    }
  }

  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (fnv->loans[i].id == NULL) continue;
    const char *key = NULL;
    size_t len = 0;
    if (!key_copy_text(fnv, "@loanmove:", fnv->loans[i].id, &key, &len) ||
        !register_place_node(fnv, key, len, &head, &count)) {
      return false;
    }
  }

  const anl_fn_ctx *fc = fnv->fc;
  for (size_t oi = 0; oi < fc->order_count; ++oi) {
    const anl_sexpr *block = fc->blocks[fc->order[oi]].form;
    const size_t len = block->as.list.len;
    for (size_t j = 2; j + 1 < len; ++j) {
      const anl_sexpr *instr = block->as.list.items[j];
      const anl_sexpr *op = instruction_op_form(instr);
      if (!is_list(op) || op->as.list.len == 0 ||
          !is_atom(op->as.list.items[0])) {
        continue;
      }
      const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
      const size_t op_len = op->as.list.len;
      const anl_sexpr *head_atom = items[0];
      if ((atom_is(head_atom, "copy") || atom_is(head_atom, "move") ||
           atom_is(head_atom, "store")) && op_len >= 2) {
        if ((atom_is(head_atom, "copy") || atom_is(head_atom, "move")) &&
            op_len == 2) {
          const anl_sexpr *deref_operand = NULL;
          if (deref_place_operand(items[1], &deref_operand)) {
            const char *key = NULL;
            size_t key_len = 0;
            if (!key_copy_text(fnv, "@derefop:", deref_operand, &key,
                               &key_len) ||
                !register_place_node(fnv, key, key_len, &head, &count)) {
              return false;
            }
          }
        }
        if (!collect_place_operand(fnv, items[1], &head, &count)) {
          return false;
        }
      } else if (atom_is(head_atom, "drop") && op_len >= 2 &&
                 !(is_atom(items[1]) && items[1]->as.atom.len >= 1 &&
                   items[1]->as.atom.data[0] == '%')) {
        if (!collect_place_operand(fnv, items[1], &head, &count)) {
          return false;
        }
      } else if ((atom_is(head_atom, "borrow.shared") ||
                  atom_is(head_atom, "borrow.mut") ||
                  atom_is(head_atom, "index.checked.shared") ||
                  atom_is(head_atom, "index.checked.mut") ||
                  atom_is(head_atom, "index.proven.shared") ||
                  atom_is(head_atom, "index.proven.mut")) &&
                 op_len >= 4) {
        if (!collect_place_operand(fnv, items[3], &head, &count)) {
          return false;
        }
      } else if (atom_is(head_atom, "ptr.addr") && op_len >= 2) {
        if (!collect_place_operand(fnv, items[1], &head, &count)) {
          return false;
        }
      } else if (atom_is(head_atom, "call.closure") && op_len >= 2 &&
                 !is_temp_atom(items[1])) {
        if (!collect_place_operand(fnv, items[1], &head, &count)) {
          return false;
        }
      }
    }
  }

  fnv->place_count = count;
  if (count > 0) {
    fnv->places = (anl_place_info *)val_alloc(fnv->validator, count,
                                             sizeof(anl_place_info),
                                             _Alignof(anl_place_info));
    if (fnv->places == NULL) {
      return false;
    }
    size_t idx = 0;
    for (anl_place_node *node = head; node != NULL; node = node->next) {
      fnv->places[idx].key = node->key;
      fnv->places[idx].len = node->len;
      idx += 1;
    }
  }
  if (fnv->local_count > 0) {
    fnv->root_places = (size_t *)val_alloc(fnv->validator, fnv->local_count,
                                           sizeof(size_t),
                                           _Alignof(size_t));
    if (fnv->root_places == NULL) {
      return false;
    }
    for (size_t i = 0; i < fnv->local_count; ++i) {
      const char *key = NULL;
      size_t len = 0;
      if (!key_copy_text(fnv, "$", fnv->locals[i].name, &key, &len)) {
        return false;
      }
      fnv->root_places[i] = find_place_index(fnv, key, len);
    }
  }
  return true;
}

static bool loan_is_live(uint8_t status) {
  return status == (uint8_t)ANL_LOAN_ACTIVE || status == (uint8_t)ANL_LOAN_MAYBE;
}

static bool loan_is_mut(const anl_fn_val *fnv, size_t loan_index) {
  return fnv->loans[loan_index].is_mut;
}

/* Forward declarations for state helpers used by transfer. */
static bool check_temp_uses(anl_fn_val *fnv, const anl_val_state *state,
                            const anl_sexpr *expr, bool report);
static bool check_access_conflict(anl_fn_val *fnv, const anl_val_state *state,
                                  const anl_sexpr *place, bool is_write,
                                  bool report);
static bool check_region_usable(anl_fn_val *fnv, const anl_val_state *state,
                                const anl_sexpr *region, bool report,
                                const anl_sexpr *at);
static const anl_sem_type *fn_ctx_operand_type(const anl_fn_ctx *fc,
                                              const anl_sexpr *name);

static bool loan_region_matches(const anl_fn_val *fnv, size_t loan_index,
                                const anl_sexpr *region) {
  return fnv->loans[loan_index].region != NULL &&
         atoms_equal(fnv->loans[loan_index].region, region);
}

static bool check_region_usable(anl_fn_val *fnv, const anl_val_state *state,
                                const anl_sexpr *region, bool report,
                                const anl_sexpr *at) {
  const size_t idx = find_region_index(fnv, region);
  if (idx == (size_t)-1) {
    return true;
  }
  if (state->regions[idx] == (uint8_t)ANL_REGION_OPEN) {
    return true;
  }
  if (report) {
    val_fail(fnv->validator, at, ANL_DIAG_E_LOAN_OUTLIVES_REGION, "V7",
             "region is not live at this point");
  }
  return false;
}

static bool check_region_close(anl_fn_val *fnv, const anl_val_state *state,
                               const anl_sexpr *token, bool report,
                               const anl_sexpr *at) {
  if (!is_atom(token) || !is_temp_atom(token)) {
    if (report) {
      val_fail(fnv->validator, at, ANL_DIAG_E_REGION_CLOSE_LIVE, "V9",
               "region.close requires a region token temporary");
    }
    return false;
  }
  const size_t temp_idx = find_temp_info(fnv, token);
  if (temp_idx == (size_t)-1 || fnv->temps[temp_idx].token_region == NULL) {
    if (report) {
      val_fail(fnv->validator, at, ANL_DIAG_E_REGION_CLOSE_LIVE, "V9",
               "region.close requires a region token temporary");
    }
    return false;
  }
  const anl_sexpr *region = fnv->temps[temp_idx].token_region;
  const size_t region_idx = find_region_index(fnv, region);
  if (region_idx == (size_t)-1) {
    if (report) {
      val_fail(fnv->validator, at, ANL_DIAG_E_REGION_CLOSE_LIVE, "V9",
               "region token does not name a dynamic region");
    }
    return false;
  }
  if (state->regions[region_idx] != (uint8_t)ANL_REGION_OPEN) {
    if (report) {
      val_fail(fnv->validator, at, ANL_DIAG_E_REGION_CLOSE_LIVE, "V9",
               "region is not open on every path");
    }
    return false;
  }
  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (loan_is_live(state->loans[i]) &&
        loan_region_matches(fnv, i, region)) {
      if (report) {
        val_fail(fnv->validator, at, ANL_DIAG_E_REGION_CLOSE_LIVE, "V9",
                 "cannot close region while a loan is still active");
      }
      return false;
    }
  }
  return true;
}

static bool check_temp_uses(anl_fn_val *fnv, const anl_val_state *state,
                            const anl_sexpr *expr, bool report) {
  if (is_atom(expr)) {
    if (!is_temp_atom(expr)) {
      return true;
    }
    const size_t idx = find_temp_info(fnv, expr);
    if (idx == (size_t)-1) {
      return true;
    }
    const anl_temp_info *info = &fnv->temps[idx];
    if (info->origin_loan != (size_t)-1 &&
        state->loans[info->origin_loan] != (uint8_t)ANL_LOAN_ACTIVE) {
      if (report) {
        val_fail(fnv->validator, expr, ANL_DIAG_E_LOAN_AFTER_END, "V6",
                 "reference used after its loan ended or on a non-active path");
      }
      return false;
    }
    if (info->origin_loan != (size_t)-1) {
      for (size_t ci = 0; ci < fnv->loan_count; ++ci) {
        if (fnv->loans[ci].parent_loan == info->origin_loan &&
            loan_is_live(state->loans[ci])) {
          if (report) {
            val_fail(fnv->validator, expr, ANL_DIAG_E_LOAN_CONFLICT, "V6",
                     "parent reference used while a child loan is active");
          }
          return false;
        }
      }
    }
    const bool linear_owned = type_is_owned_temp(info->type) ||
        info->type->kind == ANL_SEM_STRING;
    if (info->type != NULL && linear_owned) {
      const uint8_t status = state->temps[idx];
      if (status == (uint8_t)ANL_TEMP_CONSUMED) {
        if (report) {
          val_fail(fnv->validator, expr, ANL_DIAG_E_INIT_READ, "V2",
                   "temporary is already consumed");
        }
        return false;
      }
      if (status == (uint8_t)ANL_TEMP_MAYBE) {
        if (report) {
          val_fail(fnv->validator, expr, ANL_DIAG_E_INIT_READ, "V2",
                   "temporary is consumed on only some paths");
        }
        return false;
      }
    }
    if (info->type != NULL) {
      anl_sem_kind kind = info->type->kind;
      if (kind == ANL_SEM_REF || kind == ANL_SEM_REF_MUT ||
          kind == ANL_SEM_SLICE || kind == ANL_SEM_SLICE_MUT ||
          kind == ANL_SEM_LIBRARY || kind == ANL_SEM_EXTERN_FN) {
        const anl_sexpr *region = info->type->region;
        const size_t region_idx = find_region_index(fnv, region);
        if (region_idx != (size_t)-1 &&
            state->regions[region_idx] != (uint8_t)ANL_REGION_OPEN) {
          if (report) {
            const bool library =
                kind == ANL_SEM_LIBRARY || kind == ANL_SEM_EXTERN_FN;
            val_fail(fnv->validator, expr,
                     library ? ANL_DIAG_E_LIBRARY_CLOSE_LIVE
                             : ANL_DIAG_E_REGION_CLOSE_LIVE,
                     library ? "V16" : "V9",
                     library ? "library value used after its region closed"
                             : "reference used after its region closed");
          }
          return false;
        }
      }
    }
    return true;
  }
  if (!is_list(expr)) {
    return true;
  }
  for (size_t i = 0; i < expr->as.list.len; ++i) {
    if (!check_temp_uses(fnv, state, expr->as.list.items[i], report)) {
      return false;
    }
  }
  return true;
}

static bool check_access_conflict(anl_fn_val *fnv, const anl_val_state *state,
                                  const anl_sexpr *place, bool is_write,
                                  bool report) {
  const char *key = NULL;
  size_t key_len = 0;
  if (!place_key_copy(fnv, place, &key, &key_len)) {
    return true; /* untracked deref place */
  }
  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (!loan_is_live(state->loans[i])) {
      continue;
    }
    if (!keys_overlap(key, key_len, fnv->loans[i].key,
                      fnv->loans[i].key_len)) {
      continue;
    }
    if (is_write || loan_is_mut(fnv, i)) {
      if (report) {
        val_fail(fnv->validator, place, ANL_DIAG_E_LOAN_CONFLICT, "V5",
                 "place conflicts with an active loan");
      }
      return false;
    }
  }
  return true;
}

static bool check_loan_key_conflict(anl_fn_val *fnv,
                                    const anl_val_state *state,
                                    const char *key, size_t key_len,
                                    bool is_mut, size_t skip_index,
                                    bool report, const anl_sexpr *at) {
  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (i == skip_index || !loan_is_live(state->loans[i])) {
      continue;
    }
    if (!keys_overlap(key, key_len, fnv->loans[i].key,
                      fnv->loans[i].key_len)) {
      continue;
    }
    if (is_mut || loan_is_mut(fnv, i)) {
      if (report) {
        val_fail(fnv->validator, at, ANL_DIAG_E_LOAN_CONFLICT, "V5",
                 "new loan conflicts with an active loan");
      }
      return false;
    }
  }
  return true;
}

static bool check_new_loan_conflict(anl_fn_val *fnv,
                                    const anl_val_state *state,
                                    const anl_sexpr *place, bool is_mut,
                                    bool report, const anl_sexpr *at) {
  const char *key = NULL;
  size_t key_len = 0;
  if (!place_key_copy(fnv, place, &key, &key_len)) {
    return true;
  }
  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (!loan_is_live(state->loans[i])) {
      continue;
    }
    if (!keys_overlap(key, key_len, fnv->loans[i].key,
                      fnv->loans[i].key_len)) {
      continue;
    }
    if (is_mut || loan_is_mut(fnv, i)) {
      if (report) {
        val_fail(fnv->validator, at, ANL_DIAG_E_LOAN_CONFLICT, "V5",
                 "new loan conflicts with an active loan");
      }
      return false;
    }
  }
  return true;
}

static bool check_handle_loan_conflict(anl_fn_val *fnv,
                                       const anl_val_state *state,
                                       const anl_sexpr *atom, bool report,
                                       const anl_sexpr *at) {
  if (!is_atom(atom)) {
    return true;
  }
  const char *key = NULL;
  size_t key_len = 0;
  bool have_key = false;
  if (is_temp_atom(atom)) {
    have_key = key_copy_text(fnv, "@handle:", atom, &key, &key_len);
  } else if (atom->as.atom.len >= 1 && atom->as.atom.data[0] == '$') {
    have_key = place_key_copy(fnv, atom, &key, &key_len);
  }
  if (!have_key) {
    return true;
  }
  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (!loan_is_live(state->loans[i]) ||
        fnv->loans[i].key == NULL || fnv->loans[i].key_len == 0) {
      continue;
    }
    if (keys_overlap(key, key_len, fnv->loans[i].key,
                     fnv->loans[i].key_len)) {
      if (report) {
        val_fail(fnv->validator, at, ANL_DIAG_E_LOAN_CONFLICT, "V5",
                 "handle cannot be consumed while its payload is borrowed");
      }
      return false;
    }
  }
  return true;
}

/* Non-Copy `(move (deref REF))` validation.
 *
 * A reference temporary/local records the loan that created it (origin_loan).
 * Moving out of the referenced place is a write to the borrowed place: for
 * ordinary borrows the underlying place key is marked MOVED (so later use and
 * a second move fail with E_INIT_READ), while element loans (index/bytes) use
 * a synthetic per-loan key so dropping the container remains a legal partial
 * move.  Formal reference parameters with no local loan use a synthetic key
 * keyed by the reference atom itself. */
typedef struct anl_deref_target {
  size_t place_index;
  size_t auth_loan;
  const char *key;
  size_t key_len;
} anl_deref_target;

static size_t local_info_index_for_atom(anl_fn_val *fnv,
                                        const anl_sexpr *atom) {
  if (!is_atom(atom) || atom->as.atom.len < 2 ||
      atom->as.atom.data[0] != '$') {
    return (size_t)-1;
  }
  const char *name = atom->as.atom.data + 1;
  const size_t name_len = atom->as.atom.len - 1u;
  for (size_t i = 0; i < fnv->local_count; ++i) {
    const anl_sexpr *lname = fnv->locals[i].name;
    if (is_atom(lname) && lname->as.atom.len == name_len &&
        memcmp(lname->as.atom.data, name, name_len) == 0) {
      return i;
    }
  }
  return (size_t)-1;
}

static size_t deref_operand_origin_loan(anl_fn_val *fnv,
                                        const anl_sexpr *operand) {
  if (!is_atom(operand)) {
    return (size_t)-1;
  }
  if (is_temp_atom(operand)) {
    const size_t ti = find_temp_info(fnv, operand);
    if (ti != (size_t)-1 && fnv->temps[ti].origin_loan < fnv->loan_count) {
      return fnv->temps[ti].origin_loan;
    }
    return (size_t)-1;
  }
  const size_t li = local_info_index_for_atom(fnv, operand);
  if (li != (size_t)-1 && fnv->local_origins != NULL) {
    const size_t loan = fnv->local_origins[li];
    if (loan != (size_t)-1 && loan != (size_t)-2 &&
        loan < fnv->loan_count) {
      return loan;
    }
  }
  return (size_t)-1;
}

static size_t loan_root_index(const anl_fn_val *fnv, size_t idx) {
  size_t guard = 0;
  while (idx < fnv->loan_count && guard++ < 64u) {
    const size_t parent = fnv->loans[idx].parent_loan;
    if (parent == (size_t)-1 || parent >= fnv->loan_count || parent == idx) {
      break;
    }
    idx = parent;
  }
  return idx;
}

static bool loan_chain_is_element(const anl_fn_val *fnv, size_t idx) {
  size_t guard = 0;
  while (idx < fnv->loan_count && guard++ < 64u) {
    if (fnv->loans[idx].is_element) return true;
    const size_t parent = fnv->loans[idx].parent_loan;
    if (parent == (size_t)-1 || parent >= fnv->loan_count || parent == idx) {
      break;
    }
    idx = parent;
  }
  return false;
}

static bool loan_is_ancestor_or_self(const anl_fn_val *fnv,
                                     size_t candidate, size_t node) {
  size_t guard = 0;
  while (node < fnv->loan_count && guard++ < 64u) {
    if (node == candidate) return true;
    const size_t parent = fnv->loans[node].parent_loan;
    if (parent == (size_t)-1 || parent >= fnv->loan_count || parent == node) {
      break;
    }
    node = parent;
  }
  return false;
}

static bool resolve_deref_move_target(anl_fn_val *fnv,
                                      const anl_sexpr *place,
                                      anl_deref_target *out) {
  memset(out, 0, sizeof(*out));
  out->place_index = (size_t)-1;
  out->auth_loan = (size_t)-1;
  const anl_sexpr *operand = NULL;
  if (!deref_place_operand(place, &operand)) {
    return false;
  }
  const size_t loan = deref_operand_origin_loan(fnv, operand);
  if (loan != (size_t)-1) {
    out->auth_loan = loan;
    if (!loan_chain_is_element(fnv, loan) &&
        fnv->loans[loan].key != NULL && fnv->loans[loan].key_len > 0) {
      const char *key = fnv->loans[loan].key;
      const size_t key_len = fnv->loans[loan].key_len;
      const size_t idx = find_place_index(fnv, key, key_len);
      if (idx != (size_t)-1) {
        out->key = key;
        out->key_len = key_len;
        out->place_index = idx;
        return true;
      }
    }
    const size_t root = loan_root_index(fnv, loan);
    if (root < fnv->loan_count && fnv->loans[root].elem_key != NULL &&
        fnv->loans[root].elem_key_len > 0) {
      const size_t idx = find_place_index(fnv, fnv->loans[root].elem_key,
                                          fnv->loans[root].elem_key_len);
      if (idx != (size_t)-1) {
        out->key = fnv->loans[root].elem_key;
        out->key_len = fnv->loans[root].elem_key_len;
        out->place_index = idx;
        return true;
      }
    }
    const char *key = NULL;
    size_t key_len = 0;
    if (root >= fnv->loan_count || fnv->loans[root].id == NULL ||
        !key_copy_text(fnv, "@loanmove:", fnv->loans[root].id, &key,
                       &key_len)) {
      return false;
    }
    out->key = key;
    out->key_len = key_len;
    out->place_index = find_place_index(fnv, key, key_len);
    return out->place_index != (size_t)-1;
  }
  const char *key = NULL;
  size_t key_len = 0;
  if (!key_copy_text(fnv, "@derefop:", operand, &key, &key_len)) {
    return false;
  }
  out->key = key;
  out->key_len = key_len;
  out->place_index = find_place_index(fnv, key, key_len);
  return out->place_index != (size_t)-1;
}

static bool check_deref_move_conflict(anl_fn_val *fnv,
                                      const anl_val_state *state,
                                      const anl_deref_target *target,
                                      bool report, const anl_sexpr *at) {
  if (target->key == NULL || target->key_len == 0) {
    return true;
  }
  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (!loan_is_live(state->loans[i])) {
      continue;
    }
    if (target->auth_loan != (size_t)-1 &&
        loan_is_ancestor_or_self(fnv, i, target->auth_loan)) {
      continue;
    }
    if (fnv->loans[i].key == NULL || fnv->loans[i].key_len == 0) {
      continue;
    }
    if (!keys_overlap(target->key, target->key_len, fnv->loans[i].key,
                      fnv->loans[i].key_len)) {
      continue;
    }
    if (report) {
      val_fail(fnv->validator, at, ANL_DIAG_E_LOAN_CONFLICT, "V5",
               "place conflicts with an active loan");
    }
    return false;
  }
  return true;
}

static bool check_deref_move(anl_fn_val *fnv, const anl_sexpr *place,
                             anl_val_state *state, bool report,
                             const anl_sexpr *at) {
  anl_deref_target target;
  if (!resolve_deref_move_target(fnv, place, &target)) {
    if (report) {
      val_fail(fnv->validator, at, ANL_DIAG_UNSUPPORTED, "V1",
               "move through a reference is not validated yet");
    }
    return false;
  }
  if (!check_deref_move_conflict(fnv, state, &target, report, at)) {
    return false;
  }
  if (!place_fully_initialized(fnv, state, target.place_index)) {
    if (report) {
      (void)require_place_initialized(fnv, place, state, target.place_index);
    }
    return false;
  }
  place_set_subtree(fnv, state, target.place_index, ANL_PLACE_MOVED);
  return true;
}

static bool check_deref_copy_read(anl_fn_val *fnv, const anl_sexpr *place,
                                  const anl_val_state *state, bool report) {
  const anl_sexpr *operand = NULL;
  if (!deref_place_operand(place, &operand)) {
    return true;
  }
  anl_deref_target target;
  if (!resolve_deref_move_target(fnv, place, &target)) {
    return true;
  }
  if (!place_fully_initialized(fnv, state, target.place_index)) {
    if (report) {
      (void)require_place_initialized(fnv, place, state, target.place_index);
    }
    return false;
  }
  return true;
}

/* Buffer loan / i64 handle provenance helpers (phase 12(f2b2) 4e-2). */

static anl_prov prov_unknown(void) {
  anl_prov p;
  p.kind = (uint8_t)ANL_PROV_UNKNOWN;
  p.key = NULL;
  p.key_len = 0;
  return p;
}

static anl_prov prov_fresh(void) {
  anl_prov p;
  p.kind = (uint8_t)ANL_PROV_FRESH;
  p.key = NULL;
  p.key_len = 0;
  return p;
}

static anl_prov prov_alias(const char *key, size_t key_len) {
  anl_prov p;
  p.kind = (uint8_t)ANL_PROV_ALIAS;
  p.key = key;
  p.key_len = key_len;
  return p;
}

static anl_prov prov_join(anl_prov a, anl_prov b) {
  if (a.kind == (uint8_t)ANL_PROV_UNKNOWN ||
      b.kind == (uint8_t)ANL_PROV_UNKNOWN) {
    return prov_unknown();
  }
  if (a.kind == (uint8_t)ANL_PROV_FRESH &&
      b.kind == (uint8_t)ANL_PROV_FRESH) {
    return prov_fresh();
  }
  if (a.kind == (uint8_t)ANL_PROV_ALIAS &&
      b.kind == (uint8_t)ANL_PROV_ALIAS) {
    if (a.key_len == 0 && b.key_len == 0) {
      return prov_alias(NULL, 0);
    }
    if (a.key_len == b.key_len && a.key_len > 0 &&
        memcmp(a.key, b.key, a.key_len) == 0) {
      return a;
    }
  }
  return prov_unknown();
}

static bool type_is_handle_i64(const anl_sem_type *type) {
  return type != NULL && type->kind == ANL_SEM_INT && type->bits == 64 &&
         type->is_signed;
}

static bool type_is_buffer_struct(const anl_sem_type *type) {
  while (type != NULL &&
         (type->kind == ANL_SEM_REF || type->kind == ANL_SEM_REF_MUT)) {
    type = type->inner;
  }
  if (type == NULL || type->kind != ANL_SEM_NAMED || type->named == NULL) {
    return false;
  }
  if (type->named->kind != ANL_NAMED_STRUCT) {
    return false;
  }
  const anl_sexpr *decl = type->named->decl;
  if (!is_list(decl)) {
    return false;
  }
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (is_form(field, "field") && field->as.list.len == 3 &&
        atom_is(field->as.list.items[1], "buf") &&
        atom_is(field->as.list.items[2], "i64")) {
      return true;
    }
  }
  return false;
}

static const anl_sem_type *type_field_type(anl_validator *val,
                                           const anl_sem_type *type,
                                           const anl_sexpr *field_name) {
  while (type != NULL &&
         (type->kind == ANL_SEM_REF || type->kind == ANL_SEM_REF_MUT)) {
    type = type->inner;
  }
  if (type == NULL || type->kind != ANL_SEM_NAMED ||
      type->named == NULL || type->named->kind != ANL_NAMED_STRUCT) {
    return NULL;
  }
  const anl_sexpr *decl = type->named->decl;
  if (!is_list(decl)) {
    return NULL;
  }
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (is_form(field, "field") && field->as.list.len == 3 &&
        atoms_equal(field->as.list.items[1], field_name)) {
      anl_sem_type *ft = NULL;
      if (anl_check_resolve_unscoped_type(val->checker,
                                          field->as.list.items[2], &ft)) {
        return ft;
      }
      return NULL;
    }
  }
  return NULL;
}

static const anl_sem_type *expr_sem_type(anl_fn_val *fnv,
                                         const anl_sexpr *expr) {
  if (is_atom(expr)) {
    if (is_temp_atom(expr)) {
      const size_t ti = find_temp_info(fnv, expr);
      return ti == (size_t)-1 ? NULL : fnv->temps[ti].type;
    }
    if (expr->as.atom.len >= 1 && expr->as.atom.data[0] == '$' &&
        fnv->root_places != NULL) {
      const size_t li = local_index_for_place(fnv, expr);
      return li == (size_t)-1 ? NULL : fnv->locals[li].type;
    }
    return NULL;
  }
  if (!is_list(expr) || expr->as.list.len == 0 ||
      !is_atom(expr->as.list.items[0])) {
    return NULL;
  }
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  if (atom_is(items[0], "deref") && expr->as.list.len == 2) {
    const anl_sem_type *inner = expr_sem_type(fnv, items[1]);
    if (inner != NULL &&
        (inner->kind == ANL_SEM_REF || inner->kind == ANL_SEM_REF_MUT)) {
      return inner->inner;
    }
    return NULL;
  }
  if ((atom_is(items[0], "field") || atom_is(items[0], "get")) &&
      expr->as.list.len == 3) {
    const anl_sem_type *base = expr_sem_type(fnv, items[1]);
    if (base == NULL) {
      return NULL;
    }
    return type_field_type(fnv->validator, base, items[2]);
  }
  if (atom_is(items[0], "index") && expr->as.list.len == 3) {
    const anl_sem_type *base = expr_sem_type(fnv, items[1]);
    if (base != NULL && base->kind == ANL_SEM_ARRAY) {
      return base->element;
    }
    return NULL;
  }
  if (atom_is(items[0], "variant") && expr->as.list.len == 4) {
    const anl_sem_type *base = expr_sem_type(fnv, items[1]);
    while (base != NULL &&
           (base->kind == ANL_SEM_REF || base->kind == ANL_SEM_REF_MUT)) {
      base = base->inner;
    }
    if (base == NULL || base->kind != ANL_SEM_NAMED || base->named == NULL ||
        base->named->kind != ANL_NAMED_ENUM ||
        !is_list(base->named->decl)) {
      return NULL;
    }
    const anl_sexpr *decl = base->named->decl;
    for (size_t i = 3; i < decl->as.list.len; ++i) {
      const anl_sexpr *variant = decl->as.list.items[i];
      if (!is_form(variant, "variant") ||
          !atoms_equal(variant->as.list.items[1], items[2])) {
        continue;
      }
      for (size_t j = 2; j < variant->as.list.len; ++j) {
        const anl_sexpr *field = variant->as.list.items[j];
        if (is_form(field, "field") && field->as.list.len == 3 &&
            atoms_equal(field->as.list.items[1], items[3])) {
          anl_sem_type *ft = NULL;
          if (anl_check_resolve_unscoped_type(fnv->validator->checker,
                                              field->as.list.items[2],
                                              &ft)) {
            return ft;
          }
          return NULL;
        }
      }
      return NULL;
    }
    return NULL;
  }
  if (atom_is(items[0], "result.ok-place") && expr->as.list.len == 2) {
    const anl_sem_type *base = expr_sem_type(fnv, items[1]);
    if (base != NULL && base->kind == ANL_SEM_RESULT) {
      return base->inner;
    }
    return NULL;
  }
  return NULL;
}

static bool key_for_atom_ref(anl_fn_val *fnv, const anl_sexpr *atom,
                             const char **out, size_t *out_len) {
  if (!is_atom(atom)) {
    return false;
  }
  if (is_temp_atom(atom)) {
    const size_t ti = find_temp_info(fnv, atom);
    if (ti != (size_t)-1 && fnv->temps[ti].origin_loan != (size_t)-1) {
      const size_t li = fnv->temps[ti].origin_loan;
      if (li < fnv->loan_count && fnv->loans[li].key != NULL &&
          fnv->loans[li].key_len > 0) {
        *out = fnv->loans[li].key;
        *out_len = fnv->loans[li].key_len;
        return true;
      }
    }
    return key_copy_text(fnv, "@ref:", atom, out, out_len);
  }
  if (atom->as.atom.len >= 1 && atom->as.atom.data[0] == '$') {
    return key_copy_text(fnv, "@ref:", atom, out, out_len);
  }
  return false;
}

static bool expr_buffer_base_key(anl_fn_val *fnv, const anl_sexpr *base,
                                 const char **out, size_t *out_len) {
  if (is_atom(base)) {
    if (is_temp_atom(base)) {
      const size_t ti = find_temp_info(fnv, base);
      if (ti != (size_t)-1 && fnv->temps[ti].origin_loan != (size_t)-1) {
        const size_t li = fnv->temps[ti].origin_loan;
        if (li < fnv->loan_count && fnv->loans[li].key != NULL &&
            fnv->loans[li].key_len > 0) {
          *out = fnv->loans[li].key;
          *out_len = fnv->loans[li].key_len;
          return true;
        }
      }
      const anl_sem_type *type = expr_sem_type(fnv, base);
      if (type != NULL &&
          (type->kind == ANL_SEM_REF || type->kind == ANL_SEM_REF_MUT)) {
        return key_copy_text(fnv, "@ref:", base, out, out_len);
      }
      return false;
    }
    if (base->as.atom.len >= 1 && base->as.atom.data[0] == '$') {
      const anl_sem_type *type = expr_sem_type(fnv, base);
      if (type != NULL &&
          (type->kind == ANL_SEM_REF || type->kind == ANL_SEM_REF_MUT)) {
        return key_copy_text(fnv, "@ref:", base, out, out_len);
      }
      return place_key_copy(fnv, base, out, out_len);
    }
    return false;
  }
  if (!is_list(base) || base->as.list.len == 0 ||
      !is_atom(base->as.list.items[0])) {
    return false;
  }
  const anl_sexpr **items = (const anl_sexpr **)base->as.list.items;
  if (atom_is(items[0], "deref") && base->as.list.len == 2 &&
      is_atom(items[1])) {
    return key_for_atom_ref(fnv, items[1], out, out_len);
  }
  return place_key_copy(fnv, base, out, out_len);
}

static bool prov_from_field_expr(anl_fn_val *fnv, const anl_sexpr *expr,
                                 anl_prov *out) {
  if (!is_list(expr) || expr->as.list.len != 3 ||
      !is_atom(expr->as.list.items[0])) {
    return false;
  }
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const bool is_field = atom_is(items[0], "field");
  const bool is_get = atom_is(items[0], "get");
  if (!is_field && !is_get) {
    return false;
  }
  const anl_sexpr *base = items[1];
  const anl_sexpr *field_name = items[2];
  const anl_sem_type *result_type = expr_sem_type(fnv, expr);
  const anl_sem_type *base_type = expr_sem_type(fnv, base);
  if (atom_is(field_name, "buf")) {
    const char *key = NULL;
    size_t key_len = 0;
    if ((base_type != NULL && type_is_buffer_struct(base_type)) ||
        (result_type != NULL && type_is_handle_i64(result_type))) {
      if (expr_buffer_base_key(fnv, base, &key, &key_len)) {
        *out = prov_alias(key, key_len);
        return true;
      }
      if (type_is_buffer_struct(base_type)) {
        *out = prov_alias(NULL, 0);
        return true;
      }
    }
  }
  if (result_type != NULL && type_is_handle_i64(result_type) &&
      base_type != NULL &&
      (base_type->kind == ANL_SEM_NAMED ||
       base_type->kind == ANL_SEM_ARRAY)) {
    *out = prov_alias(NULL, 0);
    return true;
  }
  return false;
}

static anl_prov eval_expr_prov(anl_fn_val *fnv, const anl_val_state *state,
                               const anl_sexpr *expr) {
  if (is_atom(expr)) {
    if (is_temp_atom(expr)) {
      const size_t ti = find_temp_info(fnv, expr);
      if (ti != (size_t)-1) {
        return state->temp_prov != NULL ? state->temp_prov[ti]
                                        : prov_unknown();
      }
      return prov_unknown();
    }
    if (expr->as.atom.len >= 1 && expr->as.atom.data[0] == '$' &&
        fnv->root_places != NULL) {
      const size_t li = local_index_for_place(fnv, expr);
      if (li != (size_t)-1) {
        return state->local_prov != NULL ? state->local_prov[li]
                                         : prov_unknown();
      }
    }
    return prov_unknown();
  }
  if (!is_list(expr) || expr->as.list.len == 0 ||
      !is_atom(expr->as.list.items[0])) {
    return prov_unknown();
  }
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  if ((atom_is(items[0], "copy") || atom_is(items[0], "move")) &&
      expr->as.list.len == 2) {
    return eval_expr_prov(fnv, state, items[1]);
  }
  anl_prov field_prov;
  if (prov_from_field_expr(fnv, expr, &field_prov)) {
    return field_prov;
  }
  return prov_unknown();
}

static bool atom_starts_with(const anl_sexpr *atom, const char *prefix) {
  if (!is_atom(atom)) {
    return false;
  }
  const size_t n = strlen(prefix);
  return atom->as.atom.len >= n &&
         memcmp(atom->as.atom.data, prefix, n) == 0;
}

/* Classify bytes.* handle operations. Returns true when the op accesses a
 * bytes handle; *is_mut is false only for provably non-mutating reads. */
static bool bytes_op_handle_access(const anl_sexpr *head, bool *is_mut) {
  if (!is_atom(head) || !atom_starts_with(head, "bytes.")) {
    return false;
  }
  if (atom_is(head, "bytes.new") || atom_is(head, "bytes.new_from_raw") ||
      atom_is(head, "bytes.borrow_elem.shared") ||
      atom_is(head, "bytes.borrow_elem.mut")) {
    return false;
  }
  if (atom_is(head, "bytes.len") || atom_is(head, "bytes.capacity") ||
      atom_is(head, "bytes.is_live") ||
      atom_is(head, "bytes.get_u8") || atom_is(head, "bytes.load_u64_le") ||
      atom_is(head, "bytes.load_u64_le_unchecked") ||
      atom_is(head, "bytes.load_u32_le") || atom_is(head, "bytes.as_string") ||
      atom_is(head, "bytes.to_string") ||
      atom_is(head, "bytes.slice_to_string") ||
      atom_is(head, "bytes.slice_to_string_unchecked") ||
      atom_is(head, "bytes.data_addr")) {
    *is_mut = false;
    return true;
  }
  *is_mut = true;
  return true;
}

static bool bytes_op_mutating_name(const anl_sexpr *head) {
  bool is_mut = false;
  return bytes_op_handle_access(head, &is_mut) && is_mut;
}

static bool prov_matches_loan(const anl_fn_val *fnv, const anl_prov *prov,
                              size_t loan_index) {
  if (prov->kind != (uint8_t)ANL_PROV_ALIAS) {
    return false;
  }
  if (prov->key_len == 0) {
    return true;
  }
  const anl_loan_info *loan = &fnv->loans[loan_index];
  if (loan->key == NULL || loan->key_len == 0) {
    return false;
  }
  return keys_overlap(prov->key, prov->key_len, loan->key, loan->key_len);
}

static bool have_active_buffer_loan(const anl_fn_val *fnv,
                                    const anl_val_state *state,
                                    bool *any_mut) {
  bool found = false;
  bool mut = false;
  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (!fnv->loans[i].is_buffer || !loan_is_live(state->loans[i])) {
      continue;
    }
    found = true;
    if (loan_is_mut(fnv, i)) {
      mut = true;
    }
  }
  if (any_mut != NULL) {
    *any_mut = mut;
  }
  return found;
}

static bool check_bytes_op_buffer_loan(anl_fn_val *fnv, anl_val_state *state,
                                       const anl_sexpr *head,
                                       const anl_sexpr *handle,
                                       const anl_sexpr *at, bool report) {
  bool is_mut = false;
  if (!bytes_op_handle_access(head, &is_mut)) {
    return true;
  }
  const anl_prov prov = eval_expr_prov(fnv, state, handle);
  if (is_mut) {
    if (prov.kind == (uint8_t)ANL_PROV_FRESH) {
      return true;
    }
    if (prov.kind == (uint8_t)ANL_PROV_UNKNOWN) {
      if (have_active_buffer_loan(fnv, state, NULL)) {
        if (report) {
          val_fail(fnv->validator, at, ANL_DIAG_E_LOAN_CONFLICT, "V5",
                   "cannot mutate buffer while a borrowed element reference "
                   "is live");
        }
        return false;
      }
      return true;
    }
    for (size_t i = 0; i < fnv->loan_count; ++i) {
      if (!fnv->loans[i].is_buffer || !loan_is_live(state->loans[i])) {
        continue;
      }
      if (!prov_matches_loan(fnv, &prov, i)) {
        continue;
      }
      if (report) {
        val_fail(fnv->validator, at, ANL_DIAG_E_LOAN_CONFLICT, "V5",
                 "cannot mutate alias handle while a borrowed element "
                 "reference is live");
      }
      return false;
    }
    return true;
  }
  /* Read-only access: only alias reads under an exclusive buffer loan are
   * rejected. UNKNOWN reads stay allowed (documented conservative choice). */
  if (prov.kind != (uint8_t)ANL_PROV_ALIAS) {
    return true;
  }
  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (!fnv->loans[i].is_buffer || !loan_is_live(state->loans[i]) ||
        !loan_is_mut(fnv, i)) {
      continue;
    }
    if (!prov_matches_loan(fnv, &prov, i)) {
      continue;
    }
    if (report) {
      val_fail(fnv->validator, at, ANL_DIAG_E_LOAN_CONFLICT, "V5",
               "cannot read alias handle while an exclusive element "
               "reference is live");
    }
    return false;
  }
  return true;
}

static bool fn_decl_may_write_buffers(anl_validator *val,
                                      const anl_sexpr *decl,
                                      const anl_sexpr **stack,
                                      size_t depth) {
  if (depth > 32u) {
    return true;
  }
  for (size_t i = 0; i < depth; ++i) {
    if (stack[i] == decl) {
      return false;
    }
  }
  stack[depth] = decl;
  const anl_sexpr *blocks = find_fn_field(decl, "blocks");
  if (!is_list(blocks)) {
    return false;
  }
  for (size_t bi = 1; bi < blocks->as.list.len; ++bi) {
    const anl_sexpr *block = blocks->as.list.items[bi];
    if (!is_list(block) || block->as.list.len < 2) {
      continue;
    }
    for (size_t j = 2; j + 1 < block->as.list.len; ++j) {
      const anl_sexpr *op = instruction_op_form(block->as.list.items[j]);
      if (!is_list(op) || op->as.list.len == 0 ||
          !is_atom(op->as.list.items[0])) {
        continue;
      }
      const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
      const size_t len = op->as.list.len;
      const anl_sexpr *head = items[0];
      if (bytes_op_mutating_name(head)) {
        return true;
      }
      if (atom_is(head, "call")) {
        const anl_sexpr *target = len >= 2 ? items[1] : NULL;
        if (is_list(target) && is_form(target, "inst") &&
            target->as.list.len >= 2) {
          target = target->as.list.items[1];
        }
        if (!is_atom(target)) {
          return true;
        }
        anl_fn_entry *entry = find_function_entry(val->checker, target);
        if (entry == NULL) {
          return true;
        }
        if (fn_decl_may_write_buffers(val, entry->decl, stack, depth + 1u)) {
          return true;
        }
      } else if (atom_is(head, "call.indirect") ||
                 atom_is(head, "call.fnptr") ||
                 atom_is(head, "call.extern")) {
        return true;
      }
    }
  }
  return false;
}

static bool call_target_may_write_buffers(anl_validator *val,
                                          const anl_sexpr **items,
                                          size_t len) {
  if (len < 2) {
    return true;
  }
  const anl_sexpr *target = items[1];
  if (is_list(target) && is_form(target, "inst") &&
      target->as.list.len >= 2) {
    target = target->as.list.items[1];
  }
  if (!is_atom(target)) {
    return true;
  }
  anl_fn_entry *entry = find_function_entry(val->checker, target);
  if (entry == NULL) {
    return true;
  }
  const anl_sexpr *stack[33];
  return fn_decl_may_write_buffers(val, entry->decl, stack, 0);
}

static bool check_call_buffer_args(anl_fn_val *fnv, anl_val_state *state,
                                   const anl_sexpr **items, size_t len,
                                   const anl_sexpr *at, bool report) {
  if (len < 2 || !have_active_buffer_loan(fnv, state, NULL)) {
    return true;
  }
  const bool may_write =
      call_target_may_write_buffers(fnv->validator, items, len);
  for (size_t i = 2; i < len; ++i) {
    const anl_sexpr *arg = items[i];
    if (!type_is_handle_i64(expr_sem_type(fnv, arg))) {
      continue;
    }
    const anl_prov prov = eval_expr_prov(fnv, state, arg);
    if (prov.kind == (uint8_t)ANL_PROV_FRESH) {
      continue;
    }
    if (may_write) {
      if (prov.kind == (uint8_t)ANL_PROV_UNKNOWN) {
        if (report) {
          val_fail(fnv->validator, at, ANL_DIAG_E_LOAN_CONFLICT, "V5",
                   "cannot mutate buffer while a borrowed element reference "
                   "is live");
        }
        return false;
      }
      for (size_t li = 0; li < fnv->loan_count; ++li) {
        if (!fnv->loans[li].is_buffer ||
            !loan_is_live(state->loans[li]) ||
            !prov_matches_loan(fnv, &prov, li)) {
          continue;
        }
        if (report) {
          val_fail(fnv->validator, at, ANL_DIAG_E_LOAN_CONFLICT, "V5",
                   "cannot mutate alias handle while a borrowed element "
                   "reference is live");
        }
        return false;
      }
    } else if (prov.kind == (uint8_t)ANL_PROV_ALIAS) {
      for (size_t li = 0; li < fnv->loan_count; ++li) {
        if (!fnv->loans[li].is_buffer ||
            !loan_is_live(state->loans[li]) || !loan_is_mut(fnv, li) ||
            !prov_matches_loan(fnv, &prov, li)) {
          continue;
        }
        if (report) {
          val_fail(fnv->validator, at, ANL_DIAG_E_LOAN_CONFLICT, "V5",
                   "cannot read alias handle while an exclusive element "
                   "reference is live");
        }
        return false;
      }
    }
  }
  return true;
}

static bool parse_integer_literal(const anl_sexpr *atom,
                                  const anl_sem_type *type,
                                  int64_t *signed_out, uint64_t *unsigned_out) {
  if (!is_atom(atom) || atom->as.atom.len == 0 || type == NULL ||
      type->kind != ANL_SEM_INT || type->bits > 64) {
    return false;
  }
  const char *text = atom->as.atom.data;
  const size_t len = atom->as.atom.len;
  size_t start = 0;
  bool negative = false;
  if (text[0] == '-') {
    if (!type->is_signed || len == 1) {
      return false;
    }
    negative = true;
    start = 1;
  }
  uint64_t magnitude = 0;
  for (size_t i = start; i < len; ++i) {
    const char c = text[i];
    if (c < '0' || c > '9') {
      return false;
    }
    const uint64_t digit = (uint64_t)(c - '0');
    if (magnitude > (UINT64_MAX - digit) / 10u) {
      return false;
    }
    magnitude = magnitude * 10u + digit;
  }
  if (!type->is_signed) {
    *unsigned_out = magnitude;
    return true;
  }
  if (negative) {
    if (magnitude > (uint64_t)INT64_MAX + 1u) {
      return false;
    }
    if (magnitude == (uint64_t)INT64_MAX + 1u) {
      *signed_out = INT64_MIN;
    } else {
      *signed_out = -(int64_t)magnitude;
    }
  } else {
    if (magnitude > (uint64_t)INT64_MAX) {
      return false;
    }
    *signed_out = (int64_t)magnitude;
  }
  return true;
}

static bool cmp_op_from_atom(const anl_sexpr *atom, anl_cmp_op *out) {
  if (atom_is(atom, "eq")) {
    *out = ANL_CMP_EQ;
  } else if (atom_is(atom, "ne")) {
    *out = ANL_CMP_NE;
  } else if (atom_is(atom, "lt")) {
    *out = ANL_CMP_LT;
  } else if (atom_is(atom, "le")) {
    *out = ANL_CMP_LE;
  } else if (atom_is(atom, "gt")) {
    *out = ANL_CMP_GT;
  } else if (atom_is(atom, "ge")) {
    *out = ANL_CMP_GE;
  } else {
    return false;
  }
  return true;
}

static bool prepare_proof_info(anl_fn_val *fnv) {
  const anl_fn_ctx *fc = fnv->fc;
  if (fnv->temp_count > 0) {
    fnv->cmps = (anl_cmp_info *)val_alloc(fnv->validator, fnv->temp_count,
                                         sizeof(anl_cmp_info),
                                         _Alignof(anl_cmp_info));
    if (fnv->cmps == NULL) {
      return false;
    }
  }
  fnv->cmp_count = 0;

  for (size_t oi = 0; oi < fc->order_count; ++oi) {
    const anl_sexpr *block = fc->blocks[fc->order[oi]].form;
    const size_t len = block->as.list.len;
    for (size_t j = 2; j + 1 < len; ++j) {
      const anl_sexpr *instr = block->as.list.items[j];
      const anl_sexpr *op = instruction_op_form(instr);
      if (!is_list(op) || op->as.list.len == 0 ||
          !is_atom(op->as.list.items[0]) ||
          !is_form(instr, "let") || instr->as.list.len != 3 ||
          !is_temp_atom(instr->as.list.items[1])) {
        continue;
      }
      const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
      const anl_sexpr *head = items[0];
      const size_t ti = find_temp_info(fnv, instr->as.list.items[1]);
      if (ti == (size_t)-1) {
        continue;
      }
      if (atom_is(head, "const") && op->as.list.len == 3) {
        anl_sem_type *type = fnv->temps[ti].type;
        if (type != NULL && type->kind == ANL_SEM_INT && type->bits <= 64) {
          int64_t sval = 0;
          uint64_t uval = 0;
          if (parse_integer_literal(items[2], type, &sval, &uval)) {
            fnv->temps[ti].has_const = true;
            fnv->temps[ti].const_sval = sval;
            fnv->temps[ti].const_uval = uval;
          }
        }
      } else if (atom_is(head, "cmp") && op->as.list.len == 5 &&
                 is_atom(items[1])) {
        anl_cmp_op cmp_op;
        const size_t a = find_temp_info(fnv, items[3]);
        const size_t b = find_temp_info(fnv, items[4]);
        if (cmp_op_from_atom(items[1], &cmp_op) && a != (size_t)-1 &&
            b != (size_t)-1 && fnv->temps[a].type != NULL &&
            fnv->temps[a].type->kind == ANL_SEM_INT &&
            fnv->temps[a].type->bits <= 64) {
          const size_t ci = fnv->cmp_count;
          fnv->cmps[ci].op = cmp_op;
          fnv->cmps[ci].a = a;
          fnv->cmps[ci].b = b;
          fnv->cmps[ci].result_temp = ti;
          fnv->cmps[ci].type = fnv->temps[a].type;
          fnv->temps[ti].cmp_index = ci;
          fnv->cmp_count += 1;
        }
      }
    }
  }
  fnv->fact_words = (fnv->cmp_count + 63u) / 64u;
  return true;
}

static bool temp_const_info(const anl_fn_val *fnv, size_t ti,
                            bool *is_signed, int64_t *sval,
                            uint64_t *uval);

static bool ensure_place_key(anl_fn_val *fnv, const char *key, size_t len) {
  if (find_place_index(fnv, key, len) != (size_t)-1) {
    return true;
  }
  const size_t old_count = fnv->place_count;
  anl_place_info *next = (anl_place_info *)val_alloc(
      fnv->validator, old_count + 1u, sizeof(anl_place_info),
      _Alignof(anl_place_info));
  if (next == NULL) {
    return false;
  }
  for (size_t i = 0; i < old_count; ++i) {
    next[i] = fnv->places[i];
  }
  next[old_count].key = key;
  next[old_count].len = len;
  fnv->places = next;
  fnv->place_count = old_count + 1u;
  return true;
}

static bool index_source_base_key(anl_fn_val *fnv, const anl_sexpr *src,
                                  const char **out, size_t *out_len) {
  if (is_atom(src) && src->as.atom.len >= 2 && src->as.atom.data[0] == '$') {
    const size_t li = local_info_index_for_atom(fnv, src);
    if (li != (size_t)-1) {
      const anl_sem_type *type = fnv->locals[li].type;
      if (type != NULL &&
          (type->kind == ANL_SEM_SLICE ||
           type->kind == ANL_SEM_SLICE_MUT) &&
          fnv->local_origins != NULL) {
        const size_t slice_loan = fnv->local_origins[li];
        if (slice_loan < fnv->loan_count &&
            fnv->loans[slice_loan].key != NULL &&
            fnv->loans[slice_loan].key_len > 0) {
          *out = fnv->loans[slice_loan].key;
          *out_len = fnv->loans[slice_loan].key_len;
          return true;
        }
      }
    }
  }
  return place_key_copy(fnv, src, out, out_len);
}

/* Register stable per-element keys for constant-indexed index loans so a
 * second move of the same element through a later borrow is diagnosed while
 * moving a different element stays legal. */
static bool prepare_element_place_keys(anl_fn_val *fnv) {
  const anl_fn_ctx *fc = fnv->fc;
  for (size_t oi = 0; oi < fc->order_count; ++oi) {
    const anl_sexpr *block = fc->blocks[fc->order[oi]].form;
    const size_t len = block->as.list.len;
    for (size_t j = 2; j + 1 < len; ++j) {
      const anl_sexpr *instr = block->as.list.items[j];
      const anl_sexpr *op = instruction_op_form(instr);
      if (!is_list(op) || op->as.list.len != 5 ||
          !is_atom(op->as.list.items[0])) {
        continue;
      }
      const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
      const anl_sexpr *head = items[0];
      if (!atom_is(head, "index.checked.shared") &&
          !atom_is(head, "index.checked.mut") &&
          !atom_is(head, "index.proven.shared") &&
          !atom_is(head, "index.proven.mut")) {
        continue;
      }
      const size_t loan_idx = find_loan_index(fnv, items[2]);
      if (loan_idx == (size_t)-1) {
        continue;
      }
      const size_t index_ti = find_temp_info(fnv, items[4]);
      bool is_signed = false;
      int64_t sval = 0;
      uint64_t uval = 0;
      if (index_ti == (size_t)-1 ||
          !temp_const_info(fnv, index_ti, &is_signed, &sval, &uval)) {
        continue;
      }
      if (is_signed && sval < 0) {
        continue;
      }
      const uint64_t idx_val =
          is_signed ? (uint64_t)sval : uval;
      const char *base = NULL;
      size_t base_len = 0;
      if (!index_source_base_key(fnv, items[3], &base, &base_len) ||
          base == NULL || base_len == 0) {
        continue;
      }
      anl_buf buf;
      anl_buf_init(&buf);
      bool ok = anl_buf_append(&buf, "@elem:", 6u) &&
                anl_buf_append(&buf, base, base_len) &&
                anl_buf_append_byte(&buf, (unsigned char)'#');
      if (ok) {
        char num[32];
        int n = snprintf(num, sizeof(num), "%llu",
                         (unsigned long long)idx_val);
        ok = n > 0 && (size_t)n < sizeof(num) &&
             anl_buf_append(&buf, num, (size_t)n);
      }
      if (!ok) {
        anl_buf_free(&buf);
        val_oom(fnv->validator);
        return false;
      }
      char *key = (char *)anl_arena_alloc(fnv->validator->checker->arena,
                                          buf.len == 0 ? 1 : buf.len, 1);
      if (key == NULL) {
        anl_buf_free(&buf);
        val_oom(fnv->validator);
        return false;
      }
      memcpy(key, buf.data, buf.len);
      const size_t key_len = buf.len;
      anl_buf_free(&buf);
      if (!ensure_place_key(fnv, key, key_len)) {
        return false;
      }
      fnv->loans[loan_idx].elem_key = key;
      fnv->loans[loan_idx].elem_key_len = key_len;
    }
  }
  return true;
}

static bool region_escapes(anl_fn_val *fnv, const anl_sexpr *region) {
  return atom_is(region, "frame") ||
         find_region_index(fnv, region) != (size_t)-1;
}

static bool type_escapes_rec(anl_fn_val *fnv, const anl_sem_type *type,
                             const anl_named_type **visited, size_t depth) {
  if (type == NULL || depth > 16) {
    return false;
  }
  switch (type->kind) {
    case ANL_SEM_UNIT:
    case ANL_SEM_BOOL:
    case ANL_SEM_INT:
    case ANL_SEM_FLOAT:
    case ANL_SEM_STRING:
    case ANL_SEM_REGION_TOKEN:
    case ANL_SEM_VECTOR:
      return false;
    case ANL_SEM_REF:
    case ANL_SEM_REF_MUT:
    case ANL_SEM_SLICE:
    case ANL_SEM_SLICE_MUT:
      if (region_escapes(fnv, type->region)) {
        return true;
      }
      return type_escapes_rec(fnv, type->inner, visited, depth + 1);
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_RESULT:
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      return type_escapes_rec(fnv, type->inner, visited, depth + 1);
    case ANL_SEM_LIBRARY:
    case ANL_SEM_EXTERN_FN:
      return region_escapes(fnv, type->region);
    case ANL_SEM_FFI_AGG:
    case ANL_SEM_CALLBACK_FN:
    case ANL_SEM_DYN:
      return false;
    case ANL_SEM_FN:
      if (type->fn_method && type->fn_method_region != NULL &&
          region_escapes(fnv, type->fn_method_region)) {
        return true;
      }
      return false;
    case ANL_SEM_CLOSURE: {
      for (size_t i = 0; i < type->capture_count; ++i) {
        if (type->captures[i].kind == ANL_CAPTURE_BORROW ||
            type->captures[i].kind == ANL_CAPTURE_BORROW_MUT) {
          return true;
        }
        if (type_escapes_rec(fnv, type->captures[i].type, visited,
                             depth + 1)) {
          return true;
        }
      }
      return false;
    }
    case ANL_SEM_CAPTURE_ENV:
      return false;
    case ANL_SEM_ARRAY:
      return type_escapes_rec(fnv, type->element, visited, depth + 1);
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
          if (!is_form(field, "field") || field->as.list.len != 3) continue;
          anl_sem_type *field_type = NULL;
          if (anl_check_resolve_unscoped_type(fnv->validator->checker,
                                             field->as.list.items[2],
                                             &field_type) &&
              type_escapes_rec(fnv, field_type, next_visited, depth + 1)) {
            return true;
          }
        }
      } else {
        for (size_t i = 3; i < decl->as.list.len; ++i) {
          const anl_sexpr *variant = decl->as.list.items[i];
          if (!is_form(variant, "variant") || variant->as.list.len < 2)
            continue;
          for (size_t j = 2; j < variant->as.list.len; ++j) {
            const anl_sexpr *field = variant->as.list.items[j];
            if (!is_form(field, "field") || field->as.list.len != 3) continue;
            anl_sem_type *field_type = NULL;
            if (anl_check_resolve_unscoped_type(fnv->validator->checker,
                                               field->as.list.items[2],
                                               &field_type) &&
                type_escapes_rec(fnv, field_type, next_visited, depth + 1)) {
              return true;
            }
          }
        }
      }
      return false;
    }
  }
  return false;
}

static bool type_contains_escaping_region(anl_fn_val *fnv,
                                          const anl_sem_type *type) {
  const anl_named_type *visited[16] = {NULL};
  return type_escapes_rec(fnv, type, visited, 0);
}

static const anl_sexpr *type_first_borrow_region_depth(
    anl_fn_val *fnv, const anl_sem_type *type,
    const anl_named_type **visited, size_t depth) {
  if (type == NULL || depth > 16) return NULL;
  if (type->kind == ANL_SEM_CLOSURE) {
    for (size_t i = 0; i < type->capture_count; ++i) {
      if ((type->captures[i].kind == ANL_CAPTURE_BORROW ||
           type->captures[i].kind == ANL_CAPTURE_BORROW_MUT) &&
          type->captures[i].region != NULL) {
        return type->captures[i].region;
      }
      const anl_sexpr *r = type_first_borrow_region_depth(
          fnv, type->captures[i].type, visited, depth + 1);
      if (r != NULL) return r;
    }
    return NULL;
  }
  if (type->kind == ANL_SEM_ARRAY) {
    return type_first_borrow_region_depth(fnv, type->element, visited,
                                          depth + 1);
  }
  if (type->kind == ANL_SEM_OWN || type->kind == ANL_SEM_SHARED ||
      type->kind == ANL_SEM_RESULT || type->kind == ANL_SEM_REF ||
      type->kind == ANL_SEM_REF_MUT || type->kind == ANL_SEM_SLICE ||
      type->kind == ANL_SEM_SLICE_MUT) {
    return type_first_borrow_region_depth(fnv, type->inner, visited,
                                          depth + 1);
  }
  if (type->kind == ANL_SEM_NAMED) {
    const anl_named_type *named = type->named;
    if (named == NULL || named->kind == ANL_NAMED_OPAQUE ||
        !is_list(named->decl)) {
      return NULL;
    }
    for (size_t i = 0; i < depth && i < 16; ++i) {
      if (visited[i] == named) return NULL;
    }
    if (depth >= 16) return NULL;
    const anl_named_type *next_visited[16];
    for (size_t i = 0; i < depth; ++i) next_visited[i] = visited[i];
    next_visited[depth] = named;
    const anl_sexpr *decl = named->decl;
    if (named->kind == ANL_NAMED_STRUCT) {
      for (size_t i = 3; i < decl->as.list.len; ++i) {
        const anl_sexpr *field = decl->as.list.items[i];
        if (!is_form(field, "field") || field->as.list.len != 3) continue;
        anl_sem_type *ft = NULL;
        if (anl_check_resolve_unscoped_type(fnv->validator->checker,
                                            field->as.list.items[2], &ft)) {
          const anl_sexpr *r = type_first_borrow_region_depth(
              fnv, ft, next_visited, depth + 1);
          if (r != NULL) return r;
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
          if (anl_check_resolve_unscoped_type(fnv->validator->checker,
                                              field->as.list.items[2], &ft)) {
            const anl_sexpr *r = type_first_borrow_region_depth(
                fnv, ft, next_visited, depth + 1);
            if (r != NULL) return r;
          }
        }
      }
    }
  }
  return NULL;
}

static const anl_sexpr *type_first_borrow_region(anl_fn_val *fnv,
                                                 const anl_sem_type *type) {
  const anl_named_type *visited[16] = {NULL};
  return type_first_borrow_region_depth(fnv, type, visited, 0);
}

static bool check_return_region(anl_fn_val *fnv, const anl_sexpr *term) {
  if (!is_form(term, "return") || term->as.list.len != 2) {
    return true;
  }
  const anl_sexpr *value = term->as.list.items[1];
  const size_t idx = find_temp_info(fnv, value);
  if (idx == (size_t)-1 || fnv->temps[idx].type == NULL) {
    return true;
  }
  const anl_sexpr *borrow_region =
      type_first_borrow_region(fnv, fnv->temps[idx].type);
  if (borrow_region != NULL) {
    if (borrow_region->kind == ANL_SEXPR_ATOM) {
      char *msg = (char *)anl_arena_alloc(
          fnv->validator->checker->arena,
          borrow_region->as.atom.len + 64u, 1);
      if (msg == NULL) {
        val_oom(fnv->validator);
        return false;
      }
      memcpy(msg, "closure escapes captured region ", 32u);
      memcpy(msg + 32u, borrow_region->as.atom.data,
             borrow_region->as.atom.len);
      msg[32u + borrow_region->as.atom.len] = '\0';
      return val_fail(fnv->validator, value, ANL_DIAG_E_REGION_ESCAPE,
                      "REGION", msg);
    }
    return val_fail(fnv->validator, value, ANL_DIAG_E_REGION_ESCAPE,
                    "REGION", "closure escapes captured region");
  }
  if (type_contains_escaping_region(fnv, fnv->temps[idx].type)) {
    return val_fail(fnv->validator, value, ANL_DIAG_E_REGION_ESCAPE, "V8",
                    "reference to frame or dynamic region escapes by return");
  }
  if (fnv->temps[idx].frame_tainted &&
      (type_is_raw_pointer(fnv->temps[idx].type) ||
       val_type_contains_rawptr(fnv->validator, fnv->temps[idx].type))) {
    return val_fail(fnv->validator, value, ANL_DIAG_E_REGION_ESCAPE, "REGION",
                    "raw pointer to frame local cannot escape the current function");
  }
  return true;
}

static bool transfer_op(anl_fn_val *fnv, const anl_sexpr *form,
                        size_t instr_index, anl_val_state *state, bool report);

static void temp_bitset_set(uint64_t *bits, size_t index) {
  bits[index / 64] |= (uint64_t)1 << (index % 64);
}

static void temp_bitset_clear(uint64_t *bits, size_t index) {
  bits[index / 64] &= ~((uint64_t)1 << (index % 64));
}

static bool temp_bitset_test(const uint64_t *bits, size_t index) {
  return (bits[index / 64] & ((uint64_t)1 << (index % 64))) != 0;
}

static void collect_temp_tokens(anl_fn_val *fnv, const anl_sexpr *expr,
                                uint64_t *bits) {
  if (is_atom(expr)) {
    if (is_temp_atom(expr)) {
      const size_t idx = find_temp_info(fnv, expr);
      if (idx != (size_t)-1) {
        temp_bitset_set(bits, idx);
      }
    }
    return;
  }
  if (!is_list(expr)) {
    return;
  }
  for (size_t i = 0; i < expr->as.list.len; ++i) {
    collect_temp_tokens(fnv, expr->as.list.items[i], bits);
  }
}

static bool compute_temp_liveness(anl_fn_val *fnv) {
  const anl_fn_ctx *fc = fnv->fc;
  if (fnv->temp_count == 0) {
    return true;
  }
  const size_t words = (fnv->temp_count + 63u) / 64u;
  const size_t n = fc->block_count;
  const size_t total = n * words;
  fnv->live_words = words;
  fnv->block_use = (uint64_t *)val_alloc(fnv->validator, total,
                                         sizeof(uint64_t),
                                         _Alignof(uint64_t));
  fnv->block_def = (uint64_t *)val_alloc(fnv->validator, total,
                                         sizeof(uint64_t),
                                         _Alignof(uint64_t));
  fnv->live_in = (uint64_t *)val_alloc(fnv->validator, total,
                                       sizeof(uint64_t),
                                       _Alignof(uint64_t));
  fnv->live_out = (uint64_t *)val_alloc(fnv->validator, total,
                                        sizeof(uint64_t),
                                        _Alignof(uint64_t));
  if (fnv->block_use == NULL || fnv->block_def == NULL ||
      fnv->live_in == NULL || fnv->live_out == NULL) {
    return false;
  }
  memset(fnv->block_use, 0, total * sizeof(uint64_t));
  memset(fnv->block_def, 0, total * sizeof(uint64_t));
  memset(fnv->live_in, 0, total * sizeof(uint64_t));
  memset(fnv->live_out, 0, total * sizeof(uint64_t));

  for (size_t b = 0; b < n; ++b) {
    const anl_sexpr *block = fc->blocks[b].form;
    const size_t len = block->as.list.len;
    uint64_t *uses = fnv->block_use + b * words;
    uint64_t *defs = fnv->block_def + b * words;
    for (size_t j = 2; j + 1 < len; ++j) {
      const anl_sexpr *instr = block->as.list.items[j];
      const anl_sexpr *op = instruction_op_form(instr);
      collect_temp_tokens(fnv, op, uses);
      if (is_form(instr, "let") && instr->as.list.len == 3 &&
          is_temp_atom(instr->as.list.items[1])) {
        const size_t idx = find_temp_info(fnv, instr->as.list.items[1]);
        if (idx != (size_t)-1) {
          temp_bitset_set(defs, idx);
        }
      }
    }
    collect_temp_tokens(fnv, block->as.list.items[len - 1], uses);
    for (size_t w = 0; w < words; ++w) {
      uses[w] &= ~defs[w];
    }
  }

  bool changed = true;
  while (changed) {
    changed = false;
    for (size_t b = 0; b < n; ++b) {
      uint64_t *out = fnv->live_out + b * words;
      for (size_t w = 0; w < words; ++w) {
        out[w] = 0;
      }
      for (size_t to = 0; to < n; ++to) {
        if (fc->edges[b * n + to] == 0) {
          continue;
        }
        const uint64_t *succ_in = fnv->live_in + to * words;
        for (size_t w = 0; w < words; ++w) {
          out[w] |= succ_in[w];
        }
      }
      const uint64_t *uses = fnv->block_use + b * words;
      const uint64_t *defs = fnv->block_def + b * words;
      uint64_t *in = fnv->live_in + b * words;
      for (size_t w = 0; w < words; ++w) {
        uint64_t next_in = uses[w] | (out[w] & ~defs[w]);
        if (in[w] != next_in) {
          in[w] = next_in;
          changed = true;
        }
      }
    }
  }
  return true;
}

static bool temp_live_after(anl_fn_val *fnv, size_t block, size_t instr_index,
                            size_t temp_index) {
  if (fnv->temp_count == 0) {
    return false;
  }
  const anl_fn_ctx *fc = fnv->fc;
  const size_t words = fnv->live_words;
  uint64_t *live = (uint64_t *)val_alloc(fnv->validator, words,
                                         sizeof(uint64_t),
                                         _Alignof(uint64_t));
  if (live == NULL) {
    return false;
  }
  memcpy(live, fnv->live_out + block * words, words * sizeof(uint64_t));
  const anl_sexpr *block_form = fc->blocks[block].form;
  const size_t len = block_form->as.list.len;
  collect_temp_tokens(fnv, block_form->as.list.items[len - 1], live);
  for (size_t k = len - 2; k > instr_index; --k) {
    const anl_sexpr *instr = block_form->as.list.items[k];
    const anl_sexpr *op = instruction_op_form(instr);
    collect_temp_tokens(fnv, op, live);
    if (is_form(instr, "let") && instr->as.list.len == 3 &&
        is_temp_atom(instr->as.list.items[1])) {
      const size_t idx = find_temp_info(fnv, instr->as.list.items[1]);
      if (idx != (size_t)-1) {
        temp_bitset_clear(live, idx);
      }
    }
  }
  return temp_bitset_test(live, temp_index);
}

static bool fact_is_true(const anl_val_state *state, size_t cmp_index) {
  return temp_bitset_test(state->facts_true, cmp_index);
}

static void set_cmp_fact(anl_fn_val *fnv, anl_val_state *state,
                         size_t cmp_index, bool truth) {
  if (cmp_index >= fnv->cmp_count) {
    return;
  }
  uint64_t *yes = truth ? state->facts_true : state->facts_false;
  uint64_t *no = truth ? state->facts_false : state->facts_true;
  if (temp_bitset_test(no, cmp_index)) {
    temp_bitset_clear(no, cmp_index);
    temp_bitset_clear(yes, cmp_index);
  } else {
    temp_bitset_set(yes, cmp_index);
  }
}

static bool temp_const_info(const anl_fn_val *fnv, size_t ti,
                            bool *is_signed, int64_t *sval,
                            uint64_t *uval) {
  if (ti == (size_t)-1 || ti >= fnv->temp_count ||
      !fnv->temps[ti].has_const || fnv->temps[ti].type == NULL) {
    return false;
  }
  const anl_sem_type *type = fnv->temps[ti].type;
  if (type->kind != ANL_SEM_INT || type->bits > 64) {
    return false;
  }
  *is_signed = type->is_signed;
  *sval = fnv->temps[ti].const_sval;
  *uval = fnv->temps[ti].const_uval;
  return true;
}

static bool cmp_other_const(const anl_fn_val *fnv, const anl_cmp_info *ci,
                            size_t ti, bool *is_signed, int64_t *sval,
                            uint64_t *uval) {
  const size_t other = ci->a == ti ? ci->b : ci->a;
  return temp_const_info(fnv, other, is_signed, sval, uval);
}

static bool prove_less(const anl_fn_val *fnv, const anl_val_state *state,
                       size_t ti, size_t bound) {
  if (ti == (size_t)-1 || ti >= fnv->temp_count ||
      fnv->temps[ti].type == NULL ||
      fnv->temps[ti].type->kind != ANL_SEM_INT ||
      fnv->temps[ti].type->bits > 64) {
    return false;
  }
  const anl_sem_type *type = fnv->temps[ti].type;
  if (type->is_signed) {
    if (bound > (size_t)INT64_MAX) {
      return false;
    }
  }
  bool is_signed = false;
  int64_t sval = 0;
  uint64_t uval = 0;
  if (temp_const_info(fnv, ti, &is_signed, &sval, &uval)) {
    if (type->is_signed) {
      return sval < (int64_t)bound;
    }
    return uval < (uint64_t)bound;
  }
  for (size_t i = 0; i < fnv->cmp_count; ++i) {
    if (!fact_is_true(state, i) ||
        !anl_sem_type_equal(fnv->cmps[i].type, type)) {
      continue;
    }
    const anl_cmp_info *ci = &fnv->cmps[i];
    bool other_signed = false;
    int64_t other_s = 0;
    uint64_t other_u = 0;
    if (!cmp_other_const(fnv, ci, ti, &other_signed, &other_s, &other_u)) {
      continue;
    }
    if (ci->a == ti) {
      if (type->is_signed) {
        if (ci->op == ANL_CMP_LT && other_s <= (int64_t)bound) {
          return true;
        }
        if (ci->op == ANL_CMP_LE && other_s < (int64_t)bound) {
          return true;
        }
      } else {
        if (ci->op == ANL_CMP_LT && other_u <= (uint64_t)bound) {
          return true;
        }
        if (ci->op == ANL_CMP_LE && other_u < (uint64_t)bound) {
          return true;
        }
      }
    } else if (ci->b == ti) {
      if (type->is_signed) {
        if (ci->op == ANL_CMP_GT && other_s <= (int64_t)bound) {
          return true;
        }
        if (ci->op == ANL_CMP_GE && other_s < (int64_t)bound) {
          return true;
        }
      } else {
        if (ci->op == ANL_CMP_GT && other_u <= (uint64_t)bound) {
          return true;
        }
        if (ci->op == ANL_CMP_GE && other_u < (uint64_t)bound) {
          return true;
        }
      }
    }
  }
  return false;
}

static bool prove_nonnegative(const anl_fn_val *fnv,
                              const anl_val_state *state, size_t ti) {
  if (ti == (size_t)-1 || ti >= fnv->temp_count ||
      fnv->temps[ti].type == NULL ||
      fnv->temps[ti].type->kind != ANL_SEM_INT ||
      fnv->temps[ti].type->bits > 64) {
    return false;
  }
  const anl_sem_type *type = fnv->temps[ti].type;
  if (!type->is_signed) {
    return true;
  }
  bool is_signed = false;
  int64_t sval = 0;
  uint64_t uval = 0;
  if (temp_const_info(fnv, ti, &is_signed, &sval, &uval)) {
    return sval >= 0;
  }
  for (size_t i = 0; i < fnv->cmp_count; ++i) {
    if (!fact_is_true(state, i) ||
        !anl_sem_type_equal(fnv->cmps[i].type, type)) {
      continue;
    }
    const anl_cmp_info *ci = &fnv->cmps[i];
    bool other_signed = false;
    int64_t other_s = 0;
    uint64_t other_u = 0;
    if (!cmp_other_const(fnv, ci, ti, &other_signed, &other_s, &other_u)) {
      continue;
    }
    if (ci->op == ANL_CMP_GE && other_s >= 0) {
      return true;
    }
    if (ci->op == ANL_CMP_GT && other_s >= -1) {
      return true;
    }
  }
  return false;
}

static bool prove_nonzero_facts(const anl_fn_val *fnv,
                                const anl_val_state *state, size_t ti) {
  if (ti == (size_t)-1 || ti >= fnv->temp_count ||
      fnv->temps[ti].type == NULL ||
      fnv->temps[ti].type->kind != ANL_SEM_INT) {
    return false;
  }
  if (fnv->temps[ti].has_const) {
    return fnv->temps[ti].type->is_signed
               ? fnv->temps[ti].const_sval != 0
               : fnv->temps[ti].const_uval != 0;
  }
  const anl_sem_type *type = fnv->temps[ti].type;
  for (size_t i = 0; i < fnv->cmp_count; ++i) {
    if (!fact_is_true(state, i) ||
        !anl_sem_type_equal(fnv->cmps[i].type, type)) {
      continue;
    }
    const anl_cmp_info *ci = &fnv->cmps[i];
    bool other_signed = false;
    int64_t other_s = 0;
    uint64_t other_u = 0;
    if (!cmp_other_const(fnv, ci, ti, &other_signed, &other_s, &other_u)) {
      continue;
    }
    const bool other_is_zero = type->is_signed ? other_s == 0 : other_u == 0;
    if (other_is_zero &&
        (ci->op == ANL_CMP_NE || ci->op == ANL_CMP_LT || ci->op == ANL_CMP_GT)) {
      return true;
    }
  }
  return false;
}

static bool prove_not_signed_value(const anl_fn_val *fnv,
                                   const anl_val_state *state, size_t ti,
                                   int64_t value) {
  if (ti == (size_t)-1 || ti >= fnv->temp_count ||
      fnv->temps[ti].type == NULL ||
      fnv->temps[ti].type->kind != ANL_SEM_INT ||
      !fnv->temps[ti].type->is_signed) {
    return false;
  }
  const anl_sem_type *type = fnv->temps[ti].type;
  if (fnv->temps[ti].has_const) {
    return fnv->temps[ti].const_sval != value;
  }
  for (size_t i = 0; i < fnv->cmp_count; ++i) {
    if (!fact_is_true(state, i) ||
        !anl_sem_type_equal(fnv->cmps[i].type, type)) {
      continue;
    }
    const anl_cmp_info *ci = &fnv->cmps[i];
    bool other_signed = false;
    int64_t other_s = 0;
    uint64_t other_u = 0;
    if (!cmp_other_const(fnv, ci, ti, &other_signed, &other_s, &other_u)) {
      continue;
    }
    if (other_s == value &&
        (ci->op == ANL_CMP_NE || ci->op == ANL_CMP_LT || ci->op == ANL_CMP_GT)) {
      return true;
    }
    if (value < 0 && ci->a == ti && ci->op == ANL_CMP_GE && other_s >= 0) {
      return true;
    }
    if (value < 0 && ci->b == ti && ci->op == ANL_CMP_LE && other_s >= 0) {
      return true;
    }
  }
  return false;
}

static int64_t signed_min_for_bits(unsigned bits) {
  if (bits >= 64) {
    return INT64_MIN;
  }
  return -((int64_t)1 << (bits - 1u));
}

typedef struct anl_int_range {
  bool is_signed;
  int64_t slo;
  int64_t shi;
  uint64_t ulo;
  uint64_t uhi;
} anl_int_range;

static anl_cmp_op flip_cmp_op(anl_cmp_op op) {
  switch (op) {
    case ANL_CMP_LT:
      return ANL_CMP_GT;
    case ANL_CMP_LE:
      return ANL_CMP_GE;
    case ANL_CMP_GT:
      return ANL_CMP_LT;
    case ANL_CMP_GE:
      return ANL_CMP_LE;
    default:
      return op;
  }
}

static bool range_for_temp(const anl_fn_val *fnv, const anl_val_state *state,
                           const anl_sem_type *type, size_t ti,
                           anl_int_range *out) {
  if (type == NULL || type->kind != ANL_SEM_INT || type->bits > 32) {
    return false;
  }
  out->is_signed = type->is_signed;
  if (type->is_signed) {
    out->slo = -((int64_t)1 << (type->bits - 1u));
    out->shi = -out->slo - 1;
    out->ulo = 0;
    out->uhi = 0;
  } else {
    out->ulo = 0;
    out->uhi = (((uint64_t)1) << type->bits) - 1u;
    out->slo = 0;
    out->shi = 0;
  }
  bool is_signed = false;
  int64_t sval = 0;
  uint64_t uval = 0;
  if (temp_const_info(fnv, ti, &is_signed, &sval, &uval)) {
    if (type->is_signed) {
      out->slo = sval;
      out->shi = sval;
    } else {
      out->ulo = uval;
      out->uhi = uval;
    }
  }
  for (size_t i = 0; i < fnv->cmp_count; ++i) {
    if (!fact_is_true(state, i) ||
        !anl_sem_type_equal(fnv->cmps[i].type, type)) {
      continue;
    }
    const anl_cmp_info *ci = &fnv->cmps[i];
    bool other_signed = false;
    int64_t other_s = 0;
    uint64_t other_u = 0;
    if (!cmp_other_const(fnv, ci, ti, &other_signed, &other_s, &other_u)) {
      continue;
    }
    anl_cmp_op op = ci->op;
    if (ci->b == ti) {
      op = flip_cmp_op(op);
    }
    if (type->is_signed) {
      switch (op) {
        case ANL_CMP_EQ:
          if (other_s > out->slo) {
            out->slo = other_s;
          }
          if (other_s < out->shi) {
            out->shi = other_s;
          }
          break;
        case ANL_CMP_LT:
          if (other_s == INT64_MIN) {
            return false;
          }
          if (other_s - 1 < out->shi) {
            out->shi = other_s - 1;
          }
          break;
        case ANL_CMP_LE:
          if (other_s < out->shi) {
            out->shi = other_s;
          }
          break;
        case ANL_CMP_GT:
          if (other_s == INT64_MAX) {
            return false;
          }
          if (other_s + 1 > out->slo) {
            out->slo = other_s + 1;
          }
          break;
        case ANL_CMP_GE:
          if (other_s > out->slo) {
            out->slo = other_s;
          }
          break;
        default:
          break;
      }
    } else {
      switch (op) {
        case ANL_CMP_EQ:
          if (other_u > out->ulo) {
            out->ulo = other_u;
          }
          if (other_u < out->uhi) {
            out->uhi = other_u;
          }
          break;
        case ANL_CMP_LT:
          if (other_u == 0) {
            return false;
          }
          if (other_u - 1 < out->uhi) {
            out->uhi = other_u - 1;
          }
          break;
        case ANL_CMP_LE:
          if (other_u < out->uhi) {
            out->uhi = other_u;
          }
          break;
        case ANL_CMP_GT:
          if (other_u == UINT64_MAX) {
            return false;
          }
          if (other_u + 1 > out->ulo) {
            out->ulo = other_u + 1;
          }
          break;
        case ANL_CMP_GE:
          if (other_u > out->ulo) {
            out->ulo = other_u;
          }
          break;
        default:
          break;
      }
    }
  }
  if (type->is_signed ? out->slo > out->shi : out->ulo > out->uhi) {
    return false;
  }
  return true;
}

static bool prove_range_arith(const anl_fn_val *fnv,
                              const anl_val_state *state,
                              const anl_sem_type *type, const anl_sexpr *op,
                              size_t a_ti, size_t b_ti) {
  anl_int_range a;
  anl_int_range b;
  if (!range_for_temp(fnv, state, type, a_ti, &a) ||
      !range_for_temp(fnv, state, type, b_ti, &b)) {
    return false;
  }
  if (type->is_signed) {
    const int64_t min = -((int64_t)1 << (type->bits - 1u));
    const int64_t max = -min - 1;
    int64_t lo = 0;
    int64_t hi = 0;
    if (atom_is(op, "add")) {
      if ((b.shi > 0 && a.shi > INT64_MAX - b.shi) ||
          (b.slo < 0 && a.slo < INT64_MIN - b.slo)) {
        return false;
      }
      lo = a.slo + b.slo;
      hi = a.shi + b.shi;
    } else if (atom_is(op, "sub")) {
      if ((b.slo < 0 && a.shi > INT64_MAX + b.slo) ||
          (b.shi > 0 && a.slo < INT64_MIN + b.shi)) {
        return false;
      }
      lo = a.slo - b.shi;
      hi = a.shi - b.slo;
    } else if (atom_is(op, "mul")) {
      if ((a.slo == INT64_MIN && (b.slo == -1 || b.shi == -1)) ||
          (a.shi == INT64_MIN && (b.slo == -1 || b.shi == -1)) ||
          (b.slo == INT64_MIN && (a.slo == -1 || a.shi == -1)) ||
          (b.shi == INT64_MIN && (a.slo == -1 || a.shi == -1))) {
        return false;
      }
      const int64_t p1 = a.slo * b.slo;
      const int64_t p2 = a.slo * b.shi;
      const int64_t p3 = a.shi * b.slo;
      const int64_t p4 = a.shi * b.shi;
      lo = p1;
      hi = p1;
      if (p2 < lo) {
        lo = p2;
      }
      if (p2 > hi) {
        hi = p2;
      }
      if (p3 < lo) {
        lo = p3;
      }
      if (p3 > hi) {
        hi = p3;
      }
      if (p4 < lo) {
        lo = p4;
      }
      if (p4 > hi) {
        hi = p4;
      }
    } else {
      return false;
    }
    return lo >= min && hi <= max;
  }

  const uint64_t max = (((uint64_t)1) << type->bits) - 1u;
  if (atom_is(op, "add")) {
    if (a.uhi > max - b.uhi) {
      return false;
    }
    return true;
  }
  if (atom_is(op, "sub")) {
    if (a.ulo < b.uhi) {
      return false;
    }
    return true;
  }
  if (atom_is(op, "mul")) {
    if (a.uhi != 0 && b.uhi > max / a.uhi) {
      return false;
    }
    return true;
  }
  return false;
}

static bool prove_div_proven(const anl_fn_val *fnv, const anl_val_state *state,
                             const anl_sem_type *type, size_t a_ti,
                             size_t b_ti) {
  if (!prove_nonzero_facts(fnv, state, b_ti)) {
    return false;
  }
  if (!type->is_signed) {
    return true;
  }
  const int64_t min = signed_min_for_bits(type->bits);
  return prove_not_signed_value(fnv, state, b_ti, -1) ||
         prove_not_signed_value(fnv, state, a_ti, min);
}

static bool prove_arith_op(anl_fn_val *fnv, const anl_val_state *state,
                           const anl_sexpr *op, const anl_sem_type *type,
                           size_t a_ti, size_t b_ti) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  const anl_sexpr *op_atom = items[2];
  if (atom_is(op_atom, "add") || atom_is(op_atom, "sub") ||
      atom_is(op_atom, "mul")) {
    return prove_range_arith(fnv, state, type, op_atom, a_ti, b_ti);
  }
  if (atom_is(op_atom, "div") || atom_is(op_atom, "rem")) {
    return prove_div_proven(fnv, state, type, a_ti, b_ti);
  }
  return false;
}

static bool prove_shift(anl_fn_val *fnv, const anl_val_state *state,
                        const anl_sem_type *type, size_t shift_ti) {
  if (type == NULL || type->kind != ANL_SEM_INT || type->bits == 0) {
    return false;
  }
  if (type->is_signed && !prove_nonnegative(fnv, state, shift_ti)) {
    return false;
  }
  return prove_less(fnv, state, shift_ti, type->bits);
}

static bool prove_index_place(anl_fn_val *fnv, const anl_val_state *state,
                              const anl_sexpr *place, size_t index_ti) {
  anl_sem_type *place_type = NULL;
  if (!anl_check_resolve_place(fnv->fc, place, &place_type) ||
      place_type == NULL || place_type->kind != ANL_SEM_ARRAY) {
    return false;
  }
  const size_t length = place_type->length;
  const anl_sem_type *index_type = fnv->temps[index_ti].type;
  if (index_type == NULL || index_type->kind != ANL_SEM_INT ||
      index_type->bits > 64) {
    return false;
  }
  if (index_type->is_signed &&
      !prove_nonnegative(fnv, state, index_ti)) {
    return false;
  }
  return prove_less(fnv, state, index_ti, length);
}

static bool edge_bool_fact(anl_fn_val *fnv, size_t from, size_t to,
                           size_t *cmp_index, bool *truth) {
  const anl_sexpr *block = fnv->fc->blocks[from].form;
  const anl_sexpr *term = block->as.list.items[block->as.list.len - 1];
  if (!is_form(term, "switch") || term->as.list.len < 3) {
    return false;
  }
  const anl_sexpr *scrutinee = term->as.list.items[1];
  if (!is_temp_atom(scrutinee)) {
    return false;
  }
  const size_t ti = find_temp_info(fnv, scrutinee);
  if (ti == (size_t)-1 || fnv->temps[ti].cmp_index == (size_t)-1) {
    return false;
  }
  bool seen_true = false;
  bool seen_false = false;
  const anl_sexpr *target_label = fnv->fc->blocks[to].label;
  for (size_t i = 2; i < term->as.list.len; ++i) {
    const anl_sexpr *branch = term->as.list.items[i];
    if (!is_list(branch) || branch->as.list.len == 0 ||
        !is_atom(branch->as.list.items[0])) {
      continue;
    }
    const anl_sexpr **b = (const anl_sexpr **)branch->as.list.items;
    if (atom_is(b[0], "case") && branch->as.list.len == 3 &&
        atoms_equal(b[2], target_label)) {
      if (atom_is(b[1], "true")) {
        seen_true = true;
      } else if (atom_is(b[1], "false")) {
        seen_false = true;
      }
    }
  }
  if (seen_true == seen_false) {
    return false;
  }
  *cmp_index = fnv->temps[ti].cmp_index;
  *truth = seen_true;
  return true;
}

static bool val_fail_dyn_unsafe(anl_validator *val, const anl_sexpr *at,
                                const anl_sexpr *trait_name,
                                const anl_sexpr *method_name) {
  char tmp[512];
  int n = snprintf(tmp, sizeof(tmp),
                   "call to unsafe trait method %.*s.%.*s requires unsafe "
                   "context",
                   trait_name != NULL && is_atom(trait_name)
                       ? (int)trait_name->as.atom.len : 0,
                   trait_name != NULL && is_atom(trait_name)
                       ? trait_name->as.atom.data : "",
                   method_name != NULL && is_atom(method_name)
                       ? (int)method_name->as.atom.len : 0,
                   method_name != NULL && is_atom(method_name)
                       ? method_name->as.atom.data : "");
  if (n < 0) n = 0;
  if ((size_t)n >= sizeof(tmp)) n = (int)sizeof(tmp) - 1;
  char *copy = (char *)anl_arena_alloc(val->checker->arena, (size_t)n + 1u,
                                       1);
  if (copy == NULL) {
    val->oom = true;
    val->failed = true;
    return false;
  }
  memcpy(copy, tmp, (size_t)n);
  copy[n] = '\0';
  return val_fail(val, at, ANL_DIAG_E_UNSAFE_CONTEXT, "UNSAFE", copy);
}

static const anl_sexpr *form_let_temp(const anl_sexpr *form) {
  if (is_form(form, "let") && form->as.list.len == 3 &&
      is_temp_atom(form->as.list.items[1])) {
    return form->as.list.items[1];
  }
  return NULL;
}

static anl_cap_set *cap_set_for_operand_state(anl_fn_val *fnv,
                                              anl_val_state *state,
                                              const anl_sexpr *operand) {
  if (state == NULL || operand == NULL) return NULL;
  if (is_temp_atom(operand)) {
    const size_t ti = find_temp_info(fnv, operand);
    return ti != (size_t)-1 && state->temp_caps != NULL
               ? state->temp_caps[ti]
               : NULL;
  }
  const size_t li = local_index_for_place(fnv, operand);
  if (li != (size_t)-1 && state->local_caps != NULL) {
    return state->local_caps[li];
  }
  return NULL;
}

static void assign_temp_cap_set_state(anl_fn_val *fnv, anl_val_state *state,
                                      const anl_sexpr *temp,
                                      anl_cap_set *set) {
  if (state == NULL || set == NULL || temp == NULL) return;
  const size_t ti = find_temp_info(fnv, temp);
  if (ti != (size_t)-1 && state->temp_caps != NULL) {
    state->temp_caps[ti] = set;
  }
}

static anl_cap_set *cap_set_union_sets(anl_fn_val *fnv, anl_cap_set *a,
                                       anl_cap_set *b) {
  if (a == NULL) return b;
  if (b == NULL || a == b) return a;
  size_t merged[64];
  size_t count = 0u;
  for (size_t i = 0; i < a->count && count < 64u; ++i) {
    merged[count++] = a->loans[i];
  }
  for (size_t i = 0; i < b->count && count < 64u; ++i) {
    bool seen = false;
    for (size_t k = 0; k < count; ++k) {
      if (merged[k] == b->loans[i]) {
        seen = true;
        break;
      }
    }
    if (!seen) merged[count++] = b->loans[i];
  }
  if (count == a->count) return a;
  if (count == b->count) return b;
  anl_cap_set *ns = (anl_cap_set *)val_alloc(fnv->validator, 1u,
                                             sizeof(anl_cap_set),
                                             _Alignof(anl_cap_set));
  if (ns == NULL) return NULL;
  ns->count = count;
  ns->loans = (size_t *)val_alloc(fnv->validator, count, sizeof(size_t),
                                  _Alignof(size_t));
  if (ns->loans == NULL) {
    val_oom(fnv->validator);
    return NULL;
  }
  memcpy(ns->loans, merged, count * sizeof(size_t));
  return ns;
}

static bool union_local_cap_set_state(anl_fn_val *fnv, anl_val_state *state,
                                      const anl_sexpr *place,
                                      anl_cap_set *set) {
  if (state == NULL || set == NULL) return true;
  const size_t li = local_index_for_place(fnv, place);
  if (li == (size_t)-1 || state->local_caps == NULL) return true;
  anl_cap_set *old = state->local_caps[li];
  if (old == NULL) {
    state->local_caps[li] = set;
    return true;
  }
  anl_cap_set *merged = cap_set_union_sets(fnv, old, set);
  if (merged == NULL) return false;
  state->local_caps[li] = merged;
  return true;
}

static size_t cap_site_loan_index(anl_fn_val *fnv, const anl_sexpr *cap) {
  for (size_t i = 0; i < fnv->cap_site_count; ++i) {
    if (fnv->cap_sites[i].cap == cap) {
      return fnv->cap_sites[i].loan_index;
    }
  }
  return (size_t)-1;
}

static void collect_cap_loans_expr(anl_fn_val *fnv, anl_val_state *state,
                                  const anl_sexpr *expr, size_t *loans,
                                  size_t *count) {
  if (expr == NULL || *count >= 64u) return;
  if (is_temp_atom(expr)) {
    anl_cap_set *set = cap_set_for_operand_state(fnv, state, expr);
    if (set == NULL) return;
    for (size_t i = 0; i < set->count && *count < 64u; ++i) {
      bool seen = false;
      for (size_t j = 0; j < *count; ++j) {
        if (loans[j] == set->loans[i]) {
          seen = true;
          break;
        }
      }
      if (!seen) loans[(*count)++] = set->loans[i];
    }
    return;
  }
  if (!is_list(expr)) return;
  for (size_t i = 1; i < expr->as.list.len; ++i) {
    collect_cap_loans_expr(fnv, state, expr->as.list.items[i], loans, count);
  }
}

static anl_cap_set *make_cap_set(anl_validator *val, const size_t *loans,
                                 size_t count) {
  if (count == 0u) return NULL;
  anl_cap_set *set = (anl_cap_set *)val_alloc(val, 1u, sizeof(anl_cap_set),
                                              _Alignof(anl_cap_set));
  if (set == NULL) return NULL;
  set->count = count;
  set->loans = (size_t *)val_alloc(val, count, sizeof(size_t),
                                   _Alignof(size_t));
  if (set->loans == NULL) {
    val_oom(val);
    return NULL;
  }
  memcpy(set->loans, loans, count * sizeof(size_t));
  return set;
}

static void deactivate_cap_set(anl_val_state *state, anl_cap_set *set) {
  if (set == NULL || state->loans == NULL) return;
  for (size_t i = 0; i < set->count; ++i) {
    state->loans[set->loans[i]] = (uint8_t)ANL_LOAN_INACTIVE;
  }
}

static size_t root_local_for_place_index(anl_fn_val *fnv, size_t place_idx) {
  if (fnv->root_places == NULL || place_idx >= fnv->place_count) {
    return (size_t)-1;
  }
  for (size_t li = 0; li < fnv->local_count; ++li) {
    const size_t ri = fnv->root_places[li];
    if (ri >= fnv->place_count) continue;
    if (key_is_prefix(fnv->places[ri].key, fnv->places[ri].len,
                      fnv->places[place_idx].key,
                      fnv->places[place_idx].len)) {
      return li;
    }
  }
  return (size_t)-1;
}

/* Move ownership of the exclusive capture loans carried by a moved value to
 * its result temporary.  Whole-value moves always transfer every loan;
 * projection/element moves transfer only when the moved subvalue holds all
 * borrow-mut closure values of its aggregate, otherwise the split is
 * rejected rather than releasing another field's loan early. */
static bool transfer_move_cap_loans(anl_fn_val *fnv, anl_val_state *state,
                                    const anl_sexpr *operand,
                                    const anl_sexpr *rt, bool report,
                                    const anl_sexpr *at) {
  if (rt == NULL || state == NULL) return true;
  const anl_sem_type *op_type = expr_sem_type(fnv, operand);
  const size_t op_count = type_loan_closure_count(
      fnv->validator->checker, op_type, 0);
  if (op_count == 0u) return true;
  size_t li = (size_t)-1;
  if (is_list(operand) && is_form(operand, "deref")) {
    anl_deref_target target;
    if (!resolve_deref_move_target(fnv, operand, &target) ||
        target.place_index == (size_t)-1) {
      return true;
    }
    li = root_local_for_place_index(fnv, target.place_index);
  } else {
    li = local_index_for_place(fnv, operand);
  }
  if (li == (size_t)-1 || state->local_caps == NULL) return true;
  const size_t local_count = type_loan_closure_count(
      fnv->validator->checker, fnv->locals[li].type, 0);
  anl_cap_set *set = state->local_caps[li];
  if (local_count > op_count) {
    if (type_contains_borrow_mut_closure(fnv->validator->checker, op_type,
                                         0)) {
      if (report) {
        val_fail(fnv->validator, at, ANL_DIAG_UNSUPPORTED, "TYPE",
                 "moving a borrow-mut closure out of an aggregate holding "
                 "multiple borrow-mut closures is not supported in this "
                 "version");
      }
      return false;
    }
    /* Preserve legacy shared-borrow projection behavior. */
    if (set == NULL) return true;
    assign_temp_cap_set_state(fnv, state, rt, set);
    return true;
  }
  if (local_count != op_count || set == NULL) return true;
  assign_temp_cap_set_state(fnv, state, rt, set);
  state->local_caps[li] = NULL;
  return true;
}

static bool transfer_op(anl_fn_val *fnv, const anl_sexpr *form,
                        size_t instr_index, anl_val_state *state, bool report) {
  const anl_sexpr *op = instruction_op_form(form);
  if (!is_list(op) || op->as.list.len == 0 ||
      !is_atom(op->as.list.items[0])) {
    return true;
  }
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  const anl_sexpr *head = items[0];
  const size_t len = op->as.list.len;

  if (atom_is(head, "defer")) {
    for (size_t i = 1; i < len; ++i) {
      if (!transfer_op(fnv, items[i], instr_index, state, report)) {
        return false;
      }
    }
    return true;
  }

  if (atom_is(head, "copy") && len == 2u) {
    const anl_sexpr *rt = form_let_temp(form);
    if (rt != NULL) {
      assign_temp_cap_set_state(fnv, state, rt,
                                cap_set_for_operand_state(fnv, state,
                                                          items[1]));
    }
  } else if (atom_is(head, "move") && len == 2u) {
    const anl_sexpr *rt = form_let_temp(form);
    if (!transfer_move_cap_loans(fnv, state, items[1], rt, report, op)) {
      return false;
    }
  } else if (atom_is(head, "store") && len == 3u) {
    if (!union_local_cap_set_state(fnv, state, items[1],
                                   cap_set_for_operand_state(fnv, state,
                                                             items[2]))) {
      return false;
    }
  } else if (atom_is(head, "closure.make") && len == 3u) {
    const anl_sexpr *rt = form_let_temp(form);
    if (rt != NULL) {
      assign_temp_cap_set_state(fnv, state, rt,
                                cap_set_for_operand_state(fnv, state,
                                                          items[1]));
    }
  } else if (atom_is(head, "result.make-ok") && len == 2u) {
    const anl_sexpr *rt = form_let_temp(form);
    if (rt != NULL) {
      assign_temp_cap_set_state(fnv, state, rt,
                                cap_set_for_operand_state(fnv, state,
                                                          items[1]));
    }
  } else if ((atom_is(head, "make.struct") || atom_is(head, "make.enum") ||
              atom_is(head, "make.array")) && len >= 3u) {
    const anl_sexpr *rt = form_let_temp(form);
    if (rt != NULL) {
      size_t agg_loans[64];
      size_t agg_count = 0u;
      collect_cap_loans_expr(fnv, state, op, agg_loans, &agg_count);
      if (agg_count > 0u) {
        anl_cap_set *set = make_cap_set(fnv->validator, agg_loans,
                                        agg_count);
        if (set == NULL) return false;
        assign_temp_cap_set_state(fnv, state, rt, set);
      }
    }
  }

  if (report) {
    const char *unsafe_reason = ptr_op_name(head);
    if (unsafe_reason == NULL && atom_is(head, "call") && len >= 2 &&
        is_atom(items[1])) {
      anl_fn_entry *entry =
          find_function_entry(fnv->validator->checker, items[1]);
      if (entry != NULL && decl_is_unsafe_fn(entry->decl)) {
        unsafe_reason = "call to unsafe function requires unsafe context";
      }
    } else if (unsafe_reason == NULL && atom_is(head, "call.closure") &&
               len >= 2 && !instruction_is_unsafe(fnv->fc, form)) {
      const anl_sem_type *closure =
          fn_ctx_operand_type(fnv->fc, items[1]);
      if (closure != NULL && closure->kind == ANL_SEM_CLOSURE &&
          closure->fn_unsafe) {
        return val_fail(fnv->validator, form, ANL_DIAG_E_UNSAFE_CONTEXT,
                        "UNSAFE",
                        "call to unsafe closure requires unsafe context");
      }
    } else if (unsafe_reason == NULL && atom_is(head, "call.dyn.concrete") &&
               len >= 11 && atom_is(items[6], "yes") &&
               !instruction_is_unsafe(fnv->fc, form)) {
      return val_fail_dyn_unsafe(fnv->validator, form, items[1], items[2]);
    } else if (unsafe_reason == NULL &&
               (atom_is(head, "copy") || atom_is(head, "move")) && len == 2) {
      if (place_access_requires_unsafe(fnv, items[1])) {
        unsafe_reason = "pointer-containing aggregate requires unsafe context";
      }
    } else if (unsafe_reason == NULL && atom_is(head, "store") && len == 3) {
      if (place_access_requires_unsafe(fnv, items[1])) {
        unsafe_reason = "pointer-containing aggregate requires unsafe context";
      }
    } else if (unsafe_reason == NULL &&
               (atom_is(head, "make.struct") || atom_is(head, "make.enum") ||
                atom_is(head, "make.array")) && len >= 2) {
      if (make_type_requires_unsafe(fnv, items[1])) {
        unsafe_reason = "pointer-containing aggregate requires unsafe context";
      }
    }
    if (unsafe_reason != NULL && !instruction_is_unsafe(fnv->fc, form)) {
      return val_fail(fnv->validator, form, ANL_DIAG_E_UNSAFE_CONTEXT,
                      "UNSAFE", unsafe_reason);
    }
  }

  /* Phase 12(f2b2) 4e-2: propagate i64 handle provenance and enforce buffer
   * loan aliasing rules. */
  if (is_form(form, "let") && form->as.list.len == 3 &&
      is_temp_atom(form->as.list.items[1])) {
    const size_t ti = find_temp_info(fnv, form->as.list.items[1]);
    if (ti != (size_t)-1 && state->temp_prov != NULL) {
      anl_prov rp = prov_unknown();
      if (atom_is(head, "bytes.new") ||
          atom_is(head, "bytes.new_from_raw")) {
        rp = prov_fresh();
      } else if ((atom_is(head, "copy") || atom_is(head, "move")) &&
                 len == 2) {
        rp = eval_expr_prov(fnv, state, items[1]);
      } else if ((atom_is(head, "field") || atom_is(head, "get")) &&
                 len == 3) {
        (void)prov_from_field_expr(fnv, op, &rp);
      }
      state->temp_prov[ti] = rp;
    }
  }
  if (atom_is(head, "store") && len == 3 && is_atom(items[1]) &&
      items[1]->as.atom.len >= 1 && items[1]->as.atom.data[0] == '$' &&
      fnv->root_places != NULL && state->local_prov != NULL) {
    const size_t li = local_index_for_place(fnv, items[1]);
    if (li != (size_t)-1) {
      state->local_prov[li] = eval_expr_prov(fnv, state, items[2]);
    }
  }
  if (len >= 2 &&
      !check_bytes_op_buffer_loan(fnv, state, head, items[1], op, report)) {
    return false;
  }
  if (atom_is(head, "call") &&
      !check_call_buffer_args(fnv, state, items, len, op, report)) {
    return false;
  }

  if (is_form(form, "let") && form->as.list.len == 3 &&
      is_temp_atom(form->as.list.items[1])) {
    const size_t ti = find_temp_info(fnv, form->as.list.items[1]);
    if (ti != (size_t)-1) {
      if (type_is_owned_temp(fnv->temps[ti].type))
        state->temps[ti] = (uint8_t)ANL_TEMP_LIVE;
      else if (fnv->temps[ti].type != NULL &&
               fnv->temps[ti].type->kind == ANL_SEM_STRING)
        state->temps[ti] = (uint8_t)ANL_TEMP_ABSENT;
    }
  }

  if (report && (atom_is(head, "arith") || atom_is(head, "shift")) &&
      len == 6 && atom_is(items[1], "proven")) {
    const size_t a_ti = find_temp_info(fnv, items[4]);
    const size_t b_ti = find_temp_info(fnv, items[5]);
    const anl_sem_type *type =
        a_ti != (size_t)-1 ? fnv->temps[a_ti].type : NULL;
    const bool proven =
        atom_is(head, "shift")
            ? prove_shift(fnv, state, type, b_ti)
            : prove_arith_op(fnv, state, op, type, a_ti, b_ti);
    if (!proven) {
      val_fail(fnv->validator, op, ANL_DIAG_E_ARITH_PROOF_MISSING, "V13",
               "arithmetic proof obligation not discharged");
      return false;
    }
  }
  if (report && atom_is(head, "unary") && len == 5 &&
      atom_is(items[1], "neg") && atom_is(items[2], "proven")) {
    const size_t a_ti = find_temp_info(fnv, items[4]);
    const anl_sem_type *type =
        a_ti != (size_t)-1 ? fnv->temps[a_ti].type : NULL;
    bool proven = false;
    if (type != NULL && type->kind == ANL_SEM_INT && type->is_signed) {
      proven =
          prove_not_signed_value(fnv, state, a_ti,
                                 signed_min_for_bits(type->bits));
    }
    if (!proven) {
      val_fail(fnv->validator, op, ANL_DIAG_E_ARITH_PROOF_MISSING, "V13",
               "negation proof obligation not discharged");
      return false;
    }
  }

  if (!atom_is(head, "loan.end") && len >= 2) {
    if (!check_temp_uses(fnv, state, op, report)) {
      return false;
    }
  }

  if (atom_is(head, "capture.env")) {
    size_t env_loans[256];
    size_t env_loan_count = 0u;
    for (size_t i = 1; i < len; ++i) {
      const anl_sexpr *cap = items[i];
      const bool is_copy = is_form(cap, "copy");
      const bool is_move = is_form(cap, "move");
      const bool is_borrow = is_form(cap, "borrow");
      const bool is_borrow_mut = is_form(cap, "borrow-mut");
      const bool is_loan = is_borrow || is_borrow_mut;
      const size_t want = is_copy || is_move ? 2u : 3u;
      if ((!is_copy && !is_move && !is_loan) ||
          cap->as.list.len != want) {
        if (report) {
          val_fail(fnv->validator, cap, ANL_DIAG_TYPE_INVALID, "TYPE",
                   "malformed capture.env operand");
        }
        return false;
      }
      const anl_sexpr *place = cap->as.list.items[want - 1u];
      const anl_sem_type *place_type = expr_sem_type(fnv, place);
      /* S3b-g: a move capture may also take a direct local aggregate value
       * that carries exclusive cap loans for borrow-mut closures; the loan
       * set rides on the operand place and transfers to the environment
       * temporary below, ending when the outer closure is dropped or
       * consumed. */
      const bool move_cap_carrier =
          is_move && place_type != NULL &&
          (place_type->kind == ANL_SEM_CLOSURE ||
           cap_set_for_operand_state(fnv, state, place) != NULL);
      if (type_contains_borrow_mut_closure(fnv->validator->checker,
                                           place_type, 0) &&
          !move_cap_carrier) {
        if (report) {
          val_fail(fnv->validator, place, ANL_DIAG_UNSUPPORTED, "TYPE",
                   "nested closure captures of borrow-mut closures are not "
                   "supported in this version");
        }
        return false;
      }
      if (is_loan &&
          !check_new_loan_conflict(fnv, state, place, is_borrow_mut, report,
                                   op)) {
        return false;
      }
      if (!check_access_conflict(fnv, state, place, is_move, report)) {
        return false;
      }
      const size_t index = place_key_index(fnv, place);
      if (index != (size_t)-1 && !place_fully_initialized(fnv, state, index)) {
        if (report) {
          (void)require_place_initialized(fnv, place, state, index);
        }
        return false;
      }
      if (is_loan) {
        const size_t loan_idx = cap_site_loan_index(fnv, cap);
        if (loan_idx != (size_t)-1 && loan_idx < fnv->loan_count) {
          state->loans[loan_idx] = (uint8_t)ANL_LOAN_ACTIVE;
          if (env_loan_count < 256u) {
            env_loans[env_loan_count++] = loan_idx;
          }
        }
      }
      if ((is_move || is_copy) && place != NULL) {
        anl_cap_set *op_caps =
            cap_set_for_operand_state(fnv, state, place);
        if (op_caps != NULL) {
          for (size_t oi = 0; oi < op_caps->count && oi < 256u; ++oi) {
            const size_t loan = op_caps->loans[oi];
            bool seen = false;
            for (size_t ej = 0; ej < env_loan_count; ++ej) {
              if (env_loans[ej] == loan) {
                seen = true;
                break;
              }
            }
            if (!seen && env_loan_count < 256u) {
              env_loans[env_loan_count++] = loan;
            }
          }
        }
      }
      if (is_move && index != (size_t)-1) {
        place_set_subtree(fnv, state, index, ANL_PLACE_MOVED);
      }
    }
    const anl_sexpr *rt = form_let_temp(form);
    if (rt != NULL && env_loan_count > 0u) {
      anl_cap_set *set = (anl_cap_set *)val_alloc(
          fnv->validator, 1u, sizeof(anl_cap_set), _Alignof(anl_cap_set));
      if (set == NULL) return false;
      set->count = env_loan_count;
      set->loans = (size_t *)val_alloc(fnv->validator, env_loan_count,
                                       sizeof(size_t), _Alignof(size_t));
      if (set->loans == NULL) return false;
      memcpy(set->loans, env_loans, env_loan_count * sizeof(size_t));
      assign_temp_cap_set_state(fnv, state, rt, set);
    }
    return true;
  }

  if (atom_is(head, "capture.get")) {
    if (len != 3u) return true;
    const anl_sexpr *env = items[1];
    if (!is_temp_atom(env)) {
      if (!check_access_conflict(fnv, state, env, false, report)) {
        return false;
      }
      const size_t index = place_key_index(fnv, env);
      if (index != (size_t)-1 &&
          !place_fully_initialized(fnv, state, index)) {
        if (report) {
          (void)require_place_initialized(fnv, env, state, index);
        }
        return false;
      }
    }
    return true;
  }

  if (atom_is(head, "capture.set")) {
    if (len != 4u) return true;
    const anl_sexpr *env = items[1];
    if (!is_temp_atom(env)) {
      if (!check_access_conflict(fnv, state, env, false, report)) {
        return false;
      }
      const size_t index = place_key_index(fnv, env);
      if (index != (size_t)-1 &&
          !place_fully_initialized(fnv, state, index)) {
        if (report) {
          (void)require_place_initialized(fnv, env, state, index);
        }
        return false;
      }
    }
    const anl_sem_type *env_type = fn_ctx_operand_type(fnv->fc, env);
    size_t slot = 0;
    if (env_type != NULL &&
        (env_type->kind != ANL_SEM_CAPTURE_ENV ||
         !parse_nonneg_decimal_atom(items[2], &slot) ||
         slot >= env_type->capture_count)) {
      if (report) {
        val_fail(fnv->validator, op, ANL_DIAG_TYPE_INVALID, "TYPE",
                 "capture.set requires a valid capture slot");
      }
      return false;
    }
    if (env_type != NULL &&
        env_type->captures[slot].kind != ANL_CAPTURE_MOVE) {
      if (report) {
        const anl_capture_kind kind = env_type->captures[slot].kind;
        val_fail(fnv->validator, op, ANL_DIAG_TYPE_INVALID, "TYPE",
                 kind == ANL_CAPTURE_COPY
                     ? "cannot mutate copy capture"
                     : kind == ANL_CAPTURE_BORROW
                           ? "cannot mutate shared borrow capture"
                           : kind == ANL_CAPTURE_BORROW_MUT
                                 ? "cannot mutate borrow-mut capture"
                                 : "closure capture mode is not supported in "
                                   "this version");
      }
      return false;
    }
    if (!consume_temp_operand(fnv, state, items[3], report)) {
      return false;
    }
    return true;
  }

  if (atom_is(head, "closure.make")) {
    if (len != 3u) return true;
    const anl_sexpr *env = items[1];
    if (is_temp_atom(env)) {
      return consume_temp_operand(fnv, state, env, report);
    }
    if (!check_access_conflict(fnv, state, env, true, report)) return false;
    const size_t index = place_key_index(fnv, env);
    if (index != (size_t)-1) {
      if (!place_fully_initialized(fnv, state, index)) {
        if (report) {
          (void)require_place_initialized(fnv, env, state, index);
        }
        return false;
      }
      place_set_subtree(fnv, state, index, ANL_PLACE_MOVED);
    }
    return true;
  }

  if (atom_is(head, "call.closure")) {
    if (len < 2u) return true;
    const anl_sexpr *closure = items[1];
    if (!is_temp_atom(closure)) {
      bool mutating = false;
      anl_sem_type *closure_type = NULL;
      if (anl_check_resolve_place(fnv->fc, closure, &closure_type)) {
        mutating = closure_has_move_captures(closure_type);
      }
      if (!check_access_conflict(fnv, state, closure, mutating, report)) {
        return false;
      }
      const size_t index = place_key_index(fnv, closure);
      if (index == (size_t)-1) {
        if (report) {
          val_fail(fnv->validator, closure, ANL_DIAG_UNSUPPORTED, "V1",
                   "closure call through an unsupported place is not validated");
        }
        return false;
      }
      if (!place_fully_initialized(fnv, state, index)) {
        if (report) {
          (void)require_place_initialized(fnv, closure, state, index);
        }
        return false;
      }
    }
    for (size_t i = 2u; i < len; ++i) {
      if (!validator_reject_borrow_mut_container(
              fnv, items[i],
              "passing borrow-mut closures across functions is not supported "
              "in this version",
              report)) {
        return false;
      }
      if (!consume_temp_operand(fnv, state, items[i], report)) {
        return false;
      }
      deactivate_cap_set(state,
                         cap_set_for_operand_state(fnv, state, items[i]));
      if (is_temp_atom(items[i])) {
        const size_t ati = find_temp_info(fnv, items[i]);
        if (ati != (size_t)-1 && state->temp_caps != NULL) {
          state->temp_caps[ati] = NULL;
        }
      }
    }
    return true;
  }

  if (atom_is(head, "closure.drop")) {
    if (len != 2u) return true;
    const anl_sexpr *operand = items[1];
    anl_cap_set *drop_set =
        cap_set_for_operand_state(fnv, state, operand);
    deactivate_cap_set(state, drop_set);
    if (!is_temp_atom(operand)) {
      const size_t dli = local_index_for_place(fnv, operand);
      if (dli != (size_t)-1 && state->local_caps != NULL) {
        state->local_caps[dli] = NULL;
      }
    }
    if (is_temp_atom(operand)) {
      anl_sem_type *type = NULL;
      if (!anl_check_lookup_temp(fnv->fc, operand, &type)) {
        if (report) fnv->validator->failed = true;
        return false;
      }
      if (report && !drop_type_ok(fnv, operand, type)) return false;
      return consume_temp_operand(fnv, state, operand, report);
    }
    if (!check_access_conflict(fnv, state, operand, true, report)) {
      return false;
    }
    const size_t index = place_key_index(fnv, operand);
    if (index == (size_t)-1) {
      if (report) {
        val_fail(fnv->validator, operand, ANL_DIAG_UNSUPPORTED, "V4",
                 "closure drop through an unsupported place is not validated");
      }
      return false;
    }
    if (!place_fully_initialized(fnv, state, index)) {
      if (report) {
        (void)require_place_initialized(fnv, operand, state, index);
      }
      return false;
    }
    if (report) {
      anl_sem_type *type = NULL;
      if (!anl_check_resolve_place(fnv->fc, operand, &type) ||
          !drop_type_ok(fnv, operand, type)) {
        return false;
      }
    }
    place_set_subtree(fnv, state, index, ANL_PLACE_MOVED);
    return true;
  }

  if (atom_is(head, "ptr.addr")) {
    if (len == 2) {
      const size_t index = place_key_index(fnv, items[1]);
      if (index != (size_t)-1 && !place_fully_initialized(fnv, state, index)) {
        if (report) {
          (void)require_place_initialized(fnv, items[1], state, index);
        }
        return false;
      }
      set_result_temp_taint(fnv, form, true);
    }
    return true;
  }

  if (atom_is(head, "ptr.load")) {
    set_result_temp_taint(fnv, form, false);
    return true;
  }

  if (atom_is(head, "ptr.store")) {
    const bool tainted = len == 3 && temp_is_frame_tainted(fnv, items[2]);
    const anl_sem_type *vtype =
        len == 3 ? temp_type_for_taint(fnv, items[2]) : NULL;
    if (report && tainted && vtype != NULL &&
        val_type_contains_rawptr(fnv->validator, vtype)) {
      return val_fail(
          fnv->validator, op, ANL_DIAG_E_REGION_ESCAPE, "REGION",
          "raw pointer to frame local cannot escape through ptr.store");
    }
    return true;
  }

  if (atom_is(head, "ptr.offset")) {
    set_result_temp_taint(fnv, form,
                          len == 3 && temp_is_frame_tainted(fnv, items[1]));
    return true;
  }

  if (atom_is(head, "ptr.to_u64") || atom_is(head, "ptr.from_u64") ||
      atom_is(head, "ptr.null") || atom_is(head, "ptr.is_null") ||
      atom_is(head, "ptr.eq")) {
    set_result_temp_taint(fnv, form, false);
    return true;
  }

  if (atom_is(head, "copy")) {
    if (len != 2) {
      return true;
    }
    if (!check_access_conflict(fnv, state, items[1], false, report)) {
      return false;
    }
    if (!check_deref_copy_read(fnv, items[1], state, report)) {
      return false;
    }
    const size_t index = place_key_index(fnv, items[1]);
    if (index == (size_t)-1) {
      set_result_temp_taint(fnv, form, false);
      return true;
    }
    if (!place_fully_initialized(fnv, state, index)) {
      if (report) {
        (void)require_place_initialized(fnv, items[1], state, index);
      }
      return false;
    }
    const size_t li = local_index_for_place(fnv, items[1]);
    const bool tainted =
        li != (size_t)-1 && state->local_taint != NULL &&
        state->local_taint[li] != 0;
    set_result_temp_taint(fnv, form, tainted);
    return true;
  }

  if (atom_is(head, "move")) {
    if (len != 2) {
      return true;
    }
    const anl_sexpr *deref_operand = NULL;
    if (deref_place_operand(items[1], &deref_operand)) {
      (void)deref_operand;
      if (!check_deref_move(fnv, items[1], state, report, op)) {
        return false;
      }
      set_result_temp_taint(fnv, form, false);
      return true;
    }
    if (!check_access_conflict(fnv, state, items[1], true, report)) {
      return false;
    }
    const size_t index = place_key_index(fnv, items[1]);
    if (index == (size_t)-1) {
      if (report) {
        val_fail(fnv->validator, items[1], ANL_DIAG_UNSUPPORTED, "V1",
                 "move through a reference is not validated yet");
      }
      return false;
    }
    if (!place_fully_initialized(fnv, state, index)) {
      if (report) {
        (void)require_place_initialized(fnv, items[1], state, index);
      }
      return false;
    }
    const size_t li = local_index_for_place(fnv, items[1]);
    const bool tainted =
        li != (size_t)-1 && state->local_taint != NULL &&
        state->local_taint[li] != 0;
    set_result_temp_taint(fnv, form, tainted);
    place_set_subtree(fnv, state, index, ANL_PLACE_MOVED);
    return true;
  }

  if (atom_is(head, "store")) {
    if (len != 3) {
      return true;
    }
    if (!check_access_conflict(fnv, state, items[1], true, report)) {
      return false;
    }
    const size_t index = place_key_index(fnv, items[1]);
    if (index == (size_t)-1) {
      if (place_contains_deref(items[1])) {
        if (report && temp_is_frame_tainted(fnv, items[2])) {
          const anl_sem_type *vtype = temp_type_for_taint(fnv, items[2]);
          if (vtype != NULL &&
              val_type_contains_rawptr(fnv->validator, vtype)) {
            return val_fail(
                fnv->validator, op, ANL_DIAG_E_REGION_ESCAPE, "REGION",
                "raw pointer to frame local cannot escape through store");
          }
        }
        return consume_temp_operand(fnv, state, items[2], report);
      }
      if (report) {
        val_fail(fnv->validator, op, ANL_DIAG_UNSUPPORTED, "V3",
                 "store through an unsupported place is not validated");
      }
      return false;
    }
    if (!place_can_store(fnv, state, index)) {
      if (report) {
        const anl_place_state current = place_effective(fnv, state, index);
        if (current == ANL_PLACE_INIT) {
          val_fail(fnv->validator, items[1], ANL_DIAG_E_STORE_INITIALIZED, "V3",
                   "store overwrites an initialized local");
        } else if (current == ANL_PLACE_CONFLICT) {
          val_fail(fnv->validator, items[1], ANL_DIAG_E_INIT_READ, "V3",
                   "store target is initialized on only some paths");
        } else {
          val_fail(fnv->validator, items[1], ANL_DIAG_E_STORE_INITIALIZED, "V3",
                   "store overwrites an initialized subplace");
        }
      }
      return false;
    }
    if (!consume_temp_operand(fnv, state, items[2], report)) {
      return false;
    }
    const bool value_tainted = temp_is_frame_tainted(fnv, items[2]);
    if (report && value_tainted && place_contains_deref(items[1])) {
      const anl_sem_type *vtype = temp_type_for_taint(fnv, items[2]);
      if (vtype != NULL &&
          val_type_contains_rawptr(fnv->validator, vtype)) {
        return val_fail(
            fnv->validator, op, ANL_DIAG_E_REGION_ESCAPE, "REGION",
            "raw pointer to frame local cannot escape through store");
      }
    }
    const size_t li = local_index_for_place(fnv, items[1]);
    if (li != (size_t)-1 && state->local_taint != NULL) {
      if (is_atom(items[1])) {
        state->local_taint[li] = value_tainted ? 1u : 0u;
      } else if (value_tainted) {
        state->local_taint[li] = 1u;
      }
    }
    place_set_subtree(fnv, state, index, ANL_PLACE_INIT);
    return true;
  }

  if (atom_is(head, "drop")) {
    if (len != 2) {
      return true;
    }
    const anl_sexpr *operand = items[1];
    if (is_atom(operand) && operand->as.atom.len >= 2 &&
        operand->as.atom.data[0] == '%') {
      anl_sem_type *type = NULL;
      if (!anl_check_lookup_temp(fnv->fc, operand, &type)) {
        if (report) {
          fnv->validator->failed = true;
        }
        return false;
      }
      if (report && !drop_type_ok(fnv, operand, type)) {
        return false;
      }
      if (!check_handle_loan_conflict(fnv, state, operand, report, op)) {
        return false;
      }
      {
        anl_cap_set *drop_caps =
            cap_set_for_operand_state(fnv, state, operand);
        deactivate_cap_set(state, drop_caps);
        const size_t dti = find_temp_info(fnv, operand);
        if (dti != (size_t)-1 && state->temp_caps != NULL) {
          state->temp_caps[dti] = NULL;
        }
      }
      return consume_temp_operand(fnv, state, operand, report);
    }
    if (!check_access_conflict(fnv, state, operand, true, report)) {
      return false;
    }
    const size_t index = place_key_index(fnv, operand);
    if (index == (size_t)-1) {
      if (report) {
        val_fail(fnv->validator, operand, ANL_DIAG_UNSUPPORTED, "V4",
                 "drop through a reference is not validated yet");
      }
      return false;
    }
    if (!place_fully_initialized(fnv, state, index)) {
      /* Dropping a partially moved aggregate is allowed when the remaining
         state is definite (no conflicting initialization paths); it consumes
         the aggregate and drops its remaining fields. */
      const anl_place_state eff = place_effective(fnv, state, index);
      bool conflict = (eff == ANL_PLACE_CONFLICT);
      for (size_t j = 0; !conflict && j < fnv->place_count; ++j) {
        if (j != index &&
            key_is_prefix(fnv->places[index].key, fnv->places[index].len,
                          fnv->places[j].key, fnv->places[j].len) &&
            place_effective(fnv, state, j) == ANL_PLACE_CONFLICT)
          conflict = true;
      }
      if (eff != ANL_PLACE_INIT || conflict) {
        if (report) {
          (void)require_place_initialized(fnv, operand, state, index);
        }
        return false;
      }
    }
    if (report) {
      anl_sem_type *type = NULL;
      if (!anl_check_resolve_place(fnv->fc, operand, &type) ||
          !drop_type_ok(fnv, operand, type)) {
        return false;
      }
    }
    deactivate_cap_set(state,
                       cap_set_for_operand_state(fnv, state, operand));
    {
      const size_t dli = local_index_for_place(fnv, operand);
      if (dli != (size_t)-1 && state->local_caps != NULL) {
        state->local_caps[dli] = NULL;
      }
    }
    place_set_subtree(fnv, state, index, ANL_PLACE_MOVED);
    return true;
  }

  if (atom_is(head, "borrow.shared") || atom_is(head, "borrow.mut")) {
    if (len != 4) {
      return true;
    }
    if (!check_region_usable(fnv, state, items[2], report, op)) {
      return false;
    }
    const bool is_mut = atom_is(head, "borrow.mut");
    if (!check_new_loan_conflict(fnv, state, items[3], is_mut, report, op)) {
      return false;
    }
    const size_t index = place_key_index(fnv, items[3]);
    if (index != (size_t)-1 && !place_fully_initialized(fnv, state, index)) {
      if (report) {
        (void)require_place_initialized(fnv, items[3], state, index);
      }
      return false;
    }
    const size_t loan_idx = find_loan_index(fnv, items[1]);
    if (loan_idx != (size_t)-1) {
      state->loans[loan_idx] = (uint8_t)ANL_LOAN_ACTIVE;
    }
    return true;
  }

  if (atom_is(head, "reborrow.shared") || atom_is(head, "reborrow.mut") ||
      atom_is(head, "shared.borrow")) {
    if (len != 4) {
      return true;
    }
    if (!check_region_usable(fnv, state, items[2], report, op)) {
      return false;
    }
    const size_t loan_idx = find_loan_index(fnv, items[1]);
    if (loan_idx != (size_t)-1 &&
        !check_loan_key_conflict(
            fnv, state, fnv->loans[loan_idx].key,
            fnv->loans[loan_idx].key_len, fnv->loans[loan_idx].is_mut,
            fnv->loans[loan_idx].parent_loan, report, op)) {
      return false;
    }
    if (loan_idx != (size_t)-1) {
      state->loans[loan_idx] = (uint8_t)ANL_LOAN_ACTIVE;
    }
    return true;
  }

  if (atom_is(head, "loan.end")) {
    if (len != 2) {
      return true;
    }
    const size_t idx = find_loan_index(fnv, items[1]);
    if (idx == (size_t)-1) {
      if (report) {
        val_fail(fnv->validator, items[1], ANL_DIAG_UNKNOWN_NAME, "NAME",
                 "unknown loan id");
      }
      return false;
    }
    if (state->loans[idx] != (uint8_t)ANL_LOAN_ACTIVE) {
      if (report) {
        val_fail(fnv->validator, items[1], ANL_DIAG_E_LOAN_AFTER_END, "V6",
                 "loan is not active on every path");
      }
      return false;
    }
    if (report) {
      for (size_t ci = 0; ci < fnv->loan_count; ++ci) {
        if (ci != idx && fnv->loans[ci].parent_loan == idx &&
            loan_is_live(state->loans[ci])) {
          return val_fail(fnv->validator, items[1],
                          ANL_DIAG_E_LOAN_END_LIVE_REF, "V6",
                          "loan ends while a child loan is still active");
        }
      }
      for (size_t i = 0; i < fnv->temp_count; ++i) {
        if (fnv->temps[i].origin_loan == idx &&
            temp_live_after(fnv, fnv->fc->current_block, instr_index, i)) {
          return val_fail(fnv->validator, items[1],
                          ANL_DIAG_E_LOAN_END_LIVE_REF, "V6",
                          "loan ends while a derived reference is still live");
        }
      }
    }
    state->loans[idx] = (uint8_t)ANL_LOAN_INACTIVE;
    return true;
  }

  if (atom_is(head, "region.open") || atom_is(head, "region.alloc") ||
      atom_is(head, "region.close")) {
    if (atom_is(head, "region.open")) {
      if (len != 2 || !is_atom(items[1])) {
        return true;
      }
      const size_t idx = find_region_index(fnv, items[1]);
      if (idx == (size_t)-1) {
        if (report) {
          val_fail(fnv->validator, items[1], ANL_DIAG_E_REGION_CLOSE_LIVE, "V9",
                   "unknown dynamic region");
        }
        return false;
      }
      if (state->regions[idx] != (uint8_t)ANL_REGION_NOT_OPEN) {
        if (report) {
          val_fail(fnv->validator, items[1], ANL_DIAG_E_REGION_CLOSE_LIVE, "V9",
                   "region is opened more than once or on conflicting paths");
        }
        return false;
      }
      state->regions[idx] = (uint8_t)ANL_REGION_OPEN;
      return true;
    }
    if (atom_is(head, "region.alloc")) {
      if (len != 3) {
        return true;
      }
      if (!check_region_usable(fnv, state, items[1], report, items[1])) {
        return false;
      }
      return consume_temp_operand(fnv, state, items[2], report);
    }
    if (atom_is(head, "region.close")) {
      if (len != 2) {
        return true;
      }
      if (!check_region_close(fnv, state, items[1], report, op)) {
        return false;
      }
      const size_t temp_idx = find_temp_info(fnv, items[1]);
      if (temp_idx != (size_t)-1) {
        const anl_sexpr *region = fnv->temps[temp_idx].token_region;
        const size_t region_idx = find_region_index(fnv, region);
        if (report && region_idx != (size_t)-1) {
          for (size_t i = 0; i < fnv->temp_count; ++i) {
            const anl_sem_type *type = fnv->temps[i].type;
            if (type != NULL &&
                (type->kind == ANL_SEM_REF || type->kind == ANL_SEM_REF_MUT ||
                 type->kind == ANL_SEM_SLICE ||
                 type->kind == ANL_SEM_SLICE_MUT) &&
                type->region != NULL &&
                atoms_equal(type->region, region) &&
                temp_live_after(fnv, fnv->fc->current_block, instr_index, i)) {
              return val_fail(fnv->validator, items[1],
                              ANL_DIAG_E_REGION_CLOSE_LIVE, "V9",
                              "region closes while a reference is still live");
            }
          }
        }
        if (region_idx != (size_t)-1) {
          state->regions[region_idx] = (uint8_t)ANL_REGION_CLOSED;
        }
      }
      return true;
    }
  }

  if (atom_is(head, "index.checked.shared") ||
      atom_is(head, "index.checked.mut") ||
      atom_is(head, "index.proven.shared") ||
      atom_is(head, "index.proven.mut")) {
    if (len != 5) {
      return true;
    }
    if (!check_region_usable(fnv, state, items[1], report, items[1])) {
      return false;
    }
    if (report && (atom_is(head, "index.proven.shared") ||
                  atom_is(head, "index.proven.mut"))) {
      const size_t index_ti = find_temp_info(fnv, items[4]);
      if (index_ti == (size_t)-1 ||
          !prove_index_place(fnv, state, items[3], index_ti)) {
        val_fail(fnv->validator, op, ANL_DIAG_E_BOUNDS_PROOF_MISSING, "V13",
                 "bounds proof obligation not discharged");
        return false;
      }
    }
    const bool is_mut = atom_is(head, "index.checked.mut") ||
                        atom_is(head, "index.proven.mut");
    if (!check_new_loan_conflict(fnv, state, items[3], is_mut, report, op)) {
      return false;
    }
    const size_t loan_idx = find_loan_index(fnv, items[2]);
    if (loan_idx != (size_t)-1) {
      state->loans[loan_idx] = (uint8_t)ANL_LOAN_ACTIVE;
    }
    return true;
  }

  if (atom_is(head, "bytes.borrow_elem.shared") ||
      atom_is(head, "bytes.borrow_elem.mut")) {
    if (len != 6) {
      return true;
    }
    if (!check_region_usable(fnv, state, items[2], report, items[2])) {
      return false;
    }
    const size_t loan_idx = find_loan_index(fnv, items[3]);
    if (loan_idx != (size_t)-1) {
      if (!check_loan_key_conflict(
              fnv, state, fnv->loans[loan_idx].key,
              fnv->loans[loan_idx].key_len, fnv->loans[loan_idx].is_mut,
              fnv->loans[loan_idx].parent_loan, report, op)) {
        return false;
      }
      state->loans[loan_idx] = (uint8_t)ANL_LOAN_ACTIVE;
    }
    return true;
  }

  if (atom_is(head, "slice.from.shared") || atom_is(head, "slice.from.mut")) {
    if (len != 6) {
      return true;
    }
    if (!check_region_usable(fnv, state, items[1], report, items[1])) {
      return false;
    }
    const bool is_mut = atom_is(head, "slice.from.mut");
    if (!check_new_loan_conflict(fnv, state, items[3], is_mut, report, op)) {
      return false;
    }
    const size_t index = place_key_index(fnv, items[3]);
    if (index != (size_t)-1 && !place_fully_initialized(fnv, state, index)) {
      if (report) {
        (void)require_place_initialized(fnv, items[3], state, index);
      }
      return false;
    }
    const size_t loan_idx = find_loan_index(fnv, items[2]);
    if (loan_idx != (size_t)-1) {
      state->loans[loan_idx] = (uint8_t)ANL_LOAN_ACTIVE;
    }
    return true;
  }

  if (atom_is(head, "lib.open")) {
    if (len != 3 || !is_atom(items[1])) {
      return true;
    }
    const size_t region_idx = find_region_index(fnv, items[1]);
    if (region_idx == (size_t)-1) {
      if (report) {
        val_fail(fnv->validator, items[1], ANL_DIAG_E_LIBRARY_CLOSE_LIVE, "V16",
                 "unknown dynamic library region");
      }
      return false;
    }
    if (state->regions[region_idx] != (uint8_t)ANL_REGION_NOT_OPEN) {
      if (report) {
        val_fail(fnv->validator, items[1], ANL_DIAG_E_LIBRARY_CLOSE_LIVE, "V16",
                 "library region is already opened or closed");
      }
      return false;
    }
    state->regions[region_idx] = (uint8_t)ANL_REGION_OPEN;
    return true;
  }

  if (atom_is(head, "lib.symbol")) {
    if (len != 5) {
      return true;
    }
    return check_region_usable(fnv, state, items[1], report, items[1]);
  }

  if (atom_is(head, "lib.close")) {
    if (len != 2) {
      return true;
    }
    const size_t handle_idx = find_temp_info(fnv, items[1]);
    if (handle_idx == (size_t)-1 ||
        fnv->temps[handle_idx].type == NULL ||
        fnv->temps[handle_idx].type->kind != ANL_SEM_LIBRARY) {
      if (report) {
        val_fail(fnv->validator, items[1], ANL_DIAG_E_LIBRARY_CLOSE_LIVE, "V16",
                 "lib.close requires a library handle");
      }
      return false;
    }
    const anl_sexpr *region = fnv->temps[handle_idx].type->region;
    const size_t region_idx = find_region_index(fnv, region);
    if (region_idx == (size_t)-1 ||
        state->regions[region_idx] != (uint8_t)ANL_REGION_OPEN) {
      if (report) {
        val_fail(fnv->validator, items[1], ANL_DIAG_E_LIBRARY_CLOSE_LIVE, "V16",
                 "library region is not open at lib.close");
      }
      return false;
    }
    for (size_t li = 0; li < fnv->loan_count; ++li) {
      if (loan_is_live(state->loans[li]) &&
          loan_region_matches(fnv, li, region)) {
        if (report) {
          val_fail(fnv->validator, items[1], ANL_DIAG_E_REGION_CLOSE_LIVE, "V16",
                   "cannot close library while a loan in its region is active");
        }
        return false;
      }
    }
    if (report) {
      for (size_t ti = 0; ti < fnv->temp_count; ++ti) {
        const anl_sem_type *type = fnv->temps[ti].type;
        if (type != NULL && type->kind == ANL_SEM_EXTERN_FN &&
            type->region != NULL && atoms_equal(type->region, region) &&
            temp_live_after(fnv, fnv->fc->current_block, instr_index, ti)) {
          return val_fail(fnv->validator, items[1],
                          ANL_DIAG_E_LIBRARY_CLOSE_LIVE, "V16",
                          "library closes while a function pointer is still live");
        }
      }
    }
    if (!consume_temp_operand(fnv, state, items[1], report)) {
      return false;
    }
    state->regions[region_idx] = (uint8_t)ANL_REGION_CLOSED;
    return true;
  }

  if (atom_is(head, "result.take-ok") || atom_is(head, "result.take-err")) {
    if (len != 2) {
      return true;
    }
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "result.make-ok")) {
    if (len != 2) {
      return true;
    }
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "result.make-err")) {
    return true;
  }

  if (atom_is(head, "own.new") || atom_is(head, "shared.new")) {
    if (len != 2) {
      return true;
    }
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "dyn.make.concrete")) {
    if (len < 5u) {
      return true;
    }
    return consume_temp_operand(fnv, state, items[4], report);
  }
  if (atom_is(head, "method.make.concrete")) {
    if (len < 7u) {
      return true;
    }
    if (atom_is(items[4], "own") || atom_is(items[4], "capture-ref")) {
      return consume_temp_operand(fnv, state, items[6], report);
    }
    return true;
  }
  if (atom_is(head, "method.make.dyn")) {
    return true;
  }
  if (atom_is(head, "call.dyn.concrete")) {
    if (len < 11u) {
      return true;
    }
    if (atom_is(items[4], "own") &&
        !consume_temp_operand(fnv, state, items[10], report)) {
      return false;
    }
    for (size_t i = 11u; i < len; ++i) {
      if (!consume_temp_operand(fnv, state, items[i], report)) {
        return false;
      }
    }
    return true;
  }
  if (atom_is(head, "own.take") || atom_is(head, "own.drop") ||
      atom_is(head, "shared.drop")) {
    if (len != 2) {
      return true;
    }
    if (!check_handle_loan_conflict(fnv, state, items[1], report, op)) {
      return false;
    }
    return consume_temp_operand(fnv, state, items[1], report);
  }

  if (atom_is(head, "make.struct") || atom_is(head, "make.enum")) {
    const size_t start = atom_is(head, "make.struct") ? 2u : 3u;
    bool tainted = false;
    for (size_t i = start; i < len; ++i) {
      const anl_sexpr *field = items[i];
      if (is_list(field) && field->as.list.len == 3 &&
          !consume_temp_operand(fnv, state, field->as.list.items[2],
                                report)) {
        return false;
      }
      if (is_list(field) && field->as.list.len == 3 &&
          temp_is_frame_tainted(fnv, field->as.list.items[2])) {
        tainted = true;
      }
    }
    set_result_temp_taint(fnv, form, tainted);
    return true;
  }

  if (atom_is(head, "make.array")) {
    bool tainted = false;
    for (size_t i = 2; i < len; ++i) {
      if (!consume_temp_operand(fnv, state, items[i], report)) {
        return false;
      }
      if (temp_is_frame_tainted(fnv, items[i])) {
        tainted = true;
      }
    }
    set_result_temp_taint(fnv, form, tainted);
    return true;
  }

  if (atom_is(head, "call")) {
    bool arg_tainted = false;
    for (size_t i = 2; i < len; ++i) {
      if (!validator_reject_borrow_mut_container(
              fnv, items[i],
              "passing borrow-mut closures across functions is not supported "
              "in this version",
              report)) {
        return false;
      }
      if (!consume_temp_operand(fnv, state, items[i], report)) {
        return false;
      }
      deactivate_cap_set(state,
                         cap_set_for_operand_state(fnv, state, items[i]));
      if (is_temp_atom(items[i])) {
        const size_t ati = find_temp_info(fnv, items[i]);
        if (ati != (size_t)-1 && state->temp_caps != NULL) {
          state->temp_caps[ati] = NULL;
        }
      }
      if (temp_is_frame_tainted(fnv, items[i])) {
        arg_tainted = true;
      }
    }
    if (is_form(form, "let") && form->as.list.len == 3 &&
        is_temp_atom(form->as.list.items[1])) {
      const size_t ti = find_temp_info(fnv, form->as.list.items[1]);
      const bool escapes =
          ti != (size_t)-1 && arg_tainted && fnv->temps[ti].type != NULL &&
          val_type_contains_rawptr(fnv->validator, fnv->temps[ti].type);
      set_result_temp_taint(fnv, form, escapes);
    }
    return true;
  }

  if (atom_is(head, "fnref")) {
    return true;
  }

  if (atom_is(head, "call.indirect") && len >= 2) {
    if (!consume_temp_operand(fnv, state, items[1], report)) {
      return false;
    }
    for (size_t i = 2; i < len; ++i) {
      if (!validator_reject_borrow_mut_container(
              fnv, items[i],
              "passing borrow-mut closures across functions is not supported "
              "in this version",
              report)) {
        return false;
      }
      if (!consume_temp_operand(fnv, state, items[i], report)) {
        return false;
      }
      deactivate_cap_set(state,
                         cap_set_for_operand_state(fnv, state, items[i]));
      if (is_temp_atom(items[i])) {
        const size_t ati = find_temp_info(fnv, items[i]);
        if (ati != (size_t)-1 && state->temp_caps != NULL) {
          state->temp_caps[ati] = NULL;
        }
      }
    }
    return true;
  }

  if (atom_is(head, "call.extern") && len >= 3) {
    for (size_t i = 3; i < len; ++i) {
      if (!consume_temp_operand(fnv, state, items[i], report)) {
        return false;
      }
    }
    return true;
  }

  if (atom_is(head, "call.fnptr") && len >= 2) {
    for (size_t i = 2; i < len; ++i) {
      if (!consume_temp_operand(fnv, state, items[i], report)) {
        return false;
      }
    }
    return true;
  }

  if (atom_is(head, "extern.global.set") && len == 4) {
    if (report && temp_is_frame_tainted(fnv, items[3])) {
      const anl_sem_type *vtype = temp_type_for_taint(fnv, items[3]);
      if (vtype != NULL &&
          val_type_contains_rawptr(fnv->validator, vtype)) {
        return val_fail(
            fnv->validator, op, ANL_DIAG_E_REGION_ESCAPE, "REGION",
            "raw pointer to frame local cannot escape to static storage");
      }
    }
    return consume_temp_operand(fnv, state, items[3], report);
  }

  if ((atom_is(head, "str.pin") || atom_is(head, "str.pinned") ||
       atom_is(head, "str.unpin")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "str.load_u32_le_unchecked") ||
       atom_is(head, "str.load_u64_le_unchecked") ||
       atom_is(head, "str.load_u16_le_unchecked") ||
       atom_is(head, "str.byte_at_unchecked")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "str.slice_unchecked") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "str.count_digits8_unchecked") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "str.parse_digits8_unchecked") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if ((atom_is(head, "simd.sub_u8") && len == 3) ||
      (atom_is(head, "simd.add_u8") && len == 3)) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "vec.data_addr_u32") || atom_is(head, "bytes.data_addr")) &&
      len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "vec.get_u32_unchecked") && len == 3) ||
      (atom_is(head, "vec.append_u32_unchecked") && len == 3)) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "vec.set_u32_unchecked") && len == 4)) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (((atom_is(head, "vec.append_u32_4_unchecked") && len == 6) ||
       (atom_is(head, "vec.append_u32_5_unchecked") && len == 7))) {
    for (size_t k = 1; k < len; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if (atom_is(head, "vec.push_u32") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "vec.reserve_u32") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "vec.swap_u32") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "vec.pop_u32") || atom_is(head, "vec.clear_u32") ||
       atom_is(head, "vec.capacity_u32") || atom_is(head, "vec.shrink_u32") ||
       atom_is(head, "vec.to_string_u32")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "vec.append_u32_2") && len == 4) {
    for (size_t k = 1; k < 4; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if (atom_is(head, "vec.pop_u32_2") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "vec.set_u32_3") && len == 6) {
    for (size_t k = 1; k < 6; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if (atom_is(head, "vec.append_u32_5") && len == 7) {
    for (size_t k = 1; k < 7; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if (atom_is(head, "vec.set_u32_2") && len == 5) {
    for (size_t k = 1; k < 5; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if (atom_is(head, "vec.replace_u32_2") && len == 5) {
    for (size_t k = 1; k < 5; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if (atom_is(head, "vec.write_u32_5") && len == 8) {
    for (size_t k = 1; k < 8; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if (atom_is(head, "vec.exchange_u32_2") && len == 5) {
    for (size_t k = 1; k < 5; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if (atom_is(head, "vec.set_len_u32") && len == 3) {
    for (size_t k = 1; k < 3; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if (atom_is(head, "vec.append_u32_4") && len == 6) {
    for (size_t k = 1; k < 6; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if (atom_is(head, "vec.append_u32_6") && len == 8) {
    for (size_t k = 1; k < 8; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if (atom_is(head, "vec.append_str_u32") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "vec.slice_to_string_u32") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "vec.get_u32") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "vec.set_u32") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "bytes.append_u8") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "bytes.append2_u8") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if ((atom_is(head, "bytes.append_range_u8") && len == 6) ||
      (atom_is(head, "bytes.append_range2_u8") && len == 7)) {
    for (size_t k = 1; k < len; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if (atom_is(head, "bytes.append_range") && len == 5) {
    for (size_t k = 1; k < 5; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if (atom_is(head, "bytes.append_str") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "bytes.new_from_raw") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "bytes.append_raw") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "bytes.copy_to_raw") && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if ((atom_is(head, "bytes.new") || atom_is(head, "bytes.len") ||
       atom_is(head, "bytes.is_live") ||
       atom_is(head, "bytes.capacity") ||
       atom_is(head, "bytes.to_string") || atom_is(head, "bytes.take_string") || atom_is(head, "bytes.free")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "bytes.get_u8") || atom_is(head, "bytes.set_u8")) && len == 4) {
    for (size_t k = 1; k < len; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if (atom_is(head, "bytes.copy_within") && len == 5) {
    for (size_t k = 1; k < len; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if ((atom_is(head, "bytes.xor_pattern") && len == 5) ||
      (atom_is(head, "bytes.xor_pattern_unchecked") && len == 5) ||
      (atom_is(head, "bytes.copy_within_unchecked") && len == 5) ||
      (atom_is(head, "bytes.copy_from_str") && len == 6) ||
      (atom_is(head, "bytes.copy_from_str_unchecked") && len == 6) ||
      (atom_is(head, "bytes.load_u64_le") && len == 4) ||
      (atom_is(head, "bytes.store_u64_le") && len == 4) ||
      (atom_is(head, "bytes.load_u64_le_unchecked") && len == 3) ||
      (atom_is(head, "bytes.store_u64_le_unchecked") && len == 4) ||
      (atom_is(head, "bytes.load_u32_le") && len == 4) ||
      (atom_is(head, "bytes.store_u32_le") && len == 4) ||
      (atom_is(head, "bytes.slice_to_string_unchecked") && len == 4)) {
    for (size_t k = 1; k < len; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if ((atom_is(head, "bytes.slice_to_string") || atom_is(head, "bytes.as_string")) && len == 4) {
    for (size_t k = 1; k < len; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if ((atom_is(head, "bytes.truncate") || atom_is(head, "bytes.reserve") ||
       atom_is(head, "bytes.set_len")) && len == 3) {
    for (size_t k = 1; k < len; ++k)
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    return true;
  }
  if ((atom_is(head, "vec.new_u32") || atom_is(head, "vec.len_u32") || atom_is(head, "vec.free_u32")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "str.from_f64") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "file.rename") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "file.last_error") && len == 1) return true;
  if ((atom_is(head, "file.remove") || atom_is(head, "file.mkdir") ||
       atom_is(head, "file.rmdir") || atom_is(head, "file.size") ||
       atom_is(head, "args.get") || atom_is(head, "env.get") || atom_is(head, "env.has") ||
       atom_is(head, "env.unset")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "env.set") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "env.entry_at") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "env.count") && len == 1) return true;
  if (atom_is(head, "args.count") && len == 1) return true;
  if (atom_is(head, "file.chmod") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "file.symlink") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "file.walk_or") && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if ((atom_is(head, "file.kind") || atom_is(head, "file.mtime") || atom_is(head, "file.mode")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "file.list_dir_or") || atom_is(head, "file.realpath_or")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "coro.new") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "coro.new_typed") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if ((atom_is(head, "coro.free") || atom_is(head, "coro.state") ||
       atom_is(head, "coro.done") || atom_is(head, "coro.data_offset") ||
       atom_is(head, "coro.data_size")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "coro.set_state") || atom_is(head, "coro.set_done")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "coro.slot_get") || atom_is(head, "coro.slot_type") ||
       atom_is(head, "coro.slot_width") || atom_is(head, "coro.slot_align") ||
       atom_is(head, "coro.slot_offset")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "coro.slot_get_typed") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "coro.slot_set") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "coro.slot_set_typed") && len == 5) {
    if (is_atom(items[3]) && atom_is(items[3], "string"))
      return consume_temp_operand(fnv, state, items[1], report) &&
             consume_temp_operand(fnv, state, items[2], report) &&
             consume_linear_string_operand(fnv, state, items[4], report);
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if (atom_is(head, "net.udp_bind") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "net.udp_send_last") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "net.udp_recvfrom_or") && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if (atom_is(head, "net.udp_connect") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "net.resolve_or") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "net.unix_listen") || atom_is(head, "net.unix_connect")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "net.unix_accept") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "net.unix_dgram_bind") || atom_is(head, "net.unix_dgram_connect")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "net.unix_dgram_send_to") && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if (atom_is(head, "async.timer_new") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "async.timer_read") || atom_is(head, "async.timer_fd")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "async.timer_close") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "async.new") && len == 1) return true;
  if (atom_is(head, "async.add") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "async.remove") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "async.wait") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "async.ready_handle") || atom_is(head, "async.ready_events")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "async.close") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "async.wake_new") || atom_is(head, "async.wake") ||
       atom_is(head, "async.stop") || atom_is(head, "async.stopped") ||
       atom_is(head, "async.wake_close")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "sync.atomic_new_u64") ||
       atom_is(head, "sync.atomic_new_u32") ||
       atom_is(head, "sync.atomic_free")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "sync.atomic_load_u64") ||
       atom_is(head, "sync.atomic_load_u32")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "sync.atomic_store_u64") ||
       atom_is(head, "sync.atomic_store_u32") ||
       atom_is(head, "sync.atomic_add_u64") ||
       atom_is(head, "sync.atomic_add_u32") ||
       atom_is(head, "sync.atomic_sub_u64") ||
       atom_is(head, "sync.atomic_sub_u32")) && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if ((atom_is(head, "sync.atomic_cas_u64") ||
       atom_is(head, "sync.atomic_cas_u32")) && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if ((atom_is(head, "sync.mutex_new") || atom_is(head, "sync.condvar_new") ||
       atom_is(head, "sync.thread_id")) && len == 1) {
    return true;
  }
  if ((atom_is(head, "sync.mutex_free") || atom_is(head, "sync.condvar_free") ||
       atom_is(head, "sync.mutex_lock") || atom_is(head, "sync.mutex_try_lock") ||
       atom_is(head, "sync.mutex_unlock") ||
       atom_is(head, "sync.condvar_signal") ||
       atom_is(head, "sync.condvar_broadcast") ||
       atom_is(head, "sync.tls_get")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "sync.condvar_wait") || atom_is(head, "sync.tls_set")) &&
      len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "thread.spawn") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "thread.join") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "os.epoll_create") || atom_is(head, "os.eventfd_create") ||
       atom_is(head, "os.errno") || atom_is(head, "os.pipe") ||
       atom_is(head, "os.pipe_write") || atom_is(head, "os.sol_socket") ||
       atom_is(head, "os.so_reuseaddr") || atom_is(head, "os.so_reuseport") ||
       atom_is(head, "os.so_keepalive") ||
       atom_is(head, "os.ipproto_ip") || atom_is(head, "os.ip_add_membership") ||
       atom_is(head, "os.ip_drop_membership") ||
       atom_is(head, "os.ip_multicast_ttl") ||
       atom_is(head, "os.ip_multicast_loop") ||
       atom_is(head, "os.recvfrom_v4_peer_ip") ||
       atom_is(head, "os.recvfrom_v4_peer_port")) && len == 1) {
    return true;
  }
  if ((atom_is(head, "os.epoll_event_token") || atom_is(head, "os.epoll_event_events") ||
       atom_is(head, "os.eventfd_drain") || atom_is(head, "os.fd_close") ||
       atom_is(head, "os.fd_set_nonblock") || atom_is(head, "os.dup") ||
       atom_is(head, "os.set_errno")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "os.epoll_del") || atom_is(head, "os.epoll_wait") ||
       atom_is(head, "os.eventfd_signal") || atom_is(head, "os.dup2")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "os.epoll_add") || atom_is(head, "os.epoll_mod")) && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if ((atom_is(head, "os.file_open_read") || atom_is(head, "os.file_open_write") ||
       atom_is(head, "os.file_open_append") || atom_is(head, "os.file_open_rw") ||
       atom_is(head, "os.file_open_dir") || atom_is(head, "os.socket_stream") ||
       atom_is(head, "os.socket_dgram") || atom_is(head, "os.accept") ||
       atom_is(head, "os.local_port") || atom_is(head, "os.set_reuseaddr") ||
       atom_is(head, "os.socket_error") || atom_is(head, "os.fsync") ||
       atom_is(head, "os.fdatasync")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "os.file_open_exclusive") || atom_is(head, "os.ftruncate") ||
       atom_is(head, "os.truncate") || atom_is(head, "os.chmod") ||
       atom_is(head, "os.fchmod") || atom_is(head, "os.flock")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "os.pread") || atom_is(head, "os.pwrite") ||
       atom_is(head, "os.chown") || atom_is(head, "os.fchown")) && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "os.fcntl_lock") && len == 7) {
    for (size_t k = 1; k < len; ++k) {
      if (!consume_temp_operand(fnv, state, items[k], report)) return false;
    }
    return true;
  }
  if ((atom_is(head, "os.read_into") || atom_is(head, "os.write_from") ||
       atom_is(head, "os.recv_into") || atom_is(head, "os.send_from") ||
       atom_is(head, "os.recvfrom_v4_into")) && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if ((atom_is(head, "os.setsockopt") || atom_is(head, "os.sendto_v4") ||
       atom_is(head, "os.setsockopt_ip_mreq")) && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if (atom_is(head, "os.setsockopt_ip_u8") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "os.getsockopt_ip_u8") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "os.read") || atom_is(head, "os.write") || atom_is(head, "os.send") ||
       atom_is(head, "os.recv") || atom_is(head, "os.recvfrom_v4") ||
       atom_is(head, "os.listen") || atom_is(head, "os.shutdown")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "os.seek") || atom_is(head, "os.bind_v4") ||
       atom_is(head, "os.connect_v4") || atom_is(head, "os.fcntl")) && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if ((atom_is(head, "os.stat_size") || atom_is(head, "os.stat_mode") ||
       atom_is(head, "os.stat_mtime") || atom_is(head, "os.stat_kind") ||
       atom_is(head, "os.fstat_size") || atom_is(head, "os.fstat_mode") ||
       atom_is(head, "os.fstat_mtime") || atom_is(head, "os.fstat_kind") ||
       atom_is(head, "os.unlink") || atom_is(head, "os.rmdir")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "os.rename") || atom_is(head, "os.mkdir") ||
       atom_is(head, "os.symlink")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "os.io_uring_setup") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "os.io_uring_enter") ||
       atom_is(head, "os.io_uring_register")) && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if (atom_is(head, "os.mmap_shared") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "os.munmap") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "os.io_uring_init") ||
       atom_is(head, "os.io_uring_prep_nop") ||
       atom_is(head, "os.io_uring_destroy")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "os.io_uring_prep_timeout") ||
       atom_is(head, "os.io_uring_peek") ||
       atom_is(head, "os.io_uring_result") ||
       atom_is(head, "os.io_uring_user_data")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "os.io_uring_submit") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if ((atom_is(head, "os.io_uring_prep_read") ||
       atom_is(head, "os.io_uring_prep_write")) && len == 6) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report) &&
           consume_temp_operand(fnv, state, items[5], report);
  }
  if (atom_is(head, "os.io_uring_prep_poll") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "os.io_uring_prep_close") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "os.io_uring_prep_accept") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "os.io_uring_prep_connect") && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if (atom_is(head, "os.kqueue_create") && len == 1) {
    return true;
  }
  if ((atom_is(head, "os.kqueue_close") ||
       atom_is(head, "os.kqueue_event_token") ||
       atom_is(head, "os.kqueue_event_filter") ||
       atom_is(head, "os.kqueue_event_flags") ||
       atom_is(head, "os.kqueue_event_data")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "os.kqueue_user_trigger") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "os.kqueue_remove") ||
       atom_is(head, "os.kqueue_wait")) && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "os.kqueue_timer_set") && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if (atom_is(head, "os.kqueue_add") && len == 8) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report) &&
           consume_temp_operand(fnv, state, items[5], report) &&
           consume_temp_operand(fnv, state, items[6], report) &&
           consume_temp_operand(fnv, state, items[7], report);
  }
  if (atom_is(head, "os.iocp_create") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "os.iocp_associate") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "os.iocp_post") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "os.iocp_wait") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "os.iocp_event_key") ||
       atom_is(head, "os.iocp_event_bytes") ||
       atom_is(head, "os.iocp_event_status") ||
       atom_is(head, "os.iocp_event_token") ||
       atom_is(head, "os.iocp_cancel") ||
       atom_is(head, "os.iocp_close")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "os.iocp_event_fd") ||
       atom_is(head, "os.iocp_recv_data")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "os.iocp_overlapped_recv") ||
       atom_is(head, "os.iocp_overlapped_send")) && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "os.iocp_overlapped_accept") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "os.iocp_overlapped_connect") && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if (atom_is(head, "tls.listen") && len == 6) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report) &&
           consume_temp_operand(fnv, state, items[5], report);
  }
  if (atom_is(head, "tls.accept") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "str.parse_f64_or") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "time.utc_part") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "time.iso8601_utc_or") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "time.local_offset_minutes") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "tls.connect") && len == 6) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report) &&
           consume_temp_operand(fnv, state, items[5], report);
  }
  if (atom_is(head, "tls.send") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "tls.recv_or") && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if (atom_is(head, "tls.connect_ex") && len == 7) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report) &&
           consume_temp_operand(fnv, state, items[5], report) &&
           consume_temp_operand(fnv, state, items[6], report);
  }
  if (atom_is(head, "tls.listen_alpn") && len == 7) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report) &&
           consume_temp_operand(fnv, state, items[5], report) &&
           consume_temp_operand(fnv, state, items[6], report);
  }
  if ((atom_is(head, "tls.listen_add_sni") || atom_is(head, "tls.server_ctx_add_sni")) && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if ((atom_is(head, "tls.listen_set_client_ca") || atom_is(head, "tls.server_ctx_set_client_ca")) && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if ((atom_is(head, "tls.query_string") || atom_is(head, "tls.query_int")) && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if (atom_is(head, "tls.x509_parse") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "tls.x509_free") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "tls.x509_verify") && len == 7) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report) &&
           consume_temp_operand(fnv, state, items[5], report) &&
           consume_temp_operand(fnv, state, items[6], report);
  }
  if (atom_is(head, "tls.close") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "tls.connect_session") && len == 8) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report) &&
           consume_temp_operand(fnv, state, items[5], report) &&
           consume_temp_operand(fnv, state, items[6], report) &&
           consume_temp_operand(fnv, state, items[7], report);
  }
  if ((atom_is(head, "tls.client_new") && len == 5) ||
      (atom_is(head, "tls.server_ctx_new") && len == 4)) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           (len != 5 || consume_temp_operand(fnv, state, items[4], report));
  }
  if ((atom_is(head, "tls.server_ctx_free") || atom_is(head, "tls.server_new") ||
       atom_is(head, "tls.take_out") || atom_is(head, "tls.handshake_done") ||
       atom_is(head, "tls.deadline_remaining") || atom_is(head, "tls.session_ticket")) &&
      len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "tls.handshake_step") || atom_is(head, "tls.read_step") ||
       atom_is(head, "tls.write_step") || atom_is(head, "tls.session_set") ||
       atom_is(head, "tls.set_deadline")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "math.sin") || atom_is(head, "math.cos") || atom_is(head, "math.tan") ||
       atom_is(head, "math.exp") || atom_is(head, "math.log") || atom_is(head, "math.log10")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "math.atan2") || atom_is(head, "math.pow")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "net.tcp_connect") || atom_is(head, "net.tcp_listen")) && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "net.tcp_accept") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "net.send") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if ((atom_is(head, "net.local_port") || atom_is(head, "net.close") ||
       atom_is(head, "net.fd") || atom_is(head, "net.wrap_fd")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "net.recv_or") && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if ((atom_is(head, "net.wait_read") || atom_is(head, "net.wait_write")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "backend.name") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "backend.is") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "crypto.pbkdf2_sha256_hex_or") && len == 6) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report) &&
           consume_temp_operand(fnv, state, items[5], report);
  }
  if ((atom_is(head, "crypto.aes_gcm_encrypt_or") || atom_is(head, "crypto.aes_gcm_decrypt_or")) && len == 6) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report) &&
           consume_temp_operand(fnv, state, items[5], report);
  }
  if ((atom_is(head, "crypto.sha512_hex_or") || atom_is(head, "crypto.sha384_hex_or")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "crypto.hmac_sha512_hex_or") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "crypto.sha256_hex_or") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "crypto.hmac_sha256_hex_or") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "crypto.random_bytes_or") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "crypto.sha1_hex_or") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "crypto.hmac_sha1_hex_or") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if ((atom_is(head, "crypto.chacha20_poly1305_encrypt_or") ||
       atom_is(head, "crypto.chacha20_poly1305_decrypt_or")) && len == 6) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report) &&
           consume_temp_operand(fnv, state, items[5], report);
  }
  if ((atom_is(head, "crypto.hkdf_sha256_or") || atom_is(head, "crypto.hkdf_sha512_or")) && len == 6) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report) &&
           consume_temp_operand(fnv, state, items[5], report);
  }
  if (atom_is(head, "crypto.ct_equal") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "crypto.ed25519_keygen") || atom_is(head, "crypto.x25519_keygen")) && len == 1) {
    return true;
  }
  if ((atom_is(head, "crypto.ed25519_key_from_seed") || atom_is(head, "crypto.x25519_key_from_secret")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "crypto.ed25519_public_key_or") || atom_is(head, "crypto.x25519_public_key_or")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if ((atom_is(head, "crypto.ed25519_sign_or") || atom_is(head, "crypto.x25519_shared_secret_or")) && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "crypto.ed25519_verify") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if ((atom_is(head, "crypto.ed25519_free") || atom_is(head, "crypto.x25519_free")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "bytes.zeroize") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "regex.compile") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "regex.match") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "regex.match_span") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "regex.free") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "zlib.compress_or") || atom_is(head, "zlib.decompress_or") || atom_is(head, "zlib.gzip_compress_or") || atom_is(head, "zlib.gzip_decompress_or")) && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if ((atom_is(head, "bit.popcount_u32") || atom_is(head, "bit.clz_u32") ||
       atom_is(head, "bit.ctz_u32") || atom_is(head, "bit.popcount_u64") ||
       atom_is(head, "bit.clz_u64") || atom_is(head, "bit.ctz_u64")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "time.unix_s") || atom_is(head, "time.monotonic_ns") ||
      atom_is(head, "process.pid") || atom_is(head, "process.cwd")) {
    return len == 1;
  }
  if (atom_is(head, "process.run") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "process.chdir") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "process.spawn_argv") && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if ((atom_is(head, "process.result_error") ||
       atom_is(head, "process.result_exit_code") ||
       atom_is(head, "process.result_signal") ||
       atom_is(head, "process.result_stdout") ||
       atom_is(head, "process.result_stderr") ||
       atom_is(head, "process.result_free")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "process.spawn_child") && len == 5) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report) &&
           consume_temp_operand(fnv, state, items[4], report);
  }
  if ((atom_is(head, "process.child_info") ||
       atom_is(head, "process.child_wait") ||
       atom_is(head, "process.kill_pid") ||
       atom_is(head, "process.signal_set") ||
       atom_is(head, "process.child_close_io")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "process.child_free") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "process.child_write") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "time.sleep_ms") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "file.open") || atom_is(head, "file.read") ||
       atom_is(head, "file.write") || atom_is(head, "file.write_all") ||
       atom_is(head, "file.append_all") || atom_is(head, "file.seek")) && len >= 2) {
    for (size_t i = 1; i < len; ++i) {
      if (!consume_temp_operand(fnv, state, items[i], report)) return false;
    }
    return true;
  }
  if ((atom_is(head, "file.flush") || atom_is(head, "file.close") ||
       atom_is(head, "file.read_all") || atom_is(head, "file.exists") ||
       atom_is(head, "stdin.read")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "stdin.read_line") || atom_is(head, "stdin.read_all")) && len == 1) {
    return true;
  }
  if ((atom_is(head, "slice.rotate_left_u32") || atom_is(head, "slice.rotate_right_u32")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "slice.swap_u32") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if ((atom_is(head, "slice.reverse_u32") || atom_is(head, "slice.sort_u32")) && len == 2)
    return consume_temp_operand(fnv, state, items[1], report);
  if (atom_is(head, "slice.fill_u32") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "slice.set_u32") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "slice.copy_u32") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "ffi.make")) {
    for (size_t i = 3; i < len; ++i) {
      const anl_sexpr *field = items[i];
      if (is_list(field) && field->as.list.len == 3 &&
          !consume_temp_operand(fnv, state, field->as.list.items[2],
                                report)) {
        return false;
      }
    }
    return true;
  }

  return true;
}

static bool transfer_block(anl_fn_val *fnv, size_t block_index,
                           anl_val_state *state, bool report) {
  const anl_sexpr *block = fnv->fc->blocks[block_index].form;
  const size_t len = block->as.list.len;
  for (size_t j = 2; j + 1 < len; ++j) {
    if (!transfer_op(fnv, block->as.list.items[j], j, state, report)) {
      return false;
    }
  }
  return true;
}

static anl_val_state *state_alloc(anl_fn_val *fnv) {
  anl_val_state *state = (anl_val_state *)val_alloc(
      fnv->validator, 1, sizeof(anl_val_state), _Alignof(anl_val_state));
  if (state == NULL) {
    return NULL;
  }
  memset(state, 0, sizeof(*state));
  if (fnv->place_count > 0) {
    state->places = (anl_place_state *)val_alloc(
        fnv->validator, fnv->place_count, sizeof(anl_place_state),
        _Alignof(anl_place_state));
  }
  if (fnv->loan_count > 0) {
    state->loans = (uint8_t *)val_alloc(fnv->validator, fnv->loan_count, 1, 1);
  }
  if (fnv->region_count > 0) {
    state->regions =
        (uint8_t *)val_alloc(fnv->validator, fnv->region_count, 1, 1);
  }
  if (fnv->temp_count > 0) {
    state->temps =
        (uint8_t *)val_alloc(fnv->validator, fnv->temp_count, 1, 1);
  }
  if (fnv->local_count > 0) {
    state->local_taint =
        (uint8_t *)val_alloc(fnv->validator, fnv->local_count, 1, 1);
  }
  if (fnv->temp_count > 0) {
    state->temp_prov = (anl_prov *)val_alloc(
        fnv->validator, fnv->temp_count, sizeof(anl_prov),
        _Alignof(anl_prov));
  }
  if (fnv->local_count > 0) {
    state->local_prov = (anl_prov *)val_alloc(
        fnv->validator, fnv->local_count, sizeof(anl_prov),
        _Alignof(anl_prov));
  }
  if (fnv->fact_words > 0) {
    state->facts_true = (uint64_t *)val_alloc(
        fnv->validator, fnv->fact_words, sizeof(uint64_t),
        _Alignof(uint64_t));
    state->facts_false = (uint64_t *)val_alloc(
        fnv->validator, fnv->fact_words, sizeof(uint64_t),
        _Alignof(uint64_t));
  }
  if (fnv->local_count > 0) {
    state->local_caps = (anl_cap_set **)val_alloc(
        fnv->validator, fnv->local_count, sizeof(anl_cap_set *),
        _Alignof(anl_cap_set *));
  }
  if (fnv->temp_count > 0) {
    state->temp_caps = (anl_cap_set **)val_alloc(
        fnv->validator, fnv->temp_count, sizeof(anl_cap_set *),
        _Alignof(anl_cap_set *));
  }
  if ((fnv->place_count > 0 && state->places == NULL) ||
      (fnv->loan_count > 0 && state->loans == NULL) ||
      (fnv->region_count > 0 && state->regions == NULL) ||
      (fnv->temp_count > 0 && state->temps == NULL) ||
      (fnv->local_count > 0 && state->local_taint == NULL) ||
      (fnv->temp_count > 0 && state->temp_prov == NULL) ||
      (fnv->local_count > 0 && state->local_prov == NULL) ||
      (fnv->local_count > 0 && state->local_caps == NULL) ||
      (fnv->temp_count > 0 && state->temp_caps == NULL) ||
      (fnv->fact_words > 0 &&
       (state->facts_true == NULL || state->facts_false == NULL))) {
    return NULL;
  }
  if (fnv->local_count > 0) {
    memset(state->local_caps, 0,
           fnv->local_count * sizeof(anl_cap_set *));
  }
  if (fnv->temp_count > 0) {
    memset(state->temp_caps, 0,
           fnv->temp_count * sizeof(anl_cap_set *));
  }
  for (size_t i = 0; i < fnv->temp_count; ++i) {
    state->temp_prov[i] = prov_unknown();
  }
  for (size_t i = 0; i < fnv->local_count; ++i) {
    state->local_prov[i] = prov_unknown();
  }
  return state;
}

static anl_val_state *state_copy(anl_fn_val *fnv, const anl_val_state *source) {
  anl_val_state *copy = state_alloc(fnv);
  if (copy == NULL) {
    return NULL;
  }
  if (fnv->place_count > 0) {
    memcpy(copy->places, source->places,
           fnv->place_count * sizeof(anl_place_state));
  }
  if (fnv->loan_count > 0) {
    memcpy(copy->loans, source->loans, fnv->loan_count);
  }
  if (fnv->region_count > 0) {
    memcpy(copy->regions, source->regions, fnv->region_count);
  }
  if (fnv->temp_count > 0) {
    memcpy(copy->temps, source->temps, fnv->temp_count);
  }
  if (fnv->local_count > 0) {
    memcpy(copy->local_taint, source->local_taint, fnv->local_count);
  }
  if (fnv->temp_count > 0) {
    memcpy(copy->temp_prov, source->temp_prov,
           fnv->temp_count * sizeof(anl_prov));
  }
  if (fnv->local_count > 0) {
    memcpy(copy->local_prov, source->local_prov,
           fnv->local_count * sizeof(anl_prov));
  }
  if (fnv->fact_words > 0) {
    memcpy(copy->facts_true, source->facts_true,
           fnv->fact_words * sizeof(uint64_t));
    memcpy(copy->facts_false, source->facts_false,
           fnv->fact_words * sizeof(uint64_t));
  }
  if (fnv->local_count > 0) {
    memcpy(copy->local_caps, source->local_caps,
           fnv->local_count * sizeof(anl_cap_set *));
  }
  if (fnv->temp_count > 0) {
    memcpy(copy->temp_caps, source->temp_caps,
           fnv->temp_count * sizeof(anl_cap_set *));
  }
  return copy;
}

static bool state_join_into(anl_fn_val *const fnv, anl_val_state *destination,
                            const anl_val_state *source) {
  bool changed = false;
  if (fnv->place_count > 0) {
    uint8_t *joined = (uint8_t *)val_alloc(fnv->validator, fnv->place_count,
                                           1, 1);
    if (joined == NULL) {
      return false;
    }
    for (size_t i = 0; i < fnv->place_count; ++i) {
      anl_place_state a = place_effective(fnv, destination, i);
      anl_place_state b = place_effective(fnv, source, i);
      if (a == b) joined[i] = (uint8_t)a;
      else if ((a == ANL_PLACE_UNINIT && b == ANL_PLACE_MOVED) ||
               (a == ANL_PLACE_MOVED && b == ANL_PLACE_UNINIT))
        joined[i] = (uint8_t)ANL_PLACE_MOVED;
      else if (place_key_is_synthetic_move(fnv->places[i].key,
                                           fnv->places[i].len) &&
               (a == ANL_PLACE_MOVED || b == ANL_PLACE_MOVED))
        joined[i] = (uint8_t)ANL_PLACE_MOVED;
      else joined[i] = (uint8_t)ANL_PLACE_CONFLICT;
    }
    for (size_t i = 0; i < fnv->place_count; ++i) {
      if (destination->places[i] != joined[i]) {
        destination->places[i] = joined[i];
        changed = true;
      }
    }
  }
  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (destination->loans[i] == source->loans[i]) {
      continue;
    }
    if (destination->loans[i] != (uint8_t)ANL_LOAN_MAYBE) {
      destination->loans[i] = (uint8_t)ANL_LOAN_MAYBE;
      changed = true;
    }
  }
  for (size_t i = 0; i < fnv->region_count; ++i) {
    if (destination->regions[i] != source->regions[i]) {
      destination->regions[i] = (uint8_t)ANL_REGION_CONFLICT;
      changed = true;
    }
  }
  for (size_t i = 0; i < fnv->temp_count; ++i) {
    uint8_t a = destination->temps[i];
    uint8_t b = source->temps[i];
    if (a == b) {
      continue;
    }
    uint8_t joined = (uint8_t)ANL_TEMP_MAYBE;
    const bool a_live = a == (uint8_t)ANL_TEMP_LIVE || a == (uint8_t)ANL_TEMP_MAYBE;
    const bool b_live = b == (uint8_t)ANL_TEMP_LIVE || b == (uint8_t)ANL_TEMP_MAYBE;
    if (!a_live && !b_live) {
      joined = (a == (uint8_t)ANL_TEMP_CONSUMED ||
                b == (uint8_t)ANL_TEMP_CONSUMED)
                   ? (uint8_t)ANL_TEMP_CONSUMED
                   : (uint8_t)ANL_TEMP_ABSENT;
    }
    if (destination->temps[i] != joined) {
      destination->temps[i] = joined;
      changed = true;
    }
  }
  for (size_t i = 0; i < fnv->local_count; ++i) {
    uint8_t joined = destination->local_taint[i] | source->local_taint[i];
    if (destination->local_taint[i] != joined) {
      destination->local_taint[i] = joined;
      changed = true;
    }
    if (fnv->local_cap_loans != NULL && destination->local_caps != NULL &&
        source->local_caps != NULL) {
      anl_cap_set *merged = cap_set_union_sets(
          fnv, destination->local_caps[i], source->local_caps[i]);
      if (merged != destination->local_caps[i]) {
        destination->local_caps[i] = merged;
        changed = true;
      }
    }
  }
  for (size_t i = 0; i < fnv->temp_count; ++i) {
    if (destination->temp_caps != NULL && source->temp_caps != NULL) {
      anl_cap_set *merged = cap_set_union_sets(
          fnv, destination->temp_caps[i], source->temp_caps[i]);
      if (merged != destination->temp_caps[i]) {
        destination->temp_caps[i] = merged;
        changed = true;
      }
    }
  }
  for (size_t i = 0; i < fnv->temp_count; ++i) {
    anl_prov joined =
        prov_join(destination->temp_prov[i], source->temp_prov[i]);
    if (destination->temp_prov[i].kind != joined.kind ||
        destination->temp_prov[i].key != joined.key ||
        destination->temp_prov[i].key_len != joined.key_len) {
      destination->temp_prov[i] = joined;
      changed = true;
    }
  }
  for (size_t i = 0; i < fnv->local_count; ++i) {
    anl_prov joined =
        prov_join(destination->local_prov[i], source->local_prov[i]);
    if (destination->local_prov[i].kind != joined.kind ||
        destination->local_prov[i].key != joined.key ||
        destination->local_prov[i].key_len != joined.key_len) {
      destination->local_prov[i] = joined;
      changed = true;
    }
  }
  for (size_t w = 0; w < fnv->fact_words; ++w) {
    uint64_t next_true = destination->facts_true[w] & source->facts_true[w];
    uint64_t next_false = destination->facts_false[w] & source->facts_false[w];
    if (destination->facts_true[w] != next_true ||
        destination->facts_false[w] != next_false) {
      destination->facts_true[w] = next_true;
      destination->facts_false[w] = next_false;
      changed = true;
    }
  }
  return changed;
}

static bool region_is_formal_param(const anl_fn_ctx *fc,
                                   const anl_sexpr *region) {
  if (fc == NULL || fc->regions_form == NULL || region == NULL) {
    return false;
  }
  for (size_t i = 1; i < fc->regions_form->as.list.len; ++i) {
    if (atoms_equal(fc->regions_form->as.list.items[i], region)) {
      return true;
    }
  }
  return false;
}

static bool cleanup_ok(anl_fn_val *fnv, const anl_sexpr *term,
                       const anl_val_state *state) {
  (void)term;
  for (size_t i = 0; i < fnv->local_count; ++i) {
    if (!anl_sem_type_requires_consumption(fnv->locals[i].type)) {
      continue;
    }
    if (fnv->root_places == NULL) {
      continue;
    }
    const size_t root = fnv->root_places[i];
    const anl_place_state root_state = place_effective(fnv, state, root);
    if (root_state == ANL_PLACE_INIT || root_state == ANL_PLACE_CONFLICT) {
      return val_fail(fnv->validator, fnv->locals[i].name,
                      ANL_DIAG_E_UNCONSUMED_VALUE, "V4",
                      "owned local is not consumed before return");
    }
  }
  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (loan_is_live(state->loans[i]) &&
        !region_is_formal_param(fnv->fc, fnv->loans[i].region)) {
      return val_fail(fnv->validator, fnv->fc->fn, ANL_DIAG_E_LOAN_END_LIVE_REF,
                      "V6", "loan is still active at return");
    }
  }
  for (size_t i = 0; i < fnv->region_count; ++i) {
    uint8_t status = state->regions[i];
    if (status == (uint8_t)ANL_REGION_OPEN ||
        status == (uint8_t)ANL_REGION_CONFLICT) {
      return val_fail(fnv->validator, fnv->regions[i].name,
                      ANL_DIAG_E_UNCONSUMED_VALUE, "V15",
                      "dynamic region is not closed before return");
    }
  }
  for (size_t i = 0; i < fnv->temp_count; ++i) {
    if (!type_is_owned_temp(fnv->temps[i].type)) {
      continue;
    }
    const uint8_t status = state->temps[i];
    if (status == (uint8_t)ANL_TEMP_LIVE || status == (uint8_t)ANL_TEMP_MAYBE) {
      return val_fail(fnv->validator, fnv->temps[i].name,
                      ANL_DIAG_E_UNCONSUMED_VALUE, "V4",
                      "owned temporary is not consumed before return");
    }
  }
  return true;
}

static anl_val_state *initial_state(anl_fn_val *fnv) {
  anl_val_state *state = state_alloc(fnv);
  if (state == NULL) {
    return NULL;
  }
  if (fnv->place_count > 0) {
    memset(state->places, (int)ANL_PLACE_INHERIT,
           fnv->place_count * sizeof(anl_place_state));
    for (size_t i = 0; i < fnv->place_count; ++i) {
      if (place_key_is_synthetic_move(fnv->places[i].key,
                                      fnv->places[i].len)) {
        state->places[i] = (uint8_t)ANL_PLACE_INIT;
      }
    }
    for (size_t i = 0; i < fnv->local_count; ++i) {
      const size_t root = fnv->root_places[i];
      state->places[root] =
          fnv->locals[i].is_param ? (uint8_t)ANL_PLACE_INIT
                                  : (uint8_t)ANL_PLACE_UNINIT;
    }
  }
  if (fnv->loan_count > 0) {
    memset(state->loans, (int)ANL_LOAN_INACTIVE, fnv->loan_count);
  }
  if (fnv->region_count > 0) {
    memset(state->regions, (int)ANL_REGION_NOT_OPEN, fnv->region_count);
  }
  if (fnv->temp_count > 0) {
    memset(state->temps, (int)ANL_TEMP_ABSENT, fnv->temp_count);
  }
  if (fnv->local_count > 0) {
    memset(state->local_taint, 0, fnv->local_count);
  }
  if (fnv->fact_words > 0) {
    memset(state->facts_true, 0, fnv->fact_words * sizeof(uint64_t));
    memset(state->facts_false, 0, fnv->fact_words * sizeof(uint64_t));
  }
  return state;
}

static bool build_fn_infos(anl_validator *val, anl_fn_ctx *fc,
                           anl_fn_val *fnv) {
  fnv->validator = val;
  fnv->fc = fc;

  size_t count = 0;
  for (const anl_local_binding *l = fc->locals; l != NULL; l = l->next) {
    count += 1;
  }
  fnv->local_count = count;
  if (count > 0) {
    fnv->locals = (anl_val_local *)val_alloc(val, count, sizeof(anl_val_local),
                                            _Alignof(anl_val_local));
    if (fnv->locals == NULL) {
      return false;
    }
  }
  size_t idx = 0;
  for (const anl_local_binding *l = fc->locals; l != NULL; l = l->next) {
    fnv->locals[idx].name = l->name;
    fnv->locals[idx].type = l->type;
    fnv->locals[idx].is_param = l->is_param;
    idx += 1;
  }

  count = 0;
  for (const anl_loan_binding *loan = fc->loans; loan != NULL;
       loan = loan->next) {
    count += 1;
  }
  const size_t base_loan_count = count;
  size_t cap_site_count = 0u;
  for (size_t oi = 0; oi < fc->order_count; ++oi) {
    const anl_sexpr *block = fc->blocks[fc->order[oi]].form;
    for (size_t j = 2; j + 1 < block->as.list.len; ++j) {
      const anl_sexpr *op = instruction_op_form(block->as.list.items[j]);
      if (!is_form(op, "capture.env")) continue;
      for (size_t k = 1; k < op->as.list.len; ++k) {
        if (is_form(op->as.list.items[k], "borrow") ||
            is_form(op->as.list.items[k], "borrow-mut")) {
          cap_site_count += 1u;
        }
      }
    }
  }
  fnv->cap_site_count = cap_site_count;
  if (cap_site_count > 0u) {
    fnv->cap_sites = (void *)val_alloc(val, cap_site_count,
                                       sizeof(*fnv->cap_sites),
                                       _Alignof(void *));
    if (fnv->cap_sites == NULL) return false;
  }
  fnv->loan_count = base_loan_count + cap_site_count;
  if (fnv->loan_count > 0) {
    fnv->loans = (anl_loan_info *)val_alloc(val, fnv->loan_count,
                                           sizeof(anl_loan_info),
                                           _Alignof(anl_loan_info));
    if (fnv->loans == NULL) {
      return false;
    }
    memset(fnv->loans, 0, fnv->loan_count * sizeof(anl_loan_info));
    idx = 0;
    for (const anl_loan_binding *loan = fc->loans; loan != NULL;
         loan = loan->next) {
      fnv->loans[idx].id = loan->name;
      fnv->loans[idx].key = "";
      fnv->loans[idx].parent_loan = (size_t)-1;
      idx += 1;
    }
    size_t si = 0u;
    for (size_t oi = 0; oi < fc->order_count; ++oi) {
      const anl_sexpr *block = fc->blocks[fc->order[oi]].form;
      for (size_t j = 2; j + 1 < block->as.list.len; ++j) {
        const anl_sexpr *op = instruction_op_form(block->as.list.items[j]);
        if (!is_form(op, "capture.env")) continue;
        for (size_t k = 1; k < op->as.list.len; ++k) {
          const anl_sexpr *cap = op->as.list.items[k];
          if (!is_form(cap, "borrow") && !is_form(cap, "borrow-mut")) continue;
          fnv->cap_sites[si].cap = cap;
          fnv->cap_sites[si].loan_index = base_loan_count + si;
          fnv->loans[base_loan_count + si].parent_loan = (size_t)-1;
          si += 1u;
        }
      }
    }
  }
  if (fnv->local_count > 0) {
    fnv->local_cap_loans = (anl_cap_set **)val_alloc(
        val, fnv->local_count, sizeof(anl_cap_set *),
        _Alignof(anl_cap_set *));
    if (fnv->local_cap_loans == NULL) return false;
    memset(fnv->local_cap_loans, 0,
           fnv->local_count * sizeof(anl_cap_set *));
  }

  count = 0;
  for (const anl_region_binding *r = fc->scope.extra; r != NULL; r = r->next) {
    count += 1;
  }
  fnv->region_count = count;
  if (count > 0) {
    fnv->regions = (anl_region_info *)val_alloc(val, count,
                                               sizeof(anl_region_info),
                                               _Alignof(anl_region_info));
    if (fnv->regions == NULL) {
      return false;
    }
    idx = 0;
    for (const anl_region_binding *r = fc->scope.extra; r != NULL;
         r = r->next) {
      fnv->regions[idx].name = r->name;
      idx += 1;
    }
  }

  count = 0;
  for (const anl_temp_binding *t = fc->temps; t != NULL; t = t->next) {
    count += 1;
  }
  fnv->temp_count = count;
  if (count > 0) {
    fnv->temps = (anl_temp_info *)val_alloc(val, count, sizeof(anl_temp_info),
                                           _Alignof(anl_temp_info));
    if (fnv->temps == NULL) {
      return false;
    }
    memset(fnv->temps, 0, count * sizeof(anl_temp_info));
    idx = 0;
    for (const anl_temp_binding *t = fc->temps; t != NULL; t = t->next) {
      fnv->temps[idx].name = t->name;
      fnv->temps[idx].type = t->type;
      fnv->temps[idx].origin_loan = (size_t)-1;
      fnv->temps[idx].cmp_index = (size_t)-1;
      idx += 1;
    }
  }
  return true;
}

static bool is_loan_creation(const anl_sexpr *head) {
  return atom_is(head, "borrow.shared") || atom_is(head, "borrow.mut") ||
         atom_is(head, "reborrow.shared") || atom_is(head, "reborrow.mut") ||
         atom_is(head, "shared.borrow") ||
         atom_is(head, "index.checked.shared") ||
         atom_is(head, "index.checked.mut") ||
         atom_is(head, "index.proven.shared") ||
         atom_is(head, "index.proven.mut") ||
         atom_is(head, "bytes.borrow_elem.shared") ||
         atom_is(head, "bytes.borrow_elem.mut") ||
         atom_is(head, "slice.from.shared") ||
         atom_is(head, "slice.from.mut");
}

static bool loan_is_mut_head(const anl_sexpr *head) {
  return atom_is(head, "borrow.mut") || atom_is(head, "reborrow.mut") ||
         atom_is(head, "index.checked.mut") ||
         atom_is(head, "index.proven.mut") ||
         atom_is(head, "bytes.borrow_elem.mut") ||
         atom_is(head, "slice.from.mut");
}

static bool prepare_loan_and_temp_info(anl_fn_val *fnv) {
  for (size_t oi = 0; oi < fnv->fc->order_count; ++oi) {
    const size_t b = fnv->fc->order[oi];
    const anl_sexpr *block = fnv->fc->blocks[b].form;
    const size_t len = block->as.list.len;
    for (size_t j = 2; j + 1 < len; ++j) {
      const anl_sexpr *instr = block->as.list.items[j];
      const anl_sexpr *op = instruction_op_form(instr);
      if (!is_list(op) || op->as.list.len == 0 ||
          !is_atom(op->as.list.items[0])) {
        continue;
      }
      const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
      const size_t op_len = op->as.list.len;
      const anl_sexpr *head = items[0];
      const anl_sexpr *result_temp = NULL;
      if (is_form(instr, "let") && instr->as.list.len == 3 &&
          is_temp_atom(instr->as.list.items[1])) {
        result_temp = instr->as.list.items[1];
      }

      if (atom_is(head, "region.open") && result_temp != NULL &&
          op_len >= 2 && is_atom(items[1])) {
        const size_t ti = find_temp_info(fnv, result_temp);
        if (ti != (size_t)-1) {
          fnv->temps[ti].token_region = items[1];
        }
      }

      if (!is_loan_creation(head) || op_len < 4) {
        continue;
      }
      const bool bytes_elem_op =
          atom_is(head, "bytes.borrow_elem.shared") ||
          atom_is(head, "bytes.borrow_elem.mut");
      const bool index_op = atom_is(head, "index.checked.shared") ||
                            atom_is(head, "index.checked.mut") ||
                            atom_is(head, "index.proven.shared") ||
                            atom_is(head, "index.proven.mut") ||
                            atom_is(head, "slice.from.shared") ||
                            atom_is(head, "slice.from.mut");
      const anl_sexpr *loan_atom =
          bytes_elem_op ? items[3] : (index_op ? items[2] : items[1]);
      const anl_sexpr *region_atom =
          bytes_elem_op ? items[2] : (index_op ? items[1] : items[2]);
      const anl_sexpr *src_operand =
          bytes_elem_op ? items[4] : items[3];
      const size_t loan_idx = find_loan_index(fnv, loan_atom);
      if (loan_idx != (size_t)-1) {
        fnv->loans[loan_idx].is_mut = loan_is_mut_head(head);
        fnv->loans[loan_idx].region = region_atom;
        fnv->loans[loan_idx].is_buffer = false;
        fnv->loans[loan_idx].is_element =
            bytes_elem_op ||
            atom_is(head, "index.checked.shared") ||
            atom_is(head, "index.checked.mut") ||
            atom_is(head, "index.proven.shared") ||
            atom_is(head, "index.proven.mut");
        if (bytes_elem_op) {
          fnv->loans[loan_idx].is_buffer = true;
        } else {
          const anl_sem_type *src_type = expr_sem_type(fnv, src_operand);
          if (type_is_buffer_struct(src_type)) {
            fnv->loans[loan_idx].is_buffer = true;
          }
        }

        const char *key = NULL;
        size_t key_len = 0;
        bool has_key = false;
        if (bytes_elem_op) {
          const size_t src_idx = is_atom(src_operand) &&
                                         is_temp_atom(src_operand)
                                     ? find_temp_info(fnv, src_operand)
                                     : (size_t)-1;
          if (src_idx != (size_t)-1) {
            const size_t parent = fnv->temps[src_idx].origin_loan;
            fnv->loans[loan_idx].parent_loan = parent;
            if (parent != (size_t)-1 && fnv->loans[parent].key != NULL &&
                fnv->loans[parent].key_len > 0) {
              key = fnv->loans[parent].key;
              key_len = fnv->loans[parent].key_len;
              has_key = true;
            }
          }
          if (!has_key && is_atom(src_operand)) {
            has_key = key_copy_text(fnv, "@ref:", src_operand, &key, &key_len);
          }
          if (!has_key) {
            has_key = key_copy_text(fnv, "@loan:", loan_atom, &key, &key_len);
          }
        } else if (atom_is(head, "borrow.shared") ||
                   atom_is(head, "borrow.mut") || index_op) {
          if (atom_is(head, "borrow.shared") ||
              atom_is(head, "borrow.mut")) {
            const size_t src_idx =
                is_atom(src_operand) && is_temp_atom(src_operand)
                    ? find_temp_info(fnv, src_operand)
                    : (size_t)-1;
            if (src_idx != (size_t)-1 &&
                fnv->temps[src_idx].origin_loan != (size_t)-1) {
              const size_t parent = fnv->temps[src_idx].origin_loan;
              fnv->loans[loan_idx].parent_loan = parent;
              if (parent < fnv->loan_count &&
                  fnv->loans[parent].key != NULL &&
                  fnv->loans[parent].key_len > 0) {
                key = fnv->loans[parent].key;
                key_len = fnv->loans[parent].key_len;
                has_key = true;
              }
            } else if (is_list(src_operand) &&
                       src_operand->as.list.len == 2 &&
                       atom_is(src_operand->as.list.items[0], "deref") &&
                       is_atom(src_operand->as.list.items[1]) &&
                       is_temp_atom(src_operand->as.list.items[1])) {
              const size_t inner_idx =
                  find_temp_info(fnv, src_operand->as.list.items[1]);
              if (inner_idx != (size_t)-1 &&
                  fnv->temps[inner_idx].origin_loan != (size_t)-1) {
                const size_t parent = fnv->temps[inner_idx].origin_loan;
                fnv->loans[loan_idx].parent_loan = parent;
                if (parent < fnv->loan_count &&
                    fnv->loans[parent].key != NULL &&
                    fnv->loans[parent].key_len > 0) {
                  key = fnv->loans[parent].key;
                  key_len = fnv->loans[parent].key_len;
                  has_key = true;
                }
              }
            }
          }
          if (!has_key) {
            has_key = place_key_copy(fnv, src_operand, &key, &key_len);
          }
        } else if (atom_is(head, "shared.borrow")) {
          has_key = key_copy_text(fnv, "@handle:", items[3], &key, &key_len);
        } else {
          const size_t src_idx = find_temp_info(fnv, items[3]);
          if (src_idx != (size_t)-1) {
            const size_t parent = fnv->temps[src_idx].origin_loan;
            fnv->loans[loan_idx].parent_loan = parent;
            if (parent != (size_t)-1 && fnv->loans[parent].key != NULL &&
                fnv->loans[parent].key_len > 0) {
              key = fnv->loans[parent].key;
              key_len = fnv->loans[parent].key_len;
              has_key = true;
            }
          }
          if (!has_key) {
            has_key = key_copy_text(fnv, "@handle:", items[3], &key, &key_len);
          }
        }
        if (!has_key) {
          has_key = key_copy_text(fnv, "@loan:", loan_atom, &key, &key_len);
        }
        if (!has_key) {
          return false;
        }
        fnv->loans[loan_idx].key = key;
        fnv->loans[loan_idx].key_len = key_len;

        if (result_temp != NULL) {
          const size_t ti = find_temp_info(fnv, result_temp);
          if (ti != (size_t)-1) {
            fnv->temps[ti].origin_loan = loan_idx;
          }
        }
      }
    }
  }

  for (size_t i = 0; i < fnv->cap_site_count; ++i) {
    const anl_sexpr *cap = fnv->cap_sites[i].cap;
    const anl_sexpr *place = cap->as.list.items[2];
    anl_loan_info *li = &fnv->loans[fnv->cap_sites[i].loan_index];
    li->is_mut = is_form(cap, "borrow-mut");
    li->region = cap->as.list.items[1];
    li->is_buffer = false;
    li->is_element = false;
    li->parent_loan = (size_t)-1;
    const char *key = NULL;
    size_t key_len = 0;
    if (!place_key_copy(fnv, place, &key, &key_len)) {
      return false;
    }
    li->key = key;
    li->key_len = key_len;
  }

  /* Propagate loan provenance through result payloads, copies and calls that
   * return a reference in the same region as a borrowed argument. */
  if (fnv->local_count > 0u) {
    fnv->local_origins = (size_t *)val_alloc(
        fnv->validator, fnv->local_count, sizeof(size_t), _Alignof(size_t));
    if (fnv->local_origins == NULL) return false;
    for (size_t i = 0; i < fnv->local_count; ++i) {
      fnv->local_origins[i] = (size_t)-1;
    }
  }
  bool changed = true;
  size_t rounds = 0;
  const size_t max_rounds = fnv->temp_count + fnv->local_count + 4u;
  while (changed && rounds < max_rounds) {
    changed = false;
    rounds += 1u;
    for (size_t oi = 0; oi < fnv->fc->order_count; ++oi) {
      const size_t b = fnv->fc->order[oi];
      const anl_sexpr *block = fnv->fc->blocks[b].form;
      const size_t blen = block->as.list.len;
      for (size_t j = 2; j + 1 < blen; ++j) {
        const anl_sexpr *instr = block->as.list.items[j];
        const anl_sexpr *op = instruction_op_form(instr);
        if (!is_list(op) || op->as.list.len == 0 ||
            !is_atom(op->as.list.items[0])) {
          continue;
        }
        const anl_sexpr **op_items = (const anl_sexpr **)op->as.list.items;
        const size_t op_len = op->as.list.len;
        const anl_sexpr *head = op_items[0];
        if (atom_is(head, "store") && op_len == 3 &&
            is_atom(op_items[1]) && is_temp_atom(op_items[2])) {
          if (fnv->local_count > 0u && fnv->local_origins != NULL) {
            const size_t li = local_index_for_place(fnv, op_items[1]);
            if (li != (size_t)-1) {
              const size_t vt = find_temp_info(fnv, op_items[2]);
              const size_t vo = vt != (size_t)-1
                                    ? fnv->temps[vt].origin_loan
                                    : (size_t)-1;
              if (vo != (size_t)-1) {
                if (fnv->local_origins[li] == (size_t)-1) {
                  fnv->local_origins[li] = vo;
                  changed = true;
                } else if (fnv->local_origins[li] != vo) {
                  if (fnv->local_origins[li] != (size_t)-2) {
                    fnv->local_origins[li] = (size_t)-2;
                    changed = true;
                  }
                }
              }
            }
          }
          continue;
        }
        if (!is_form(instr, "let") || instr->as.list.len != 3 ||
            !is_temp_atom(instr->as.list.items[1]) ||
            !is_list(instr->as.list.items[2])) {
          continue;
        }
        const anl_sexpr *rhs = instr->as.list.items[2];
        const anl_sexpr **rhs_items = (const anl_sexpr **)rhs->as.list.items;
        const size_t rhs_len = rhs->as.list.len;
        if (rhs_len == 0 || !is_atom(rhs_items[0])) continue;
        const anl_sexpr *rhead = rhs_items[0];
        const size_t dst = find_temp_info(fnv, instr->as.list.items[1]);
        if (dst == (size_t)-1 || fnv->temps[dst].origin_loan != (size_t)-1) {
          continue;
        }
        size_t cand = (size_t)-1;
        if (atom_is(rhead, "result.take-ok") && rhs_len == 2 &&
            is_temp_atom(rhs_items[1])) {
          const size_t src = find_temp_info(fnv, rhs_items[1]);
          if (src != (size_t)-1) cand = fnv->temps[src].origin_loan;
        } else if ((atom_is(rhead, "copy") || atom_is(rhead, "move")) &&
                   rhs_len == 2) {
          if (is_temp_atom(rhs_items[1])) {
            const size_t src = find_temp_info(fnv, rhs_items[1]);
            if (src != (size_t)-1) cand = fnv->temps[src].origin_loan;
          } else if (is_atom(rhs_items[1]) && fnv->local_count > 0u &&
                     fnv->local_origins != NULL) {
            const size_t li = local_index_for_place(fnv, rhs_items[1]);
            if (li != (size_t)-1 && fnv->local_origins[li] != (size_t)-1 &&
                fnv->local_origins[li] != (size_t)-2) {
              cand = fnv->local_origins[li];
            }
          }
        } else if (atom_is(rhead, "call") && rhs_len >= 2) {
          const anl_sem_type *dtype = fnv->temps[dst].type;
          const anl_sexpr *dreg = NULL;
          if (dtype != NULL && dtype->kind == ANL_SEM_RESULT &&
              dtype->inner != NULL &&
              (dtype->inner->kind == ANL_SEM_REF ||
               dtype->inner->kind == ANL_SEM_REF_MUT)) {
            dreg = dtype->inner->region;
          } else if (dtype != NULL &&
                     (dtype->kind == ANL_SEM_REF ||
                      dtype->kind == ANL_SEM_REF_MUT)) {
            dreg = dtype->region;
          }
          if (dreg != NULL) {
            for (size_t ai = 2; ai < rhs_len; ++ai) {
              if (!is_temp_atom(rhs_items[ai])) continue;
              const size_t at = find_temp_info(fnv, rhs_items[ai]);
              if (at == (size_t)-1 || fnv->temps[at].origin_loan == (size_t)-1) {
                continue;
              }
              const anl_sem_type *atype = fnv->temps[at].type;
              if (atype != NULL &&
                  (atype->kind == ANL_SEM_REF ||
                   atype->kind == ANL_SEM_REF_MUT) &&
                  atoms_equal(atype->region, dreg)) {
                cand = fnv->temps[at].origin_loan;
                break;
              }
            }
          }
        }
        if (cand != (size_t)-1) {
          fnv->temps[dst].origin_loan = cand;
          changed = true;
        }
      }
    }
  }
  return true;
}

static bool validate_ownership(anl_validator *val, anl_fn_ctx *fc) {
  const size_t n = fc->block_count;
  anl_fn_val fnv;
  memset(&fnv, 0, sizeof(fnv));
  if (!build_fn_infos(val, fc, &fnv) || !build_place_infos(&fnv) ||
      !prepare_loan_and_temp_info(&fnv) || !prepare_proof_info(&fnv) ||
      !prepare_element_place_keys(&fnv) ||
      !compute_temp_liveness(&fnv)) {
    return false;
  }
  if (val_closure_type_rawptr_violation(val, fc->return_type, 0u)) {
    return val_fail(val, fc->fn, ANL_DIAG_TYPE_INVALID, "TYPE",
                    "raw pointer types are not allowed in closure types");
  }
  for (size_t li = 0; li < fnv.local_count; ++li) {
    if (val_closure_type_rawptr_violation(val, fnv.locals[li].type, 0u)) {
      return val_fail(val, fnv.locals[li].name, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "raw pointer types are not allowed in closure types");
    }
  }
  fnv.in_states = (anl_val_state **)val_alloc(val, n,
                                             sizeof(anl_val_state *),
                                             _Alignof(anl_val_state *));
  anl_val_state *entry = initial_state(&fnv);
  size_t *queue = (size_t *)val_alloc(val, n, sizeof(size_t),
                                      _Alignof(size_t));
  bool *in_queue = (bool *)val_alloc(val, n, sizeof(bool), _Alignof(bool));
  if (fnv.in_states == NULL || entry == NULL || queue == NULL ||
      in_queue == NULL) {
    return false;
  }
  memset(fnv.in_states, 0, n * sizeof(anl_val_state *));
  memset(in_queue, 0, n * sizeof(bool));
  fnv.in_states[0] = entry;
  size_t queue_head = 0;
  size_t queue_count = 1;
  queue[0] = 0;
  in_queue[0] = true;

  while (queue_count > 0) {
    const size_t block = queue[queue_head];
    queue_head = (queue_head + 1) % n;
    queue_count -= 1;
    in_queue[block] = false;
    fc->current_block = block;
    anl_val_state *out = state_copy(&fnv, fnv.in_states[block]);
    if (out == NULL) {
      return false;
    }
    (void)transfer_block(&fnv, block, out, false);
    for (size_t to = 0; to < n; ++to) {
      if (fc->edges[block * n + to] == 0) {
        continue;
      }
      anl_val_state *edge_state = out;
      size_t cmp_index = 0;
      bool truth = false;
      if (edge_bool_fact(&fnv, block, to, &cmp_index, &truth)) {
        edge_state = state_copy(&fnv, out);
        if (edge_state == NULL) {
          return false;
        }
        set_cmp_fact(&fnv, edge_state, cmp_index, truth);
      }
      bool changed = false;
      if (fnv.in_states[to] == NULL) {
        fnv.in_states[to] = state_copy(&fnv, edge_state);
        if (fnv.in_states[to] == NULL) {
          return false;
        }
        changed = true;
      } else {
        changed = state_join_into(&fnv, fnv.in_states[to], edge_state);
      }
      if (changed && !in_queue[to]) {
        const size_t insert = (queue_head + queue_count) % n;
        queue[insert] = to;
        queue_count += 1;
        in_queue[to] = true;
      }
    }
  }

  for (size_t oi = 0; oi < fc->order_count; ++oi) {
    const size_t block = fc->order[oi];
    fc->current_block = block;
    anl_val_state *state = state_copy(&fnv, fnv.in_states[block]);
    if (state == NULL) {
      return false;
    }
    if (!transfer_block(&fnv, block, state, true)) {
      return false;
    }
    const anl_sexpr *block_form = fc->blocks[block].form;
    const anl_sexpr *term =
        block_form->as.list.items[block_form->as.list.len - 1];
    if (is_form(term, "return")) {
      if (!check_return_region(&fnv, term)) {
        return false;
      }
      if (term->as.list.len == 2 &&
          !consume_temp_operand(&fnv, state, term->as.list.items[1], true)) {
        return false;
      }
      if (!cleanup_ok(&fnv, term, state)) {
        return false;
      }
    }
    if (val->oom) {
      return false;
    }
  }
  return true;
}

static unsigned effect_mask_from_form(const anl_sexpr *effects_form) {
  unsigned mask = 0;
  if (effects_form == NULL) {
    return 0;
  }
  for (size_t i = 1; i < effects_form->as.list.len; ++i) {
    const anl_sexpr *effect = effects_form->as.list.items[i];
    if (atom_is(effect, "io")) {
      mask |= 1u;
    } else if (atom_is(effect, "alloc")) {
      mask |= 2u;
    } else if (atom_is(effect, "abort")) {
      mask |= 4u;
    } else if (atom_is(effect, "task")) {
      mask |= 8u;
    }
  }
  return mask;
}

static bool check_effect(anl_validator *val, const anl_sexpr *at,
                         unsigned declared, unsigned needed) {
  if ((needed & ~declared) != 0) {
    return val_fail(val, at, ANL_DIAG_E_EFFECT_MISMATCH, "V11",
                    "operation effect is not allowed by function declaration");
  }
  return true;
}

static const anl_sem_type *fn_ctx_temp_type(const anl_fn_ctx *fc,
                                           const anl_sexpr *name) {
  for (const anl_temp_binding *t = fc->temps; t != NULL; t = t->next) {
    if (atoms_equal(t->name, name)) {
      return t->type;
    }
  }
  return NULL;
}

static const anl_sem_type *fn_ctx_operand_type(const anl_fn_ctx *fc,
                                              const anl_sexpr *name) {
  if (is_temp_atom(name)) return fn_ctx_temp_type(fc, name);
  if (!is_atom(name) || name->as.atom.len < 2 ||
      name->as.atom.data[0] != '$') {
    return NULL;
  }
  const char *local = name->as.atom.data + 1;
  const size_t local_len = name->as.atom.len - 1u;
  for (const anl_local_binding *l = fc->locals; l != NULL; l = l->next) {
    if (is_atom(l->name) && l->name->as.atom.len == local_len &&
        memcmp(l->name->as.atom.data, local, local_len) == 0) {
      return l->type;
    }
  }
  return NULL;
}

static bool validate_effect_form(anl_validator *val, anl_fn_ctx *fc,
                                 unsigned declared, const anl_sexpr *form) {
  const anl_sexpr *op = instruction_op_form(form);
  if (!is_list(op) || op->as.list.len == 0 ||
      !is_atom(op->as.list.items[0])) {
    return true;
  }
  const anl_sexpr *head = op->as.list.items[0];
  if (atom_is(head, "defer")) {
    for (size_t i = 1; i < op->as.list.len; ++i) {
      if (!validate_effect_form(val, fc, declared, op->as.list.items[i])) {
        return false;
      }
    }
    return true;
  }
  if (atom_is(head, "capture.env") || atom_is(head, "closure.make")) {
    if ((declared & 2u) == 0u) {
      return val_fail(val, op, ANL_DIAG_E_EFFECT_MISMATCH, "V11",
                      "closure construction requires alloc");
    }
    return true;
  }
  if (atom_is(head, "call.closure") && op->as.list.len >= 2u) {
    const anl_sem_type *closure =
        fn_ctx_operand_type(fc, op->as.list.items[1]);
    if (closure != NULL && closure->kind == ANL_SEM_CLOSURE) {
      const unsigned missing = closure->fn_effects & ~declared;
      if (missing != 0u) {
        const char *msg = "indirect call requires effect io";
        if ((missing & 1u) != 0u) {
          msg = "indirect call requires effect io";
        } else if ((missing & 2u) != 0u) {
          msg = "indirect call requires effect alloc";
        } else if ((missing & 4u) != 0u) {
          msg = "indirect call requires effect abort";
        } else if ((missing & 8u) != 0u) {
          msg = "indirect call requires effect task";
        }
        return val_fail(val, op, ANL_DIAG_E_EFFECT_MISMATCH, "V11", msg);
      }
    }
    return true;
  }
  unsigned needed = 0;
  bool is_foreign = false;
  if (atom_is(head, "own.new") || atom_is(head, "shared.new") ||
      atom_is(head, "region.open") || atom_is(head, "region.alloc") ||
      atom_is(head, "dyn.make.concrete")) {
    needed = 2u;
  } else if (atom_is(head, "async.wake_new") || atom_is(head, "async.wake_close")) {
    needed = 1u | 2u | 8u;
  } else if (atom_is(head, "async.wake") || atom_is(head, "async.stop") ||
             atom_is(head, "async.stopped")) {
    needed = 8u;
  } else if (atom_is(head, "check.cond")) {
    needed = 4u;
  } else if (atom_is(head, "lib.open")) {
    needed = 3u;
  } else if (atom_is(head, "print") || atom_is(head, "eprint") ||
             atom_is(head, "file.open") || atom_is(head, "file.read") ||
             atom_is(head, "file.write") || atom_is(head, "file.flush") ||
             atom_is(head, "file.close") || atom_is(head, "file.seek") ||
             atom_is(head, "file.read_all") || atom_is(head, "file.write_all") ||
             atom_is(head, "file.append_all") || atom_is(head, "file.exists") ||
             atom_is(head, "file.remove") || atom_is(head, "file.mkdir") ||
             atom_is(head, "file.rmdir") || atom_is(head, "file.rename") ||
             atom_is(head, "file.size") || atom_is(head, "file.last_error") ||
             atom_is(head, "file.list_dir_or") || atom_is(head, "file.realpath_or") ||
             atom_is(head, "file.kind") || atom_is(head, "file.mtime") || atom_is(head, "file.mode") ||
             atom_is(head, "file.walk_or") || atom_is(head, "file.chmod") || atom_is(head, "file.symlink") ||
             atom_is(head, "stdin.read") || atom_is(head, "stdin.read_line") ||
             atom_is(head, "stdin.read_all")) {
    needed = 1u;
  } else if (atom_is(head, "args.count") || atom_is(head, "args.get") ||
             atom_is(head, "env.get") || atom_is(head, "env.has") ||
             atom_is(head, "env.set") || atom_is(head, "env.unset") ||
             atom_is(head, "env.count") || atom_is(head, "env.entry_at") ||
             atom_is(head, "time.unix_s") || atom_is(head, "time.monotonic_ns") || atom_is(head, "time.iso8601_utc_or") ||
             atom_is(head, "time.sleep_ms") || atom_is(head, "time.local_offset_minutes") ||
             atom_is(head, "process.run") ||
             atom_is(head, "process.pid") || atom_is(head, "process.cwd") ||
             atom_is(head, "process.chdir") || atom_is(head, "process.spawn_argv") ||
             atom_is(head, "process.result_error") || atom_is(head, "process.result_exit_code") ||
             atom_is(head, "process.result_signal") || atom_is(head, "process.result_stdout") ||
             atom_is(head, "process.result_stderr") || atom_is(head, "process.result_free") ||
             atom_is(head, "process.spawn_child") || atom_is(head, "process.child_info") ||
             atom_is(head, "process.child_close_io") || atom_is(head, "process.child_wait") ||
             atom_is(head, "process.child_free") || atom_is(head, "process.kill_pid") ||
             atom_is(head, "process.signal_set") || atom_is(head, "process.child_write") ||
             atom_is(head, "tls.connect") || atom_is(head, "tls.listen") || atom_is(head, "tls.accept") || atom_is(head, "tls.send") ||
             atom_is(head, "tls.recv_or") || atom_is(head, "tls.close") ||
             atom_is(head, "tls.connect_ex") || atom_is(head, "tls.listen_alpn") ||
             atom_is(head, "tls.listen_add_sni") || atom_is(head, "tls.listen_set_client_ca") ||
             atom_is(head, "tls.server_ctx_add_sni") || atom_is(head, "tls.server_ctx_set_client_ca") ||
             atom_is(head, "tls.query_string") || atom_is(head, "tls.query_int") ||
             atom_is(head, "tls.x509_parse") || atom_is(head, "tls.x509_free") ||
             atom_is(head, "tls.x509_verify") || atom_is(head, "tls.last_error") ||
             atom_is(head, "tls.connect_session") || atom_is(head, "tls.client_new") ||
             atom_is(head, "tls.server_ctx_new") || atom_is(head, "tls.server_ctx_free") ||
             atom_is(head, "tls.server_new") || atom_is(head, "tls.handshake_step") ||
             atom_is(head, "tls.read_step") || atom_is(head, "tls.write_step") ||
             atom_is(head, "tls.take_out") || atom_is(head, "tls.handshake_done") ||
             atom_is(head, "tls.set_deadline") || atom_is(head, "tls.deadline_remaining") ||
             atom_is(head, "tls.session_ticket") || atom_is(head, "tls.session_set") ||
             atom_is(head, "net.tcp_connect") || atom_is(head, "net.tcp_listen") || atom_is(head, "net.udp_connect") ||
             atom_is(head, "net.udp_bind") || atom_is(head, "net.udp_recvfrom_or") || atom_is(head, "net.udp_send_last") ||
             atom_is(head, "net.unix_listen") || atom_is(head, "net.unix_connect") || atom_is(head, "net.unix_accept") ||
             atom_is(head, "net.unix_dgram_bind") || atom_is(head, "net.unix_dgram_connect") || atom_is(head, "net.unix_dgram_send_to") ||
             atom_is(head, "net.tcp_accept") || atom_is(head, "net.local_port") ||
             atom_is(head, "net.send") || atom_is(head, "net.recv_or") ||
             atom_is(head, "net.wait_read") || atom_is(head, "net.wait_write") ||
             atom_is(head, "net.close") || atom_is(head, "net.resolve_or") ||
             atom_is(head, "net.fd") || atom_is(head, "net.wrap_fd") || atom_is(head, "async.new") ||
             atom_is(head, "async.add") || atom_is(head, "async.remove") ||
             atom_is(head, "async.wait") || atom_is(head, "async.ready_handle") ||
             atom_is(head, "async.ready_events") || atom_is(head, "async.close") ||
             atom_is(head, "async.timer_new") || atom_is(head, "async.timer_read") ||
             atom_is(head, "async.timer_close") || atom_is(head, "async.timer_fd") ||
             atom_is(head, "os.epoll_create") || atom_is(head, "os.epoll_add") ||
             atom_is(head, "os.epoll_mod") || atom_is(head, "os.epoll_del") ||
             atom_is(head, "os.epoll_wait") || atom_is(head, "os.epoll_event_token") ||
             atom_is(head, "os.epoll_event_events") || atom_is(head, "os.eventfd_create") ||
             atom_is(head, "os.eventfd_signal") || atom_is(head, "os.eventfd_drain") ||
             atom_is(head, "os.fd_close") || atom_is(head, "os.fd_set_nonblock") ||
             atom_is(head, "os.errno") || atom_is(head, "os.set_errno") || atom_is(head, "os.read") ||
             atom_is(head, "os.write") || atom_is(head, "os.read_into") ||
             atom_is(head, "os.write_from") || atom_is(head, "os.recv_into") ||
             atom_is(head, "os.send_from") || atom_is(head, "os.file_open_read") ||
             atom_is(head, "os.file_open_write") || atom_is(head, "os.file_open_append") ||
             atom_is(head, "os.file_open_rw") || atom_is(head, "os.file_open_exclusive") ||
             atom_is(head, "os.file_open_dir") || atom_is(head, "os.pread") ||
             atom_is(head, "os.pwrite") || atom_is(head, "os.ftruncate") ||
             atom_is(head, "os.truncate") || atom_is(head, "os.fsync") ||
             atom_is(head, "os.fdatasync") || atom_is(head, "os.chmod") ||
             atom_is(head, "os.fchmod") || atom_is(head, "os.chown") ||
             atom_is(head, "os.fchown") || atom_is(head, "os.flock") ||
             atom_is(head, "os.fcntl_lock") ||
             atom_is(head, "os.seek") || atom_is(head, "os.socket_stream") ||
             atom_is(head, "os.socket_dgram") || atom_is(head, "os.bind_v4") ||
             atom_is(head, "os.listen") || atom_is(head, "os.accept") ||
             atom_is(head, "os.connect_v4") || atom_is(head, "os.send") ||
             atom_is(head, "os.sendto_v4") || atom_is(head, "os.recvfrom_v4") ||
             atom_is(head, "os.recvfrom_v4_into") ||
             atom_is(head, "os.recvfrom_v4_peer_ip") ||
             atom_is(head, "os.recvfrom_v4_peer_port") ||
             atom_is(head, "os.recv") || atom_is(head, "os.local_port") ||
             atom_is(head, "os.set_reuseaddr") || atom_is(head, "os.setsockopt") ||
             atom_is(head, "os.setsockopt_ip_mreq") ||
             atom_is(head, "os.setsockopt_ip_u8") ||
             atom_is(head, "os.getsockopt_ip_u8") ||
             atom_is(head, "os.socket_error") ||
             atom_is(head, "os.shutdown") || atom_is(head, "os.pipe") ||
             atom_is(head, "os.pipe_write") || atom_is(head, "os.dup") ||
             atom_is(head, "os.dup2") || atom_is(head, "os.fcntl") ||
             atom_is(head, "os.stat_size") || atom_is(head, "os.stat_mode") ||
             atom_is(head, "os.stat_mtime") || atom_is(head, "os.stat_kind") ||
             atom_is(head, "os.fstat_size") || atom_is(head, "os.fstat_mode") ||
             atom_is(head, "os.fstat_mtime") || atom_is(head, "os.fstat_kind") ||
             atom_is(head, "os.rename") || atom_is(head, "os.unlink") ||
             atom_is(head, "os.mkdir") || atom_is(head, "os.rmdir") ||
             atom_is(head, "os.symlink") ||
             atom_is(head, "os.io_uring_setup") ||
             atom_is(head, "os.io_uring_enter") ||
             atom_is(head, "os.io_uring_register") ||
             atom_is(head, "os.io_uring_init") ||
             atom_is(head, "os.io_uring_prep_nop") ||
             atom_is(head, "os.io_uring_prep_timeout") ||
             atom_is(head, "os.io_uring_prep_read") ||
             atom_is(head, "os.io_uring_prep_write") ||
             atom_is(head, "os.io_uring_prep_poll") ||
             atom_is(head, "os.io_uring_prep_close") ||
             atom_is(head, "os.io_uring_prep_accept") ||
             atom_is(head, "os.io_uring_prep_connect") ||
             atom_is(head, "os.io_uring_submit") ||
             atom_is(head, "os.io_uring_peek") ||
             atom_is(head, "os.io_uring_result") ||
             atom_is(head, "os.io_uring_user_data") ||
             atom_is(head, "os.io_uring_destroy") ||
             atom_is(head, "os.kqueue_create") ||
             atom_is(head, "os.kqueue_close") ||
             atom_is(head, "os.kqueue_add") ||
             atom_is(head, "os.kqueue_remove") ||
             atom_is(head, "os.kqueue_wait") ||
             atom_is(head, "os.kqueue_event_token") ||
             atom_is(head, "os.kqueue_event_filter") ||
             atom_is(head, "os.kqueue_event_flags") ||
             atom_is(head, "os.kqueue_event_data") ||
             atom_is(head, "os.kqueue_timer_set") ||
             atom_is(head, "os.kqueue_user_trigger") ||
             atom_is(head, "os.iocp_create") ||
             atom_is(head, "os.iocp_associate") ||
             atom_is(head, "os.iocp_post") ||
             atom_is(head, "os.iocp_cancel") ||
             atom_is(head, "os.iocp_wait") ||
             atom_is(head, "os.iocp_event_key") ||
             atom_is(head, "os.iocp_event_bytes") ||
             atom_is(head, "os.iocp_event_status") ||
             atom_is(head, "os.iocp_event_token") ||
             atom_is(head, "os.iocp_close") ||
             atom_is(head, "os.iocp_overlapped_recv") ||
             atom_is(head, "os.iocp_overlapped_send") ||
             atom_is(head, "os.iocp_overlapped_accept") ||
             atom_is(head, "os.iocp_overlapped_connect") ||
             atom_is(head, "os.iocp_event_fd") ||
             atom_is(head, "os.iocp_recv_data") ||
             atom_is(head, "os.mmap_shared") ||
             atom_is(head, "os.munmap")) {
    needed = 1u;
  } else if (atom_is(head, "coro.new") || atom_is(head, "coro.new_typed") ||
             atom_is(head, "coro.free") ||
             atom_is(head, "coro.state") || atom_is(head, "coro.set_state") ||
             atom_is(head, "coro.slot_get") || atom_is(head, "coro.slot_get_typed") ||
             atom_is(head, "coro.slot_set") || atom_is(head, "coro.slot_set_typed") ||
             atom_is(head, "coro.slot_type") || atom_is(head, "coro.slot_width") ||
             atom_is(head, "coro.slot_align") || atom_is(head, "coro.slot_offset") ||
             atom_is(head, "coro.data_offset") || atom_is(head, "coro.data_size") ||
             atom_is(head, "coro.done") || atom_is(head, "coro.set_done")) {
    needed = 2u;
  } else if (atom_is(head, "vec.new_u32") ||
             atom_is(head, "vec.push_u32") || atom_is(head, "vec.len_u32") ||
             atom_is(head, "vec.get_u32") || atom_is(head, "vec.set_u32") ||
             atom_is(head, "vec.pop_u32") || atom_is(head, "vec.clear_u32") ||
             atom_is(head, "vec.reserve_u32") || atom_is(head, "vec.capacity_u32") || atom_is(head, "vec.swap_u32") ||
             atom_is(head, "vec.shrink_u32") || atom_is(head, "vec.to_string_u32") ||
             atom_is(head, "vec.append_str_u32") || atom_is(head, "vec.slice_to_string_u32") ||
             atom_is(head, "vec.append_u32_6") || atom_is(head, "vec.append_u32_2") ||
             atom_is(head, "vec.pop_u32_2") || atom_is(head, "vec.set_u32_3") ||
             atom_is(head, "vec.append_u32_5") || atom_is(head, "vec.set_u32_2") ||
             atom_is(head, "vec.replace_u32_2") ||
             atom_is(head, "vec.write_u32_5") || atom_is(head, "vec.exchange_u32_2") ||
             atom_is(head, "vec.set_len_u32") || atom_is(head, "vec.append_u32_4") ||
             atom_is(head, "vec.get_u32_unchecked") || atom_is(head, "vec.set_u32_unchecked") ||
             atom_is(head, "vec.append_u32_unchecked") || atom_is(head, "vec.append_u32_4_unchecked") ||
             atom_is(head, "vec.append_u32_5_unchecked") ||
             atom_is(head, "vec.data_addr_u32") || atom_is(head, "bytes.data_addr") ||
             atom_is(head, "str.count_digits8_unchecked") || atom_is(head, "str.parse_digits8_unchecked") ||
             atom_is(head, "simd.sub_u8") || atom_is(head, "simd.add_u8") ||
             atom_is(head, "str.pin") ||
             atom_is(head, "str.load_u32_le_unchecked") || atom_is(head, "str.load_u64_le_unchecked") ||
             atom_is(head, "str.load_u16_le_unchecked") || atom_is(head, "str.byte_at_unchecked") ||
             atom_is(head, "str.slice_unchecked") ||
             atom_is(head, "bytes.new") || atom_is(head, "bytes.append_u8") ||
             atom_is(head, "bytes.append2_u8") || atom_is(head, "bytes.append_str") || atom_is(head, "bytes.append_range") || atom_is(head, "bytes.append_range_u8") || atom_is(head, "bytes.append_range2_u8") ||
             atom_is(head, "bytes.get_u8") || atom_is(head, "bytes.set_u8") || atom_is(head, "bytes.copy_within") ||
             atom_is(head, "bytes.zeroize") ||
             atom_is(head, "bytes.slice_to_string") || atom_is(head, "bytes.as_string") ||
             atom_is(head, "bytes.truncate") || atom_is(head, "bytes.reserve") ||
             atom_is(head, "bytes.set_len") || atom_is(head, "bytes.capacity") ||
             atom_is(head, "bytes.len") || atom_is(head, "bytes.is_live") || atom_is(head, "bytes.to_string") || atom_is(head, "bytes.take_string") ||
             atom_is(head, "bytes.free") ||
             atom_is(head, "bytes.xor_pattern") || atom_is(head, "bytes.xor_pattern_unchecked") ||
             atom_is(head, "bytes.copy_from_str") ||
             atom_is(head, "bytes.copy_within_unchecked") || atom_is(head, "bytes.copy_from_str_unchecked") ||
             atom_is(head, "bytes.load_u64_le") || atom_is(head, "bytes.store_u64_le") ||
             atom_is(head, "bytes.load_u64_le_unchecked") || atom_is(head, "bytes.store_u64_le_unchecked") ||
             atom_is(head, "bytes.slice_to_string_unchecked") ||
             atom_is(head, "bytes.load_u32_le") || atom_is(head, "bytes.store_u32_le") ||
             atom_is(head, "bytes.new_from_raw") || atom_is(head, "bytes.append_raw") ||
             atom_is(head, "bytes.copy_to_raw") ||
             atom_is(head, "bytes.borrow_elem.shared") ||
             atom_is(head, "bytes.borrow_elem.mut") ||
             atom_is(head, "vec.free_u32")) {
    needed = 2u;
  } else if (atom_is(head, "sync.atomic_new_u64") ||
             atom_is(head, "sync.atomic_new_u32") ||
             atom_is(head, "sync.atomic_free")) {
    needed = 2u | 8u;
  } else if (atom_is(head, "sync.atomic_load_u64") ||
             atom_is(head, "sync.atomic_load_u32") ||
             atom_is(head, "sync.atomic_store_u64") ||
             atom_is(head, "sync.atomic_store_u32") ||
             atom_is(head, "sync.atomic_add_u64") ||
             atom_is(head, "sync.atomic_add_u32") ||
             atom_is(head, "sync.atomic_sub_u64") ||
             atom_is(head, "sync.atomic_sub_u32") ||
             atom_is(head, "sync.atomic_cas_u64") ||
             atom_is(head, "sync.atomic_cas_u32")) {
    needed = 8u;
  } else if (atom_is(head, "sync.mutex_new") ||
             atom_is(head, "sync.mutex_free") ||
             atom_is(head, "sync.condvar_new") ||
             atom_is(head, "sync.condvar_free")) {
    needed = 2u | 8u;
  } else if (atom_is(head, "sync.mutex_lock") ||
             atom_is(head, "sync.mutex_try_lock") ||
             atom_is(head, "sync.mutex_unlock") ||
             atom_is(head, "sync.condvar_wait") ||
             atom_is(head, "sync.condvar_signal") ||
             atom_is(head, "sync.condvar_broadcast") ||
             atom_is(head, "sync.tls_get") ||
             atom_is(head, "sync.tls_set")) {
    needed = 8u;
  } else if (atom_is(head, "sync.thread_id")) {
    needed = 0u;
  } else if (atom_is(head, "thread.join")) {
    if (op->as.list.len != 2u) {
      return val_fail(val, op, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "thread.join takes one handle");
    }
    needed = 8u;
  } else if (atom_is(head, "thread.spawn")) {
    if (op->as.list.len != 3u) {
      return val_fail(val, op, ANL_DIAG_TYPE_INVALID, "TYPE",
                      "thread.spawn takes a function value and u64");
    }
    const anl_sem_type *fn_type =
        fn_ctx_temp_type(fc, op->as.list.items[1]);
    if (fn_type == NULL || fn_type->kind != ANL_SEM_FN) {
      return val_fail(val, op, ANL_DIAG_TYPE_MISMATCH, "TYPE",
                      "thread.spawn requires a function value");
    }
    needed = 2u | 8u | fn_type->fn_effects;
  } else if (atom_is(head, "extern.global.get") ||
             atom_is(head, "extern.global.set")) {
    needed = 1u;
    is_foreign = true;
  } else if (atom_is(head, "call.fnptr") && op->as.list.len >= 2) {
    const anl_sem_type *fn_type =
        fn_ctx_temp_type(fc, op->as.list.items[1]);
    if (fn_type != NULL && fn_type->kind == ANL_SEM_EXTERN_FN &&
        fn_type->ffi_fn != NULL) {
      needed = (unsigned)fn_type->ffi_fn->effects;
      is_foreign = true;
    }
  } else if (atom_is(head, "call.indirect") && op->as.list.len >= 2) {
    const anl_sem_type *fn_type =
        fn_ctx_temp_type(fc, op->as.list.items[1]);
    if (fn_type != NULL && fn_type->kind == ANL_SEM_FN) {
      needed = fn_type->fn_effects;
    }
  } else if (atom_is(head, "call.dyn.concrete") && op->as.list.len >= 11u &&
             is_form(op->as.list.items[7], "effects")) {
    needed = effect_mask_from_form(op->as.list.items[7]);
  } else if (atom_is(head, "method.make.concrete") &&
             op->as.list.len >= 7u && is_atom(op->as.list.items[4]) &&
             atom_is(op->as.list.items[4], "own")) {
    const anl_sem_type *rt = fn_ctx_temp_type(fc, op->as.list.items[6]);
    if (rt != NULL) {
      switch (rt->kind) {
        case ANL_SEM_UNIT:
        case ANL_SEM_BOOL:
        case ANL_SEM_INT:
        case ANL_SEM_FLOAT:
        case ANL_SEM_REF:
        case ANL_SEM_REF_MUT:
        case ANL_SEM_PTR:
        case ANL_SEM_PTR_MUT:
        case ANL_SEM_FN:
          break;
        default:
          needed = 2u;
          break;
      }
    }
  } else if (atom_is(head, "call") && op->as.list.len >= 2) {
    anl_fn_entry *entry =
        find_function_entry(val->checker, op->as.list.items[1]);
    if (entry != NULL) {
      needed =
          effect_mask_from_form(find_fn_field(entry->decl, "effects"));
    }
  } else if (atom_is(head, "call.extern") && op->as.list.len >= 3 &&
             val->checker->ffi != NULL && is_atom(op->as.list.items[1]) &&
             is_atom(op->as.list.items[2])) {
    const anl_ffi_binding *binding = anl_ffi_find_binding(
        val->checker->ffi, op->as.list.items[1]->as.atom.data,
        op->as.list.items[1]->as.atom.len);
    const anl_ffi_function *ffi_fn =
        anl_ffi_find_function(binding, op->as.list.items[2]->as.atom.data,
                             op->as.list.items[2]->as.atom.len);
    if (ffi_fn != NULL) {
      needed = ffi_fn->effects;
      is_foreign = true;
    }
  }
  if (needed != 0) {
    if (is_foreign) {
      if ((needed & ~declared) != 0) {
        return val_fail(val, op, ANL_DIAG_E_FFI_EFFECT, "V16",
                        "foreign call effect is not allowed by function declaration");
      }
    } else if (!check_effect(val, op, declared, needed)) {
      return false;
    }
  }
  return true;
}

static bool validate_effects(anl_validator *val, anl_fn_ctx *fc) {
  const unsigned declared =
      effect_mask_from_form(find_fn_field(fc->fn, "effects"));
  for (size_t oi = 0; oi < fc->order_count; ++oi) {
    const size_t b = fc->order[oi];
    const anl_sexpr *block = fc->blocks[b].form;
    const size_t len = block->as.list.len;
    for (size_t j = 2; j + 1 < len; ++j) {
      if (!validate_effect_form(val, fc, declared,
                                block->as.list.items[j])) {
        return false;
      }
    }
    const anl_sexpr *term = block->as.list.items[len - 1];
    if (is_form(term, "abort") && !check_effect(val, term, declared, 4u)) {
      return false;
    }
  }
  return true;
}

anl_status anl_core_validate(const anl_checked_program *program,
                           anl_diag_list *diags) {
  if (program == NULL || program->checker == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  anl_validator val;
  memset(&val, 0, sizeof(val));
  val.checker = program->checker;
  val.diags = diags;

  for (size_t section = 0; section < 3u; ++section) {
    const anl_sexpr *sec = section == 0u ? val.checker->module->types
        : section == 1u ? val.checker->module->imports
        : val.checker->module->functions;
    if (sec == NULL) continue;
    /* Iterative preorder walk over section forms to reject any residual
     * projection/assoc-const forms that escaped monomorphization. */
    size_t cap = 256u;
    const anl_sexpr **pending = (const anl_sexpr **)anl_arena_alloc(
        val.checker->arena, cap * sizeof(const anl_sexpr *),
        _Alignof(const anl_sexpr *));
    if (pending == NULL) return ANL_ERR_OOM;
    size_t count = 0;
    pending[count++] = sec;
    while (count > 0u) {
      const anl_sexpr *e = pending[--count];
      if (!is_list(e)) continue;
      if (e->as.list.len > 0u && is_atom(e->as.list.items[0]) &&
          (atom_is(e->as.list.items[0], "assoc-type") ||
           atom_is(e->as.list.items[0], "assoc-const"))) {
        const bool is_type = atom_is(e->as.list.items[0], "assoc-type");
        return val_fail(&val, e, ANL_DIAG_TYPE_INVALID, "TYPE",
                        is_type ? "unresolved associated type projection"
                                : "unresolved associated constant projection");
      }
      for (size_t i = 0; i < e->as.list.len; ++i) {
        if (count == cap) {
          size_t next = cap * 2u;
          const anl_sexpr **grown = (const anl_sexpr **)anl_arena_alloc(
              val.checker->arena, next * sizeof(const anl_sexpr *),
              _Alignof(const anl_sexpr *));
          if (grown == NULL) return ANL_ERR_OOM;
          memcpy(grown, pending, count * sizeof(const anl_sexpr *));
          pending = grown;
          cap = next;
        }
        pending[count++] = e->as.list.items[i];
      }
    }
  }

  for (anl_fn_ctx *fc = val.checker->checked_functions; fc != NULL;
       fc = fc->next_checked) {
    val.instance_context = fc->instance_context;
    if (!validate_ownership(&val, fc) || !validate_effects(&val, fc)) {
      return val.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    }
  }
  return ANL_OK;
}
