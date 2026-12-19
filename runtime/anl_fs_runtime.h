#ifndef ANLANG_FS_RUNTIME_H
#define ANLANG_FS_RUNTIME_H
char *anl_fs_list_dir(const char *path, long plen, long *outlen);
char *anl_fs_realpath(const char *path, long plen, long *outlen);
long anl_fs_kind(const char *path, long plen);
long anl_fs_mtime(const char *path, long plen);
long anl_fs_mode(const char *path, long plen);
char *anl_fs_walk(const char *path, long plen, long max_depth, long max_entries, long *outlen);
long anl_fs_chmod(const char *path, long plen, long mode);
long anl_fs_symlink(const char *target, long tlen, const char *path, long plen);
void anl_fs_free(void *p);
#endif
