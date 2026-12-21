#ifndef ANLANG_EVAL_H
#define ANLANG_EVAL_H

#include "anlangc/arena.h"
#include "anlangc/check.h"
#include "anlangc/diag.h"
#include "anlangc/status.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct anl_eval_value anl_eval_value;

typedef struct anl_eval_arg {
  bool is_bool;
  bool boolean;
  uint64_t integer;
} anl_eval_arg;

/*
 * Execute a Core function in the reference interpreter.
 * Runtime values are allocated in runtime_arena. FFI calls are executed only
 * for integer/pointer signatures supported by the host bridge; others report
 * unsupported execution.
 */
void anl_eval_set_command_args(int count, const char *const *args);

anl_status anl_core_eval(const anl_checked_program *program,
                       const char *function_name, size_t function_name_len,
                       anl_arena *runtime_arena, anl_eval_value **out,
                       anl_diag_list *diags);

anl_status anl_core_eval_args(const anl_checked_program *program,
                            const char *function_name,
                            size_t function_name_len,
                            const anl_eval_arg *args, size_t arg_count,
                            anl_arena *runtime_arena, anl_eval_value **out,
                            anl_diag_list *diags);

/* Trap message from the most recent evaluation, or NULL when none occurred.
 * Trap messages use the stable "raw memory error: ..." or "anl trap: ..."
 * prefixes and never contain host addresses. */
const char *anl_eval_last_trap_message(void);

/* Process exit status matching the most recent trap (1 for legacy runtime
 * traps, ANL_TRAP_EXIT_CODE for proven proof-obligation traps). */
int anl_eval_last_trap_exit_code(void);

bool anl_eval_value_is_unit(const anl_eval_value *value);
bool anl_eval_value_as_bool(const anl_eval_value *value, bool *out);
bool anl_eval_value_as_i64(const anl_eval_value *value, int64_t *out);
bool anl_eval_value_as_u64(const anl_eval_value *value, uint64_t *out);
bool anl_eval_value_as_f64(const anl_eval_value *value, double *out);

#endif
