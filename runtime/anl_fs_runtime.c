#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <dirent.h>
#include <limits.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>
#include <stdlib.h>
#include <string.h>
#else
#include "anl_win32.h"
#include "anlangc/win_compat.h"
#endif

static char *fs_dup(const char *s, int64_t len) {
  if (!s || len < 0 || len > 4096) return NULL;
  char *p = (char *)malloc((size_t)len + 1u);
  if (!p) return NULL;
  if (len > 0) memcpy(p, s, (size_t)len);
  p[len] = '\0';
  return p;
}

static int cmp_names(const void *a, const void *b) {
  const char *sa = *(const char *const *)a;
  const char *sb = *(const char *const *)b;
  return strcmp(sa, sb);
}

#ifdef _WIN32
static char *fs_win_path(const char *p) {
  size_t n = strlen(p);
  char *out = (char *)malloc(n + 1u);
  if (!out) return NULL;
  for (size_t i = 0; i <= n; ++i) {
    out[i] = (p[i] == '/') ? '\\' : p[i];
  }
  return out;
}

typedef struct fs_win_info {
  DWORD attrs;
  unsigned long long size;
  long long mtime;
} fs_win_info;

static int fs_win_info_get(const char *path, fs_win_info *out) {
  char *wp = fs_win_path(path);
  if (!wp) {
    errno = ANL_ENOMEM;
    return 0;
  }
  WIN32_FILE_ATTRIBUTE_DATA data;
  if (!GetFileAttributesExA(wp, GetFileExInfoStandard, &data)) {
    errno = anl_win_map_winerror(GetLastError());
    free(wp);
    return 0;
  }
  free(wp);
  out->attrs = data.dwFileAttributes;
  out->size = ((unsigned long long)data.nFileSizeHigh << 32) |
              (unsigned long long)data.nFileSizeLow;
  unsigned long long ft =
      ((unsigned long long)data.ftLastWriteTime.dwHighDateTime << 32) |
      (unsigned long long)data.ftLastWriteTime.dwLowDateTime;
  out->mtime = (long long)((ft - 116444736000000000ULL) / 10000000ULL);
  return 1;
}

static int64_t fs_win_kind(DWORD attrs) {
  if ((attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0u) return 3;
  if ((attrs & FILE_ATTRIBUTE_DIRECTORY) != 0u) return 2;
  return 1;
}

static int64_t fs_win_mode(DWORD attrs) {
  int is_dir = (attrs & FILE_ATTRIBUTE_DIRECTORY) != 0u;
  int readonly = (attrs & FILE_ATTRIBUTE_READONLY) != 0u;
  if (is_dir) return readonly ? 0555 : 0755;
  return readonly ? 0444 : 0644;
}

static char *fs_win_list_dir(const char *path, int64_t *outlen) {
  char *wp = fs_win_path(path);
  if (!wp) return NULL;
  size_t wl = strlen(wp);
  char *pattern = (char *)malloc(wl + 3u);
  if (!pattern) { free(wp); return NULL; }
  memcpy(pattern, wp, wl);
  if (wl > 0 && pattern[wl - 1u] != '\\') pattern[wl++] = '\\';
  pattern[wl] = '*';
  pattern[wl + 1u] = '\0';
  free(wp);
  WIN32_FIND_DATAA fd;
  HANDLE h = FindFirstFileA(pattern, &fd);
  free(pattern);
  if (h == INVALID_HANDLE_VALUE) {
    errno = anl_win_map_winerror(GetLastError());
    return NULL;
  }
  char **names = NULL;
  size_t count = 0, cap = 0;
  do {
    if (strcmp(fd.cFileName, ".") == 0 || strcmp(fd.cFileName, "..") == 0) continue;
    if (count == cap) {
      size_t ncap = cap ? cap * 2u : 16u;
      char **nn = (char **)realloc(names, ncap * sizeof(char *));
      if (!nn) { FindClose(h); for (size_t i = 0; i < count; ++i) free(names[i]); free(names); return NULL; }
      names = nn; cap = ncap;
    }
    char *copy = fs_dup(fd.cFileName, (int64_t)strlen(fd.cFileName));
    if (!copy) { FindClose(h); for (size_t i = 0; i < count; ++i) free(names[i]); free(names); return NULL; }
    names[count++] = copy;
  } while (FindNextFileA(h, &fd));
  DWORD err = GetLastError();
  FindClose(h);
  if (err != ERROR_NO_MORE_FILES) {
    for (size_t i = 0; i < count; ++i) free(names[i]);
    free(names);
    errno = anl_win_map_winerror(err);
    return NULL;
  }
  if (count > 1) qsort(names, count, sizeof(char *), cmp_names);
  size_t total = 0;
  for (size_t i = 0; i < count; ++i) {
    size_t l = strlen(names[i]);
    if (total > 1048576u - l - 1u) {
      for (size_t j = 0; j < count; ++j) free(names[j]);
      free(names); return NULL;
    }
    total += l + (i + 1u < count ? 1u : 0u);
  }
  char *out = (char *)malloc(total + 1u);
  if (!out) { for (size_t i = 0; i < count; ++i) free(names[i]); free(names); return NULL; }
  size_t pos = 0;
  for (size_t i = 0; i < count; ++i) {
    size_t l = strlen(names[i]);
    memcpy(out + pos, names[i], l); pos += l;
    if (i + 1u < count) out[pos++] = '\n';
    free(names[i]);
  }
  free(names);
  out[pos] = '\0';
  (void)outlen;
  if (outlen) *outlen = (int64_t)pos;
  return out;
}

typedef struct fs_walk_ctx {
  char **paths;
  size_t count;
  size_t cap;
  int64_t max_entries;
  int64_t max_depth;
  int failed;
} fs_walk_ctx;

static void fs_walk_add(fs_walk_ctx *w, const char *rel) {
  if (w->failed) return;
  if ((int64_t)w->count >= w->max_entries) { w->failed = 1; return; }
  if (w->count == w->cap) {
    size_t ncap = w->cap ? w->cap * 2u : 16u;
    char **np = (char **)realloc(w->paths, ncap * sizeof(char *));
    if (!np) { w->failed = 1; return; }
    w->paths = np; w->cap = ncap;
  }
  size_t l = strlen(rel);
  char *copy = (char *)malloc(l + 1u);
  if (!copy) { w->failed = 1; return; }
  memcpy(copy, rel, l + 1u);
  w->paths[w->count++] = copy;
}

static void fs_walk_dir(fs_walk_ctx *w, const char *base_abs,
                        const char *rel_prefix, int64_t depth) {
  if (w->failed || depth > w->max_depth) return;
  char *wp = fs_win_path(base_abs);
  if (!wp) { w->failed = 1; return; }
  size_t wl = strlen(wp);
  char *pattern = (char *)malloc(wl + 3u);
  if (!pattern) { free(wp); w->failed = 1; return; }
  memcpy(pattern, wp, wl);
  if (wl > 0 && pattern[wl - 1u] != '\\') pattern[wl++] = '\\';
  pattern[wl] = '*';
  pattern[wl + 1u] = '\0';
  free(wp);
  WIN32_FIND_DATAA fd;
  HANDLE h = FindFirstFileA(pattern, &fd);
  free(pattern);
  if (h == INVALID_HANDLE_VALUE) { w->failed = 1; return; }
  do {
    if (strcmp(fd.cFileName, ".") == 0 || strcmp(fd.cFileName, "..") == 0) continue;
    char abs_path[2048], rel_path[2048];
    int an = snprintf(abs_path, sizeof(abs_path), "%s/%s",
                      strchr(base_abs, '\\') ? base_abs : base_abs,
                      fd.cFileName);
    int rn = snprintf(rel_path, sizeof(rel_path), "%s%s%s", rel_prefix,
                      rel_prefix[0] ? "/" : "", fd.cFileName);
    if (an < 0 || an >= (int)sizeof(abs_path) ||
        rn < 0 || rn >= (int)sizeof(rel_path)) {
      w->failed = 1;
      break;
    }
    fs_walk_add(w, rel_path);
    if ((fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) != 0u &&
        (fd.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) == 0u) {
      fs_walk_dir(w, abs_path, rel_path, depth + 1);
    }
    if (w->failed) break;
  } while (FindNextFileA(h, &fd));
  FindClose(h);
}
#endif

char *anl_fs_list_dir(const char *path, int64_t plen, int64_t *outlen) {
  if (outlen) *outlen = -1;
  if (!path || !outlen) return NULL;
  char *p = fs_dup(path, plen);
  if (!p) return NULL;
#ifdef _WIN32
  char *out = fs_win_list_dir(p, outlen);
  free(p);
  return out;
#else
  DIR *d = opendir(p);
  free(p);
  if (!d) return NULL;
  char **names = NULL;
  size_t count = 0, cap = 0;
  struct dirent *ent;
  while ((ent = readdir(d)) != NULL) {
    if (strcmp(ent->d_name, ".") == 0 || strcmp(ent->d_name, "..") == 0) continue;
    if (count == cap) {
      size_t ncap = cap ? cap * 2u : 16u;
      char **nn = (char **)realloc(names, ncap * sizeof(char *));
      if (!nn) { closedir(d); for (size_t i = 0; i < count; ++i) free(names[i]); free(names); return NULL; }
      names = nn; cap = ncap;
    }
    char *copy = fs_dup(ent->d_name, (int64_t)strlen(ent->d_name));
    if (!copy) { closedir(d); for (size_t i = 0; i < count; ++i) free(names[i]); free(names); return NULL; }
    names[count++] = copy;
  }
  closedir(d);
  if (count > 1) qsort(names, count, sizeof(char *), cmp_names);
  size_t total = 0;
  for (size_t i = 0; i < count; ++i) {
    size_t l = strlen(names[i]);
    if (total > 1048576u - l - 1u) {
      for (size_t j = 0; j < count; ++j) free(names[j]);
      free(names); return NULL;
    }
    total += l + (i + 1u < count ? 1u : 0u);
  }
  char *out = (char *)malloc(total + 1u);
  if (!out) { for (size_t i = 0; i < count; ++i) free(names[i]); free(names); return NULL; }
  size_t pos = 0;
  for (size_t i = 0; i < count; ++i) {
    size_t l = strlen(names[i]);
    memcpy(out + pos, names[i], l); pos += l;
    if (i + 1u < count) out[pos++] = '\n';
    free(names[i]);
  }
  free(names);
  out[pos] = '\0';
  *outlen = (int64_t)pos;
  return out;
#endif
}

char *anl_fs_realpath(const char *path, int64_t plen, int64_t *outlen) {
  if (outlen) *outlen = -1;
  if (!path || !outlen) return NULL;
  char *p = fs_dup(path, plen);
  if (!p) return NULL;
  char *rp = realpath(p, NULL);
  free(p);
  if (!rp) return NULL;
  *outlen = (int64_t)strlen(rp);
  return rp;
}

void anl_fs_free(void *p) { free(p); }

int64_t anl_fs_kind(const char *path, int64_t plen) {
  char *p = fs_dup(path, plen);
  if (!p) return 0;
#ifdef _WIN32
  fs_win_info info;
  int64_t kind = fs_win_info_get(p, &info) ? fs_win_kind(info.attrs) : 0;
  free(p);
  return kind;
#else
  struct stat st;
  int rc = lstat(p, &st);
  free(p);
  if (rc != 0) return 0;
  if (S_ISREG(st.st_mode)) return 1;
  if (S_ISDIR(st.st_mode)) return 2;
  if (S_ISLNK(st.st_mode)) return 3;
  return 4;
#endif
}

int64_t anl_fs_mtime(const char *path, int64_t plen) {
  char *p = fs_dup(path, plen);
  if (!p) return -1;
#ifdef _WIN32
  fs_win_info info;
  int64_t out = fs_win_info_get(p, &info) ? (int64_t)info.mtime : -1;
  free(p);
  return out;
#else
  struct stat st;
  int rc = stat(p, &st);
  free(p);
  if (rc != 0) return -1;
  return (int64_t)st.st_mtime;
#endif
}

int64_t anl_fs_mode(const char *path, int64_t plen) {
  char *p = fs_dup(path, plen);
  if (!p) return -1;
#ifdef _WIN32
  fs_win_info info;
  int64_t out = fs_win_info_get(p, &info) ? fs_win_mode(info.attrs) : -1;
  free(p);
  return out;
#else
  struct stat st;
  int rc = stat(p, &st);
  free(p);
  if (rc != 0) return -1;
  return (int64_t)(st.st_mode & 07777);
#endif
}

#ifndef _WIN32
typedef struct walk_ctx {
  char **paths;
  size_t count;
  size_t cap;
  int64_t max_entries;
  int64_t max_depth;
  int failed;
} walk_ctx;

static void walk_add(walk_ctx *w, const char *rel) {
  if (w->failed) return;
  if ((int64_t)w->count >= w->max_entries) { w->failed = 1; return; }
  if (w->count == w->cap) {
    size_t ncap = w->cap ? w->cap * 2u : 16u;
    char **np = (char **)realloc(w->paths, ncap * sizeof(char *));
    if (!np) { w->failed = 1; return; }
    w->paths = np; w->cap = ncap;
  }
  size_t l = strlen(rel);
  char *copy = (char *)malloc(l + 1u);
  if (!copy) { w->failed = 1; return; }
  memcpy(copy, rel, l + 1u);
  w->paths[w->count++] = copy;
}

static void walk_dir(walk_ctx *w, const char *base_abs, const char *rel_prefix, int64_t depth) {
  if (w->failed || depth > w->max_depth) return;
  DIR *d = opendir(base_abs);
  if (!d) { w->failed = 1; return; }
  struct dirent *ent;
  while ((ent = readdir(d)) != NULL) {
    if (strcmp(ent->d_name, ".") == 0 || strcmp(ent->d_name, "..") == 0) continue;
    char abs_path[2048], rel_path[2048];
    if (snprintf(abs_path, sizeof(abs_path), "%s/%s", base_abs, ent->d_name) >= (int)sizeof(abs_path) ||
        snprintf(rel_path, sizeof(rel_path), "%s%s%s", rel_prefix, rel_prefix[0] ? "/" : "", ent->d_name) >= (int)sizeof(rel_path)) {
      w->failed = 1; break;
    }
    struct stat st;
    if (lstat(abs_path, &st) != 0) { w->failed = 1; break; }
    walk_add(w, rel_path);
    if (S_ISDIR(st.st_mode)) walk_dir(w, abs_path, rel_path, depth + 1);
    if (w->failed) break;
  }
  closedir(d);
}
#endif

char *anl_fs_walk(const char *path, int64_t plen, int64_t max_depth, int64_t max_entries, int64_t *outlen) {
  if (outlen) *outlen = -1;
  if (!path || !outlen || max_entries <= 0 || max_entries > 100000 || max_depth < 0 || max_depth > 64) return NULL;
  char *root = fs_dup(path, plen);
  if (!root) return NULL;
#ifdef _WIN32
  fs_walk_ctx w;
  memset(&w, 0, sizeof(w));
  w.max_entries = max_entries; w.max_depth = max_depth;
  fs_walk_dir(&w, root, "", 0);
  free(root);
  if (w.failed) {
    for (size_t i = 0; i < w.count; ++i) free(w.paths[i]);
    free(w.paths);
    return NULL;
  }
  if (w.count > 1) qsort(w.paths, w.count, sizeof(char *), cmp_names);
  size_t total = 0;
  for (size_t i = 0; i < w.count; ++i) {
    size_t l = strlen(w.paths[i]);
    if (total > 1048576u - l - 1u) {
      for (size_t j = 0; j < w.count; ++j) free(w.paths[j]);
      free(w.paths); return NULL;
    }
    total += l + (i + 1u < w.count ? 1u : 0u);
  }
  char *out = (char *)malloc(total + 1u);
  if (!out) { for (size_t i = 0; i < w.count; ++i) free(w.paths[i]); free(w.paths); return NULL; }
  size_t pos = 0;
  for (size_t i = 0; i < w.count; ++i) {
    size_t l = strlen(w.paths[i]);
    memcpy(out + pos, w.paths[i], l); pos += l;
    if (i + 1u < w.count) out[pos++] = '\n';
    free(w.paths[i]);
  }
  free(w.paths);
  out[pos] = '\0';
  *outlen = (int64_t)pos;
  return out;
#else
  walk_ctx w;
  memset(&w, 0, sizeof(w));
  w.max_entries = max_entries; w.max_depth = max_depth;
  walk_dir(&w, root, "", 0);
  free(root);
  if (w.failed) {
    for (size_t i = 0; i < w.count; ++i) free(w.paths[i]);
    free(w.paths);
    return NULL;
  }
  if (w.count > 1) qsort(w.paths, w.count, sizeof(char *), cmp_names);
  size_t total = 0;
  for (size_t i = 0; i < w.count; ++i) {
    size_t l = strlen(w.paths[i]);
    if (total > 1048576u - l - 1u) {
      for (size_t j = 0; j < w.count; ++j) free(w.paths[j]);
      free(w.paths); return NULL;
    }
    total += l + (i + 1u < w.count ? 1u : 0u);
  }
  char *out = (char *)malloc(total + 1u);
  if (!out) { for (size_t i = 0; i < w.count; ++i) free(w.paths[i]); free(w.paths); return NULL; }
  size_t pos = 0;
  for (size_t i = 0; i < w.count; ++i) {
    size_t l = strlen(w.paths[i]);
    memcpy(out + pos, w.paths[i], l); pos += l;
    if (i + 1u < w.count) out[pos++] = '\n';
    free(w.paths[i]);
  }
  free(w.paths);
  out[pos] = '\0';
  *outlen = (int64_t)pos;
  return out;
#endif
}

int64_t anl_fs_chmod(const char *path, int64_t plen, int64_t mode) {
  char *p = fs_dup(path, plen);
  if (!p) return 0;
#ifdef _WIN32
  char *wp = fs_win_path(p);
  free(p);
  if (!wp) return 0;
  DWORD attrs = GetFileAttributesA(wp);
  if (attrs == INVALID_FILE_ATTRIBUTES) {
    errno = anl_win_map_winerror(GetLastError());
    free(wp);
    return 0;
  }
  if ((mode & 0222) != 0) attrs &= ~(DWORD)FILE_ATTRIBUTE_READONLY;
  else attrs |= (DWORD)FILE_ATTRIBUTE_READONLY;
  BOOL ok = SetFileAttributesA(wp, attrs);
  if (!ok) errno = anl_win_map_winerror(GetLastError());
  free(wp);
  return ok ? 1 : 0;
#else
  int rc = chmod(p, (mode_t)(mode & 07777));
  free(p);
  return rc == 0 ? 1 : 0;
#endif
}

int64_t anl_fs_symlink(const char *target, int64_t tlen, const char *path, int64_t plen) {
  char *t = fs_dup(target, tlen);
  char *p = fs_dup(path, plen);
  if (!t || !p) { free(t); free(p); return 0; }
#ifdef _WIN32
  char *wt = fs_win_path(t);
  char *wp = fs_win_path(p);
  free(t); free(p);
  if (!wt || !wp) { free(wt); free(wp); return 0; }
  DWORD flags = 0;
  DWORD tattr = GetFileAttributesA(wt);
  if (tattr != INVALID_FILE_ATTRIBUTES &&
      (tattr & FILE_ATTRIBUTE_DIRECTORY) != 0u) {
    flags = SYMBOLIC_LINK_FLAG_DIRECTORY;
  }
  BOOL ok = CreateSymbolicLinkA(wp, wt, flags);
  DWORD err = ok ? 0 : GetLastError();
  free(wt); free(wp);
  if (!ok) {
    if (err == ERROR_PRIVILEGE_NOT_HELD) errno = ANL_EACCES;
    else errno = anl_win_map_winerror(err);
    return 0;
  }
  return 1;
#else
  int rc = symlink(t, p);
  free(t); free(p);
  return rc == 0 ? 1 : 0;
#endif
}
