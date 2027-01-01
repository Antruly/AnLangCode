#ifndef ANLANG_FFI_H
#define ANLANG_FFI_H

#include "anlangc/arena.h"
#include "anlangc/diag.h"
#include "anlangc/status.h"
#include "anlangc/sexpr.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct anl_ffi_target anl_ffi_target;
typedef struct anl_ffi_env anl_ffi_env;
typedef struct anl_ffi_binding anl_ffi_binding;
typedef struct anl_ffi_function anl_ffi_function;
typedef struct anl_ffi_global anl_ffi_global;
typedef struct anl_ffi_type_desc anl_ffi_type_desc;
typedef struct anl_ffi_sig anl_ffi_sig;
typedef struct anl_ffi_field_info anl_ffi_field_info;

typedef enum anl_ffi_type_kind {
  ANL_FFI_VOID = 0,
  ANL_FFI_INT,
  ANL_FFI_FLOAT,
  ANL_FFI_BOOL,
  ANL_FFI_POINTER,
  ANL_FFI_AGGREGATE
} anl_ffi_type_kind;

typedef struct anl_ffi_type {
  anl_ffi_type_kind kind;
  unsigned bits;
  bool is_signed;
  size_t size;
  size_t align;
  anl_ffi_type_desc *desc;
  const anl_ffi_sig *sig;
  struct anl_ffi_type *array_element;
  size_t array_count;
} anl_ffi_type;

typedef enum anl_ffi_abi_class {
  ANL_FFI_ABI_INTEGER = 0,
  ANL_FFI_ABI_SSE = 1,
  ANL_FFI_ABI_MEMORY = 2
} anl_ffi_abi_class;

typedef struct anl_ffi_abi_type {
  bool supported;
  bool memory;
  bool has_union;
  bool has_nested;
  bool has_array;
  size_t size;
  unsigned eightbytes;
  anl_ffi_abi_class cls[2];
} anl_ffi_abi_type;

typedef struct anl_ffi_call_frame {
  uint64_t gp[6];
  uint64_t sse[8];
  const uint8_t *stack;
  size_t stack_bytes;
  /* Variadic calls pass the number of SSE registers used in %al. */
  unsigned sse_count;
} anl_ffi_call_frame;

struct anl_ffi_sig {
  anl_ffi_type *params;
  size_t param_count;
  anl_ffi_type ret;
};

struct anl_ffi_field_info {
  const char *name;
  size_t name_len;
  size_t offset;
  anl_ffi_type type;
};

struct anl_ffi_function {
  const char *name;
  size_t name_len;
  const char *symbol;
  size_t symbol_len;
  const char *symbol_version;
  size_t symbol_version_len;
  anl_ffi_type *params;
  size_t param_count;
  anl_ffi_type ret;
  unsigned effects;
  bool variadic;
  anl_ffi_function *next;
};

struct anl_ffi_global {
  const char *name;
  size_t name_len;
  const char *symbol;
  size_t symbol_len;
  const char *symbol_version;
  size_t symbol_version_len;
  anl_ffi_type type;
  bool mutable_value;
  anl_ffi_global *next;
};

struct anl_ffi_binding {
  const char *id;
  size_t id_len;
  const char *target;
  size_t target_len;
  const char *c_abi;
  size_t c_abi_len;
  const char *runtime_name;
  size_t runtime_name_len;
  anl_ffi_type_desc *types;
  size_t type_count;
  anl_ffi_function *functions;
  anl_ffi_global *globals;
  anl_ffi_binding *next;
};

typedef struct anl_ffi_allowed_library {
  const char *name;
  size_t name_len;
  struct anl_ffi_allowed_library *next;
} anl_ffi_allowed_library;

struct anl_ffi_env {
  anl_arena *arena;
  const anl_ffi_target *target;
  anl_ffi_binding *bindings;
  bool restrict_libraries;
  anl_ffi_allowed_library *allowed_libraries;
};

/*
 * Parse a target ABI descriptor and create an FFI environment. Binding
 * parsing checks that the binding's target and c-abi match this target.
 * Source buffers and arena must outlive the environment and lookups.
 */
anl_status anl_ffi_target_parse(anl_arena *arena, const char *source,
                              size_t length, anl_ffi_target **out,
                              anl_diag_list *diags);
anl_status anl_ffi_env_create(anl_arena *arena, const anl_ffi_target *target,
                            anl_ffi_env **out, anl_diag_list *diags);
anl_status anl_ffi_binding_parse(anl_arena *arena, anl_ffi_env *env,
                               const char *source, size_t length,
                               anl_diag_list *diags);

const anl_ffi_binding *anl_ffi_find_binding(const anl_ffi_env *env,
                                          const char *id, size_t id_len);
const anl_ffi_function *anl_ffi_find_function(const anl_ffi_binding *binding,
                                            const char *name, size_t name_len);
const anl_ffi_global *anl_ffi_find_global(const anl_ffi_binding *binding,
                                        const char *name, size_t name_len);
bool anl_ffi_library_allowed(const anl_ffi_env *env, const char *name,
                            size_t name_len);
bool anl_ffi_target_matches(const anl_ffi_env *env, const char *target,
                           size_t target_len);

/*
 * Build a typed function descriptor from an AnLang function type form:
 *   (fn (params TYPE...) (ret TYPE) (effects ...))
 * Native module loader symbols support scalar integer, bool and float types
 * (unit only as the return type). Returns ANL_ERR_CHECK on invalid shapes.
 */
anl_status anl_ffi_function_parse_type(anl_arena *arena, const char *name,
                                       size_t name_len, const char *symbol,
                                       size_t symbol_len,
                                       const anl_sexpr *fn_type,
                                       anl_ffi_function **out, char *err,
                                       size_t errcap);
const anl_ffi_type_desc *anl_ffi_find_type_desc(const anl_ffi_binding *binding,
                                              const char *name, size_t name_len);
const char *anl_ffi_type_desc_name(const anl_ffi_type_desc *desc, size_t *len);
bool anl_ffi_type_desc_info(const anl_ffi_type_desc *desc, anl_ffi_type *out);
size_t anl_ffi_type_desc_field_count(const anl_ffi_type_desc *desc);
const anl_ffi_field_info *anl_ffi_type_desc_field(const anl_ffi_type_desc *desc,
                                                size_t index);
bool anl_ffi_type_desc_is_union(const anl_ffi_type_desc *desc);
bool anl_ffi_type_desc_has_explicit_layout(const anl_ffi_type_desc *desc);

/*
 * Classify a by-value FFI aggregate according to the x86-64 System V ABI
 * eightbyte rules used by the reference interpreter and LLVM backend.
 * Structs, unions, nested aggregates and arrays of scalar fields are
 * classified recursively; union members merge their eightbyte classes at
 * offset zero, and large (>16 byte) values are MEMORY.
 */
bool anl_ffi_classify_aggregate(const anl_ffi_type *ft,
                                anl_ffi_abi_type *out);
bool anl_ffi_sysv_call_supported(void);
void anl_ffi_sysv_call(void *fn, const anl_ffi_call_frame *frame,
                       uint64_t gp_out[2], uint64_t sse_out[2]);

#endif
