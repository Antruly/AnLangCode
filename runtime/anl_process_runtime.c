#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include "anl_process_runtime.h"
#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifndef _WIN32
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char **environ;
#else
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#endif

static char **anl_env_list(void) {
#ifdef _WIN32
  return _environ;
#else
  if (environ == NULL) return NULL;
  return environ;
#endif
}

#define ANL_PROC_MAX_SLOTS 128
#define ANL_PROC_SLOT_BITS 8
#define ANL_PROC_MAX_ARGS 4096
#define ANL_PROC_MAX_OUTPUT (256ul * 1024ul * 1024ul)

typedef struct anl_proc_slot {
  int alive;
  uint32_t gen;
  int64_t error;
  int64_t exit_code;
  int64_t signal;
  char *out;
  size_t out_len;
  char *err;
  size_t err_len;
} anl_proc_slot;

static anl_proc_slot anl_proc_slots[ANL_PROC_MAX_SLOTS];
static pthread_mutex_t g_proc_lock = PTHREAD_MUTEX_INITIALIZER;

static int64_t anl_proc_encode(size_t idx, uint32_t gen) {
  return (int64_t)(((uint64_t)gen << ANL_PROC_SLOT_BITS) | (uint64_t)(idx + 1u));
}

static anl_proc_slot *anl_proc_lookup_locked(int64_t handle) {
  if (handle <= 0) return NULL;
  uint64_t raw = (uint64_t)handle;
  uint64_t low = raw & ((1u << ANL_PROC_SLOT_BITS) - 1u);
  if (low == 0u || low > ANL_PROC_MAX_SLOTS) return NULL;
  size_t idx = (size_t)(low - 1u);
  uint64_t gen = raw >> ANL_PROC_SLOT_BITS;
  anl_proc_slot *slot = &anl_proc_slots[idx];
  if (!slot->alive || (uint64_t)slot->gen != gen) return NULL;
  return slot;
}

static anl_proc_slot *anl_proc_lookup(int64_t handle) {
  pthread_mutex_lock(&g_proc_lock);
  anl_proc_slot *slot = anl_proc_lookup_locked(handle);
  pthread_mutex_unlock(&g_proc_lock);
  return slot;
}

static int64_t anl_proc_alloc_slot(void) {
  pthread_mutex_lock(&g_proc_lock);
  for (size_t i = 0; i < ANL_PROC_MAX_SLOTS; ++i) {
    anl_proc_slot *slot = &anl_proc_slots[i];
    if (slot->alive) continue;
    uint32_t gen = slot->gen + 1u;
    if (gen == 0u) gen = 1u;
    memset(slot, 0, sizeof(*slot));
    slot->gen = gen;
    slot->alive = 1;
    slot->error = 0;
    slot->exit_code = -1;
    slot->signal = 0;
    int64_t handle = anl_proc_encode(i, gen);
    pthread_mutex_unlock(&g_proc_lock);
    return handle;
  }
  pthread_mutex_unlock(&g_proc_lock);
  return 0;
}

typedef struct anl_proc_child_slot {
  int alive;
  uint32_t gen;
  int64_t pid;
  int64_t fd_in;
  int64_t fd_out;
  int64_t fd_err;
  int reaped;
  int64_t wait_code;
  int64_t exit_code;
  int64_t signal;
} anl_proc_child_slot;

static anl_proc_child_slot anl_proc_child_slots[ANL_PROC_MAX_SLOTS];

static int64_t anl_proc_child_alloc(void) {
  pthread_mutex_lock(&g_proc_lock);
  for (size_t i = 0; i < ANL_PROC_MAX_SLOTS; ++i) {
    anl_proc_child_slot *slot = &anl_proc_child_slots[i];
    if (slot->alive) continue;
    uint32_t gen = slot->gen + 1u;
    if (gen == 0u) gen = 1u;
    memset(slot, 0, sizeof(*slot));
    slot->gen = gen;
    slot->alive = 1;
    slot->pid = -1;
    slot->fd_in = -1;
    slot->fd_out = -1;
    slot->fd_err = -1;
    slot->exit_code = -1;
    slot->signal = 0;
    int64_t handle = anl_proc_encode(i, gen);
    pthread_mutex_unlock(&g_proc_lock);
    return handle;
  }
  pthread_mutex_unlock(&g_proc_lock);
  return 0;
}

static anl_proc_child_slot *anl_proc_child_lookup_locked(int64_t handle) {
  if (handle <= 0) return NULL;
  uint64_t raw = (uint64_t)handle;
  uint64_t low = raw & ((1u << ANL_PROC_SLOT_BITS) - 1u);
  if (low == 0u || low > ANL_PROC_MAX_SLOTS) return NULL;
  size_t idx = (size_t)(low - 1u);
  uint64_t gen = raw >> ANL_PROC_SLOT_BITS;
  anl_proc_child_slot *slot = &anl_proc_child_slots[idx];
  if (!slot->alive || (uint64_t)slot->gen != gen) return NULL;
  return slot;
}

static anl_proc_child_slot *anl_proc_child_lookup(int64_t handle) {
  pthread_mutex_lock(&g_proc_lock);
  anl_proc_child_slot *slot = anl_proc_child_lookup_locked(handle);
  pthread_mutex_unlock(&g_proc_lock);
  return slot;
}

static char *anl_proc_copy_bytes(const char *data, size_t len) {
  char *out = (char *)malloc(len > 0u ? len : 1u);
  if (out == NULL) return NULL;
  if (len > 0u && data != NULL) memcpy(out, data, len);
  return out;
}

int64_t anl_env_count(void) {
  char **env = anl_env_list();
  if (env == NULL) return 0;
  int64_t count = 0;
  for (char **p = env; *p != NULL; ++p) {
    if (**p != '\0') count += 1;
  }
  return count;
}

char *anl_env_entry_at(int64_t index, int64_t *out_len) {
  if (out_len != NULL) *out_len = 0;
  char **env = anl_env_list();
  if (index < 0 || env == NULL) return NULL;
  int64_t i = 0;
  for (char **p = env; *p != NULL; ++p) {
    if (**p == '\0') continue;
    if (i == index) {
      size_t len = strlen(*p);
      char *copy = anl_proc_copy_bytes(*p, len);
      if (copy != NULL && out_len != NULL) *out_len = (int64_t)len;
      return copy;
    }
    i += 1;
  }
  return NULL;
}

void anl_process_free_buf(void *p) {
  free(p);
}

int64_t anl_process_chdir(const char *path, int64_t len) {
#ifndef _WIN32
  if (path == NULL || len < 0) {
    errno = EINVAL;
    return 0;
  }
  if (memchr(path, '\0', (size_t)len) != NULL) {
    errno = EINVAL;
    return 0;
  }
  char *copy = anl_proc_copy_bytes(path, (size_t)len);
  if (copy == NULL) {
    errno = ENOMEM;
    return 0;
  }
  char *terminated = (char *)realloc(copy, (size_t)len + 1u);
  if (terminated == NULL) {
    free(copy);
    errno = ENOMEM;
    return 0;
  }
  terminated[len] = '\0';
  int rc = chdir(terminated);
  free(terminated);
  if (rc != 0) return 0;
  return 1;
#else
  if (path == NULL || len < 0) {
    errno = EINVAL;
    return 0;
  }
  if (len > 0 && memchr(path, '\0', (size_t)len) != NULL) {
    errno = EINVAL;
    return 0;
  }
  char *copy = anl_proc_copy_bytes(path, (size_t)len);
  if (copy == NULL) {
    errno = ENOMEM;
    return 0;
  }
  char *terminated = (char *)realloc(copy, (size_t)len + 1u);
  if (terminated == NULL) {
    free(copy);
    errno = ENOMEM;
    return 0;
  }
  terminated[len] = '\0';
  for (int64_t i = 0; i < len; ++i) {
    if (terminated[i] == '/') terminated[i] = '\\';
  }
  BOOL ok = SetCurrentDirectoryA(terminated);
  DWORD err = ok ? 0u : GetLastError();
  free(terminated);
  if (!ok) {
    if (err == ERROR_FILE_NOT_FOUND || err == ERROR_PATH_NOT_FOUND ||
        err == ERROR_INVALID_DRIVE) {
      errno = ENOENT;
    } else if (err == ERROR_ACCESS_DENIED) {
      errno = EACCES;
    } else if (err == ERROR_INVALID_NAME) {
      errno = EINVAL;
    } else {
      errno = EIO;
    }
    return 0;
  }
  return 1;
#endif
}

int64_t anl_process_result_error(int64_t handle) {
  pthread_mutex_lock(&g_proc_lock);
  anl_proc_slot *slot = anl_proc_lookup_locked(handle);
  int64_t value = slot != NULL ? slot->error : -1;
  pthread_mutex_unlock(&g_proc_lock);
  return value;
}

int64_t anl_process_result_exit_code(int64_t handle) {
  pthread_mutex_lock(&g_proc_lock);
  anl_proc_slot *slot = anl_proc_lookup_locked(handle);
  int64_t value = slot != NULL ? slot->exit_code : -1;
  pthread_mutex_unlock(&g_proc_lock);
  return value;
}

int64_t anl_process_result_signal(int64_t handle) {
  pthread_mutex_lock(&g_proc_lock);
  anl_proc_slot *slot = anl_proc_lookup_locked(handle);
  int64_t value = slot != NULL ? slot->signal : -1;
  pthread_mutex_unlock(&g_proc_lock);
  return value;
}

char *anl_process_result_string(int64_t handle, int64_t which, int64_t *out_len) {
  if (out_len != NULL) *out_len = 0;
  pthread_mutex_lock(&g_proc_lock);
  anl_proc_slot *slot = anl_proc_lookup_locked(handle);
  if (slot == NULL) {
    pthread_mutex_unlock(&g_proc_lock);
    return NULL;
  }
  const char *src = NULL;
  size_t len = 0;
  if (which == 0) {
    src = slot->out;
    len = slot->out_len;
  } else if (which == 1) {
    src = slot->err;
    len = slot->err_len;
  } else {
    pthread_mutex_unlock(&g_proc_lock);
    return NULL;
  }
  char *copy = anl_proc_copy_bytes(src, len);
  pthread_mutex_unlock(&g_proc_lock);
  if (copy != NULL && out_len != NULL) *out_len = (int64_t)len;
  return copy;
}

int anl_process_result_free(int64_t handle) {
  pthread_mutex_lock(&g_proc_lock);
  anl_proc_slot *slot = anl_proc_lookup_locked(handle);
  if (slot == NULL) {
    pthread_mutex_unlock(&g_proc_lock);
    return 0;
  }
  char *out = slot->out;
  char *err = slot->err;
  slot->out = NULL;
  slot->out_len = 0;
  slot->err = NULL;
  slot->err_len = 0;
  slot->alive = 0;
  pthread_mutex_unlock(&g_proc_lock);
  free(out);
  free(err);
  return 1;
}

#ifndef _WIN32

typedef struct anl_proc_buf {
  char *data;
  size_t len;
  size_t cap;
} anl_proc_buf;

static int anl_proc_set_nonblock(int fd) {
  int flags = fcntl(fd, F_GETFL, 0);
  if (flags < 0) return -1;
  return fcntl(fd, F_SETFL, flags | O_NONBLOCK);
}

static int anl_proc_close_fd(int *fd) {
  if (*fd >= 0) {
    close(*fd);
    *fd = -1;
  }
  return 0;
}

static int anl_proc_buf_append(anl_proc_buf *buf, const char *data, size_t len) {
  if (len == 0u) return 0;
  if (buf->len > SIZE_MAX - len) return -1;
  size_t need = buf->len + len;
  if (need > buf->cap) {
    size_t cap = buf->cap != 0u ? buf->cap : 4096u;
    while (cap < need) {
      if (cap > SIZE_MAX / 2u) {
        cap = need;
        break;
      }
      cap *= 2u;
    }
    char *next = (char *)realloc(buf->data, cap);
    if (next == NULL) return -1;
    buf->data = next;
    buf->cap = cap;
  }
  memcpy(buf->data + buf->len, data, len);
  buf->len = need;
  return 0;
}

static void anl_proc_close_all(int *a, int *b, int *c, int *d) {
  anl_proc_close_fd(a);
  anl_proc_close_fd(b);
  anl_proc_close_fd(c);
  anl_proc_close_fd(d);
}

static void anl_proc_reap(pid_t pid, int *status, int *exited, int *signaled) {
  *exited = 0;
  *signaled = 0;
  int st = 0;
  for (;;) {
    pid_t r = waitpid(pid, &st, 0);
    if (r == pid) break;
    if (r < 0 && errno == EINTR) continue;
    return;
  }
  if (status != NULL) *status = st;
  if (WIFEXITED(st)) {
    *exited = 1;
  } else if (WIFSIGNALED(st)) {
    *signaled = WTERMSIG(st);
  }
}

static void anl_proc_kill_and_reap(pid_t pid) {
  kill(pid, SIGKILL);
  int status = 0;
  for (;;) {
    pid_t r = waitpid(pid, &status, 0);
    if (r == pid) break;
    if (r < 0 && errno == EINTR) continue;
    break;
  }
}

static uint64_t anl_proc_elapsed_ms(const struct timespec *start) {
  struct timespec now;
  if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) return 0;
  uint64_t sec = (uint64_t)(now.tv_sec - start->tv_sec);
  int64_t nsec = (int64_t)now.tv_nsec - (int64_t)start->tv_nsec;
  if (nsec < 0) {
    if (sec == 0u) return 0;
    sec -= 1u;
    nsec += 1000000000ll;
  }
  return sec * 1000ull + (uint64_t)nsec / 1000000ull;
}

struct anl_proc_argv {
  char **items;
  char *storage;
};

static void anl_proc_argv_free(struct anl_proc_argv *argv) {
  free(argv->items);
  free(argv->storage);
  argv->items = NULL;
  argv->storage = NULL;
}

static int anl_proc_parse_argv(const char *blob, int64_t blob_len,
                               struct anl_proc_argv *out) {
  out->items = NULL;
  out->storage = NULL;
  if (blob == NULL || blob_len <= 0) return EINVAL;
  size_t len = (size_t)blob_len;
  size_t argc = 0;
  size_t total = 0;
  size_t pos = 0;
  while (pos < len) {
    if (argc >= ANL_PROC_MAX_ARGS) return E2BIG;
    size_t end = pos;
    while (end < len && blob[end] != '\0') end += 1u;
    size_t alen = end - pos;
    if (alen > (size_t)LONG_MAX - 1u || total > SIZE_MAX - alen - 1u) return ENOMEM;
    total += alen + 1u;
    argc += 1u;
    pos = (end < len) ? end + 1u : end;
  }
  if (argc == 0u) return EINVAL;
  char **items = (char **)calloc(argc + 1u, sizeof(char *));
  char *storage = (char *)malloc(total > 0u ? total : 1u);
  if (items == NULL || storage == NULL) {
    free(items);
    free(storage);
    return ENOMEM;
  }
  size_t out_pos = 0;
  size_t index = 0;
  pos = 0;
  while (pos < len) {
    size_t end = pos;
    while (end < len && blob[end] != '\0') end += 1u;
    size_t alen = end - pos;
    memcpy(storage + out_pos, blob + pos, alen);
    storage[out_pos + alen] = '\0';
    items[index] = storage + out_pos;
    out_pos += alen + 1u;
    index += 1u;
    pos = (end < len) ? end + 1u : end;
  }
  items[index] = NULL;
  out->items = items;
  out->storage = storage;
  return 0;
}


struct anl_proc_env {
  char **items;
  char *storage;
};

static void anl_proc_env_free(struct anl_proc_env *env) {
  free(env->items);
  free(env->storage);
  env->items = NULL;
  env->storage = NULL;
}

static int anl_proc_parse_env(const char *blob, int64_t blob_len,
                              struct anl_proc_env *out) {
  out->items = NULL;
  out->storage = NULL;
  if (blob_len < 0 || (blob == NULL && blob_len > 0)) return EINVAL;
  if (blob_len == 0 || blob == NULL) {
    char **items = (char **)calloc(1u, sizeof(char *));
    if (items == NULL) return ENOMEM;
    out->items = items;
    out->storage = NULL;
    return 0;
  }
  size_t len = (size_t)blob_len;
  size_t count = 0;
  size_t total = 0;
  size_t pos = 0;
  while (pos < len) {
    if (count >= ANL_PROC_MAX_ARGS) return E2BIG;
    size_t end = pos;
    while (end < len && blob[end] != '\0') end += 1u;
    size_t elen = end - pos;
    if (elen == 0u) return EINVAL;
    size_t eq = 0;
    while (eq < elen && blob[pos + eq] != '=') eq += 1u;
    if (eq == 0u || eq >= elen) return EINVAL;
    if (elen > (size_t)LONG_MAX - 1u || total > SIZE_MAX - elen - 1u)
      return ENOMEM;
    total += elen + 1u;
    count += 1u;
    pos = (end < len) ? end + 1u : end;
  }
  if (count == 0u) return EINVAL;
  char **items = (char **)calloc(count + 1u, sizeof(char *));
  char *storage = (char *)malloc(total > 0u ? total : 1u);
  if (items == NULL || storage == NULL) {
    free(items);
    free(storage);
    return ENOMEM;
  }
  size_t out_pos = 0;
  size_t index = 0;
  pos = 0;
  while (pos < len) {
    size_t end = pos;
    while (end < len && blob[end] != '\0') end += 1u;
    size_t elen = end - pos;
    memcpy(storage + out_pos, blob + pos, elen);
    storage[out_pos + elen] = '\0';
    items[index] = storage + out_pos;
    out_pos += elen + 1u;
    index += 1u;
    pos = (end < len) ? end + 1u : end;
  }
  items[index] = NULL;
  out->items = items;
  out->storage = storage;
  return 0;
}

static int anl_proc_pipe_cloexec(int fds[2]) {
  if (pipe(fds) != 0) return -1;
  if (fcntl(fds[0], F_SETFD, FD_CLOEXEC) < 0 ||
      fcntl(fds[1], F_SETFD, FD_CLOEXEC) < 0) {
    int e = errno;
    close(fds[0]);
    close(fds[1]);
    fds[0] = -1;
    fds[1] = -1;
    errno = e;
    return -1;
  }
  return 0;
}

static int anl_proc_exec_in_env(char *file, char **argv, char **envp) {
  if (file == NULL || file[0] == '\0') {
    errno = ENOENT;
    return ENOENT;
  }
  if (strchr(file, '/') != NULL) {
    execve(file, argv, envp);
    return errno;
  }
  const char *path = NULL;
  for (char **e = envp; e != NULL && *e != NULL; ++e) {
    if (strncmp(*e, "PATH=", 5u) == 0) {
      path = *e + 5;
      break;
    }
  }
  if (path == NULL) path = "/usr/local/bin:/usr/bin:/bin";
  size_t flen = strlen(file);
  int had_eacces = 0;
  const char *p = path;
  for (;;) {
    const char *colon = strchr(p, ':');
    size_t dlen = colon != NULL ? (size_t)(colon - p) : strlen(p);
    char buf[PATH_MAX];
    size_t need;
    if (dlen == 0u) {
      need = flen + 2u;
      if (need >= sizeof buf) return ENAMETOOLONG;
      buf[0] = '.';
      buf[1] = '/';
      memcpy(buf + 2u, file, flen + 1u);
    } else {
      need = dlen + 1u + flen + 1u;
      if (need > sizeof buf) {
        if (colon == NULL) break;
        p = colon + 1;
        continue;
      }
      memcpy(buf, p, dlen);
      buf[dlen] = '/';
      memcpy(buf + dlen + 1u, file, flen + 1u);
    }
    execve(buf, argv, envp);
    int e = errno;
    if (e == ENOENT || e == ENOTDIR) {
      /* search next component */
    } else if (e == EACCES) {
      had_eacces = 1;
    } else {
      return e;
    }
    if (colon == NULL) break;
    p = colon + 1;
  }
  if (had_eacces) {
    errno = EACCES;
    return EACCES;
  }
  errno = ENOENT;
  return ENOENT;
}

static void anl_proc_child_write_errno(int fd, int err) {
  if (fd < 0) return;
  ssize_t wr = write(fd, &err, sizeof err);
  (void)wr;
}

static int64_t anl_proc_now_ms(void) {
  struct timespec ts;
  if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
  return (int64_t)ts.tv_sec * 1000ll + (int64_t)(ts.tv_nsec / 1000000l);
}

static void anl_proc_child_record_status(anl_proc_child_slot *slot, int st) {
  slot->reaped = 1;
  if (WIFEXITED(st)) {
    slot->exit_code = (int64_t)WEXITSTATUS(st);
    slot->signal = 0;
    slot->wait_code = 0;
  } else if (WIFSIGNALED(st)) {
    slot->exit_code = -1;
    slot->signal = (int64_t)WTERMSIG(st);
    slot->wait_code = (int64_t)WTERMSIG(st);
  } else {
    slot->exit_code = -1;
    slot->signal = 0;
    slot->wait_code = 0;
  }
}

int64_t anl_process_spawn_child(const char *argv_blob, int64_t argv_len,
                                const char *workdir, int64_t workdir_len,
                                const char *env_blob, int64_t env_len,
                                int64_t env_mode) {
  if (env_mode != 0 && env_mode != 1) return -EINVAL;
  if (workdir_len < 0 || (workdir == NULL && workdir_len > 0)) return -EINVAL;
  if (workdir_len > 0 && memchr(workdir, '\0', (size_t)workdir_len) != NULL)
    return -EINVAL;
  if (env_len < 0 || (env_blob == NULL && env_len > 0)) return -EINVAL;
  if (env_mode == 0 && env_len != 0) return -EINVAL;
  struct anl_proc_argv argv;
  int perr = anl_proc_parse_argv(argv_blob, argv_len, &argv);
  if (perr != 0) return -(int64_t)perr;
  char *workdir_copy = NULL;
  if (workdir_len > 0) {
    workdir_copy = (char *)malloc((size_t)workdir_len + 1u);
    if (workdir_copy == NULL) {
      anl_proc_argv_free(&argv);
      return -ENOMEM;
    }
    memcpy(workdir_copy, workdir, (size_t)workdir_len);
    workdir_copy[workdir_len] = '\0';
  }
  struct anl_proc_env env;
  env.items = NULL;
  env.storage = NULL;
  if (env_mode == 1) {
    int eerr = anl_proc_parse_env(env_blob, env_len, &env);
    if (eerr != 0) {
      free(workdir_copy);
      anl_proc_argv_free(&argv);
      return -(int64_t)eerr;
    }
  }
  int64_t handle = anl_proc_child_alloc();
  if (handle == 0) {
    anl_proc_env_free(&env);
    free(workdir_copy);
    anl_proc_argv_free(&argv);
    return -EMFILE;
  }
  anl_proc_child_slot *slot = anl_proc_child_lookup(handle);
  if (slot == NULL) {
    anl_proc_env_free(&env);
    free(workdir_copy);
    anl_proc_argv_free(&argv);
    return -EMFILE;
  }
  int inpipe[2] = {-1, -1};
  int outpipe[2] = {-1, -1};
  int errpipe[2] = {-1, -1};
  int epipe[2] = {-1, -1};
  int setup_err = 0;
  if (anl_proc_pipe_cloexec(inpipe) != 0 ||
      anl_proc_pipe_cloexec(outpipe) != 0 ||
      anl_proc_pipe_cloexec(errpipe) != 0 ||
      anl_proc_pipe_cloexec(epipe) != 0) {
    setup_err = errno;
  }
  if (setup_err != 0) {
    anl_proc_close_all(&inpipe[0], &inpipe[1], &outpipe[0], &outpipe[1]);
    anl_proc_close_all(&errpipe[0], &errpipe[1], &epipe[0], &epipe[1]);
    anl_proc_env_free(&env);
    free(workdir_copy);
    anl_proc_argv_free(&argv);
    slot->alive = 0;
    return -(int64_t)setup_err;
  }
  pid_t pid = fork();
  if (pid < 0) {
    setup_err = errno;
    anl_proc_close_all(&inpipe[0], &inpipe[1], &outpipe[0], &outpipe[1]);
    anl_proc_close_all(&errpipe[0], &errpipe[1], &epipe[0], &epipe[1]);
    anl_proc_env_free(&env);
    free(workdir_copy);
    anl_proc_argv_free(&argv);
    slot->alive = 0;
    return -(int64_t)setup_err;
  }
  if (pid == 0) {
    struct sigaction dfl;
    memset(&dfl, 0, sizeof dfl);
    dfl.sa_handler = SIG_DFL;
    sigemptyset(&dfl.sa_mask);
    sigaction(SIGPIPE, &dfl, NULL);
    close(epipe[0]);
    int si = fcntl(inpipe[0], F_DUPFD, 10);
    int so = fcntl(outpipe[1], F_DUPFD, 10);
    int se = fcntl(errpipe[1], F_DUPFD, 10);
    if (si < 0 || so < 0 || se < 0) {
      anl_proc_child_write_errno(epipe[1], errno);
      _exit(127);
    }
    int allfds[8] = {inpipe[0], inpipe[1], outpipe[0], outpipe[1],
                     errpipe[0], errpipe[1], epipe[1], -1};
    for (size_t i = 0; i < 8; ++i) {
      int fd = allfds[i];
      if (fd >= 0 && fd != epipe[1]) close(fd);
    }
    if (dup2(si, STDIN_FILENO) < 0 || dup2(so, STDOUT_FILENO) < 0 ||
        dup2(se, STDERR_FILENO) < 0) {
      anl_proc_child_write_errno(epipe[1], errno);
      _exit(127);
    }
    close(si);
    close(so);
    close(se);
    if (workdir_copy != NULL && chdir(workdir_copy) != 0) {
      anl_proc_child_write_errno(epipe[1], errno);
      _exit(127);
    }
    if (env_mode == 0) {
      execvp(argv.items[0], argv.items);
      anl_proc_child_write_errno(epipe[1], errno);
      _exit(127);
    }
    int ex_err = anl_proc_exec_in_env(argv.items[0], argv.items, env.items);
    anl_proc_child_write_errno(epipe[1], ex_err);
    _exit(127);
  }
  close(inpipe[0]);
  close(outpipe[1]);
  close(errpipe[1]);
  close(epipe[1]);
  inpipe[0] = -1;
  outpipe[1] = -1;
  errpipe[1] = -1;
  epipe[1] = -1;
  int child_errno = 0;
  unsigned char eb[sizeof(int)];
  size_t got = 0;
  for (;;) {
    ssize_t rd = read(epipe[0], eb + got, sizeof eb - got);
    if (rd > 0) {
      got += (size_t)rd;
      if (got >= sizeof eb) break;
      continue;
    }
    if (rd < 0) {
      if (errno == EINTR) continue;
      child_errno = errno;
      break;
    }
    break;
  }
  if (got == sizeof eb) {
    int code = 0;
    memcpy(&code, eb, sizeof code);
    if (code > 0) child_errno = code;
  } else if (got > 0 && child_errno == 0) {
    child_errno = EIO;
  }
  close(epipe[0]);
  epipe[0] = -1;
  if (child_errno != 0) {
    int st = 0;
    for (;;) {
      pid_t r = waitpid(pid, &st, 0);
      if (r == pid) break;
      if (r < 0 && errno == EINTR) continue;
      break;
    }
    anl_proc_close_all(&inpipe[1], &outpipe[0], &errpipe[0], &epipe[0]);
    anl_proc_env_free(&env);
    free(workdir_copy);
    anl_proc_argv_free(&argv);
    slot->alive = 0;
    return -(int64_t)child_errno;
  }
  if (anl_proc_set_nonblock(inpipe[1]) != 0 ||
      anl_proc_set_nonblock(outpipe[0]) != 0 ||
      anl_proc_set_nonblock(errpipe[0]) != 0) {
    setup_err = errno;
    anl_proc_kill_and_reap(pid);
    anl_proc_close_all(&inpipe[1], &outpipe[0], &errpipe[0], &epipe[0]);
    anl_proc_env_free(&env);
    free(workdir_copy);
    anl_proc_argv_free(&argv);
    slot->alive = 0;
    return -(int64_t)setup_err;
  }
  slot->pid = (int64_t)pid;
  slot->fd_in = (int64_t)inpipe[1];
  slot->fd_out = (int64_t)outpipe[0];
  slot->fd_err = (int64_t)errpipe[0];
  slot->reaped = 0;
  slot->wait_code = 0;
  slot->exit_code = -1;
  slot->signal = 0;
  anl_proc_env_free(&env);
  free(workdir_copy);
  anl_proc_argv_free(&argv);
  return handle;
}


#endif /* !_WIN32 */

int64_t anl_process_capture(const char *argv_blob, int64_t argv_len,
                         const char *input, int64_t input_len,
                         uint64_t max_output, uint64_t timeout_ms) {
  int64_t handle = anl_proc_alloc_slot();
  if (handle == 0) return 0;
  anl_proc_slot *slot = anl_proc_lookup(handle);
  if (slot == NULL) return 0;
  if (max_output == 0ul || max_output > ANL_PROC_MAX_OUTPUT) {
    slot->error = EINVAL;
    return handle;
  }
#ifndef _WIN32
  if (input_len < 0 || (input == NULL && input_len > 0)) {
    slot->error = EINVAL;
    return handle;
  }
  struct anl_proc_argv argv;
  int parse_err = anl_proc_parse_argv(argv_blob, argv_len, &argv);
  if (parse_err != 0) {
    slot->error = parse_err;
    return handle;
  }
  int inpipe[2] = {-1, -1};
  int outpipe[2] = {-1, -1};
  int errpipe[2] = {-1, -1};
  int epipe[2] = {-1, -1};
  int setup_err = 0;
  if (pipe(inpipe) != 0 || pipe(outpipe) != 0 ||
      pipe(errpipe) != 0 || pipe(epipe) != 0) {
    setup_err = errno;
  }
  if (setup_err != 0) {
    anl_proc_close_all(&inpipe[0], &inpipe[1], &outpipe[0], &outpipe[1]);
    anl_proc_close_all(&errpipe[0], &errpipe[1], &epipe[0], &epipe[1]);
    anl_proc_argv_free(&argv);
    slot->error = setup_err;
    return handle;
  }
  if (fcntl(epipe[1], F_SETFD, FD_CLOEXEC) < 0) {
    setup_err = errno;
    anl_proc_close_all(&inpipe[0], &inpipe[1], &outpipe[0], &outpipe[1]);
    anl_proc_close_all(&errpipe[0], &errpipe[1], &epipe[0], &epipe[1]);
    anl_proc_argv_free(&argv);
    slot->error = setup_err;
    return handle;
  }
  pid_t pid = fork();
  if (pid < 0) {
    setup_err = errno;
    anl_proc_close_all(&inpipe[0], &inpipe[1], &outpipe[0], &outpipe[1]);
    anl_proc_close_all(&errpipe[0], &errpipe[1], &epipe[0], &epipe[1]);
    anl_proc_argv_free(&argv);
    slot->error = setup_err;
    return handle;
  }
  if (pid == 0) {
    close(inpipe[1]);
    close(outpipe[0]);
    close(errpipe[0]);
    close(epipe[0]);
    if (dup2(inpipe[0], STDIN_FILENO) < 0 ||
        dup2(outpipe[1], STDOUT_FILENO) < 0 ||
        dup2(errpipe[1], STDERR_FILENO) < 0) {
      int e = errno;
      ssize_t wr = write(epipe[1], &e, sizeof e);
      (void)wr;
      _exit(127);
    }
    if (inpipe[0] != STDIN_FILENO) close(inpipe[0]);
    if (outpipe[1] != STDOUT_FILENO) close(outpipe[1]);
    if (errpipe[1] != STDERR_FILENO) close(errpipe[1]);
    execvp(argv.items[0], argv.items);
    int e = errno;
    ssize_t wr = write(epipe[1], &e, sizeof e);
    (void)wr;
    _exit(127);
  }

  close(inpipe[0]);
  close(outpipe[1]);
  close(errpipe[1]);
  close(epipe[1]);
  inpipe[0] = -1;
  outpipe[1] = -1;
  errpipe[1] = -1;
  epipe[1] = -1;

  int in_fd = inpipe[1];
  int out_fd = outpipe[0];
  int err_fd = errpipe[0];
  int ep_fd = epipe[0];

  struct sigaction ignore;
  struct sigaction old_pipe;
  int have_old_pipe = 0;
  memset(&ignore, 0, sizeof ignore);
  ignore.sa_handler = SIG_IGN;
  sigemptyset(&ignore.sa_mask);
  if (sigaction(SIGPIPE, &ignore, &old_pipe) == 0) have_old_pipe = 1;

  size_t in_off = 0;
  size_t in_total = (size_t)input_len;
  if (in_total == 0u) anl_proc_close_fd(&in_fd);
  if (in_fd >= 0 && anl_proc_set_nonblock(in_fd) != 0) {
    int e = errno;
    anl_proc_kill_and_reap(pid);
    anl_proc_close_all(&in_fd, &out_fd, &err_fd, &ep_fd);
    if (have_old_pipe) sigaction(SIGPIPE, &old_pipe, NULL);
    anl_proc_argv_free(&argv);
    slot->error = e;
    return handle;
  }
  if (anl_proc_set_nonblock(out_fd) != 0 || anl_proc_set_nonblock(err_fd) != 0 ||
      anl_proc_set_nonblock(ep_fd) != 0) {
    int e = errno;
    anl_proc_kill_and_reap(pid);
    anl_proc_close_all(&in_fd, &out_fd, &err_fd, &ep_fd);
    if (have_old_pipe) sigaction(SIGPIPE, &old_pipe, NULL);
    anl_proc_argv_free(&argv);
    slot->error = e;
    return handle;
  }

  anl_proc_buf outbuf;
  anl_proc_buf errbuf;
  memset(&outbuf, 0, sizeof outbuf);
  memset(&errbuf, 0, sizeof errbuf);
  struct timespec start;
  memset(&start, 0, sizeof start);
  if (timeout_ms > 0ul) clock_gettime(CLOCK_MONOTONIC, &start);
  int64_t error = 0;
  int child_errno = 0;

  char chunk[65536];
  while (in_fd >= 0 || out_fd >= 0 || err_fd >= 0 || ep_fd >= 0) {
    int poll_timeout = -1;
    if (timeout_ms > 0ul) {
      uint64_t elapsed = anl_proc_elapsed_ms(&start);
      if (elapsed >= (uint64_t)timeout_ms) {
        error = ETIMEDOUT;
        break;
      }
      uint64_t remain = (uint64_t)timeout_ms - elapsed;
      poll_timeout = remain > (uint64_t)INT_MAX ? INT_MAX : (int)remain;
    }
    struct pollfd fds[4];
    int nfds = 0;
    int idx_in = -1, idx_out = -1, idx_err = -1, idx_ep = -1;
    if (in_fd >= 0) {
      idx_in = nfds;
      fds[nfds].fd = in_fd;
      fds[nfds].events = POLLOUT;
      fds[nfds].revents = 0;
      nfds += 1;
    }
    if (out_fd >= 0) {
      idx_out = nfds;
      fds[nfds].fd = out_fd;
      fds[nfds].events = POLLIN;
      fds[nfds].revents = 0;
      nfds += 1;
    }
    if (err_fd >= 0) {
      idx_err = nfds;
      fds[nfds].fd = err_fd;
      fds[nfds].events = POLLIN;
      fds[nfds].revents = 0;
      nfds += 1;
    }
    if (ep_fd >= 0) {
      idx_ep = nfds;
      fds[nfds].fd = ep_fd;
      fds[nfds].events = POLLIN;
      fds[nfds].revents = 0;
      nfds += 1;
    }
    int prc = poll(fds, (nfds_t)nfds, poll_timeout);
    if (prc < 0) {
      if (errno == EINTR) continue;
      error = errno;
      break;
    }
    if (prc == 0) {
      if (timeout_ms > 0ul && anl_proc_elapsed_ms(&start) >= (uint64_t)timeout_ms) {
        error = ETIMEDOUT;
        break;
      }
      continue;
    }
    if (idx_in >= 0 && fds[idx_in].revents != 0) {
      if ((fds[idx_in].revents & (POLLERR | POLLHUP | POLLNVAL)) != 0) {
        anl_proc_close_fd(&in_fd);
      } else if ((fds[idx_in].revents & POLLOUT) != 0) {
        if (in_off >= in_total) {
          anl_proc_close_fd(&in_fd);
        } else {
          size_t remain = in_total - in_off;
          size_t want = remain > sizeof chunk ? sizeof chunk : remain;
          ssize_t wr = write(in_fd, input + in_off, want);
          if (wr > 0) {
            in_off += (size_t)wr;
            if (in_off >= in_total) anl_proc_close_fd(&in_fd);
          } else if (wr < 0) {
            if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) {
              /* retry on next poll */
            } else if (errno == EPIPE) {
              anl_proc_close_fd(&in_fd);
            } else {
              error = errno;
              break;
            }
          }
        }
      }
    }
    int out_done = 0;
    int err_done = 0;
    if (idx_out >= 0 && fds[idx_out].revents != 0) {
      int fd = out_fd;
      for (;;) {
        ssize_t rd = read(fd, chunk, sizeof chunk);
        if (rd > 0) {
          if ((uint64_t)outbuf.len + (uint64_t)rd > (uint64_t)max_output) {
            error = EFBIG;
            out_done = 1;
            break;
          }
          if (anl_proc_buf_append(&outbuf, chunk, (size_t)rd) != 0) {
            error = ENOMEM;
            out_done = 1;
            break;
          }
        } else if (rd == 0) {
          out_done = 1;
          break;
        } else {
          if (errno == EINTR) continue;
          if (errno == EAGAIN || errno == EWOULDBLOCK) break;
          error = errno;
          out_done = 1;
          break;
        }
      }
      if (out_done) anl_proc_close_fd(&out_fd);
      if (error != 0) break;
    }
    if (idx_err >= 0 && fds[idx_err].revents != 0) {
      int fd = err_fd;
      for (;;) {
        ssize_t rd = read(fd, chunk, sizeof chunk);
        if (rd > 0) {
          if ((uint64_t)errbuf.len + (uint64_t)rd > (uint64_t)max_output) {
            error = EFBIG;
            err_done = 1;
            break;
          }
          if (anl_proc_buf_append(&errbuf, chunk, (size_t)rd) != 0) {
            error = ENOMEM;
            err_done = 1;
            break;
          }
        } else if (rd == 0) {
          err_done = 1;
          break;
        } else {
          if (errno == EINTR) continue;
          if (errno == EAGAIN || errno == EWOULDBLOCK) break;
          error = errno;
          err_done = 1;
          break;
        }
      }
      if (err_done) anl_proc_close_fd(&err_fd);
      if (error != 0) break;
    }
    if (idx_ep >= 0 && fds[idx_ep].revents != 0) {
      int fd = ep_fd;
      char eb[64];
      int ep_done = 0;
      for (;;) {
        ssize_t rd = read(fd, eb, sizeof eb);
        if (rd > 0) {
          if (child_errno == 0 && rd >= (ssize_t)sizeof(int)) {
            int code = 0;
            memcpy(&code, eb, sizeof code);
            child_errno = code;
          }
        } else if (rd == 0) {
          ep_done = 1;
          break;
        } else {
          if (errno == EINTR) continue;
          if (errno == EAGAIN || errno == EWOULDBLOCK) break;
          ep_done = 1;
          break;
        }
      }
      if (ep_done) anl_proc_close_fd(&ep_fd);
    }
  }

  if (error != 0) {
    anl_proc_kill_and_reap(pid);
    anl_proc_close_all(&in_fd, &out_fd, &err_fd, &ep_fd);
    if (have_old_pipe) sigaction(SIGPIPE, &old_pipe, NULL);
    anl_proc_argv_free(&argv);
    free(outbuf.data);
    free(errbuf.data);
    slot->error = error;
    slot->exit_code = -1;
    slot->signal = 0;
    return handle;
  }
  anl_proc_close_all(&in_fd, &out_fd, &err_fd, &ep_fd);
  if (have_old_pipe) sigaction(SIGPIPE, &old_pipe, NULL);
  int status = 0;
  int exited = 0;
  int signaled = 0;
  anl_proc_reap(pid, &status, &exited, &signaled);
  anl_proc_argv_free(&argv);
  slot->out = outbuf.data;
  slot->out_len = outbuf.len;
  slot->err = errbuf.data;
  slot->err_len = errbuf.len;
  if (child_errno != 0) {
    slot->error = child_errno;
    slot->exit_code = -1;
    slot->signal = 0;
  } else if (exited) {
    slot->error = 0;
    slot->exit_code = WEXITSTATUS(status);
    slot->signal = 0;
  } else if (signaled != 0) {
    slot->error = 0;
    slot->exit_code = -1;
    slot->signal = signaled;
  } else {
    slot->error = ECHILD;
    slot->exit_code = -1;
    slot->signal = 0;
  }
  return handle;
#else
  (void)argv_blob;
  (void)argv_len;
  (void)input;
  (void)input_len;
  (void)timeout_ms;
  slot->error = ENOSYS;
  return handle;
#endif
}

int64_t anl_process_child_info(int64_t handle, int64_t which) {
  pthread_mutex_lock(&g_proc_lock);
  anl_proc_child_slot *slot = anl_proc_child_lookup_locked(handle);
  int64_t value = -1;
  if (slot != NULL) {
    switch (which) {
      case 0: value = slot->pid; break;
      case 1: value = slot->fd_in; break;
      case 2: value = slot->fd_out; break;
      case 3: value = slot->fd_err; break;
      case 4: value = slot->exit_code; break;
      case 5: value = slot->signal; break;
      default: break;
    }
  }
  pthread_mutex_unlock(&g_proc_lock);
  return value;
}

int64_t anl_process_child_wait(int64_t handle, int64_t timeout_ms) {
  anl_proc_child_slot *slot = anl_proc_child_lookup(handle);
  if (slot == NULL) return -EINVAL;
  if (slot->reaped) return slot->wait_code;
  if (slot->pid <= 0) return -EINVAL;
#ifndef _WIN32
  pid_t pid = (pid_t)slot->pid;
  if (timeout_ms < 0) {
    int st = 0;
    pid_t r;
    do {
      r = waitpid(pid, &st, 0);
    } while (r < 0 && errno == EINTR);
    if (r == pid) {
      anl_proc_child_record_status(slot, st);
      return slot->wait_code;
    }
    int e = r < 0 ? errno : ECHILD;
    slot->reaped = 1;
    slot->wait_code = -(int64_t)e;
    return slot->wait_code;
  }
  int64_t deadline = 0;
  if (timeout_ms > 0) {
    int64_t now = anl_proc_now_ms();
    deadline = now > INT64_MAX - timeout_ms ? INT64_MAX : now + timeout_ms;
  }
  for (;;) {
    int st = 0;
    pid_t r = waitpid(pid, &st, WNOHANG);
    if (r == pid) {
      anl_proc_child_record_status(slot, st);
      return slot->wait_code;
    }
    if (r < 0) {
      if (errno == EINTR) continue;
      int e = errno;
      slot->reaped = 1;
      slot->wait_code = -(int64_t)e;
      return slot->wait_code;
    }
    if (timeout_ms == 0) return -EAGAIN;
    int64_t now = anl_proc_now_ms();
    if (now >= deadline) break;
    int64_t rem = deadline - now;
    int ms = rem > 5 ? 5 : (int)rem;
    if (ms < 1) ms = 1;
    struct pollfd pfd;
    pfd.fd = -1;
    pfd.events = 0;
    pfd.revents = 0;
    (void)poll(&pfd, 0, ms);
  }
  kill(pid, SIGKILL);
  int st = 0;
  pid_t r;
  do {
    r = waitpid(pid, &st, 0);
  } while (r < 0 && errno == EINTR);
  if (r == pid) {
    anl_proc_child_record_status(slot, st);
  } else {
    slot->reaped = 1;
    slot->exit_code = -1;
    slot->signal = SIGKILL;
  }
  slot->wait_code = -ETIMEDOUT;
  return slot->wait_code;
#else
  (void)timeout_ms;
  return -ENOSYS;
#endif
}

int anl_process_child_close_io(int64_t handle, int64_t which) {
  pthread_mutex_lock(&g_proc_lock);
  anl_proc_child_slot *slot = anl_proc_child_lookup_locked(handle);
  if (slot == NULL) {
    pthread_mutex_unlock(&g_proc_lock);
    return 0;
  }
  int64_t *fdp = NULL;
  if (which == 0) fdp = &slot->fd_in;
  else if (which == 1) fdp = &slot->fd_out;
  else if (which == 2) fdp = &slot->fd_err;
  if (fdp == NULL || *fdp < 0) {
    pthread_mutex_unlock(&g_proc_lock);
    return 0;
  }
  int fd = (int)*fdp;
  *fdp = -1;
  pthread_mutex_unlock(&g_proc_lock);
#ifndef _WIN32
  if (close(fd) != 0 && errno != EINTR) return 0;
  return 1;
#else
  (void)fd;
  return 1;
#endif
}

int anl_process_child_free(int64_t handle) {
  pthread_mutex_lock(&g_proc_lock);
  anl_proc_child_slot *slot = anl_proc_child_lookup_locked(handle);
  if (slot == NULL) {
    pthread_mutex_unlock(&g_proc_lock);
    return 0;
  }
  int fds[3] = {(int)slot->fd_in, (int)slot->fd_out, (int)slot->fd_err};
  int64_t pid = slot->pid;
  int reaped = slot->reaped;
  slot->fd_in = -1;
  slot->fd_out = -1;
  slot->fd_err = -1;
  slot->reaped = 1;
  slot->alive = 0;
  pthread_mutex_unlock(&g_proc_lock);
  for (size_t i = 0; i < 3; ++i) {
#ifndef _WIN32
    if (fds[i] >= 0) close(fds[i]);
#endif
  }
#ifndef _WIN32
  if (!reaped && pid > 0) {
    kill((pid_t)pid, SIGKILL);
    int st = 0;
    for (;;) {
      pid_t r = waitpid((pid_t)pid, &st, 0);
      if (r == (pid_t)pid) break;
      if (r < 0 && errno == EINTR) continue;
      break;
    }
  }
#else
  (void)pid;
  (void)reaped;
#endif
  return 1;
}

int64_t anl_process_kill_pid(int64_t pid, int64_t sig) {
#ifndef _WIN32
  if (pid <= 0 || sig < 0 || sig > 128) return -EINVAL;
  if (kill((pid_t)pid, (int)sig) != 0) return -(int64_t)errno;
  return 0;
#else
  (void)pid;
  (void)sig;
  return -ENOSYS;
#endif
}

#ifndef _WIN32
#define ANL_SIGNAL_WATCH_MAX_FDS 8
#define ANL_SIGNAL_WATCH_TAG 0x5754u
#define ANL_SIGNAL_UNWATCH_TAG 0x5755u
#define ANL_SIGNAL_MAX 64

/* Self-pipe signal watch state.  The async-signal handler touches only
   volatile sig_atomic_t state and write(2), and saves/restores errno.  Slots
   are fixed at MAX_FDS so the handler never runs off the end; -1 marks an
   empty slot and the count gate keeps uninitialized slots invisible. */
static volatile sig_atomic_t
    anl_signal_watch_fds[ANL_SIGNAL_MAX + 1][ANL_SIGNAL_WATCH_MAX_FDS];
static volatile sig_atomic_t anl_signal_watch_count[ANL_SIGNAL_MAX + 1];
static int anl_signal_watch_prev_valid[ANL_SIGNAL_MAX + 1];
static struct sigaction anl_signal_watch_prev[ANL_SIGNAL_MAX + 1];

static void anl_signal_watch_handler(int sig) {
  if (sig <= 0 || sig > ANL_SIGNAL_MAX) return;
  int saved_errno = errno;
  if (anl_signal_watch_count[sig] > 0) {
    unsigned char byte = (unsigned char)sig;
    for (int i = 0; i < ANL_SIGNAL_WATCH_MAX_FDS; ++i) {
      sig_atomic_t fd = anl_signal_watch_fds[sig][i];
      if (fd >= 0) {
        ssize_t ignored = write((int)fd, &byte, 1);
        (void)ignored;
      }
    }
  }
  errno = saved_errno;
}

static void anl_signal_watch_clear_fds(int sig) {
  for (int i = 0; i < ANL_SIGNAL_WATCH_MAX_FDS; ++i) {
    anl_signal_watch_fds[sig][i] = -1;
  }
}

static int64_t anl_signal_block_one(int sig, sigset_t *old) {
  sigset_t set;
  sigemptyset(&set);
  sigaddset(&set, sig);
  if (sigprocmask(SIG_BLOCK, &set, old) != 0) return -(int64_t)errno;
  return 0;
}

static int anl_signal_fd_is_writable(int fd) {
  int flags = fcntl(fd, F_GETFL, 0);
  if (flags < 0) return 0;
  int access = flags & O_ACCMODE;
  return access == O_WRONLY || access == O_RDWR;
}

static int anl_signal_decode_action(int64_t action, int *out_fd,
                                    int *out_unwatch) {
  if (action >= 0) return 0;
  /* Negative magnitude encoding: -( (fd << 16) | tag ).  Restricting fd to
     INT_MAX keeps the magnitude below 2^47, so negation cannot overflow and
     the low 16 bits identify the operation without colliding with 0/1 or any
     future non-negative action. */
  uint64_t mag = (uint64_t)0 - (uint64_t)action;
  uint64_t tag = mag & 0xFFFFu;
  if (tag != ANL_SIGNAL_WATCH_TAG && tag != ANL_SIGNAL_UNWATCH_TAG) return 0;
  uint64_t fdu = mag >> 16;
  if (fdu > (uint64_t)INT_MAX) return 0;
  *out_fd = (int)fdu;
  *out_unwatch = tag == ANL_SIGNAL_UNWATCH_TAG;
  return 1;
}
#endif

int64_t anl_process_signal_set(int64_t sig, int64_t action) {
#ifndef _WIN32
  if (sig <= 0 || sig > ANL_SIGNAL_MAX) return -EINVAL;
  if (action == 0 || action == 1) {
    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = action == 0 ? SIG_DFL : SIG_IGN;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0;
    sigset_t old;
    int64_t blocked = anl_signal_block_one((int)sig, &old);
    if (blocked != 0) return blocked;
    int rc = sigaction((int)sig, &sa, NULL);
    int err = errno;
    if (rc == 0) {
      anl_signal_watch_count[sig] = 0;
      anl_signal_watch_prev_valid[sig] = 0;
      anl_signal_watch_clear_fds((int)sig);
    }
    (void)sigprocmask(SIG_SETMASK, &old, NULL);
    if (rc != 0) return -(int64_t)err;
    return 0;
  }
  int fd = -1;
  int unwatch = 0;
  if (!anl_signal_decode_action(action, &fd, &unwatch)) return -EINVAL;
  if (!anl_signal_fd_is_writable(fd)) return -EBADF;
  if (!unwatch && (sig == SIGKILL || sig == SIGSTOP)) return -EINVAL;

  sigset_t old;
  int64_t blocked = anl_signal_block_one((int)sig, &old);
  if (blocked != 0) return blocked;
  int count = (int)anl_signal_watch_count[sig];
  int rc = 0;
  int64_t ret = 0;
  if (!unwatch) {
    if (count == 0) anl_signal_watch_clear_fds((int)sig);
    int free_slot = -1;
    int existing = 0;
    for (int i = 0; i < ANL_SIGNAL_WATCH_MAX_FDS; ++i) {
      sig_atomic_t cur = anl_signal_watch_fds[sig][i];
      if (cur >= 0) {
        if ((int)cur == fd) existing = 1;
      } else if (free_slot < 0) {
        free_slot = i;
      }
    }
    if (existing) {
      (void)sigprocmask(SIG_SETMASK, &old, NULL);
      return 0;
    }
    if (free_slot < 0 || count >= ANL_SIGNAL_WATCH_MAX_FDS) {
      (void)sigprocmask(SIG_SETMASK, &old, NULL);
      return -ENOSPC;
    }
    if (count == 0) {
      struct sigaction sa;
      memset(&sa, 0, sizeof sa);
      sa.sa_handler = anl_signal_watch_handler;
      sigemptyset(&sa.sa_mask);
      sa.sa_flags = SA_RESTART;
      struct sigaction prev;
      memset(&prev, 0, sizeof prev);
      rc = sigaction((int)sig, &sa, &prev);
      int err = errno;
      if (rc != 0) {
        ret = -(int64_t)err;
      } else {
        anl_signal_watch_prev[sig] = prev;
        anl_signal_watch_prev_valid[sig] = 1;
      }
    }
    if (rc == 0) {
      anl_signal_watch_fds[sig][free_slot] = (sig_atomic_t)fd;
      anl_signal_watch_count[sig] = count + 1;
    }
  } else {
    int found = 0;
    for (int i = 0; i < ANL_SIGNAL_WATCH_MAX_FDS; ++i) {
      sig_atomic_t cur = anl_signal_watch_fds[sig][i];
      if (cur >= 0 && (int)cur == fd) {
        anl_signal_watch_fds[sig][i] = -1;
        found = 1;
        break;
      }
    }
    if (found && count > 0) {
      count -= 1;
      anl_signal_watch_count[sig] = count;
      if (count == 0) {
        if (anl_signal_watch_prev_valid[sig]) {
          (void)sigaction((int)sig, &anl_signal_watch_prev[sig], NULL);
          anl_signal_watch_prev_valid[sig] = 0;
        }
        anl_signal_watch_clear_fds((int)sig);
      }
    }
  }
  (void)sigprocmask(SIG_SETMASK, &old, NULL);
  return ret;
#else
  (void)sig;
  (void)action;
  return -ENOSYS;
#endif
}

int64_t anl_process_child_write(int64_t handle, const char *data, int64_t len,
                                int64_t timeout_ms) {
  anl_proc_child_slot *slot = anl_proc_child_lookup(handle);
  if (slot == NULL) return -EINVAL;
  int fd = (int)slot->fd_in;
  if (fd < 0) return -EBADF;
  if (len < 0 || (data == NULL && len > 0)) return -EINVAL;
  if (len == 0) return 0;
#ifndef _WIN32
  struct sigaction ignore;
  struct sigaction old_pipe;
  int have_old_pipe = 0;
  memset(&ignore, 0, sizeof ignore);
  ignore.sa_handler = SIG_IGN;
  sigemptyset(&ignore.sa_mask);
  if (sigaction(SIGPIPE, &ignore, &old_pipe) == 0) have_old_pipe = 1;
  int64_t deadline = 0;
  if (timeout_ms > 0) {
    int64_t now = anl_proc_now_ms();
    deadline = now > INT64_MAX - timeout_ms ? INT64_MAX : now + timeout_ms;
  }
  int64_t off = 0;
  int64_t ret = 0;
  for (;;) {
    if (off >= len) {
      ret = off;
      break;
    }
    ssize_t n;
    do {
      n = write(fd, data + off, (size_t)(len - off));
    } while (n < 0 && errno == EINTR);
    if (n > 0) {
      off += (int64_t)n;
      continue;
    }
    if (n == 0) {
      ret = -EIO;
      break;
    }
    int e = errno;
    if (e == EAGAIN || e == EWOULDBLOCK) {
      if (timeout_ms == 0) {
        ret = off;
        break;
      }
      int poll_ms = -1;
      if (timeout_ms > 0) {
        int64_t now = anl_proc_now_ms();
        if (now >= deadline) {
          ret = off;
          break;
        }
        int64_t rem = deadline - now;
        poll_ms = rem > 5 ? 5 : (int)rem;
        if (poll_ms < 1) poll_ms = 1;
      }
      struct pollfd pfd;
      pfd.fd = fd;
      pfd.events = POLLOUT;
      pfd.revents = 0;
      int pr;
      do {
        pr = poll(&pfd, 1, poll_ms);
      } while (pr < 0 && errno == EINTR);
      if (pr < 0) {
        ret = -(int64_t)errno;
        break;
      }
      continue;
    }
    ret = -(int64_t)e;
    break;
  }
  if (have_old_pipe) sigaction(SIGPIPE, &old_pipe, NULL);
  return ret;
#else
  (void)fd;
  (void)data;
  (void)timeout_ms;
  return -ENOSYS;
#endif
}

#ifdef _WIN32
int64_t anl_process_spawn_child(const char *argv_blob, int64_t argv_len,
                                const char *workdir, int64_t workdir_len,
                                const char *env_blob, int64_t env_len,
                                int64_t env_mode) {
  (void)argv_blob;
  (void)argv_len;
  (void)workdir;
  (void)workdir_len;
  (void)env_blob;
  (void)env_len;
  (void)env_mode;
  return -ENOSYS;
}
#endif
