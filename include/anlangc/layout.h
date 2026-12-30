#ifndef ANLANG_LAYOUT_H
#define ANLANG_LAYOUT_H

#include "anlangc/sexpr.h"

#include <stdbool.h>
#include <stddef.h>

typedef enum anl_repr_kind {
  ANL_REPR_NONE = 0,
  ANL_REPR_C,
  ANL_REPR_C_PACKED
} anl_repr_kind;

/* Trait object fat-pointer/vtable ABI version (TRAITS_OBJECTS.md section 2.3).
 * The vtable header layout is frozen for version 1: size, align, drop, then
 * method slots in declaration/supertrait-closure order. */
#define ANL_VTABLE_ABI_VERSION 1u

/* Find a named type declaration in a list containing (type ...) forms.
 * The list may be a Core (types ...) section, a module root (anl 1 ...),
 * or any other list whose direct or (types ...) children are type decls. */
const anl_sexpr *anl_layout_find_type_decl(const anl_sexpr *decls,
                                           const anl_sexpr *name);

/* True when atom is a built-in primitive type name or a declared type. */
bool anl_layout_atom_is_known_type(const anl_sexpr *decls,
                                   const anl_sexpr *atom);

/* Validate a (repr c) or (repr c packed) annotation form. */
bool anl_layout_parse_repr(const anl_sexpr *form, anl_repr_kind *out);

/* Read and validate the optional layout annotation on a type declaration.
 * Non-struct declarations must not carry (repr ...). */
bool anl_layout_decl_repr(const anl_sexpr *decl, anl_repr_kind *out);

/* Raw pointer target whitelist from RAW_MEMORY.md section 2.4. */
bool anl_layout_ptr_target_valid(const anl_sexpr *decls,
                                 const anl_sexpr *type);

/* True when the type is or (recursively) contains a raw pointer. */
bool anl_layout_contains_rawptr(const anl_sexpr *decls,
                                const anl_sexpr *type);

/* Shared safety predicate: only declarations/closure types explicitly marked
   (safety unsafe) may contain raw pointer types. */
bool anl_safety_form_is_unsafe(const anl_sexpr *form);
bool anl_decl_is_unsafe(const anl_sexpr *decl);
bool anl_closure_type_is_unsafe(const anl_sexpr *type);
bool anl_safety_permits_rawptr(bool declared_unsafe);
/* True when the type contains a raw pointer that is not already enclosed in
   an explicitly unsafe closure type (used by function/field signature checks). */
bool anl_layout_contains_rawptr_outside_unsafe_closure(
    const anl_sexpr *decls, const anl_sexpr *type);

/* Field type whitelist for repr(C)/packed structs from section 8.3. */
bool anl_layout_repr_field_valid(const anl_sexpr *decls,
                                 const anl_sexpr *type);

/* Strict layout-known size/alignment (scalars, raw pointers, fixed arrays,
 * nested repr(C)/packed structs). Plain structs/enums/opaque are rejected. */
bool anl_layout_size_align(const anl_sexpr *decls, const anl_sexpr *type,
                           size_t *size, size_t *align);

/* Backend storage layout: same algorithm, also accepting plain structs with
 * the existing natural alignment layout. */
bool anl_layout_storage_size_align(const anl_sexpr *decls,
                                   const anl_sexpr *type, size_t *size,
                                   size_t *align);

/* Direct field offset in a repr(C)/packed struct. */
bool anl_layout_field_offset(const anl_sexpr *decls, const anl_sexpr *type,
                             const anl_sexpr *field_name, size_t *offset,
                             const anl_sexpr **field_type);

#endif
