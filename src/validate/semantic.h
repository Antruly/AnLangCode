#ifndef ANLANG_SEMANTIC_INTERNAL_H
#define ANLANG_SEMANTIC_INTERNAL_H

#include "anlangc/arena.h"
#include "anlangc/check.h"
#include "anlangc/core.h"
#include "anlangc/diag.h"
#include "anlangc/ffi.h"
#include "anlangc/sexpr.h"
#include "anlangc/status.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef enum anl_sem_kind {
  ANL_SEM_UNIT = 0,
  ANL_SEM_BOOL,
  ANL_SEM_INT,
  ANL_SEM_FLOAT,
  ANL_SEM_STRING,
  ANL_SEM_NAMED,
  ANL_SEM_ARRAY,
  ANL_SEM_OWN,
  ANL_SEM_SHARED,
  ANL_SEM_REF,
  ANL_SEM_REF_MUT,
  ANL_SEM_SLICE,
  ANL_SEM_SLICE_MUT,
  ANL_SEM_RESULT,
  ANL_SEM_REGION_TOKEN,
  ANL_SEM_PTR,
  ANL_SEM_PTR_MUT,
  ANL_SEM_LIBRARY,
  ANL_SEM_EXTERN_FN,
  ANL_SEM_FFI_AGG,
  ANL_SEM_CALLBACK_FN,
  ANL_SEM_VECTOR,
  ANL_SEM_FN,
  ANL_SEM_DYN,
  ANL_SEM_CLOSURE,
  ANL_SEM_CAPTURE_ENV
} anl_sem_kind;

typedef enum anl_capture_kind {
  ANL_CAPTURE_COPY = 0,
  ANL_CAPTURE_MOVE,
  ANL_CAPTURE_BORROW,
  ANL_CAPTURE_BORROW_MUT
} anl_capture_kind;

typedef struct anl_sem_capture {
  anl_capture_kind kind;
  struct anl_sem_type *type;
  const anl_sexpr *region;
} anl_sem_capture;

typedef enum anl_effect_bits {
  ANL_EFFECT_IO = 1u << 0,
  ANL_EFFECT_ALLOC = 1u << 1,
  ANL_EFFECT_ABORT = 1u << 2,
  ANL_EFFECT_TASK = 1u << 3
} anl_effect_bits;

typedef struct anl_sem_type anl_sem_type;
typedef struct anl_named_type anl_named_type;
typedef struct anl_fn_ctx anl_fn_ctx;
typedef struct anl_fn_entry anl_fn_entry;
struct anl_ffi_env;
struct anl_ffi_function;

typedef enum anl_named_kind {
  ANL_NAMED_STRUCT = 0,
  ANL_NAMED_ENUM,
  ANL_NAMED_OPAQUE
} anl_named_kind;

struct anl_named_type {
  const anl_sexpr *name;
  const anl_sexpr *decl;
  anl_named_kind kind;
  anl_named_type *next;
};

struct anl_sem_type {
  anl_sem_kind kind;
  unsigned bits;
  bool is_signed;
  anl_named_type *named;
  anl_sem_type *inner;
  anl_sem_type *element;
  const anl_sexpr *region;
  size_t length;
  const char *library_name;
  size_t library_name_len;
  bool native_module;
  const struct anl_ffi_function *ffi_fn;
  const anl_ffi_type_desc *ffi_desc;
  size_t ffi_size;
  size_t ffi_align;
  const void *callback_fn;
  /* Function value signature (ANL_SEM_FN). */
  anl_sem_type **fn_params;
  size_t fn_param_count;
  anl_sem_type *fn_ret;
  unsigned fn_effects;
  const anl_sexpr *fn_name;
  const anl_fn_entry *fn_target;
  /* Method value metadata carried by an internal (fn ... (method KIND REGION))
     type marker. Function type equality ignores these fields so method values
     remain compatible with ordinary (fn ...) signatures. */
  bool fn_method;
  bool fn_linear;
  bool fn_unsafe;
  const anl_sexpr *fn_method_region;
  /* Closure/capture environment descriptors (ANL_SEM_CLOSURE and
     ANL_SEM_CAPTURE_ENV). */
  anl_sem_capture *captures;
  size_t capture_count;
  const anl_sexpr **closure_regions;
  size_t closure_region_count;
  /* Trait name for (dyn Trait) values (ANL_SEM_DYN). */
  const anl_sexpr *dyn_trait;
};

struct anl_fn_entry {
  const anl_sexpr *decl;
  const anl_sexpr *name;
  bool is_import;
  struct anl_fn_entry *next;
};

typedef struct anl_type_checker {
  anl_arena *arena;
  const anl_core_module *module;
  anl_diag_list *diags;
  anl_named_type *named_types;
  anl_fn_entry *functions;
  anl_fn_ctx *checked_functions;
  const struct anl_ffi_env *ffi;
  bool failed;
  bool oom;
} anl_type_checker;

typedef struct anl_region_binding {
  const anl_sexpr *name;
  struct anl_region_binding *next;
} anl_region_binding;

typedef struct anl_region_scope {
  const anl_sexpr *regions_form;
  anl_region_binding *extra;
} anl_region_scope;

typedef struct anl_local_binding {
  const anl_sexpr *name;
  anl_sem_type *type;
  bool is_param;
  struct anl_local_binding *next;
} anl_local_binding;

typedef struct anl_temp_binding {
  const anl_sexpr *name;
  anl_sem_type *type;
  size_t block;
  struct anl_temp_binding *next;
} anl_temp_binding;

typedef struct anl_loan_binding {
  const anl_sexpr *name;
  struct anl_loan_binding *next;
} anl_loan_binding;

typedef struct anl_block_info {
  const anl_sexpr *form;
  const anl_sexpr *label;
} anl_block_info;

struct anl_fn_ctx {
  anl_type_checker *checker;
  const anl_sexpr *fn;
  const anl_sexpr *regions_form;
  const anl_sexpr *params_form;
  const anl_sexpr *blocks_form;
  anl_region_scope scope;
  anl_local_binding *locals;
  anl_temp_binding *temps;
  anl_loan_binding *loans;
  anl_sem_type *return_type;
  anl_block_info *blocks;
  size_t block_count;
  uint8_t *edges;
  bool *reachable;
  size_t *order;
  size_t order_count;
  size_t words;
  uint64_t *dom;
  size_t current_block;
  bool is_unsafe_fn;
  bool is_exported_c;
  const char *instance_context;
  anl_fn_ctx *next_checked;
};

typedef struct anl_checked_program {
  anl_type_checker *checker;
  const anl_checked_instance *instances;
  size_t instance_count;
} anl_checked_program;

bool anl_sem_type_equal(const anl_sem_type *a, const anl_sem_type *b);
bool anl_sem_type_is_copy(const anl_sem_type *type);
bool anl_sem_type_requires_consumption(const anl_sem_type *type);
bool anl_sem_type_droppable(const anl_sem_type *type);
bool anl_sem_type_is_integer(const anl_sem_type *type);

bool anl_check_lookup_temp(anl_fn_ctx *fc, const anl_sexpr *expr,
                          anl_sem_type **out);
bool anl_check_resolve_place(anl_fn_ctx *fc, const anl_sexpr *expr,
                            anl_sem_type **out);
bool anl_check_block_dominates(const anl_fn_ctx *fc, size_t def, size_t use);
bool anl_check_region_known(const anl_fn_ctx *fc, const anl_sexpr *name);
bool anl_check_resolve_unscoped_type(anl_type_checker *chk,
                                    const anl_sexpr *expr,
                                    anl_sem_type **out);
/* Build internal closure/capture environment types for evaluator and
   backend diagnostics. */
bool anl_check_capture_env_type(anl_type_checker *chk,
                                anl_sem_type *const *types, size_t count,
                                anl_sem_type **out);
bool anl_check_capture_env_type_kinds(anl_type_checker *chk,
                                      const anl_capture_kind *kinds,
                                      anl_sem_type *const *types, size_t count,
                                      anl_sem_type **out);
bool anl_check_capture_env_type_full(anl_type_checker *chk,
                                     const anl_capture_kind *kinds,
                                     const anl_sexpr *const *regions,
                                     anl_sem_type *const *types, size_t count,
                                     anl_sem_type **out);
bool anl_check_closure_make_type(anl_type_checker *chk,
                                 const anl_sem_type *env_type,
                                 const anl_sexpr *symbol,
                                 anl_sem_type **out);
/* Build the function-value signature type for a declared function name. */
bool anl_check_resolve_fn_signature(anl_type_checker *chk,
                                    const anl_sexpr *name,
                                    anl_sem_type **out);

#endif
