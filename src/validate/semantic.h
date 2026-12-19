#ifndef ANLANG_SEMANTIC_INTERNAL_H
#define ANLANG_SEMANTIC_INTERNAL_H

#include "anlangc/arena.h"
#include "anlangc/core.h"
#include "anlangc/diag.h"
#include "anlangc/ffi.h"
#include "anlangc/sexpr.h"
#include "anlangc/status.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef enum uv_sem_kind {
  UV_SEM_UNIT = 0,
  UV_SEM_BOOL,
  UV_SEM_INT,
  UV_SEM_FLOAT,
  UV_SEM_STRING,
  UV_SEM_NAMED,
  UV_SEM_ARRAY,
  UV_SEM_OWN,
  UV_SEM_SHARED,
  UV_SEM_REF,
  UV_SEM_REF_MUT,
  UV_SEM_SLICE,
  UV_SEM_SLICE_MUT,
  UV_SEM_RESULT,
  UV_SEM_REGION_TOKEN,
  UV_SEM_PTR,
  UV_SEM_PTR_MUT,
  UV_SEM_LIBRARY,
  UV_SEM_EXTERN_FN,
  UV_SEM_FFI_AGG,
  UV_SEM_CALLBACK_FN
} uv_sem_kind;

typedef struct uv_sem_type uv_sem_type;
typedef struct uv_named_type uv_named_type;
typedef struct uv_fn_ctx uv_fn_ctx;
struct uv_ffi_env;
struct uv_ffi_function;

typedef enum uv_named_kind {
  UV_NAMED_STRUCT = 0,
  UV_NAMED_ENUM,
  UV_NAMED_OPAQUE
} uv_named_kind;

struct uv_named_type {
  const uv_sexpr *name;
  const uv_sexpr *decl;
  uv_named_kind kind;
  uv_named_type *next;
};

struct uv_sem_type {
  uv_sem_kind kind;
  unsigned bits;
  bool is_signed;
  uv_named_type *named;
  uv_sem_type *inner;
  uv_sem_type *element;
  const uv_sexpr *region;
  size_t length;
  const char *library_name;
  size_t library_name_len;
  const struct uv_ffi_function *ffi_fn;
  const uv_ffi_type_desc *ffi_desc;
  size_t ffi_size;
  size_t ffi_align;
  const void *callback_fn;
};

typedef struct uv_fn_entry {
  const uv_sexpr *decl;
  const uv_sexpr *name;
  bool is_import;
  struct uv_fn_entry *next;
} uv_fn_entry;

typedef struct uv_type_checker {
  uv_arena *arena;
  const uv_core_module *module;
  uv_diag_list *diags;
  uv_named_type *named_types;
  uv_fn_entry *functions;
  uv_fn_ctx *checked_functions;
  const struct uv_ffi_env *ffi;
  bool failed;
  bool oom;
} uv_type_checker;

typedef struct uv_region_binding {
  const uv_sexpr *name;
  struct uv_region_binding *next;
} uv_region_binding;

typedef struct uv_region_scope {
  const uv_sexpr *regions_form;
  uv_region_binding *extra;
} uv_region_scope;

typedef struct uv_local_binding {
  const uv_sexpr *name;
  uv_sem_type *type;
  bool is_param;
  struct uv_local_binding *next;
} uv_local_binding;

typedef struct uv_temp_binding {
  const uv_sexpr *name;
  uv_sem_type *type;
  size_t block;
  struct uv_temp_binding *next;
} uv_temp_binding;

typedef struct uv_loan_binding {
  const uv_sexpr *name;
  struct uv_loan_binding *next;
} uv_loan_binding;

typedef struct uv_block_info {
  const uv_sexpr *form;
  const uv_sexpr *label;
} uv_block_info;

struct uv_fn_ctx {
  uv_type_checker *checker;
  const uv_sexpr *fn;
  const uv_sexpr *regions_form;
  const uv_sexpr *params_form;
  const uv_sexpr *blocks_form;
  uv_region_scope scope;
  uv_local_binding *locals;
  uv_temp_binding *temps;
  uv_loan_binding *loans;
  uv_sem_type *return_type;
  uv_block_info *blocks;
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
  uv_fn_ctx *next_checked;
};

typedef struct uv_checked_program {
  uv_type_checker *checker;
} uv_checked_program;

bool uv_sem_type_equal(const uv_sem_type *a, const uv_sem_type *b);
bool uv_sem_type_is_copy(const uv_sem_type *type);
bool uv_sem_type_requires_consumption(const uv_sem_type *type);
bool uv_sem_type_droppable(const uv_sem_type *type);
bool uv_sem_type_is_integer(const uv_sem_type *type);

bool uv_check_lookup_temp(uv_fn_ctx *fc, const uv_sexpr *expr,
                          uv_sem_type **out);
bool uv_check_resolve_place(uv_fn_ctx *fc, const uv_sexpr *expr,
                            uv_sem_type **out);
bool uv_check_block_dominates(const uv_fn_ctx *fc, size_t def, size_t use);
bool uv_check_region_known(const uv_fn_ctx *fc, const uv_sexpr *name);
bool uv_check_resolve_unscoped_type(uv_type_checker *chk,
                                    const uv_sexpr *expr,
                                    uv_sem_type **out);

#endif
