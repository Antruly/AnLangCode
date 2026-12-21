#ifndef ANLANG_PROCESS_RUNTIME_H
#define ANLANG_PROCESS_RUNTIME_H
#include <stdint.h>
int64_t anl_env_count(void);
char *anl_env_entry_at(int64_t index, int64_t *out_len);
int64_t anl_process_chdir(const char *path, int64_t len);
int64_t anl_process_capture(const char *argv_blob, int64_t argv_len,
                         const char *input, int64_t input_len,
                         uint64_t max_output, uint64_t timeout_ms);
int64_t anl_process_result_error(int64_t handle);
int64_t anl_process_result_exit_code(int64_t handle);
int64_t anl_process_result_signal(int64_t handle);
char *anl_process_result_string(int64_t handle, int64_t which, int64_t *out_len);
int anl_process_result_free(int64_t handle);
void anl_process_free_buf(void *p);
#endif
