#ifndef ANLANG_FS_RUNTIME_H
#define ANLANG_FS_RUNTIME_H
#include <stdint.h>
char *anl_fs_list_dir(const char *path, int64_t plen, int64_t *outlen);
char *anl_fs_realpath(const char *path, int64_t plen, int64_t *outlen);
int64_t anl_fs_kind(const char *path, int64_t plen);
int64_t anl_fs_mtime(const char *path, int64_t plen);
int64_t anl_fs_mode(const char *path, int64_t plen);
char *anl_fs_walk(const char *path, int64_t plen, int64_t max_depth, int64_t max_entries, int64_t *outlen);
int64_t anl_fs_chmod(const char *path, int64_t plen, int64_t mode);
int64_t anl_fs_symlink(const char *target, int64_t tlen, const char *path, int64_t plen);
void anl_fs_free(void *p);
#endif
