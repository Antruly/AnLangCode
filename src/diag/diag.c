#include "anlangc/diag.h"
#include "anlangc/checked.h"

#include <stdlib.h>

#define UV_DIAG_INITIAL_CAPACITY ((size_t)8)

void uv_diag_list_init(uv_diag_list *list) {
  if (list == NULL) {
    return;
  }
  list->items = NULL;
  list->len = 0;
  list->cap = 0;
}

void uv_diag_list_free(uv_diag_list *list) {
  if (list == NULL) {
    return;
  }
  free(list->items);
  list->items = NULL;
  list->len = 0;
  list->cap = 0;
}

bool uv_diag_list_push(uv_diag_list *list, uv_diag diag) {
  if (list == NULL) {
    return false;
  }
  if (list->len == list->cap) {
    size_t new_cap = list->cap == 0 ? UV_DIAG_INITIAL_CAPACITY : 0;
    if (list->cap != 0 && !uv_size_mul(list->cap, 2, &new_cap)) {
      return false;
    }
    size_t bytes = 0;
    if (!uv_size_mul(new_cap, sizeof(uv_diag), &bytes)) {
      return false;
    }
    uv_diag *items = (uv_diag *)realloc(list->items, bytes);
    if (items == NULL) {
      return false;
    }
    list->items = items;
    list->cap = new_cap;
  }
  list->items[list->len] = diag;
  list->len += 1;
  return true;
}

const char *uv_diag_code_name(uv_diag_code code) {
  switch (code) {
    case UV_DIAG_NONE:
      return "NONE";
    case UV_DIAG_INTERNAL:
      return "INTERNAL";
    case UV_DIAG_INVALID_ARGUMENT:
      return "INVALID_ARGUMENT";
    case UV_DIAG_OUT_OF_MEMORY:
      return "OUT_OF_MEMORY";
    case UV_DIAG_IO:
      return "IO";
    case UV_DIAG_NOT_IMPLEMENTED:
      return "NOT_IMPLEMENTED";
    case UV_DIAG_FORMAT:
      return "FORMAT";
    case UV_DIAG_UNKNOWN_NAME:
      return "E_UNKNOWN_NAME";
    case UV_DIAG_DUPLICATE_NAME:
      return "E_DUPLICATE_NAME";
    case UV_DIAG_TYPE_MISMATCH:
      return "E_TYPE_MISMATCH";
    case UV_DIAG_TYPE_INVALID:
      return "E_TYPE_INVALID";
    case UV_DIAG_PLACE_INVALID:
      return "E_PLACE_INVALID";
    case UV_DIAG_UNSUPPORTED:
      return "E_UNSUPPORTED";
    case UV_DIAG_E_INIT_READ:
      return "E_INIT_READ";
    case UV_DIAG_E_PARTIAL_MOVE:
      return "E_PARTIAL_MOVE";
    case UV_DIAG_E_STORE_INITIALIZED:
      return "E_STORE_INITIALIZED";
    case UV_DIAG_E_LOAN_CONFLICT:
      return "E_LOAN_CONFLICT";
    case UV_DIAG_E_LOAN_END_LIVE_REF:
      return "E_LOAN_END_LIVE_REF";
    case UV_DIAG_E_LOAN_AFTER_END:
      return "E_LOAN_AFTER_END";
    case UV_DIAG_E_LOAN_OUTLIVES_REGION:
      return "E_LOAN_OUTLIVES_REGION";
    case UV_DIAG_E_REGION_ESCAPE:
      return "E_REGION_ESCAPE";
    case UV_DIAG_E_REGION_CLOSE_LIVE:
      return "E_REGION_CLOSE_LIVE";
    case UV_DIAG_E_UNCONSUMED_VALUE:
      return "E_UNCONSUMED_VALUE";
    case UV_DIAG_E_LINEAR_DROP:
      return "E_LINEAR_DROP";
    case UV_DIAG_E_EFFECT_MISMATCH:
      return "E_EFFECT_MISMATCH";
    case UV_DIAG_E_REGION_RELATION:
      return "E_REGION_RELATION";
    case UV_DIAG_E_INDEX_UNPROVEN:
      return "E_INDEX_UNPROVEN";
    case UV_DIAG_E_UNSAFE_CONTEXT:
      return "E_UNSAFE_CONTEXT";
    case UV_DIAG_E_BOUNDS_PROOF_MISSING:
      return "E_BOUNDS_PROOF_MISSING";
    case UV_DIAG_E_ARITH_PROOF_MISSING:
      return "E_ARITH_PROOF_MISSING";
    case UV_DIAG_E_CONTROL_FLOW:
      return "E_CONTROL_FLOW";
    case UV_DIAG_E_FFI_ABI:
      return "E_FFI_ABI";
    case UV_DIAG_E_FFI_EFFECT:
      return "E_FFI_EFFECT";
    case UV_DIAG_E_EXTERN_UNSAFE:
      return "E_EXTERN_UNSAFE";
    case UV_DIAG_E_LIBRARY_CLOSE_LIVE:
      return "E_LIBRARY_CLOSE_LIVE";
  }
  return "UNKNOWN";
}
