#ifndef ANLANG_FFI_H
#define ANLANG_FFI_H

#include "anlangc/arena.h"
#include "anlangc/diag.h"
#include "anlangc/status.h"

#include <stdbool.h>
#include <stddef.h>

typedef struct uv_ffi_target uv_ffi_target;
typedef struct uv_ffi_env uv_ffi_env;
typedef struct uv_ffi_binding uv_ffi_binding;
typedef struct uv_ffi_function uv_ffi_function;
typedef struct uv_ffi_global uv_ffi_global;
typedef struct uv_ffi_type_desc uv_ffi_type_desc;
typedef struct uv_ffi_sig uv_ffi_sig;
typedef struct uv_ffi_field_info uv_ffi_field_info;

typedef enum uv_ffi_type_kind {
  UV_FFI_VOID = 0,
  UV_FFI_INT,
  UV_FFI_FLOAT,
  UV_FFI_BOOL,
  UV_FFI_POINTER,
  UV_FFI_AGGREGATE
} uv_ffi_type_kind;

typedef struct uv_ffi_type {
  uv_ffi_type_kind kind;
  unsigned bits;
  bool is_signed;
  size_t size;
  size_t align;
  uv_ffi_type_desc *desc;
  const uv_ffi_sig *sig;
} uv_ffi_type;

struct uv_ffi_sig {
  uv_ffi_type *params;
  size_t param_count;
  uv_ffi_type ret;
};

struct uv_ffi_field_info {
  const char *name;
  size_t name_len;
  size_t offset;
  uv_ffi_type type;
};

struct uv_ffi_function {
  const char *name;
  size_t name_len;
  const char *symbol;
  size_t symbol_len;
  const char *symbol_version;
  size_t symbol_version_len;
  uv_ffi_type *params;
  size_t param_count;
  uv_ffi_type ret;
  unsigned effects;
  uv_ffi_function *next;
};

struct uv_ffi_global {
  const char *name;
  size_t name_len;
  const char *symbol;
  size_t symbol_len;
  const char *symbol_version;
  size_t symbol_version_len;
  uv_ffi_type type;
  bool mutable_value;
  uv_ffi_global *next;
};

struct uv_ffi_binding {
  const char *id;
  size_t id_len;
  const char *target;
  size_t target_len;
  const char *c_abi;
  size_t c_abi_len;
  const char *runtime_name;
  size_t runtime_name_len;
  uv_ffi_type_desc *types;
  size_t type_count;
  uv_ffi_function *functions;
  uv_ffi_global *globals;
  uv_ffi_binding *next;
};

typedef struct uv_ffi_allowed_library {
  const char *name;
  size_t name_len;
  struct uv_ffi_allowed_library *next;
} uv_ffi_allowed_library;

struct uv_ffi_env {
  uv_arena *arena;
  const uv_ffi_target *target;
  uv_ffi_binding *bindings;
  bool restrict_libraries;
  uv_ffi_allowed_library *allowed_libraries;
};

/*
 * Parse a target ABI descriptor and create an FFI environment. Binding
 * parsing checks that the binding's target and c-abi match this target.
 * Source buffers and arena must outlive the environment and lookups.
 */
uv_status uv_ffi_target_parse(uv_arena *arena, const char *source,
                              size_t length, uv_ffi_target **out,
                              uv_diag_list *diags);
uv_status uv_ffi_env_create(uv_arena *arena, const uv_ffi_target *target,
                            uv_ffi_env **out, uv_diag_list *diags);
uv_status uv_ffi_binding_parse(uv_arena *arena, uv_ffi_env *env,
                               const char *source, size_t length,
                               uv_diag_list *diags);

const uv_ffi_binding *uv_ffi_find_binding(const uv_ffi_env *env,
                                          const char *id, size_t id_len);
const uv_ffi_function *uv_ffi_find_function(const uv_ffi_binding *binding,
                                            const char *name, size_t name_len);
const uv_ffi_global *uv_ffi_find_global(const uv_ffi_binding *binding,
                                        const char *name, size_t name_len);
bool uv_ffi_library_allowed(const uv_ffi_env *env, const char *name,
                            size_t name_len);
bool uv_ffi_target_matches(const uv_ffi_env *env, const char *target,
                           size_t target_len);
const uv_ffi_type_desc *uv_ffi_find_type_desc(const uv_ffi_binding *binding,
                                              const char *name, size_t name_len);
bool uv_ffi_type_desc_info(const uv_ffi_type_desc *desc, uv_ffi_type *out);
size_t uv_ffi_type_desc_field_count(const uv_ffi_type_desc *desc);
const uv_ffi_field_info *uv_ffi_type_desc_field(const uv_ffi_type_desc *desc,
                                                size_t index);

#endif
