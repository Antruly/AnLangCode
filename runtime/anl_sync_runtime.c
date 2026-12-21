#include <stdint.h>
#include "anl_sync_runtime.h"

#include <errno.h>
#include <pthread.h>
#include <stdlib.h>

#define ANL_SYNC_CAP 256u
#define ANL_SYNC_TLS_SLOTS 64u

typedef struct anl_sync_obj {
  uint32_t refs;
} anl_sync_obj;

typedef struct anl_sync_table {
  pthread_mutex_t lock;
  uint64_t gen[ANL_SYNC_CAP];
  void *obj[ANL_SYNC_CAP];
  uint8_t used[ANL_SYNC_CAP];
} anl_sync_table;

typedef struct anl_sync_atomic {
  anl_sync_obj hdr;
  union {
    uint64_t u64;
    uint32_t u32;
  } val;
} anl_sync_atomic;

typedef struct anl_sync_mutex {
  anl_sync_obj hdr;
  pthread_mutex_t pm;
  uint64_t owner;
} anl_sync_mutex;

typedef struct anl_sync_condvar {
  anl_sync_obj hdr;
  pthread_cond_t pc;
  uint32_t waiters;
} anl_sync_condvar;

static anl_sync_table g_atomics = { .lock = PTHREAD_MUTEX_INITIALIZER };
static anl_sync_table g_mutexes = { .lock = PTHREAD_MUTEX_INITIALIZER };
static anl_sync_table g_condvars = { .lock = PTHREAD_MUTEX_INITIALIZER };

static pthread_t g_main_thread;
static int g_have_main_thread = 0;
static pthread_mutex_t g_tid_lock = PTHREAD_MUTEX_INITIALIZER;
static uint64_t g_next_tid = 2;
static _Thread_local uint64_t g_thread_id = 0;
static _Thread_local uint64_t g_tls_slots[ANL_SYNC_TLS_SLOTS];

static void obj_release(void *p, void (*destroy)(void *));

static void atomic_destroy(void *p) { free(p); }

static void mutex_destroy(void *p) {
  anl_sync_mutex *m = (anl_sync_mutex *)p;
  pthread_mutex_destroy(&m->pm);
  free(m);
}

static void condvar_destroy(void *p) {
  anl_sync_condvar *c = (anl_sync_condvar *)p;
  pthread_cond_destroy(&c->pc);
  free(c);
}

static int decode_handle(int64_t h, size_t *idx, uint64_t *gen) {
  if (h <= 0) return 0;
  uint64_t uh = (uint64_t)h;
  uint64_t low = uh & 0xFFFFu;
  if (low == 0 || low > ANL_SYNC_CAP) return 0;
  uint64_t g = uh >> 16;
  if (g == 0) return 0;
  *idx = (size_t)(low - 1u);
  *gen = g;
  return 1;
}

static int64_t table_insert(anl_sync_table *t, void *obj) {
  pthread_mutex_lock(&t->lock);
  for (size_t i = 0; i < ANL_SYNC_CAP; ++i) {
    if (!t->used[i]) {
      if (t->gen[i] == 0) t->gen[i] = 1;
      t->used[i] = 1;
      t->obj[i] = obj;
      int64_t h = (int64_t)((t->gen[i] << 16) | (uint64_t)(i + 1u));
      pthread_mutex_unlock(&t->lock);
      return h;
    }
  }
  pthread_mutex_unlock(&t->lock);
  return 0;
}

static void *table_get(anl_sync_table *t, int64_t h) {
  size_t idx = 0;
  uint64_t gen = 0;
  if (!decode_handle(h, &idx, &gen)) return NULL;
  pthread_mutex_lock(&t->lock);
  if (!t->used[idx] || t->gen[idx] != gen) {
    pthread_mutex_unlock(&t->lock);
    return NULL;
  }
  anl_sync_obj *o = (anl_sync_obj *)t->obj[idx];
  __atomic_add_fetch(&o->refs, 1u, __ATOMIC_RELAXED);
  pthread_mutex_unlock(&t->lock);
  return o;
}

static void *table_remove_if(anl_sync_table *t, int64_t h,
                             int (*can_free)(void *)) {
  size_t idx = 0;
  uint64_t gen = 0;
  if (!decode_handle(h, &idx, &gen)) return NULL;
  pthread_mutex_lock(&t->lock);
  if (!t->used[idx] || t->gen[idx] != gen) {
    pthread_mutex_unlock(&t->lock);
    return NULL;
  }
  void *o = t->obj[idx];
  if (can_free != NULL && !can_free(o)) {
    pthread_mutex_unlock(&t->lock);
    return NULL;
  }
  t->used[idx] = 0;
  t->obj[idx] = NULL;
  t->gen[idx]++;
  if (t->gen[idx] == 0) t->gen[idx] = 1;
  pthread_mutex_unlock(&t->lock);
  return o;
}

static void obj_release(void *p, void (*destroy)(void *)) {
  anl_sync_obj *o = (anl_sync_obj *)p;
  if (__atomic_sub_fetch(&o->refs, 1u, __ATOMIC_ACQ_REL) == 0u)
    destroy(p);
}

static void table_cleanup(anl_sync_table *t, void (*destroy)(void *)) {
  pthread_mutex_lock(&t->lock);
  for (size_t i = 0; i < ANL_SYNC_CAP; ++i) {
    if (t->used[i]) {
      void *o = t->obj[i];
      t->used[i] = 0;
      t->obj[i] = NULL;
      t->gen[i]++;
      if (t->gen[i] == 0) t->gen[i] = 1;
      obj_release(o, destroy);
    }
  }
  pthread_mutex_unlock(&t->lock);
}

__attribute__((constructor))
static void sync_runtime_init(void) {
  g_main_thread = pthread_self();
  g_have_main_thread = 1;
}

__attribute__((destructor))
static void sync_runtime_fini(void) {
  table_cleanup(&g_atomics, atomic_destroy);
  table_cleanup(&g_mutexes, mutex_destroy);
  table_cleanup(&g_condvars, condvar_destroy);
  pthread_mutex_destroy(&g_tid_lock);
  pthread_mutex_destroy(&g_atomics.lock);
  pthread_mutex_destroy(&g_mutexes.lock);
  pthread_mutex_destroy(&g_condvars.lock);
}

/* --- atomics ----------------------------------------------------------- */

static int order_valid(int32_t ord) { return ord >= 0 && ord <= 4; }

static int order_load(int32_t ord) {
  switch (ord) {
  case 0: return __ATOMIC_RELAXED;
  case 1: return __ATOMIC_ACQUIRE;
  case 2: return __ATOMIC_ACQUIRE;
  case 3: return __ATOMIC_ACQUIRE;
  default: return __ATOMIC_SEQ_CST;
  }
}

static int order_store(int32_t ord) {
  switch (ord) {
  case 0: return __ATOMIC_RELAXED;
  case 1: return __ATOMIC_RELAXED;
  case 2: return __ATOMIC_RELEASE;
  case 3: return __ATOMIC_RELEASE;
  default: return __ATOMIC_SEQ_CST;
  }
}

static int order_rmw(int32_t ord) {
  switch (ord) {
  case 0: return __ATOMIC_RELAXED;
  case 1: return __ATOMIC_ACQUIRE;
  case 2: return __ATOMIC_RELEASE;
  case 3: return __ATOMIC_ACQ_REL;
  default: return __ATOMIC_SEQ_CST;
  }
}

static int order_cas_fail(int32_t ord) {
  int mo = order_rmw(ord);
  if (mo == __ATOMIC_RELAXED || mo == __ATOMIC_RELEASE)
    return __ATOMIC_RELAXED;
  return __ATOMIC_ACQUIRE;
}

int64_t anl_sync_atomic_new_u64(uint64_t v) {
  anl_sync_atomic *a = (anl_sync_atomic *)calloc(1u, sizeof(*a));
  if (!a) return 0;
  a->hdr.refs = 1;
  a->val.u64 = v;
  int64_t h = table_insert(&g_atomics, a);
  if (h == 0) atomic_destroy(a);
  return h;
}

int64_t anl_sync_atomic_new_u32(uint32_t v) {
  anl_sync_atomic *a = (anl_sync_atomic *)calloc(1u, sizeof(*a));
  if (!a) return 0;
  a->hdr.refs = 1;
  a->val.u32 = v;
  int64_t h = table_insert(&g_atomics, a);
  if (h == 0) atomic_destroy(a);
  return h;
}

int32_t anl_sync_atomic_free(int64_t h) {
  void *o = table_remove_if(&g_atomics, h, NULL);
  if (!o) return 0;
  obj_release(o, atomic_destroy);
  return 1;
}

uint64_t anl_sync_atomic_load_u64(int64_t h, int32_t ord) {
  if (!order_valid(ord)) return 0;
  anl_sync_atomic *a = (anl_sync_atomic *)table_get(&g_atomics, h);
  if (!a) return 0;
  uint64_t v = __atomic_load_n(&a->val.u64, order_load(ord));
  obj_release(a, atomic_destroy);
  return v;
}

uint32_t anl_sync_atomic_load_u32(int64_t h, int32_t ord) {
  if (!order_valid(ord)) return 0;
  anl_sync_atomic *a = (anl_sync_atomic *)table_get(&g_atomics, h);
  if (!a) return 0;
  uint32_t v = __atomic_load_n(&a->val.u32, order_load(ord));
  obj_release(a, atomic_destroy);
  return v;
}

int32_t anl_sync_atomic_store_u64(int64_t h, uint64_t v, int32_t ord) {
  if (!order_valid(ord)) return 0;
  anl_sync_atomic *a = (anl_sync_atomic *)table_get(&g_atomics, h);
  if (!a) return 0;
  __atomic_store_n(&a->val.u64, v, order_store(ord));
  obj_release(a, atomic_destroy);
  return 1;
}

int32_t anl_sync_atomic_store_u32(int64_t h, uint32_t v, int32_t ord) {
  if (!order_valid(ord)) return 0;
  anl_sync_atomic *a = (anl_sync_atomic *)table_get(&g_atomics, h);
  if (!a) return 0;
  __atomic_store_n(&a->val.u32, v, order_store(ord));
  obj_release(a, atomic_destroy);
  return 1;
}

uint64_t anl_sync_atomic_add_u64(int64_t h, uint64_t d, int32_t ord) {
  if (!order_valid(ord)) return 0;
  anl_sync_atomic *a = (anl_sync_atomic *)table_get(&g_atomics, h);
  if (!a) return 0;
  uint64_t old = __atomic_fetch_add(&a->val.u64, d, order_rmw(ord));
  obj_release(a, atomic_destroy);
  return old;
}

uint64_t anl_sync_atomic_sub_u64(int64_t h, uint64_t d, int32_t ord) {
  if (!order_valid(ord)) return 0;
  anl_sync_atomic *a = (anl_sync_atomic *)table_get(&g_atomics, h);
  if (!a) return 0;
  uint64_t old = __atomic_fetch_sub(&a->val.u64, d, order_rmw(ord));
  obj_release(a, atomic_destroy);
  return old;
}

uint32_t anl_sync_atomic_add_u32(int64_t h, uint32_t d, int32_t ord) {
  if (!order_valid(ord)) return 0;
  anl_sync_atomic *a = (anl_sync_atomic *)table_get(&g_atomics, h);
  if (!a) return 0;
  uint32_t old = __atomic_fetch_add(&a->val.u32, d, order_rmw(ord));
  obj_release(a, atomic_destroy);
  return old;
}

uint32_t anl_sync_atomic_sub_u32(int64_t h, uint32_t d, int32_t ord) {
  if (!order_valid(ord)) return 0;
  anl_sync_atomic *a = (anl_sync_atomic *)table_get(&g_atomics, h);
  if (!a) return 0;
  uint32_t old = __atomic_fetch_sub(&a->val.u32, d, order_rmw(ord));
  obj_release(a, atomic_destroy);
  return old;
}

int32_t anl_sync_atomic_cas_u64(int64_t h, uint64_t exp, uint64_t des,
                                int32_t ord) {
  if (!order_valid(ord)) return 0;
  anl_sync_atomic *a = (anl_sync_atomic *)table_get(&g_atomics, h);
  if (!a) return 0;
  uint64_t expected = exp;
  int ok = __atomic_compare_exchange_n(&a->val.u64, &expected, des, 0,
                                       order_rmw(ord), order_cas_fail(ord));
  obj_release(a, atomic_destroy);
  return ok ? 1 : 0;
}

int32_t anl_sync_atomic_cas_u32(int64_t h, uint32_t exp, uint32_t des,
                                int32_t ord) {
  if (!order_valid(ord)) return 0;
  anl_sync_atomic *a = (anl_sync_atomic *)table_get(&g_atomics, h);
  if (!a) return 0;
  uint32_t expected = exp;
  int ok = __atomic_compare_exchange_n(&a->val.u32, &expected, des, 0,
                                       order_rmw(ord), order_cas_fail(ord));
  obj_release(a, atomic_destroy);
  return ok ? 1 : 0;
}

/* --- mutexes ----------------------------------------------------------- */

int64_t anl_sync_mutex_new(void) {
  anl_sync_mutex *m = (anl_sync_mutex *)calloc(1u, sizeof(*m));
  if (!m) return 0;
  m->hdr.refs = 1;
  pthread_mutexattr_t attr;
  if (pthread_mutexattr_init(&attr) != 0) {
    free(m);
    return 0;
  }
  (void)pthread_mutexattr_settype(&attr, PTHREAD_MUTEX_ERRORCHECK);
  int rc = pthread_mutex_init(&m->pm, &attr);
  pthread_mutexattr_destroy(&attr);
  if (rc != 0) {
    free(m);
    return 0;
  }
  int64_t h = table_insert(&g_mutexes, m);
  if (h == 0) mutex_destroy(m);
  return h;
}

static int mutex_unowned(void *p) {
  anl_sync_mutex *m = (anl_sync_mutex *)p;
  return __atomic_load_n(&m->owner, __ATOMIC_ACQUIRE) == 0;
}

int32_t anl_sync_mutex_free(int64_t h) {
  void *o = table_remove_if(&g_mutexes, h, mutex_unowned);
  if (!o) return 0;
  obj_release(o, mutex_destroy);
  return 1;
}

int32_t anl_sync_mutex_lock(int64_t h) {
  anl_sync_mutex *m = (anl_sync_mutex *)table_get(&g_mutexes, h);
  if (!m) return 0;
  uint64_t me = anl_sync_thread_id();
  int32_t ok = 0;
  int rc = pthread_mutex_trylock(&m->pm);
  if (rc == 0) {
    __atomic_store_n(&m->owner, me, __ATOMIC_RELEASE);
    ok = 1;
  } else if (rc == EBUSY) {
    if (__atomic_load_n(&m->owner, __ATOMIC_ACQUIRE) != me) {
      rc = pthread_mutex_lock(&m->pm);
      if (rc == 0) {
        __atomic_store_n(&m->owner, me, __ATOMIC_RELEASE);
        ok = 1;
      }
    }
  }
  obj_release(m, mutex_destroy);
  return ok;
}

int32_t anl_sync_mutex_try_lock(int64_t h) {
  anl_sync_mutex *m = (anl_sync_mutex *)table_get(&g_mutexes, h);
  if (!m) return 0;
  uint64_t me = anl_sync_thread_id();
  int32_t ok = 0;
  if (pthread_mutex_trylock(&m->pm) == 0) {
    __atomic_store_n(&m->owner, me, __ATOMIC_RELEASE);
    ok = 1;
  }
  obj_release(m, mutex_destroy);
  return ok;
}

int32_t anl_sync_mutex_unlock(int64_t h) {
  anl_sync_mutex *m = (anl_sync_mutex *)table_get(&g_mutexes, h);
  if (!m) return 0;
  uint64_t me = anl_sync_thread_id();
  int32_t ok = 0;
  if (__atomic_load_n(&m->owner, __ATOMIC_ACQUIRE) == me) {
    __atomic_store_n(&m->owner, 0, __ATOMIC_RELEASE);
    if (pthread_mutex_unlock(&m->pm) == 0) {
      ok = 1;
    } else {
      __atomic_store_n(&m->owner, me, __ATOMIC_RELEASE);
    }
  }
  obj_release(m, mutex_destroy);
  return ok;
}

/* --- condvars ---------------------------------------------------------- */

int64_t anl_sync_condvar_new(void) {
  anl_sync_condvar *c = (anl_sync_condvar *)calloc(1u, sizeof(*c));
  if (!c) return 0;
  c->hdr.refs = 1;
  if (pthread_cond_init(&c->pc, NULL) != 0) {
    free(c);
    return 0;
  }
  int64_t h = table_insert(&g_condvars, c);
  if (h == 0) condvar_destroy(c);
  return h;
}

static int condvar_no_waiters(void *p) {
  anl_sync_condvar *c = (anl_sync_condvar *)p;
  return __atomic_load_n(&c->waiters, __ATOMIC_ACQUIRE) == 0u;
}

int32_t anl_sync_condvar_free(int64_t cv) {
  void *o = table_remove_if(&g_condvars, cv, condvar_no_waiters);
  if (!o) return 0;
  obj_release(o, condvar_destroy);
  return 1;
}

int32_t anl_sync_condvar_signal(int64_t cv) {
  anl_sync_condvar *c = (anl_sync_condvar *)table_get(&g_condvars, cv);
  if (!c) return 0;
  int rc = pthread_cond_signal(&c->pc);
  obj_release(c, condvar_destroy);
  return rc == 0 ? 1 : 0;
}

int32_t anl_sync_condvar_broadcast(int64_t cv) {
  anl_sync_condvar *c = (anl_sync_condvar *)table_get(&g_condvars, cv);
  if (!c) return 0;
  int rc = pthread_cond_broadcast(&c->pc);
  obj_release(c, condvar_destroy);
  return rc == 0 ? 1 : 0;
}

int32_t anl_sync_condvar_wait(int64_t cv, int64_t mh) {
  anl_sync_condvar *c = (anl_sync_condvar *)table_get(&g_condvars, cv);
  if (!c) return 0;
  anl_sync_mutex *m = (anl_sync_mutex *)table_get(&g_mutexes, mh);
  if (!m) {
    obj_release(c, condvar_destroy);
    return 0;
  }
  uint64_t me = anl_sync_thread_id();
  if (__atomic_load_n(&m->owner, __ATOMIC_ACQUIRE) != me) {
    obj_release(m, mutex_destroy);
    obj_release(c, condvar_destroy);
    return 0;
  }
  __atomic_add_fetch(&c->waiters, 1u, __ATOMIC_ACQ_REL);
  __atomic_store_n(&m->owner, 0, __ATOMIC_RELEASE);
  int rc = pthread_cond_wait(&c->pc, &m->pm);
  __atomic_store_n(&m->owner, me, __ATOMIC_RELEASE);
  __atomic_sub_fetch(&c->waiters, 1u, __ATOMIC_ACQ_REL);
  obj_release(m, mutex_destroy);
  obj_release(c, condvar_destroy);
  return rc == 0 ? 1 : 0;
}

/* --- thread context ---------------------------------------------------- */

uint64_t anl_sync_thread_id(void) {
  if (g_thread_id != 0) return g_thread_id;
  if (g_have_main_thread && pthread_equal(pthread_self(), g_main_thread)) {
    g_thread_id = 1;
    return g_thread_id;
  }
  pthread_mutex_lock(&g_tid_lock);
  uint64_t id = g_next_tid++;
  if (g_next_tid == 0) g_next_tid = 2;
  pthread_mutex_unlock(&g_tid_lock);
  g_thread_id = id;
  return g_thread_id;
}

uint64_t anl_sync_tls_get(uint32_t slot) {
  if (slot >= ANL_SYNC_TLS_SLOTS) return 0;
  return g_tls_slots[slot];
}

int32_t anl_sync_tls_set(uint32_t slot, uint64_t v) {
  if (slot >= ANL_SYNC_TLS_SLOTS) return 0;
  g_tls_slots[slot] = v;
  return 1;
}
