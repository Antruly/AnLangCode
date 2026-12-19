#ifndef ANLANG_DIAG_H
#define ANLANG_DIAG_H

#include <stdbool.h>
#include <stddef.h>

typedef enum uv_diag_code {
  UV_DIAG_NONE = 0,
  UV_DIAG_INTERNAL,
  UV_DIAG_INVALID_ARGUMENT,
  UV_DIAG_OUT_OF_MEMORY,
  UV_DIAG_IO,
  UV_DIAG_NOT_IMPLEMENTED,
  UV_DIAG_FORMAT,
  UV_DIAG_UNKNOWN_NAME,
  UV_DIAG_DUPLICATE_NAME,
  UV_DIAG_TYPE_MISMATCH,
  UV_DIAG_TYPE_INVALID,
  UV_DIAG_PLACE_INVALID,
  UV_DIAG_UNSUPPORTED,
  UV_DIAG_E_INIT_READ,
  UV_DIAG_E_PARTIAL_MOVE,
  UV_DIAG_E_STORE_INITIALIZED,
  UV_DIAG_E_LOAN_CONFLICT,
  UV_DIAG_E_LOAN_END_LIVE_REF,
  UV_DIAG_E_LOAN_AFTER_END,
  UV_DIAG_E_LOAN_OUTLIVES_REGION,
  UV_DIAG_E_REGION_ESCAPE,
  UV_DIAG_E_REGION_CLOSE_LIVE,
  UV_DIAG_E_UNCONSUMED_VALUE,
  UV_DIAG_E_LINEAR_DROP,
  UV_DIAG_E_EFFECT_MISMATCH,
  UV_DIAG_E_REGION_RELATION,
  UV_DIAG_E_INDEX_UNPROVEN,
  UV_DIAG_E_UNSAFE_CONTEXT,
  UV_DIAG_E_BOUNDS_PROOF_MISSING,
  UV_DIAG_E_ARITH_PROOF_MISSING,
  UV_DIAG_E_CONTROL_FLOW,
  UV_DIAG_E_FFI_ABI,
  UV_DIAG_E_FFI_EFFECT,
  UV_DIAG_E_EXTERN_UNSAFE,
  UV_DIAG_E_LIBRARY_CLOSE_LIVE
} uv_diag_code;

typedef struct uv_span {
  size_t start;
  size_t end;
} uv_span;

typedef struct uv_diag {
  uv_diag_code code;
  const char *rule;
  size_t node;
  uv_span span;
  const char *message;
} uv_diag;

typedef struct uv_diag_list {
  uv_diag *items;
  size_t len;
  size_t cap;
} uv_diag_list;

void uv_diag_list_init(uv_diag_list *list);
void uv_diag_list_free(uv_diag_list *list);
bool uv_diag_list_push(uv_diag_list *list, uv_diag diag);

const char *uv_diag_code_name(uv_diag_code code);

#endif
