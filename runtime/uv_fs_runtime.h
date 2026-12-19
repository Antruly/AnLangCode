#ifndef ANLANG_FS_RUNTIME_H
#define ANLANG_FS_RUNTIME_H
char *uv_fs_list_dir(const char *path, long plen, long *outlen);
char *uv_fs_realpath(const char *path, long plen, long *outlen);
long uv_fs_kind(const char *path, long plen);
long uv_fs_mtime(const char *path, long plen);
long uv_fs_mode(const char *path, long plen);
char *uv_fs_walk(const char *path, long plen, long max_depth, long max_entries, long *outlen);
void uv_fs_free(void *p);
#endif
