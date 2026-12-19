#define _POSIX_C_SOURCE 200809L
#include <dirent.h>
#include <limits.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>
#include <stdlib.h>
#include <string.h>

static char *fs_dup(const char *s, long len) {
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

char *anl_fs_list_dir(const char *path, long plen, long *outlen) {
  if (outlen) *outlen = -1;
  if (!path || !outlen) return NULL;
  char *p = fs_dup(path, plen);
  if (!p) return NULL;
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
    char *copy = fs_dup(ent->d_name, (long)strlen(ent->d_name));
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
  *outlen = (long)pos;
  return out;
}

char *anl_fs_realpath(const char *path, long plen, long *outlen) {
  if (outlen) *outlen = -1;
  if (!path || !outlen) return NULL;
  char *p = fs_dup(path, plen);
  if (!p) return NULL;
  char *rp = realpath(p, NULL);
  free(p);
  if (!rp) return NULL;
  *outlen = (long)strlen(rp);
  return rp;
}

void anl_fs_free(void *p) { free(p); }

long anl_fs_kind(const char *path, long plen) {
  char *p = fs_dup(path, plen);
  if (!p) return 0;
  struct stat st;
  int rc = lstat(p, &st);
  free(p);
  if (rc != 0) return 0;
  if (S_ISREG(st.st_mode)) return 1;
  if (S_ISDIR(st.st_mode)) return 2;
  if (S_ISLNK(st.st_mode)) return 3;
  return 4;
}

long anl_fs_mtime(const char *path, long plen) {
  char *p = fs_dup(path, plen);
  if (!p) return -1;
  struct stat st;
  int rc = stat(p, &st);
  free(p);
  if (rc != 0) return -1;
  return (long)st.st_mtime;
}

long anl_fs_mode(const char *path, long plen) {
  char *p = fs_dup(path, plen);
  if (!p) return -1;
  struct stat st;
  int rc = stat(p, &st);
  free(p);
  if (rc != 0) return -1;
  return (long)(st.st_mode & 07777);
}

typedef struct walk_ctx {
  char **paths;
  size_t count;
  size_t cap;
  long max_entries;
  long max_depth;
  int failed;
} walk_ctx;

static void walk_add(walk_ctx *w, const char *rel) {
  if (w->failed) return;
  if ((long)w->count >= w->max_entries) { w->failed = 1; return; }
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

static void walk_dir(walk_ctx *w, const char *base_abs, const char *rel_prefix, long depth) {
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

char *anl_fs_walk(const char *path, long plen, long max_depth, long max_entries, long *outlen) {
  if (outlen) *outlen = -1;
  if (!path || !outlen || max_entries <= 0 || max_entries > 100000 || max_depth < 0 || max_depth > 64) return NULL;
  char *root = fs_dup(path, plen);
  if (!root) return NULL;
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
  *outlen = (long)pos;
  return out;
}

long anl_fs_chmod(const char *path, long plen, long mode) {
  char *p = fs_dup(path, plen);
  if (!p) return 0;
  int rc = chmod(p, (mode_t)(mode & 07777));
  free(p);
  return rc == 0 ? 1 : 0;
}

long anl_fs_symlink(const char *target, long tlen, const char *path, long plen) {
  char *t = fs_dup(target, tlen);
  char *p = fs_dup(path, plen);
  if (!t || !p) { free(t); free(p); return 0; }
  int rc = symlink(t, p);
  free(t); free(p);
  return rc == 0 ? 1 : 0;
}
