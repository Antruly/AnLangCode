#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include "anl_process_runtime.h"
#include <errno.h>
#include <limits.h>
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

static int64_t anl_proc_encode(size_t idx, uint32_t gen) {
  return (int64_t)(((uint64_t)gen << ANL_PROC_SLOT_BITS) | (uint64_t)(idx + 1u));
}

static anl_proc_slot *anl_proc_lookup(int64_t handle) {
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

static int64_t anl_proc_alloc_slot(void) {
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
    return anl_proc_encode(i, gen);
  }
  return 0;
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
  anl_proc_slot *slot = anl_proc_lookup(handle);
  return slot != NULL ? slot->error : -1;
}

int64_t anl_process_result_exit_code(int64_t handle) {
  anl_proc_slot *slot = anl_proc_lookup(handle);
  return slot != NULL ? slot->exit_code : -1;
}

int64_t anl_process_result_signal(int64_t handle) {
  anl_proc_slot *slot = anl_proc_lookup(handle);
  return slot != NULL ? slot->signal : -1;
}

char *anl_process_result_string(int64_t handle, int64_t which, int64_t *out_len) {
  if (out_len != NULL) *out_len = 0;
  anl_proc_slot *slot = anl_proc_lookup(handle);
  if (slot == NULL) return NULL;
  const char *src = NULL;
  size_t len = 0;
  if (which == 0) {
    src = slot->out;
    len = slot->out_len;
  } else if (which == 1) {
    src = slot->err;
    len = slot->err_len;
  } else {
    return NULL;
  }
  char *copy = anl_proc_copy_bytes(src, len);
  if (copy != NULL && out_len != NULL) *out_len = (int64_t)len;
  return copy;
}

int anl_process_result_free(int64_t handle) {
  anl_proc_slot *slot = anl_proc_lookup(handle);
  if (slot == NULL) return 0;
  free(slot->out);
  free(slot->err);
  slot->out = NULL;
  slot->out_len = 0;
  slot->err = NULL;
  slot->err_len = 0;
  slot->alive = 0;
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
