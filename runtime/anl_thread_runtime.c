#include <stdint.h>
#include "anl_thread_runtime.h"

#include <pthread.h>
#include <stdbool.h>
#include <stdlib.h>

#define ANL_THREAD_CAP 256u
#define ANL_THREAD_FREE 0u
#define ANL_THREAD_RESERVED 1u
#define ANL_THREAD_ACTIVE 2u

typedef struct anl_thread_record {
  pthread_t tid;
  int64_t (*fn)(int64_t);
  uint64_t arg;
  uint64_t result;
} anl_thread_record;

typedef struct anl_thread_table {
  pthread_mutex_t lock;
  pthread_cond_t cond;
  uint64_t gen[ANL_THREAD_CAP];
  anl_thread_record *rec[ANL_THREAD_CAP];
  uint8_t state[ANL_THREAD_CAP];
} anl_thread_table;

static anl_thread_table g_threads = {
    .lock = PTHREAD_MUTEX_INITIALIZER,
    .cond = PTHREAD_COND_INITIALIZER,
};

static int decode_handle(int64_t h, size_t *idx, uint64_t *gen) {
  if (h <= 0) return 0;
  uint64_t uh = (uint64_t)h;
  uint64_t low = uh & 0xFFFFu;
  if (low == 0 || low > ANL_THREAD_CAP) return 0;
  uint64_t g = uh >> 16;
  if (g == 0) return 0;
  *idx = (size_t)(low - 1u);
  *gen = g;
  return 1;
}

static void *thread_entry(void *p) {
  anl_thread_record *r = (anl_thread_record *)p;
  uint64_t result = (uint64_t)r->fn((int64_t)r->arg);
  r->result = result;
  return NULL;
}

int64_t anl_thread_spawn(void *fn, uint64_t arg) {
  if (fn == NULL) return 0;
  anl_thread_record *r = (anl_thread_record *)calloc(1u, sizeof(*r));
  if (!r) return 0;
  r->fn = (int64_t (*)(int64_t))fn;
  r->arg = arg;
  r->result = 0;

  size_t idx = ANL_THREAD_CAP;
  uint64_t gen = 0;
  pthread_mutex_lock(&g_threads.lock);
  for (size_t i = 0; i < ANL_THREAD_CAP; ++i) {
    if (g_threads.state[i] == ANL_THREAD_FREE) {
      if (g_threads.gen[i] == 0) g_threads.gen[i] = 1;
      g_threads.state[i] = ANL_THREAD_RESERVED;
      gen = g_threads.gen[i];
      idx = i;
      break;
    }
  }
  pthread_mutex_unlock(&g_threads.lock);
  if (idx == ANL_THREAD_CAP) {
    free(r);
    return 0;
  }

  pthread_t tid;
  if (pthread_create(&tid, NULL, thread_entry, r) != 0) {
    pthread_mutex_lock(&g_threads.lock);
    if (g_threads.state[idx] == ANL_THREAD_RESERVED &&
        g_threads.gen[idx] == gen) {
      g_threads.state[idx] = ANL_THREAD_FREE;
      pthread_cond_broadcast(&g_threads.cond);
    }
    pthread_mutex_unlock(&g_threads.lock);
    free(r);
    return 0;
  }

  pthread_mutex_lock(&g_threads.lock);
  r->tid = tid;
  g_threads.rec[idx] = r;
  g_threads.state[idx] = ANL_THREAD_ACTIVE;
  pthread_cond_broadcast(&g_threads.cond);
  int64_t handle = (int64_t)((gen << 16) | (uint64_t)(idx + 1u));
  pthread_mutex_unlock(&g_threads.lock);
  return handle;
}

int64_t anl_thread_join(int64_t h) {
  size_t idx = 0;
  uint64_t gen = 0;
  if (!decode_handle(h, &idx, &gen)) return 0;
  pthread_mutex_lock(&g_threads.lock);
  if (g_threads.state[idx] != ANL_THREAD_ACTIVE ||
      g_threads.gen[idx] != gen) {
    pthread_mutex_unlock(&g_threads.lock);
    return 0;
  }
  anl_thread_record *r = g_threads.rec[idx];
  g_threads.rec[idx] = NULL;
  g_threads.state[idx] = ANL_THREAD_FREE;
  g_threads.gen[idx]++;
  if (g_threads.gen[idx] == 0) g_threads.gen[idx] = 1;
  pthread_t tid = r->tid;
  pthread_cond_broadcast(&g_threads.cond);
  pthread_mutex_unlock(&g_threads.lock);

  (void)pthread_join(tid, NULL);
  uint64_t result = r->result;
  free(r);
  return (int64_t)result;
}

void anl_thread_drain(void) {
  pthread_t self = pthread_self();
  for (;;) {
    anl_thread_record *r = NULL;
    pthread_t tid = self;
    bool waiting_reserved = false;
    pthread_mutex_lock(&g_threads.lock);
    for (size_t i = 0; i < ANL_THREAD_CAP; ++i) {
      if (g_threads.state[i] == ANL_THREAD_RESERVED) {
        waiting_reserved = true;
        continue;
      }
      if (g_threads.state[i] != ANL_THREAD_ACTIVE) continue;
      anl_thread_record *cand = g_threads.rec[i];
      if (cand == NULL) {
        g_threads.state[i] = ANL_THREAD_FREE;
        g_threads.gen[i]++;
        if (g_threads.gen[i] == 0) g_threads.gen[i] = 1;
        continue;
      }
      if (pthread_equal(cand->tid, self)) continue;
      r = cand;
      tid = r->tid;
      g_threads.rec[i] = NULL;
      g_threads.state[i] = ANL_THREAD_FREE;
      g_threads.gen[i]++;
      if (g_threads.gen[i] == 0) g_threads.gen[i] = 1;
      break;
    }
    if (r == NULL) {
      if (!waiting_reserved) {
        pthread_mutex_unlock(&g_threads.lock);
        break;
      }
      (void)pthread_cond_wait(&g_threads.cond, &g_threads.lock);
      pthread_mutex_unlock(&g_threads.lock);
      continue;
    }
    pthread_mutex_unlock(&g_threads.lock);
    (void)pthread_join(tid, NULL);
    free(r);
  }
}

/* Init runs after the sync runtime constructor (same translation-unit link
 * order) and destructor runs before sync runtime teardown, so leftover
 * workers are joined while the sync runtime is still intact.
 */
__attribute__((constructor))
static void thread_runtime_init(void) {
}

__attribute__((destructor))
static void thread_runtime_fini(void) {
  anl_thread_drain();
  pthread_cond_destroy(&g_threads.cond);
  pthread_mutex_destroy(&g_threads.lock);
}
