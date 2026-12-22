#include "anlangc/diag.h"
#include "anlangc/checked.h"

#include <stdlib.h>

#define ANL_DIAG_INITIAL_CAPACITY ((size_t)8)

void anl_diag_list_init(anl_diag_list *list) {
  if (list == NULL) {
    return;
  }
  list->items = NULL;
  list->len = 0;
  list->cap = 0;
}

void anl_diag_list_free(anl_diag_list *list) {
  if (list == NULL) {
    return;
  }
  free(list->items);
  list->items = NULL;
  list->len = 0;
  list->cap = 0;
}

bool anl_diag_list_push(anl_diag_list *list, anl_diag diag) {
  if (list == NULL) {
    return false;
  }
  if (list->len == list->cap) {
    size_t new_cap = list->cap == 0 ? ANL_DIAG_INITIAL_CAPACITY : 0;
    if (list->cap != 0 && !anl_size_mul(list->cap, 2, &new_cap)) {
      return false;
    }
    size_t bytes = 0;
    if (!anl_size_mul(new_cap, sizeof(anl_diag), &bytes)) {
      return false;
    }
    anl_diag *items = (anl_diag *)realloc(list->items, bytes);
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

const char *anl_diag_code_name(anl_diag_code code) {
  switch (code) {
    case ANL_DIAG_NONE:
      return "NONE";
    case ANL_DIAG_INTERNAL:
      return "INTERNAL";
    case ANL_DIAG_INVALID_ARGUMENT:
      return "INVALID_ARGUMENT";
    case ANL_DIAG_OUT_OF_MEMORY:
      return "OUT_OF_MEMORY";
    case ANL_DIAG_IO:
      return "IO";
    case ANL_DIAG_NOT_IMPLEMENTED:
      return "NOT_IMPLEMENTED";
    case ANL_DIAG_FORMAT:
      return "FORMAT";
    case ANL_DIAG_UNKNOWN_NAME:
      return "E_UNKNOWN_NAME";
    case ANL_DIAG_DUPLICATE_NAME:
      return "E_DUPLICATE_NAME";
    case ANL_DIAG_TYPE_MISMATCH:
      return "E_TYPE_MISMATCH";
    case ANL_DIAG_TYPE_INVALID:
      return "E_TYPE_INVALID";
    case ANL_DIAG_PLACE_INVALID:
      return "E_PLACE_INVALID";
    case ANL_DIAG_UNSUPPORTED:
      return "E_UNSUPPORTED";
    case ANL_DIAG_E_INIT_READ:
      return "E_INIT_READ";
    case ANL_DIAG_E_PARTIAL_MOVE:
      return "E_PARTIAL_MOVE";
    case ANL_DIAG_E_STORE_INITIALIZED:
      return "E_STORE_INITIALIZED";
    case ANL_DIAG_E_LOAN_CONFLICT:
      return "E_LOAN_CONFLICT";
    case ANL_DIAG_E_LOAN_END_LIVE_REF:
      return "E_LOAN_END_LIVE_REF";
    case ANL_DIAG_E_LOAN_AFTER_END:
      return "E_LOAN_AFTER_END";
    case ANL_DIAG_E_LOAN_OUTLIVES_REGION:
      return "E_LOAN_OUTLIVES_REGION";
    case ANL_DIAG_E_REGION_ESCAPE:
      return "E_REGION_ESCAPE";
    case ANL_DIAG_E_REGION_CLOSE_LIVE:
      return "E_REGION_CLOSE_LIVE";
    case ANL_DIAG_E_UNCONSUMED_VALUE:
      return "E_UNCONSUMED_VALUE";
    case ANL_DIAG_E_LINEAR_DROP:
      return "E_LINEAR_DROP";
    case ANL_DIAG_E_EFFECT_MISMATCH:
      return "E_EFFECT_MISMATCH";
    case ANL_DIAG_E_REGION_RELATION:
      return "E_REGION_RELATION";
    case ANL_DIAG_E_INDEX_UNPROVEN:
      return "E_INDEX_UNPROVEN";
    case ANL_DIAG_E_UNSAFE_CONTEXT:
      return "E_UNSAFE_CONTEXT";
    case ANL_DIAG_E_BOUNDS_PROOF_MISSING:
      return "E_BOUNDS_PROOF_MISSING";
    case ANL_DIAG_E_ARITH_PROOF_MISSING:
      return "E_ARITH_PROOF_MISSING";
    case ANL_DIAG_E_CONTROL_FLOW:
      return "E_CONTROL_FLOW";
    case ANL_DIAG_E_FFI_ABI:
      return "E_FFI_ABI";
    case ANL_DIAG_E_FFI_EFFECT:
      return "E_FFI_EFFECT";
    case ANL_DIAG_E_EXTERN_UNSAFE:
      return "E_EXTERN_UNSAFE";
    case ANL_DIAG_E_LIBRARY_CLOSE_LIVE:
      return "E_LIBRARY_CLOSE_LIVE";
    case ANL_DIAG_E_TRAIT_BOUND:
      return "E_TRAIT_BOUND";
    case ANL_DIAG_E_ORPHAN_IMPL:
      return "E_ORPHAN_IMPL";
    case ANL_DIAG_E_IMPL_CONFLICT:
      return "E_IMPL_CONFLICT";
    case ANL_DIAG_E_TRAIT_METHOD:
      return "E_TRAIT_METHOD";
    case ANL_DIAG_E_TRAIT_OBJECT:
      return "E_TRAIT_OBJECT";
  }
  return "UNKNOWN";
}
