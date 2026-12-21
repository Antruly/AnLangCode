#ifndef ANLANG_PROCESS_RUNTIME_H
#define ANLANG_PROCESS_RUNTIME_H
long anl_env_count(void);
char *anl_env_entry_at(long index, long *out_len);
long anl_process_chdir(const char *path, long len);
long anl_process_capture(const char *argv_blob, long argv_len,
                         const char *input, long input_len,
                         unsigned long max_output, unsigned long timeout_ms);
long anl_process_result_error(long handle);
long anl_process_result_exit_code(long handle);
long anl_process_result_signal(long handle);
char *anl_process_result_string(long handle, long which, long *out_len);
int anl_process_result_free(long handle);
void anl_process_free_buf(void *p);
#endif
