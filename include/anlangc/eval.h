#ifndef ANLANG_EVAL_H
#define ANLANG_EVAL_H

#include "anlangc/arena.h"
#include "anlangc/check.h"
#include "anlangc/diag.h"
#include "anlangc/status.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct uv_eval_value uv_eval_value;

typedef struct uv_eval_arg {
  bool is_bool;
  bool boolean;
  uint64_t integer;
} uv_eval_arg;

/*
 * Execute a Core function in the reference interpreter.
 * Runtime values are allocated in runtime_arena. FFI calls are executed only
 * for integer/pointer signatures supported by the host bridge; others report
 * unsupported execution.
 */
void uv_eval_set_command_args(int count, const char *const *args);

uv_status uv_core_eval(const uv_checked_program *program,
                       const char *function_name, size_t function_name_len,
                       uv_arena *runtime_arena, uv_eval_value **out,
                       uv_diag_list *diags);

uv_status uv_core_eval_args(const uv_checked_program *program,
                            const char *function_name,
                            size_t function_name_len,
                            const uv_eval_arg *args, size_t arg_count,
                            uv_arena *runtime_arena, uv_eval_value **out,
                            uv_diag_list *diags);

bool uv_eval_value_is_unit(const uv_eval_value *value);
bool uv_eval_value_as_bool(const uv_eval_value *value, bool *out);
bool uv_eval_value_as_i64(const uv_eval_value *value, int64_t *out);
bool uv_eval_value_as_u64(const uv_eval_value *value, uint64_t *out);

#endif
