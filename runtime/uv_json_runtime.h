#ifndef ANLANG_JSON_RUNTIME_H
#define ANLANG_JSON_RUNTIME_H
long uv_json_is_valid(const char *data, long len);
void *uv_json_parse(const char *data, long len);
void uv_json_free(void *handle);
long uv_json_type(void *handle);
long uv_json_path_type(void *handle, const char *path, long plen);
long uv_json_path_u64(void *handle, const char *path, long plen, long fallback);
long uv_json_path_i64(void *handle, const char *path, long plen, long fallback);
double uv_json_path_f64(void *handle, const char *path, long plen, double fallback);
long uv_json_path_bool(void *handle, const char *path, long plen, long fallback);
long uv_json_path_len(void *handle, const char *path, long plen);
const char *uv_json_path_cstr(void *handle, const char *path, long plen, long *outlen);
#endif
