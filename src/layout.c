#include "anlangc/layout.h"
#include "anlangc/checked.h"

#include <stdint.h>
#include <string.h>

typedef struct layout_ctx {
  const anl_sexpr *decls;
  bool allow_plain;
  const anl_sexpr *stack[32];
  size_t depth;
} layout_ctx;

static bool is_list(const anl_sexpr *e) {
  return e != NULL && e->kind == ANL_SEXPR_LIST;
}

static bool is_atom(const anl_sexpr *e) {
  return e != NULL && e->kind == ANL_SEXPR_ATOM;
}

static bool atom_is(const anl_sexpr *e, const char *s) {
  if (!is_atom(e)) {
    return false;
  }
  size_t n = strlen(s);
  return e->as.atom.len == n && memcmp(e->as.atom.data, s, n) == 0;
}

static bool atoms_equal(const anl_sexpr *a, const anl_sexpr *b) {
  return is_atom(a) && is_atom(b) && a->as.atom.len == b->as.atom.len &&
         memcmp(a->as.atom.data, b->as.atom.data, a->as.atom.len) == 0;
}

static bool is_form(const anl_sexpr *e, const char *name) {
  return is_list(e) && e->as.list.len > 0 &&
         atom_is(e->as.list.items[0], name);
}

static bool parse_positive_size(const anl_sexpr *e, size_t *out) {
  if (!is_atom(e) || e->as.atom.len == 0) {
    return false;
  }
  size_t value = 0;
  for (size_t i = 0; i < e->as.atom.len; ++i) {
    unsigned char c = (unsigned char)e->as.atom.data[i];
    if (c < '0' || c > '9') {
      return false;
    }
    size_t mul = 0;
    size_t next = 0;
    if (!anl_size_mul(value, 10, &mul) ||
        !anl_size_add(mul, (size_t)(c - '0'), &next)) {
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

static size_t align_up(size_t value, size_t align) {
  if (align <= 1) {
    return value;
  }
  return (value + align - 1u) / align * align;
}

static const anl_sexpr *find_decl(const anl_sexpr *decls,
                                  const anl_sexpr *name) {
  if (!is_list(decls) || !is_atom(name)) {
    return NULL;
  }
  for (size_t i = 0; i < decls->as.list.len; ++i) {
    const anl_sexpr *item = decls->as.list.items[i];
    if (is_form(item, "types")) {
      const anl_sexpr *found = find_decl(item, name);
      if (found != NULL) {
        return found;
      }
      continue;
    }
    if (is_form(item, "type") && item->as.list.len >= 3 &&
        atoms_equal(item->as.list.items[2], name)) {
      return item;
    }
  }
  return NULL;
}

const anl_sexpr *anl_layout_find_type_decl(const anl_sexpr *decls,
                                           const anl_sexpr *name) {
  return find_decl(decls, name);
}

static bool is_primitive_name(const anl_sexpr *atom) {
  static const char *const names[] = {
      "unit", "bool", "i8", "i16", "i32", "i64", "i128",
      "u8", "u16", "u32", "u64", "u128", "f32", "f64",
      "string", "u8x16", "u8x32", "region-token"};
  for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); ++i) {
    if (atom_is(atom, names[i])) {
      return true;
    }
  }
  return false;
}

bool anl_layout_atom_is_known_type(const anl_sexpr *decls,
                                   const anl_sexpr *atom) {
  if (!is_atom(atom)) {
    return false;
  }
  if (is_primitive_name(atom)) {
    return true;
  }
  return find_decl(decls, atom) != NULL;
}

bool anl_layout_parse_repr(const anl_sexpr *form, anl_repr_kind *out) {
  if (!is_form(form, "repr") || form->as.list.len < 2 ||
      form->as.list.len > 3) {
    return false;
  }
  const anl_sexpr *mode = form->as.list.items[1];
  if (!atom_is(mode, "c")) {
    return false;
  }
  if (form->as.list.len == 2) {
    *out = ANL_REPR_C;
    return true;
  }
  if (!atom_is(form->as.list.items[2], "packed")) {
    return false;
  }
  *out = ANL_REPR_C_PACKED;
  return true;
}

bool anl_layout_decl_repr(const anl_sexpr *decl, anl_repr_kind *out) {
  if (!is_form(decl, "type") || decl->as.list.len < 3) {
    return false;
  }
  *out = ANL_REPR_NONE;
  const bool is_struct = atom_is(decl->as.list.items[1], "struct");
  size_t start = 3;
  if (is_struct && decl->as.list.len > 3 &&
      is_form(decl->as.list.items[3], "repr")) {
    if (!anl_layout_parse_repr(decl->as.list.items[3], out)) {
      return false;
    }
    start = 4;
  }
  for (size_t i = start; i < decl->as.list.len; ++i) {
    if (is_form(decl->as.list.items[i], "repr")) {
      return false;
    }
  }
  return true;
}

static bool ptr_target_valid(const anl_sexpr *decls, const anl_sexpr *type) {
  if (is_atom(type)) {
    if (atom_is(type, "bool") || atom_is(type, "f32") ||
        atom_is(type, "f64")) {
      return true;
    }
    static const char *const ints[] = {"i8", "i16", "i32", "i64",
                                       "u8", "u16", "u32", "u64"};
    for (size_t i = 0; i < sizeof(ints) / sizeof(ints[0]); ++i) {
      if (atom_is(type, ints[i])) {
        return true;
      }
    }
    const anl_sexpr *decl = find_decl(decls, type);
    if (decl == NULL) {
      return false;
    }
    if (atom_is(decl->as.list.items[1], "opaque")) {
      return true;
    }
    if (!atom_is(decl->as.list.items[1], "struct")) {
      return false;
    }
    anl_repr_kind repr = ANL_REPR_NONE;
    return anl_layout_decl_repr(decl, &repr) && repr != ANL_REPR_NONE;
  }
  if (!is_list(type) || type->as.list.len == 0 ||
      !is_atom(type->as.list.items[0])) {
    return false;
  }
  const anl_sexpr *head = type->as.list.items[0];
  if (atom_is(head, "rawptr") || atom_is(head, "rawptr-mut") ||
      atom_is(head, "ptr") || atom_is(head, "ptr-mut")) {
    return type->as.list.len == 2 &&
           ptr_target_valid(decls, type->as.list.items[1]);
  }
  if (atom_is(head, "array")) {
    size_t length = 0;
    return type->as.list.len == 3 &&
           ptr_target_valid(decls, type->as.list.items[1]) &&
           parse_positive_size(type->as.list.items[2], &length);
  }
  return false;
}

bool anl_layout_ptr_target_valid(const anl_sexpr *decls,
                                 const anl_sexpr *type) {
  return ptr_target_valid(decls, type);
}

static bool is_scalar_layout_atom(const anl_sexpr *atom) {
  if (atom_is(atom, "bool") || atom_is(atom, "f32") ||
      atom_is(atom, "f64")) {
    return true;
  }
  static const char *const ints[] = {"i8", "i16", "i32", "i64",
                                     "u8", "u16", "u32", "u64"};
  for (size_t i = 0; i < sizeof(ints) / sizeof(ints[0]); ++i) {
    if (atom_is(atom, ints[i])) {
      return true;
    }
  }
  return false;
}

static bool scalar_size_align(const anl_sexpr *atom, size_t *sz, size_t *al) {
  if (atom_is(atom, "bool")) {
    *sz = 1; *al = 1; return true;
  }
  if (atom_is(atom, "i8") || atom_is(atom, "u8")) {
    *sz = 1; *al = 1; return true;
  }
  if (atom_is(atom, "i16") || atom_is(atom, "u16")) {
    *sz = 2; *al = 2; return true;
  }
  if (atom_is(atom, "i32") || atom_is(atom, "u32") ||
      atom_is(atom, "f32")) {
    *sz = 4; *al = 4; return true;
  }
  if (atom_is(atom, "i64") || atom_is(atom, "u64") ||
      atom_is(atom, "f64")) {
    *sz = 8; *al = 8; return true;
  }
  return false;
}

static bool layout_type(layout_ctx *lc, const anl_sexpr *t, size_t *sz,
                        size_t *al);

static bool layout_struct(layout_ctx *lc, const anl_sexpr *decl, size_t *sz,
                          size_t *al) {
  for (size_t i = 0; i < lc->depth; ++i) {
    if (lc->stack[i] == decl) {
      return false;
    }
  }
  if (lc->depth >= 32) {
    return false;
  }
  lc->stack[lc->depth++] = decl;
  anl_repr_kind repr = ANL_REPR_NONE;
  if (!anl_layout_decl_repr(decl, &repr) ||
      (repr == ANL_REPR_NONE && !lc->allow_plain)) {
    lc->depth -= 1;
    return false;
  }
  const bool packed = repr == ANL_REPR_C_PACKED;
  size_t offset = 0;
  size_t max_align = 1;
  bool any = false;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (!is_form(field, "field")) {
      continue;
    }
    if (field->as.list.len != 3) {
      lc->depth -= 1;
      return false;
    }
    size_t fs = 0;
    size_t fa = 1;
    if (!layout_type(lc, field->as.list.items[2], &fs, &fa)) {
      lc->depth -= 1;
      return false;
    }
    any = true;
    if (packed) {
      offset += fs;
    } else {
      offset = align_up(offset, fa) + fs;
      if (fa > max_align) {
        max_align = fa;
      }
    }
  }
  lc->depth -= 1;
  if (!any) {
    return false;
  }
  if (packed) {
    *sz = offset;
    *al = 1;
  } else {
    *sz = align_up(offset, max_align);
    *al = max_align;
  }
  return true;
}

static bool layout_type(layout_ctx *lc, const anl_sexpr *t, size_t *sz,
                        size_t *al) {
  if (t == NULL) {
    return false;
  }
  if (is_atom(t)) {
    if (scalar_size_align(t, sz, al)) {
      return true;
    }
    const anl_sexpr *decl = find_decl(lc->decls, t);
    if (decl == NULL || !atom_is(decl->as.list.items[1], "struct")) {
      return false;
    }
    return layout_struct(lc, decl, sz, al);
  }
  if (!is_list(t) || t->as.list.len == 0 ||
      !is_atom(t->as.list.items[0])) {
    return false;
  }
  const anl_sexpr *head = t->as.list.items[0];
  if (atom_is(head, "rawptr") || atom_is(head, "rawptr-mut") ||
      atom_is(head, "ptr") || atom_is(head, "ptr-mut")) {
    if (t->as.list.len != 2 ||
        !ptr_target_valid(lc->decls, t->as.list.items[1])) {
      return false;
    }
    *sz = 8;
    *al = 8;
    return true;
  }
  if (atom_is(head, "dyn")) {
    /* Fat pointer: data pointer followed by vtable pointer (TRAITS_OBJECTS.md
       section 2.2; x86_64/Windows x64 pointer width and alignment). */
    if (t->as.list.len != 2 || !is_atom(t->as.list.items[1])) {
      return false;
    }
    *sz = 16;
    *al = 8;
    return true;
  }
  if (atom_is(head, "array")) {
    size_t length = 0;
    size_t es = 0;
    size_t ea = 1;
    if (t->as.list.len != 3 ||
        !parse_positive_size(t->as.list.items[2], &length) ||
        !layout_type(lc, t->as.list.items[1], &es, &ea)) {
      return false;
    }
    size_t total = 0;
    if (!anl_size_mul(es, length, &total)) {
      return false;
    }
    *sz = total;
    *al = ea;
    return true;
  }
  return false;
}

bool anl_layout_size_align(const anl_sexpr *decls, const anl_sexpr *type,
                           size_t *size, size_t *align) {
  layout_ctx lc;
  memset(&lc, 0, sizeof(lc));
  lc.decls = decls;
  lc.allow_plain = false;
  return layout_type(&lc, type, size, align);
}

bool anl_layout_storage_size_align(const anl_sexpr *decls,
                                   const anl_sexpr *type, size_t *size,
                                   size_t *align) {
  layout_ctx lc;
  memset(&lc, 0, sizeof(lc));
  lc.decls = decls;
  lc.allow_plain = true;
  return layout_type(&lc, type, size, align);
}

bool anl_layout_repr_field_valid(const anl_sexpr *decls,
                                 const anl_sexpr *type) {
  if (is_atom(type)) {
    if (is_scalar_layout_atom(type)) {
      return true;
    }
    const anl_sexpr *decl = find_decl(decls, type);
    if (decl == NULL || !atom_is(decl->as.list.items[1], "struct")) {
      return false;
    }
    anl_repr_kind repr = ANL_REPR_NONE;
    return anl_layout_decl_repr(decl, &repr) && repr != ANL_REPR_NONE;
  }
  if (!is_list(type) || type->as.list.len == 0 ||
      !is_atom(type->as.list.items[0])) {
    return false;
  }
  const anl_sexpr *head = type->as.list.items[0];
  if (atom_is(head, "rawptr") || atom_is(head, "rawptr-mut") ||
      atom_is(head, "ptr") || atom_is(head, "ptr-mut")) {
    return type->as.list.len == 2 &&
           ptr_target_valid(decls, type->as.list.items[1]);
  }
  if (atom_is(head, "array")) {
    size_t length = 0;
    return type->as.list.len == 3 &&
           parse_positive_size(type->as.list.items[2], &length) &&
           anl_layout_repr_field_valid(decls, type->as.list.items[1]);
  }
  return false;
}

static bool contains_rawptr_rec(const anl_sexpr *decls,
                                const anl_sexpr *type,
                                const anl_sexpr **visited, size_t depth,
                                bool skip_unsafe_closure) {
  if (type == NULL) {
    return false;
  }
  if (is_list(type)) {
    if (type->as.list.len > 0 && is_atom(type->as.list.items[0])) {
      const anl_sexpr *head = type->as.list.items[0];
      if (atom_is(head, "rawptr") || atom_is(head, "rawptr-mut") ||
          atom_is(head, "ptr") || atom_is(head, "ptr-mut")) {
        return true;
      }
      if (skip_unsafe_closure && anl_closure_type_is_unsafe(type)) {
        return false;
      }
    }
    for (size_t i = 0; i < type->as.list.len; ++i) {
      if (contains_rawptr_rec(decls, type->as.list.items[i], visited,
                              depth, skip_unsafe_closure)) {
        return true;
      }
    }
    return false;
  }
  if (!is_atom(type)) {
    return false;
  }
  const anl_sexpr *decl = find_decl(decls, type);
  if (decl == NULL || decl->as.list.len < 3) {
    return false;
  }
  for (size_t i = 0; i < depth && i < 16; ++i) {
    if (visited[i] == decl) {
      return false;
    }
  }
  if (depth >= 16) {
    return false;
  }
  const anl_sexpr *next_visited[16];
  for (size_t i = 0; i < depth; ++i) {
    next_visited[i] = visited[i];
  }
  next_visited[depth] = decl;
  if (atom_is(decl->as.list.items[1], "struct")) {
    for (size_t i = 3; i < decl->as.list.len; ++i) {
      const anl_sexpr *field = decl->as.list.items[i];
      if (!is_form(field, "field") || field->as.list.len != 3) {
        continue;
      }
      if (contains_rawptr_rec(decls, field->as.list.items[2], next_visited,
                              depth + 1, skip_unsafe_closure)) {
        return true;
      }
    }
  } else if (atom_is(decl->as.list.items[1], "enum")) {
    for (size_t i = 3; i < decl->as.list.len; ++i) {
      const anl_sexpr *variant = decl->as.list.items[i];
      if (!is_form(variant, "variant")) {
        continue;
      }
      for (size_t j = 2; j < variant->as.list.len; ++j) {
        const anl_sexpr *field = variant->as.list.items[j];
        if (is_form(field, "field") && field->as.list.len == 3 &&
            contains_rawptr_rec(decls, field->as.list.items[2], next_visited,
                                depth + 1, skip_unsafe_closure)) {
          return true;
        }
      }
    }
  }
  return false;
}

bool anl_layout_contains_rawptr(const anl_sexpr *decls,
                                const anl_sexpr *type) {
  const anl_sexpr *visited[16];
  memset(visited, 0, sizeof(visited));
  return contains_rawptr_rec(decls, type, visited, 0, false);
}

bool anl_layout_contains_rawptr_outside_unsafe_closure(
    const anl_sexpr *decls, const anl_sexpr *type) {
  const anl_sexpr *visited[16];
  memset(visited, 0, sizeof(visited));
  return contains_rawptr_rec(decls, type, visited, 0, true);
}

bool anl_safety_form_is_unsafe(const anl_sexpr *form) {
  return is_list(form) && form->as.list.len == 2u &&
         atom_is(form->as.list.items[0], "safety") &&
         atom_is(form->as.list.items[1], "unsafe");
}

bool anl_decl_is_unsafe(const anl_sexpr *decl) {
  if (!is_list(decl)) {
    return false;
  }
  for (size_t i = 2u; i < decl->as.list.len; ++i) {
    if (anl_safety_form_is_unsafe(decl->as.list.items[i])) {
      return true;
    }
  }
  return false;
}

bool anl_closure_type_is_unsafe(const anl_sexpr *type) {
  if (!is_list(type) || type->as.list.len < 2u ||
      !atom_is(type->as.list.items[0], "closure")) {
    return false;
  }
  for (size_t i = 1u; i < type->as.list.len; ++i) {
    if (anl_safety_form_is_unsafe(type->as.list.items[i])) {
      return true;
    }
  }
  return false;
}

bool anl_safety_permits_rawptr(bool declared_unsafe) {
  return declared_unsafe;
}

bool anl_layout_field_offset(const anl_sexpr *decls, const anl_sexpr *type,
                             const anl_sexpr *field_name, size_t *offset,
                             const anl_sexpr **field_type) {
  if (!is_atom(type) || !is_atom(field_name)) {
    return false;
  }
  const anl_sexpr *decl = find_decl(decls, type);
  if (decl == NULL || !atom_is(decl->as.list.items[1], "struct")) {
    return false;
  }
  anl_repr_kind repr = ANL_REPR_NONE;
  if (!anl_layout_decl_repr(decl, &repr) || repr == ANL_REPR_NONE) {
    return false;
  }
  layout_ctx lc;
  memset(&lc, 0, sizeof(lc));
  lc.decls = decls;
  lc.allow_plain = false;
  lc.stack[lc.depth++] = decl;
  size_t cur = 0;
  bool found = false;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (!is_form(field, "field")) {
      continue;
    }
    if (field->as.list.len != 3) {
      lc.depth -= 1;
      return false;
    }
    size_t fs = 0;
    size_t fa = 1;
    if (!layout_type(&lc, field->as.list.items[2], &fs, &fa)) {
      lc.depth -= 1;
      return false;
    }
    if (!(repr == ANL_REPR_C_PACKED)) {
      cur = align_up(cur, fa);
    }
    if (atoms_equal(field->as.list.items[1], field_name)) {
      *offset = cur;
      if (field_type != NULL) {
        *field_type = field->as.list.items[2];
      }
      found = true;
    }
    cur += fs;
  }
  lc.depth -= 1;
  return found;
}
