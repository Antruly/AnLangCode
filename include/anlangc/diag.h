#ifndef ANLANG_DIAG_H
#define ANLANG_DIAG_H

#include <stdbool.h>
#include <stddef.h>

typedef enum anl_diag_code {
  ANL_DIAG_NONE = 0,
  ANL_DIAG_INTERNAL,
  ANL_DIAG_INVALID_ARGUMENT,
  ANL_DIAG_OUT_OF_MEMORY,
  ANL_DIAG_IO,
  ANL_DIAG_NOT_IMPLEMENTED,
  ANL_DIAG_FORMAT,
  ANL_DIAG_UNKNOWN_NAME,
  ANL_DIAG_DUPLICATE_NAME,
  ANL_DIAG_TYPE_MISMATCH,
  ANL_DIAG_TYPE_INVALID,
  ANL_DIAG_PLACE_INVALID,
  ANL_DIAG_UNSUPPORTED,
  ANL_DIAG_E_INIT_READ,
  ANL_DIAG_E_PARTIAL_MOVE,
  ANL_DIAG_E_STORE_INITIALIZED,
  ANL_DIAG_E_LOAN_CONFLICT,
  ANL_DIAG_E_LOAN_END_LIVE_REF,
  ANL_DIAG_E_LOAN_AFTER_END,
  ANL_DIAG_E_LOAN_OUTLIVES_REGION,
  ANL_DIAG_E_REGION_ESCAPE,
  ANL_DIAG_E_REGION_CLOSE_LIVE,
  ANL_DIAG_E_UNCONSUMED_VALUE,
  ANL_DIAG_E_LINEAR_DROP,
  ANL_DIAG_E_EFFECT_MISMATCH,
  ANL_DIAG_E_REGION_RELATION,
  ANL_DIAG_E_INDEX_UNPROVEN,
  ANL_DIAG_E_UNSAFE_CONTEXT,
  ANL_DIAG_E_BOUNDS_PROOF_MISSING,
  ANL_DIAG_E_ARITH_PROOF_MISSING,
  ANL_DIAG_E_CONTROL_FLOW,
  ANL_DIAG_E_FFI_ABI,
  ANL_DIAG_E_FFI_EFFECT,
  ANL_DIAG_E_EXTERN_UNSAFE,
  ANL_DIAG_E_LIBRARY_CLOSE_LIVE,
  ANL_DIAG_E_TRAIT_BOUND,
  ANL_DIAG_E_ORPHAN_IMPL,
  ANL_DIAG_E_IMPL_CONFLICT,
  ANL_DIAG_E_TRAIT_METHOD,
  ANL_DIAG_E_TRAIT_OBJECT
} anl_diag_code;

typedef struct anl_span {
  size_t start;
  size_t end;
} anl_span;

typedef struct anl_diag {
  anl_diag_code code;
  const char *rule;
  size_t node;
  anl_span span;
  const char *message;
} anl_diag;

typedef struct anl_diag_list {
  anl_diag *items;
  size_t len;
  size_t cap;
} anl_diag_list;

void anl_diag_list_init(anl_diag_list *list);
void anl_diag_list_free(anl_diag_list *list);
bool anl_diag_list_push(anl_diag_list *list, anl_diag diag);

const char *anl_diag_code_name(anl_diag_code code);

#endif
