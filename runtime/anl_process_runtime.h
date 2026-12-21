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
int64_t anl_process_spawn_child(const char *argv_blob, int64_t argv_len,
                                const char *workdir, int64_t workdir_len,
                                const char *env_blob, int64_t env_len,
                                int64_t env_mode);
int64_t anl_process_child_info(int64_t handle, int64_t which);
int64_t anl_process_child_wait(int64_t handle, int64_t timeout_ms);
int anl_process_child_close_io(int64_t handle, int64_t which);
int anl_process_child_free(int64_t handle);
int64_t anl_process_kill_pid(int64_t pid, int64_t sig);
int64_t anl_process_signal_set(int64_t sig, int64_t action);
int64_t anl_process_child_write(int64_t handle, const char *data, int64_t len,
                                int64_t timeout_ms);
void anl_process_free_buf(void *p);
#endif
