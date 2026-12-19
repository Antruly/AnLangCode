#include "anlangc/validate.h"
#include "anlangc/buf.h"
#include "anlangc/checked.h"

#include "semantic.h"

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef enum uv_place_state {
  UV_PLACE_INHERIT = 0,
  UV_PLACE_UNINIT,
  UV_PLACE_INIT,
  UV_PLACE_MOVED,
  UV_PLACE_CONFLICT
} uv_place_state;

typedef enum uv_loan_status {
  UV_LOAN_INACTIVE = 0,
  UV_LOAN_ACTIVE,
  UV_LOAN_MAYBE
} uv_loan_status;

typedef enum uv_temp_status {
  UV_TEMP_ABSENT = 0,
  UV_TEMP_LIVE,
  UV_TEMP_CONSUMED,
  UV_TEMP_MAYBE
} uv_temp_status;

typedef enum uv_region_status {
  UV_REGION_NOT_OPEN = 0,
  UV_REGION_OPEN,
  UV_REGION_CLOSED,
  UV_REGION_CONFLICT
} uv_region_status;

typedef struct uv_validator {
  uv_type_checker *checker;
  uv_diag_list *diags;
  bool failed;
  bool oom;
} uv_validator;

typedef struct uv_val_local {
  const uv_sexpr *name;
  uv_sem_type *type;
  bool is_param;
} uv_val_local;

typedef struct uv_loan_info {
  const uv_sexpr *id;
  bool is_mut;
  const uv_sexpr *region;
  const char *key;
  size_t key_len;
  size_t parent_loan;
} uv_loan_info;

typedef struct uv_region_info {
  const uv_sexpr *name;
} uv_region_info;

typedef enum uv_cmp_op {
  UV_CMP_EQ = 0,
  UV_CMP_NE,
  UV_CMP_LT,
  UV_CMP_LE,
  UV_CMP_GT,
  UV_CMP_GE
} uv_cmp_op;

typedef struct uv_cmp_info {
  uv_cmp_op op;
  size_t a;
  size_t b;
  size_t result_temp;
  uv_sem_type *type;
} uv_cmp_info;

typedef struct uv_temp_info {
  const uv_sexpr *name;
  uv_sem_type *type;
  size_t origin_loan;
  const uv_sexpr *token_region;
  bool has_const;
  int64_t const_sval;
  uint64_t const_uval;
  size_t cmp_index;
} uv_temp_info;

typedef struct uv_place_info {
  const char *key;
  size_t len;
} uv_place_info;

typedef struct uv_place_node {
  const char *key;
  size_t len;
  struct uv_place_node *next;
} uv_place_node;

typedef struct uv_val_state {
  uv_place_state *places;
  uint8_t *loans;
  uint8_t *regions;
  uint8_t *temps;
  uint64_t *facts_true;
  uint64_t *facts_false;
} uv_val_state;

typedef struct uv_fn_val {
  uv_validator *validator;
  uv_fn_ctx *fc;
  uv_val_local *locals;
  size_t local_count;
  uv_loan_info *loans;
  size_t loan_count;
  uv_region_info *regions;
  size_t region_count;
  uv_temp_info *temps;
  size_t temp_count;
  uv_cmp_info *cmps;
  size_t cmp_count;
  size_t fact_words;
  uv_place_info *places;
  size_t place_count;
  size_t *root_places;
  size_t live_words;
  uint64_t *live_in;
  uint64_t *live_out;
  uint64_t *block_use;
  uint64_t *block_def;
  uv_val_state **in_states;
} uv_fn_val;

static bool val_fail(uv_validator *val, const uv_sexpr *at,
                     uv_diag_code code, const char *rule,
                     const char *message) {
  if (!val->failed && val->diags != NULL) {
    uv_diag diag = {.code = code,
                    .rule = rule,
                    .node = (size_t)-1,
                    .span = at->span,
                    .message = message};
    if (!uv_diag_list_push(val->diags, diag)) {
      val->oom = true;
    }
  }
  val->failed = true;
  return false;
}

static void val_oom(uv_validator *val) {
  val->failed = true;
  val->oom = true;
}

static void *val_alloc(uv_validator *val, size_t count, size_t size,
                       size_t alignment) {
  size_t bytes = 0;
  if (!uv_size_mul(count, size, &bytes)) {
    val_oom(val);
    return NULL;
  }
  if (bytes == 0) {
    bytes = 1;
  }
  void *memory = uv_arena_alloc(val->checker->arena, bytes, alignment);
  if (memory == NULL) {
    val_oom(val);
  }
  return memory;
}

static bool is_list(const uv_sexpr *expr) {
  return expr != NULL && expr->kind == UV_SEXPR_LIST;
}

static bool is_atom(const uv_sexpr *expr) {
  return expr != NULL && expr->kind == UV_SEXPR_ATOM;
}

static bool atom_is(const uv_sexpr *expr, const char *text) {
  if (!is_atom(expr)) {
    return false;
  }
  const size_t length = strlen(text);
  return expr->as.atom.len == length &&
         memcmp(expr->as.atom.data, text, length) == 0;
}

static bool atoms_equal(const uv_sexpr *a, const uv_sexpr *b) {
  return is_atom(a) && is_atom(b) && a->as.atom.len == b->as.atom.len &&
         memcmp(a->as.atom.data, b->as.atom.data, a->as.atom.len) == 0;
}

static bool is_form(const uv_sexpr *expr, const char *name) {
  return is_list(expr) && expr->as.list.len > 0 &&
         atom_is(expr->as.list.items[0], name);
}

static bool is_temp_atom(const uv_sexpr *expr) {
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

static const uv_sexpr *find_fn_field(const uv_sexpr *fn, const char *name) {
  if (!is_list(fn)) {
    return NULL;
  }
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const uv_sexpr *item = fn->as.list.items[i];
    if (is_form(item, name)) {
      return item;
    }
  }
  return NULL;
}

static const uv_sexpr *instruction_op_form(const uv_sexpr *form) {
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

static size_t find_loan_index(const uv_fn_val *fnv, const uv_sexpr *id) {
  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (atoms_equal(fnv->loans[i].id, id)) {
      return i;
    }
  }
  return (size_t)-1;
}

static size_t find_region_index(const uv_fn_val *fnv, const uv_sexpr *name) {
  for (size_t i = 0; i < fnv->region_count; ++i) {
    if (atoms_equal(fnv->regions[i].name, name)) {
      return i;
    }
  }
  return (size_t)-1;
}

static size_t find_temp_info(const uv_fn_val *fnv, const uv_sexpr *name) {
  for (size_t i = 0; i < fnv->temp_count; ++i) {
    if (atoms_equal(fnv->temps[i].name, name)) {
      return i;
    }
  }
  return (size_t)-1;
}

static uv_place_state place_effective(const uv_fn_val *fnv,
                                      const uv_val_state *state, size_t index);
static bool place_fully_initialized(const uv_fn_val *fnv,
                                    const uv_val_state *state, size_t index);

static bool type_is_owned_temp(const uv_sem_type *type) {
  if (type == NULL) {
    return false;
  }
  switch (type->kind) {
    case UV_SEM_OWN:
    case UV_SEM_SHARED:
    case UV_SEM_ARRAY:
    case UV_SEM_RESULT:
    case UV_SEM_LIBRARY:
    case UV_SEM_FFI_AGG:
      return true;
    case UV_SEM_NAMED:
      return type->named->kind != UV_NAMED_OPAQUE;
    default:
      return false;
  }
}

static bool consume_temp_operand(uv_fn_val *fnv, uv_val_state *state,
                                 const uv_sexpr *atom, bool report) {
  if (!is_atom(atom) || !is_temp_atom(atom)) {
    return true;
  }
  const size_t index = find_temp_info(fnv, atom);
  if (index == (size_t)-1 ||
      !type_is_owned_temp(fnv->temps[index].type)) {
    return true;
  }
  const uint8_t status = state->temps[index];
  if (status == (uint8_t)UV_TEMP_LIVE) {
    state->temps[index] = (uint8_t)UV_TEMP_CONSUMED;
    return true;
  }
  if (report) {
    if (status == (uint8_t)UV_TEMP_CONSUMED) {
      val_fail(fnv->validator, atom, UV_DIAG_E_INIT_READ, "V2",
               "temporary is already consumed");
    } else if (status == (uint8_t)UV_TEMP_MAYBE) {
      val_fail(fnv->validator, atom, UV_DIAG_E_INIT_READ, "V2",
               "temporary is consumed on only some paths");
    } else {
      val_fail(fnv->validator, atom, UV_DIAG_E_INIT_READ, "V2",
               "temporary is not available");
    }
  }
  return false;
}

static bool require_place_initialized(uv_fn_val *fnv, const uv_sexpr *place,
                                      const uv_val_state *state, size_t index) {
  if (place_fully_initialized(fnv, state, index)) {
    return true;
  }
  const uv_place_state effective = place_effective(fnv, state, index);
  if (effective == UV_PLACE_INIT) {
    return val_fail(fnv->validator, place, UV_DIAG_E_PARTIAL_MOVE, "V1",
                    "place is only partially initialized");
  }
  if (effective == UV_PLACE_CONFLICT) {
    return val_fail(fnv->validator, place, UV_DIAG_E_PARTIAL_MOVE, "V1",
                    "place is initialized on only some paths");
  }
  const char *message = effective == UV_PLACE_MOVED
                            ? "use of moved local"
                            : "read of uninitialized local";
  return val_fail(fnv->validator, place, UV_DIAG_E_INIT_READ, "V1", message);
}

static bool drop_type_ok(uv_fn_val *fnv, const uv_sexpr *at,
                         const uv_sem_type *type) {
  if (!uv_sem_type_droppable(type)) {
    return val_fail(fnv->validator, at, UV_DIAG_E_LINEAR_DROP, "V4",
                    "value cannot be dropped");
  }
  return true;
}

/* Place keys and loan conflict helpers. */

static bool key_append_atom(uv_fn_val *fnv, uv_buf *buf,
                            const uv_sexpr *atom) {
  if (!is_atom(atom)) {
    return false;
  }
  if (!uv_buf_append(buf, atom->as.atom.data, atom->as.atom.len)) {
    val_oom(fnv->validator);
    return false;
  }
  return true;
}

static bool build_place_key(uv_fn_val *fnv, const uv_sexpr *expr,
                            uv_buf *buf) {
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
  const uv_sexpr **items = (const uv_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  if (atom_is(items[0], "field") && len == 3) {
    if (!build_place_key(fnv, items[1], buf)) {
      return false;
    }
    return uv_buf_append_byte(buf, (unsigned char)'.') &&
           key_append_atom(fnv, buf, items[2]);
  }
  if (atom_is(items[0], "index") && len == 3) {
    if (!build_place_key(fnv, items[1], buf)) {
      return false;
    }
    return uv_buf_append_byte(buf, (unsigned char)'[') &&
           key_append_atom(fnv, buf, items[2]) &&
           uv_buf_append_byte(buf, (unsigned char)']');
  }
  if (atom_is(items[0], "variant") && len == 4) {
    if (!build_place_key(fnv, items[1], buf)) {
      return false;
    }
    return uv_buf_append_byte(buf, (unsigned char)'?') &&
           key_append_atom(fnv, buf, items[2]) &&
           uv_buf_append_byte(buf, (unsigned char)'.') &&
           key_append_atom(fnv, buf, items[3]);
  }
  return false;
}

static bool place_key_copy(uv_fn_val *fnv, const uv_sexpr *expr,
                           const char **out, size_t *out_len) {
  uv_buf buf;
  uv_buf_init(&buf);
  bool ok = build_place_key(fnv, expr, &buf);
  if (!ok) {
    uv_buf_free(&buf);
    return false;
  }
  const size_t len = buf.len;
  char *copy = (char *)uv_arena_alloc(fnv->validator->checker->arena,
                                      len == 0 ? 1 : len, 1);
  if (copy == NULL) {
    uv_buf_free(&buf);
    val_oom(fnv->validator);
    return false;
  }
  if (len > 0) {
    memcpy(copy, buf.data, len);
  }
  uv_buf_free(&buf);
  *out = copy;
  *out_len = len;
  return true;
}

static bool key_copy_text(uv_fn_val *fnv, const char *prefix,
                          const uv_sexpr *atom, const char **out,
                          size_t *out_len) {
  uv_buf buf;
  uv_buf_init(&buf);
  const size_t prefix_len = strlen(prefix);
  bool ok = uv_buf_append(&buf, prefix, prefix_len) &&
            key_append_atom(fnv, &buf, atom);
  if (!ok) {
    uv_buf_free(&buf);
    val_oom(fnv->validator);
    return false;
  }
  char *copy = (char *)uv_arena_alloc(fnv->validator->checker->arena,
                                      buf.len == 0 ? 1 : buf.len, 1);
  if (copy == NULL) {
    uv_buf_free(&buf);
    val_oom(fnv->validator);
    return false;
  }
  memcpy(copy, buf.data, buf.len);
  *out_len = buf.len;
  uv_buf_free(&buf);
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

static size_t find_place_index(const uv_fn_val *fnv, const char *key,
                               size_t len) {
  for (size_t i = 0; i < fnv->place_count; ++i) {
    if (fnv->places[i].len == len &&
        memcmp(fnv->places[i].key, key, len) == 0) {
      return i;
    }
  }
  return (size_t)-1;
}

static size_t place_key_index(uv_fn_val *fnv, const uv_sexpr *expr) {
  uv_buf buf;
  uv_buf_init(&buf);
  if (!build_place_key(fnv, expr, &buf)) {
    uv_buf_free(&buf);
    return (size_t)-1;
  }
  const size_t index = find_place_index(
      fnv, (const char *)buf.data, buf.len);
  uv_buf_free(&buf);
  return index;
}

static uv_place_state place_effective(const uv_fn_val *fnv,
                                      const uv_val_state *state,
                                      size_t index) {
  size_t best_len = 0;
  bool found = false;
  uint8_t best = (uint8_t)UV_PLACE_UNINIT;
  for (size_t j = 0; j < fnv->place_count; ++j) {
    if (state->places[j] == (uint8_t)UV_PLACE_INHERIT) {
      continue;
    }
    if (!key_is_prefix(fnv->places[j].key, fnv->places[j].len,
                       fnv->places[index].key, fnv->places[index].len)) {
      continue;
    }
    if (!found || fnv->places[j].len > best_len) {
      found = true;
      best = state->places[j];
      best_len = fnv->places[j].len;
    }
  }
  return (uv_place_state)best;
}

static bool place_fully_initialized(const uv_fn_val *fnv,
                                    const uv_val_state *state,
                                    size_t index) {
  if (place_effective(fnv, state, index) != UV_PLACE_INIT) {
    return false;
  }
  for (size_t j = 0; j < fnv->place_count; ++j) {
    if (j == index || !key_is_prefix(fnv->places[index].key,
                                     fnv->places[index].len,
                                     fnv->places[j].key,
                                     fnv->places[j].len)) {
      continue;
    }
    if (place_effective(fnv, state, j) != UV_PLACE_INIT) {
      return false;
    }
  }
  return true;
}

static bool place_can_store(const uv_fn_val *fnv, const uv_val_state *state,
                            size_t index) {
  const uv_place_state current = place_effective(fnv, state, index);
  if (current == UV_PLACE_INIT || current == UV_PLACE_CONFLICT) {
    return false;
  }
  for (size_t j = 0; j < fnv->place_count; ++j) {
    if (j == index || !key_is_prefix(fnv->places[index].key,
                                     fnv->places[index].len,
                                     fnv->places[j].key,
                                     fnv->places[j].len)) {
      continue;
    }
    const uv_place_state descendant = place_effective(fnv, state, j);
    if (descendant == UV_PLACE_INIT || descendant == UV_PLACE_CONFLICT) {
      return false;
    }
  }
  return true;
}

static void place_set_subtree(uv_fn_val *fnv, uv_val_state *state,
                              size_t index, uv_place_state value) {
  for (size_t j = 0; j < fnv->place_count; ++j) {
    if (j == index) {
      state->places[j] = (uint8_t)value;
    } else if (key_is_prefix(fnv->places[index].key, fnv->places[index].len,
                             fnv->places[j].key, fnv->places[j].len)) {
      state->places[j] = (uint8_t)UV_PLACE_INHERIT;
    }
  }
}

static bool register_place_node(uv_fn_val *fnv, const char *key, size_t len,
                                uv_place_node **head, size_t *count) {
  for (uv_place_node *node = *head; node != NULL; node = node->next) {
    if (node->len == len && memcmp(node->key, key, len) == 0) {
      return true;
    }
  }
  uv_place_node *node = (uv_place_node *)val_alloc(
      fnv->validator, 1, sizeof(uv_place_node), _Alignof(uv_place_node));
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

static bool collect_place_operand(uv_fn_val *fnv, const uv_sexpr *place,
                                  uv_place_node **head, size_t *count) {
  const char *key = NULL;
  size_t len = 0;
  if (!place_key_copy(fnv, place, &key, &len)) {
    return true;
  }
  return register_place_node(fnv, key, len, head, count);
}

static bool build_place_infos(uv_fn_val *fnv) {
  uv_place_node *head = NULL;
  size_t count = 0;
  for (size_t i = 0; i < fnv->local_count; ++i) {
    const char *key = NULL;
    size_t len = 0;
    if (!key_copy_text(fnv, "$", fnv->locals[i].name, &key, &len) ||
        !register_place_node(fnv, key, len, &head, &count)) {
      return false;
    }
  }

  const uv_fn_ctx *fc = fnv->fc;
  for (size_t oi = 0; oi < fc->order_count; ++oi) {
    const uv_sexpr *block = fc->blocks[fc->order[oi]].form;
    const size_t len = block->as.list.len;
    for (size_t j = 2; j + 1 < len; ++j) {
      const uv_sexpr *instr = block->as.list.items[j];
      const uv_sexpr *op = instruction_op_form(instr);
      if (!is_list(op) || op->as.list.len == 0 ||
          !is_atom(op->as.list.items[0])) {
        continue;
      }
      const uv_sexpr **items = (const uv_sexpr **)op->as.list.items;
      const size_t op_len = op->as.list.len;
      const uv_sexpr *head_atom = items[0];
      if ((atom_is(head_atom, "copy") || atom_is(head_atom, "move") ||
           atom_is(head_atom, "store")) && op_len >= 2) {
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
      }
    }
  }

  fnv->place_count = count;
  if (count > 0) {
    fnv->places = (uv_place_info *)val_alloc(fnv->validator, count,
                                             sizeof(uv_place_info),
                                             _Alignof(uv_place_info));
    if (fnv->places == NULL) {
      return false;
    }
    size_t idx = 0;
    for (uv_place_node *node = head; node != NULL; node = node->next) {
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
  return status == (uint8_t)UV_LOAN_ACTIVE || status == (uint8_t)UV_LOAN_MAYBE;
}

static bool loan_is_mut(const uv_fn_val *fnv, size_t loan_index) {
  return fnv->loans[loan_index].is_mut;
}

/* Forward declarations for state helpers used by transfer. */
static bool check_temp_uses(uv_fn_val *fnv, const uv_val_state *state,
                            const uv_sexpr *expr, bool report);
static bool check_access_conflict(uv_fn_val *fnv, const uv_val_state *state,
                                  const uv_sexpr *place, bool is_write,
                                  bool report);
static bool check_region_usable(uv_fn_val *fnv, const uv_val_state *state,
                                const uv_sexpr *region, bool report,
                                const uv_sexpr *at);

static bool loan_region_matches(const uv_fn_val *fnv, size_t loan_index,
                                const uv_sexpr *region) {
  return fnv->loans[loan_index].region != NULL &&
         atoms_equal(fnv->loans[loan_index].region, region);
}

static bool check_region_usable(uv_fn_val *fnv, const uv_val_state *state,
                                const uv_sexpr *region, bool report,
                                const uv_sexpr *at) {
  const size_t idx = find_region_index(fnv, region);
  if (idx == (size_t)-1) {
    return true;
  }
  if (state->regions[idx] == (uint8_t)UV_REGION_OPEN) {
    return true;
  }
  if (report) {
    val_fail(fnv->validator, at, UV_DIAG_E_LOAN_OUTLIVES_REGION, "V7",
             "region is not live at this point");
  }
  return false;
}

static bool check_region_close(uv_fn_val *fnv, const uv_val_state *state,
                               const uv_sexpr *token, bool report,
                               const uv_sexpr *at) {
  if (!is_atom(token) || !is_temp_atom(token)) {
    if (report) {
      val_fail(fnv->validator, at, UV_DIAG_E_REGION_CLOSE_LIVE, "V9",
               "region.close requires a region token temporary");
    }
    return false;
  }
  const size_t temp_idx = find_temp_info(fnv, token);
  if (temp_idx == (size_t)-1 || fnv->temps[temp_idx].token_region == NULL) {
    if (report) {
      val_fail(fnv->validator, at, UV_DIAG_E_REGION_CLOSE_LIVE, "V9",
               "region.close requires a region token temporary");
    }
    return false;
  }
  const uv_sexpr *region = fnv->temps[temp_idx].token_region;
  const size_t region_idx = find_region_index(fnv, region);
  if (region_idx == (size_t)-1) {
    if (report) {
      val_fail(fnv->validator, at, UV_DIAG_E_REGION_CLOSE_LIVE, "V9",
               "region token does not name a dynamic region");
    }
    return false;
  }
  if (state->regions[region_idx] != (uint8_t)UV_REGION_OPEN) {
    if (report) {
      val_fail(fnv->validator, at, UV_DIAG_E_REGION_CLOSE_LIVE, "V9",
               "region is not open on every path");
    }
    return false;
  }
  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (loan_is_live(state->loans[i]) &&
        loan_region_matches(fnv, i, region)) {
      if (report) {
        val_fail(fnv->validator, at, UV_DIAG_E_REGION_CLOSE_LIVE, "V9",
                 "cannot close region while a loan is still active");
      }
      return false;
    }
  }
  return true;
}

static bool check_temp_uses(uv_fn_val *fnv, const uv_val_state *state,
                            const uv_sexpr *expr, bool report) {
  if (is_atom(expr)) {
    if (!is_temp_atom(expr)) {
      return true;
    }
    const size_t idx = find_temp_info(fnv, expr);
    if (idx == (size_t)-1) {
      return true;
    }
    const uv_temp_info *info = &fnv->temps[idx];
    if (info->origin_loan != (size_t)-1 &&
        state->loans[info->origin_loan] != (uint8_t)UV_LOAN_ACTIVE) {
      if (report) {
        val_fail(fnv->validator, expr, UV_DIAG_E_LOAN_AFTER_END, "V6",
                 "reference used after its loan ended or on a non-active path");
      }
      return false;
    }
    if (info->origin_loan != (size_t)-1) {
      for (size_t ci = 0; ci < fnv->loan_count; ++ci) {
        if (fnv->loans[ci].parent_loan == info->origin_loan &&
            loan_is_live(state->loans[ci])) {
          if (report) {
            val_fail(fnv->validator, expr, UV_DIAG_E_LOAN_CONFLICT, "V6",
                     "parent reference used while a child loan is active");
          }
          return false;
        }
      }
    }
    if (info->type != NULL) {
      uv_sem_kind kind = info->type->kind;
      if (kind == UV_SEM_REF || kind == UV_SEM_REF_MUT ||
          kind == UV_SEM_SLICE || kind == UV_SEM_SLICE_MUT ||
          kind == UV_SEM_LIBRARY || kind == UV_SEM_EXTERN_FN) {
        const uv_sexpr *region = info->type->region;
        const size_t region_idx = find_region_index(fnv, region);
        if (region_idx != (size_t)-1 &&
            state->regions[region_idx] != (uint8_t)UV_REGION_OPEN) {
          if (report) {
            const bool library =
                kind == UV_SEM_LIBRARY || kind == UV_SEM_EXTERN_FN;
            val_fail(fnv->validator, expr,
                     library ? UV_DIAG_E_LIBRARY_CLOSE_LIVE
                             : UV_DIAG_E_REGION_CLOSE_LIVE,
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

static bool check_access_conflict(uv_fn_val *fnv, const uv_val_state *state,
                                  const uv_sexpr *place, bool is_write,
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
        val_fail(fnv->validator, place, UV_DIAG_E_LOAN_CONFLICT, "V5",
                 "place conflicts with an active loan");
      }
      return false;
    }
  }
  return true;
}

static bool check_loan_key_conflict(uv_fn_val *fnv,
                                    const uv_val_state *state,
                                    const char *key, size_t key_len,
                                    bool is_mut, size_t skip_index,
                                    bool report, const uv_sexpr *at) {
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
        val_fail(fnv->validator, at, UV_DIAG_E_LOAN_CONFLICT, "V5",
                 "new loan conflicts with an active loan");
      }
      return false;
    }
  }
  return true;
}

static bool check_new_loan_conflict(uv_fn_val *fnv,
                                    const uv_val_state *state,
                                    const uv_sexpr *place, bool is_mut,
                                    bool report, const uv_sexpr *at) {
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
        val_fail(fnv->validator, at, UV_DIAG_E_LOAN_CONFLICT, "V5",
                 "new loan conflicts with an active loan");
      }
      return false;
    }
  }
  return true;
}

static bool parse_integer_literal(const uv_sexpr *atom,
                                  const uv_sem_type *type,
                                  int64_t *signed_out, uint64_t *unsigned_out) {
  if (!is_atom(atom) || atom->as.atom.len == 0 || type == NULL ||
      type->kind != UV_SEM_INT || type->bits > 64) {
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

static bool cmp_op_from_atom(const uv_sexpr *atom, uv_cmp_op *out) {
  if (atom_is(atom, "eq")) {
    *out = UV_CMP_EQ;
  } else if (atom_is(atom, "ne")) {
    *out = UV_CMP_NE;
  } else if (atom_is(atom, "lt")) {
    *out = UV_CMP_LT;
  } else if (atom_is(atom, "le")) {
    *out = UV_CMP_LE;
  } else if (atom_is(atom, "gt")) {
    *out = UV_CMP_GT;
  } else if (atom_is(atom, "ge")) {
    *out = UV_CMP_GE;
  } else {
    return false;
  }
  return true;
}

static bool prepare_proof_info(uv_fn_val *fnv) {
  const uv_fn_ctx *fc = fnv->fc;
  if (fnv->temp_count > 0) {
    fnv->cmps = (uv_cmp_info *)val_alloc(fnv->validator, fnv->temp_count,
                                         sizeof(uv_cmp_info),
                                         _Alignof(uv_cmp_info));
    if (fnv->cmps == NULL) {
      return false;
    }
  }
  fnv->cmp_count = 0;

  for (size_t oi = 0; oi < fc->order_count; ++oi) {
    const uv_sexpr *block = fc->blocks[fc->order[oi]].form;
    const size_t len = block->as.list.len;
    for (size_t j = 2; j + 1 < len; ++j) {
      const uv_sexpr *instr = block->as.list.items[j];
      const uv_sexpr *op = instruction_op_form(instr);
      if (!is_list(op) || op->as.list.len == 0 ||
          !is_atom(op->as.list.items[0]) ||
          !is_form(instr, "let") || instr->as.list.len != 3 ||
          !is_temp_atom(instr->as.list.items[1])) {
        continue;
      }
      const uv_sexpr **items = (const uv_sexpr **)op->as.list.items;
      const uv_sexpr *head = items[0];
      const size_t ti = find_temp_info(fnv, instr->as.list.items[1]);
      if (ti == (size_t)-1) {
        continue;
      }
      if (atom_is(head, "const") && op->as.list.len == 3) {
        uv_sem_type *type = fnv->temps[ti].type;
        if (type != NULL && type->kind == UV_SEM_INT && type->bits <= 64) {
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
        uv_cmp_op cmp_op;
        const size_t a = find_temp_info(fnv, items[3]);
        const size_t b = find_temp_info(fnv, items[4]);
        if (cmp_op_from_atom(items[1], &cmp_op) && a != (size_t)-1 &&
            b != (size_t)-1 && fnv->temps[a].type != NULL &&
            fnv->temps[a].type->kind == UV_SEM_INT &&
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

static bool region_escapes(uv_fn_val *fnv, const uv_sexpr *region) {
  return atom_is(region, "frame") ||
         find_region_index(fnv, region) != (size_t)-1;
}

static bool type_escapes_rec(uv_fn_val *fnv, const uv_sem_type *type,
                             const uv_named_type **visited, size_t depth) {
  if (type == NULL || depth > 16) {
    return false;
  }
  switch (type->kind) {
    case UV_SEM_UNIT:
    case UV_SEM_BOOL:
    case UV_SEM_INT:
    case UV_SEM_FLOAT:
    case UV_SEM_STRING:
    case UV_SEM_REGION_TOKEN:
      return false;
    case UV_SEM_REF:
    case UV_SEM_REF_MUT:
    case UV_SEM_SLICE:
    case UV_SEM_SLICE_MUT:
      if (region_escapes(fnv, type->region)) {
        return true;
      }
      return type_escapes_rec(fnv, type->inner, visited, depth + 1);
    case UV_SEM_OWN:
    case UV_SEM_SHARED:
    case UV_SEM_RESULT:
    case UV_SEM_PTR:
    case UV_SEM_PTR_MUT:
      return type_escapes_rec(fnv, type->inner, visited, depth + 1);
    case UV_SEM_LIBRARY:
    case UV_SEM_EXTERN_FN:
      return region_escapes(fnv, type->region);
    case UV_SEM_FFI_AGG:
    case UV_SEM_CALLBACK_FN:
      return false;
    case UV_SEM_ARRAY:
      return type_escapes_rec(fnv, type->element, visited, depth + 1);
    case UV_SEM_NAMED: {
      const uv_named_type *named = type->named;
      if (named == NULL || named->kind == UV_NAMED_OPAQUE) {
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
      const uv_named_type *next_visited[16];
      for (size_t i = 0; i < depth; ++i) {
        next_visited[i] = visited[i];
      }
      next_visited[depth] = named;
      const uv_sexpr *decl = named->decl;
      if (named->kind == UV_NAMED_STRUCT) {
        for (size_t i = 3; i < decl->as.list.len; ++i) {
          const uv_sexpr *field = decl->as.list.items[i];
          uv_sem_type *field_type = NULL;
          if (uv_check_resolve_unscoped_type(fnv->validator->checker,
                                             field->as.list.items[2],
                                             &field_type) &&
              type_escapes_rec(fnv, field_type, next_visited, depth + 1)) {
            return true;
          }
        }
      } else {
        for (size_t i = 3; i < decl->as.list.len; ++i) {
          const uv_sexpr *variant = decl->as.list.items[i];
          for (size_t j = 2; j < variant->as.list.len; ++j) {
            const uv_sexpr *field = variant->as.list.items[j];
            uv_sem_type *field_type = NULL;
            if (uv_check_resolve_unscoped_type(fnv->validator->checker,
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

static bool type_contains_escaping_region(uv_fn_val *fnv,
                                          const uv_sem_type *type) {
  const uv_named_type *visited[16] = {NULL};
  return type_escapes_rec(fnv, type, visited, 0);
}

static bool check_return_region(uv_fn_val *fnv, const uv_sexpr *term) {
  if (!is_form(term, "return") || term->as.list.len != 2) {
    return true;
  }
  const uv_sexpr *value = term->as.list.items[1];
  const size_t idx = find_temp_info(fnv, value);
  if (idx == (size_t)-1 || fnv->temps[idx].type == NULL) {
    return true;
  }
  if (type_contains_escaping_region(fnv, fnv->temps[idx].type)) {
    return val_fail(fnv->validator, value, UV_DIAG_E_REGION_ESCAPE, "V8",
                    "reference to frame or dynamic region escapes by return");
  }
  return true;
}

static bool transfer_op(uv_fn_val *fnv, const uv_sexpr *form,
                        size_t instr_index, uv_val_state *state, bool report);

static void temp_bitset_set(uint64_t *bits, size_t index) {
  bits[index / 64] |= (uint64_t)1 << (index % 64);
}

static void temp_bitset_clear(uint64_t *bits, size_t index) {
  bits[index / 64] &= ~((uint64_t)1 << (index % 64));
}

static bool temp_bitset_test(const uint64_t *bits, size_t index) {
  return (bits[index / 64] & ((uint64_t)1 << (index % 64))) != 0;
}

static void collect_temp_tokens(uv_fn_val *fnv, const uv_sexpr *expr,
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

static bool compute_temp_liveness(uv_fn_val *fnv) {
  const uv_fn_ctx *fc = fnv->fc;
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
    const uv_sexpr *block = fc->blocks[b].form;
    const size_t len = block->as.list.len;
    uint64_t *uses = fnv->block_use + b * words;
    uint64_t *defs = fnv->block_def + b * words;
    for (size_t j = 2; j + 1 < len; ++j) {
      const uv_sexpr *instr = block->as.list.items[j];
      const uv_sexpr *op = instruction_op_form(instr);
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

static bool temp_live_after(uv_fn_val *fnv, size_t block, size_t instr_index,
                            size_t temp_index) {
  if (fnv->temp_count == 0) {
    return false;
  }
  const uv_fn_ctx *fc = fnv->fc;
  const size_t words = fnv->live_words;
  uint64_t *live = (uint64_t *)val_alloc(fnv->validator, words,
                                         sizeof(uint64_t),
                                         _Alignof(uint64_t));
  if (live == NULL) {
    return false;
  }
  memcpy(live, fnv->live_out + block * words, words * sizeof(uint64_t));
  const uv_sexpr *block_form = fc->blocks[block].form;
  const size_t len = block_form->as.list.len;
  collect_temp_tokens(fnv, block_form->as.list.items[len - 1], live);
  for (size_t k = len - 2; k > instr_index; --k) {
    const uv_sexpr *instr = block_form->as.list.items[k];
    const uv_sexpr *op = instruction_op_form(instr);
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

static bool fact_is_true(const uv_val_state *state, size_t cmp_index) {
  return temp_bitset_test(state->facts_true, cmp_index);
}

static void set_cmp_fact(uv_fn_val *fnv, uv_val_state *state,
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

static bool temp_const_info(const uv_fn_val *fnv, size_t ti,
                            bool *is_signed, int64_t *sval,
                            uint64_t *uval) {
  if (ti == (size_t)-1 || ti >= fnv->temp_count ||
      !fnv->temps[ti].has_const || fnv->temps[ti].type == NULL) {
    return false;
  }
  const uv_sem_type *type = fnv->temps[ti].type;
  if (type->kind != UV_SEM_INT || type->bits > 64) {
    return false;
  }
  *is_signed = type->is_signed;
  *sval = fnv->temps[ti].const_sval;
  *uval = fnv->temps[ti].const_uval;
  return true;
}

static bool cmp_other_const(const uv_fn_val *fnv, const uv_cmp_info *ci,
                            size_t ti, bool *is_signed, int64_t *sval,
                            uint64_t *uval) {
  const size_t other = ci->a == ti ? ci->b : ci->a;
  return temp_const_info(fnv, other, is_signed, sval, uval);
}

static bool prove_less(const uv_fn_val *fnv, const uv_val_state *state,
                       size_t ti, size_t bound) {
  if (ti == (size_t)-1 || ti >= fnv->temp_count ||
      fnv->temps[ti].type == NULL ||
      fnv->temps[ti].type->kind != UV_SEM_INT ||
      fnv->temps[ti].type->bits > 64) {
    return false;
  }
  const uv_sem_type *type = fnv->temps[ti].type;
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
        !uv_sem_type_equal(fnv->cmps[i].type, type)) {
      continue;
    }
    const uv_cmp_info *ci = &fnv->cmps[i];
    bool other_signed = false;
    int64_t other_s = 0;
    uint64_t other_u = 0;
    if (!cmp_other_const(fnv, ci, ti, &other_signed, &other_s, &other_u)) {
      continue;
    }
    if (ci->a == ti) {
      if (type->is_signed) {
        if (ci->op == UV_CMP_LT && other_s <= (int64_t)bound) {
          return true;
        }
        if (ci->op == UV_CMP_LE && other_s < (int64_t)bound) {
          return true;
        }
      } else {
        if (ci->op == UV_CMP_LT && other_u <= (uint64_t)bound) {
          return true;
        }
        if (ci->op == UV_CMP_LE && other_u < (uint64_t)bound) {
          return true;
        }
      }
    } else if (ci->b == ti) {
      if (type->is_signed) {
        if (ci->op == UV_CMP_GT && other_s <= (int64_t)bound) {
          return true;
        }
        if (ci->op == UV_CMP_GE && other_s < (int64_t)bound) {
          return true;
        }
      } else {
        if (ci->op == UV_CMP_GT && other_u <= (uint64_t)bound) {
          return true;
        }
        if (ci->op == UV_CMP_GE && other_u < (uint64_t)bound) {
          return true;
        }
      }
    }
  }
  return false;
}

static bool prove_nonnegative(const uv_fn_val *fnv,
                              const uv_val_state *state, size_t ti) {
  if (ti == (size_t)-1 || ti >= fnv->temp_count ||
      fnv->temps[ti].type == NULL ||
      fnv->temps[ti].type->kind != UV_SEM_INT ||
      fnv->temps[ti].type->bits > 64) {
    return false;
  }
  const uv_sem_type *type = fnv->temps[ti].type;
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
        !uv_sem_type_equal(fnv->cmps[i].type, type)) {
      continue;
    }
    const uv_cmp_info *ci = &fnv->cmps[i];
    bool other_signed = false;
    int64_t other_s = 0;
    uint64_t other_u = 0;
    if (!cmp_other_const(fnv, ci, ti, &other_signed, &other_s, &other_u)) {
      continue;
    }
    if (ci->op == UV_CMP_GE && other_s >= 0) {
      return true;
    }
    if (ci->op == UV_CMP_GT && other_s >= -1) {
      return true;
    }
  }
  return false;
}

static bool prove_nonzero_facts(const uv_fn_val *fnv,
                                const uv_val_state *state, size_t ti) {
  if (ti == (size_t)-1 || ti >= fnv->temp_count ||
      fnv->temps[ti].type == NULL ||
      fnv->temps[ti].type->kind != UV_SEM_INT) {
    return false;
  }
  if (fnv->temps[ti].has_const) {
    return fnv->temps[ti].type->is_signed
               ? fnv->temps[ti].const_sval != 0
               : fnv->temps[ti].const_uval != 0;
  }
  const uv_sem_type *type = fnv->temps[ti].type;
  for (size_t i = 0; i < fnv->cmp_count; ++i) {
    if (!fact_is_true(state, i) ||
        !uv_sem_type_equal(fnv->cmps[i].type, type)) {
      continue;
    }
    const uv_cmp_info *ci = &fnv->cmps[i];
    bool other_signed = false;
    int64_t other_s = 0;
    uint64_t other_u = 0;
    if (!cmp_other_const(fnv, ci, ti, &other_signed, &other_s, &other_u)) {
      continue;
    }
    const bool other_is_zero = type->is_signed ? other_s == 0 : other_u == 0;
    if (other_is_zero &&
        (ci->op == UV_CMP_NE || ci->op == UV_CMP_LT || ci->op == UV_CMP_GT)) {
      return true;
    }
  }
  return false;
}

static bool prove_not_signed_value(const uv_fn_val *fnv,
                                   const uv_val_state *state, size_t ti,
                                   int64_t value) {
  if (ti == (size_t)-1 || ti >= fnv->temp_count ||
      fnv->temps[ti].type == NULL ||
      fnv->temps[ti].type->kind != UV_SEM_INT ||
      !fnv->temps[ti].type->is_signed) {
    return false;
  }
  const uv_sem_type *type = fnv->temps[ti].type;
  if (fnv->temps[ti].has_const) {
    return fnv->temps[ti].const_sval != value;
  }
  for (size_t i = 0; i < fnv->cmp_count; ++i) {
    if (!fact_is_true(state, i) ||
        !uv_sem_type_equal(fnv->cmps[i].type, type)) {
      continue;
    }
    const uv_cmp_info *ci = &fnv->cmps[i];
    bool other_signed = false;
    int64_t other_s = 0;
    uint64_t other_u = 0;
    if (!cmp_other_const(fnv, ci, ti, &other_signed, &other_s, &other_u)) {
      continue;
    }
    if (other_s == value &&
        (ci->op == UV_CMP_NE || ci->op == UV_CMP_LT || ci->op == UV_CMP_GT)) {
      return true;
    }
    if (value < 0 && ci->a == ti && ci->op == UV_CMP_GE && other_s >= 0) {
      return true;
    }
    if (value < 0 && ci->b == ti && ci->op == UV_CMP_LE && other_s >= 0) {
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

typedef struct uv_int_range {
  bool is_signed;
  int64_t slo;
  int64_t shi;
  uint64_t ulo;
  uint64_t uhi;
} uv_int_range;

static uv_cmp_op flip_cmp_op(uv_cmp_op op) {
  switch (op) {
    case UV_CMP_LT:
      return UV_CMP_GT;
    case UV_CMP_LE:
      return UV_CMP_GE;
    case UV_CMP_GT:
      return UV_CMP_LT;
    case UV_CMP_GE:
      return UV_CMP_LE;
    default:
      return op;
  }
}

static bool range_for_temp(const uv_fn_val *fnv, const uv_val_state *state,
                           const uv_sem_type *type, size_t ti,
                           uv_int_range *out) {
  if (type == NULL || type->kind != UV_SEM_INT || type->bits > 32) {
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
        !uv_sem_type_equal(fnv->cmps[i].type, type)) {
      continue;
    }
    const uv_cmp_info *ci = &fnv->cmps[i];
    bool other_signed = false;
    int64_t other_s = 0;
    uint64_t other_u = 0;
    if (!cmp_other_const(fnv, ci, ti, &other_signed, &other_s, &other_u)) {
      continue;
    }
    uv_cmp_op op = ci->op;
    if (ci->b == ti) {
      op = flip_cmp_op(op);
    }
    if (type->is_signed) {
      switch (op) {
        case UV_CMP_EQ:
          if (other_s > out->slo) {
            out->slo = other_s;
          }
          if (other_s < out->shi) {
            out->shi = other_s;
          }
          break;
        case UV_CMP_LT:
          if (other_s == INT64_MIN) {
            return false;
          }
          if (other_s - 1 < out->shi) {
            out->shi = other_s - 1;
          }
          break;
        case UV_CMP_LE:
          if (other_s < out->shi) {
            out->shi = other_s;
          }
          break;
        case UV_CMP_GT:
          if (other_s == INT64_MAX) {
            return false;
          }
          if (other_s + 1 > out->slo) {
            out->slo = other_s + 1;
          }
          break;
        case UV_CMP_GE:
          if (other_s > out->slo) {
            out->slo = other_s;
          }
          break;
        default:
          break;
      }
    } else {
      switch (op) {
        case UV_CMP_EQ:
          if (other_u > out->ulo) {
            out->ulo = other_u;
          }
          if (other_u < out->uhi) {
            out->uhi = other_u;
          }
          break;
        case UV_CMP_LT:
          if (other_u == 0) {
            return false;
          }
          if (other_u - 1 < out->uhi) {
            out->uhi = other_u - 1;
          }
          break;
        case UV_CMP_LE:
          if (other_u < out->uhi) {
            out->uhi = other_u;
          }
          break;
        case UV_CMP_GT:
          if (other_u == UINT64_MAX) {
            return false;
          }
          if (other_u + 1 > out->ulo) {
            out->ulo = other_u + 1;
          }
          break;
        case UV_CMP_GE:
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

static bool prove_range_arith(const uv_fn_val *fnv,
                              const uv_val_state *state,
                              const uv_sem_type *type, const uv_sexpr *op,
                              size_t a_ti, size_t b_ti) {
  uv_int_range a;
  uv_int_range b;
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

static bool prove_div_proven(const uv_fn_val *fnv, const uv_val_state *state,
                             const uv_sem_type *type, size_t a_ti,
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

static bool prove_arith_op(uv_fn_val *fnv, const uv_val_state *state,
                           const uv_sexpr *op, const uv_sem_type *type,
                           size_t a_ti, size_t b_ti) {
  const uv_sexpr **items = (const uv_sexpr **)op->as.list.items;
  const uv_sexpr *op_atom = items[2];
  if (atom_is(op_atom, "add") || atom_is(op_atom, "sub") ||
      atom_is(op_atom, "mul")) {
    return prove_range_arith(fnv, state, type, op_atom, a_ti, b_ti);
  }
  if (atom_is(op_atom, "div") || atom_is(op_atom, "rem")) {
    return prove_div_proven(fnv, state, type, a_ti, b_ti);
  }
  return false;
}

static bool prove_shift(uv_fn_val *fnv, const uv_val_state *state,
                        const uv_sem_type *type, size_t shift_ti) {
  if (type == NULL || type->kind != UV_SEM_INT || type->bits == 0) {
    return false;
  }
  if (type->is_signed && !prove_nonnegative(fnv, state, shift_ti)) {
    return false;
  }
  return prove_less(fnv, state, shift_ti, type->bits);
}

static bool prove_index_place(uv_fn_val *fnv, const uv_val_state *state,
                              const uv_sexpr *place, size_t index_ti) {
  uv_sem_type *place_type = NULL;
  if (!uv_check_resolve_place(fnv->fc, place, &place_type) ||
      place_type == NULL || place_type->kind != UV_SEM_ARRAY) {
    return false;
  }
  const size_t length = place_type->length;
  const uv_sem_type *index_type = fnv->temps[index_ti].type;
  if (index_type == NULL || index_type->kind != UV_SEM_INT ||
      index_type->bits > 64) {
    return false;
  }
  if (index_type->is_signed &&
      !prove_nonnegative(fnv, state, index_ti)) {
    return false;
  }
  return prove_less(fnv, state, index_ti, length);
}

static bool edge_bool_fact(uv_fn_val *fnv, size_t from, size_t to,
                           size_t *cmp_index, bool *truth) {
  const uv_sexpr *block = fnv->fc->blocks[from].form;
  const uv_sexpr *term = block->as.list.items[block->as.list.len - 1];
  if (!is_form(term, "switch") || term->as.list.len < 3) {
    return false;
  }
  const uv_sexpr *scrutinee = term->as.list.items[1];
  if (!is_temp_atom(scrutinee)) {
    return false;
  }
  const size_t ti = find_temp_info(fnv, scrutinee);
  if (ti == (size_t)-1 || fnv->temps[ti].cmp_index == (size_t)-1) {
    return false;
  }
  bool seen_true = false;
  bool seen_false = false;
  const uv_sexpr *target_label = fnv->fc->blocks[to].label;
  for (size_t i = 2; i < term->as.list.len; ++i) {
    const uv_sexpr *branch = term->as.list.items[i];
    if (!is_list(branch) || branch->as.list.len == 0 ||
        !is_atom(branch->as.list.items[0])) {
      continue;
    }
    const uv_sexpr **b = (const uv_sexpr **)branch->as.list.items;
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

static bool transfer_op(uv_fn_val *fnv, const uv_sexpr *form,
                        size_t instr_index, uv_val_state *state, bool report) {
  const uv_sexpr *op = instruction_op_form(form);
  if (!is_list(op) || op->as.list.len == 0 ||
      !is_atom(op->as.list.items[0])) {
    return true;
  }
  const uv_sexpr **items = (const uv_sexpr **)op->as.list.items;
  const uv_sexpr *head = items[0];
  const size_t len = op->as.list.len;

  if (is_form(form, "let") && form->as.list.len == 3 &&
      is_temp_atom(form->as.list.items[1])) {
    const size_t ti = find_temp_info(fnv, form->as.list.items[1]);
    if (ti != (size_t)-1 && type_is_owned_temp(fnv->temps[ti].type)) {
      state->temps[ti] = (uint8_t)UV_TEMP_LIVE;
    }
  }

  if (report && (atom_is(head, "arith") || atom_is(head, "shift")) &&
      len == 6 && atom_is(items[1], "proven")) {
    const size_t a_ti = find_temp_info(fnv, items[4]);
    const size_t b_ti = find_temp_info(fnv, items[5]);
    const uv_sem_type *type =
        a_ti != (size_t)-1 ? fnv->temps[a_ti].type : NULL;
    const bool proven =
        atom_is(head, "shift")
            ? prove_shift(fnv, state, type, b_ti)
            : prove_arith_op(fnv, state, op, type, a_ti, b_ti);
    if (!proven) {
      val_fail(fnv->validator, op, UV_DIAG_E_ARITH_PROOF_MISSING, "V13",
               "arithmetic proof obligation not discharged");
      return false;
    }
  }
  if (report && atom_is(head, "unary") && len == 5 &&
      atom_is(items[1], "neg") && atom_is(items[2], "proven")) {
    const size_t a_ti = find_temp_info(fnv, items[4]);
    const uv_sem_type *type =
        a_ti != (size_t)-1 ? fnv->temps[a_ti].type : NULL;
    bool proven = false;
    if (type != NULL && type->kind == UV_SEM_INT && type->is_signed) {
      proven =
          prove_not_signed_value(fnv, state, a_ti,
                                 signed_min_for_bits(type->bits));
    }
    if (!proven) {
      val_fail(fnv->validator, op, UV_DIAG_E_ARITH_PROOF_MISSING, "V13",
               "negation proof obligation not discharged");
      return false;
    }
  }

  if (!atom_is(head, "loan.end") && len >= 2) {
    if (!check_temp_uses(fnv, state, op, report)) {
      return false;
    }
  }

  if (atom_is(head, "copy")) {
    if (len != 2) {
      return true;
    }
    if (!check_access_conflict(fnv, state, items[1], false, report)) {
      return false;
    }
    const size_t index = place_key_index(fnv, items[1]);
    if (index == (size_t)-1) {
      return true;
    }
    if (!place_fully_initialized(fnv, state, index)) {
      if (report) {
        (void)require_place_initialized(fnv, items[1], state, index);
      }
      return false;
    }
    return true;
  }

  if (atom_is(head, "move")) {
    if (len != 2) {
      return true;
    }
    if (!check_access_conflict(fnv, state, items[1], true, report)) {
      return false;
    }
    const size_t index = place_key_index(fnv, items[1]);
    if (index == (size_t)-1) {
      if (report) {
        val_fail(fnv->validator, items[1], UV_DIAG_UNSUPPORTED, "V1",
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
    place_set_subtree(fnv, state, index, UV_PLACE_MOVED);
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
      if (is_list(items[1]) && items[1]->as.list.len >= 1 &&
          atom_is(items[1]->as.list.items[0], "deref")) {
        return consume_temp_operand(fnv, state, items[2], report);
      }
      if (report) {
        val_fail(fnv->validator, op, UV_DIAG_UNSUPPORTED, "V3",
                 "store through an unsupported place is not validated");
      }
      return false;
    }
    if (!place_can_store(fnv, state, index)) {
      if (report) {
        const uv_place_state current = place_effective(fnv, state, index);
        if (current == UV_PLACE_INIT) {
          val_fail(fnv->validator, items[1], UV_DIAG_E_STORE_INITIALIZED, "V3",
                   "store overwrites an initialized local");
        } else if (current == UV_PLACE_CONFLICT) {
          val_fail(fnv->validator, items[1], UV_DIAG_E_INIT_READ, "V3",
                   "store target is initialized on only some paths");
        } else {
          val_fail(fnv->validator, items[1], UV_DIAG_E_STORE_INITIALIZED, "V3",
                   "store overwrites an initialized subplace");
        }
      }
      return false;
    }
    if (!consume_temp_operand(fnv, state, items[2], report)) {
      return false;
    }
    place_set_subtree(fnv, state, index, UV_PLACE_INIT);
    return true;
  }

  if (atom_is(head, "drop")) {
    if (len != 2) {
      return true;
    }
    const uv_sexpr *operand = items[1];
    if (is_atom(operand) && operand->as.atom.len >= 2 &&
        operand->as.atom.data[0] == '%') {
      uv_sem_type *type = NULL;
      if (!uv_check_lookup_temp(fnv->fc, operand, &type)) {
        if (report) {
          fnv->validator->failed = true;
        }
        return false;
      }
      if (report && !drop_type_ok(fnv, operand, type)) {
        return false;
      }
      return consume_temp_operand(fnv, state, operand, report);
    }
    if (!check_access_conflict(fnv, state, operand, true, report)) {
      return false;
    }
    const size_t index = place_key_index(fnv, operand);
    if (index == (size_t)-1) {
      if (report) {
        val_fail(fnv->validator, operand, UV_DIAG_UNSUPPORTED, "V4",
                 "drop through a reference is not validated yet");
      }
      return false;
    }
    if (!place_fully_initialized(fnv, state, index)) {
      /* Dropping a partially moved aggregate is allowed when the remaining
         state is definite (no conflicting initialization paths); it consumes
         the aggregate and drops its remaining fields. */
      const uv_place_state eff = place_effective(fnv, state, index);
      bool conflict = (eff == UV_PLACE_CONFLICT);
      for (size_t j = 0; !conflict && j < fnv->place_count; ++j) {
        if (j != index &&
            key_is_prefix(fnv->places[index].key, fnv->places[index].len,
                          fnv->places[j].key, fnv->places[j].len) &&
            place_effective(fnv, state, j) == UV_PLACE_CONFLICT)
          conflict = true;
      }
      if (eff != UV_PLACE_INIT || conflict) {
        if (report) {
          (void)require_place_initialized(fnv, operand, state, index);
        }
        return false;
      }
    }
    if (report) {
      uv_sem_type *type = NULL;
      if (!uv_check_resolve_place(fnv->fc, operand, &type) ||
          !drop_type_ok(fnv, operand, type)) {
        return false;
      }
    }
    place_set_subtree(fnv, state, index, UV_PLACE_MOVED);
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
      state->loans[loan_idx] = (uint8_t)UV_LOAN_ACTIVE;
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
      state->loans[loan_idx] = (uint8_t)UV_LOAN_ACTIVE;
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
        val_fail(fnv->validator, items[1], UV_DIAG_UNKNOWN_NAME, "NAME",
                 "unknown loan id");
      }
      return false;
    }
    if (state->loans[idx] != (uint8_t)UV_LOAN_ACTIVE) {
      if (report) {
        val_fail(fnv->validator, items[1], UV_DIAG_E_LOAN_AFTER_END, "V6",
                 "loan is not active on every path");
      }
      return false;
    }
    if (report) {
      for (size_t ci = 0; ci < fnv->loan_count; ++ci) {
        if (ci != idx && fnv->loans[ci].parent_loan == idx &&
            loan_is_live(state->loans[ci])) {
          return val_fail(fnv->validator, items[1],
                          UV_DIAG_E_LOAN_END_LIVE_REF, "V6",
                          "loan ends while a child loan is still active");
        }
      }
      for (size_t i = 0; i < fnv->temp_count; ++i) {
        if (fnv->temps[i].origin_loan == idx &&
            temp_live_after(fnv, fnv->fc->current_block, instr_index, i)) {
          return val_fail(fnv->validator, items[1],
                          UV_DIAG_E_LOAN_END_LIVE_REF, "V6",
                          "loan ends while a derived reference is still live");
        }
      }
    }
    state->loans[idx] = (uint8_t)UV_LOAN_INACTIVE;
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
          val_fail(fnv->validator, items[1], UV_DIAG_E_REGION_CLOSE_LIVE, "V9",
                   "unknown dynamic region");
        }
        return false;
      }
      if (state->regions[idx] != (uint8_t)UV_REGION_NOT_OPEN) {
        if (report) {
          val_fail(fnv->validator, items[1], UV_DIAG_E_REGION_CLOSE_LIVE, "V9",
                   "region is opened more than once or on conflicting paths");
        }
        return false;
      }
      state->regions[idx] = (uint8_t)UV_REGION_OPEN;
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
        const uv_sexpr *region = fnv->temps[temp_idx].token_region;
        const size_t region_idx = find_region_index(fnv, region);
        if (report && region_idx != (size_t)-1) {
          for (size_t i = 0; i < fnv->temp_count; ++i) {
            const uv_sem_type *type = fnv->temps[i].type;
            if (type != NULL &&
                (type->kind == UV_SEM_REF || type->kind == UV_SEM_REF_MUT ||
                 type->kind == UV_SEM_SLICE ||
                 type->kind == UV_SEM_SLICE_MUT) &&
                type->region != NULL &&
                atoms_equal(type->region, region) &&
                temp_live_after(fnv, fnv->fc->current_block, instr_index, i)) {
              return val_fail(fnv->validator, items[1],
                              UV_DIAG_E_REGION_CLOSE_LIVE, "V9",
                              "region closes while a reference is still live");
            }
          }
        }
        if (region_idx != (size_t)-1) {
          state->regions[region_idx] = (uint8_t)UV_REGION_CLOSED;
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
        val_fail(fnv->validator, op, UV_DIAG_E_BOUNDS_PROOF_MISSING, "V13",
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
      state->loans[loan_idx] = (uint8_t)UV_LOAN_ACTIVE;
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
      state->loans[loan_idx] = (uint8_t)UV_LOAN_ACTIVE;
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
        val_fail(fnv->validator, items[1], UV_DIAG_E_LIBRARY_CLOSE_LIVE, "V16",
                 "unknown dynamic library region");
      }
      return false;
    }
    if (state->regions[region_idx] != (uint8_t)UV_REGION_NOT_OPEN) {
      if (report) {
        val_fail(fnv->validator, items[1], UV_DIAG_E_LIBRARY_CLOSE_LIVE, "V16",
                 "library region is already opened or closed");
      }
      return false;
    }
    state->regions[region_idx] = (uint8_t)UV_REGION_OPEN;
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
        fnv->temps[handle_idx].type->kind != UV_SEM_LIBRARY) {
      if (report) {
        val_fail(fnv->validator, items[1], UV_DIAG_E_LIBRARY_CLOSE_LIVE, "V16",
                 "lib.close requires a library handle");
      }
      return false;
    }
    const uv_sexpr *region = fnv->temps[handle_idx].type->region;
    const size_t region_idx = find_region_index(fnv, region);
    if (region_idx == (size_t)-1 ||
        state->regions[region_idx] != (uint8_t)UV_REGION_OPEN) {
      if (report) {
        val_fail(fnv->validator, items[1], UV_DIAG_E_LIBRARY_CLOSE_LIVE, "V16",
                 "library region is not open at lib.close");
      }
      return false;
    }
    for (size_t li = 0; li < fnv->loan_count; ++li) {
      if (loan_is_live(state->loans[li]) &&
          loan_region_matches(fnv, li, region)) {
        if (report) {
          val_fail(fnv->validator, items[1], UV_DIAG_E_REGION_CLOSE_LIVE, "V16",
                   "cannot close library while a loan in its region is active");
        }
        return false;
      }
    }
    if (report) {
      for (size_t ti = 0; ti < fnv->temp_count; ++ti) {
        const uv_sem_type *type = fnv->temps[ti].type;
        if (type != NULL && type->kind == UV_SEM_EXTERN_FN &&
            type->region != NULL && atoms_equal(type->region, region) &&
            temp_live_after(fnv, fnv->fc->current_block, instr_index, ti)) {
          return val_fail(fnv->validator, items[1],
                          UV_DIAG_E_LIBRARY_CLOSE_LIVE, "V16",
                          "library closes while a function pointer is still live");
        }
      }
    }
    if (!consume_temp_operand(fnv, state, items[1], report)) {
      return false;
    }
    state->regions[region_idx] = (uint8_t)UV_REGION_CLOSED;
    return true;
  }

  if (atom_is(head, "result.take-ok") || atom_is(head, "result.take-err")) {
    if (len != 2) {
      return true;
    }
    return consume_temp_operand(fnv, state, items[1], report);
  }

  if (atom_is(head, "own.new") || atom_is(head, "shared.new") ||
      atom_is(head, "own.take") || atom_is(head, "own.drop") ||
      atom_is(head, "shared.drop")) {
    if (len != 2) {
      return true;
    }
    return consume_temp_operand(fnv, state, items[1], report);
  }

  if (atom_is(head, "make.struct") || atom_is(head, "make.enum")) {
    const size_t start = atom_is(head, "make.struct") ? 2u : 3u;
    for (size_t i = start; i < len; ++i) {
      const uv_sexpr *field = items[i];
      if (is_list(field) && field->as.list.len == 3 &&
          !consume_temp_operand(fnv, state, field->as.list.items[2],
                                report)) {
        return false;
      }
    }
    return true;
  }

  if (atom_is(head, "make.array")) {
    for (size_t i = 2; i < len; ++i) {
      if (!consume_temp_operand(fnv, state, items[i], report)) {
        return false;
      }
    }
    return true;
  }

  if (atom_is(head, "call")) {
    for (size_t i = 2; i < len; ++i) {
      if (!consume_temp_operand(fnv, state, items[i], report)) {
        return false;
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
  if (atom_is(head, "args.count") && len == 1) return true;
  if (atom_is(head, "json.type") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "json.path_type") || atom_is(head, "json.path_len")) && len == 3) {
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
  if ((atom_is(head, "coro.free") || atom_is(head, "coro.state") || atom_is(head, "coro.done")) && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "coro.set_state") || atom_is(head, "coro.set_done")) && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "coro.slot_get") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "coro.slot_set") && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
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
  if (atom_is(head, "async.timer_new") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "async.timer_read") && len == 2) {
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
  if (atom_is(head, "time.iso8601_utc_or") && len == 3) {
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
  if (atom_is(head, "tls.close") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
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
  if ((atom_is(head, "net.local_port") || atom_is(head, "net.close")) && len == 2) {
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
  if (atom_is(head, "regex.compile") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "regex.match") && len == 3) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report);
  }
  if (atom_is(head, "regex.free") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "zlib.compress_or") || atom_is(head, "zlib.decompress_or")) && len == 4) {
    return consume_temp_operand(fnv, state, items[1], report) &&
           consume_temp_operand(fnv, state, items[2], report) &&
           consume_temp_operand(fnv, state, items[3], report);
  }
  if (atom_is(head, "json.is_valid") || atom_is(head, "json.parse")) {
    return len == 2 && consume_temp_operand(fnv, state, items[1], report);
  }
  if (atom_is(head, "json.free") && len == 2) {
    return consume_temp_operand(fnv, state, items[1], report);
  }
  if ((atom_is(head, "json.path_u64") || atom_is(head, "json.path_i64") ||
       atom_is(head, "json.path_f64") || atom_is(head, "json.path_bool") ||
       atom_is(head, "json.path_string")) && len == 4) {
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
      const uv_sexpr *field = items[i];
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

static bool transfer_block(uv_fn_val *fnv, size_t block_index,
                           uv_val_state *state, bool report) {
  const uv_sexpr *block = fnv->fc->blocks[block_index].form;
  const size_t len = block->as.list.len;
  for (size_t j = 2; j + 1 < len; ++j) {
    if (!transfer_op(fnv, block->as.list.items[j], j, state, report)) {
      return false;
    }
  }
  return true;
}

static uv_val_state *state_alloc(uv_fn_val *fnv) {
  uv_val_state *state = (uv_val_state *)val_alloc(
      fnv->validator, 1, sizeof(uv_val_state), _Alignof(uv_val_state));
  if (state == NULL) {
    return NULL;
  }
  memset(state, 0, sizeof(*state));
  if (fnv->place_count > 0) {
    state->places = (uv_place_state *)val_alloc(
        fnv->validator, fnv->place_count, sizeof(uv_place_state),
        _Alignof(uv_place_state));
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
  if (fnv->fact_words > 0) {
    state->facts_true = (uint64_t *)val_alloc(
        fnv->validator, fnv->fact_words, sizeof(uint64_t),
        _Alignof(uint64_t));
    state->facts_false = (uint64_t *)val_alloc(
        fnv->validator, fnv->fact_words, sizeof(uint64_t),
        _Alignof(uint64_t));
  }
  if ((fnv->place_count > 0 && state->places == NULL) ||
      (fnv->loan_count > 0 && state->loans == NULL) ||
      (fnv->region_count > 0 && state->regions == NULL) ||
      (fnv->temp_count > 0 && state->temps == NULL) ||
      (fnv->fact_words > 0 &&
       (state->facts_true == NULL || state->facts_false == NULL))) {
    return NULL;
  }
  return state;
}

static uv_val_state *state_copy(uv_fn_val *fnv, const uv_val_state *source) {
  uv_val_state *copy = state_alloc(fnv);
  if (copy == NULL) {
    return NULL;
  }
  if (fnv->place_count > 0) {
    memcpy(copy->places, source->places,
           fnv->place_count * sizeof(uv_place_state));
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
  if (fnv->fact_words > 0) {
    memcpy(copy->facts_true, source->facts_true,
           fnv->fact_words * sizeof(uint64_t));
    memcpy(copy->facts_false, source->facts_false,
           fnv->fact_words * sizeof(uint64_t));
  }
  return copy;
}

static bool state_join_into(uv_fn_val *const fnv, uv_val_state *destination,
                            const uv_val_state *source) {
  bool changed = false;
  if (fnv->place_count > 0) {
    uint8_t *joined = (uint8_t *)val_alloc(fnv->validator, fnv->place_count,
                                           1, 1);
    if (joined == NULL) {
      return false;
    }
    for (size_t i = 0; i < fnv->place_count; ++i) {
      uv_place_state a = place_effective(fnv, destination, i);
      uv_place_state b = place_effective(fnv, source, i);
      if (a == b) joined[i] = (uint8_t)a;
      else if ((a == UV_PLACE_UNINIT && b == UV_PLACE_MOVED) ||
               (a == UV_PLACE_MOVED && b == UV_PLACE_UNINIT))
        joined[i] = (uint8_t)UV_PLACE_MOVED;
      else joined[i] = (uint8_t)UV_PLACE_CONFLICT;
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
    if (destination->loans[i] != (uint8_t)UV_LOAN_MAYBE) {
      destination->loans[i] = (uint8_t)UV_LOAN_MAYBE;
      changed = true;
    }
  }
  for (size_t i = 0; i < fnv->region_count; ++i) {
    if (destination->regions[i] != source->regions[i]) {
      destination->regions[i] = (uint8_t)UV_REGION_CONFLICT;
      changed = true;
    }
  }
  for (size_t i = 0; i < fnv->temp_count; ++i) {
    uint8_t a = destination->temps[i];
    uint8_t b = source->temps[i];
    if (a == b) {
      continue;
    }
    uint8_t joined = (uint8_t)UV_TEMP_MAYBE;
    const bool a_live = a == (uint8_t)UV_TEMP_LIVE || a == (uint8_t)UV_TEMP_MAYBE;
    const bool b_live = b == (uint8_t)UV_TEMP_LIVE || b == (uint8_t)UV_TEMP_MAYBE;
    if (!a_live && !b_live) {
      joined = (a == (uint8_t)UV_TEMP_CONSUMED ||
                b == (uint8_t)UV_TEMP_CONSUMED)
                   ? (uint8_t)UV_TEMP_CONSUMED
                   : (uint8_t)UV_TEMP_ABSENT;
    }
    if (destination->temps[i] != joined) {
      destination->temps[i] = joined;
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

static bool cleanup_ok(uv_fn_val *fnv, const uv_sexpr *term,
                       const uv_val_state *state) {
  (void)term;
  for (size_t i = 0; i < fnv->local_count; ++i) {
    if (!uv_sem_type_requires_consumption(fnv->locals[i].type)) {
      continue;
    }
    if (fnv->root_places == NULL) {
      continue;
    }
    const size_t root = fnv->root_places[i];
    const uv_place_state root_state = place_effective(fnv, state, root);
    if (root_state == UV_PLACE_INIT || root_state == UV_PLACE_CONFLICT) {
      return val_fail(fnv->validator, fnv->locals[i].name,
                      UV_DIAG_E_UNCONSUMED_VALUE, "V4",
                      "owned local is not consumed before return");
    }
  }
  for (size_t i = 0; i < fnv->loan_count; ++i) {
    if (loan_is_live(state->loans[i])) {
      return val_fail(fnv->validator, fnv->fc->fn, UV_DIAG_E_LOAN_END_LIVE_REF,
                      "V6", "loan is still active at return");
    }
  }
  for (size_t i = 0; i < fnv->region_count; ++i) {
    uint8_t status = state->regions[i];
    if (status == (uint8_t)UV_REGION_OPEN ||
        status == (uint8_t)UV_REGION_CONFLICT) {
      return val_fail(fnv->validator, fnv->regions[i].name,
                      UV_DIAG_E_UNCONSUMED_VALUE, "V15",
                      "dynamic region is not closed before return");
    }
  }
  for (size_t i = 0; i < fnv->temp_count; ++i) {
    if (!type_is_owned_temp(fnv->temps[i].type)) {
      continue;
    }
    const uint8_t status = state->temps[i];
    if (status == (uint8_t)UV_TEMP_LIVE || status == (uint8_t)UV_TEMP_MAYBE) {
      return val_fail(fnv->validator, fnv->temps[i].name,
                      UV_DIAG_E_UNCONSUMED_VALUE, "V4",
                      "owned temporary is not consumed before return");
    }
  }
  return true;
}

static uv_val_state *initial_state(uv_fn_val *fnv) {
  uv_val_state *state = state_alloc(fnv);
  if (state == NULL) {
    return NULL;
  }
  if (fnv->place_count > 0) {
    memset(state->places, (int)UV_PLACE_INHERIT,
           fnv->place_count * sizeof(uv_place_state));
    for (size_t i = 0; i < fnv->local_count; ++i) {
      const size_t root = fnv->root_places[i];
      state->places[root] =
          fnv->locals[i].is_param ? (uint8_t)UV_PLACE_INIT
                                  : (uint8_t)UV_PLACE_UNINIT;
    }
  }
  if (fnv->loan_count > 0) {
    memset(state->loans, (int)UV_LOAN_INACTIVE, fnv->loan_count);
  }
  if (fnv->region_count > 0) {
    memset(state->regions, (int)UV_REGION_NOT_OPEN, fnv->region_count);
  }
  if (fnv->temp_count > 0) {
    memset(state->temps, (int)UV_TEMP_ABSENT, fnv->temp_count);
  }
  if (fnv->fact_words > 0) {
    memset(state->facts_true, 0, fnv->fact_words * sizeof(uint64_t));
    memset(state->facts_false, 0, fnv->fact_words * sizeof(uint64_t));
  }
  return state;
}

static bool build_fn_infos(uv_validator *val, uv_fn_ctx *fc,
                           uv_fn_val *fnv) {
  fnv->validator = val;
  fnv->fc = fc;

  size_t count = 0;
  for (const uv_local_binding *l = fc->locals; l != NULL; l = l->next) {
    count += 1;
  }
  fnv->local_count = count;
  if (count > 0) {
    fnv->locals = (uv_val_local *)val_alloc(val, count, sizeof(uv_val_local),
                                            _Alignof(uv_val_local));
    if (fnv->locals == NULL) {
      return false;
    }
  }
  size_t idx = 0;
  for (const uv_local_binding *l = fc->locals; l != NULL; l = l->next) {
    fnv->locals[idx].name = l->name;
    fnv->locals[idx].type = l->type;
    fnv->locals[idx].is_param = l->is_param;
    idx += 1;
  }

  count = 0;
  for (const uv_loan_binding *loan = fc->loans; loan != NULL;
       loan = loan->next) {
    count += 1;
  }
  fnv->loan_count = count;
  if (count > 0) {
    fnv->loans = (uv_loan_info *)val_alloc(val, count, sizeof(uv_loan_info),
                                           _Alignof(uv_loan_info));
    if (fnv->loans == NULL) {
      return false;
    }
    memset(fnv->loans, 0, count * sizeof(uv_loan_info));
    idx = 0;
    for (const uv_loan_binding *loan = fc->loans; loan != NULL;
         loan = loan->next) {
      fnv->loans[idx].id = loan->name;
      fnv->loans[idx].key = "";
      fnv->loans[idx].parent_loan = (size_t)-1;
      idx += 1;
    }
  }

  count = 0;
  for (const uv_region_binding *r = fc->scope.extra; r != NULL; r = r->next) {
    count += 1;
  }
  fnv->region_count = count;
  if (count > 0) {
    fnv->regions = (uv_region_info *)val_alloc(val, count,
                                               sizeof(uv_region_info),
                                               _Alignof(uv_region_info));
    if (fnv->regions == NULL) {
      return false;
    }
    idx = 0;
    for (const uv_region_binding *r = fc->scope.extra; r != NULL;
         r = r->next) {
      fnv->regions[idx].name = r->name;
      idx += 1;
    }
  }

  count = 0;
  for (const uv_temp_binding *t = fc->temps; t != NULL; t = t->next) {
    count += 1;
  }
  fnv->temp_count = count;
  if (count > 0) {
    fnv->temps = (uv_temp_info *)val_alloc(val, count, sizeof(uv_temp_info),
                                           _Alignof(uv_temp_info));
    if (fnv->temps == NULL) {
      return false;
    }
    memset(fnv->temps, 0, count * sizeof(uv_temp_info));
    idx = 0;
    for (const uv_temp_binding *t = fc->temps; t != NULL; t = t->next) {
      fnv->temps[idx].name = t->name;
      fnv->temps[idx].type = t->type;
      fnv->temps[idx].origin_loan = (size_t)-1;
      fnv->temps[idx].cmp_index = (size_t)-1;
      idx += 1;
    }
  }
  return true;
}

static bool is_loan_creation(const uv_sexpr *head) {
  return atom_is(head, "borrow.shared") || atom_is(head, "borrow.mut") ||
         atom_is(head, "reborrow.shared") || atom_is(head, "reborrow.mut") ||
         atom_is(head, "shared.borrow") ||
         atom_is(head, "index.checked.shared") ||
         atom_is(head, "index.checked.mut") ||
         atom_is(head, "index.proven.shared") ||
         atom_is(head, "index.proven.mut") ||
         atom_is(head, "slice.from.shared") ||
         atom_is(head, "slice.from.mut");
}

static bool loan_is_mut_head(const uv_sexpr *head) {
  return atom_is(head, "borrow.mut") || atom_is(head, "reborrow.mut") ||
         atom_is(head, "index.checked.mut") ||
         atom_is(head, "index.proven.mut") ||
         atom_is(head, "slice.from.mut");
}

static bool prepare_loan_and_temp_info(uv_fn_val *fnv) {
  for (size_t oi = 0; oi < fnv->fc->order_count; ++oi) {
    const size_t b = fnv->fc->order[oi];
    const uv_sexpr *block = fnv->fc->blocks[b].form;
    const size_t len = block->as.list.len;
    for (size_t j = 2; j + 1 < len; ++j) {
      const uv_sexpr *instr = block->as.list.items[j];
      const uv_sexpr *op = instruction_op_form(instr);
      if (!is_list(op) || op->as.list.len == 0 ||
          !is_atom(op->as.list.items[0])) {
        continue;
      }
      const uv_sexpr **items = (const uv_sexpr **)op->as.list.items;
      const size_t op_len = op->as.list.len;
      const uv_sexpr *head = items[0];
      const uv_sexpr *result_temp = NULL;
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
      const bool index_op = atom_is(head, "index.checked.shared") ||
                            atom_is(head, "index.checked.mut") ||
                            atom_is(head, "index.proven.shared") ||
                            atom_is(head, "index.proven.mut") ||
                            atom_is(head, "slice.from.shared") ||
                            atom_is(head, "slice.from.mut");
      const uv_sexpr *loan_atom = index_op ? items[2] : items[1];
      const uv_sexpr *region_atom = index_op ? items[1] : items[2];
      const size_t loan_idx = find_loan_index(fnv, loan_atom);
      if (loan_idx != (size_t)-1) {
        fnv->loans[loan_idx].is_mut = loan_is_mut_head(head);
        fnv->loans[loan_idx].region = region_atom;

        const char *key = NULL;
        size_t key_len = 0;
        bool has_key = false;
        if (atom_is(head, "borrow.shared") || atom_is(head, "borrow.mut") ||
            index_op) {
          has_key = place_key_copy(fnv, items[3], &key, &key_len);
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
            has_key = key_copy_text(fnv, "@ref:", items[3], &key, &key_len);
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
  return true;
}

static bool validate_ownership(uv_validator *val, uv_fn_ctx *fc) {
  const size_t n = fc->block_count;
  uv_fn_val fnv;
  memset(&fnv, 0, sizeof(fnv));
  if (!build_fn_infos(val, fc, &fnv) || !build_place_infos(&fnv) ||
      !prepare_loan_and_temp_info(&fnv) || !prepare_proof_info(&fnv) ||
      !compute_temp_liveness(&fnv)) {
    return false;
  }
  fnv.in_states = (uv_val_state **)val_alloc(val, n,
                                             sizeof(uv_val_state *),
                                             _Alignof(uv_val_state *));
  uv_val_state *entry = initial_state(&fnv);
  size_t *queue = (size_t *)val_alloc(val, n, sizeof(size_t),
                                      _Alignof(size_t));
  bool *in_queue = (bool *)val_alloc(val, n, sizeof(bool), _Alignof(bool));
  if (fnv.in_states == NULL || entry == NULL || queue == NULL ||
      in_queue == NULL) {
    return false;
  }
  memset(fnv.in_states, 0, n * sizeof(uv_val_state *));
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
    uv_val_state *out = state_copy(&fnv, fnv.in_states[block]);
    if (out == NULL) {
      return false;
    }
    (void)transfer_block(&fnv, block, out, false);
    for (size_t to = 0; to < n; ++to) {
      if (fc->edges[block * n + to] == 0) {
        continue;
      }
      uv_val_state *edge_state = out;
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
    uv_val_state *state = state_copy(&fnv, fnv.in_states[block]);
    if (state == NULL) {
      return false;
    }
    if (!transfer_block(&fnv, block, state, true)) {
      return false;
    }
    const uv_sexpr *block_form = fc->blocks[block].form;
    const uv_sexpr *term =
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

static unsigned effect_mask_from_form(const uv_sexpr *effects_form) {
  unsigned mask = 0;
  if (effects_form == NULL) {
    return 0;
  }
  for (size_t i = 1; i < effects_form->as.list.len; ++i) {
    const uv_sexpr *effect = effects_form->as.list.items[i];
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

static uv_fn_entry *find_function_entry(uv_type_checker *chk,
                                        const uv_sexpr *name) {
  for (uv_fn_entry *entry = chk->functions; entry != NULL;
       entry = entry->next) {
    if (atoms_equal(entry->name, name)) {
      return entry;
    }
  }
  return NULL;
}

static bool check_effect(uv_validator *val, const uv_sexpr *at,
                         unsigned declared, unsigned needed) {
  if ((needed & ~declared) != 0) {
    return val_fail(val, at, UV_DIAG_E_EFFECT_MISMATCH, "V11",
                    "operation effect is not allowed by function declaration");
  }
  return true;
}

static const uv_sem_type *fn_ctx_temp_type(const uv_fn_ctx *fc,
                                           const uv_sexpr *name) {
  for (const uv_temp_binding *t = fc->temps; t != NULL; t = t->next) {
    if (atoms_equal(t->name, name)) {
      return t->type;
    }
  }
  return NULL;
}

static bool validate_effects(uv_validator *val, uv_fn_ctx *fc) {
  const unsigned declared =
      effect_mask_from_form(find_fn_field(fc->fn, "effects"));
  for (size_t oi = 0; oi < fc->order_count; ++oi) {
    const size_t b = fc->order[oi];
    const uv_sexpr *block = fc->blocks[b].form;
    const size_t len = block->as.list.len;
    for (size_t j = 2; j + 1 < len; ++j) {
      const uv_sexpr *op = instruction_op_form(block->as.list.items[j]);
      if (!is_list(op) || op->as.list.len == 0 ||
          !is_atom(op->as.list.items[0])) {
        continue;
      }
      const uv_sexpr *head = op->as.list.items[0];
      unsigned needed = 0;
      bool is_foreign = false;
      if (atom_is(head, "own.new") || atom_is(head, "shared.new") ||
          atom_is(head, "region.open") || atom_is(head, "region.alloc")) {
        needed = 2u;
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
                 atom_is(head, "file.walk_or") ||
                 atom_is(head, "stdin.read") || atom_is(head, "stdin.read_line") ||
                 atom_is(head, "stdin.read_all")) {
        needed = 1u;
      } else if (atom_is(head, "args.count") || atom_is(head, "args.get") ||
                 atom_is(head, "env.get") || atom_is(head, "env.has") ||
                 atom_is(head, "env.set") || atom_is(head, "env.unset") ||
                 atom_is(head, "time.unix_s") || atom_is(head, "time.monotonic_ns") || atom_is(head, "time.iso8601_utc_or") ||
                 atom_is(head, "time.sleep_ms") || atom_is(head, "process.run") ||
                 atom_is(head, "process.pid") || atom_is(head, "process.cwd") ||
                 atom_is(head, "tls.connect") || atom_is(head, "tls.listen") || atom_is(head, "tls.accept") || atom_is(head, "tls.send") ||
                 atom_is(head, "tls.recv_or") || atom_is(head, "tls.close") ||
                 atom_is(head, "net.tcp_connect") || atom_is(head, "net.tcp_listen") || atom_is(head, "net.udp_connect") ||
                 atom_is(head, "net.udp_bind") || atom_is(head, "net.udp_recvfrom_or") || atom_is(head, "net.udp_send_last") ||
                 atom_is(head, "net.tcp_accept") || atom_is(head, "net.local_port") ||
                 atom_is(head, "net.send") || atom_is(head, "net.recv_or") ||
                 atom_is(head, "net.wait_read") || atom_is(head, "net.wait_write") ||
                 atom_is(head, "net.close") || atom_is(head, "net.resolve_or") || atom_is(head, "async.new") ||
                 atom_is(head, "async.add") || atom_is(head, "async.remove") ||
                 atom_is(head, "async.wait") || atom_is(head, "async.ready_handle") ||
                 atom_is(head, "async.ready_events") || atom_is(head, "async.close") ||
                 atom_is(head, "async.timer_new") || atom_is(head, "async.timer_read") ||
                 atom_is(head, "async.timer_close")) {
        needed = 1u;
      } else if (atom_is(head, "coro.new") || atom_is(head, "coro.free") ||
                 atom_is(head, "coro.state") || atom_is(head, "coro.set_state") ||
                 atom_is(head, "coro.slot_get") || atom_is(head, "coro.slot_set") ||
                 atom_is(head, "coro.done") || atom_is(head, "coro.set_done")) {
        needed = 2u;
      } else if (atom_is(head, "vec.new_u32") ||
                 atom_is(head, "vec.push_u32") || atom_is(head, "vec.len_u32") ||
                 atom_is(head, "vec.get_u32") || atom_is(head, "vec.set_u32") ||
                 atom_is(head, "vec.pop_u32") || atom_is(head, "vec.clear_u32") ||
                 atom_is(head, "vec.reserve_u32") || atom_is(head, "vec.capacity_u32") || atom_is(head, "vec.swap_u32") ||
                 atom_is(head, "vec.shrink_u32") || atom_is(head, "vec.to_string_u32") ||
                 atom_is(head, "vec.free_u32")) {
        needed = 2u;
      } else if (atom_is(head, "extern.global.get") ||
                 atom_is(head, "extern.global.set")) {
        needed = 1u;
        is_foreign = true;
      } else if (atom_is(head, "call.fnptr") && op->as.list.len >= 2) {
        const uv_sem_type *fn_type =
            fn_ctx_temp_type(fc, op->as.list.items[1]);
        if (fn_type != NULL && fn_type->kind == UV_SEM_EXTERN_FN &&
            fn_type->ffi_fn != NULL) {
          needed = (unsigned)fn_type->ffi_fn->effects;
          is_foreign = true;
        }
      } else if (atom_is(head, "call") && op->as.list.len >= 2) {
        uv_fn_entry *entry =
            find_function_entry(val->checker, op->as.list.items[1]);
        if (entry != NULL) {
          needed =
              effect_mask_from_form(find_fn_field(entry->decl, "effects"));
        }
      } else if (atom_is(head, "call.extern") && op->as.list.len >= 3 &&
                 val->checker->ffi != NULL && is_atom(op->as.list.items[1]) &&
                 is_atom(op->as.list.items[2])) {
        const uv_ffi_binding *binding = uv_ffi_find_binding(
            val->checker->ffi, op->as.list.items[1]->as.atom.data,
            op->as.list.items[1]->as.atom.len);
        const uv_ffi_function *ffi_fn =
            uv_ffi_find_function(binding, op->as.list.items[2]->as.atom.data,
                                 op->as.list.items[2]->as.atom.len);
        if (ffi_fn != NULL) {
          needed = ffi_fn->effects;
          is_foreign = true;
        }
      }
      if (needed != 0) {
        if (is_foreign) {
          if ((needed & ~declared) != 0) {
            return val_fail(val, op, UV_DIAG_E_FFI_EFFECT, "V16",
                            "foreign call effect is not allowed by function declaration");
          }
        } else if (!check_effect(val, op, declared, needed)) {
          return false;
        }
      }
    }
    const uv_sexpr *term = block->as.list.items[len - 1];
    if (is_form(term, "abort") && !check_effect(val, term, declared, 4u)) {
      return false;
    }
  }
  return true;
}

uv_status uv_core_validate(const uv_checked_program *program,
                           uv_diag_list *diags) {
  if (program == NULL || program->checker == NULL) {
    return UV_ERR_INVALID_ARGUMENT;
  }
  uv_validator val;
  memset(&val, 0, sizeof(val));
  val.checker = program->checker;
  val.diags = diags;

  for (uv_fn_ctx *fc = val.checker->checked_functions; fc != NULL;
       fc = fc->next_checked) {
    if (!validate_ownership(&val, fc) || !validate_effects(&val, fc)) {
      return val.oom ? UV_ERR_OOM : UV_ERR_CHECK;
    }
  }
  return UV_OK;
}
