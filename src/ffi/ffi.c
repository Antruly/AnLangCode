#include "anlangc/ffi.h"
#include "anlangc/checked.h"
#include "anlangc/sexpr.h"

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define ANL_FFI_MAX_SCALARS 40u

typedef struct anl_ffi_scalar_entry {
  const char *name;
  size_t name_len;
  anl_ffi_type type;
} anl_ffi_scalar_entry;

struct anl_ffi_target {
  const char *target;
  size_t target_len;
  const char *c_abi;
  size_t c_abi_len;
  size_t pointer_size;
  size_t pointer_align;
  anl_ffi_scalar_entry scalars[ANL_FFI_MAX_SCALARS];
  size_t scalar_count;
};

typedef struct anl_ffi_parser {
  anl_arena *arena;
  anl_diag_list *diags;
  bool failed;
  bool oom;
} anl_ffi_parser;

static bool ffi_fail(anl_ffi_parser *p, const anl_sexpr *at,
                     anl_diag_code code, const char *rule,
                     const char *message) {
  if (!p->failed && p->diags != NULL) {
    anl_diag diag = {.code = code,
                    .rule = rule,
                    .node = (size_t)-1,
                    .span = at->span,
                    .message = message};
    if (!anl_diag_list_push(p->diags, diag)) {
      p->oom = true;
    }
  }
  p->failed = true;
  return false;
}

static bool is_list(const anl_sexpr *e) {
  return e != NULL && e->kind == ANL_SEXPR_LIST;
}

static bool is_atom(const anl_sexpr *e) {
  return e != NULL && e->kind == ANL_SEXPR_ATOM;
}

static bool is_string(const anl_sexpr *e) {
  return e != NULL && e->kind == ANL_SEXPR_STRING;
}

static bool atom_is(const anl_sexpr *e, const char *s) {
  if (!is_atom(e)) {
    return false;
  }
  const size_t n = strlen(s);
  return e->as.atom.len == n && memcmp(e->as.atom.data, s, n) == 0;
}

static bool text_is(const anl_sexpr *e, const char *s) {
  if (!is_atom(e) && !is_string(e)) {
    return false;
  }
  const size_t n = strlen(s);
  const char *data = is_atom(e) ? e->as.atom.data : e->as.string.data;
  const size_t len = is_atom(e) ? e->as.atom.len : e->as.string.len;
  return len == n && memcmp(data, s, n) == 0;
}

static bool is_form(const anl_sexpr *e, const char *name) {
  return is_list(e) && e->as.list.len > 0 &&
         atom_is(e->as.list.items[0], name);
}

static bool parse_nonnegative_atom(const anl_sexpr *e, size_t *out) {
  if (!is_atom(e) || e->as.atom.len == 0) {
    return false;
  }
  size_t value = 0;
  for (size_t i = 0; i < e->as.atom.len; ++i) {
    const char c = e->as.atom.data[i];
    if (c < '0' || c > '9') {
      return false;
    }
    const size_t digit = (size_t)(c - '0');
    if (value > (SIZE_MAX - digit) / 10u) {
      return false;
    }
    value = value * 10u + digit;
  }
  *out = value;
  return true;
}

static bool parse_size_atom(const anl_sexpr *e, size_t *out) {
  size_t value = 0;
  if (!parse_nonnegative_atom(e, &value) || value == 0) {
    return false;
  }
  *out = value;
  return true;
}

static bool parse_signed_atom(const anl_sexpr *e, bool *negative,
                              uint64_t *magnitude) {
  if (!is_atom(e) || e->as.atom.len == 0) {
    return false;
  }
  size_t start = 0;
  bool neg = false;
  if (e->as.atom.data[0] == '-') {
    neg = true;
    start = 1;
    if (e->as.atom.len == 1) {
      return false;
    }
  }
  uint64_t value = 0;
  for (size_t i = start; i < e->as.atom.len; ++i) {
    const char c = e->as.atom.data[i];
    if (c < '0' || c > '9') {
      return false;
    }
    const uint64_t digit = (uint64_t)(c - '0');
    if (value > (UINT64_MAX - digit) / 10u) {
      return false;
    }
    value = value * 10u + digit;
  }
  *negative = neg;
  *magnitude = value;
  return true;
}

static bool ffi_enum_value_fits(const anl_ffi_type *type, bool negative,
                                uint64_t magnitude) {
  const unsigned bits = type->bits;
  if (bits == 0u || bits > 64u) {
    return false;
  }
  if (type->is_signed) {
    const uint64_t max_pos =
        bits >= 64u ? (uint64_t)INT64_MAX
                    : (((uint64_t)1u << (bits - 1u)) - 1u);
    const uint64_t max_neg_mag = (uint64_t)1u << (bits - 1u);
    return negative ? magnitude <= max_neg_mag : magnitude <= max_pos;
  }
  const uint64_t max_u = bits >= 64u
                             ? UINT64_MAX
                             : (((uint64_t)1u << bits) - 1u);
  return !negative && magnitude <= max_u;
}

static const anl_ffi_scalar_entry *target_scalar(const anl_ffi_target *target,
                                                const char *name,
                                                size_t len) {
  for (size_t i = 0; i < target->scalar_count; ++i) {
    if (target->scalars[i].name_len == len &&
        memcmp(target->scalars[i].name, name, len) == 0) {
      return &target->scalars[i];
    }
  }
  return NULL;
}

static bool add_scalar(anl_ffi_parser *p, anl_ffi_target *target,
                       const char *name, size_t name_len, anl_ffi_type type) {
  if (target->scalar_count >= ANL_FFI_MAX_SCALARS ||
      target_scalar(target, name, name_len) != NULL) {
    return false;
  }
  anl_ffi_scalar_entry *entry = &target->scalars[target->scalar_count++];
  entry->name = name;
  entry->name_len = name_len;
  entry->type = type;
  (void)p;
  return true;
}

static bool parse_target_field(anl_ffi_parser *p, anl_ffi_target *target,
                               const anl_sexpr *field) {
  if (!is_list(field) || field->as.list.len == 0 ||
      !is_atom(field->as.list.items[0])) {
    return ffi_fail(p, field, ANL_DIAG_FORMAT, "FFI",
                    "malformed target ABI field");
  }
  const anl_sexpr *head = field->as.list.items[0];
  if (atom_is(head, "target") && field->as.list.len == 2 &&
      is_string(field->as.list.items[1])) {
    target->target = field->as.list.items[1]->as.string.data;
    target->target_len = field->as.list.items[1]->as.string.len;
    return true;
  }
  if (atom_is(head, "c-abi") && field->as.list.len == 2 &&
      is_atom(field->as.list.items[1])) {
    target->c_abi = field->as.list.items[1]->as.atom.data;
    target->c_abi_len = field->as.list.items[1]->as.atom.len;
    return true;
  }
  if (atom_is(head, "pointer")) {
    for (size_t i = 1; i < field->as.list.len; ++i) {
      const anl_sexpr *sub = field->as.list.items[i];
      if (is_form(sub, "size") && sub->as.list.len == 2) {
        if (!parse_size_atom(sub->as.list.items[1], &target->pointer_size)) {
          return ffi_fail(p, sub, ANL_DIAG_FORMAT, "FFI",
                          "invalid pointer size");
        }
      } else if (is_form(sub, "align") && sub->as.list.len == 2) {
        if (!parse_size_atom(sub->as.list.items[1], &target->pointer_align)) {
          return ffi_fail(p, sub, ANL_DIAG_FORMAT, "FFI",
                          "invalid pointer alignment");
        }
      }
    }
    return true;
  }
  if (atom_is(head, "scalars")) {
    for (size_t i = 1; i < field->as.list.len; ++i) {
      const anl_sexpr *entry = field->as.list.items[i];
      if (!is_list(entry) || entry->as.list.len < 2 ||
          !is_atom(entry->as.list.items[0])) {
        return ffi_fail(p, entry, ANL_DIAG_FORMAT, "FFI",
                        "malformed scalar entry");
      }
      const anl_sexpr *name = entry->as.list.items[0];
      size_t size = 0;
      size_t align = 0;
      bool have_size = false;
      bool have_align = false;
      bool char_signed = false;
      for (size_t j = 1; j < entry->as.list.len; ++j) {
        const anl_sexpr *sub = entry->as.list.items[j];
        if (is_form(sub, "size") && sub->as.list.len == 2 &&
            parse_size_atom(sub->as.list.items[1], &size)) {
          have_size = true;
        } else if (is_form(sub, "align") && sub->as.list.len == 2 &&
                   parse_size_atom(sub->as.list.items[1], &align)) {
          have_align = true;
        } else if (is_form(sub, "signed") && sub->as.list.len == 2) {
          if (text_is(sub->as.list.items[1], "true")) {
            char_signed = true;
          } else if (!text_is(sub->as.list.items[1], "false")) {
            return ffi_fail(p, sub, ANL_DIAG_FORMAT, "FFI",
                            "signed must be true or false");
          }
        }
      }
      if (!have_size || !have_align ||
          (align & (align - 1u)) != 0) {
        return ffi_fail(p, entry, ANL_DIAG_FORMAT, "FFI",
                        "scalar entry requires valid size and align");
      }
      anl_ffi_type type;
      memset(&type, 0, sizeof(type));
      type.kind = ANL_FFI_INT;
      type.bits = (unsigned)(size * 8u);
      type.is_signed = false;
      type.size = size;
      type.align = align;
      if (atom_is(name, "c-char")) {
        type.is_signed = char_signed;
      } else if (atom_is(name, "c-schar") || atom_is(name, "c-short") ||
                 atom_is(name, "c-int") || atom_is(name, "c-long") ||
                 atom_is(name, "c-llong") || atom_is(name, "c-ssize") ||
                 atom_is(name, "c-ptrdiff")) {
        type.is_signed = true;
      } else if (atom_is(name, "c-float")) {
        type.kind = ANL_FFI_FLOAT;
        type.bits = 32;
      } else if (atom_is(name, "c-double")) {
        type.kind = ANL_FFI_FLOAT;
        type.bits = 64;
      } else if (atom_is(name, "c-bool")) {
        type.kind = ANL_FFI_BOOL;
      }
      if (!add_scalar(p, target, name->as.atom.data, name->as.atom.len,
                      type)) {
        return ffi_fail(p, name, ANL_DIAG_E_FFI_ABI, "FFI",
                        "invalid or duplicate scalar entry");
      }
    }
    return true;
  }
  if (atom_is(head, "aliases")) {
    for (size_t i = 1; i < field->as.list.len; ++i) {
      const anl_sexpr *entry = field->as.list.items[i];
      if (!is_list(entry) || entry->as.list.len != 2 ||
          !is_atom(entry->as.list.items[0]) ||
          !is_atom(entry->as.list.items[1])) {
        return ffi_fail(p, entry, ANL_DIAG_FORMAT, "FFI",
                        "alias must be (alias base)");
      }
      const anl_sexpr *alias = entry->as.list.items[0];
      const anl_sexpr *base = entry->as.list.items[1];
      const anl_ffi_scalar_entry *found =
          target_scalar(target, base->as.atom.data, base->as.atom.len);
      if (found == NULL ||
          !add_scalar(p, target, alias->as.atom.data, alias->as.atom.len,
                      found->type)) {
        return ffi_fail(p, entry, ANL_DIAG_E_FFI_ABI, "FFI",
                        "unknown or duplicate scalar alias");
      }
    }
    return true;
  }
  return true;
}

anl_status anl_ffi_target_parse(anl_arena *arena, const char *source,
                              size_t length, anl_ffi_target **out,
                              anl_diag_list *diags) {
  if (arena == NULL || source == NULL || out == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  *out = NULL;
  anl_sexpr *root = NULL;
  anl_status status = anl_sexpr_parse(arena, source, length, &root, diags);
  if (status != ANL_OK) {
    return status;
  }
  anl_ffi_parser p = {.arena = arena, .diags = diags, .failed = false, .oom = false};
  if (!is_list(root) || root->as.list.len < 2 ||
      !atom_is(root->as.list.items[0], "target-abi") ||
      !atom_is(root->as.list.items[1], "1")) {
    return ffi_fail(&p, root, ANL_DIAG_FORMAT, "FFI",
                    "expected (target-abi 1 ...)"),
           ANL_ERR_FORMAT;
  }
  anl_ffi_target *target = (anl_ffi_target *)anl_arena_alloc(
      arena, sizeof(anl_ffi_target), _Alignof(anl_ffi_target));
  if (target == NULL) {
    return ANL_ERR_OOM;
  }
  memset(target, 0, sizeof(*target));
  for (size_t i = 2; i < root->as.list.len; ++i) {
    if (!parse_target_field(&p, target, root->as.list.items[i])) {
      return p.oom ? ANL_ERR_OOM : ANL_ERR_FORMAT;
    }
  }
  if (target->target == NULL || target->c_abi == NULL ||
      target->scalar_count == 0 || target->pointer_size == 0 ||
      target->pointer_align == 0) {
    ffi_fail(&p, root, ANL_DIAG_E_FFI_ABI, "FFI",
             "target ABI is missing target, c-abi, scalars, or pointer size");
    return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  *out = target;
  return ANL_OK;
}

typedef enum ffi_named_kind {
  FFI_NAMED_OPAQUE = 0,
  FFI_NAMED_STRUCT,
  FFI_NAMED_UNION,
  FFI_NAMED_ENUM
} ffi_named_kind;

struct anl_ffi_type_desc {
  const anl_sexpr *name;
  const anl_sexpr *decl;
  ffi_named_kind kind;
  int state;
  anl_ffi_type type;
  anl_ffi_field_info *fields;
  size_t field_count;
  bool explicit_layout;
};

typedef struct ffi_type_table {
  anl_ffi_type_desc *items;
  size_t count;
} ffi_type_table;

static bool ffi_align_up(size_t value, size_t alignment, size_t *out) {
  if (alignment == 0 || (alignment & (alignment - 1u)) != 0 ||
      value > SIZE_MAX - (alignment - 1u)) {
    return false;
  }
  *out = (value + alignment - 1u) & ~(alignment - 1u);
  return true;
}

static anl_ffi_type_desc *ffi_find_named(const ffi_type_table *table,
                                      const anl_sexpr *name) {
  for (size_t i = 0; i < table->count; ++i) {
    if (table->items[i].name == NULL) {
      continue;
    }
    if (table->items[i].name->as.atom.len == name->as.atom.len &&
        memcmp(table->items[i].name->as.atom.data, name->as.atom.data,
               name->as.atom.len) == 0) {
      return &table->items[i];
    }
  }
  return NULL;
}

static bool ffi_layout_named(anl_ffi_parser *p, const anl_ffi_target *target,
                             ffi_type_table *table, anl_ffi_type_desc *named,
                             anl_ffi_type *out);
static bool ffi_parse_type(anl_ffi_parser *p, const anl_ffi_target *target,
                           ffi_type_table *table, const anl_sexpr *expr,
                           anl_ffi_type *out);

static anl_sexpr *ffi_find_subform(const anl_sexpr *decl, const char *name) {
  for (size_t i = 2; i < decl->as.list.len; ++i) {
    if (is_form(decl->as.list.items[i], name)) {
      return decl->as.list.items[i];
    }
  }
  return NULL;
}

static size_t ffi_count_fields(const anl_sexpr *decl) {
  size_t count = 0;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    if (is_form(decl->as.list.items[i], "field")) {
      count += 1;
    }
  }
  return count;
}

static bool ffi_validate_layout_check(anl_ffi_parser *p, const anl_sexpr *decl,
                                      const anl_ffi_type *computed,
                                      const size_t *offsets,
                                      size_t field_count) {
  const anl_sexpr *check = ffi_find_subform(decl, "layout-check");
  if (check == NULL) {
    return true;
  }
  for (size_t i = 1; i < check->as.list.len; ++i) {
    const anl_sexpr *item = check->as.list.items[i];
    if (!is_list(item) || item->as.list.len == 0 ||
        !is_atom(item->as.list.items[0])) {
      return ffi_fail(p, item, ANL_DIAG_FORMAT, "FFI",
                      "malformed layout check");
    }
    const anl_sexpr *head = item->as.list.items[0];
    if (atom_is(head, "size") && item->as.list.len == 2) {
      size_t size = 0;
      if (!parse_size_atom(item->as.list.items[1], &size) ||
          size != computed->size) {
        return ffi_fail(p, item, ANL_DIAG_E_FFI_ABI, "FFI",
                        "layout-check size mismatch");
      }
    } else if (atom_is(head, "align") && item->as.list.len == 2) {
      size_t align = 0;
      if (!parse_size_atom(item->as.list.items[1], &align) ||
          align != computed->align) {
        return ffi_fail(p, item, ANL_DIAG_E_FFI_ABI, "FFI",
                        "layout-check align mismatch");
      }
    } else if (atom_is(head, "offset") && item->as.list.len == 3 &&
               is_atom(item->as.list.items[1])) {
      size_t offset = 0;
      if (!parse_nonnegative_atom(item->as.list.items[2], &offset)) {
        return ffi_fail(p, item, ANL_DIAG_FORMAT, "FFI",
                        "invalid layout offset");
      }
      const anl_sexpr *field_atom = item->as.list.items[1];
      size_t pos = 0;
      bool found = false;
      size_t field_index = 0;
      for (size_t j = 3; j < decl->as.list.len; ++j) {
        const anl_sexpr *field = decl->as.list.items[j];
        if (!is_form(field, "field")) {
          continue;
        }
        if (field->as.list.len >= 2 &&
            field->as.list.items[1]->as.atom.len ==
                field_atom->as.atom.len &&
            memcmp(field->as.list.items[1]->as.atom.data,
                   field_atom->as.atom.data, field_atom->as.atom.len) == 0) {
          pos = field_index;
          found = true;
          break;
        }
        field_index += 1;
      }
      if (!found || offsets == NULL || pos >= field_count ||
          offsets[pos] != offset) {
        return ffi_fail(p, item, ANL_DIAG_E_FFI_ABI, "FFI",
                        "layout-check field offset mismatch");
      }
    } else {
      return ffi_fail(p, item, ANL_DIAG_FORMAT, "FFI",
                      "invalid layout-check entry");
    }
  }
  return true;
}

typedef struct ffi_layout_size_entry {
  int state; /* 0 uncomputed, 1 computing, 2 done */
  size_t count;
  size_t sizes[64];
} ffi_layout_size_entry;

typedef struct ffi_layout_sizes_ctx {
  const anl_ffi_field_info *fields;
  const size_t *offsets;
  size_t field_count;
  ffi_layout_size_entry *memo;
  unsigned budget;
  bool aborted;
  bool overflow;
} ffi_layout_sizes_ctx;

static void ffi_layout_size_add(ffi_layout_sizes_ctx *ctx,
                                ffi_layout_size_entry *entry, size_t size) {
  for (size_t i = 0; i < entry->count; ++i) {
    if (entry->sizes[i] == size) {
      return;
    }
  }
  if (entry->count >= sizeof(entry->sizes) / sizeof(entry->sizes[0])) {
    ctx->overflow = true;
    return;
  }
  entry->sizes[entry->count++] = size;
}

static ffi_layout_size_entry *ffi_layout_sizes(ffi_layout_sizes_ctx *ctx,
                                               ffi_named_kind kind,
                                               size_t start, size_t end);
static void ffi_layout_dfs(ffi_layout_sizes_ctx *ctx, ffi_named_kind kind,
                           size_t start, size_t end, size_t base,
                           size_t align, size_t pos, size_t cursor,
                           size_t max_size, ffi_layout_size_entry *out);

static ffi_layout_size_entry *ffi_layout_sizes(ffi_layout_sizes_ctx *ctx,
                                               ffi_named_kind kind,
                                               size_t start, size_t end) {
  const size_t n = ctx->field_count;
  const size_t kind_index = kind == FFI_NAMED_UNION ? 1u : 0u;
  const size_t index = (kind_index * n + start) * (n + 1u) + end;
  ffi_layout_size_entry *entry = &ctx->memo[index];
  if (entry->state != 0) {
    return entry;
  }
  entry->state = 1;
  size_t align = 1;
  for (size_t i = start; i < end; ++i) {
    const size_t falign = ctx->fields[i].type.align;
    if (falign == 0u) {
      entry->state = 2;
      return entry;
    }
    if (falign > align) {
      align = falign;
    }
  }
  const size_t base = ctx->offsets[start];
  ffi_layout_dfs(ctx, kind, start, end, base, align, start, 0u, 0u, entry);
  entry->state = 2;
  return entry;
}

static void ffi_layout_dfs(ffi_layout_sizes_ctx *ctx, ffi_named_kind kind,
                           size_t start, size_t end, size_t base,
                           size_t align, size_t pos, size_t cursor,
                           size_t max_size, ffi_layout_size_entry *out) {
  if (ctx->aborted || ctx->overflow) {
    return;
  }
  if (pos == end) {
    const size_t raw = kind == FFI_NAMED_UNION ? max_size : cursor;
    size_t total = 0;
    if (ffi_align_up(raw, align, &total)) {
      ffi_layout_size_add(ctx, out, total);
    }
    return;
  }
  if (ctx->budget == 0u) {
    ctx->aborted = true;
    return;
  }
  ctx->budget -= 1u;
  const anl_ffi_field_info *field = &ctx->fields[pos];
  if (ctx->offsets[pos] < base) {
    return;
  }
  const size_t rel = ctx->offsets[pos] - base;
  const size_t fsize = field->type.size;
  const size_t falign = field->type.align ? field->type.align : 1u;
  if (kind == FFI_NAMED_UNION) {
    if (rel == 0u) {
      const size_t next_max = fsize > max_size ? fsize : max_size;
      ffi_layout_dfs(ctx, kind, start, end, base, align, pos + 1u, cursor,
                     next_max, out);
    }
  } else {
    size_t expected = 0;
    if (ffi_align_up(cursor, falign, &expected) && expected == rel &&
        fsize <= SIZE_MAX - expected) {
      ffi_layout_dfs(ctx, kind, start, end, base, align, pos + 1u,
                     expected + fsize, max_size, out);
    }
  }
  for (size_t m = pos + 2u; m <= end && !ctx->aborted && !ctx->overflow;
       ++m) {
    size_t galign = 1;
    for (size_t k = pos; k < m; ++k) {
      const size_t falign_k =
          ctx->fields[k].type.align ? ctx->fields[k].type.align : 1u;
      if (falign_k > galign) {
        galign = falign_k;
      }
    }
    size_t expoff = 0;
    if (kind == FFI_NAMED_UNION) {
      if (rel != 0u) {
        continue;
      }
    } else {
      if (!ffi_align_up(cursor, galign, &expoff) || expoff != rel) {
        continue;
      }
    }
    for (size_t gi = 0; gi < 2u; ++gi) {
      const ffi_named_kind gkind = gi == 0u ? FFI_NAMED_STRUCT : FFI_NAMED_UNION;
      if (pos == start && m == end && gkind == kind) {
        continue;
      }
      ffi_layout_size_entry *sub = ffi_layout_sizes(ctx, gkind, pos, m);
      if (ctx->aborted || ctx->overflow) {
        return;
      }
      for (size_t si = 0; si < sub->count; ++si) {
        const size_t gsize = sub->sizes[si];
        if (kind == FFI_NAMED_UNION) {
          const size_t next_max = gsize > max_size ? gsize : max_size;
          ffi_layout_dfs(ctx, kind, start, end, base, align, m, cursor,
                         next_max, out);
        } else if (gsize <= SIZE_MAX - expoff) {
          ffi_layout_dfs(ctx, kind, start, end, base, align, m,
                         expoff + gsize, max_size, out);
        }
        if (ctx->aborted || ctx->overflow) {
          return;
        }
      }
    }
  }
}

static bool ffi_layout_is_anonymous_flattening(
    anl_ffi_parser *p, const anl_ffi_field_info *fields,
    const size_t *offsets, size_t field_count, bool is_union,
    size_t decl_size) {
  if (field_count == 0u || field_count > 64u) {
    return true;
  }
  const size_t n = field_count;
  const size_t cap = 2u * n * (n + 1u);
  ffi_layout_size_entry *memo = (ffi_layout_size_entry *)anl_arena_alloc(
      p->arena, cap * sizeof(ffi_layout_size_entry),
      _Alignof(ffi_layout_size_entry));
  if (memo == NULL) {
    p->oom = true;
    return false;
  }
  memset(memo, 0, cap * sizeof(ffi_layout_size_entry));
  ffi_layout_sizes_ctx ctx;
  memset(&ctx, 0, sizeof ctx);
  ctx.fields = fields;
  ctx.offsets = offsets;
  ctx.field_count = field_count;
  ctx.memo = memo;
  ctx.budget = 200000u;
  const ffi_named_kind kind =
      is_union ? FFI_NAMED_UNION : FFI_NAMED_STRUCT;
  ffi_layout_size_entry *entry = ffi_layout_sizes(&ctx, kind, 0u, n);
  if (ctx.aborted || ctx.overflow) {
    return false;
  }
  for (size_t i = 0; i < entry->count; ++i) {
    if (entry->sizes[i] == decl_size) {
      return true;
    }
  }
  return false;
}

/* Resolve the effective layout of an aggregate. The flat layout computed
 * from the declared field list is authoritative by default. A layout-check
 * that supplies size, align and an offset for every field may instead
 * declare an explicit layout (used by bindgen for flattened C11 anonymous
 * struct/union members, where promoted fields overlap or skip padding).
 * Explicit layouts are validated for alignment, bounds, minimal size and
 * field order so tampered offsets still fail with the stable diagnostics. */
static bool ffi_resolve_aggregate_layout(
    anl_ffi_parser *p, const anl_sexpr *decl,
    const anl_ffi_field_info *fields, size_t field_count, bool is_union,
    const size_t *flat_offsets, size_t flat_size, size_t flat_align,
    size_t *out_offsets, size_t *out_size, size_t *out_align,
    bool *out_explicit) {
  const anl_sexpr *check = ffi_find_subform(decl, "layout-check");
  if (check == NULL) {
    for (size_t i = 0; i < field_count; ++i) {
      out_offsets[i] = flat_offsets[i];
    }
    *out_size = flat_size;
    *out_align = flat_align;
    *out_explicit = false;
    return true;
  }
  size_t *decl_offsets = (size_t *)anl_arena_alloc(
      p->arena, field_count * sizeof(size_t), _Alignof(size_t));
  bool *has_offsets = (bool *)anl_arena_alloc(
      p->arena, field_count * sizeof(bool), _Alignof(bool));
  if (decl_offsets == NULL || has_offsets == NULL) {
    p->oom = true;
    return false;
  }
  memset(decl_offsets, 0, field_count * sizeof(size_t));
  memset(has_offsets, 0, field_count * sizeof(bool));
  bool has_size = false;
  bool has_align = false;
  size_t decl_size = 0;
  size_t decl_align = 0;
  for (size_t i = 1; i < check->as.list.len; ++i) {
    const anl_sexpr *item = check->as.list.items[i];
    if (!is_list(item) || item->as.list.len == 0 ||
        !is_atom(item->as.list.items[0])) {
      return ffi_fail(p, item, ANL_DIAG_FORMAT, "FFI",
                      "malformed layout check");
    }
    const anl_sexpr *head = item->as.list.items[0];
    if (atom_is(head, "size") && item->as.list.len == 2) {
      size_t size = 0;
      if (!parse_size_atom(item->as.list.items[1], &size)) {
        return ffi_fail(p, item, ANL_DIAG_E_FFI_ABI, "FFI",
                        "layout-check size mismatch");
      }
      has_size = true;
      decl_size = size;
    } else if (atom_is(head, "align") && item->as.list.len == 2) {
      size_t align = 0;
      if (!parse_size_atom(item->as.list.items[1], &align)) {
        return ffi_fail(p, item, ANL_DIAG_E_FFI_ABI, "FFI",
                        "layout-check align mismatch");
      }
      has_align = true;
      decl_align = align;
    } else if (atom_is(head, "offset") && item->as.list.len == 3 &&
               is_atom(item->as.list.items[1])) {
      size_t offset = 0;
      if (!parse_nonnegative_atom(item->as.list.items[2], &offset)) {
        return ffi_fail(p, item, ANL_DIAG_FORMAT, "FFI",
                        "invalid layout offset");
      }
      const anl_sexpr *field_atom = item->as.list.items[1];
      bool found = false;
      size_t pos = 0;
      for (size_t j = 0; j < field_count; ++j) {
        if (fields[j].name_len == field_atom->as.atom.len &&
            memcmp(fields[j].name, field_atom->as.atom.data,
                   fields[j].name_len) == 0) {
          pos = j;
          found = true;
          break;
        }
      }
      if (!found) {
        return ffi_fail(p, item, ANL_DIAG_E_FFI_ABI, "FFI",
                        "layout-check field offset mismatch");
      }
      if (has_offsets[pos] && decl_offsets[pos] != offset) {
        return ffi_fail(p, item, ANL_DIAG_E_FFI_ABI, "FFI",
                        "layout-check field offset mismatch");
      }
      has_offsets[pos] = true;
      decl_offsets[pos] = offset;
    } else {
      return ffi_fail(p, item, ANL_DIAG_FORMAT, "FFI",
                      "invalid layout-check entry");
    }
  }
  if (has_align && decl_align != flat_align) {
    return ffi_fail(p, check, ANL_DIAG_E_FFI_ABI, "FFI",
                    "layout-check align mismatch");
  }
  bool offsets_match_flat = true;
  for (size_t i = 0; i < field_count; ++i) {
    if (has_offsets[i] && decl_offsets[i] != flat_offsets[i]) {
      offsets_match_flat = false;
    }
  }
  if (offsets_match_flat) {
    if (has_size && decl_size != flat_size) {
      return ffi_fail(p, check, ANL_DIAG_E_FFI_ABI, "FFI",
                      "layout-check size mismatch");
    }
    for (size_t i = 0; i < field_count; ++i) {
      out_offsets[i] = flat_offsets[i];
    }
    *out_size = flat_size;
    *out_align = flat_align;
    *out_explicit = false;
    return true;
  }
  bool complete = has_size;
  for (size_t i = 0; i < field_count; ++i) {
    if (!has_offsets[i]) {
      complete = false;
    }
  }
  if (!complete) {
    return ffi_fail(p, check, ANL_DIAG_E_FFI_ABI, "FFI",
                    "layout-check field offset mismatch");
  }
  bool ok = decl_size > 0u && decl_offsets[0] == 0u;
  size_t max_end = 0;
  for (size_t i = 0; i < field_count; ++i) {
    const size_t fsize = fields[i].type.size;
    const size_t falign = fields[i].type.align;
    const size_t off = decl_offsets[i];
    if (falign == 0u || off % falign != 0u || off > decl_size ||
        fsize > decl_size - off) {
      ok = false;
      break;
    }
    if (off + fsize > max_end) {
      max_end = off + fsize;
    }
  }
  size_t min_size = 0;
  if (ok &&
      (!ffi_align_up(max_end, flat_align, &min_size) ||
       min_size != decl_size)) {
    ok = false;
  }
  if (ok && !ffi_layout_is_anonymous_flattening(
                p, fields, decl_offsets, field_count, is_union, decl_size)) {
    ok = false;
  }
  if (p->oom) {
    return false;
  }
  if (!ok) {
    return ffi_fail(p, check, ANL_DIAG_E_FFI_ABI, "FFI",
                    "layout-check field offset mismatch");
  }
  for (size_t i = 0; i < field_count; ++i) {
    out_offsets[i] = decl_offsets[i];
  }
  *out_size = decl_size;
  *out_align = flat_align;
  *out_explicit = true;
  return true;
}

static bool ffi_layout_named(anl_ffi_parser *p, const anl_ffi_target *target,
                             ffi_type_table *table, anl_ffi_type_desc *named,
                             anl_ffi_type *out) {
  if (named->state == 2) {
    *out = named->type;
    return true;
  }
  if (named->state == 1) {
    return ffi_fail(p, named->decl, ANL_DIAG_E_FFI_ABI, "FFI",
                    "recursive by-value FFI type");
  }
  named->state = 1;
  const anl_sexpr *decl = named->decl;
  if (named->kind == FFI_NAMED_OPAQUE) {
    anl_ffi_type type;
    memset(&type, 0, sizeof(type));
    type.kind = ANL_FFI_AGGREGATE;
    named->type = type;
    named->state = 2;
    *out = type;
    return true;
  }
  if (named->kind == FFI_NAMED_ENUM) {
    const anl_sexpr *underlying = ffi_find_subform(decl, "underlying");
    if (underlying == NULL || underlying->as.list.len != 2 ||
        !is_atom(underlying->as.list.items[1])) {
      return ffi_fail(p, decl, ANL_DIAG_FORMAT, "FFI",
                      "enum requires an underlying scalar type");
    }
    const anl_ffi_scalar_entry *scalar = target_scalar(
        target, underlying->as.list.items[1]->as.atom.data,
        underlying->as.list.items[1]->as.atom.len);
    if (scalar == NULL || scalar->type.kind != ANL_FFI_INT) {
      return ffi_fail(p, decl, ANL_DIAG_E_FFI_ABI, "FFI",
                      "enum underlying type must be an integer scalar");
    }
    for (size_t i = 3; i < decl->as.list.len; ++i) {
      const anl_sexpr *item = decl->as.list.items[i];
      if (is_form(item, "underlying") || is_form(item, "layout-check")) {
        continue;
      }
      if (!is_form(item, "value") || item->as.list.len != 3 ||
          !is_atom(item->as.list.items[1])) {
        return ffi_fail(p, item, ANL_DIAG_FORMAT, "FFI",
                        "malformed enum value");
      }
      const anl_sexpr *vname = item->as.list.items[1];
      for (size_t j = 3; j < i; ++j) {
        const anl_sexpr *prev = decl->as.list.items[j];
        if (is_form(prev, "value") && prev->as.list.len >= 2 &&
            is_atom(prev->as.list.items[1]) &&
            prev->as.list.items[1]->as.atom.len == vname->as.atom.len &&
            memcmp(prev->as.list.items[1]->as.atom.data, vname->as.atom.data,
                   vname->as.atom.len) == 0) {
          return ffi_fail(p, item, ANL_DIAG_E_FFI_ABI, "FFI",
                          "duplicate enum value name");
        }
      }
      bool negative = false;
      uint64_t magnitude = 0;
      if (!parse_signed_atom(item->as.list.items[2], &negative, &magnitude)) {
        return ffi_fail(p, item, ANL_DIAG_FORMAT, "FFI",
                        "invalid enum value integer");
      }
      if (!ffi_enum_value_fits(&scalar->type, negative, magnitude)) {
        return ffi_fail(p, item, ANL_DIAG_E_FFI_ABI, "FFI",
                        "enum value out of range for underlying type");
      }
    }
    if (!ffi_validate_layout_check(p, decl, &scalar->type, NULL, 0)) {
      return false;
    }
    named->type = scalar->type;
    named->state = 2;
    *out = named->type;
    return true;
  }

  const size_t field_count = ffi_count_fields(decl);
  if (field_count == 0) {
    return ffi_fail(p, decl, ANL_DIAG_FORMAT, "FFI",
                    "aggregate requires at least one field");
  }
  size_t *offsets = (size_t *)anl_arena_alloc(
      p->arena, field_count * sizeof(size_t), _Alignof(size_t));
  anl_ffi_field_info *fields = (anl_ffi_field_info *)anl_arena_alloc(
      p->arena, field_count * sizeof(anl_ffi_field_info),
      _Alignof(anl_ffi_field_info));
  if (offsets == NULL || fields == NULL) {
    p->oom = true;
    return false;
  }
  memset(fields, 0, field_count * sizeof(anl_ffi_field_info));
  size_t current = 0;
  size_t max_size = 0;
  size_t max_align = 1;
  const bool is_union = named->kind == FFI_NAMED_UNION;
  size_t field_index = 0;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (!is_form(field, "field")) {
      continue;
    }
    if (field->as.list.len != 3 || !is_atom(field->as.list.items[1])) {
      return ffi_fail(p, field, ANL_DIAG_FORMAT, "FFI",
                      "malformed field declaration");
    }
    anl_ffi_type field_type;
    if (!ffi_parse_type(p, target, table, field->as.list.items[2],
                        &field_type)) {
      return false;
    }
    if (field_type.size == 0 || field_type.align == 0) {
      return ffi_fail(p, field, ANL_DIAG_E_FFI_ABI, "FFI",
                      "field type is incomplete by value");
    }
    if (field_type.align > max_align) {
      max_align = field_type.align;
    }
    if (is_union) {
      offsets[field_index] = 0;
      if (field_type.size > max_size) {
        max_size = field_type.size;
      }
    } else {
      size_t aligned = 0;
      if (!ffi_align_up(current, field_type.align, &aligned) ||
          field_type.size > SIZE_MAX - aligned) {
        return ffi_fail(p, field, ANL_DIAG_E_FFI_ABI, "FFI",
                        "aggregate layout overflow");
      }
      offsets[field_index] = aligned;
      current = aligned + field_type.size;
    }
    for (size_t j = 0; j < field_index; ++j) {
      if (fields[j].name_len == field->as.list.items[1]->as.atom.len &&
          memcmp(fields[j].name, field->as.list.items[1]->as.atom.data,
                 fields[j].name_len) == 0) {
        return ffi_fail(p, field, ANL_DIAG_E_FFI_ABI, "FFI",
                        "duplicate field name");
      }
    }
    fields[field_index].name = field->as.list.items[1]->as.atom.data;
    fields[field_index].name_len = field->as.list.items[1]->as.atom.len;
    fields[field_index].type = field_type;
    field_index += 1;
  }
  const size_t raw_size = is_union ? max_size : current;
  size_t flat_size = 0;
  if (!ffi_align_up(raw_size, max_align, &flat_size) || flat_size == 0) {
    return ffi_fail(p, decl, ANL_DIAG_E_FFI_ABI, "FFI",
                    "aggregate layout overflow");
  }
  size_t resolved_size = 0;
  size_t resolved_align = 0;
  bool explicit_layout = false;
  if (!ffi_resolve_aggregate_layout(p, decl, fields, field_count, is_union,
                                    offsets, flat_size, max_align, offsets,
                                    &resolved_size, &resolved_align,
                                    &explicit_layout)) {
    return false;
  }
  for (size_t i = 0; i < field_count; ++i) {
    fields[i].offset = offsets[i];
  }
  anl_ffi_type type;
  memset(&type, 0, sizeof(type));
  type.kind = ANL_FFI_AGGREGATE;
  type.size = resolved_size;
  type.align = resolved_align;
  type.desc = named;
  named->fields = fields;
  named->field_count = field_count;
  named->explicit_layout = explicit_layout;
  named->type = type;
  named->state = 2;
  *out = type;
  return true;
}

static bool ffi_parse_type(anl_ffi_parser *p, const anl_ffi_target *target,
                           ffi_type_table *table, const anl_sexpr *expr,
                           anl_ffi_type *out) {
  memset(out, 0, sizeof(*out));
  if (is_atom(expr)) {
    if (atom_is(expr, "c-void")) {
      out->kind = ANL_FFI_VOID;
      return true;
    }
    const anl_ffi_scalar_entry *scalar =
        target_scalar(target, expr->as.atom.data, expr->as.atom.len);
    if (scalar != NULL) {
      *out = scalar->type;
      return true;
    }
    anl_ffi_type_desc *named = ffi_find_named(table, expr);
    if (named == NULL) {
      return ffi_fail(p, expr, ANL_DIAG_E_FFI_ABI, "FFI",
                      "unknown FFI type name");
    }
    if (named->kind == FFI_NAMED_OPAQUE) {
      out->kind = ANL_FFI_AGGREGATE;
      return true;
    }
    return ffi_layout_named(p, target, table, named, out);
  }
  if (!is_list(expr) || expr->as.list.len == 0 ||
      !is_atom(expr->as.list.items[0])) {
    return ffi_fail(p, expr, ANL_DIAG_FORMAT, "FFI", "malformed FFI type");
  }
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const anl_sexpr *head = items[0];
  if (atom_is(head, "ptr") || atom_is(head, "ptr-const")) {
    if (expr->as.list.len != 2) {
      return ffi_fail(p, expr, ANL_DIAG_FORMAT, "FFI",
                      "pointer type takes one argument");
    }
    const anl_sexpr *pointee = items[1];
    if (is_atom(pointee)) {
      if (!atom_is(pointee, "c-void") &&
          target_scalar(target, pointee->as.atom.data,
                        pointee->as.atom.len) == NULL &&
          ffi_find_named(table, pointee) == NULL) {
        return ffi_fail(p, pointee, ANL_DIAG_E_FFI_ABI, "FFI",
                        "unknown FFI type name");
      }
    } else {
      anl_ffi_type inner;
      if (!ffi_parse_type(p, target, table, pointee, &inner)) {
        return false;
      }
    }
    out->kind = ANL_FFI_POINTER;
    out->size = target->pointer_size;
    out->align = target->pointer_align;
    return true;
  }
  if (atom_is(head, "fnptr")) {
    if (expr->as.list.len != 3 || !is_form(items[1], "params") ||
        !is_form(items[2], "ret") || items[2]->as.list.len != 2) {
      return ffi_fail(p, expr, ANL_DIAG_FORMAT, "FFI",
                      "fnptr must be (fnptr (params ...) (ret ...))");
    }
    const size_t param_count = items[1]->as.list.len - 1u;
    anl_ffi_sig *sig = (anl_ffi_sig *)anl_arena_alloc(
        p->arena, sizeof(anl_ffi_sig), _Alignof(anl_ffi_sig));
    if (sig == NULL) {
      p->oom = true;
      return false;
    }
    memset(sig, 0, sizeof(*sig));
    if (param_count > 0) {
      sig->params = (anl_ffi_type *)anl_arena_alloc(
          p->arena, param_count * sizeof(anl_ffi_type),
          _Alignof(anl_ffi_type));
      if (sig->params == NULL) {
        p->oom = true;
        return false;
      }
      memset(sig->params, 0, param_count * sizeof(anl_ffi_type));
    }
    sig->param_count = param_count;
    for (size_t i = 1; i < items[1]->as.list.len; ++i) {
      if (!ffi_parse_type(p, target, table, items[1]->as.list.items[i],
                          &sig->params[i - 1])) {
        return false;
      }
    }
    if (!ffi_parse_type(p, target, table, items[2]->as.list.items[1],
                        &sig->ret)) {
      return false;
    }
    out->kind = ANL_FFI_POINTER;
    out->size = target->pointer_size;
    out->align = target->pointer_align;
    out->sig = sig;
    return true;
  }
  if (atom_is(head, "array")) {
    if (expr->as.list.len != 3) {
      return ffi_fail(p, expr, ANL_DIAG_FORMAT, "FFI",
                      "array type takes element type and length");
    }
    anl_ffi_type element;
    size_t count = 0;
    if (!ffi_parse_type(p, target, table, items[1], &element) ||
        !parse_size_atom(items[2], &count)) {
      if (!p->failed) {
        ffi_fail(p, expr, ANL_DIAG_FORMAT, "FFI", "invalid array type");
      }
      return false;
    }
    if (element.size == 0 || element.size > SIZE_MAX / count) {
      return ffi_fail(p, expr, ANL_DIAG_E_FFI_ABI, "FFI",
                      "array layout overflow or incomplete element");
    }
    anl_ffi_type *stored = (anl_ffi_type *)anl_arena_alloc(
        p->arena, sizeof(anl_ffi_type), _Alignof(anl_ffi_type));
    if (stored == NULL) {
      p->oom = true;
      return false;
    }
    *stored = element;
    out->kind = ANL_FFI_AGGREGATE;
    out->size = element.size * count;
    out->align = element.align;
    out->array_element = stored;
    out->array_count = count;
    return true;
  }
  return ffi_fail(p, expr, ANL_DIAG_FORMAT, "FFI", "unknown FFI type form");
}

static bool ffi_validate_binding_types(anl_ffi_parser *p,
                                       const anl_ffi_target *target,
                                       const anl_sexpr *types_section,
                                       ffi_type_table *out_table) {
  memset(out_table, 0, sizeof(*out_table));
  if (types_section == NULL) {
    return true;
  }
  const size_t count = types_section->as.list.len - 1u;
  ffi_type_table table;
  table.items = NULL;
  table.count = count;
  if (count > 0) {
    table.items = (anl_ffi_type_desc *)anl_arena_alloc(
        p->arena, count * sizeof(anl_ffi_type_desc), _Alignof(anl_ffi_type_desc));
    if (table.items == NULL) {
      p->oom = true;
      return false;
    }
    memset(table.items, 0, count * sizeof(anl_ffi_type_desc));
  }
  for (size_t i = 1; i < types_section->as.list.len; ++i) {
    const anl_sexpr *decl = types_section->as.list.items[i];
    if (!is_form(decl, "type") || decl->as.list.len < 3 ||
        !is_atom(decl->as.list.items[1]) ||
        !is_atom(decl->as.list.items[2])) {
      return ffi_fail(p, decl, ANL_DIAG_FORMAT, "FFI",
                      "malformed type declaration");
    }
    const anl_sexpr *kind = decl->as.list.items[1];
    const anl_sexpr *name = decl->as.list.items[2];
    anl_ffi_type_desc *named = &table.items[i - 1u];
    if (atom_is(kind, "opaque")) {
      named->kind = FFI_NAMED_OPAQUE;
    } else if (atom_is(kind, "struct")) {
      named->kind = FFI_NAMED_STRUCT;
    } else if (atom_is(kind, "union")) {
      named->kind = FFI_NAMED_UNION;
    } else if (atom_is(kind, "enum")) {
      named->kind = FFI_NAMED_ENUM;
    } else {
      return ffi_fail(p, kind, ANL_DIAG_FORMAT, "FFI", "unknown type kind");
    }
    named->name = name;
    named->decl = decl;
    if (ffi_find_named(&table, name) != named) {
      return ffi_fail(p, name, ANL_DIAG_E_FFI_ABI, "FFI",
                      "duplicate FFI type name");
    }
  }
  for (size_t i = 0; i < count; ++i) {
    anl_ffi_type laid_out;
    if (!ffi_layout_named(p, target, &table, &table.items[i], &laid_out)) {
      return false;
    }
  }
  *out_table = table;
  return true;
}

static bool parse_effects(anl_ffi_parser *p, const anl_sexpr *form,
                          unsigned *mask) {
  if (!is_form(form, "effects")) {
    return ffi_fail(p, form, ANL_DIAG_E_FFI_ABI, "FFI",
                    "expected effects list");
  }
  if (form->as.list.len == 2 && text_is(form->as.list.items[1], "pure")) {
    *mask = 0;
    return true;
  }
  if (form->as.list.len == 2 && text_is(form->as.list.items[1], "unknown")) {
    *mask = 15u;
    return true;
  }
  unsigned value = 0;
  for (size_t i = 1; i < form->as.list.len; ++i) {
    const anl_sexpr *atom = form->as.list.items[i];
    if (atom_is(atom, "io")) {
      value |= 1u;
    } else if (atom_is(atom, "alloc")) {
      value |= 2u;
    } else if (atom_is(atom, "abort")) {
      value |= 4u;
    } else if (atom_is(atom, "task")) {
      value |= 8u;
    } else {
      return ffi_fail(p, atom, ANL_DIAG_E_FFI_EFFECT, "FFI",
                      "unknown FFI effect");
    }
  }
  *mask = value;
  return true;
}

anl_status anl_ffi_env_create(anl_arena *arena, const anl_ffi_target *target,
                            anl_ffi_env **out, anl_diag_list *diags) {
  (void)diags;
  if (arena == NULL || target == NULL || out == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  anl_ffi_env *env = (anl_ffi_env *)anl_arena_alloc(
      arena, sizeof(anl_ffi_env), _Alignof(anl_ffi_env));
  if (env == NULL) {
    return ANL_ERR_OOM;
  }
  env->arena = arena;
  env->target = target;
  env->bindings = NULL;
  env->restrict_libraries = false;
  env->allowed_libraries = NULL;
  *out = env;
  return ANL_OK;
}

anl_status anl_ffi_binding_parse(anl_arena *arena, anl_ffi_env *env,
                               const char *source, size_t length,
                               anl_diag_list *diags) {
  if (arena == NULL || env == NULL || source == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  anl_sexpr *root = NULL;
  anl_status status = anl_sexpr_parse(arena, source, length, &root, diags);
  if (status != ANL_OK) {
    return status;
  }
  anl_ffi_parser p = {.arena = arena, .diags = diags, .failed = false, .oom = false};
  if (!is_list(root) || root->as.list.len < 2 ||
      !atom_is(root->as.list.items[0], "anlbind") ||
      !atom_is(root->as.list.items[1], "1")) {
    ffi_fail(&p, root, ANL_DIAG_FORMAT, "FFI", "expected (anlbind 1 ...)");
    return p.oom ? ANL_ERR_OOM : ANL_ERR_FORMAT;
  }
  anl_ffi_binding *binding = (anl_ffi_binding *)anl_arena_alloc(
      arena, sizeof(anl_ffi_binding), _Alignof(anl_ffi_binding));
  if (binding == NULL) {
    return ANL_ERR_OOM;
  }
  memset(binding, 0, sizeof(*binding));
  const anl_sexpr *functions_section = NULL;
  const anl_sexpr *types_section = NULL;
  const anl_sexpr *globals_section = NULL;
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *field = root->as.list.items[i];
    if (!is_list(field) || field->as.list.len == 0 ||
        !is_atom(field->as.list.items[0])) {
      ffi_fail(&p, field, ANL_DIAG_FORMAT, "FFI", "malformed anlbind field");
      return p.oom ? ANL_ERR_OOM : ANL_ERR_FORMAT;
    }
    const anl_sexpr *head = field->as.list.items[0];
    if (atom_is(head, "id") && field->as.list.len == 2 &&
        is_atom(field->as.list.items[1])) {
      binding->id = field->as.list.items[1]->as.atom.data;
      binding->id_len = field->as.list.items[1]->as.atom.len;
    } else if (atom_is(head, "target") && field->as.list.len == 2 &&
               is_string(field->as.list.items[1])) {
      binding->target = field->as.list.items[1]->as.string.data;
      binding->target_len = field->as.list.items[1]->as.string.len;
    } else if (atom_is(head, "c-abi") && field->as.list.len == 2 &&
               is_atom(field->as.list.items[1])) {
      binding->c_abi = field->as.list.items[1]->as.atom.data;
      binding->c_abi_len = field->as.list.items[1]->as.atom.len;
    } else if (atom_is(head, "functions")) {
      functions_section = field;
    } else if (atom_is(head, "types")) {
      types_section = field;
    } else if (atom_is(head, "globals")) {
      globals_section = field;
    } else if (atom_is(head, "library")) {
      for (size_t j = 1; j < field->as.list.len; ++j) {
        const anl_sexpr *sub = field->as.list.items[j];
        if (is_form(sub, "runtime-name") && sub->as.list.len == 2 &&
            is_string(sub->as.list.items[1])) {
          binding->runtime_name = sub->as.list.items[1]->as.string.data;
          binding->runtime_name_len = sub->as.list.items[1]->as.string.len;
        }
      }
    }
  }
  if (binding->id == NULL || binding->target == NULL ||
      binding->c_abi == NULL || binding->runtime_name == NULL) {
    ffi_fail(&p, root, ANL_DIAG_E_FFI_ABI, "FFI",
             "binding is missing id, target, c-abi, or runtime-name");
    return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  if (binding->target_len != env->target->target_len ||
      memcmp(binding->target, env->target->target,
             binding->target_len) != 0 ||
      binding->c_abi_len != env->target->c_abi_len ||
      memcmp(binding->c_abi, env->target->c_abi, binding->c_abi_len) != 0) {
    ffi_fail(&p, root, ANL_DIAG_E_FFI_ABI, "FFI",
             "binding target does not match loaded target ABI");
    return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  ffi_type_table table;
  if (!ffi_validate_binding_types(&p, env->target, types_section, &table)) {
    return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  binding->types = table.items;
  binding->type_count = table.count;
  if (globals_section != NULL) {
    for (size_t i = 1; i < globals_section->as.list.len; ++i) {
      const anl_sexpr *global_form = globals_section->as.list.items[i];
      if (!is_form(global_form, "global") || global_form->as.list.len < 2 ||
          !is_atom(global_form->as.list.items[1])) {
        ffi_fail(&p, global_form, ANL_DIAG_FORMAT, "FFI",
                 "malformed global binding");
        return p.oom ? ANL_ERR_OOM : ANL_ERR_FORMAT;
      }
      anl_ffi_global *global = (anl_ffi_global *)anl_arena_alloc(
          arena, sizeof(anl_ffi_global), _Alignof(anl_ffi_global));
      if (global == NULL) {
        return ANL_ERR_OOM;
      }
      memset(global, 0, sizeof(*global));
      global->name = global_form->as.list.items[1]->as.atom.data;
      global->name_len = global_form->as.list.items[1]->as.atom.len;
      const anl_sexpr *type_section = NULL;
      bool have_mutable = false;
      for (size_t j = 2; j < global_form->as.list.len; ++j) {
        const anl_sexpr *field = global_form->as.list.items[j];
        if (!is_list(field) || field->as.list.len == 0 ||
            !is_atom(field->as.list.items[0])) {
          ffi_fail(&p, field, ANL_DIAG_FORMAT, "FFI",
                   "malformed global field");
          return p.oom ? ANL_ERR_OOM : ANL_ERR_FORMAT;
        }
        const anl_sexpr *head = field->as.list.items[0];
        if (atom_is(head, "symbol") && field->as.list.len == 2 &&
            is_string(field->as.list.items[1])) {
          global->symbol = field->as.list.items[1]->as.string.data;
          global->symbol_len = field->as.list.items[1]->as.string.len;
        } else if (atom_is(head, "symbol-version") &&
                   field->as.list.len == 2 &&
                   is_string(field->as.list.items[1])) {
          global->symbol_version = field->as.list.items[1]->as.string.data;
          global->symbol_version_len = field->as.list.items[1]->as.string.len;
        } else if (atom_is(head, "type") && field->as.list.len == 2) {
          type_section = field;
        } else if (atom_is(head, "mutable") && field->as.list.len == 2) {
          if (text_is(field->as.list.items[1], "true")) {
            global->mutable_value = true;
            have_mutable = true;
          } else if (text_is(field->as.list.items[1], "false")) {
            global->mutable_value = false;
            have_mutable = true;
          }
        }
      }
      if (global->symbol == NULL || type_section == NULL || !have_mutable ||
          !ffi_parse_type(&p, env->target, &table,
                          type_section->as.list.items[1], &global->type) ||
          global->type.size == 0 ||
          (global->type.kind == ANL_FFI_AGGREGATE &&
           global->type.desc == NULL) ||
          (global->type.kind == ANL_FFI_POINTER &&
           global->type.sig != NULL)) {
        ffi_fail(&p, global_form, ANL_DIAG_E_FFI_ABI, "FFI",
                 "global binding is missing or has an invalid type");
        return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
      for (anl_ffi_global *existing = binding->globals; existing != NULL;
           existing = existing->next) {
        if ((existing->name_len == global->name_len &&
             memcmp(existing->name, global->name, global->name_len) == 0) ||
            (existing->symbol_len == global->symbol_len &&
             memcmp(existing->symbol, global->symbol, global->symbol_len) == 0)) {
          ffi_fail(&p, global_form, ANL_DIAG_E_FFI_ABI, "FFI",
                   "duplicate global name or symbol");
          return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
        }
      }
      global->next = binding->globals;
      binding->globals = global;
    }
  }
  if (functions_section != NULL) {
    for (size_t i = 1; i < functions_section->as.list.len; ++i) {
      const anl_sexpr *fn_form = functions_section->as.list.items[i];
      if (!is_form(fn_form, "fn") || fn_form->as.list.len < 2 ||
          !is_atom(fn_form->as.list.items[1])) {
        ffi_fail(&p, fn_form, ANL_DIAG_FORMAT, "FFI", "malformed fn binding");
        return p.oom ? ANL_ERR_OOM : ANL_ERR_FORMAT;
      }
      anl_ffi_function *fn = (anl_ffi_function *)anl_arena_alloc(
          arena, sizeof(anl_ffi_function), _Alignof(anl_ffi_function));
      if (fn == NULL) {
        return ANL_ERR_OOM;
      }
      memset(fn, 0, sizeof(*fn));
      fn->name = fn_form->as.list.items[1]->as.atom.data;
      fn->name_len = fn_form->as.list.items[1]->as.atom.len;
      const anl_sexpr *params_section = NULL;
      const anl_sexpr *ret_section = NULL;
      const anl_sexpr *effects_section = NULL;
      bool unwind_ok = false;
      for (size_t j = 2; j < fn_form->as.list.len; ++j) {
        const anl_sexpr *field = fn_form->as.list.items[j];
        if (!is_list(field) || field->as.list.len == 0 ||
            !is_atom(field->as.list.items[0])) {
          ffi_fail(&p, field, ANL_DIAG_FORMAT, "FFI", "malformed fn field");
          return p.oom ? ANL_ERR_OOM : ANL_ERR_FORMAT;
        }
        const anl_sexpr *head = field->as.list.items[0];
        if (atom_is(head, "symbol") && field->as.list.len == 2 &&
            is_string(field->as.list.items[1])) {
          fn->symbol = field->as.list.items[1]->as.string.data;
          fn->symbol_len = field->as.list.items[1]->as.string.len;
        } else if (atom_is(head, "symbol-version") &&
                   field->as.list.len == 2 &&
                   is_string(field->as.list.items[1])) {
          fn->symbol_version = field->as.list.items[1]->as.string.data;
          fn->symbol_version_len = field->as.list.items[1]->as.string.len;
        } else if (atom_is(head, "params")) {
          params_section = field;
        } else if (atom_is(head, "ret") && field->as.list.len == 2) {
          ret_section = field;
        } else if (atom_is(head, "effects")) {
          effects_section = field;
        } else if (atom_is(head, "unwind") && field->as.list.len == 2 &&
                   atom_is(field->as.list.items[1], "none")) {
          unwind_ok = true;
        } else if (atom_is(head, "variadic") || atom_is(head, "varargs") ||
                   atom_is(head, "vararg")) {
          if (field->as.list.len == 1) {
            fn->variadic = true;
          } else if (field->as.list.len == 2 &&
                     text_is(field->as.list.items[1], "true")) {
            fn->variadic = true;
          } else if (field->as.list.len == 2 &&
                     text_is(field->as.list.items[1], "false")) {
            /* explicit false */
          } else {
            ffi_fail(&p, field, ANL_DIAG_FORMAT, "FFI",
                     "variadic must be true or false");
            return p.oom ? ANL_ERR_OOM : ANL_ERR_FORMAT;
          }
        }
      }
      if (fn->symbol == NULL || params_section == NULL || ret_section == NULL ||
          effects_section == NULL || !unwind_ok) {
        ffi_fail(&p, fn_form, ANL_DIAG_E_FFI_ABI, "FFI",
                 "fn binding is missing required fields");
        return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
      size_t param_count = 0;
      for (size_t j = 1; j < params_section->as.list.len; ++j) {
        const anl_sexpr *param = params_section->as.list.items[j];
        if (atom_is(param, "...") || atom_is(param, "varargs") ||
            atom_is(param, "variadic") ||
            is_form(param, "rest") || is_form(param, "varargs") ||
            is_form(param, "variadic")) {
          fn->variadic = true;
          continue;
        }
        param_count += 1u;
      }
      if (param_count > 0) {
        fn->params = (anl_ffi_type *)anl_arena_alloc(
            arena, param_count * sizeof(anl_ffi_type), _Alignof(anl_ffi_type));
        if (fn->params == NULL) {
          return ANL_ERR_OOM;
        }
        memset(fn->params, 0, param_count * sizeof(anl_ffi_type));
      }
      fn->param_count = param_count;
      size_t param_index = 0;
      for (size_t j = 1; j < params_section->as.list.len; ++j) {
        const anl_sexpr *param = params_section->as.list.items[j];
        if (atom_is(param, "...") || atom_is(param, "varargs") ||
            atom_is(param, "variadic") ||
            is_form(param, "rest") || is_form(param, "varargs") ||
            is_form(param, "variadic")) {
          continue;
        }
        if (!is_list(param) || param->as.list.len != 2 ||
            !is_atom(param->as.list.items[0]) ||
            !ffi_parse_type(&p, env->target, &table, param->as.list.items[1],
                            &fn->params[param_index])) {
          ffi_fail(&p, param, ANL_DIAG_FORMAT, "FFI",
                   "malformed binding parameter");
          return p.oom ? ANL_ERR_OOM : ANL_ERR_FORMAT;
        }
        param_index += 1u;
      }
      if (!ffi_parse_type(&p, env->target, &table, ret_section->as.list.items[1],
                          &fn->ret) ||
          !parse_effects(&p, effects_section, &fn->effects)) {
        return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
      for (anl_ffi_function *existing = binding->functions; existing != NULL;
           existing = existing->next) {
        if ((existing->name_len == fn->name_len &&
             memcmp(existing->name, fn->name, fn->name_len) == 0) ||
            (existing->symbol_len == fn->symbol_len &&
             memcmp(existing->symbol, fn->symbol, fn->symbol_len) == 0)) {
          ffi_fail(&p, fn_form, ANL_DIAG_E_FFI_ABI, "FFI",
                   "duplicate function name or symbol in binding");
          return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
        }
      }
      for (const anl_ffi_global *g = binding->globals; g != NULL; g = g->next) {
        if (g->symbol_len == fn->symbol_len &&
            memcmp(g->symbol, fn->symbol, fn->symbol_len) == 0) {
          ffi_fail(&p, fn_form, ANL_DIAG_E_FFI_ABI, "FFI",
                   "function symbol collides with global symbol");
          return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
        }
      }
      fn->next = binding->functions;
      binding->functions = fn;
    }
  }
  binding->next = env->bindings;
  env->bindings = binding;
  return ANL_OK;
}

const anl_ffi_binding *anl_ffi_find_binding(const anl_ffi_env *env,
                                          const char *id, size_t id_len) {
  if (env == NULL || id == NULL) {
    return NULL;
  }
  for (const anl_ffi_binding *b = env->bindings; b != NULL; b = b->next) {
    if (b->id_len == id_len && memcmp(b->id, id, id_len) == 0) {
      return b;
    }
  }
  return NULL;
}

const anl_ffi_function *anl_ffi_find_function(const anl_ffi_binding *binding,
                                            const char *name, size_t name_len) {
  if (binding == NULL || name == NULL) {
    return NULL;
  }
  for (const anl_ffi_function *f = binding->functions; f != NULL; f = f->next) {
    if (f->name_len == name_len && memcmp(f->name, name, name_len) == 0) {
      return f;
    }
  }
  return NULL;
}

const anl_ffi_global *anl_ffi_find_global(const anl_ffi_binding *binding,
                                        const char *name, size_t name_len) {
  if (binding == NULL || name == NULL) {
    return NULL;
  }
  for (const anl_ffi_global *g = binding->globals; g != NULL; g = g->next) {
    if (g->name_len == name_len && memcmp(g->name, name, name_len) == 0) {
      return g;
    }
  }
  return NULL;
}

bool anl_ffi_library_allowed(const anl_ffi_env *env, const char *name,
                            size_t name_len) {
  if (env == NULL || name == NULL) {
    return false;
  }
  if (!env->restrict_libraries) {
    return true;
  }
  for (const anl_ffi_allowed_library *lib = env->allowed_libraries;
       lib != NULL; lib = lib->next) {
    if (lib->name_len == name_len &&
        memcmp(lib->name, name, name_len) == 0) {
      return true;
    }
  }
  return false;
}

bool anl_ffi_target_matches(const anl_ffi_env *env, const char *target,
                           size_t target_len) {
  if (env == NULL || env->target == NULL || target == NULL) {
    return false;
  }
  return env->target->target_len == target_len &&
         memcmp(env->target->target, target, target_len) == 0;
}

const anl_ffi_type_desc *anl_ffi_find_type_desc(const anl_ffi_binding *binding,
                                              const char *name,
                                              size_t name_len) {
  if (binding == NULL || name == NULL) {
    return NULL;
  }
  for (size_t i = 0; i < binding->type_count; ++i) {
    const anl_ffi_type_desc *desc = &binding->types[i];
    if (desc->name != NULL && desc->name->as.atom.len == name_len &&
        memcmp(desc->name->as.atom.data, name, name_len) == 0) {
      return desc;
    }
  }
  return NULL;
}

bool anl_ffi_type_desc_info(const anl_ffi_type_desc *desc, anl_ffi_type *out) {
  if (desc == NULL || out == NULL) {
    return false;
  }
  *out = desc->type;
  return true;
}

size_t anl_ffi_type_desc_field_count(const anl_ffi_type_desc *desc) {
  return desc != NULL ? desc->field_count : 0;
}

const anl_ffi_field_info *anl_ffi_type_desc_field(const anl_ffi_type_desc *desc,
                                                size_t index) {
  if (desc == NULL || index >= desc->field_count) {
    return NULL;
  }
  return &desc->fields[index];
}

const char *anl_ffi_type_desc_name(const anl_ffi_type_desc *desc,
                                   size_t *len) {
  if (desc == NULL || desc->name == NULL || desc->name->kind != ANL_SEXPR_ATOM) {
    if (len != NULL) {
      *len = 0;
    }
    return NULL;
  }
  if (len != NULL) {
    *len = desc->name->as.atom.len;
  }
  return desc->name->as.atom.data;
}

static bool native_sig_type(const anl_sexpr *t, anl_ffi_type *out,
                            bool allow_void, char *err, size_t errcap) {
  memset(out, 0, sizeof(*out));
  if (!is_atom(t)) {
    if (err != NULL && errcap > 0u) {
      snprintf(err, errcap, "native module symbol types must be scalar atoms");
    }
    return false;
  }
  if (atom_is(t, "unit")) {
    if (!allow_void) {
      if (err != NULL && errcap > 0u) {
        snprintf(err, errcap, "unit is only allowed as a return type");
      }
      return false;
    }
    out->kind = ANL_FFI_VOID;
    return true;
  }
  if (atom_is(t, "bool")) {
    out->kind = ANL_FFI_BOOL;
    out->size = 1;
    out->align = 1;
    return true;
  }
  static const struct {
    const char *name;
    anl_ffi_type_kind kind;
    unsigned bits;
    bool is_signed;
    size_t size;
  } scalars[] = {
      {"i8", ANL_FFI_INT, 8, true, 1},
      {"i16", ANL_FFI_INT, 16, true, 2},
      {"i32", ANL_FFI_INT, 32, true, 4},
      {"i64", ANL_FFI_INT, 64, true, 8},
      {"u8", ANL_FFI_INT, 8, false, 1},
      {"u16", ANL_FFI_INT, 16, false, 2},
      {"u32", ANL_FFI_INT, 32, false, 4},
      {"u64", ANL_FFI_INT, 64, false, 8},
      {"f32", ANL_FFI_FLOAT, 32, false, 4},
      {"f64", ANL_FFI_FLOAT, 64, false, 8},
  };
  for (size_t i = 0; i < sizeof(scalars) / sizeof(scalars[0]); ++i) {
    if (atom_is(t, scalars[i].name)) {
      out->kind = scalars[i].kind;
      out->bits = scalars[i].bits;
      out->is_signed = scalars[i].is_signed;
      out->size = scalars[i].size;
      out->align = scalars[i].size;
      return true;
    }
  }
  if (err != NULL && errcap > 0u) {
    snprintf(err, errcap,
             "unsupported native module symbol type (expected scalar)");
  }
  return false;
}

anl_status anl_ffi_function_parse_type(anl_arena *arena, const char *name,
                                       size_t name_len, const char *symbol,
                                       size_t symbol_len,
                                       const anl_sexpr *fn_type,
                                       anl_ffi_function **out, char *err,
                                       size_t errcap) {
  if (out != NULL) *out = NULL;
  if (arena == NULL || fn_type == NULL || out == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  if (!is_form(fn_type, "fn") || fn_type->as.list.len != 4u) {
    if (err != NULL && errcap > 0u) {
      snprintf(err, errcap,
               "expected (fn (params TYPE...) (ret TYPE) (effects ...))");
    }
    return ANL_ERR_CHECK;
  }
  const anl_sexpr *params = fn_type->as.list.items[1];
  const anl_sexpr *ret = fn_type->as.list.items[2];
  const anl_sexpr *effects = fn_type->as.list.items[3];
  if (!is_form(params, "params") || !is_form(ret, "ret") ||
      ret->as.list.len != 2u || !is_form(effects, "effects")) {
    if (err != NULL && errcap > 0u) {
      snprintf(err, errcap,
               "expected (fn (params TYPE...) (ret TYPE) (effects ...))");
    }
    return ANL_ERR_CHECK;
  }
  size_t param_count = params->as.list.len - 1u;
  if (param_count > 32u) {
    if (err != NULL && errcap > 0u) snprintf(err, errcap, "too many parameters");
    return ANL_ERR_CHECK;
  }
  anl_ffi_function *fn = (anl_ffi_function *)anl_arena_alloc(
      arena, sizeof(anl_ffi_function), _Alignof(anl_ffi_function));
  if (fn == NULL) return ANL_ERR_OOM;
  memset(fn, 0, sizeof(*fn));
  fn->name = name;
  fn->name_len = name_len;
  fn->symbol = symbol;
  fn->symbol_len = symbol_len;
  if (param_count > 0u) {
    fn->params = (anl_ffi_type *)anl_arena_alloc(
        arena, param_count * sizeof(anl_ffi_type), _Alignof(anl_ffi_type));
    if (fn->params == NULL) return ANL_ERR_OOM;
    memset(fn->params, 0, param_count * sizeof(anl_ffi_type));
  }
  fn->param_count = param_count;
  for (size_t i = 0; i < param_count; ++i) {
    if (!native_sig_type(params->as.list.items[i + 1u], &fn->params[i], false,
                         err, errcap)) {
      return ANL_ERR_CHECK;
    }
  }
  if (!native_sig_type(ret->as.list.items[1], &fn->ret, true, err, errcap)) {
    return ANL_ERR_CHECK;
  }
  unsigned mask = 0;
  for (size_t i = 1; i < effects->as.list.len; ++i) {
    const anl_sexpr *e = effects->as.list.items[i];
    if (atom_is(e, "io")) mask |= 1u;
    else if (atom_is(e, "alloc")) mask |= 2u;
    else if (atom_is(e, "abort")) mask |= 4u;
    else if (atom_is(e, "task")) mask |= 8u;
    else {
      if (err != NULL && errcap > 0u) {
        snprintf(err, errcap, "unknown effect in native symbol type");
      }
      return ANL_ERR_CHECK;
    }
  }
  fn->effects = mask;
  *out = fn;
  return ANL_OK;
}

bool anl_ffi_type_desc_is_union(const anl_ffi_type_desc *desc) {
  return desc != NULL && desc->kind == FFI_NAMED_UNION;
}

bool anl_ffi_type_desc_has_explicit_layout(const anl_ffi_type_desc *desc) {
  return desc != NULL && desc->explicit_layout;
}

static bool ffi_abi_scalar_supported(const anl_ffi_type *ft) {
  switch (ft->kind) {
    case ANL_FFI_INT:
      return (ft->bits == 8u || ft->bits == 16u || ft->bits == 32u ||
              ft->bits == 64u) &&
             ft->size > 0u && ft->size <= 8u;
    case ANL_FFI_BOOL:
      return ft->size > 0u && ft->size <= 8u;
    case ANL_FFI_FLOAT:
      return (ft->bits == 32u && ft->size == 4u) ||
             (ft->bits == 64u && ft->size == 8u);
    case ANL_FFI_POINTER:
      return ft->size > 0u && ft->size <= 8u;
    default:
      return false;
  }
}

static bool ffi_abi_validate(const anl_ffi_type *ft, unsigned depth,
                             anl_ffi_abi_type *out) {
  if (ft == NULL || out == NULL || depth > 16u) {
    return false;
  }
  if (ft->kind != ANL_FFI_AGGREGATE) {
    return ffi_abi_scalar_supported(ft);
  }
  if (ft->size == 0u || ft->align == 0u) {
    return false;
  }
  if (ft->desc != NULL) {
    if (ft->desc->kind == FFI_NAMED_UNION) {
      out->has_union = true;
    }
    if (depth > 0u) {
      out->has_nested = true;
    }
    const size_t count = anl_ffi_type_desc_field_count(ft->desc);
    if (count == 0u) {
      return false;
    }
    for (size_t i = 0; i < count; ++i) {
      const anl_ffi_field_info *fi = anl_ffi_type_desc_field(ft->desc, i);
      if (fi == NULL || fi->offset > ft->size ||
          fi->type.size == 0u || fi->type.size > ft->size - fi->offset) {
        return false;
      }
      if (!ffi_abi_validate(&fi->type, depth + 1u, out)) {
        return false;
      }
    }
    return true;
  }
  if (ft->array_element == NULL || ft->array_count == 0u) {
    return false;
  }
  out->has_array = true;
  if (ft->array_element->size > 0u &&
      ft->array_count > SIZE_MAX / ft->array_element->size) {
    return false;
  }
  if (ft->array_element->size * ft->array_count != ft->size) {
    return false;
  }
  return ffi_abi_validate(ft->array_element, depth + 1u, out);
}

static bool ffi_abi_mark(const anl_ffi_type *ft, size_t base,
                         unsigned marks[2], unsigned depth) {
  if (ft == NULL || depth > 16u || base > 16u ||
      ft->size == 0u || ft->size > 16u - base) {
    return false;
  }
  if (ft->kind == ANL_FFI_AGGREGATE) {
    if (ft->desc != NULL) {
      const size_t count = anl_ffi_type_desc_field_count(ft->desc);
      if (count == 0u) {
        return false;
      }
      for (size_t i = 0; i < count; ++i) {
        const anl_ffi_field_info *fi = anl_ffi_type_desc_field(ft->desc, i);
        if (fi == NULL || fi->offset > ft->size ||
            fi->type.size == 0u || fi->type.size > ft->size - fi->offset) {
          return false;
        }
        if (!ffi_abi_mark(&fi->type, base + fi->offset, marks, depth + 1u)) {
          return false;
        }
      }
      return true;
    }
    if (ft->array_element == NULL || ft->array_count == 0u) {
      return false;
    }
    for (size_t i = 0; i < ft->array_count; ++i) {
      if (ft->array_element->size > 0u &&
          i > (SIZE_MAX - base) / ft->array_element->size) {
        return false;
      }
      const size_t off = base + i * ft->array_element->size;
      if (!ffi_abi_mark(ft->array_element, off, marks, depth + 1u)) {
        return false;
      }
    }
    return true;
  }
  if (!ffi_abi_scalar_supported(ft)) {
    return false;
  }
  const unsigned mark = ft->kind == ANL_FFI_FLOAT ? 2u : 1u;
  for (size_t i = 0; i < ft->size; ++i) {
    marks[(base + i) / 8u] |= mark;
  }
  return true;
}

bool anl_ffi_classify_aggregate(const anl_ffi_type *ft,
                                anl_ffi_abi_type *out) {
  if (ft == NULL || out == NULL) {
    return false;
  }
  memset(out, 0, sizeof(*out));
  out->size = ft->size;
  out->cls[0] = ANL_FFI_ABI_INTEGER;
  out->cls[1] = ANL_FFI_ABI_INTEGER;
  if (ft->kind != ANL_FFI_AGGREGATE) {
    return false;
  }
  if (!ffi_abi_validate(ft, 0u, out)) {
    return false;
  }
  out->supported = true;
  if (ft->size > 16u) {
    out->memory = true;
    out->eightbytes = 0u;
    return true;
  }
  unsigned marks[2] = {0u, 0u};
  if (!ffi_abi_mark(ft, 0u, marks, 0u)) {
    out->supported = false;
    return false;
  }
  out->eightbytes = ft->size <= 8u ? 1u : 2u;
  for (unsigned c = 0; c < out->eightbytes; ++c) {
    if ((marks[c] & 1u) != 0u) {
      out->cls[c] = ANL_FFI_ABI_INTEGER;
    } else if ((marks[c] & 2u) != 0u) {
      out->cls[c] = ANL_FFI_ABI_SSE;
    } else {
      out->cls[c] = ANL_FFI_ABI_INTEGER;
    }
  }
  return true;
}

bool anl_ffi_sysv_call_supported(void) {
#if defined(__x86_64__) && !defined(_WIN32)
  return true;
#else
  return false;
#endif
}

#if defined(__x86_64__) && !defined(_WIN32)
_Static_assert(offsetof(anl_ffi_call_frame, gp) == 0u, "gp offset");
_Static_assert(offsetof(anl_ffi_call_frame, sse) == 48u, "sse offset");
_Static_assert(offsetof(anl_ffi_call_frame, stack) == 112u, "stack offset");
_Static_assert(offsetof(anl_ffi_call_frame, stack_bytes) == 120u,
               "stack_bytes offset");
_Static_assert(offsetof(anl_ffi_call_frame, sse_count) == 128u,
               "sse_count offset");
__asm__(
    ".text\n"
    ".globl anl_ffi_sysv_call\n"
    ".type anl_ffi_sysv_call,@function\n"
    "anl_ffi_sysv_call:\n"
    "  push %rbp\n"
    "  mov %rsp, %rbp\n"
    "  push %rbx\n"
    "  push %r12\n"
    "  push %r13\n"
    "  push %r14\n"
    "  mov %rdi, %r14\n"
    "  mov %rsi, %r12\n"
    "  mov %rdx, %rbx\n"
    "  mov %rcx, %r13\n"
    "  mov 120(%r12), %rax\n"
    "  add $15, %rax\n"
    "  and $-16, %rax\n"
    "  sub %rax, %rsp\n"
    "  mov 120(%r12), %rcx\n"
    "  test %rcx, %rcx\n"
    "  jz 1f\n"
    "  mov 112(%r12), %rsi\n"
    "  mov %rsp, %rdi\n"
    "  cld\n"
    "  rep movsb\n"
    "1:\n"
    "  mov 0(%r12), %rdi\n"
    "  mov 8(%r12), %rsi\n"
    "  mov 16(%r12), %rdx\n"
    "  mov 24(%r12), %rcx\n"
    "  mov 32(%r12), %r8\n"
    "  mov 40(%r12), %r9\n"
    "  movq 48(%r12), %xmm0\n"
    "  movq 56(%r12), %xmm1\n"
    "  movq 64(%r12), %xmm2\n"
    "  movq 72(%r12), %xmm3\n"
    "  movq 80(%r12), %xmm4\n"
    "  movq 88(%r12), %xmm5\n"
    "  movq 96(%r12), %xmm6\n"
    "  movq 104(%r12), %xmm7\n"
    "  movzbl 128(%r12), %eax\n"
    "  call *%r14\n"
    "  mov %rax, 0(%rbx)\n"
    "  mov %rdx, 8(%rbx)\n"
    "  movq %xmm0, 0(%r13)\n"
    "  movq %xmm1, 8(%r13)\n"
    "  lea -32(%rbp), %rsp\n"
    "  pop %r14\n"
    "  pop %r13\n"
    "  pop %r12\n"
    "  pop %rbx\n"
    "  pop %rbp\n"
    "  ret\n"
    ".size anl_ffi_sysv_call, .-anl_ffi_sysv_call\n"
    ".text\n");
#else
void anl_ffi_sysv_call(void *fn, const anl_ffi_call_frame *frame,
                       uint64_t gp_out[2], uint64_t sse_out[2]) {
  (void)fn;
  (void)frame;
  (void)gp_out;
  (void)sse_out;
}
#endif
