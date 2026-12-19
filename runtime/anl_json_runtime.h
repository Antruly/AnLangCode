#ifndef ANLANG_JSON_RUNTIME_H
#define ANLANG_JSON_RUNTIME_H
long anl_json_is_valid(const char *data, long len);
void *anl_json_parse(const char *data, long len);
void anl_json_free(void *handle);
long anl_json_type(void *handle);
long anl_json_path_type(void *handle, const char *path, long plen);
long anl_json_path_u64(void *handle, const char *path, long plen, long fallback);
long anl_json_path_i64(void *handle, const char *path, long plen, long fallback);
double anl_json_path_f64(void *handle, const char *path, long plen, double fallback);
long anl_json_path_bool(void *handle, const char *path, long plen, long fallback);
long anl_json_path_len(void *handle, const char *path, long plen);
const char *anl_json_path_cstr(void *handle, const char *path, long plen, long *outlen);
#endif
