#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include "anlangc/win_compat.h"
#include "anlangc/eval.h"
#include "anlangc/trap.h"
#include "anlangc/layout.h"

#include "../validate/semantic.h"

#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>
#include <time.h>
#include <errno.h>
#include <math.h>
#include "../../runtime/anl_regex_runtime.h"
#include "../../runtime/anl_zlib_runtime.h"
#include "../../runtime/anl_crypto_runtime.h"
#include "../../runtime/anl_backends.h"
#include "../../runtime/anl_net_runtime.h"
#include "../../runtime/anl_async_runtime.h"
#include "../../runtime/anl_coro_runtime.h"
#include "../../runtime/anl_fs_runtime.h"
#include "../../runtime/anl_tls_runtime.h"
#include "../../runtime/anl_time_runtime.h"
#include "../../runtime/anl_process_runtime.h"
#include "../../runtime/anl_parse_runtime.h"
#include "../../runtime/anl_os_runtime.h"
#include "../../runtime/anl_module_runtime.h"
#include <stdlib.h>
#include <string.h>
#if defined(__unix__) || defined(__APPLE__) || defined(_WIN32)
#ifndef _WIN32
#include <dlfcn.h>
#endif
#include <stdio.h>
#define ANL_EVAL_HAVE_DLOPEN 1
#else
#define ANL_EVAL_HAVE_DLOPEN 0
#endif

__extension__ typedef __int128 anl_i128;
__extension__ typedef unsigned __int128 anl_u128;

#define ANL_EVAL_MAX_STEPS ((size_t)1000000)
#define ANL_EVAL_MAX_DEPTH ((size_t)256)

struct eval_alloc;

typedef struct eval_dyn_slot {
  const anl_sexpr *method;
  const anl_sexpr *symbol;
  bool has_receiver;
} eval_dyn_slot;

typedef struct eval_dyn_vtable {
  const anl_sexpr *trait;
  const anl_sexpr *type_key;
  size_t size;
  size_t align;
  eval_dyn_slot *slots;
  size_t slot_count;
} eval_dyn_vtable;

typedef struct eval_ffi_lib {
  char *name;
  size_t len;
  void *handle;
  struct eval_ffi_lib *next;
} eval_ffi_lib;

struct anl_eval_value {
  anl_sem_type *type;
  bool is_method_value;
  struct eval_alloc *owner_alloc;
  const anl_sexpr *region_name;
  int64_t module_handle;
  /* Exact f32 IEEE-754 bit pattern for ANL_SEM_FLOAT values with bits==32.
     Kept alongside the widened double so slot get/set and bits casts never
     quiet signaling NaNs or alter payload bits through numeric conversion. */
  uint32_t f32_bits;
  union {
    bool boolean;
    uint64_t integer;
    double floating;
    struct {
      anl_eval_value **items;
      size_t count;
    } aggregate;
    struct {
      int variant;
      anl_eval_value **items;
      size_t count;
    } enum_value;
    anl_eval_value **place;
    struct {
      bool ok;
      anl_eval_value *payload;
    } result;
    struct {
      anl_eval_value **place;
      size_t length;
    } slice;
    struct {
      const char *data;
      size_t len;
    } string_value;
    uint8_t vector_value[32];
    void *opaque_ptr;
    const void *callback_entry;
    size_t fn_index;
    struct {
      anl_eval_value *data;
      const anl_sexpr *trait;
      const eval_dyn_vtable *vtable;
    } dyn;
    struct {
      bool dyn;
      bool linear;
      bool consumed;
      bool method_mut;
      int mode; /* 0 static, 1 ref, 2 ref-mut, 3 own, 4 capture-ref */
      size_t slot;
      const anl_sexpr *symbol;
      const anl_sexpr *trait;
      const anl_sexpr *method;
      anl_eval_value *recv;
      anl_eval_value **cell;
    } method;
    struct {
      size_t fn_index;
      anl_eval_value *env;
      bool consumed;
    } closure;
  } as;
};

typedef enum eval_alloc_state {
  EVAL_ALLOC_ALIVE = 0,
  EVAL_ALLOC_FREED,
  EVAL_ALLOC_CLOSED
} eval_alloc_state;

typedef enum eval_alloc_origin {
  EVAL_ORIGIN_FRAME = 0,
  EVAL_ORIGIN_OWN,
  EVAL_ORIGIN_REGION,
  EVAL_ORIGIN_SHARED
} eval_alloc_origin;

typedef struct eval_alloc {
  uint64_t id;
  uint64_t base;
  size_t size;
  size_t align;
  uint64_t generation;
  eval_alloc_state state;
  eval_alloc_origin origin;
  bool external;
  uint8_t *bytes;
  uint8_t *initialized;
  anl_eval_value **root_slot;
  anl_sem_type *root_type;
  const anl_sexpr *region;
  bool backing;
  bool backing_is_vec;
  void *backing_owner;
  struct eval_alloc *next;
} eval_alloc;

typedef struct anl_eval_local {
  const anl_sexpr *name;
  size_t index;
} anl_eval_local;

typedef struct anl_eval_temp {
  const anl_sexpr *name;
  anl_eval_value *value;
} anl_eval_temp;

#define EVAL_SYNC_SLOT_COUNT 256u
#define EVAL_SYNC_TLS_COUNT 64u

typedef struct eval_sync_atomic_slot {
  uint64_t value;
  uint32_t generation;
  bool used;
} eval_sync_atomic_slot;

typedef struct eval_sync_mutex_slot {
  uint64_t owner;
  uint32_t generation;
  bool used;
  bool locked;
} eval_sync_mutex_slot;

typedef struct eval_sync_condvar_slot {
  uint32_t generation;
  bool used;
} eval_sync_condvar_slot;

typedef struct eval_sync_thread_slot {
  uint64_t result;
  uint32_t generation;
  bool used;
} eval_sync_thread_slot;

typedef struct eval_uring_buf {
  int64_t handle;
  uint64_t user_data;
  uint8_t *host;
  size_t len;
  size_t off;
  eval_alloc *alloc;
  int is_read;
  struct eval_uring_buf *next;
} eval_uring_buf;

typedef struct anl_eval_ctx anl_eval_ctx;
typedef struct eval_bytes eval_bytes;

typedef struct anl_eval_frame {
  anl_eval_ctx *eval;
  anl_fn_ctx *fc;
  anl_eval_value **local_values;
  eval_alloc **local_allocs;
  anl_eval_local *locals;
  size_t local_count;
  anl_eval_temp *temps;
  size_t temp_count;
  size_t current_block;
} anl_eval_frame;

struct anl_eval_ctx {
  anl_type_checker *chk;
  anl_arena *arena;
  anl_diag_list *diags;
  bool failed;
  bool oom;
  bool aborted;
  size_t depth;
  size_t steps;
  const anl_fn_entry **fn_table;
  size_t fn_count;
  bool fn_table_ready;
  eval_alloc *allocs;
  uint64_t next_alloc_base;
  uint64_t next_alloc_id;
  bool trap_failed;
  eval_sync_atomic_slot sync_atomics[EVAL_SYNC_SLOT_COUNT];
  eval_sync_mutex_slot sync_mutexes[EVAL_SYNC_SLOT_COUNT];
  eval_sync_condvar_slot sync_condvars[EVAL_SYNC_SLOT_COUNT];
  eval_sync_thread_slot sync_threads[EVAL_SYNC_SLOT_COUNT];
  uint64_t sync_tls[EVAL_SYNC_TLS_COUNT];
  uint64_t sync_thread;
  uint64_t sync_next_thread_id;
  eval_uring_buf *uring_bufs;
  eval_bytes *bytes_live;
  struct eval_mem_cell *mem_cells;
  eval_ffi_lib *ffi_libs;
};

static char g_eval_trap_message[256];
static int g_eval_trap_exit_code = 1;

const char *anl_eval_last_trap_message(void) {
  return g_eval_trap_message[0] != '\0' ? g_eval_trap_message : NULL;
}

int anl_eval_last_trap_exit_code(void) {
  return g_eval_trap_exit_code;
}

static anl_eval_value *eval_trap(anl_eval_ctx *ev, const char *fmt, ...) {
  if (!ev->trap_failed) {
    ev->trap_failed = true;
    ev->failed = true;
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(g_eval_trap_message, sizeof(g_eval_trap_message), fmt, ap);
    va_end(ap);
  } else {
    ev->failed = true;
  }
  return NULL;
}

static anl_eval_value *eval_proven_trap(anl_eval_ctx *ev, const char *text) {
  if (!ev->trap_failed) {
    g_eval_trap_exit_code = ANL_TRAP_EXIT_CODE;
  }
  return eval_trap(ev, "%s", text);
}

static bool ev_fail(anl_eval_ctx *ev, const anl_sexpr *at, anl_diag_code code,
                    const char *message) {
  if (!ev->failed && ev->diags != NULL) {
    anl_diag diag = {.code = code,
                    .rule = "EVAL",
                    .node = (size_t)-1,
                    .span = at != NULL ? at->span : (anl_span){0, 0},
                    .message = message};
    if (!anl_diag_list_push(ev->diags, diag)) {
      ev->oom = true;
    }
  }
  ev->failed = true;
  return false;
}

static void *ev_alloc(anl_eval_ctx *ev, size_t size, size_t align) {
  void *p = anl_arena_alloc(ev->arena, size == 0 ? 1 : size, align);
  if (p == NULL) {
    ev->failed = true;
    ev->oom = true;
  }
  return p;
}

static bool ev_fail_copy(anl_eval_ctx *ev, const anl_sexpr *at,
                         anl_diag_code code, const char *message) {
  const char *msg = message != NULL ? message : "error";
  size_t n = strlen(msg);
  char *copy = (char *)ev_alloc(ev, n + 1u, 1);
  if (copy != NULL) memcpy(copy, msg, n + 1u);
  return ev_fail(ev, at, code, copy != NULL ? copy : "error");
}

static bool is_list(const anl_sexpr *e) {
  return e != NULL && e->kind == ANL_SEXPR_LIST;
}
static bool is_atom(const anl_sexpr *e) {
  return e != NULL && e->kind == ANL_SEXPR_ATOM;
}
static bool atom_is(const anl_sexpr *e, const char *text) {
  if (!is_atom(e)) {
    return false;
  }
  const size_t n = strlen(text);
  return e->as.atom.len == n && memcmp(e->as.atom.data, text, n) == 0;
}
static bool atoms_equal(const anl_sexpr *a, const anl_sexpr *b) {
  return is_atom(a) && is_atom(b) && a->as.atom.len == b->as.atom.len &&
         memcmp(a->as.atom.data, b->as.atom.data, a->as.atom.len) == 0;
}
static bool is_form(const anl_sexpr *e, const char *name) {
  return is_list(e) && e->as.list.len > 0 &&
         atom_is(e->as.list.items[0], name);
}

static const anl_sexpr *find_fn_field(const anl_sexpr *fn, const char *name) {
  if (!is_list(fn)) {
    return NULL;
  }
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    if (is_form(fn->as.list.items[i], name)) {
      return fn->as.list.items[i];
    }
  }
  return NULL;
}
static bool is_temp_atom(const anl_sexpr *e) {
  if (!is_atom(e) || e->as.atom.len < 2 || e->as.atom.data[0] != '%') {
    return false;
  }
  for (size_t i = 1; i < e->as.atom.len; ++i) {
    if (e->as.atom.data[i] < '0' || e->as.atom.data[i] > '9') {
      return false;
    }
  }
  return true;
}

static anl_sem_type *rt_type_new(anl_eval_ctx *ev, anl_sem_kind kind) {
  anl_sem_type *t = (anl_sem_type *)ev_alloc(ev, sizeof(anl_sem_type),
                                           _Alignof(anl_sem_type));
  if (t != NULL) {
    memset(t, 0, sizeof(*t));
    t->kind = kind;
  }
  return t;
}
static const char *const *g_eval_cmd_args = NULL;
static int g_eval_cmd_argc = 0;

void anl_eval_set_command_args(int count, const char *const *args) {
  g_eval_cmd_argc = count > 0 ? count : 0;
  g_eval_cmd_args = args;
}

static anl_sem_type *rt_type_basic(anl_eval_ctx *ev, anl_sem_kind kind,
                                  unsigned bits, bool is_signed) {
  anl_sem_type *t = rt_type_new(ev, kind);
  if (t != NULL) {
    t->bits = bits;
    t->is_signed = is_signed;
  }
  return t;
}
static anl_sem_type *rt_type_wrapped(anl_eval_ctx *ev, anl_sem_kind kind,
                                    anl_sem_type *inner) {
  anl_sem_type *t = rt_type_new(ev, kind);
  if (t != NULL) {
    t->inner = inner;
  }
  return t;
}
static anl_sem_type *rt_type_dyn(anl_eval_ctx *ev, const anl_sexpr *trait) {
  anl_sem_type *t = rt_type_new(ev, ANL_SEM_DYN);
  if (t != NULL) {
    t->dyn_trait = trait;
  }
  return t;
}
static anl_sem_type *rt_type_region_ref(anl_eval_ctx *ev, anl_sem_kind kind,
                                       const anl_sexpr *region,
                                       anl_sem_type *inner) {
  anl_sem_type *t = rt_type_new(ev, kind);
  if (t != NULL) {
    t->region = region;
    t->inner = inner;
  }
  return t;
}

static anl_eval_value *val_new(anl_eval_ctx *ev, anl_sem_type *type) {
  anl_eval_value *v = (anl_eval_value *)ev_alloc(ev, sizeof(anl_eval_value),
                                               _Alignof(anl_eval_value));
  if (v != NULL) {
    memset(v, 0, sizeof(*v));
    v->type = type;
  }
  return v;
}

static anl_eval_value *val_unit(anl_eval_ctx *ev) {
  anl_sem_type *t = rt_type_basic(ev, ANL_SEM_UNIT, 0, false);
  return val_new(ev, t);
}
static anl_eval_value *val_string(anl_eval_ctx *ev, const char *data, size_t len) {
  anl_sem_type *t = rt_type_basic(ev, ANL_SEM_STRING, 0, false);
  anl_eval_value *v = val_new(ev, t);
  if (v != NULL) {
    v->as.string_value.data = data;
    v->as.string_value.len = len;
  }
  return v;
}
static anl_eval_value *val_tls_runtime_buf(anl_eval_ctx *ev, const anl_sexpr *form,
                                           unsigned char *buf, long len) {
  if (buf == NULL || len <= 0) {
    if (buf != NULL) anl_tls_free_buf(buf, len);
    char *empty = (char *)ev_alloc(ev, 1u, 1);
    if (empty == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    return val_string(ev, empty, 0u);
  }
  char *copy = (char *)ev_alloc(ev, (size_t)len, 1);
  if (copy == NULL) {
    anl_tls_free_buf(buf, len);
    ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory");
    return NULL;
  }
  memcpy(copy, buf, (size_t)len);
  anl_tls_free_buf(buf, len);
  return val_string(ev, copy, (size_t)len);
}
static anl_eval_value *val_vector(anl_eval_ctx *ev, const uint8_t *bytes,
                                 unsigned bits) {
  anl_sem_type *t = rt_type_basic(ev, ANL_SEM_VECTOR, bits, false);
  anl_eval_value *v = val_new(ev, t);
  if (v != NULL) {
    memcpy(v->as.vector_value, bytes, bits == 256u ? 32u : 16u);
  }
  return v;
}
static size_t vector_byte_width(const anl_eval_value *v) {
  if (v == NULL || v->type->kind != ANL_SEM_VECTOR) return 0u;
  if (v->type->bits == 128u) return 16u;
  if (v->type->bits == 256u) return 32u;
  return 0u;
}
static anl_eval_value *val_bool(anl_eval_ctx *ev, bool b) {
  anl_sem_type *t = rt_type_basic(ev, ANL_SEM_BOOL, 0, false);
  anl_eval_value *v = val_new(ev, t);
  if (v != NULL) {
    v->as.boolean = b;
  }
  return v;
}
static uint64_t int_mask(unsigned bits) {
  return bits >= 64 ? UINT64_MAX : (((uint64_t)1 << bits) - 1u);
}
static anl_eval_value *val_int(anl_eval_ctx *ev, anl_sem_type *type,
                              uint64_t raw) {
  anl_eval_value *v = val_new(ev, type);
  if (v != NULL) {
    v->as.integer = raw & int_mask(type->bits);
  }
  return v;
}
static anl_eval_value *val_float(anl_eval_ctx *ev, anl_sem_type *type,
                                double f) {
  anl_eval_value *v = val_new(ev, type);
  if (v != NULL) {
    if (type != NULL && type->kind == ANL_SEM_FLOAT && type->bits == 32u) {
      float ff = (float)f;
      uint32_t bits = 0;
      memcpy(&bits, &ff, sizeof(bits));
      v->f32_bits = bits;
      v->as.floating = (double)ff;
    } else {
      v->as.floating = f;
    }
  }
  return v;
}
static anl_eval_value *val_float32_bits(anl_eval_ctx *ev, anl_sem_type *type,
                                       uint32_t bits) {
  anl_eval_value *v = val_new(ev, type);
  if (v != NULL) {
    v->f32_bits = bits;
    float ff = 0.0f;
    memcpy(&ff, &bits, sizeof(ff));
    v->as.floating = (double)ff;
  }
  return v;
}
static anl_eval_value *val_i64(anl_eval_ctx *ev, int64_t x) {
  return val_int(ev, rt_type_basic(ev, ANL_SEM_INT, 64, true), (uint64_t)x);
}

static anl_eval_value *val_i64_keep_errno(anl_eval_ctx *ev, int64_t x) {
  const int saved = errno;
  anl_eval_value *v = val_i64(ev, x);
  errno = saved;
  return v;
}
static anl_eval_value *val_bool_keep_errno(anl_eval_ctx *ev, bool b) {
  const int saved = errno;
  anl_eval_value *v = val_bool(ev, b);
  errno = saved;
  return v;
}
static anl_eval_value *val_string_keep_errno(anl_eval_ctx *ev,
                                             const char *data, size_t len) {
  const int saved = errno;
  anl_eval_value *v = val_string(ev, data, len);
  errno = saved;
  return v;
}

typedef struct eval_pin_ref {
  const char *data;
  size_t len;
} eval_pin_ref;

typedef struct eval_vec_u32 {
  uint32_t *data;
  size_t len;
  size_t cap;
} eval_vec_u32;
struct eval_bytes {
  unsigned char *data;
  size_t len;
  size_t cap;
  eval_bytes *live_next;
};

static void eval_bytes_register_live(anl_eval_ctx *ev, eval_bytes *v) {
  v->live_next = ev->bytes_live;
  ev->bytes_live = v;
}

static void eval_bytes_unregister_live(anl_eval_ctx *ev, eval_bytes *v) {
  eval_bytes **pp = &ev->bytes_live;
  while (*pp != NULL) {
    if (*pp == v) {
      *pp = v->live_next;
      v->live_next = NULL;
      return;
    }
    pp = &(*pp)->live_next;
  }
}

static eval_bytes *eval_bytes_find_live(anl_eval_ctx *ev, intptr_t hraw) {
  if (hraw <= 0) return NULL;
  for (eval_bytes *p = ev->bytes_live; p != NULL; p = p->live_next) {
    if ((intptr_t)p == hraw) return p;
  }
  return NULL;
}

struct eval_mem_cell {
  anl_eval_value **slot;
  eval_bytes *owner;
  size_t offset;
  size_t width;
  anl_sem_type *type;
  struct eval_mem_cell *next;
};

static struct eval_mem_cell *eval_mem_cell_lookup(anl_eval_ctx *ev,
                                                  anl_eval_value **slot) {
  for (struct eval_mem_cell *c = ev->mem_cells; c != NULL; c = c->next) {
    if (c->slot == slot) {
      return c;
    }
  }
  return NULL;
}

static bool eval_mem_cell_refresh(anl_eval_ctx *ev,
                                  struct eval_mem_cell *cell) {
  if (cell == NULL || cell->owner == NULL ||
      eval_bytes_find_live(ev, (intptr_t)cell->owner) != cell->owner) {
    return false;
  }
  if (cell->offset > cell->owner->len ||
      cell->width > cell->owner->len - cell->offset) {
    return false;
  }
  uint64_t value = 0;
  for (size_t i = 0; i < cell->width; ++i) {
    value |= (uint64_t)cell->owner->data[cell->offset + i] << (8u * i);
  }
  anl_eval_value *nv = val_new(ev, cell->type);
  if (nv == NULL) {
    return false;
  }
  nv->as.integer = value & int_mask(cell->type->bits);
  *cell->slot = nv;
  return true;
}

static bool eval_mem_cell_store(anl_eval_ctx *ev, struct eval_mem_cell *cell,
                                const anl_eval_value *value) {
  if (cell == NULL || cell->owner == NULL || value == NULL ||
      eval_bytes_find_live(ev, (intptr_t)cell->owner) != cell->owner) {
    return false;
  }
  if (cell->offset > cell->owner->len ||
      cell->width > cell->owner->len - cell->offset) {
    return false;
  }
  uint64_t raw = value->as.integer;
  for (size_t i = 0; i < cell->width; ++i) {
    cell->owner->data[cell->offset + i] =
        (unsigned char)((raw >> (8u * i)) & 0xffu);
  }
  return true;
}

static bool eval_bytes_room(eval_bytes *v, size_t add) {
  if (v == NULL) return false;
  if (add > (size_t)-1 - v->len) return false;
  size_t need = v->len + add;
  if (need <= v->cap) return true;
  size_t nc = v->cap ? v->cap : 4u;
  while (nc < need) {
    if (nc > (size_t)-1 / 2u) { nc = need; break; }
    nc *= 2u;
  }
  if (nc < need) nc = need;
  unsigned char *nd = (unsigned char *)realloc(v->data, nc);
  if (nd == NULL) return false;
  v->data = nd; v->cap = nc;
  return true;
}

static anl_eval_value *val_u32(anl_eval_ctx *ev, uint32_t x) {
  return val_int(ev, rt_type_basic(ev, ANL_SEM_INT, 32, false), x);
}

static anl_eval_value *val_u64(anl_eval_ctx *ev, uint64_t x) {
  return val_int(ev, rt_type_basic(ev, ANL_SEM_INT, 64, false), x);
}

static char *eval_cstr(anl_eval_ctx *ev, const char *s, size_t n) {
  char *p = (char *)ev_alloc(ev, n + 1u, 1);
  if (p == NULL) return NULL;
  if (n > 0) memcpy(p, s, n);
  p[n] = '\0';
  return p;
}
static int64_t raw_signed(uint64_t raw, unsigned bits) {
  raw &= int_mask(bits);
  if (bits < 64 && (raw & ((uint64_t)1 << (bits - 1u))) != 0) {
    raw |= ~int_mask(bits);
  }
  return (int64_t)raw;
}

static int eval_coro_type_code(const anl_sexpr *t) {
  if (!is_atom(t)) return -1;
  if (atom_is(t, "i8")) return 0;
  if (atom_is(t, "u8")) return 1;
  if (atom_is(t, "bool")) return 2;
  if (atom_is(t, "i16")) return 3;
  if (atom_is(t, "u16")) return 4;
  if (atom_is(t, "i32")) return 5;
  if (atom_is(t, "u32")) return 6;
  if (atom_is(t, "i64")) return 7;
  if (atom_is(t, "u64")) return 8;
  if (atom_is(t, "f32")) return 9;
  if (atom_is(t, "f64")) return 10;
  return -1;
}

static bool eval_resolve_type(anl_eval_ctx *ev, const anl_sexpr *expr,
                              anl_sem_type **out) {
  *out = NULL;
  if (is_list(expr) && expr->as.list.len >= 4u &&
      is_atom(expr->as.list.items[0]) &&
      atom_is(expr->as.list.items[0], "assoc-type")) {
    return ev_fail(ev, expr, ANL_DIAG_TYPE_INVALID,
                   "unresolved associated type projection");
  }
  if (!anl_check_resolve_unscoped_type(ev->chk, expr, out)) {
    ev->failed = true;
    return false;
  }
  return true;
}

static size_t eval_align_up(size_t value, size_t align) {
  if (align <= 1u) {
    return value;
  }
  size_t rem = value % align;
  if (rem == 0u) {
    return value;
  }
  if (value > (size_t)-1 - (align - rem)) {
    return (size_t)-1;
  }
  return value + (align - rem);
}

static bool eval_type_size_align(anl_eval_ctx *ev, const anl_sem_type *type,
                                 size_t *size, size_t *align);
static bool eval_enum_layout(anl_eval_ctx *ev, const anl_named_type *named,
                             size_t *size, size_t *align) {
  if (named == NULL || named->kind != ANL_NAMED_ENUM ||
      named->decl == NULL) {
    return false;
  }
  const anl_sexpr *decl = named->decl;
  size_t max_payload = 0;
  size_t max_align = 4;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *v = decl->as.list.items[i];
    if (!is_form(v, "variant")) continue;
    size_t off = 0;
    for (size_t j = 2; j < v->as.list.len; ++j) {
      const anl_sexpr *f = v->as.list.items[j];
      if (!is_form(f, "field") || f->as.list.len != 3) continue;
      anl_sem_type *ft = NULL;
      if (!eval_resolve_type(ev, f->as.list.items[2], &ft) || ft == NULL) {
        return false;
      }
      size_t fs = 0, fa = 1;
      if (!eval_type_size_align(ev, ft, &fs, &fa)) return false;
      off = eval_align_up(off, fa);
      if (off > (size_t)-1 - fs) return false;
      off += fs;
      if (fa > max_align) max_align = fa;
    }
    if (off > max_payload) max_payload = off;
  }
  size_t po = eval_align_up(4, max_align);
  if (po > (size_t)-1 - max_payload) return false;
  *align = max_align;
  *size = eval_align_up(po + max_payload, max_align);
  return true;
}

static bool eval_type_size_align(anl_eval_ctx *ev, const anl_sem_type *type,
                                 size_t *size, size_t *align) {
  if (type == NULL) {
    return false;
  }
  switch (type->kind) {
    case ANL_SEM_UNIT:
    case ANL_SEM_BOOL:
      *size = 1;
      *align = 1;
      return true;
    case ANL_SEM_STRING:
    case ANL_SEM_SLICE:
    case ANL_SEM_SLICE_MUT:
    case ANL_SEM_DYN:
      *size = 16;
      *align = 8;
      return true;
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
    case ANL_SEM_REF:
    case ANL_SEM_REF_MUT:
    case ANL_SEM_LIBRARY:
    case ANL_SEM_EXTERN_FN:
    case ANL_SEM_FN:
    case ANL_SEM_CALLBACK_FN:
    case ANL_SEM_REGION_TOKEN:
    case ANL_SEM_CLOSURE:
    case ANL_SEM_CAPTURE_ENV:
      *size = 8;
      *align = 8;
      return true;
    case ANL_SEM_VECTOR:
      if (type->bits == 128u || type->bits == 256u) {
        *size = type->bits / 8u;
        *align = *size;
        return true;
      }
      return false;
    case ANL_SEM_RESULT: {
      size_t es = 0, ea = 1;
      if (!eval_type_size_align(ev, type->inner, &es, &ea)) return false;
      if (ea < 1) ea = 1;
      size_t off = eval_align_up(1, ea);
      if (off > (size_t)-1 - es) return false;
      *align = ea;
      *size = eval_align_up(off + es, ea);
      return true;
    }
    case ANL_SEM_INT:
      if (type->bits == 8u || type->bits == 16u || type->bits == 32u ||
          type->bits == 64u) {
        *size = type->bits / 8u;
        *align = type->bits / 8u;
        return true;
      }
      return false;
    case ANL_SEM_FLOAT:
      if (type->bits == 32u) {
        *size = 4;
        *align = 4;
        return true;
      }
      if (type->bits == 64u) {
        *size = 8;
        *align = 8;
        return true;
      }
      return false;
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      *size = 8;
      *align = 8;
      return true;
    case ANL_SEM_ARRAY: {
      size_t es = 0;
      size_t ea = 1;
      if (!eval_type_size_align(ev, type->element, &es, &ea) ||
          type->length == 0u ||
          (es != 0u && type->length > (size_t)-1 / es)) {
        return false;
      }
      *size = es * type->length;
      *align = ea;
      return true;
    }
    case ANL_SEM_NAMED: {
      if (type->named == NULL) {
        return false;
      }
      if (type->named->kind == ANL_NAMED_ENUM) {
        return eval_enum_layout(ev, type->named, size, align);
      }
      if (type->named->kind != ANL_NAMED_STRUCT || !is_atom(type->named->name)) {
        return false;
      }
      if (anl_layout_storage_size_align(ev->chk->module->types,
                                        type->named->name, size, align)) {
        return true;
      }
      size_t off = 0;
      size_t max_align = 1;
      bool any = false;
      const anl_sexpr *decl = type->named->decl;
      if (decl == NULL) return false;
      for (size_t i = 3; i < decl->as.list.len; ++i) {
        const anl_sexpr *field = decl->as.list.items[i];
        if (!is_form(field, "field") || field->as.list.len != 3) continue;
        anl_sem_type *ftype = NULL;
        if (!eval_resolve_type(ev, field->as.list.items[2], &ftype) ||
            ftype == NULL) {
          return false;
        }
        size_t fs = 0, fa = 1;
        if (!eval_type_size_align(ev, ftype, &fs, &fa)) return false;
        off = eval_align_up(off, fa);
        if (off > (size_t)-1 - fs) return false;
        off += fs;
        if (fa > max_align) max_align = fa;
        any = true;
      }
      if (!any) return false;
      *align = max_align;
      *size = eval_align_up(off, max_align);
      return true;
    }
    default:
      return false;
  }
}

static bool eval_struct_field_count(const anl_sexpr *decl, size_t *count) {
  size_t n = 0;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (is_form(field, "field") && field->as.list.len == 3) {
      n += 1;
    }
  }
  *count = n;
  return true;
}

static bool eval_struct_field_info(anl_eval_ctx *ev,
                                   const anl_sem_type *type,
                                   size_t want_index, size_t *out_offset,
                                   const anl_sexpr **out_name,
                                   anl_sem_type **out_type) {
  if (type == NULL || type->kind != ANL_SEM_NAMED || type->named == NULL ||
      type->named->kind != ANL_NAMED_STRUCT) {
    return false;
  }
  const anl_named_type *named = type->named;
  const anl_sexpr *decl = named->decl;
  anl_repr_kind repr = ANL_REPR_NONE;
  if (!anl_layout_decl_repr(decl, &repr)) {
    return false;
  }
  size_t index = 0;
  size_t cur = 0;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (!is_form(field, "field") || field->as.list.len != 3) {
      continue;
    }
    anl_sem_type *ftype = NULL;
    if (!eval_resolve_type(ev, field->as.list.items[2], &ftype) ||
        ftype == NULL) {
      return false;
    }
    size_t fsize = 0;
    size_t falign = 1;
    if (!eval_type_size_align(ev, ftype, &fsize, &falign)) {
      return false;
    }
    size_t offset = 0;
    if (repr != ANL_REPR_NONE) {
      if (!is_atom(named->name) ||
          !anl_layout_field_offset(ev->chk->module->types, named->name,
                                   field->as.list.items[1], &offset, NULL)) {
        return false;
      }
    } else {
      cur = eval_align_up(cur, falign);
      offset = cur;
    }
    if (index == want_index) {
      if (out_offset != NULL) {
        *out_offset = offset;
      }
      if (out_name != NULL) {
        *out_name = field->as.list.items[1];
      }
      if (out_type != NULL) {
        *out_type = ftype;
      }
      return true;
    }
    if (cur > (size_t)-1 - fsize) {
      return false;
    }
    cur += fsize;
    index += 1;
  }
  return false;
}

static bool eval_struct_field_index(anl_eval_ctx *ev,
                                    const anl_sem_type *type,
                                    const anl_sexpr *field_name,
                                    size_t *out_index) {
  if (type == NULL || type->kind != ANL_SEM_NAMED || type->named == NULL ||
      type->named->kind != ANL_NAMED_STRUCT) {
    return false;
  }
  const anl_sexpr *decl = type->named->decl;
  size_t index = 0;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (!is_form(field, "field") || field->as.list.len != 3) {
      continue;
    }
    if (atoms_equal(field->as.list.items[1], field_name)) {
      *out_index = index;
      return true;
    }
    index += 1;
  }
  (void)ev;
  return false;
}

static eval_alloc *eval_alloc_new(anl_eval_ctx *ev, size_t size, size_t align,
                                  eval_alloc_origin origin) {
  eval_alloc *a = (eval_alloc *)ev_alloc(ev, sizeof(eval_alloc),
                                         _Alignof(eval_alloc));
  if (a == NULL) {
    return NULL;
  }
  memset(a, 0, sizeof(*a));
  if (size == 0u) {
    size = 1u;
  }
  if (align == 0u) {
    align = 1u;
  }
  if (ev->next_alloc_base == 0u) {
    ev->next_alloc_base = 0x10000u;
  }
  const size_t base_align = align < 16u ? 16u : align;
  uint64_t base = (uint64_t)eval_align_up((size_t)ev->next_alloc_base,
                                         base_align);
  if (base > (uint64_t)INT64_MAX ||
      (uint64_t)size > (uint64_t)INT64_MAX - base) {
    ev_fail(ev, NULL, ANL_DIAG_E_CONTROL_FLOW,
            "simulated address space exhausted");
    return NULL;
  }
  uint8_t *bytes = (uint8_t *)ev_alloc(ev, size, 1);
  uint8_t *init = (uint8_t *)ev_alloc(ev, (size + 7u) / 8u, 1);
  if (bytes == NULL || init == NULL) {
    return NULL;
  }
  memset(bytes, 0, size);
  memset(init, 0, (size + 7u) / 8u);
  ev->next_alloc_id += 1u;
  a->id = ev->next_alloc_id;
  a->base = base;
  a->size = size;
  a->align = align;
  a->generation = a->id;
  a->state = EVAL_ALLOC_ALIVE;
  a->origin = origin;
  a->bytes = bytes;
  a->initialized = init;
  a->next = ev->allocs;
  ev->allocs = a;
  ev->next_alloc_base = base + (uint64_t)size + 16u;
  if (ev->next_alloc_base > (uint64_t)INT64_MAX) {
    ev->next_alloc_base = (uint64_t)INT64_MAX;
  }
  return a;
}

static bool eval_alloc_init_get(const eval_alloc *a, size_t off) {
  if (a == NULL || off >= a->size) {
    return false;
  }
  return (a->initialized[off / 8u] & (uint8_t)(1u << (off % 8u))) != 0u;
}

static void eval_alloc_init_mark(eval_alloc *a, size_t off, size_t count) {
  if (a == NULL) {
    return;
  }
  for (size_t i = 0; i < count && off + i < a->size; ++i) {
    size_t pos = off + i;
    a->initialized[pos / 8u] |= (uint8_t)(1u << (pos % 8u));
  }
}

static void eval_backing_owner_view(const eval_alloc *a, uint8_t **data,
                                    size_t *used, size_t *total) {
  if (a->backing_is_vec) {
    eval_vec_u32 *v = (eval_vec_u32 *)a->backing_owner;
    *data = v != NULL ? (uint8_t *)v->data : NULL;
    *used = v != NULL ? v->len * sizeof(uint32_t) : 0u;
    *total = v != NULL ? v->cap * sizeof(uint32_t) : 0u;
  } else {
    eval_bytes *v = (eval_bytes *)a->backing_owner;
    *data = v != NULL ? v->data : NULL;
    *used = v != NULL ? v->len : 0u;
    *total = v != NULL ? v->cap : 0u;
  }
}

/* Keep a simulated allocation that aliases a vec/bytes buffer in sync with
 * the backing buffer's current pointer, capacity and initialized prefix. */
static void eval_backing_sync(anl_eval_ctx *ev, eval_alloc *a) {
  if (a == NULL || !a->backing || a->state != EVAL_ALLOC_ALIVE) {
    return;
  }
  uint8_t *cur = NULL;
  size_t used = 0;
  size_t total = 0;
  eval_backing_owner_view(a, &cur, &used, &total);
  if (cur != a->bytes) {
    a->state = EVAL_ALLOC_FREED;
    return;
  }
  if (total != a->size) {
    const size_t ninit = (total + 7u) / 8u;
    uint8_t *init = (uint8_t *)ev_alloc(ev, ninit > 0u ? ninit : 1u, 1);
    if (init == NULL) {
      return;
    }
    memset(init, 0, ninit > 0u ? ninit : 1u);
    const size_t oldinit = (a->size + 7u) / 8u;
    const size_t copy = oldinit < ninit ? oldinit : ninit;
    if (a->initialized != NULL && copy > 0u) {
      memcpy(init, a->initialized, copy);
    }
    a->initialized = init;
    a->size = total;
  }
  if (used > a->size) {
    used = a->size;
  }
  eval_alloc_init_mark(a, 0, used);
  (void)ev;
}

static eval_alloc *eval_backing_attach(anl_eval_ctx *ev, void *owner,
                                       bool is_vec, uint8_t *data,
                                       size_t total) {
  for (eval_alloc *a = ev->allocs; a != NULL; a = a->next) {
    if (!a->backing || a->backing_owner != owner ||
        a->backing_is_vec != is_vec) {
      continue;
    }
    if (a->state != EVAL_ALLOC_ALIVE) {
      continue;
    }
    if (a->bytes == data) {
      eval_backing_sync(ev, a);
      return ev->failed ? NULL : a;
    }
    a->state = EVAL_ALLOC_FREED;
  }
  if (ev->next_alloc_base == 0u) {
    ev->next_alloc_base = 0x10000u;
  }
  const size_t span = total > 0u ? total : 1u;
  const size_t base_align = 16u;
  uint64_t base = (uint64_t)eval_align_up((size_t)ev->next_alloc_base,
                                         base_align);
  if (base > (uint64_t)INT64_MAX ||
      (uint64_t)span > (uint64_t)INT64_MAX - base) {
    ev_fail(ev, NULL, ANL_DIAG_E_CONTROL_FLOW,
            "simulated address space exhausted");
    return NULL;
  }
  const size_t ninit = (total + 7u) / 8u;
  eval_alloc *a = (eval_alloc *)ev_alloc(ev, sizeof(eval_alloc),
                                         _Alignof(eval_alloc));
  uint8_t *init = (uint8_t *)ev_alloc(ev, ninit > 0u ? ninit : 1u, 1);
  if (a == NULL || init == NULL) {
    return NULL;
  }
  memset(a, 0, sizeof(*a));
  memset(init, 0, ninit > 0u ? ninit : 1u);
  ev->next_alloc_id += 1u;
  a->id = ev->next_alloc_id;
  a->base = base;
  a->size = total;
  a->align = is_vec ? 4u : 1u;
  a->generation = a->id;
  a->state = EVAL_ALLOC_ALIVE;
  a->origin = EVAL_ORIGIN_OWN;
  a->bytes = data;
  a->initialized = init;
  a->backing = true;
  a->backing_is_vec = is_vec;
  a->backing_owner = owner;
  a->next = ev->allocs;
  ev->allocs = a;
  ev->next_alloc_base = base + (uint64_t)span + 16u;
  if (ev->next_alloc_base > (uint64_t)INT64_MAX) {
    ev->next_alloc_base = (uint64_t)INT64_MAX;
  }
  eval_backing_sync(ev, a);
  return ev->failed ? NULL : a;
}

static void eval_backing_detach(anl_eval_ctx *ev, void *owner, bool is_vec) {
  for (eval_alloc *a = ev->allocs; a != NULL; a = a->next) {
    if (a->backing && a->backing_owner == owner &&
        a->backing_is_vec == is_vec && a->state == EVAL_ALLOC_ALIVE) {
      a->state = EVAL_ALLOC_FREED;
    }
  }
}

static eval_alloc *eval_alloc_find(anl_eval_ctx *ev, uint64_t addr,
                                   size_t *out_offset) {
  for (eval_alloc *a = ev->allocs; a != NULL; a = a->next) {
    if (addr >= a->base && addr - a->base <= (uint64_t)a->size) {
      if (out_offset != NULL) {
        *out_offset = (size_t)(addr - a->base);
      }
      return a;
    }
  }
  return NULL;
}

#define EVAL_RAW_BYTES_MAX (1ull << 48)

static eval_alloc *eval_raw_span(anl_eval_ctx *ev, uint64_t addr, uint64_t len,
                                 bool for_write, size_t *out_offset) {
  if (addr == 0u) {
    return NULL;
  }
  size_t off = 0;
  eval_alloc *a = eval_alloc_find(ev, addr, &off);
  if (a == NULL) {
    return NULL;
  }
  if (a->backing) {
    eval_backing_sync(ev, a);
    if (ev->failed) {
      return NULL;
    }
  }
  if (a->state != EVAL_ALLOC_ALIVE) {
    return NULL;
  }
  if (off > a->size || len > (uint64_t)a->size - (uint64_t)off) {
    return NULL;
  }
  if (!for_write) {
    for (uint64_t i = 0; i < len; ++i) {
      if (!eval_alloc_init_get(a, off + (size_t)i)) {
        return NULL;
      }
    }
  }
  *out_offset = off;
  return a;
}

static uint64_t eval_uring_prep_buf(anl_eval_ctx *ev, uint64_t sim_addr,
                                    uint32_t len, int is_read,
                                    eval_uring_buf **entry_out) {
  *entry_out = NULL;
  if (sim_addr == 0u || len == 0u || len > 16u * 1024u * 1024u) return sim_addr;
  size_t off = 0u;
  eval_alloc *a = eval_alloc_find(ev, sim_addr, &off);
  if (a == NULL || a->state != EVAL_ALLOC_ALIVE || a->external ||
      off > a->size || (size_t)len > a->size - off) {
    return sim_addr;
  }
  uint8_t *host = (uint8_t *)malloc((size_t)len);
  eval_uring_buf *b = (eval_uring_buf *)malloc(sizeof *b);
  if (host == NULL || b == NULL) {
    free(host);
    free(b);
    return sim_addr;
  }
  if (is_read) {
    memset(host, 0, (size_t)len);
  } else {
    memcpy(host, a->bytes + off, (size_t)len);
  }
  b->handle = 0;
  b->user_data = 0u;
  b->host = host;
  b->len = (size_t)len;
  b->off = off;
  b->alloc = a;
  b->is_read = is_read;
  b->next = NULL;
  *entry_out = b;
  return (uint64_t)(uintptr_t)host;
}

static void eval_uring_free_handle(anl_eval_ctx *ev, int64_t handle) {
  eval_uring_buf **pp = &ev->uring_bufs;
  while (*pp != NULL) {
    eval_uring_buf *b = *pp;
    if (b->handle == handle) {
      *pp = b->next;
      free(b->host);
      free(b);
    } else {
      pp = &b->next;
    }
  }
}

static eval_alloc *eval_alloc_register_external(anl_eval_ctx *ev,
                                                uint64_t base, size_t size) {
  eval_alloc *a = (eval_alloc *)ev_alloc(ev, sizeof(eval_alloc),
                                         _Alignof(eval_alloc));
  if (a == NULL) {
    return NULL;
  }
  memset(a, 0, sizeof(*a));
  if (size == 0u) {
    size = 1u;
  }
  size_t init_bytes = (size + 7u) / 8u;
  uint8_t *init = (uint8_t *)ev_alloc(ev, init_bytes, 1);
  if (init == NULL) {
    return NULL;
  }
  memset(init, 0xff, init_bytes);
  ev->next_alloc_id += 1u;
  a->id = ev->next_alloc_id;
  a->base = base;
  a->size = size;
  a->align = 8u;
  a->generation = a->id;
  a->state = EVAL_ALLOC_ALIVE;
  a->origin = EVAL_ORIGIN_SHARED;
  a->external = true;
  a->bytes = (uint8_t *)(uintptr_t)base;
  a->initialized = init;
  a->next = ev->allocs;
  ev->allocs = a;
  return a;
}

static uint64_t eval_externalize_args(anl_eval_ctx *ev, uint64_t addr,
                                      size_t need, uint8_t **tmp_out,
                                      eval_alloc **alloc_out,
                                      size_t *off_out) {
  if (tmp_out != NULL) *tmp_out = NULL;
  if (alloc_out != NULL) *alloc_out = NULL;
  if (off_out != NULL) *off_out = 0;
  if (addr == 0) {
    return 0;
  }
  size_t off = 0;
  eval_alloc *a = eval_alloc_find(ev, addr, &off);
  if (a == NULL || a->state != EVAL_ALLOC_ALIVE || a->external) {
    return addr;
  }
  if (off > a->size || need > a->size - off) {
    return addr;
  }
  uint8_t *tmp = (uint8_t *)ev_alloc(ev, need, 16);
  if (tmp == NULL) {
    return addr;
  }
  memcpy(tmp, a->bytes + off, need);
  if (tmp_out != NULL) *tmp_out = tmp;
  if (alloc_out != NULL) *alloc_out = a;
  if (off_out != NULL) *off_out = off;
  return (uint64_t)(uintptr_t)tmp;
}

static void eval_write_le(uint8_t *p, uint64_t value, size_t width) {
  for (size_t i = 0; i < width; ++i) {
    p[i] = (uint8_t)((value >> (8u * i)) & 0xffu);
  }
}

static uint64_t eval_read_le(const uint8_t *p, size_t width) {
  uint64_t value = 0;
  for (size_t i = 0; i < width; ++i) {
    value |= (uint64_t)p[i] << (8u * i);
  }
  return value;
}

static bool eval_scalar_width(const anl_sem_type *type, size_t *width) {
  if (type == NULL) {
    return false;
  }
  switch (type->kind) {
    case ANL_SEM_BOOL:
      *width = 1;
      return true;
    case ANL_SEM_INT:
      if (type->bits == 8u || type->bits == 16u || type->bits == 32u ||
          type->bits == 64u) {
        *width = type->bits / 8u;
        return true;
      }
      return false;
    case ANL_SEM_FLOAT:
      if (type->bits == 32u || type->bits == 64u) {
        *width = type->bits / 8u;
        return true;
      }
      return false;
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      *width = 8;
      return true;
    default:
      return false;
  }
}

static bool eval_serialize_scalar(anl_eval_ctx *ev, eval_alloc *a,
                                  size_t off, const anl_sem_type *type,
                                  const anl_eval_value *value) {
  size_t width = 0;
  if (value == NULL || !eval_scalar_width(type, &width) ||
      off > a->size || width > a->size - off) {
    return false;
  }
  uint8_t *dst = a->bytes + off;
  if (type->kind == ANL_SEM_BOOL) {
    dst[0] = value->as.boolean ? 1u : 0u;
  } else if (type->kind == ANL_SEM_INT) {
    uint64_t raw = value->as.integer & int_mask(type->bits);
    eval_write_le(dst, raw, width);
  } else if (type->kind == ANL_SEM_FLOAT) {
    if (type->bits == 32u) {
      uint32_t bits = 0;
      if (value->type != NULL && value->type->kind == ANL_SEM_FLOAT &&
          value->type->bits == 32u) {
        bits = value->f32_bits;
      } else {
        float f = (float)value->as.floating;
        memcpy(&bits, &f, sizeof(bits));
      }
      eval_write_le(dst, (uint64_t)bits, 4);
    } else {
      double d = value->as.floating;
      uint64_t bits = 0;
      memcpy(&bits, &d, sizeof(bits));
      eval_write_le(dst, bits, 8);
    }
  } else {
    eval_write_le(dst, value->as.integer, 8);
  }
  eval_alloc_init_mark(a, off, width);
  (void)ev;
  return true;
}

static bool eval_serialize_value(anl_eval_ctx *ev, eval_alloc *a, size_t off,
                                 const anl_sem_type *type,
                                 const anl_eval_value *value, unsigned depth) {
  if (type == NULL || value == NULL || depth > 64u) {
    return false;
  }
  if (type->kind == ANL_SEM_ARRAY) {
    if (value->type == NULL || value->type->kind != ANL_SEM_ARRAY ||
        value->as.aggregate.count != type->length) {
      return false;
    }
    size_t es = 0;
    size_t ea = 1;
    if (!eval_type_size_align(ev, type->element, &es, &ea)) {
      return false;
    }
    if (off > a->size ||
        (es > 0u && type->length > (a->size - off) / es)) {
      return false;
    }
    for (size_t i = 0; i < type->length; ++i) {
      if (!eval_serialize_value(ev, a, off + i * es, type->element,
                                value->as.aggregate.items[i], depth + 1u)) {
        return false;
      }
    }
    return true;
  }
  if (type->kind == ANL_SEM_NAMED) {
    if (type->named == NULL || type->named->kind != ANL_NAMED_STRUCT ||
        value->type == NULL || value->type->kind != ANL_SEM_NAMED) {
      return false;
    }
    size_t count = 0;
    eval_struct_field_count(type->named->decl, &count);
    if (value->as.aggregate.count != count) {
      return false;
    }
    for (size_t i = 0; i < count; ++i) {
      size_t foff = 0;
      anl_sem_type *ftype = NULL;
      if (!eval_struct_field_info(ev, type, i, &foff, NULL, &ftype) ||
          !eval_serialize_value(ev, a, off + foff, ftype,
                                value->as.aggregate.items[i], depth + 1u)) {
        return false;
      }
    }
    return true;
  }
  if (type->kind == ANL_SEM_OWN || type->kind == ANL_SEM_SHARED) {
    if (off > a->size || a->size - off < 8u) return false;
    uint64_t addr = 0;
    if (value->owner_alloc != NULL) addr = value->owner_alloc->base;
    eval_write_le(a->bytes + off, addr, 8u);
    eval_alloc_init_mark(a, off, 8u);
    return true;
  }
  if (type->kind == ANL_SEM_VECTOR) {
    size_t width = type->bits == 256u ? 32u : (type->bits == 128u ? 16u : 0u);
    if (width == 0u || value->type == NULL ||
        value->type->kind != ANL_SEM_VECTOR) {
      return false;
    }
    if (off > a->size || a->size - off < width) return false;
    memcpy(a->bytes + off, value->as.vector_value, width);
    eval_alloc_init_mark(a, off, width);
    return true;
  }
  if (type->kind == ANL_SEM_REF || type->kind == ANL_SEM_REF_MUT ||
      type->kind == ANL_SEM_SLICE || type->kind == ANL_SEM_SLICE_MUT ||
      type->kind == ANL_SEM_FN || type->kind == ANL_SEM_CALLBACK_FN ||
      type->kind == ANL_SEM_LIBRARY || type->kind == ANL_SEM_EXTERN_FN ||
      type->kind == ANL_SEM_STRING) {
    return true;
  }
  return eval_serialize_scalar(ev, a, off, type, value);
}

static bool eval_deserialize_scalar(anl_eval_ctx *ev, const eval_alloc *a,
                                    size_t off, const anl_sem_type *type,
                                    anl_eval_value *value) {
  size_t width = 0;
  if (value == NULL || !eval_scalar_width(type, &width) ||
      off > a->size || width > a->size - off) {
    return false;
  }
  const uint8_t *src = a->bytes + off;
  if (type->kind == ANL_SEM_BOOL) {
    value->as.boolean = src[0] != 0u;
  } else if (type->kind == ANL_SEM_INT) {
    value->as.integer = eval_read_le(src, width) & int_mask(type->bits);
  } else if (type->kind == ANL_SEM_FLOAT) {
    uint64_t bits = eval_read_le(src, width);
    if (type->bits == 32u) {
      uint32_t raw = (uint32_t)bits;
      float f = 0.0f;
      memcpy(&f, &raw, sizeof(f));
      value->f32_bits = raw;
      value->as.floating = (double)f;
    } else {
      double d = 0.0;
      memcpy(&d, &bits, sizeof(d));
      value->as.floating = d;
    }
  } else {
    value->as.integer = eval_read_le(src, 8);
  }
  (void)ev;
  return true;
}

static bool eval_deserialize_value(anl_eval_ctx *ev, const eval_alloc *a,
                                   size_t off, const anl_sem_type *type,
                                   anl_eval_value *value, unsigned depth) {
  if (type == NULL || value == NULL || depth > 64u) {
    return false;
  }
  if (type->kind == ANL_SEM_ARRAY) {
    if (value->type == NULL || value->type->kind != ANL_SEM_ARRAY ||
        value->as.aggregate.count != type->length) {
      return false;
    }
    size_t es = 0;
    size_t ea = 1;
    if (!eval_type_size_align(ev, type->element, &es, &ea)) {
      return false;
    }
    if (off > a->size || (es > 0u && type->length > (a->size - off) / es)) {
      return false;
    }
    for (size_t i = 0; i < type->length; ++i) {
      if (!eval_deserialize_value(ev, a, off + i * es, type->element,
                                  value->as.aggregate.items[i], depth + 1u)) {
        return false;
      }
    }
    return true;
  }
  if (type->kind == ANL_SEM_NAMED) {
    if (type->named == NULL || type->named->kind != ANL_NAMED_STRUCT ||
        value->type == NULL || value->type->kind != ANL_SEM_NAMED) {
      return false;
    }
    size_t count = 0;
    eval_struct_field_count(type->named->decl, &count);
    if (value->as.aggregate.count != count) {
      return false;
    }
    for (size_t i = 0; i < count; ++i) {
      size_t foff = 0;
      anl_sem_type *ftype = NULL;
      if (!eval_struct_field_info(ev, type, i, &foff, NULL, &ftype) ||
          !eval_deserialize_value(ev, a, off + foff, ftype,
                                  value->as.aggregate.items[i], depth + 1u)) {
        return false;
      }
    }
    return true;
  }
  if (type->kind == ANL_SEM_OWN || type->kind == ANL_SEM_SHARED) {
    if (off > a->size || a->size - off < 8u) return false;
    return true;
  }
  if (type->kind == ANL_SEM_VECTOR) {
    size_t width = type->bits == 256u ? 32u : (type->bits == 128u ? 16u : 0u);
    if (width == 0u || value->type == NULL ||
        value->type->kind != ANL_SEM_VECTOR) {
      return false;
    }
    if (off > a->size || a->size - off < width) return false;
    memcpy(value->as.vector_value, a->bytes + off, width);
    return true;
  }
  if (type->kind == ANL_SEM_REF || type->kind == ANL_SEM_REF_MUT ||
      type->kind == ANL_SEM_SLICE || type->kind == ANL_SEM_SLICE_MUT ||
      type->kind == ANL_SEM_FN || type->kind == ANL_SEM_CALLBACK_FN ||
      type->kind == ANL_SEM_LIBRARY || type->kind == ANL_SEM_EXTERN_FN ||
      type->kind == ANL_SEM_STRING) {
    return true;
  }
  return eval_deserialize_scalar(ev, a, off, type, value);
}

static bool eval_value_tree_has_slot(anl_eval_value *value,
                                     anl_eval_value **slot, unsigned depth) {
  if (value == NULL || slot == NULL || depth > 64u) {
    return false;
  }
  if (value->type != NULL &&
      (value->type->kind == ANL_SEM_ARRAY ||
       (value->type->kind == ANL_SEM_NAMED && value->type->named != NULL &&
        value->type->named->kind == ANL_NAMED_STRUCT))) {
    for (size_t i = 0; i < value->as.aggregate.count; ++i) {
      if (&value->as.aggregate.items[i] == slot) {
        return true;
      }
      if (eval_value_tree_has_slot(value->as.aggregate.items[i], slot,
                                   depth + 1u)) {
        return true;
      }
    }
  }
  if (value->type != NULL && value->type->kind == ANL_SEM_NAMED &&
      value->type->named != NULL &&
      value->type->named->kind == ANL_NAMED_ENUM) {
    for (size_t i = 0; i < value->as.enum_value.count; ++i) {
      if (&value->as.enum_value.items[i] == slot) {
        return true;
      }
      if (eval_value_tree_has_slot(value->as.enum_value.items[i], slot,
                                   depth + 1u)) {
        return true;
      }
    }
  }
  return false;
}

static void eval_sync_alloc_from_value(anl_eval_ctx *ev, eval_alloc *alloc) {
  if (alloc == NULL || alloc->state != EVAL_ALLOC_ALIVE ||
      alloc->root_slot == NULL || *alloc->root_slot == NULL ||
      alloc->root_type == NULL) {
    return;
  }
  if (!eval_serialize_value(ev, alloc, 0, alloc->root_type,
                            *alloc->root_slot, 0) &&
      !ev->failed) {
    ev_fail(ev, NULL, ANL_DIAG_UNSUPPORTED,
            "cannot serialize addressable value to simulated memory");
  }
}

static void eval_sync_alloc_to_value(anl_eval_ctx *ev, eval_alloc *alloc) {
  if (alloc == NULL || alloc->state != EVAL_ALLOC_ALIVE ||
      alloc->root_slot == NULL || *alloc->root_slot == NULL ||
      alloc->root_type == NULL) {
    return;
  }
  if (!eval_deserialize_value(ev, alloc, 0, alloc->root_type,
                              *alloc->root_slot, 0) &&
      !ev->failed) {
    ev_fail(ev, NULL, ANL_DIAG_UNSUPPORTED,
            "cannot deserialize simulated memory into value");
  }
}

static void eval_sync_store_slot(anl_eval_ctx *ev, anl_eval_value **slot) {
  if (slot == NULL) {
    return;
  }
  struct eval_mem_cell *cell = eval_mem_cell_lookup(ev, slot);
  if (cell != NULL) {
    if (!eval_mem_cell_store(ev, cell, *slot)) {
      (void)eval_trap(ev, "bytes element reference used after buffer release");
    }
    return;
  }
  for (eval_alloc *a = ev->allocs; a != NULL; a = a->next) {
    if (a->state != EVAL_ALLOC_ALIVE || a->root_slot == NULL) {
      continue;
    }
    bool belongs = slot == a->root_slot;
    if (!belongs && *a->root_slot != NULL) {
      belongs = eval_value_tree_has_slot(*a->root_slot, slot, 0);
    }
    if (belongs) {
      eval_sync_alloc_from_value(ev, a);
    }
  }
}

static anl_eval_value *make_result(anl_eval_ctx *ev, anl_sem_type *inner,
                                  bool ok, anl_eval_value *payload) {
  anl_sem_type *t = rt_type_wrapped(ev, ANL_SEM_RESULT, inner);
  anl_eval_value *v = val_new(ev, t);
  if (v != NULL) {
    v->as.result.ok = ok;
    v->as.result.payload = payload;
  }
  return v;
}

static size_t form_expr_len(const anl_sexpr *expr) {
  return is_list(expr) ? expr->as.list.len : 0;
}

static int find_local_slot(anl_eval_frame *frame, const anl_sexpr *ref) {
  if (!is_atom(ref) || ref->as.atom.len < 2 || ref->as.atom.data[0] != '$') {
    return -1;
  }
  const char *name = ref->as.atom.data + 1;
  const size_t len = ref->as.atom.len - 1u;
  for (size_t i = 0; i < frame->local_count; ++i) {
    if (frame->locals[i].name->as.atom.len == len &&
        memcmp(frame->locals[i].name->as.atom.data, name, len) == 0) {
      return (int)frame->locals[i].index;
    }
  }
  return -1;
}

static anl_eval_temp *find_temp(anl_eval_frame *frame, const anl_sexpr *name) {
  for (size_t i = 0; i < frame->temp_count; ++i) {
    if (atoms_equal(frame->temps[i].name, name)) {
      return &frame->temps[i];
    }
  }
  return NULL;
}

static anl_eval_value *frame_temp(anl_eval_ctx *ev, anl_eval_frame *frame,
                                 const anl_sexpr *name, const anl_sexpr *at) {
  anl_eval_temp *t = find_temp(frame, name);
  if (t == NULL || t->value == NULL) {
    ev_fail(ev, at != NULL ? at : name, ANL_DIAG_E_INIT_READ,
            "temporary is not initialized");
    return NULL;
  }
  return t->value;
}

static bool frame_set_temp(anl_eval_ctx *ev, anl_eval_frame *frame,
                           const anl_sexpr *name, anl_eval_value *value) {
  anl_eval_temp *t = find_temp(frame, name);
  if (t == NULL) {
    return ev_fail(ev, name, ANL_DIAG_E_CONTROL_FLOW,
                   "unknown temporary");
  }
  t->value = value;
  return true;
}

/* Place resolution: returns a pointer to the slot holding a anl_eval_value *. */
static bool resolve_place(anl_eval_ctx *ev, anl_eval_frame *frame,
                          const anl_sexpr *expr, anl_eval_value ***out_slot) {
  if (is_atom(expr)) {
    const int idx = find_local_slot(frame, expr);
    if (idx < 0) {
      return ev_fail(ev, expr, ANL_DIAG_UNKNOWN_NAME, "unknown local");
    }
    *out_slot = &frame->local_values[idx];
    return true;
  }
  if (!is_list(expr) || expr->as.list.len == 0 ||
      !is_atom(expr->as.list.items[0])) {
    return ev_fail(ev, expr, ANL_DIAG_PLACE_INVALID, "invalid place");
  }
  const anl_sexpr **items = (const anl_sexpr **)expr->as.list.items;
  const size_t len = expr->as.list.len;
  const anl_sexpr *head = items[0];
  if (atom_is(head, "field") && len == 3) {
    anl_eval_value **base = NULL;
    if (!resolve_place(ev, frame, items[1], &base) || *base == NULL) {
      return ev->failed ? false
                        : ev_fail(ev, expr, ANL_DIAG_PLACE_INVALID,
                                  "uninitialized struct place");
    }
    anl_eval_value *value = *base;
    if (value->type->kind != ANL_SEM_NAMED ||
        value->type->named->kind != ANL_NAMED_STRUCT) {
      return ev_fail(ev, expr, ANL_DIAG_PLACE_INVALID,
                     "field projection requires a struct");
    }
    const anl_sexpr *decl = value->type->named->decl;
    size_t idx = 0;
    bool found = false;
    size_t field_index = 0;
    for (size_t i = 3; i < decl->as.list.len; ++i) {
      const anl_sexpr *field = decl->as.list.items[i];
      if (!is_form(field, "field")) {
        continue;
      }
      if (atoms_equal(field->as.list.items[1], items[2])) {
        idx = field_index;
        found = true;
        break;
      }
      field_index += 1;
    }
    if (!found || idx >= value->as.aggregate.count) {
      return ev_fail(ev, items[2], ANL_DIAG_UNKNOWN_NAME,
                     "unknown field");
    }
    *out_slot = &value->as.aggregate.items[idx];
    return true;
  }
  if (atom_is(head, "index") && len == 3 && is_atom(items[2])) {
    anl_eval_value **base = NULL;
    if (!resolve_place(ev, frame, items[1], &base) || *base == NULL) {
      return ev->failed ? false
                        : ev_fail(ev, expr, ANL_DIAG_PLACE_INVALID,
                                  "uninitialized array place");
    }
    anl_eval_value *value = *base;
    size_t idx = 0;
    int ok = 1;
    for (size_t i = 0; i < items[2]->as.atom.len; ++i) {
      char c = items[2]->as.atom.data[i];
      if (c < '0' || c > '9') {
        ok = 0;
        break;
      }
      idx = idx * 10u + (size_t)(c - '0');
    }
    if (!ok || value->type->kind != ANL_SEM_ARRAY ||
        idx >= value->as.aggregate.count) {
      return ev_fail(ev, expr, ANL_DIAG_PLACE_INVALID,
                     "invalid array index");
    }
    *out_slot = &value->as.aggregate.items[idx];
    return true;
  }
  if (atom_is(head, "deref") && len == 2) {
    anl_eval_value *operand = NULL;
    if (is_atom(items[1]) && is_temp_atom(items[1])) {
      operand = frame_temp(ev, frame, items[1], items[1]);
    } else {
      anl_eval_value **slot = NULL;
      if (resolve_place(ev, frame, items[1], &slot)) {
        operand = *slot;
        if (operand == NULL) {
          return ev_fail(ev, items[1], ANL_DIAG_E_INIT_READ,
                         "uninitialized place");
        }
      }
    }
    if (operand == NULL || operand->as.place == NULL) {
      return ev->failed ? false
                        : ev_fail(ev, expr, ANL_DIAG_PLACE_INVALID,
                                  "dereference requires a handle or reference");
    }
    *out_slot = operand->as.place;
    return true;
  }
  if (atom_is(head, "variant") && len == 4) {
    anl_eval_value **base = NULL;
    if (!resolve_place(ev, frame, items[1], &base) || *base == NULL) {
      return ev->failed ? false
                        : ev_fail(ev, expr, ANL_DIAG_PLACE_INVALID,
                                  "uninitialized enum place");
    }
    anl_eval_value *value = *base;
    if (value->type->kind != ANL_SEM_NAMED ||
        value->type->named->kind != ANL_NAMED_ENUM) {
      return ev_fail(ev, expr, ANL_DIAG_PLACE_INVALID,
                     "variant projection requires an enum");
    }
    const anl_sexpr *decl = value->type->named->decl;
    size_t variant_index = 0;
    const anl_sexpr *variant = NULL;
    for (size_t i = 3; i < decl->as.list.len; ++i) {
      const anl_sexpr *candidate = decl->as.list.items[i];
      if (is_form(candidate, "variant") &&
          atoms_equal(candidate->as.list.items[1], items[2])) {
        variant = candidate;
        break;
      }
      variant_index += 1;
    }
    if (variant == NULL || value->as.enum_value.variant != (int)variant_index) {
      return ev_fail(ev, items[2], ANL_DIAG_UNKNOWN_NAME,
                     "variant is not active");
    }
    size_t field_index = 0;
    bool found = false;
    for (size_t i = 2; i < variant->as.list.len; ++i) {
      const anl_sexpr *field = variant->as.list.items[i];
      if (atoms_equal(field->as.list.items[1], items[3])) {
        found = true;
        break;
      }
      field_index += 1;
    }
    if (!found || field_index >= value->as.enum_value.count) {
      return ev_fail(ev, items[3], ANL_DIAG_UNKNOWN_NAME,
                     "unknown variant field");
    }
    *out_slot = &value->as.enum_value.items[field_index];
    return true;
  }
  if (atom_is(head, "result.ok-place") && len == 2) {
    anl_eval_value **base = NULL;
    if (!resolve_place(ev, frame, items[1], &base) || *base == NULL) {
      return ev->failed ? false
                        : ev_fail(ev, expr, ANL_DIAG_PLACE_INVALID,
                                  "uninitialized result place");
    }
    anl_eval_value *value = *base;
    if (value->type == NULL || value->type->kind != ANL_SEM_RESULT) {
      return ev_fail(ev, expr, ANL_DIAG_PLACE_INVALID,
                     "result payload projection requires a result");
    }
    if (!value->as.result.ok || value->as.result.payload == NULL) {
      return ev_fail(ev, expr, ANL_DIAG_E_CONTROL_FLOW,
                     "result is not ok in place projection");
    }
    *out_slot = &value->as.result.payload;
    return true;
  }
  return ev_fail(ev, expr, ANL_DIAG_PLACE_INVALID,
                 "unknown place form");
}

static anl_eval_value *read_place(anl_eval_ctx *ev, anl_eval_value **slot,
                                 const anl_sexpr *at) {
  if (slot == NULL) {
    ev_fail(ev, at, ANL_DIAG_E_INIT_READ, "uninitialized place");
    return NULL;
  }
  struct eval_mem_cell *cell = eval_mem_cell_lookup(ev, slot);
  if (cell != NULL) {
    if (!eval_mem_cell_refresh(ev, cell)) {
      if (!ev->failed) {
        ev_fail(ev, at, ANL_DIAG_E_INIT_READ,
                "bytes element reference is no longer valid");
      }
      return NULL;
    }
  }
  if (*slot == NULL) {
    ev_fail(ev, at, ANL_DIAG_E_INIT_READ, "uninitialized place");
    return NULL;
  }
  return *slot;
}

static anl_eval_value *eval_operand(anl_eval_ctx *ev, anl_eval_frame *frame,
                                   const anl_sexpr *expr) {
  if (is_atom(expr) && is_temp_atom(expr)) {
    return frame_temp(ev, frame, expr, expr);
  }
  anl_eval_value **slot = NULL;
  if (!resolve_place(ev, frame, expr, &slot)) {
    return NULL;
  }
  return read_place(ev, slot, expr);
}

static int64_t parse_int_atom(const anl_sexpr *atom, bool is_signed,
                              bool *ok) {
  *ok = false;
  if (!is_atom(atom) || atom->as.atom.len == 0) {
    return 0;
  }
  const char *text = atom->as.atom.data;
  const size_t len = atom->as.atom.len;
  size_t start = 0;
  bool negative = false;
  if (text[0] == '-') {
    if (!is_signed || len == 1) {
      return 0;
    }
    negative = true;
    start = 1;
  }
  uint64_t value = 0;
  for (size_t i = start; i < len; ++i) {
    char c = text[i];
    if (c < '0' || c > '9') {
      return 0;
    }
    value = value * 10u + (uint64_t)(c - '0');
  }
  *ok = true;
  if (!negative) {
    return (int64_t)value;
  }
  if (value > ((uint64_t)1u << 63)) {
    *ok = false;
    return 0;
  }
  if (value == ((uint64_t)1u << 63)) {
    return INT64_MIN;
  }
  return -(int64_t)value;
}

static bool parse_float_atom(const anl_sexpr *atom, double *out) {
  if (!is_atom(atom) || atom->as.atom.len == 0 ||
      atom->as.atom.len >= 64) {
    return false;
  }
  char buffer[64];
  memcpy(buffer, atom->as.atom.data, atom->as.atom.len);
  buffer[atom->as.atom.len] = '\0';
  char *end = NULL;
  double value = strtod(buffer, &end);
  if (end == buffer || *end != '\0') {
    return false;
  }
  *out = value;
  return true;
}

static anl_eval_value *eval_const(anl_eval_ctx *ev, const anl_sexpr *op) {
  if (form_expr_len(op) < 2) {
    return NULL;
  }
  anl_sem_type *type = NULL;
  if (!eval_resolve_type(ev, op->as.list.items[1], &type)) {
    return NULL;
  }
  if (type->kind == ANL_SEM_UNIT) {
    return val_unit(ev);
  }
  if (op->as.list.len != 3) {
    ev_fail(ev, op, ANL_DIAG_TYPE_INVALID, "constant missing literal");
    return NULL;
  }
  const anl_sexpr *lit = op->as.list.items[2];
  if (type->kind == ANL_SEM_BOOL) {
    if (atom_is(lit, "true")) {
      return val_bool(ev, true);
    }
    if (atom_is(lit, "false")) {
      return val_bool(ev, false);
    }
    ev_fail(ev, lit, ANL_DIAG_TYPE_INVALID, "invalid bool literal");
    return NULL;
  }
  if (type->kind == ANL_SEM_INT) {
    bool ok = false;
    int64_t s = parse_int_atom(lit, type->is_signed, &ok);
    if (!ok) {
      ev_fail(ev, lit, ANL_DIAG_TYPE_INVALID, "invalid integer literal");
      return NULL;
    }
    return val_int(ev, type, (uint64_t)s);
  }
  if (type->kind == ANL_SEM_FLOAT) {
    double d = 0.0;
    if (!parse_float_atom(lit, &d)) {
      ev_fail(ev, lit, ANL_DIAG_TYPE_INVALID, "invalid float literal");
      return NULL;
    }
    return val_float(ev, type, d);
  }
  ev_fail(ev, op, ANL_DIAG_UNSUPPORTED, "unsupported constant type");
  return NULL;
}

static uint64_t eval_u64(anl_eval_value *v) { return v->as.integer; }
static int64_t eval_i64(anl_eval_value *v, anl_sem_type *type) {
  return raw_signed(v->as.integer, type->bits);
}

static anl_eval_value *eval_fail_value(anl_eval_ctx *ev, anl_sem_type *type,
                                      const char *mode, const anl_sexpr *at,
                                      const char *message) {
  if (atom_is(at, "checked")) {
    return make_result(ev, type, false, NULL);
  }
  (void)mode;
  char text[256];
  snprintf(text, sizeof(text), ANL_TRAP_PREFIX "E_ARITH_PROOF_MISSING: %s",
           message);
  return eval_proven_trap(ev, text);
}

static anl_eval_value *eval_arith(anl_eval_ctx *ev, anl_eval_frame *frame,
                                 const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  if (op->as.list.len != 6 || !is_atom(items[1]) || !is_atom(items[2])) {
    ev_fail(ev, op, ANL_DIAG_TYPE_INVALID, "invalid arithmetic form");
    return NULL;
  }
  anl_sem_type *type = NULL;
  if (!eval_resolve_type(ev, items[3], &type) || type->kind != ANL_SEM_INT ||
      type->bits > 64) {
    ev_fail(ev, items[3], ANL_DIAG_UNSUPPORTED, "unsupported arithmetic type");
    return NULL;
  }
  anl_eval_value *va = frame_temp(ev, frame, items[4], items[4]);
  anl_eval_value *vb = frame_temp(ev, frame, items[5], items[5]);
  if (va == NULL || vb == NULL) {
    return NULL;
  }
  const char *mode = items[1]->as.atom.data;
  (void)mode;
  const bool checked = atom_is(items[1], "checked");
  const bool sat = atom_is(items[1], "sat");
  const bool wrap = atom_is(items[1], "wrap");
  const bool is_div = atom_is(items[2], "div") || atom_is(items[2], "rem");
  const uint64_t mask = int_mask(type->bits);
  const uint64_t ua = eval_u64(va) & mask;
  const uint64_t ub = eval_u64(vb) & mask;
  anl_i128 result = 0;
  bool overflow = false;
  if (is_div) {
    if (ub == 0) {
      return eval_fail_value(ev, type, mode, items[1],
                             "division by zero was not proven away");
    }
    if (type->is_signed) {
      const int64_t sa = eval_i64(va, type);
      const int64_t sb = eval_i64(vb, type);
      const int64_t min = type->bits == 64
                              ? INT64_MIN
                              : -(int64_t)((uint64_t)1 << (type->bits - 1u));
      if (sa == min && sb == -1) {
        return eval_fail_value(ev, type, mode, items[1],
                               "signed division overflow was not proven away");
      }
      result = atom_is(items[2], "div") ? (anl_i128)(sa / sb)
                                        : (anl_i128)(sa % sb);
    } else {
      result = atom_is(items[2], "div") ? (anl_i128)(ua / ub)
                                        : (anl_i128)(ua % ub);
    }
  } else {
    anl_i128 a = 0;
    anl_i128 b = 0;
    if (type->is_signed) {
      a = (anl_i128)eval_i64(va, type);
      b = (anl_i128)eval_i64(vb, type);
    } else {
      a = (anl_i128)ua;
      b = (anl_i128)ub;
    }
    if (atom_is(items[2], "add")) {
      result = a + b;
    } else if (atom_is(items[2], "sub")) {
      result = a - b;
    } else {
      result = a * b;
    }
    if (type->is_signed) {
      const anl_i128 min = -((anl_i128)1 << (type->bits - 1u));
      const anl_i128 max = ((anl_i128)1 << (type->bits - 1u)) - 1;
      overflow = result < min || result > max;
      if (overflow && sat) {
        result = result < min ? min : max;
      }
    } else {
      overflow = (anl_i128)((anl_u128)result > (anl_u128)mask);
      if (overflow && sat) {
        result = result < 0 ? 0 : (anl_i128)mask;
      }
    }
  }
  if (overflow && !sat) {
    if (checked) {
      return make_result(ev, type, false, NULL);
    }
    if (!wrap) {
      return eval_proven_trap(ev, ANL_TRAP_ARITH_MESSAGE);
    }
  }
  anl_eval_value *out = val_int(ev, type, (uint64_t)result & mask);
  if (checked) {
    return make_result(ev, type, true, out);
  }
  return out;
}

static anl_eval_value *eval_shift(anl_eval_ctx *ev, anl_eval_frame *frame,
                                 const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  anl_sem_type *type = NULL;
  if (op->as.list.len != 6 || !is_atom(items[1]) ||
      !eval_resolve_type(ev, items[3], &type) || type->kind != ANL_SEM_INT ||
      type->bits > 64) {
    ev_fail(ev, op, ANL_DIAG_UNSUPPORTED, "unsupported shift form");
    return NULL;
  }
  anl_eval_value *va = frame_temp(ev, frame, items[4], items[4]);
  anl_eval_value *vb = frame_temp(ev, frame, items[5], items[5]);
  if (va == NULL || vb == NULL) {
    return NULL;
  }
  uint64_t count = eval_u64(vb);
  if (count >= type->bits) {
    if (atom_is(items[1], "checked")) {
      return make_result(ev, type, false, NULL);
    }
    if (atom_is(items[1], "wrap")) {
      count %= type->bits;
    } else {
      return eval_proven_trap(ev, ANL_TRAP_SHIFT_MESSAGE);
    }
  }
  const uint64_t mask = int_mask(type->bits);
  const uint64_t raw = eval_u64(va) & mask;
  uint64_t out = 0;
  if (atom_is(items[2], "shl")) {
    out = (uint64_t)((anl_u128)raw << count) & mask;
  } else if (type->is_signed) {
    out = (uint64_t)(eval_i64(va, type) >> count) & mask;
  } else {
    out = raw >> count;
  }
  anl_eval_value *v = val_int(ev, type, out);
  if (atom_is(items[1], "checked")) {
    return make_result(ev, type, true, v);
  }
  return v;
}

static anl_eval_value *eval_cmp(anl_eval_ctx *ev, anl_eval_frame *frame,
                               const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  anl_sem_type *type = NULL;
  if (op->as.list.len != 5 || !is_atom(items[1]) ||
      !eval_resolve_type(ev, items[2], &type)) {
    ev_fail(ev, op, ANL_DIAG_TYPE_INVALID, "invalid cmp form");
    return NULL;
  }
  anl_eval_value *va = frame_temp(ev, frame, items[3], items[3]);
  anl_eval_value *vb = frame_temp(ev, frame, items[4], items[4]);
  if (va == NULL || vb == NULL) {
    return NULL;
  }
  bool result = false;
  if (type->kind == ANL_SEM_FLOAT) {
    const double a = va->as.floating;
    const double b = vb->as.floating;
    if (atom_is(items[1], "eq")) result = a == b;
    else if (atom_is(items[1], "ne")) result = (a != b) && !isnan(a) && !isnan(b);
    else if (atom_is(items[1], "lt")) result = a < b;
    else if (atom_is(items[1], "le")) result = a <= b;
    else if (atom_is(items[1], "gt")) result = a > b;
    else result = a >= b;
  } else if (type->kind == ANL_SEM_BOOL) {
    const bool a = va->as.boolean;
    const bool b = vb->as.boolean;
    result = atom_is(items[1], "eq") ? a == b : a != b;
  } else {
    const bool is_signed = type->is_signed;
    if (is_signed) {
      const int64_t a = eval_i64(va, type);
      const int64_t b = eval_i64(vb, type);
      if (atom_is(items[1], "eq")) result = a == b;
      else if (atom_is(items[1], "ne")) result = a != b;
      else if (atom_is(items[1], "lt")) result = a < b;
      else if (atom_is(items[1], "le")) result = a <= b;
      else if (atom_is(items[1], "gt")) result = a > b;
      else result = a >= b;
    } else {
      const uint64_t mask = int_mask(type->bits);
      const uint64_t a = eval_u64(va) & mask;
      const uint64_t b = eval_u64(vb) & mask;
      if (atom_is(items[1], "eq")) result = a == b;
      else if (atom_is(items[1], "ne")) result = a != b;
      else if (atom_is(items[1], "lt")) result = a < b;
      else if (atom_is(items[1], "le")) result = a <= b;
      else if (atom_is(items[1], "gt")) result = a > b;
      else result = a >= b;
    }
  }
  return val_bool(ev, result);
}

static anl_eval_value *eval_bit(anl_eval_ctx *ev, anl_eval_frame *frame,
                               const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  anl_sem_type *type = NULL;
  if (op->as.list.len != 5 || !is_atom(items[1]) ||
      !eval_resolve_type(ev, items[2], &type) || type->kind != ANL_SEM_INT ||
      type->bits > 64) {
    ev_fail(ev, op, ANL_DIAG_UNSUPPORTED, "unsupported bit operation");
    return NULL;
  }
  anl_eval_value *va = frame_temp(ev, frame, items[3], items[3]);
  anl_eval_value *vb = frame_temp(ev, frame, items[4], items[4]);
  if (va == NULL || vb == NULL) {
    return NULL;
  }
  const uint64_t a = eval_u64(va);
  const uint64_t b = eval_u64(vb);
  uint64_t result = 0;
  if (atom_is(items[1], "and")) result = a & b;
  else if (atom_is(items[1], "or")) result = a | b;
  else result = a ^ b;
  return val_int(ev, type, result);
}

static anl_eval_value *eval_unary(anl_eval_ctx *ev, anl_eval_frame *frame,
                                 const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  if (op->as.list.len < 4 || !is_atom(items[1])) {
    ev_fail(ev, op, ANL_DIAG_TYPE_INVALID, "invalid unary form");
    return NULL;
  }
  if (atom_is(items[1], "bitnot") || atom_is(items[1], "fneg")) {
    anl_sem_type *type = NULL;
    if (op->as.list.len != 4 || !eval_resolve_type(ev, items[2], &type)) {
      ev_fail(ev, op, ANL_DIAG_TYPE_INVALID, "invalid unary form");
      return NULL;
    }
    anl_eval_value *va = frame_temp(ev, frame, items[3], items[3]);
    if (va == NULL) {
      return NULL;
    }
    if (atom_is(items[1], "bitnot")) {
      return val_int(ev, type, ~eval_u64(va));
    }
    return val_float(ev, type, -va->as.floating);
  }
  if (atom_is(items[1], "neg") && op->as.list.len == 5) {
    anl_sem_type *type = NULL;
    if (!eval_resolve_type(ev, items[3], &type) || type->kind != ANL_SEM_INT ||
        type->bits > 64) {
      ev_fail(ev, op, ANL_DIAG_UNSUPPORTED, "unsupported neg type");
      return NULL;
    }
    anl_eval_value *va = frame_temp(ev, frame, items[4], items[4]);
    if (va == NULL) {
      return NULL;
    }
    const uint64_t mask = int_mask(type->bits);
    if (!type->is_signed) {
      anl_eval_value *v = val_int(ev, type, (0u - eval_u64(va)) & mask);
      return atom_is(items[2], "checked") ? make_result(ev, type, true, v) : v;
    }
    const anl_i128 a = (anl_i128)eval_i64(va, type);
    const anl_i128 r = -a;
    const anl_i128 min = -((anl_i128)1 << (type->bits - 1u));
    if (r < min || r > -min - 1) {
      if (atom_is(items[2], "checked")) {
        return make_result(ev, type, false, NULL);
      }
      if (atom_is(items[2], "sat")) {
        anl_eval_value *v = val_int(ev, type, (uint64_t)(-min - 1));
        return v;
      }
      if (atom_is(items[2], "proven")) {
        return eval_proven_trap(ev, ANL_TRAP_NEG_MESSAGE);
      }
      ev_fail(ev, items[2], ANL_DIAG_E_ARITH_PROOF_MISSING,
              "negation proof failed at runtime");
      return NULL;
    }
    anl_eval_value *v = val_int(ev, type, (uint64_t)r & mask);
    return atom_is(items[2], "checked") ? make_result(ev, type, true, v) : v;
  }
  ev_fail(ev, items[1], ANL_DIAG_UNSUPPORTED, "unknown unary operation");
  return NULL;
}

static anl_eval_value *eval_float(anl_eval_ctx *ev, anl_eval_frame *frame,
                                 const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  anl_sem_type *type = NULL;
  if (op->as.list.len != 5 || !is_atom(items[1]) ||
      !eval_resolve_type(ev, items[2], &type) || type->kind != ANL_SEM_FLOAT) {
    ev_fail(ev, op, ANL_DIAG_UNSUPPORTED, "invalid float operation");
    return NULL;
  }
  anl_eval_value *va = frame_temp(ev, frame, items[3], items[3]);
  anl_eval_value *vb = frame_temp(ev, frame, items[4], items[4]);
  if (va == NULL || vb == NULL) {
    return NULL;
  }
  const double a = va->as.floating;
  const double b = vb->as.floating;
  double r = 0.0;
  if (atom_is(items[1], "add")) r = a + b;
  else if (atom_is(items[1], "sub")) r = a - b;
  else if (atom_is(items[1], "mul")) r = a * b;
  else r = a / b;
  return val_float(ev, type, r);
}

static anl_eval_value *eval_select(anl_eval_ctx *ev, anl_eval_frame *frame,
                                  const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  if (op->as.list.len != 5) {
    ev_fail(ev, op, ANL_DIAG_TYPE_INVALID, "invalid select form");
    return NULL;
  }
  anl_eval_value *cond = frame_temp(ev, frame, items[2], items[2]);
  anl_eval_value *a = frame_temp(ev, frame, items[3], items[3]);
  anl_eval_value *b = frame_temp(ev, frame, items[4], items[4]);
  if (cond == NULL || a == NULL || b == NULL) {
    return NULL;
  }
  return cond->as.boolean ? a : b;
}

static anl_eval_value *eval_cast(anl_eval_ctx *ev, anl_eval_frame *frame,
                                const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  if (op->as.list.len != 5 || !is_atom(items[1])) {
    ev_fail(ev, op, ANL_DIAG_TYPE_INVALID, "invalid cast form");
    return NULL;
  }
  anl_sem_type *from = NULL;
  anl_sem_type *to = NULL;
  if (!eval_resolve_type(ev, items[2], &from) ||
      !eval_resolve_type(ev, items[3], &to)) {
    return NULL;
  }
  anl_eval_value *va = frame_temp(ev, frame, items[4], items[4]);
  if (va == NULL) {
    return NULL;
  }
  const bool checked = atom_is(items[1], "checked");
  if (atom_is(items[1], "bits") && from->bits == to->bits) {
    if (from->kind == ANL_SEM_FLOAT && to->kind == ANL_SEM_INT) {
      uint64_t raw = 0;
      if (from->bits == 32) {
        uint32_t u = 0;
        if (va->type != NULL && va->type->kind == ANL_SEM_FLOAT &&
            va->type->bits == 32u) {
          u = va->f32_bits;
        } else {
          float f = (float)va->as.floating;
          memcpy(&u, &f, sizeof(u));
        }
        raw = (uint64_t)u;
      } else if (from->bits == 64) {
        double d = va->as.floating;
        memcpy(&raw, &d, sizeof(raw));
      } else {
        ev_fail(ev, op, ANL_DIAG_UNSUPPORTED, "unsupported cast");
        return NULL;
      }
      return val_int(ev, to, raw);
    }
    if (from->kind == ANL_SEM_INT && to->kind == ANL_SEM_FLOAT) {
      const uint64_t raw = eval_u64(va) & int_mask(from->bits);
      if (to->bits == 32) {
        return val_float32_bits(ev, to, (uint32_t)raw);
      }
      double d = 0.0;
      if (to->bits == 64) {
        memcpy(&d, &raw, sizeof(d));
      } else {
        ev_fail(ev, op, ANL_DIAG_UNSUPPORTED, "unsupported cast");
        return NULL;
      }
      return val_float(ev, to, d);
    }
    if (from->kind == ANL_SEM_FLOAT && to->kind == ANL_SEM_FLOAT) {
      return val_float(ev, to, va->as.floating);
    }
  }
  if (from->kind == ANL_SEM_INT && to->kind == ANL_SEM_INT &&
      from->bits <= 64 && to->bits <= 64) {
    const anl_i128 numeric = from->is_signed
                                ? (anl_i128)eval_i64(va, from)
                                : (anl_i128)(eval_u64(va) & int_mask(from->bits));
    if (atom_is(items[1], "wrap") || atom_is(items[1], "bits")) {
      return val_int(ev, to, (uint64_t)numeric & int_mask(to->bits));
    }
    bool ok = true;
    if (to->is_signed) {
      const anl_i128 min = -((anl_i128)1 << (to->bits - 1u));
      const anl_i128 max = ((anl_i128)1 << (to->bits - 1u)) - 1;
      ok = numeric >= min && numeric <= max;
    } else {
      ok = numeric >= 0 && (anl_u128)numeric <= (anl_u128)int_mask(to->bits);
    }
    if (!ok) {
      return make_result(ev, to, false, NULL);
    }
    return make_result(ev, to, true,
                       val_int(ev, to, (uint64_t)numeric & int_mask(to->bits)));
  }
  if (from->kind == ANL_SEM_INT && to->kind == ANL_SEM_FLOAT) {
    const int64_t sv = eval_i64(va, from);
    const uint64_t uv = eval_u64(va) & int_mask(from->bits);
    const double d = from->is_signed ? (double)sv : (double)uv;
    anl_eval_value *v = val_float(ev, to, d);
    return checked ? make_result(ev, to, true, v) : v;
  }
  if (from->kind == ANL_SEM_FLOAT && to->kind == ANL_SEM_FLOAT) {
    anl_eval_value *v = val_float(ev, to, va->as.floating);
    return checked ? make_result(ev, to, true, v) : v;
  }
  if (from->kind == ANL_SEM_FLOAT && to->kind == ANL_SEM_INT && to->bits <= 64) {
    const double d = va->as.floating;
    bool ok = true;
    anl_i128 numeric = 0;
    if (d != d) {
      ok = false;
    } else if (to->is_signed) {
      const anl_i128 min = -((anl_i128)1 << (to->bits - 1u));
      const anl_i128 max = ((anl_i128)1 << (to->bits - 1u)) - 1;
      if (d < (double)min || d >= (double)max + 1.0) {
        ok = false;
      } else {
        numeric = (anl_i128)d;
      }
    } else {
      if (d < 0.0 || d >= (double)int_mask(to->bits) + 1.0) {
        ok = false;
      } else {
        numeric = (anl_i128)d;
      }
    }
    if (!ok) {
      return make_result(ev, to, false, NULL);
    }
    return make_result(ev, to, true,
                       val_int(ev, to, (uint64_t)numeric & int_mask(to->bits)));
  }
  ev_fail(ev, op, ANL_DIAG_UNSUPPORTED, "unsupported cast");
  return NULL;
}

static bool find_named_field(const anl_sexpr *decl, const anl_sexpr *name,
                             size_t *out_index, const anl_sexpr **out_field) {
  size_t idx = 0;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (!is_form(field, "field")) {
      continue;
    }
    if (atoms_equal(field->as.list.items[1], name)) {
      *out_index = idx;
      *out_field = field;
      return true;
    }
    idx += 1;
  }
  return false;
}

static bool find_enum_variant(const anl_sexpr *decl, const anl_sexpr *name,
                              size_t *out_index, const anl_sexpr **out_variant) {
  size_t idx = 0;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *variant = decl->as.list.items[i];
    if (atoms_equal(variant->as.list.items[1], name)) {
      *out_index = idx;
      *out_variant = variant;
      return true;
    }
    idx += 1;
  }
  return false;
}

static anl_eval_value *eval_make_struct(anl_eval_ctx *ev, anl_eval_frame *frame,
                                       const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  anl_sem_type *type = NULL;
  if (op->as.list.len < 3 || !eval_resolve_type(ev, items[1], &type) ||
      type->kind != ANL_SEM_NAMED || type->named->kind != ANL_NAMED_STRUCT) {
    ev_fail(ev, op, ANL_DIAG_TYPE_INVALID, "ffi/struct constructor needs a struct type");
    return NULL;
  }
  const anl_sexpr *decl = type->named->decl;
  size_t count = 0;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    if (is_form(decl->as.list.items[i], "field")) {
      count += 1;
    }
  }
  anl_eval_value **fields = (anl_eval_value **)ev_alloc(
      ev, count * sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
  if (fields == NULL) {
    return NULL;
  }
  memset(fields, 0, count * sizeof(anl_eval_value *));
  for (size_t i = 2; i < op->as.list.len; ++i) {
    const anl_sexpr *field = items[i];
    if (!is_list(field) || field->as.list.len != 3 ||
        !is_form(field, "field") || !is_atom(field->as.list.items[1])) {
      ev_fail(ev, field, ANL_DIAG_TYPE_INVALID, "invalid struct field constructor");
      return NULL;
    }
    size_t idx = 0;
    const anl_sexpr *decl_field = NULL;
    if (!find_named_field(decl, field->as.list.items[1], &idx, &decl_field) ||
        idx >= count) {
      ev_fail(ev, field, ANL_DIAG_UNKNOWN_NAME, "unknown struct field");
      return NULL;
    }
    (void)decl_field;
    anl_eval_value *v = frame_temp(ev, frame, field->as.list.items[2],
                                  field->as.list.items[2]);
    if (v == NULL) {
      return NULL;
    }
    fields[idx] = v;
  }
  anl_eval_value *out = val_new(ev, type);
  if (out != NULL) {
    out->as.aggregate.items = fields;
    out->as.aggregate.count = count;
  }
  return out;
}

static anl_eval_value *eval_dyn_make(anl_eval_ctx *ev, anl_eval_frame *frame,
                                     const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  if (op->as.list.len < 5u || !is_atom(items[1]) || !is_atom(items[3])) {
    ev_fail(ev, op, ANL_DIAG_TYPE_INVALID,
            "malformed dyn.make.concrete instruction");
    return NULL;
  }
  anl_eval_value *payload = frame_temp(ev, frame, items[4], items[4]);
  if (payload == NULL) return NULL;
  size_t sz = 0, al = 1;
  if (!eval_type_size_align(ev, payload->type, &sz, &al)) {
    ev_fail(ev, op, ANL_DIAG_TYPE_INVALID,
            "dyn.make concrete type has no layout");
    return NULL;
  }
  eval_alloc *alloc = eval_alloc_new(ev, sz, al, EVAL_ORIGIN_OWN);
  if (alloc == NULL) return NULL;
  alloc->root_type = payload->type;
  eval_dyn_vtable *vt = (eval_dyn_vtable *)ev_alloc(
      ev, sizeof(eval_dyn_vtable), _Alignof(eval_dyn_vtable));
  if (vt == NULL) return NULL;
  vt->trait = items[1];
  vt->type_key = items[3];
  vt->size = sz;
  vt->align = al;
  vt->slots = NULL;
  vt->slot_count = 0;
  const size_t slot_count = op->as.list.len - 5u;
  if (slot_count > 0u) {
    eval_dyn_slot *slots = (eval_dyn_slot *)ev_alloc(
        ev, slot_count * sizeof(eval_dyn_slot), _Alignof(eval_dyn_slot));
    if (slots == NULL) return NULL;
    memset(slots, 0, slot_count * sizeof(eval_dyn_slot));
    for (size_t i = 0; i < slot_count; ++i) {
      const anl_sexpr *slot = items[5u + i];
      if (!is_list(slot) || slot->as.list.len != 4u ||
          !atom_is(slot->as.list.items[0], "slot") ||
          !is_atom(slot->as.list.items[1]) ||
          !is_atom(slot->as.list.items[2]) ||
          !is_atom(slot->as.list.items[3])) {
        ev_fail(ev, slot, ANL_DIAG_TYPE_INVALID,
                "malformed dyn.make.concrete vtable slot");
        return NULL;
      }
      slots[i].method = slot->as.list.items[1];
      slots[i].symbol = slot->as.list.items[2];
      slots[i].has_receiver = atom_is(slot->as.list.items[3], "yes");
    }
    vt->slots = slots;
    vt->slot_count = slot_count;
  }
  anl_sem_type *dyn_type = rt_type_dyn(ev, items[1]);
  if (dyn_type == NULL) return NULL;
  anl_eval_value *out = val_new(ev, dyn_type);
  if (out == NULL) return NULL;
  out->as.dyn.data = payload;
  out->as.dyn.trait = items[1];
  out->as.dyn.vtable = vt;
  out->owner_alloc = alloc;
  return out;
}

static bool eval_function(anl_eval_ctx *ev, const char *name, size_t name_len,
                          anl_eval_value **args, size_t arg_count,
                          anl_eval_value **out);
static void eval_drop_value_tree(anl_eval_ctx *ev, anl_eval_value *value);

static anl_eval_value *eval_call_dyn_concrete(anl_eval_ctx *ev,
                                              anl_eval_frame *frame,
                                              const anl_sexpr *form) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len < 11u || !is_atom(items[3]) || !is_atom(items[4]) ||
      !is_atom(items[5])) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
            "malformed call.dyn.concrete instruction");
    return NULL;
  }
  size_t slot_index = 0;
  for (size_t i = 0; i < items[3]->as.atom.len; ++i) {
    unsigned char c = (unsigned char)items[3]->as.atom.data[i];
    if (c < '0' || c > '9') {
      ev_fail(ev, items[3], ANL_DIAG_TYPE_INVALID,
              "malformed call.dyn.concrete vtable slot");
      return NULL;
    }
    if (slot_index > ((size_t)-1 - (size_t)(c - '0')) / 10u) {
      ev_fail(ev, items[3], ANL_DIAG_TYPE_INVALID,
              "malformed call.dyn.concrete vtable slot");
      return NULL;
    }
    slot_index = slot_index * 10u + (size_t)(c - '0');
  }
  anl_eval_value *recv =
      frame_temp(ev, frame, items[10], items[10]);
  if (recv == NULL) return NULL;
  const bool recv_own = atom_is(items[4], "own");
  const bool recv_ref = atom_is(items[4], "ref");
  const bool recv_ref_mut = atom_is(items[4], "ref-mut");
  if (!recv_own && !recv_ref && !recv_ref_mut) {
    ev_fail(ev, items[4], ANL_DIAG_TYPE_INVALID,
            "malformed call.dyn.concrete receiver kind");
    return NULL;
  }
  anl_eval_value *dyn_val = NULL;
  if (recv_own) {
    if (recv->type == NULL || recv->type->kind != ANL_SEM_DYN) {
      ev_fail(ev, items[10], ANL_DIAG_TYPE_MISMATCH,
              "call.dyn receiver type mismatch");
      return NULL;
    }
    dyn_val = recv;
  } else {
    if (recv->type == NULL ||
        (recv_ref && recv->type->kind != ANL_SEM_REF) ||
        (recv_ref_mut && recv->type->kind != ANL_SEM_REF_MUT) ||
        recv->as.place == NULL || *recv->as.place == NULL ||
        (*recv->as.place)->type == NULL ||
        (*recv->as.place)->type->kind != ANL_SEM_DYN) {
      ev_fail(ev, items[10], ANL_DIAG_TYPE_MISMATCH,
              "call.dyn receiver type mismatch");
      return NULL;
    }
    dyn_val = *recv->as.place;
  }
  if (dyn_val->as.dyn.data == NULL || dyn_val->as.dyn.vtable == NULL) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
            "trait object receiver is not initialized");
    return NULL;
  }
  const eval_dyn_vtable *vt = dyn_val->as.dyn.vtable;
  if (slot_index >= vt->slot_count || vt->slots == NULL) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
            "call.dyn vtable slot is out of range");
    return NULL;
  }
  const eval_dyn_slot *slot = &vt->slots[slot_index];
  if (!slot->has_receiver || !is_atom(slot->symbol)) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
            "call.dyn vtable slot is not callable");
    return NULL;
  }
  anl_eval_value *payload = dyn_val->as.dyn.data;
  if (payload == NULL || payload->type == NULL) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
            "trait object payload is not initialized");
    return NULL;
  }
  const bool method_mut = atom_is(items[5], "mut");
  const anl_sexpr *region =
      (recv_ref || recv_ref_mut) ? recv->type->region : NULL;
  anl_sem_type *ref_type = rt_type_region_ref(
      ev, method_mut ? ANL_SEM_REF_MUT : ANL_SEM_REF, region,
      payload->type);
  if (ref_type == NULL) return NULL;
  anl_eval_value *ref = val_new(ev, ref_type);
  if (ref == NULL) return NULL;
  ref->as.place = &dyn_val->as.dyn.data;
  const size_t call_arg_count = len - 11u;
  const size_t total_args = call_arg_count + 1u;
  anl_eval_value **args = (anl_eval_value **)ev_alloc(
      ev, total_args * sizeof(anl_eval_value *),
      _Alignof(anl_eval_value *));
  if (args == NULL) return NULL;
  args[0] = ref;
  for (size_t i = 0; i < call_arg_count; ++i) {
    anl_eval_value *av =
        frame_temp(ev, frame, items[11u + i], items[11u + i]);
    if (av == NULL) return NULL;
    args[i + 1u] = av;
  }
  anl_eval_value *result = NULL;
  if (!eval_function(ev, slot->symbol->as.atom.data,
                     slot->symbol->as.atom.len, args, total_args,
                     &result)) {
    return NULL;
  }
  if (recv_own) {
    eval_drop_value_tree(ev, dyn_val);
  }
  return result;
}

static anl_eval_value *eval_make_enum(anl_eval_ctx *ev, anl_eval_frame *frame,
                                     const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  anl_sem_type *type = NULL;
  if (op->as.list.len < 3 || !is_atom(items[2]) ||
      !eval_resolve_type(ev, items[1], &type) ||
      type->kind != ANL_SEM_NAMED || type->named->kind != ANL_NAMED_ENUM) {
    ev_fail(ev, op, ANL_DIAG_TYPE_INVALID, "enum constructor needs an enum type");
    return NULL;
  }
  size_t variant_index = 0;
  const anl_sexpr *variant = NULL;
  if (!find_enum_variant(type->named->decl, items[2], &variant_index,
                         &variant)) {
    ev_fail(ev, items[2], ANL_DIAG_UNKNOWN_NAME, "unknown enum variant");
    return NULL;
  }
  size_t count = variant->as.list.len - 2u;
  anl_eval_value **fields = (anl_eval_value **)ev_alloc(
      ev, count * sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
  if (fields == NULL) {
    return NULL;
  }
  memset(fields, 0, count * sizeof(anl_eval_value *));
  size_t field_index = 0;
  for (size_t i = 2; i < variant->as.list.len; ++i, ++field_index) {
    const anl_sexpr *decl_field = variant->as.list.items[i];
    (void)decl_field;
  }
  for (size_t i = 3; i < op->as.list.len; ++i) {
    const anl_sexpr *field = items[i];
    size_t idx = 0;
    bool found = false;
    for (size_t j = 2; j < variant->as.list.len; ++j) {
      if (is_form(variant->as.list.items[j], "field") &&
          atoms_equal(variant->as.list.items[j]->as.list.items[1],
                      field->as.list.items[1])) {
        found = true;
        break;
      }
      idx += 1;
    }
    if (!found || idx >= count) {
      ev_fail(ev, field, ANL_DIAG_UNKNOWN_NAME, "unknown variant field");
      return NULL;
    }
    anl_eval_value *v = frame_temp(ev, frame, field->as.list.items[2],
                                  field->as.list.items[2]);
    if (v == NULL) {
      return NULL;
    }
    fields[idx] = v;
  }
  anl_eval_value *out = val_new(ev, type);
  if (out != NULL) {
    out->as.enum_value.variant = (int)variant_index;
    out->as.enum_value.items = fields;
    out->as.enum_value.count = count;
  }
  return out;
}

static anl_eval_value *eval_make_array(anl_eval_ctx *ev, anl_eval_frame *frame,
                                      const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  anl_sem_type *type = NULL;
  if (op->as.list.len < 2 || !eval_resolve_type(ev, items[1], &type) ||
      type->kind != ANL_SEM_ARRAY) {
    ev_fail(ev, op, ANL_DIAG_TYPE_INVALID, "array constructor needs an array type");
    return NULL;
  }
  const size_t count = type->length;
  anl_eval_value **elements = (anl_eval_value **)ev_alloc(
      ev, count * sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
  if (elements == NULL) {
    return NULL;
  }
  for (size_t i = 0; i < count; ++i) {
    anl_eval_value *v = frame_temp(ev, frame, items[i + 2], items[i + 2]);
    if (v == NULL) {
      return NULL;
    }
    elements[i] = v;
  }
  anl_eval_value *out = val_new(ev, type);
  if (out != NULL) {
    out->as.aggregate.items = elements;
    out->as.aggregate.count = count;
  }
  return out;
}

static anl_eval_value *eval_make_tag(anl_eval_ctx *ev, anl_eval_frame *frame,
                                    const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  anl_sem_type *type = NULL;
  if (op->as.list.len != 3 || !eval_resolve_type(ev, items[1], &type)) {
    ev_fail(ev, op, ANL_DIAG_TYPE_INVALID, "invalid tag form");
    return NULL;
  }
  anl_eval_value *value = eval_operand(ev, frame, items[2]);
  if (value == NULL) {
    return NULL;
  }
  anl_sem_type *u32 = rt_type_basic(ev, ANL_SEM_INT, 32, false);
  return val_int(ev, u32, (uint64_t)value->as.enum_value.variant);
}

static anl_eval_value *eval_index(anl_eval_ctx *ev, anl_eval_frame *frame,
                                 const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  if (op->as.list.len != 5) {
    ev_fail(ev, op, ANL_DIAG_TYPE_INVALID, "invalid index form");
    return NULL;
  }
  const anl_sexpr *head = items[0];
  const bool is_mut = atom_is(head, "index.checked.mut") ||
                      atom_is(head, "index.proven.mut");
  const bool checked = atom_is(head, "index.checked.shared") ||
                       atom_is(head, "index.checked.mut");
  anl_eval_value **slot = NULL;
  if (!resolve_place(ev, frame, items[3], &slot)) {
    return NULL;
  }
  anl_eval_value *container = read_place(ev, slot, items[3]);
  if (container == NULL) {
    return NULL;
  }
  if (container->type->kind != ANL_SEM_ARRAY &&
      container->type->kind != ANL_SEM_SLICE &&
      container->type->kind != ANL_SEM_SLICE_MUT) {
    ev_fail(ev, op, ANL_DIAG_UNSUPPORTED,
            "indexing requires an array or slice");
    return NULL;
  }
  anl_eval_value *idx_val = frame_temp(ev, frame, items[4], items[4]);
  if (idx_val == NULL) {
    return NULL;
  }
  const uint64_t idx = eval_u64(idx_val);
  anl_sem_type *elem = NULL;
  anl_eval_value **elements = NULL;
  size_t count = 0;
  if (container->type->kind == ANL_SEM_ARRAY) {
    elem = container->type->element;
    elements = container->as.aggregate.items;
    count = container->as.aggregate.count;
  } else {
    elem = container->type->inner;
    elements = container->as.slice.place;
    count = container->as.slice.length;
  }
  anl_sem_type *reftype = rt_type_region_ref(
      ev, is_mut ? ANL_SEM_REF_MUT : ANL_SEM_REF, items[1], elem);
  if (idx >= count) {
    if (checked) {
      return make_result(ev, reftype, false, NULL);
    }
    return eval_proven_trap(ev, ANL_TRAP_BOUNDS_MESSAGE);
  }
  anl_eval_value *ref = val_new(ev, reftype);
  if (ref == NULL) {
    return NULL;
  }
  ref->as.place = &elements[idx];
  if (checked) {
    return make_result(ev, reftype, true, ref);
  }
  return ref;
}

static anl_eval_value *eval_result_op(anl_eval_ctx *ev, anl_eval_frame *frame,
                                     const anl_sexpr *op) {
  const anl_sexpr **items = (const anl_sexpr **)op->as.list.items;
  if (op->as.list.len != 2) {
    ev_fail(ev, op, ANL_DIAG_TYPE_INVALID, "invalid result form");
    return NULL;
  }
  const anl_sexpr *head = items[0];
  if (atom_is(head, "result.make-ok")) {
    anl_eval_value *v = frame_temp(ev, frame, items[1], items[1]);
    if (v == NULL) {
      return NULL;
    }
    return make_result(ev, v->type, true, v);
  }
  if (atom_is(head, "result.make-err")) {
    anl_sem_type *rt = NULL;
    if (!eval_resolve_type(ev, items[1], &rt)) {
      return NULL;
    }
    if (rt == NULL || rt->kind != ANL_SEM_RESULT) {
      ev_fail(ev, items[1], ANL_DIAG_TYPE_MISMATCH,
              "result.make-err requires a (result T) type");
      return NULL;
    }
    return make_result(ev, rt->inner, false, NULL);
  }
  if (atom_is(head, "result.is-ok")) {
    anl_eval_value *r = eval_operand(ev, frame, items[1]);
    if (r == NULL) {
      return NULL;
    }
    if (r->type == NULL || r->type->kind != ANL_SEM_RESULT) {
      ev_fail(ev, items[1], ANL_DIAG_TYPE_MISMATCH,
              "result operation requires a result value");
      return NULL;
    }
    return val_bool(ev, r->as.result.ok);
  }
  anl_eval_value *r = frame_temp(ev, frame, items[1], items[1]);
  if (r == NULL) {
    return NULL;
  }
  if (atom_is(head, "result.take-ok")) {
    if (!r->as.result.ok || r->as.result.payload == NULL) {
      ev_fail(ev, op, ANL_DIAG_E_CONTROL_FLOW, "result is not ok");
      return NULL;
    }
    return r->as.result.payload;
  }
  return val_unit(ev);
}

static bool eval_vec_field_lookup(const anl_sem_type *type, const char *name,
                                  size_t *out) {
  if (type == NULL || type->kind != ANL_SEM_NAMED || type->named == NULL ||
      type->named->kind != ANL_NAMED_STRUCT) {
    return false;
  }
  const anl_sexpr *decl = type->named->decl;
  const size_t n = strlen(name);
  size_t idx = 0;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *field = decl->as.list.items[i];
    if (!is_form(field, "field") || field->as.list.len != 3) continue;
    const anl_sexpr *fname = field->as.list.items[1];
    if (is_atom(fname) && fname->as.atom.len == n &&
        memcmp(fname->as.atom.data, name, n) == 0) {
      *out = idx;
      return true;
    }
    idx += 1u;
  }
  return false;
}

static uint64_t eval_bytes_read_le(const unsigned char *data, size_t off,
                                   size_t width) {
  uint64_t value = 0;
  for (size_t i = 0; i < width; ++i) {
    value |= (uint64_t)data[off + i] << (8u * i);
  }
  return value;
}

static anl_eval_value *eval_bytes_borrow_elem(anl_eval_ctx *ev,
                                              anl_eval_frame *frame,
                                              const anl_sexpr *form) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  if (form->as.list.len != 6) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
            "invalid bytes.borrow_elem instruction");
    return NULL;
  }
  const bool is_mut = atom_is(items[0], "bytes.borrow_elem.mut");
  anl_sem_type *elem = NULL;
  if (!eval_resolve_type(ev, items[1], &elem) || elem == NULL) {
    return NULL;
  }
  anl_sem_type *ref_type = rt_type_region_ref(
      ev, is_mut ? ANL_SEM_REF_MUT : ANL_SEM_REF, items[2], elem);
  if (ref_type == NULL) {
    return NULL;
  }
  anl_eval_value *src = eval_operand(ev, frame, items[4]);
  if (src == NULL) {
    return NULL;
  }
  if ((src->type == NULL) ||
      (is_mut ? src->type->kind != ANL_SEM_REF_MUT
              : src->type->kind != ANL_SEM_REF) ||
      src->as.place == NULL || *src->as.place == NULL) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
            "bytes.borrow_elem requires a compatible reference");
    return NULL;
  }
  anl_eval_value *vec = *src->as.place;
  anl_eval_value *idx_val = frame_temp(ev, frame, items[5], items[5]);
  if (idx_val == NULL || idx_val->type == NULL ||
      idx_val->type->kind != ANL_SEM_INT) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
            "bytes.borrow_elem requires a u64 index");
    return NULL;
  }
  const uint64_t idx = idx_val->as.integer & int_mask(idx_val->type->bits);
  size_t sz = 0, al = 1;
  if (!eval_type_size_align(ev, elem, &sz, &al) ||
      elem->kind != ANL_SEM_INT || elem->is_signed ||
      (sz != 1u && sz != 4u && sz != 8u)) {
    return make_result(ev, ref_type, false, NULL);
  }
  size_t buf_i = 0, len_i = 0, cap_i = 0;
  if (vec == NULL || vec->type == NULL ||
      !eval_vec_field_lookup(vec->type, "buf", &buf_i) ||
      !eval_vec_field_lookup(vec->type, "len", &len_i) ||
      !eval_vec_field_lookup(vec->type, "cap", &cap_i) ||
      buf_i >= vec->as.aggregate.count ||
      len_i >= vec->as.aggregate.count ||
      cap_i >= vec->as.aggregate.count ||
      vec->as.aggregate.items[buf_i] == NULL ||
      vec->as.aggregate.items[len_i] == NULL ||
      vec->as.aggregate.items[cap_i] == NULL) {
    return make_result(ev, ref_type, false, NULL);
  }
  anl_eval_value *bufv = vec->as.aggregate.items[buf_i];
  anl_eval_value *lenv = vec->as.aggregate.items[len_i];
  anl_eval_value *capv = vec->as.aggregate.items[cap_i];
  if (bufv->type == NULL || lenv->type == NULL || capv->type == NULL ||
      bufv->type->kind != ANL_SEM_INT || lenv->type->kind != ANL_SEM_INT ||
      capv->type->kind != ANL_SEM_INT) {
    return make_result(ev, ref_type, false, NULL);
  }
  const intptr_t hraw = (intptr_t)raw_signed(bufv->as.integer, 64);
  const uint64_t vlen = lenv->as.integer & int_mask(lenv->type->bits);
  const uint64_t vcap = capv->as.integer & int_mask(capv->type->bits);
  if (hraw <= 0) {
    return make_result(ev, ref_type, false, NULL);
  }
  eval_bytes *owner = eval_bytes_find_live(ev, hraw);
  if (owner == NULL || owner->data == NULL || owner->len < 16u) {
    return make_result(ev, ref_type, false, NULL);
  }
  const uint64_t hcap = eval_bytes_read_le(owner->data, 0, 8);
  const uint64_t hlen = eval_bytes_read_le(owner->data, 8, 8);
  if (hcap < 1u || hcap > 1048576u) {
    return make_result(ev, ref_type, false, NULL);
  }
  const uint64_t need = 16u + hcap * (uint64_t)sz;
  if ((uint64_t)owner->len != need || hlen > hcap || hcap != vcap ||
      hlen != vlen || idx >= hlen) {
    return make_result(ev, ref_type, false, NULL);
  }
  if (eval_backing_attach(ev, owner, false, owner->data, owner->cap) == NULL) {
    return NULL;
  }
  const size_t off = 16u + (size_t)idx * sz;
  if (off > owner->len || sz > owner->len - off) {
    return make_result(ev, ref_type, false, NULL);
  }
  anl_eval_value **cell_slot = (anl_eval_value **)ev_alloc(
      ev, sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
  struct eval_mem_cell *cell = (struct eval_mem_cell *)ev_alloc(
      ev, sizeof(*cell), _Alignof(struct eval_mem_cell));
  if (cell_slot == NULL || cell == NULL) {
    return NULL;
  }
  *cell_slot = NULL;
  memset(cell, 0, sizeof(*cell));
  cell->slot = cell_slot;
  cell->owner = owner;
  cell->offset = off;
  cell->width = sz;
  cell->type = elem;
  cell->next = ev->mem_cells;
  ev->mem_cells = cell;
  if (!eval_mem_cell_refresh(ev, cell)) {
    return NULL;
  }
  anl_eval_value *ref = val_new(ev, ref_type);
  if (ref == NULL) {
    return NULL;
  }
  ref->as.place = cell_slot;
  return make_result(ev, ref_type, true, ref);
}

static bool eval_function(anl_eval_ctx *ev, const char *name, size_t name_len,
                          anl_eval_value **args, size_t arg_count,
                          anl_eval_value **out);

static const anl_sexpr *find_function_decl(anl_type_checker *chk,
                                          const char *name, size_t name_len) {
  for (const anl_fn_entry *e = chk->functions; e != NULL; e = e->next) {
    if (e->name != NULL && e->name->as.atom.len == name_len &&
        memcmp(e->name->as.atom.data, name, name_len) == 0) {
      return e->decl;
    }
  }
  return NULL;
}

static bool eval_build_fn_table(anl_eval_ctx *ev) {
  if (ev->fn_table_ready) {
    return true;
  }
  ev->fn_table_ready = true;
  size_t count = 0;
  for (const anl_fn_entry *e = ev->chk->functions; e != NULL; e = e->next) {
    count += 1;
  }
  ev->fn_count = count;
  if (count == 0) {
    ev->fn_table = NULL;
    return true;
  }
  ev->fn_table = (const anl_fn_entry **)ev_alloc(
      ev, count * sizeof(*ev->fn_table), _Alignof(const anl_fn_entry *));
  if (ev->fn_table == NULL) {
    return false;
  }
  size_t i = 0;
  for (const anl_fn_entry *e = ev->chk->functions; e != NULL; e = e->next) {
    ev->fn_table[i++] = e;
  }
  return true;
}

static bool eval_fn_table_find(anl_eval_ctx *ev, const anl_sexpr *name,
                               size_t *out_index) {
  if (!is_atom(name)) {
    return false;
  }
  for (size_t i = 0; i < ev->fn_count; ++i) {
    const anl_fn_entry *e = ev->fn_table[i];
    if (e != NULL && e->name != NULL && is_atom(e->name) &&
        atoms_equal(e->name, name)) {
      *out_index = i;
      return true;
    }
  }
  return false;
}

static bool switch_case_matches(anl_eval_value *scrutinee,
                                const anl_sexpr *case_value) {
  if (scrutinee->type->kind == ANL_SEM_BOOL) {
    if (atom_is(case_value, "true")) {
      return scrutinee->as.boolean;
    }
    if (atom_is(case_value, "false")) {
      return !scrutinee->as.boolean;
    }
    return false;
  }
  if (scrutinee->type->kind != ANL_SEM_INT) {
    return false;
  }
  bool ok = false;
  const int64_t v = parse_int_atom(case_value, scrutinee->type->is_signed, &ok);
  if (!ok) {
    return false;
  }
  if (scrutinee->type->is_signed) {
    return eval_i64(scrutinee, scrutinee->type) == v;
  }
  return (eval_u64(scrutinee) & int_mask(scrutinee->type->bits)) ==
         (uint64_t)v;
}

static bool find_block_index(anl_fn_ctx *fc, const anl_sexpr *label,
                             size_t *out) {
  for (size_t i = 0; i < fc->block_count; ++i) {
    if (atoms_equal(fc->blocks[i].label, label)) {
      *out = i;
      return true;
    }
  }
  return false;
}


#define FFI_MAX_CALLBACKS 16
#define FFI_STR_IMPL(x) #x
#define FFI_STR(x) FFI_STR_IMPL(x)

typedef struct ffi_cb_binding {
  anl_eval_ctx *eval;
  const anl_fn_entry *entry;
} ffi_cb_binding;

static ffi_cb_binding g_cb_bindings[FFI_MAX_CALLBACKS];

static void ffi_cb_bindings_restore(const ffi_cb_binding *saved) {
  memcpy(g_cb_bindings, saved, sizeof(g_cb_bindings));
}

typedef struct ffi_cb_arg {
  uint64_t bits;
  double d;
} ffi_cb_arg;

typedef struct ffi_cb_result {
  uint64_t bits;
  double d;
} ffi_cb_result;

typedef struct ffi_arg_plan {
  bool is_callback;
  bool is_aggregate;
  bool is_float;
  bool on_stack;
  size_t stack_off;
  size_t stack_size;
  unsigned eightbytes;
  anl_ffi_abi_class cls[2];
  unsigned gp_slot[2];
  unsigned sse_slot[2];
  size_t callback_slot;
  const anl_fn_entry *callback_entry;
  uint64_t callback_bits;
} ffi_arg_plan;

#define FFI_CTY_I uint64_t
#define FFI_CTY_F32 float
#define FFI_CTY_F64 double
#define FFI_CAT_NUM_I 0
#define FFI_CAT_NUM_F32 1
#define FFI_CAT_NUM_F64 2

#define FFI_CAT3(SLOT, X)                                                      \
  X(SLOT, 0, I, I, I) X(SLOT, 1, I, I, F32) X(SLOT, 2, I, I, F64)            \
  X(SLOT, 3, I, F32, I) X(SLOT, 4, I, F32, F32) X(SLOT, 5, I, F32, F64)      \
  X(SLOT, 6, I, F64, I) X(SLOT, 7, I, F64, F32) X(SLOT, 8, I, F64, F64)      \
  X(SLOT, 9, F32, I, I) X(SLOT, 10, F32, I, F32) X(SLOT, 11, F32, I, F64)    \
  X(SLOT, 12, F32, F32, I) X(SLOT, 13, F32, F32, F32)                        \
  X(SLOT, 14, F32, F32, F64) X(SLOT, 15, F32, F64, I)                        \
  X(SLOT, 16, F32, F64, F32) X(SLOT, 17, F32, F64, F64)                      \
  X(SLOT, 18, F64, I, I) X(SLOT, 19, F64, I, F32) X(SLOT, 20, F64, I, F64)   \
  X(SLOT, 21, F64, F32, I) X(SLOT, 22, F64, F32, F32)                        \
  X(SLOT, 23, F64, F32, F64) X(SLOT, 24, F64, F64, I)                        \
  X(SLOT, 25, F64, F64, F32) X(SLOT, 26, F64, F64, F64)

#define FFI_SLOT_LIST(X)                                                       \
  X(0) X(1) X(2) X(3) X(4) X(5) X(6) X(7)                                    \
  X(8) X(9) X(10) X(11) X(12) X(13) X(14) X(15)

static anl_sem_type *rt_type_ffi_agg(anl_eval_ctx *ev,
                                    const anl_ffi_type *ffi) {
  anl_sem_type *t = rt_type_new(ev, ANL_SEM_FFI_AGG);
  if (t != NULL) {
    t->ffi_desc = ffi->desc;
    t->ffi_size = ffi->size;
    t->ffi_align = ffi->align;
  }
  return t;
}

static anl_sem_type *rt_type_library(anl_eval_ctx *ev, const anl_sexpr *region,
                                    const char *name, size_t len) {
  anl_sem_type *t = rt_type_new(ev, ANL_SEM_LIBRARY);
  if (t != NULL) {
    t->region = region;
    t->library_name = name;
    t->library_name_len = len;
  }
  return t;
}

static anl_sem_type *rt_type_extern_fn(anl_eval_ctx *ev,
                                      const anl_sexpr *region,
                                      const anl_ffi_function *fn) {
  anl_sem_type *t = rt_type_new(ev, ANL_SEM_EXTERN_FN);
  if (t != NULL) {
    t->region = region;
    t->ffi_fn = fn;
  }
  return t;
}

static anl_sem_type *rt_type_callback(anl_eval_ctx *ev, const void *entry) {
  anl_sem_type *t = rt_type_new(ev, ANL_SEM_CALLBACK_FN);
  if (t != NULL) {
    t->callback_fn = entry;
  }
  return t;
}

static bool ffi_runtime_core_type(anl_eval_ctx *ev, const anl_ffi_type *ffi,
                                  anl_sem_type **out) {
  *out = NULL;
  switch (ffi->kind) {
    case ANL_FFI_INT:
      if (ffi->bits > 64) {
        return false;
      }
      *out = rt_type_basic(ev, ANL_SEM_INT, ffi->bits, ffi->is_signed);
      return *out != NULL;
    case ANL_FFI_BOOL:
      *out = rt_type_basic(ev, ANL_SEM_BOOL, 0, false);
      return *out != NULL;
    case ANL_FFI_FLOAT:
      *out = rt_type_basic(ev, ANL_SEM_FLOAT, ffi->bits, false);
      return *out != NULL;
    case ANL_FFI_POINTER:
      *out = rt_type_wrapped(ev, ANL_SEM_PTR,
                             rt_type_basic(ev, ANL_SEM_INT, 8, false));
      return *out != NULL;
    case ANL_FFI_AGGREGATE:
      if (ffi->desc == NULL) {
        if (ffi->array_element == NULL || ffi->array_count == 0u ||
            ffi->size == 0u) {
          return false;
        }
        anl_sem_type *element = NULL;
        if (!ffi_runtime_core_type(ev, ffi->array_element, &element)) {
          return false;
        }
        anl_sem_type *arr = rt_type_new(ev, ANL_SEM_ARRAY);
        if (arr == NULL) {
          return false;
        }
        arr->element = element;
        arr->length = ffi->array_count;
        *out = arr;
        return true;
      }
      if (ffi->size == 0) {
        return false;
      }
      *out = rt_type_ffi_agg(ev, ffi);
      return *out != NULL;
    default:
      return false;
  }
}

static bool ffi_scalar_supported(const anl_ffi_type *ft) {
  switch (ft->kind) {
    case ANL_FFI_INT:
      return (ft->bits == 8 || ft->bits == 16 || ft->bits == 32 ||
              ft->bits == 64) &&
             ft->size > 0 && ft->size <= 8;
    case ANL_FFI_BOOL:
      return ft->size > 0 && ft->size <= 8;
    case ANL_FFI_FLOAT:
      return (ft->bits == 32 && ft->size == 4) ||
             (ft->bits == 64 && ft->size == 8);
    case ANL_FFI_POINTER:
      return ft->size > 0 && ft->size <= 8;
    default:
      return false;
  }
}

static bool ffi_decode_scalar(anl_eval_ctx *ev, const anl_ffi_type *ft,
                              const uint8_t *bytes, size_t avail,
                              anl_eval_value **out) {
  *out = NULL;
  if (!ffi_scalar_supported(ft) || avail < ft->size) {
    return false;
  }
  anl_sem_type *type = NULL;
  if (!ffi_runtime_core_type(ev, ft, &type) || type == NULL) {
    return false;
  }
  anl_eval_value *v = val_new(ev, type);
  if (v == NULL) {
    return false;
  }
  if (ft->kind == ANL_FFI_BOOL) {
    v->as.boolean = bytes[0] != 0;
  } else if (ft->kind == ANL_FFI_INT) {
    const uint64_t raw = eval_read_le(bytes, ft->size);
    v->as.integer = raw & int_mask(ft->bits);
  } else if (ft->kind == ANL_FFI_FLOAT) {
    if (ft->bits == 32) {
      const uint32_t raw = (uint32_t)eval_read_le(bytes, 4);
      float f = 0.0f;
      memcpy(&f, &raw, sizeof(f));
      v->f32_bits = raw;
      v->as.floating = (double)f;
    } else {
      const uint64_t raw = eval_read_le(bytes, 8);
      double d = 0.0;
      memcpy(&d, &raw, sizeof(d));
      v->as.floating = d;
    }
  } else {
    v->as.integer = eval_read_le(bytes, ft->size);
  }
  *out = v;
  return true;
}

static bool ffi_decode_value(anl_eval_ctx *ev, const anl_ffi_type *ft,
                             const uint8_t *bytes, size_t base, size_t total,
                             anl_eval_value **out, unsigned depth) {
  *out = NULL;
  if (depth > 16u || ft->size == 0 || base > total ||
      ft->size > total - base) {
    return false;
  }
  if (ft->kind != ANL_FFI_AGGREGATE) {
    return ffi_decode_scalar(ev, ft, bytes + base, total - base, out);
  }
  if (ft->desc == NULL) {
    if (ft->array_element == NULL || ft->array_count == 0u ||
        ft->array_element->size == 0u) {
      return false;
    }
    const size_t count = ft->array_count;
    if (count > (size_t)-1 / sizeof(anl_eval_value *)) {
      return false;
    }
    anl_eval_value **items = (anl_eval_value **)ev_alloc(
        ev, count * sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
    if (items == NULL) {
      return false;
    }
    memset(items, 0, count * sizeof(anl_eval_value *));
    for (size_t i = 0; i < count; ++i) {
      if (ft->array_element->size > 0u &&
          i > ((size_t)-1 - base) / ft->array_element->size) {
        return false;
      }
      const size_t off = base + i * ft->array_element->size;
      if (off > total ||
          ft->array_element->size > total - off ||
          !ffi_decode_value(ev, ft->array_element, bytes, off, total,
                            &items[i], depth + 1u)) {
        return false;
      }
    }
    anl_sem_type *type = NULL;
    if (!ffi_runtime_core_type(ev, ft, &type) || type == NULL) {
      return false;
    }
    anl_eval_value *agg = val_new(ev, type);
    if (agg == NULL) {
      return false;
    }
    agg->as.aggregate.items = items;
    agg->as.aggregate.count = count;
    *out = agg;
    return true;
  }
  const size_t count = anl_ffi_type_desc_field_count(ft->desc);
  if (count == 0) {
    return false;
  }
  anl_eval_value **items = (anl_eval_value **)ev_alloc(
      ev, count * sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
  if (items == NULL) {
    return false;
  }
  memset(items, 0, count * sizeof(anl_eval_value *));
  for (size_t i = 0; i < count; ++i) {
    const anl_ffi_field_info *fi = anl_ffi_type_desc_field(ft->desc, i);
    if (fi == NULL || fi->offset > ft->size ||
        fi->type.size > ft->size - fi->offset) {
      return false;
    }
    anl_eval_value *fv = NULL;
    if (!ffi_decode_value(ev, &fi->type, bytes, base + fi->offset, total, &fv,
                          depth + 1u)) {
      return false;
    }
    items[i] = fv;
  }
  anl_sem_type *type = NULL;
  if (!ffi_runtime_core_type(ev, ft, &type) || type == NULL) {
    return false;
  }
  anl_eval_value *agg = val_new(ev, type);
  if (agg == NULL) {
    return false;
  }
  agg->as.aggregate.items = items;
  agg->as.aggregate.count = count;
  *out = agg;
  return true;
}

static bool ffi_encode_value(anl_eval_ctx *ev, const anl_ffi_type *ft,
                             const anl_eval_value *value, uint8_t *bytes,
                             size_t base, size_t total, unsigned depth) {
  (void)ev;
  if (depth > 16u || value == NULL || ft->size == 0 || base > total ||
      ft->size > total - base) {
    return false;
  }
  if (ft->kind != ANL_FFI_AGGREGATE) {
    if (!ffi_scalar_supported(ft)) {
      return false;
    }
    uint8_t *dst = bytes + base;
    if (ft->kind == ANL_FFI_BOOL) {
      bool b = false;
      if (value->type == NULL) {
        return false;
      }
      if (value->type->kind == ANL_SEM_BOOL) {
        b = value->as.boolean;
      } else if (value->type->kind == ANL_SEM_INT) {
        b = value->as.integer != 0;
      } else {
        return false;
      }
      memset(dst, 0, ft->size);
      dst[0] = b ? 1u : 0u;
      return true;
    }
    if (ft->kind == ANL_FFI_INT) {
      if (value->type == NULL || value->type->kind != ANL_SEM_INT) {
        return false;
      }
      eval_write_le(dst, value->as.integer & int_mask(ft->bits), ft->size);
      return true;
    }
    if (ft->kind == ANL_FFI_FLOAT) {
      if (value->type == NULL || value->type->kind != ANL_SEM_FLOAT) {
        return false;
      }
      if (ft->bits == 32) {
        uint32_t bits = 0;
        if (value->type->kind == ANL_SEM_FLOAT && value->type->bits == 32u) {
          bits = value->f32_bits;
        } else {
          float f = (float)value->as.floating;
          memcpy(&bits, &f, sizeof(bits));
        }
        eval_write_le(dst, (uint64_t)bits, 4);
      } else {
        double d = value->as.floating;
        uint64_t bits = 0;
        memcpy(&bits, &d, sizeof(bits));
        eval_write_le(dst, bits, 8);
      }
      return true;
    }
    if (ft->kind == ANL_FFI_POINTER) {
      if (value->type == NULL ||
          (value->type->kind != ANL_SEM_PTR &&
           value->type->kind != ANL_SEM_PTR_MUT)) {
        return false;
      }
      eval_write_le(dst, value->as.integer, ft->size);
      return true;
    }
    return false;
  }
  if (ft->desc == NULL) {
    if (ft->array_element == NULL || ft->array_count == 0u ||
        ft->array_element->size == 0u || value->type == NULL ||
        value->type->kind != ANL_SEM_ARRAY ||
        value->as.aggregate.count != ft->array_count ||
        (ft->array_count > 0u && value->as.aggregate.items == NULL)) {
      return false;
    }
    for (size_t i = 0; i < ft->array_count; ++i) {
      if (ft->array_element->size > 0u &&
          i > ((size_t)-1 - base) / ft->array_element->size) {
        return false;
      }
      const size_t off = base + i * ft->array_element->size;
      if (off > total || ft->array_element->size > total - off ||
          !ffi_encode_value(ev, ft->array_element,
                            value->as.aggregate.items[i], bytes, off, total,
                            depth + 1u)) {
        return false;
      }
    }
    return true;
  }
  if (value->type == NULL || value->type->kind != ANL_SEM_FFI_AGG) {
    return false;
  }
  const size_t count = anl_ffi_type_desc_field_count(ft->desc);
  if (count == 0 || value->as.aggregate.count != count ||
      value->as.aggregate.items == NULL) {
    return false;
  }
  for (size_t i = 0; i < count; ++i) {
    const anl_ffi_field_info *fi = anl_ffi_type_desc_field(ft->desc, i);
    if (fi == NULL || fi->offset > ft->size ||
        fi->type.size > ft->size - fi->offset) {
      return false;
    }
    if (!ffi_encode_value(ev, &fi->type, value->as.aggregate.items[i], bytes,
                          base + fi->offset, total, depth + 1u)) {
      return false;
    }
  }
  return true;
}

static ffi_cb_result callback_dispatch(size_t slot, const ffi_cb_arg *args) {
  ffi_cb_result out = {0u, 0.0};
  if (slot >= FFI_MAX_CALLBACKS) {
    return out;
  }
  anl_eval_ctx *ev = g_cb_bindings[slot].eval;
  const anl_fn_entry *entry = g_cb_bindings[slot].entry;
  if (ev == NULL || entry == NULL) {
    return out;
  }
  const anl_sexpr *params = find_fn_field(entry->decl, "params");
  const anl_sexpr *ret = find_fn_field(entry->decl, "ret");
  if (params == NULL || ret == NULL || ret->as.list.len != 2 ||
      params->as.list.len < 1) {
    return out;
  }
  const size_t param_count = params->as.list.len - 1u;
  if (param_count > 6u) {
    return out;
  }
  anl_eval_value *values[6] = {NULL, NULL, NULL, NULL, NULL, NULL};
  for (size_t i = 0; i < param_count; ++i) {
    const anl_sexpr *param = params->as.list.items[i + 1];
    if (!is_list(param) || param->as.list.len != 2) {
      return out;
    }
    anl_sem_type *ptype = NULL;
    if (!eval_resolve_type(ev, param->as.list.items[1], &ptype) ||
        ptype == NULL) {
      return out;
    }
    if (ptype->kind == ANL_SEM_BOOL) {
      values[i] = val_bool(ev, (args[i].bits & 0xffu) != 0);
    } else if (ptype->kind == ANL_SEM_INT && ptype->bits <= 64) {
      values[i] = val_int(ev, ptype, args[i].bits);
    } else if (ptype->kind == ANL_SEM_FLOAT) {
      values[i] = val_float(ev, ptype, args[i].d);
    } else if (ptype->kind == ANL_SEM_PTR ||
               ptype->kind == ANL_SEM_PTR_MUT) {
      values[i] = val_new(ev, ptype);
      if (values[i] != NULL) {
        values[i]->as.integer = args[i].bits;
      }
    } else {
      return out;
    }
    if (values[i] == NULL) {
      return out;
    }
  }
  anl_eval_value *result = NULL;
  if (!eval_function(ev, entry->name->as.atom.data, entry->name->as.atom.len,
                     values, param_count, &result) ||
      result == NULL) {
    return out;
  }
  anl_sem_type *rtype = NULL;
  if (!eval_resolve_type(ev, ret->as.list.items[1], &rtype) ||
      rtype == NULL) {
    return out;
  }
  if (rtype->kind == ANL_SEM_BOOL) {
    out.bits = result->as.boolean ? 1u : 0u;
  } else if (rtype->kind == ANL_SEM_INT) {
    out.bits = result->as.integer;
  } else if (rtype->kind == ANL_SEM_FLOAT) {
    out.d = result->as.floating;
  } else if (rtype->kind == ANL_SEM_PTR ||
             rtype->kind == ANL_SEM_PTR_MUT) {
    out.bits = result->as.integer;
  } else if (rtype->kind == ANL_SEM_UNIT) {
    out.bits = 0u;
  }
  return out;
}

#define FFI_CB_PUT_I(i, v) ((void)(a[i].bits = (uint64_t)(v)))
#define FFI_CB_PUT_F32(i, v) ((void)(a[i].d = (double)(v)))
#define FFI_CB_PUT_F64(i, v) ((void)(a[i].d = (v)))
#define FFI_CB_PUT(C, i, v) FFI_CB_PUT_##C(i, v)
#define FFI_CB_RETURN_i(r) return (r).bits
#define FFI_CB_RETURN_f32(r) return (float)(r).d
#define FFI_CB_RETURN_f64(r) return (r).d
#define FFI_CB_RETURN_v(r)                                                    \
  do {                                                                        \
    (void)(r);                                                                \
    return;                                                                   \
  } while (0)
#define FFI_CB_RETURN(TAG, r) FFI_CB_RETURN_##TAG(r)

#define FFI_DEF_CB_ONE(SLOT, RET, TAG, C0, C1, C2)                            \
  static RET ffi_cb_##SLOT##_##TAG##_##C0##_##C1##_##C2(                      \
      FFI_CTY_##C0 v0, FFI_CTY_##C1 v1, FFI_CTY_##C2 v2) {                    \
    ffi_cb_arg a[3];                                                          \
    memset(a, 0, sizeof(a));                                                  \
    FFI_CB_PUT(C0, 0, v0);                                                    \
    FFI_CB_PUT(C1, 1, v1);                                                    \
    FFI_CB_PUT(C2, 2, v2);                                                    \
    ffi_cb_result r = callback_dispatch((size_t)(SLOT), a);                   \
    FFI_CB_RETURN(TAG, r);                                                    \
  }

#define FFI_DEF_CB_IDX(SLOT, IDX, C0, C1, C2)                                 \
  FFI_DEF_CB_ONE(SLOT, uint64_t, i, C0, C1, C2)                               \
  FFI_DEF_CB_ONE(SLOT, float, f32, C0, C1, C2)                                \
  FFI_DEF_CB_ONE(SLOT, double, f64, C0, C1, C2)                               \
  FFI_DEF_CB_ONE(SLOT, void, v, C0, C1, C2)
#define FFI_DEF_CB_SLOT(SLOT) FFI_CAT3(SLOT, FFI_DEF_CB_IDX)
FFI_SLOT_LIST(FFI_DEF_CB_SLOT)

#define FFI_DEF_CB6_ONE(SLOT, RET, TAG)                                       \
  static RET ffi_cb6_##SLOT##_##TAG(uint64_t v0, uint64_t v1, uint64_t v2,    \
                                    uint64_t v3, uint64_t v4, uint64_t v5) {  \
    ffi_cb_arg a[6];                                                          \
    memset(a, 0, sizeof(a));                                                  \
    a[0].bits = v0;                                                           \
    a[1].bits = v1;                                                           \
    a[2].bits = v2;                                                           \
    a[3].bits = v3;                                                           \
    a[4].bits = v4;                                                           \
    a[5].bits = v5;                                                           \
    ffi_cb_result r = callback_dispatch((size_t)(SLOT), a);                   \
    FFI_CB_RETURN(TAG, r);                                                    \
  }
#define FFI_DEF_CB6_SLOT(SLOT)                                                \
  FFI_DEF_CB6_ONE(SLOT, uint64_t, i)                                          \
  FFI_DEF_CB6_ONE(SLOT, float, f32)                                           \
  FFI_DEF_CB6_ONE(SLOT, double, f64)                                          \
  FFI_DEF_CB6_ONE(SLOT, void, v)
FFI_SLOT_LIST(FFI_DEF_CB6_SLOT)

static bool g_ffi_cb_tables_ready = false;
static uint64_t ffi_cb_table_i[FFI_MAX_CALLBACKS][3][3][3];
static uint64_t ffi_cb_table_f32[FFI_MAX_CALLBACKS][3][3][3];
static uint64_t ffi_cb_table_f64[FFI_MAX_CALLBACKS][3][3][3];
static uint64_t ffi_cb_table_v[FFI_MAX_CALLBACKS][3][3][3];
static uint64_t ffi_cb6_bits_i[FFI_MAX_CALLBACKS];
static uint64_t ffi_cb6_bits_f32[FFI_MAX_CALLBACKS];
static uint64_t ffi_cb6_bits_f64[FFI_MAX_CALLBACKS];
static uint64_t ffi_cb6_bits_v[FFI_MAX_CALLBACKS];

static void ffi_cb_tables_init(void) {
  if (g_ffi_cb_tables_ready) {
    return;
  }
  g_ffi_cb_tables_ready = true;
#define FFI_CB_STORE_ONE(SLOT, RET, TAG, C0, C1, C2)                          \
  do {                                                                        \
    typedef RET (*ffi_cb_fp_t)(FFI_CTY_##C0, FFI_CTY_##C1, FFI_CTY_##C2);     \
    ffi_cb_fp_t fp = ffi_cb_##SLOT##_##TAG##_##C0##_##C1##_##C2;              \
    uint64_t ffi_bits_ = 0;                                                   \
    const size_t ffi_fp_n_ = sizeof(fp) < sizeof(ffi_bits_)                   \
                                 ? sizeof(fp)                                 \
                                 : sizeof(ffi_bits_);                         \
    memcpy(&ffi_bits_, &fp, ffi_fp_n_);                                       \
    ffi_cb_table_##TAG[SLOT][FFI_CAT_NUM_##C0][FFI_CAT_NUM_##C1]              \
                            [FFI_CAT_NUM_##C2] = ffi_bits_;                   \
  } while (0)
#define FFI_CB_STORE_EACH(SLOT, IDX, C0, C1, C2)                             \
  FFI_CB_STORE_ONE(SLOT, uint64_t, i, C0, C1, C2);                           \
  FFI_CB_STORE_ONE(SLOT, float, f32, C0, C1, C2);                            \
  FFI_CB_STORE_ONE(SLOT, double, f64, C0, C1, C2);                           \
  FFI_CB_STORE_ONE(SLOT, void, v, C0, C1, C2);
#define FFI_CB_STORE6(SLOT, RET, TAG, OUTVAR)                                \
  do {                                                                        \
    typedef RET (*ffi_cb6_fp_t)(uint64_t, uint64_t, uint64_t, uint64_t,       \
                                uint64_t, uint64_t);                          \
    ffi_cb6_fp_t fp = ffi_cb6_##SLOT##_##TAG;                                 \
    (OUTVAR)[SLOT] = 0;                                                       \
    const size_t ffi_fp_n_ = sizeof(fp) < sizeof((OUTVAR)[SLOT])              \
                                 ? sizeof(fp)                                 \
                                 : sizeof((OUTVAR)[SLOT]);                    \
    memcpy(&(OUTVAR)[SLOT], &fp, ffi_fp_n_);                                  \
  } while (0)
#define FFI_CB_INIT_SLOT(SLOT)                                                \
  do {                                                                        \
    FFI_CAT3(SLOT, FFI_CB_STORE_EACH)                                         \
    FFI_CB_STORE6(SLOT, uint64_t, i, ffi_cb6_bits_i);                         \
    FFI_CB_STORE6(SLOT, float, f32, ffi_cb6_bits_f32);                        \
    FFI_CB_STORE6(SLOT, double, f64, ffi_cb6_bits_f64);                       \
    FFI_CB_STORE6(SLOT, void, v, ffi_cb6_bits_v);                             \
  } while (0);
  FFI_SLOT_LIST(FFI_CB_INIT_SLOT)
}

static bool ffi_callback_trampoline_bits(const anl_ffi_sig *sig, size_t slot,
                                         uint64_t *out_bits) {
  if (sig == NULL || out_bits == NULL || slot >= FFI_MAX_CALLBACKS) {
    return false;
  }
  ffi_cb_tables_init();
  unsigned ret_cat = 0u;
  switch (sig->ret.kind) {
    case ANL_FFI_VOID:
      ret_cat = 3u;
      break;
    case ANL_FFI_INT:
    case ANL_FFI_BOOL:
      ret_cat = 0u;
      break;
    case ANL_FFI_POINTER:
      if (sig->ret.sig != NULL) {
        return false;
      }
      ret_cat = 0u;
      break;
    case ANL_FFI_FLOAT:
      if (sig->ret.bits == 32u) {
        ret_cat = 1u;
      } else if (sig->ret.bits == 64u) {
        ret_cat = 2u;
      } else {
        return false;
      }
      break;
    default:
      return false;
  }
  if (sig->param_count > 6u) {
    return false;
  }
  unsigned cats[6] = {0u, 0u, 0u, 0u, 0u, 0u};
  bool any_float = false;
  for (size_t i = 0; i < sig->param_count; ++i) {
    const anl_ffi_type *p = &sig->params[i];
    if (p->kind == ANL_FFI_INT || p->kind == ANL_FFI_BOOL) {
      cats[i] = 0u;
    } else if (p->kind == ANL_FFI_POINTER) {
      if (p->sig != NULL) {
        return false;
      }
      cats[i] = 0u;
    } else if (p->kind == ANL_FFI_FLOAT) {
      if (p->bits == 32u) {
        cats[i] = 1u;
      } else if (p->bits == 64u) {
        cats[i] = 2u;
      } else {
        return false;
      }
      any_float = true;
    } else {
      return false;
    }
  }
  if (!any_float) {
    switch (ret_cat) {
      case 0u:
        *out_bits = ffi_cb6_bits_i[slot];
        break;
      case 1u:
        *out_bits = ffi_cb6_bits_f32[slot];
        break;
      case 2u:
        *out_bits = ffi_cb6_bits_f64[slot];
        break;
      default:
        *out_bits = ffi_cb6_bits_v[slot];
        break;
    }
    return true;
  }
  if (sig->param_count > 3u) {
    return false;
  }
  const unsigned c0 = cats[0];
  const unsigned c1 = sig->param_count > 1u ? cats[1] : 0u;
  const unsigned c2 = sig->param_count > 2u ? cats[2] : 0u;
  switch (ret_cat) {
    case 0u:
      *out_bits = ffi_cb_table_i[slot][c0][c1][c2];
      break;
    case 1u:
      *out_bits = ffi_cb_table_f32[slot][c0][c1][c2];
      break;
    case 2u:
      *out_bits = ffi_cb_table_f64[slot][c0][c1][c2];
      break;
    default:
      *out_bits = ffi_cb_table_v[slot][c0][c1][c2];
      break;
  }
  return true;
}

#if ANL_EVAL_HAVE_DLOPEN
static void *eval_ffi_dlopen_cached(anl_eval_ctx *ev, const char *name,
                                    size_t len, const anl_sexpr *at) {
  if (name == NULL || len == 0 || len >= 256u) {
    ev_fail(ev, at, ANL_DIAG_E_FFI_ABI, "invalid library name");
    return NULL;
  }
  for (eval_ffi_lib *lib = ev->ffi_libs; lib != NULL; lib = lib->next) {
    if (lib->len == len && memcmp(lib->name, name, len) == 0) {
      return lib->handle;
    }
  }
  char libname[256];
  memcpy(libname, name, len);
  libname[len] = '\0';
  void *handle = dlopen(libname, RTLD_NOW | RTLD_LOCAL);
  if (handle == NULL) {
    ev_fail(ev, at, ANL_DIAG_E_FFI_ABI, "cannot load FFI library");
    return NULL;
  }
  char *copy = (char *)ev_alloc(ev, len + 1u, 1);
  eval_ffi_lib *entry = (eval_ffi_lib *)ev_alloc(
      ev, sizeof(eval_ffi_lib), _Alignof(eval_ffi_lib));
  if (copy == NULL || entry == NULL) {
    dlclose(handle);
    return NULL;
  }
  memcpy(copy, name, len);
  copy[len] = '\0';
  entry->name = copy;
  entry->len = len;
  entry->handle = handle;
  entry->next = ev->ffi_libs;
  ev->ffi_libs = entry;
  return handle;
}

static void *eval_ffi_dlsym_len(void *handle, const char *name, size_t len) {
  if (handle == NULL || name == NULL || len == 0 || len >= 256u) {
    return NULL;
  }
  char buf[256];
  memcpy(buf, name, len);
  buf[len] = '\0';
  dlerror();
  void *sym = dlsym(handle, buf);
  const char *err = dlerror();
  if (err != NULL) {
    return NULL;
  }
  return sym;
}
#endif

static void eval_ffi_libs_close(anl_eval_ctx *ev) {
#if ANL_EVAL_HAVE_DLOPEN
  eval_ffi_lib *lib = ev->ffi_libs;
  while (lib != NULL) {
    eval_ffi_lib *next = lib->next;
    if (lib->handle != NULL) {
      dlclose(lib->handle);
    }
    lib = next;
  }
#endif
  ev->ffi_libs = NULL;
}

static bool ffi_reject_aggregate(anl_eval_ctx *ev, const anl_sexpr *form,
                                 const anl_ffi_abi_type *abi, bool is_return) {
  (void)abi;
  return ev_fail(
      ev, form, ANL_DIAG_UNSUPPORTED,
      is_return
          ? "reference interpreter does not support this FFI aggregate return by value"
          : "reference interpreter does not support this FFI aggregate argument by value");
}

static bool ffi_plan_param(anl_eval_ctx *ev, const anl_sexpr *form,
                           const anl_ffi_type *pt, ffi_arg_plan *plan,
                           unsigned *gp_used, unsigned *sse_used,
                           size_t *stack_used, size_t *callback_count) {
  memset(plan, 0, sizeof(*plan));
  plan->gp_slot[0] = 0xffu;
  plan->gp_slot[1] = 0xffu;
  plan->sse_slot[0] = 0xffu;
  plan->sse_slot[1] = 0xffu;
  const anl_ffi_type_kind kind = pt->kind;
  if (kind == ANL_FFI_POINTER && pt->sig != NULL) {
    plan->is_callback = true;
    if (*callback_count >= FFI_MAX_CALLBACKS) {
      return ev_fail(
          ev, form, ANL_DIAG_UNSUPPORTED,
          "reference interpreter supports at most " FFI_STR(FFI_MAX_CALLBACKS)
          " callback arguments per FFI call");
    }
    plan->callback_slot = *callback_count;
    *callback_count += 1u;
    if (!ffi_callback_trampoline_bits(pt->sig, plan->callback_slot,
                                      &plan->callback_bits)) {
      return ev_fail(
          ev, form, ANL_DIAG_UNSUPPORTED,
          "reference interpreter rejects unsupported callback signature in reference interpreter");
    }
    if (*gp_used < 6u) {
      plan->gp_slot[0] = *gp_used;
      *gp_used += 1u;
    } else {
      plan->on_stack = true;
      plan->stack_off = eval_align_up(*stack_used, 8u);
      plan->stack_size = 8u;
      *stack_used = plan->stack_off + plan->stack_size;
    }
    return true;
  }
  if (kind == ANL_FFI_AGGREGATE) {
    plan->is_aggregate = true;
    anl_ffi_abi_type abi;
    if (!anl_ffi_classify_aggregate(pt, &abi)) {
      return ffi_reject_aggregate(ev, form, &abi, false);
    }
    const size_t align = pt->align > 8u ? pt->align : 8u;
    if (abi.memory) {
      plan->on_stack = true;
      plan->stack_off = eval_align_up(*stack_used, align);
      plan->stack_size = eval_align_up(pt->size, 8u);
      *stack_used = plan->stack_off + plan->stack_size;
      return true;
    }
    plan->eightbytes = abi.eightbytes;
    plan->cls[0] = abi.cls[0];
    plan->cls[1] = abi.cls[1];
    unsigned need_gp = 0u;
    unsigned need_sse = 0u;
    for (unsigned c = 0u; c < plan->eightbytes; ++c) {
      if (plan->cls[c] == ANL_FFI_ABI_SSE) {
        need_sse += 1u;
      } else {
        need_gp += 1u;
      }
    }
    if (*gp_used + need_gp <= 6u && *sse_used + need_sse <= 8u) {
      for (unsigned c = 0u; c < plan->eightbytes; ++c) {
        if (plan->cls[c] == ANL_FFI_ABI_SSE) {
          plan->sse_slot[c] = *sse_used;
          *sse_used += 1u;
        } else {
          plan->gp_slot[c] = *gp_used;
          *gp_used += 1u;
        }
      }
    } else {
      plan->on_stack = true;
      plan->stack_off = eval_align_up(*stack_used, align);
      plan->stack_size = eval_align_up(pt->size, 8u);
      *stack_used = plan->stack_off + plan->stack_size;
    }
    return true;
  }
  if (kind != ANL_FFI_INT && kind != ANL_FFI_BOOL &&
      kind != ANL_FFI_FLOAT && kind != ANL_FFI_POINTER) {
    return ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
                   "reference interpreter does not support this FFI argument "
                   "type");
  }
  if (!ffi_scalar_supported(pt)) {
    return ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
                   "reference interpreter does not support this FFI argument "
                   "type");
  }
  if (kind == ANL_FFI_FLOAT) {
    plan->is_float = true;
    if (*sse_used < 8u) {
      plan->sse_slot[0] = *sse_used;
      *sse_used += 1u;
    } else {
      plan->on_stack = true;
      plan->stack_off = eval_align_up(*stack_used, 8u);
      plan->stack_size = 8u;
      *stack_used = plan->stack_off + plan->stack_size;
    }
    return true;
  }
  if (*gp_used < 6u) {
    plan->gp_slot[0] = *gp_used;
    *gp_used += 1u;
  } else {
    plan->on_stack = true;
    plan->stack_off = eval_align_up(*stack_used, 8u);
    plan->stack_size = 8u;
    *stack_used = plan->stack_off + plan->stack_size;
  }
  return true;
}

static void ffi_place_scalar_bits(anl_ffi_call_frame *cframe,
                                  const ffi_arg_plan *plan, uint8_t *stack,
                                  uint64_t bits, bool is_float) {
  if (plan->on_stack) {
    for (size_t j = 0; j < 8u; ++j) {
      stack[plan->stack_off + j] = (uint8_t)((bits >> (8u * j)) & 0xffu);
    }
    return;
  }
  if (is_float) {
    cframe->sse[plan->sse_slot[0]] = bits;
  } else {
    cframe->gp[plan->gp_slot[0]] = bits;
  }
}

static bool ffi_cb_type_from_sem(const anl_sem_type *type,
                                 anl_ffi_type *out) {
  if (type == NULL || out == NULL) {
    return false;
  }
  memset(out, 0, sizeof(*out));
  switch (type->kind) {
    case ANL_SEM_UNIT:
      out->kind = ANL_FFI_VOID;
      return true;
    case ANL_SEM_BOOL:
      out->kind = ANL_FFI_BOOL;
      out->bits = 8u;
      out->size = 1u;
      out->align = 1u;
      return true;
    case ANL_SEM_INT:
      if (type->bits != 8u && type->bits != 16u && type->bits != 32u &&
          type->bits != 64u) {
        return false;
      }
      out->kind = ANL_FFI_INT;
      out->bits = type->bits;
      out->is_signed = type->is_signed;
      out->size = type->bits / 8u;
      out->align = out->size;
      return true;
    case ANL_SEM_FLOAT:
      if (type->bits != 32u && type->bits != 64u) {
        return false;
      }
      out->kind = ANL_FFI_FLOAT;
      out->bits = type->bits;
      out->size = type->bits / 8u;
      out->align = out->size;
      return true;
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      out->kind = ANL_FFI_POINTER;
      out->bits = 64u;
      out->size = 8u;
      out->align = 8u;
      return true;
    default:
      /* Aggregates, nested function pointers and other non-scalar callback
       * signatures remain an explicit interpreter boundary. */
      return false;
  }
}

static bool ffi_vararg_callback_sig(anl_eval_ctx *ev,
                                    const anl_fn_entry *entry,
                                    anl_ffi_sig **out) {
  *out = NULL;
  if (entry == NULL || entry->decl == NULL) {
    return false;
  }
  const anl_sexpr *params = find_fn_field(entry->decl, "params");
  const anl_sexpr *ret = find_fn_field(entry->decl, "ret");
  if (params == NULL || !is_list(params) || params->as.list.len < 1u ||
      ret == NULL || !is_list(ret) || ret->as.list.len != 2) {
    return false;
  }
  const size_t count = params->as.list.len - 1u;
  anl_ffi_sig *sig = (anl_ffi_sig *)ev_alloc(ev, sizeof(*sig),
                                             _Alignof(anl_ffi_sig));
  if (sig == NULL) {
    return false;
  }
  memset(sig, 0, sizeof(*sig));
  if (count > 0u) {
    sig->params = (anl_ffi_type *)ev_alloc(
        ev, count * sizeof(anl_ffi_type), _Alignof(anl_ffi_type));
    if (sig->params == NULL) {
      return false;
    }
    memset(sig->params, 0, count * sizeof(anl_ffi_type));
  }
  sig->param_count = count;
  for (size_t i = 0; i < count; ++i) {
    const anl_sexpr *param = params->as.list.items[i + 1u];
    if (!is_list(param) || param->as.list.len != 2) {
      return false;
    }
    anl_sem_type *ptype = NULL;
    if (!eval_resolve_type(ev, param->as.list.items[1], &ptype) ||
        ptype == NULL ||
        !ffi_cb_type_from_sem(ptype, &sig->params[i])) {
      return false;
    }
  }
  anl_sem_type *rtype = NULL;
  if (!eval_resolve_type(ev, ret->as.list.items[1], &rtype) || rtype == NULL ||
      !ffi_cb_type_from_sem(rtype, &sig->ret)) {
    return false;
  }
  *out = sig;
  return true;
}

static bool ffi_vararg_type_from_value(const anl_eval_value *arg,
                                       anl_ffi_type *out) {
  if (arg == NULL || arg->type == NULL || out == NULL) {
    return false;
  }
  memset(out, 0, sizeof(*out));
  switch (arg->type->kind) {
    case ANL_SEM_BOOL:
      out->kind = ANL_FFI_INT;
      out->bits = 32u;
      out->is_signed = true;
      out->size = 4u;
      out->align = 4u;
      return true;
    case ANL_SEM_INT: {
      unsigned bits = arg->type->bits;
      if (bits == 0u || bits > 64u) {
        return false;
      }
      if (bits < 32u) {
        bits = 32u;
        out->is_signed = true;
      } else {
        out->is_signed = arg->type->is_signed;
      }
      out->kind = ANL_FFI_INT;
      out->bits = bits;
      out->size = bits / 8u;
      out->align = out->size;
      return true;
    }
    case ANL_SEM_FLOAT:
      if (arg->type->bits != 32u && arg->type->bits != 64u) {
        return false;
      }
      out->kind = ANL_FFI_FLOAT;
      out->bits = 64u;
      out->size = 8u;
      out->align = 8u;
      return true;
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT:
      out->kind = ANL_FFI_POINTER;
      out->bits = 64u;
      out->size = 8u;
      out->align = 8u;
      return true;
    case ANL_SEM_FFI_AGG: {
      if (arg->type->ffi_desc == NULL) {
        return false;
      }
      anl_ffi_type info;
      if (!anl_ffi_type_desc_info(arg->type->ffi_desc, &info) ||
          info.size == 0u) {
        return false;
      }
      *out = info;
      return true;
    }
    default:
      return false;
  }
}

static bool ffi_vararg_scalar_bits(const anl_ffi_type *ft,
                                   const anl_eval_value *arg,
                                   uint64_t *out_bits) {
  if (ft == NULL || arg == NULL || arg->type == NULL || out_bits == NULL) {
    return false;
  }
  if (ft->kind == ANL_FFI_INT) {
    uint64_t raw = 0u;
    if (arg->type->kind == ANL_SEM_BOOL) {
      raw = arg->as.boolean ? 1u : 0u;
    } else if (arg->type->kind == ANL_SEM_INT) {
      raw = arg->as.integer;
      if (arg->type->bits < 32u) {
        const uint64_t mask = int_mask(arg->type->bits);
        raw &= mask;
        if (arg->type->is_signed &&
            (raw & (1u << (arg->type->bits - 1u))) != 0u) {
          raw |= (~mask) & 0xffffffffu;
        }
      }
    } else {
      return false;
    }
    *out_bits = raw & int_mask(ft->bits);
    return true;
  }
  if (ft->kind == ANL_FFI_FLOAT) {
    if (arg->type->kind != ANL_SEM_FLOAT) {
      return false;
    }
    if (ft->bits == 32u) {
      const float f = (float)arg->as.floating;
      uint32_t raw = 0u;
      memcpy(&raw, &f, sizeof(raw));
      *out_bits = (uint64_t)raw;
    } else {
      const double d = arg->as.floating;
      memcpy(out_bits, &d, sizeof(double));
    }
    return true;
  }
  if (ft->kind == ANL_FFI_POINTER) {
    if (arg->type->kind != ANL_SEM_PTR &&
        arg->type->kind != ANL_SEM_PTR_MUT) {
      return false;
    }
    *out_bits = arg->as.integer;
    return true;
  }
  return false;
}

static bool ffi_place_aggregate_arg(anl_eval_ctx *ev, const anl_sexpr *form,
                                    const anl_ffi_type *pt,
                                    const anl_eval_value *arg,
                                    const ffi_arg_plan *plan,
                                    anl_ffi_call_frame *cframe,
                                    uint8_t *stack_buf) {
  if (pt->size == 0u) {
    return ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
                   "reference interpreter does not support this FFI aggregate "
                   "argument by value");
  }
  uint8_t *tmp = (uint8_t *)ev_alloc(ev, pt->size, 1);
  if (tmp == NULL) {
    return false;
  }
  memset(tmp, 0, pt->size);
  if (!ffi_encode_value(ev, pt, arg, tmp, 0, pt->size, 0)) {
    return ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
                   "FFI argument does not match binding");
  }
  if (plan->on_stack) {
    memcpy(stack_buf + plan->stack_off, tmp, pt->size);
  } else {
    for (unsigned c = 0u; c < plan->eightbytes; ++c) {
      const size_t off = (size_t)c * 8u;
      size_t chunk = pt->size - off;
      if (chunk > 8u) {
        chunk = 8u;
      }
      uint64_t bits = 0u;
      for (size_t j = 0; j < chunk; ++j) {
        bits |= (uint64_t)tmp[off + j] << (8u * j);
      }
      if (plan->cls[c] == ANL_FFI_ABI_SSE) {
        cframe->sse[plan->sse_slot[c]] = bits;
      } else {
        cframe->gp[plan->gp_slot[c]] = bits;
      }
    }
  }
  return true;
}

static anl_eval_value *eval_ffi_invoke(anl_eval_ctx *ev,
                                       anl_eval_frame *frame,
                                       const anl_ffi_function *fn, void *func,
                                       size_t arg_start,
                                       const anl_sexpr *form) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (func == NULL || len < arg_start) {
    ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
            "reference interpreter does not support this FFI signature");
    return NULL;
  }
  const size_t argc = len - arg_start;
  if ((!fn->variadic && argc != fn->param_count) ||
      (fn->variadic && argc < fn->param_count)) {
    ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
            "reference interpreter does not support this FFI signature");
    return NULL;
  }
  if (!anl_ffi_sysv_call_supported()) {
    ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
            "reference interpreter does not support this host calling "
            "convention");
    return NULL;
  }
  ffi_cb_binding saved_bindings[FFI_MAX_CALLBACKS];
  memcpy(saved_bindings, g_cb_bindings, sizeof(saved_bindings));
  anl_eval_value *result = NULL;
  ffi_arg_plan *plans = NULL;
  anl_ffi_type *extra_types = NULL;
  anl_eval_value **arg_values = NULL;
  if (argc > 0u) {
    plans = (ffi_arg_plan *)ev_alloc(ev, argc * sizeof(ffi_arg_plan),
                                     _Alignof(ffi_arg_plan));
    arg_values = (anl_eval_value **)ev_alloc(
        ev, argc * sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
    if (fn->variadic) {
      extra_types = (anl_ffi_type *)ev_alloc(ev, argc * sizeof(anl_ffi_type),
                                             _Alignof(anl_ffi_type));
    }
    if (plans == NULL || arg_values == NULL ||
        (fn->variadic && extra_types == NULL)) {
      goto done;
    }
    memset(plans, 0, argc * sizeof(ffi_arg_plan));
    memset(arg_values, 0, argc * sizeof(anl_eval_value *));
    if (extra_types != NULL) {
      memset(extra_types, 0, argc * sizeof(anl_ffi_type));
    }
    for (size_t i = 0; i < argc; ++i) {
      arg_values[i] = frame_temp(ev, frame, items[arg_start + i],
                                 items[arg_start + i]);
      if (arg_values[i] == NULL) {
        goto done;
      }
    }
  }

  bool ret_sret = false;
  anl_ffi_abi_type ret_abi;
  memset(&ret_abi, 0, sizeof(ret_abi));
  switch (fn->ret.kind) {
    case ANL_FFI_VOID:
      break;
    case ANL_FFI_INT:
    case ANL_FFI_BOOL:
    case ANL_FFI_FLOAT:
      if (!ffi_scalar_supported(&fn->ret)) {
        ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
                "reference interpreter does not support this FFI return type");
        goto done;
      }
      break;
    case ANL_FFI_POINTER:
      if (fn->ret.sig != NULL || !ffi_scalar_supported(&fn->ret)) {
        ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
                "reference interpreter does not support this FFI return type");
        goto done;
      }
      break;
    case ANL_FFI_AGGREGATE:
      if (!anl_ffi_classify_aggregate(&fn->ret, &ret_abi)) {
        ffi_reject_aggregate(ev, form, &ret_abi, true);
        goto done;
      }
      ret_sret = ret_abi.memory;
      break;
    default:
      ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
              "reference interpreter does not support this FFI return type");
      goto done;
  }

  unsigned gp_used = ret_sret ? 1u : 0u;
  unsigned sse_used = 0u;
  size_t stack_used = 0u;
  size_t callback_count = 0u;
  for (size_t i = 0; i < argc; ++i) {
    const anl_ffi_type *pt = NULL;
    if (i < fn->param_count) {
      pt = &fn->params[i];
    } else {
      if (arg_values[i]->type != NULL &&
          arg_values[i]->type->kind == ANL_SEM_CALLBACK_FN) {
        const anl_fn_entry *entry =
            (const anl_fn_entry *)arg_values[i]->type->callback_fn;
        if (entry == NULL) {
          entry = (const anl_fn_entry *)arg_values[i]->as.callback_entry;
        }
        anl_ffi_sig *sig = NULL;
        if (entry == NULL || !ffi_vararg_callback_sig(ev, entry, &sig)) {
          ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
                  "reference interpreter rejects unsupported callback "
                  "signature in reference interpreter");
          goto done;
        }
        extra_types[i].kind = ANL_FFI_POINTER;
        extra_types[i].bits = 64u;
        extra_types[i].size = 8u;
        extra_types[i].align = 8u;
        extra_types[i].sig = sig;
      } else if (!ffi_vararg_type_from_value(arg_values[i], &extra_types[i])) {
        ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
                "variadic FFI argument type is not supported");
        goto done;
      }
      pt = &extra_types[i];
    }
    if (!ffi_plan_param(ev, form, pt, &plans[i], &gp_used, &sse_used,
                        &stack_used, &callback_count)) {
      goto done;
    }
  }

  anl_ffi_call_frame cframe;
  memset(&cframe, 0, sizeof(cframe));
  uint8_t *stack_buf = NULL;
  if (stack_used > 0u) {
    stack_buf = (uint8_t *)ev_alloc(ev, stack_used, 1);
    if (stack_buf == NULL) {
      goto done;
    }
    memset(stack_buf, 0, stack_used);
    cframe.stack = stack_buf;
    cframe.stack_bytes = stack_used;
  }
  uint8_t *sret_buf = NULL;
  if (ret_sret) {
    sret_buf = (uint8_t *)ev_alloc(ev, fn->ret.size, 1);
    if (sret_buf == NULL) {
      goto done;
    }
    memset(sret_buf, 0, fn->ret.size);
    cframe.gp[0] = (uint64_t)(uintptr_t)sret_buf;
  }

  for (size_t i = 0; i < argc; ++i) {
    const anl_ffi_type *pt = i < fn->param_count ? &fn->params[i]
                                                 : &extra_types[i];
    const ffi_arg_plan *plan = &plans[i];
    anl_eval_value *arg = arg_values[i];
    if (plan->is_callback) {
      if (arg->type == NULL || arg->type->kind != ANL_SEM_CALLBACK_FN ||
          arg->as.callback_entry == NULL) {
        ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
                "callback argument requires an exported C function");
        goto done;
      }
      plans[i].callback_entry = (const anl_fn_entry *)arg->as.callback_entry;
      ffi_place_scalar_bits(&cframe, plan, stack_buf, plan->callback_bits,
                            false);
      continue;
    }
    if (pt->kind == ANL_FFI_AGGREGATE) {
      if (!ffi_place_aggregate_arg(ev, form, pt, arg, plan, &cframe,
                                   stack_buf)) {
        goto done;
      }
      continue;
    }
    if (i >= fn->param_count) {
      uint64_t bits = 0u;
      if (!ffi_vararg_scalar_bits(pt, arg, &bits)) {
        ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
                "variadic FFI argument type is not supported");
        goto done;
      }
      ffi_place_scalar_bits(&cframe, plan, stack_buf, bits,
                            pt->kind == ANL_FFI_FLOAT);
      continue;
    }
    uint64_t bits = 0u;
    bool is_float = false;
    if (pt->kind == ANL_FFI_INT) {
      if (arg->type == NULL || arg->type->kind != ANL_SEM_INT) {
        ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
                "FFI argument does not match binding");
        goto done;
      }
      bits = arg->as.integer & int_mask(pt->bits);
      if (pt->size < 8u) {
        bits &= int_mask((unsigned)(pt->size * 8u));
      }
    } else if (pt->kind == ANL_FFI_BOOL) {
      if (arg->type == NULL || arg->type->kind != ANL_SEM_BOOL) {
        ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
                "FFI argument does not match binding");
        goto done;
      }
      bits = arg->as.boolean ? 1u : 0u;
    } else if (pt->kind == ANL_FFI_FLOAT) {
      if (arg->type == NULL || arg->type->kind != ANL_SEM_FLOAT) {
        ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
                "FFI argument does not match binding");
        goto done;
      }
      is_float = true;
      if (pt->bits == 32u) {
        const float f = (float)arg->as.floating;
        uint32_t raw = 0u;
        memcpy(&raw, &f, sizeof(raw));
        bits = (uint64_t)raw;
      } else {
        const double d = arg->as.floating;
        memcpy(&bits, &d, sizeof(bits));
      }
    } else if (pt->kind == ANL_FFI_POINTER) {
      if (arg->type == NULL ||
          (arg->type->kind != ANL_SEM_PTR &&
           arg->type->kind != ANL_SEM_PTR_MUT)) {
        ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
                "FFI pointer argument requires a raw pointer");
        goto done;
      }
      bits = arg->as.integer;
    } else {
      ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
              "reference interpreter does not support this FFI argument type");
      goto done;
    }
    ffi_place_scalar_bits(&cframe, plan, stack_buf, bits, is_float);
  }

  for (size_t i = 0; i < argc; ++i) {
    if (plans[i].is_callback) {
      g_cb_bindings[plans[i].callback_slot].eval = ev;
      g_cb_bindings[plans[i].callback_slot].entry = plans[i].callback_entry;
    }
  }
  cframe.sse_count = fn->variadic ? (sse_used > 8u ? 8u : sse_used) : 0u;
  uint64_t gp_out[2] = {0u, 0u};
  uint64_t sse_out[2] = {0u, 0u};
  anl_ffi_sysv_call(func, &cframe, gp_out, sse_out);

  switch (fn->ret.kind) {
    case ANL_FFI_VOID:
      result = val_unit(ev);
      break;
    case ANL_FFI_BOOL:
      result = val_bool(ev, (gp_out[0] & 0xffu) != 0u);
      break;
    case ANL_FFI_INT: {
      anl_sem_type *t = rt_type_basic(ev, ANL_SEM_INT, fn->ret.bits,
                                     fn->ret.is_signed);
      result = val_int(ev, t, gp_out[0]);
      break;
    }
    case ANL_FFI_POINTER: {
      anl_sem_type *byte = rt_type_basic(ev, ANL_SEM_INT, 8, false);
      anl_sem_type *ptype = rt_type_wrapped(ev, ANL_SEM_PTR, byte);
      result = val_new(ev, ptype);
      if (result != NULL) {
        result->as.integer = gp_out[0];
      }
      break;
    }
    case ANL_FFI_FLOAT:
      if (fn->ret.bits == 32u) {
        const uint32_t raw = (uint32_t)sse_out[0];
        float f = 0.0f;
        memcpy(&f, &raw, sizeof(f));
        anl_sem_type *t = rt_type_basic(ev, ANL_SEM_FLOAT, 32u, false);
        result = val_float(ev, t, (double)f);
      } else if (fn->ret.bits == 64u) {
        double d = 0.0;
        memcpy(&d, &sse_out[0], sizeof(d));
        anl_sem_type *t = rt_type_basic(ev, ANL_SEM_FLOAT, 64u, false);
        result = val_float(ev, t, d);
      } else {
        ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
                "reference interpreter does not support this FFI return type");
      }
      break;
    case ANL_FFI_AGGREGATE: {
      uint8_t small_bytes[16];
      const uint8_t *raw_bytes = sret_buf;
      if (!ret_sret) {
        memset(small_bytes, 0, sizeof(small_bytes));
        unsigned gi = 0u;
        unsigned si = 0u;
        for (unsigned c = 0u; c < ret_abi.eightbytes; ++c) {
          const uint64_t bits = ret_abi.cls[c] == ANL_FFI_ABI_SSE
                                    ? sse_out[si++]
                                    : gp_out[gi++];
          const size_t off = (size_t)c * 8u;
          size_t chunk = fn->ret.size - off;
          if (chunk > 8u) {
            chunk = 8u;
          }
          for (size_t j = 0; j < chunk; ++j) {
            small_bytes[off + j] = (uint8_t)((bits >> (8u * j)) & 0xffu);
          }
        }
        raw_bytes = small_bytes;
      }
      if (!ffi_decode_value(ev, &fn->ret, raw_bytes, 0, fn->ret.size, &result,
                            0)) {
        ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
                "reference interpreter cannot decode this FFI aggregate "
                "return");
      }
      break;
    }
    default:
      ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
              "reference interpreter does not support this FFI return type");
      break;
  }
done:
  ffi_cb_bindings_restore(saved_bindings);
  return result;
}


static anl_eval_value *eval_ffi_op(anl_eval_ctx *ev, anl_eval_frame *frame,
                                  const anl_sexpr *form) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];
  if (atom_is(head, "ffi.make")) {
    if (len < 3 || !is_atom(items[1]) || !is_atom(items[2]) ||
        ev->chk->ffi == NULL) {
      ev_fail(ev, form, ANL_DIAG_UNSUPPORTED, "ffi.make is unavailable");
      return NULL;
    }
    const anl_ffi_binding *binding = anl_ffi_find_binding(
        ev->chk->ffi, items[1]->as.atom.data, items[1]->as.atom.len);
    const anl_ffi_type_desc *desc =
        anl_ffi_find_type_desc(binding, items[2]->as.atom.data,
                              items[2]->as.atom.len);
    anl_ffi_type desc_type;
    if (desc == NULL || !anl_ffi_type_desc_info(desc, &desc_type) ||
        desc_type.size == 0) {
      ev_fail(ev, form, ANL_DIAG_UNKNOWN_NAME, "unknown FFI aggregate type");
      return NULL;
    }
    const size_t count = anl_ffi_type_desc_field_count(desc);
    anl_eval_value **fields = (anl_eval_value **)ev_alloc(
        ev, count * sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
    if (fields == NULL) {
      return NULL;
    }
    memset(fields, 0, count * sizeof(anl_eval_value *));
    for (size_t i = 3; i < len; ++i) {
      const anl_sexpr *field = items[i];
      if (!is_list(field) || field->as.list.len != 3 ||
          !is_atom(field->as.list.items[1])) {
        ev_fail(ev, field, ANL_DIAG_TYPE_INVALID, "invalid ffi.make field");
        return NULL;
      }
      const anl_sexpr *name = field->as.list.items[1];
      size_t idx = 0;
      bool found = false;
      for (size_t j = 0; j < count; ++j) {
        const anl_ffi_field_info *info = anl_ffi_type_desc_field(desc, j);
        if (info != NULL && info->name_len == name->as.atom.len &&
            memcmp(info->name, name->as.atom.data, info->name_len) == 0) {
          idx = j;
          found = true;
          break;
        }
      }
      if (!found) {
        ev_fail(ev, name, ANL_DIAG_UNKNOWN_NAME, "unknown FFI field");
        return NULL;
      }
      anl_eval_value *v = frame_temp(ev, frame, field->as.list.items[2],
                                    field->as.list.items[2]);
      if (v == NULL) {
        return NULL;
      }
      fields[idx] = v;
    }
    if (anl_ffi_type_desc_is_union(desc)) {
      uint8_t *tmp = (uint8_t *)ev_alloc(ev, desc_type.size, 1);
      if (tmp == NULL) {
        return NULL;
      }
      memset(tmp, 0, desc_type.size);
      for (size_t i = 3; i < len; ++i) {
        const anl_sexpr *field = items[i];
        const anl_sexpr *name = field->as.list.items[1];
        for (size_t j = 0; j < count; ++j) {
          const anl_ffi_field_info *info =
              anl_ffi_type_desc_field(desc, j);
          if (info != NULL && info->name_len == name->as.atom.len &&
              memcmp(info->name, name->as.atom.data, info->name_len) == 0) {
            if (fields[j] == NULL ||
                !ffi_encode_value(ev, &info->type, fields[j], tmp,
                                  info->offset, desc_type.size, 0)) {
              ev_fail(ev, field, ANL_DIAG_TYPE_MISMATCH,
                      "FFI union field does not match binding");
              return NULL;
            }
            break;
          }
        }
      }
      anl_eval_value *decoded = NULL;
      if (!ffi_decode_value(ev, &desc_type, tmp, 0, desc_type.size, &decoded,
                            0)) {
        ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
                "reference interpreter cannot decode this FFI union");
        return NULL;
      }
      return decoded;
    }
    anl_sem_type *type = rt_type_ffi_agg(ev, &desc_type);
    anl_eval_value *out = val_new(ev, type);
    if (out != NULL) {
      out->as.aggregate.items = fields;
      out->as.aggregate.count = count;
    }
    return out;
  }
  if (atom_is(head, "ffi.get")) {
    if (len != 3 || !is_atom(items[2])) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid ffi.get");
      return NULL;
    }
    anl_eval_value *agg = frame_temp(ev, frame, items[1], items[1]);
    if (agg == NULL || agg->type->kind != ANL_SEM_FFI_AGG ||
        agg->type->ffi_desc == NULL) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "ffi.get requires an FFI aggregate");
      return NULL;
    }
    const anl_sexpr *name = items[2];
    const size_t count = anl_ffi_type_desc_field_count(agg->type->ffi_desc);
    for (size_t i = 0; i < count; ++i) {
      const anl_ffi_field_info *info =
          anl_ffi_type_desc_field(agg->type->ffi_desc, i);
      if (info != NULL && info->name_len == name->as.atom.len &&
          memcmp(info->name, name->as.atom.data, info->name_len) == 0 &&
          i < agg->as.aggregate.count) {
        return agg->as.aggregate.items[i];
      }
    }
    ev_fail(ev, name, ANL_DIAG_UNKNOWN_NAME, "unknown FFI field");
    return NULL;
  }
  if (atom_is(head, "export.fnptr")) {
    if (len != 2 || !is_atom(items[1])) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid export.fnptr");
      return NULL;
    }
    for (const anl_fn_entry *e = ev->chk->functions; e != NULL; e = e->next) {
      if (e->name != NULL && atoms_equal(e->name, items[1])) {
        anl_sem_type *type = rt_type_callback(ev, e);
        anl_eval_value *out = val_new(ev, type);
        if (out != NULL) {
          out->as.callback_entry = e;
        }
        return out;
      }
    }
    ev_fail(ev, items[1], ANL_DIAG_UNKNOWN_NAME, "unknown exported function");
    return NULL;
  }
  if (atom_is(head, "lib.open")) {
    if (len != 3 || !is_atom(items[1]) || items[2]->kind != ANL_SEXPR_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid lib.open");
      return NULL;
    }
    const char *lname = items[2]->as.string.data;
    const size_t llen = items[2]->as.string.len;
    const bool native = llen >= 7u &&
                        memcmp(lname + llen - 7u, ".anl.so", 7u) == 0;
    if (ev->chk->ffi != NULL &&
        !anl_ffi_library_allowed(ev->chk->ffi, lname, llen)) {
      ev_fail(ev, form, ANL_DIAG_E_FFI_ABI,
              "library is not allowed by project manifest");
      return NULL;
    }
    if (!native && ev->chk->ffi == NULL) {
      ev_fail(ev, form, ANL_DIAG_E_FFI_ABI,
              "runtime library loading requires a binding environment");
      return NULL;
    }
#if ANL_EVAL_HAVE_DLOPEN
    if (native) {
      char path[512];
      if (llen == 0u || llen >= sizeof(path)) {
        ev_fail(ev, form, ANL_DIAG_UNSUPPORTED, "library name too long");
        return NULL;
      }
      memcpy(path, lname, llen);
      path[llen] = '\0';
      char err[512];
      err[0] = '\0';
      int64_t handle = anl_module_open(path, err, (int64_t)sizeof(err));
      if (handle <= 0) {
        ev_fail_copy(ev, form, ANL_DIAG_E_FFI_ABI, err);
        return NULL;
      }
      anl_sem_type *type = rt_type_library(ev, items[1], lname, llen);
      if (type != NULL) type->native_module = true;
      anl_eval_value *out = val_new(ev, type);
      if (out != NULL) {
        out->as.integer = (uint64_t)handle;
      }
      return out;
    }
    char name[256];
    if (items[2]->as.string.len == 0 || items[2]->as.string.len >= sizeof(name)) {
      ev_fail(ev, form, ANL_DIAG_UNSUPPORTED, "library name too long");
      return NULL;
    }
    memcpy(name, items[2]->as.string.data, items[2]->as.string.len);
    name[items[2]->as.string.len] = '\0';
    void *handle = dlopen(name, RTLD_NOW | RTLD_LOCAL);
    if (handle == NULL) {
      ev_fail(ev, form, ANL_DIAG_E_FFI_ABI, "cannot load runtime library");
      return NULL;
    }
    anl_sem_type *type = rt_type_library(
        ev, items[1], items[2]->as.string.data, items[2]->as.string.len);
    anl_eval_value *out = val_new(ev, type);
    if (out != NULL) {
      out->as.opaque_ptr = handle;
    }
    return out;
#else
    ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
            "dynamic loading is not supported on this host");
    return NULL;
#endif
  }
  if (atom_is(head, "lib.symbol") && len == 5 &&
      items[3]->kind == ANL_SEXPR_STRING) {
    if (!is_atom(items[1]) || !is_list(items[4])) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid lib.symbol");
      return NULL;
    }
    anl_eval_value *handle = frame_temp(ev, frame, items[2], items[2]);
    if (handle == NULL || handle->type == NULL ||
        handle->type->kind != ANL_SEM_LIBRARY) {
      ev_fail(ev, form, ANL_DIAG_E_FFI_ABI, "invalid library handle");
      return NULL;
    }
    if (!handle->type->native_module) {
      ev_fail(ev, form, ANL_DIAG_E_FFI_ABI,
              "typed lib.symbol lookup requires a native .anl.so handle");
      return NULL;
    }
    const char *sym = items[3]->as.string.data;
    size_t symlen = items[3]->as.string.len;
    if (symlen == 0u || symlen >= 512u) {
      ev_fail(ev, form, ANL_DIAG_E_FFI_ABI, "invalid native module symbol name");
      return NULL;
    }
    char symname[512];
    memcpy(symname, sym, symlen);
    symname[symlen] = '\0';
    anl_ffi_function *fn = NULL;
    char sig_err[256];
    sig_err[0] = '\0';
    anl_status sst = anl_ffi_function_parse_type(
        ev->arena, "native", 6u, sym, symlen, items[4], &fn, sig_err,
        sizeof sig_err);
    if (sst != ANL_OK || fn == NULL) {
      ev_fail_copy(ev, items[4], ANL_DIAG_UNSUPPORTED,
                   sig_err[0] != '\0' ? sig_err
                                      : "invalid native symbol signature");
      return NULL;
    }
#if ANL_EVAL_HAVE_DLOPEN
    char err[512];
    err[0] = '\0';
    int64_t mh = (int64_t)handle->as.integer;
    void *sym_ptr = anl_module_symbol(mh, symname, err, (int64_t)sizeof(err));
    if (sym_ptr == NULL) {
      ev_fail_copy(ev, form, ANL_DIAG_E_FFI_ABI, err);
      return NULL;
    }
    anl_sem_type *type = rt_type_extern_fn(ev, items[1], fn);
    if (type != NULL) type->native_module = true;
    anl_eval_value *out = val_new(ev, type);
    if (out != NULL) {
      out->as.opaque_ptr = sym_ptr;
      out->module_handle = mh;
    }
    return out;
#else
    ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
            "dynamic loading is not supported on this host");
    return NULL;
#endif
  }
  if (atom_is(head, "lib.symbol")) {
    if (len != 5 || !is_atom(items[1]) || !is_atom(items[3]) ||
        !is_atom(items[4]) || ev->chk->ffi == NULL) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid lib.symbol");
      return NULL;
    }
    anl_eval_value *handle = frame_temp(ev, frame, items[2], items[2]);
    const anl_ffi_binding *binding = anl_ffi_find_binding(
        ev->chk->ffi, items[3]->as.atom.data, items[3]->as.atom.len);
    const anl_ffi_function *fn = anl_ffi_find_function(
        binding, items[4]->as.atom.data, items[4]->as.atom.len);
    if (handle == NULL || binding == NULL || fn == NULL ||
        handle->type->kind != ANL_SEM_LIBRARY) {
      ev_fail(ev, form, ANL_DIAG_E_FFI_ABI, "invalid library symbol lookup");
      return NULL;
    }
#if ANL_EVAL_HAVE_DLOPEN
    void *sym = eval_ffi_dlsym_len(handle->as.opaque_ptr, fn->symbol,
                                   fn->symbol_len);
    if (sym == NULL) {
      ev_fail(ev, form, ANL_DIAG_E_FFI_ABI, "symbol not found in library");
      return NULL;
    }
    anl_sem_type *type = rt_type_extern_fn(ev, items[1], fn);
    anl_eval_value *out = val_new(ev, type);
    if (out != NULL) {
      out->as.opaque_ptr = sym;
    }
    return out;
#else
    ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
            "dynamic loading is not supported on this host");
    return NULL;
#endif
  }
  if (atom_is(head, "lib.close")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid lib.close");
      return NULL;
    }
    anl_eval_value *handle = frame_temp(ev, frame, items[1], items[1]);
    if (handle == NULL || handle->type->kind != ANL_SEM_LIBRARY) {
      ev_fail(ev, form, ANL_DIAG_E_FFI_ABI, "invalid library handle");
      return NULL;
    }
    if (handle->type->native_module) {
#if ANL_EVAL_HAVE_DLOPEN
      char err[512];
      err[0] = '\0';
      int64_t mh = (int64_t)handle->as.integer;
      if (anl_module_close(mh, err, (int64_t)sizeof(err)) != 0) {
        ev_fail_copy(ev, form, ANL_DIAG_E_FFI_ABI, err);
        return NULL;
      }
      handle->as.integer = 0;
#endif
      return val_unit(ev);
    }
#if ANL_EVAL_HAVE_DLOPEN
    if (handle->as.opaque_ptr != NULL) {
      dlclose(handle->as.opaque_ptr);
      handle->as.opaque_ptr = NULL;
    }
#endif
    return val_unit(ev);
  }
  if (atom_is(head, "call.fnptr")) {
    if (len < 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid call.fnptr");
      return NULL;
    }
    anl_eval_value *ptr = frame_temp(ev, frame, items[1], items[1]);
    if (ptr == NULL || ptr->type->kind != ANL_SEM_EXTERN_FN ||
        ptr->type->ffi_fn == NULL) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid extern function pointer");
      return NULL;
    }
    if (ptr->module_handle != 0 && !anl_module_is_active(ptr->module_handle)) {
      ev_fail(ev, form, ANL_DIAG_E_FFI_ABI,
              "module is unloaded: stale symbol call rejected");
      return NULL;
    }
    return eval_ffi_invoke(ev, frame, ptr->type->ffi_fn, ptr->as.opaque_ptr, 2,
                           form);
  }
  if (atom_is(head, "call.extern")) {
    if (len < 3 || !is_atom(items[1]) || !is_atom(items[2]) ||
        ev->chk->ffi == NULL) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid call.extern");
      return NULL;
    }
    const anl_ffi_binding *binding = anl_ffi_find_binding(
        ev->chk->ffi, items[1]->as.atom.data, items[1]->as.atom.len);
    const anl_ffi_function *fn = anl_ffi_find_function(
        binding, items[2]->as.atom.data, items[2]->as.atom.len);
    if (binding == NULL || fn == NULL) {
      ev_fail(ev, form, ANL_DIAG_UNKNOWN_NAME, "unknown FFI binding function");
      return NULL;
    }
#if ANL_EVAL_HAVE_DLOPEN
    void *handle = eval_ffi_dlopen_cached(ev, binding->runtime_name,
                                          binding->runtime_name_len, form);
    if (handle == NULL) {
      return NULL;
    }
    void *sym = eval_ffi_dlsym_len(handle, fn->symbol, fn->symbol_len);
    if (sym == NULL) {
      ev_fail(ev, form, ANL_DIAG_E_FFI_ABI, "FFI symbol not found");
      return NULL;
    }
    return eval_ffi_invoke(ev, frame, fn, sym, 3, form);
#else
    ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
            "dynamic loading is not supported on this host");
    return NULL;
#endif
  }
  if (atom_is(head, "extern.global.get") ||
      atom_is(head, "extern.global.set")) {
    const bool is_get = atom_is(head, "extern.global.get");
    if ((is_get && len != 3) || (!is_get && len != 4) ||
        ev->chk->ffi == NULL || !is_atom(items[1]) || !is_atom(items[2])) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid extern.global form");
      return NULL;
    }
    const anl_ffi_binding *binding = anl_ffi_find_binding(
        ev->chk->ffi, items[1]->as.atom.data, items[1]->as.atom.len);
    const anl_ffi_global *global = anl_ffi_find_global(
        binding, items[2]->as.atom.data, items[2]->as.atom.len);
    if (binding == NULL || global == NULL) {
      ev_fail(ev, form, ANL_DIAG_UNKNOWN_NAME, "unknown FFI global");
      return NULL;
    }
#if ANL_EVAL_HAVE_DLOPEN
    void *handle = eval_ffi_dlopen_cached(ev, binding->runtime_name,
                                          binding->runtime_name_len, form);
    if (handle == NULL) {
      return NULL;
    }
    void *addr = eval_ffi_dlsym_len(handle, global->symbol, global->symbol_len);
    if (addr == NULL) {
      ev_fail(ev, form, ANL_DIAG_E_FFI_ABI, "FFI symbol not found");
      return NULL;
    }
    const anl_ffi_type *gt = &global->type;
    if (is_get) {
      anl_eval_value *out = NULL;
      if (gt->kind == ANL_FFI_AGGREGATE) {
        if (gt->size == 0 || gt->size > 4096u) {
          ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
                  "unsupported FFI global type in reference interpreter");
          return NULL;
        }
        uint8_t *tmp = (uint8_t *)ev_alloc(ev, gt->size, 1);
        if (tmp == NULL) {
          return NULL;
        }
        memcpy(tmp, addr, gt->size);
        if (!ffi_decode_value(ev, gt, tmp, 0, gt->size, &out, 0)) {
          ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
                  "unsupported FFI global type in reference interpreter");
          return NULL;
        }
      } else if (!ffi_scalar_supported(gt) ||
                 !ffi_decode_scalar(ev, gt, (const uint8_t *)addr, gt->size,
                                    &out)) {
        ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
                "unsupported FFI global type in reference interpreter");
        return NULL;
      }
      return out;
    }
    anl_eval_value *value = frame_temp(ev, frame, items[3], items[3]);
    if (value == NULL) {
      return NULL;
    }
    if (gt->kind == ANL_FFI_AGGREGATE) {
      if (gt->size == 0 || gt->size > 4096u) {
        ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
                "unsupported FFI global type in reference interpreter");
        return NULL;
      }
      uint8_t *tmp = (uint8_t *)ev_alloc(ev, gt->size, 1);
      if (tmp == NULL) {
        return NULL;
      }
      memset(tmp, 0, gt->size);
      if (!ffi_encode_value(ev, gt, value, tmp, 0, gt->size, 0)) {
        ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
                "FFI global value does not match binding");
        return NULL;
      }
      memcpy(addr, tmp, gt->size);
    } else {
      if (!ffi_scalar_supported(gt)) {
        ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
                "unsupported FFI global type in reference interpreter");
        return NULL;
      }
      uint8_t tmp[8];
      memset(tmp, 0, sizeof(tmp));
      if (!ffi_encode_value(ev, gt, value, tmp, 0, gt->size, 0)) {
        ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
                "FFI global value does not match binding");
        return NULL;
      }
      memcpy(addr, tmp, gt->size);
    }
    return val_unit(ev);
#else
    ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
            "dynamic loading is not supported on this host");
    return NULL;
#endif
  }
  ev_fail(ev, form, ANL_DIAG_UNSUPPORTED, "unsupported FFI operation");
  return NULL;
}

static void eval_type_name(const anl_sem_type *type, char *buf, size_t cap) {
  if (buf == NULL || cap == 0u) {
    return;
  }
  if (type == NULL) {
    snprintf(buf, cap, "unknown");
    return;
  }
  switch (type->kind) {
    case ANL_SEM_BOOL:
      snprintf(buf, cap, "bool");
      return;
    case ANL_SEM_INT:
      if (type->is_signed) {
        snprintf(buf, cap, "i%u", type->bits);
      } else {
        snprintf(buf, cap, "u%u", type->bits);
      }
      return;
    case ANL_SEM_FLOAT:
      snprintf(buf, cap, "f%u", type->bits);
      return;
    case ANL_SEM_PTR:
    case ANL_SEM_PTR_MUT: {
      char inner[48];
      eval_type_name(type->inner, inner, sizeof(inner));
      snprintf(buf, cap, "(%s %s)",
               type->kind == ANL_SEM_PTR ? "ptr" : "ptr-mut", inner);
      return;
    }
    case ANL_SEM_ARRAY: {
      char inner[48];
      eval_type_name(type->element, inner, sizeof(inner));
      snprintf(buf, cap, "(array %s %zu)", inner, type->length);
      return;
    }
    case ANL_SEM_NAMED:
      if (type->named != NULL && is_atom(type->named->name)) {
        size_t n = type->named->name->as.atom.len;
        if (n >= cap) {
          n = cap - 1u;
        }
        memcpy(buf, type->named->name->as.atom.data, n);
        buf[n] = '\0';
        return;
      }
      snprintf(buf, cap, "named");
      return;
    default:
      snprintf(buf, cap, "value");
      return;
  }
}

typedef struct eval_place_info {
  size_t root_index;
  size_t offset;
  anl_eval_value *value;
  anl_eval_value *root_value;
} eval_place_info;

static bool eval_resolve_place_info(anl_eval_ctx *ev, anl_eval_frame *frame,
                                    const anl_sexpr *place,
                                    eval_place_info *out) {
  if (is_atom(place)) {
    const int idx = find_local_slot(frame, place);
    if (idx < 0) {
      return ev_fail(ev, place, ANL_DIAG_UNKNOWN_NAME, "unknown local");
    }
    anl_eval_value *v = frame->local_values[idx];
    if (v == NULL) {
      return ev_fail(ev, place, ANL_DIAG_E_INIT_READ,
                     "address of uninitialized place");
    }
    out->root_index = (size_t)idx;
    out->offset = 0;
    out->value = v;
    out->root_value = v;
    return true;
  }
  if (!is_list(place) || place->as.list.len != 3 ||
      !is_atom(place->as.list.items[0])) {
    return ev_fail(ev, place, ANL_DIAG_PLACE_INVALID,
                   "ptr.addr requires a place");
  }
  const anl_sexpr **items = (const anl_sexpr **)place->as.list.items;
  eval_place_info base;
  if (!eval_resolve_place_info(ev, frame, items[1], &base)) {
    return false;
  }
  if (atom_is(items[0], "field")) {
    anl_eval_value *bv = base.value;
    if (bv == NULL || bv->type == NULL || bv->type->kind != ANL_SEM_NAMED ||
        bv->type->named == NULL || bv->type->named->kind != ANL_NAMED_STRUCT) {
      return ev_fail(ev, place, ANL_DIAG_PLACE_INVALID,
                     "field projection requires a struct");
    }
    size_t fidx = 0;
    if (!eval_struct_field_index(ev, bv->type, items[2], &fidx) ||
        fidx >= bv->as.aggregate.count ||
        bv->as.aggregate.items[fidx] == NULL) {
      return ev_fail(ev, items[2], ANL_DIAG_UNKNOWN_NAME,
                     "unknown or uninitialized field");
    }
    size_t foff = 0;
    if (!eval_struct_field_info(ev, bv->type, fidx, &foff, NULL, NULL)) {
      if (!ev->failed) {
        ev_fail(ev, place, ANL_DIAG_PLACE_INVALID, "field layout unavailable");
      }
      return false;
    }
    base.offset += foff;
    base.value = bv->as.aggregate.items[fidx];
    *out = base;
    return true;
  }
  if (atom_is(items[0], "index")) {
    if (!is_atom(items[2]) || items[2]->as.atom.len == 0) {
      return ev_fail(ev, place, ANL_DIAG_PLACE_INVALID,
                     "index place requires a constant index");
    }
    size_t idx = 0;
    for (size_t i = 0; i < items[2]->as.atom.len; ++i) {
      unsigned char c = (unsigned char)items[2]->as.atom.data[i];
      if (c < '0' || c > '9') {
        return ev_fail(ev, place, ANL_DIAG_PLACE_INVALID,
                       "invalid array index");
      }
      idx = idx * 10u + (size_t)(c - '0');
    }
    anl_eval_value *bv = base.value;
    if (bv == NULL || bv->type == NULL || bv->type->kind != ANL_SEM_ARRAY ||
        idx >= bv->as.aggregate.count ||
        bv->as.aggregate.items[idx] == NULL) {
      return ev_fail(ev, place, ANL_DIAG_PLACE_INVALID,
                     "invalid or uninitialized array element");
    }
    size_t es = 0;
    size_t ea = 1;
    if (!eval_type_size_align(ev, bv->type->element, &es, &ea)) {
      return ev_fail(ev, place, ANL_DIAG_PLACE_INVALID,
                     "array element layout unavailable");
    }
    base.offset += idx * es;
    base.value = bv->as.aggregate.items[idx];
    *out = base;
    return true;
  }
  return ev_fail(ev, place, ANL_DIAG_PLACE_INVALID, "invalid ptr.addr place");
}

static bool eval_pointer_addr(const anl_eval_value *v, uint64_t *out) {
  if (v == NULL || v->type == NULL ||
      (v->type->kind != ANL_SEM_PTR && v->type->kind != ANL_SEM_PTR_MUT)) {
    return false;
  }
  *out = v->as.integer;
  return true;
}

static anl_eval_value *eval_ptr_check_access(anl_eval_ctx *ev, uint64_t addr,
                                             const anl_sem_type *target,
                                             bool is_load, eval_alloc **out_alloc,
                                             size_t *out_off,
                                             size_t *out_width) {
  if (addr == 0u) {
    return eval_trap(ev, "raw memory error: null dereference");
  }
  size_t off = 0;
  eval_alloc *alloc = eval_alloc_find(ev, addr, &off);
  if (alloc == NULL) {
    return eval_trap(ev, "raw memory error: unknown external allocation");
  }
  if (alloc->backing) {
    eval_backing_sync(ev, alloc);
    if (ev->failed) {
      return NULL;
    }
  }
  if (alloc->state != EVAL_ALLOC_ALIVE) {
    const char *what = alloc->state == EVAL_ALLOC_CLOSED ? "closed" : "freed";
    return eval_trap(ev,
                     "raw memory error: use after free (allocation #%llu %s)",
                     (unsigned long long)alloc->id, what);
  }
  size_t tsize = 0;
  size_t talign = 1;
  if (!eval_type_size_align(ev, target, &tsize, &talign)) {
    ev_fail(ev, NULL, ANL_DIAG_TYPE_INVALID,
            "raw pointer target layout unavailable");
    return NULL;
  }
  if (off > alloc->size || tsize > alloc->size - off) {
    return eval_trap(ev,
                     "raw memory error: out-of-bounds access at offset %zu "
                     "(allocation #%llu)",
                     off, (unsigned long long)alloc->id);
  }
  if (talign > 1u && addr % (uint64_t)talign != 0u) {
    char name[64];
    eval_type_name(target, name, sizeof(name));
    return eval_trap(ev, "raw memory error: misaligned access for %s "
                         "(alignment %zu)",
                     name, talign);
  }
  if (is_load) {
    for (size_t i = 0; i < tsize; ++i) {
      if (!eval_alloc_init_get(alloc, off + i)) {
        return eval_trap(ev, "raw memory error: read of uninitialized memory");
      }
    }
  }
  *out_alloc = alloc;
  *out_off = off;
  *out_width = tsize;
  return val_unit(ev);
}

static anl_eval_value *eval_ptr_op(anl_eval_ctx *ev, anl_eval_frame *frame,
                                   const anl_sexpr *form) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];

  if (atom_is(head, "ptr.addr")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "ptr.addr takes one place");
      return NULL;
    }
    eval_place_info info;
    memset(&info, 0, sizeof(info));
    if (!eval_resolve_place_info(ev, frame, items[1], &info)) {
      return NULL;
    }
    if (frame->local_allocs == NULL || info.root_index >= frame->local_count) {
      ev_fail(ev, form, ANL_DIAG_PLACE_INVALID,
              "addressable local has no allocation slot");
      return NULL;
    }
    eval_alloc *alloc = frame->local_allocs[info.root_index];
    if (alloc == NULL) {
      size_t sz = 0;
      size_t al = 1;
      if (!eval_type_size_align(ev, info.root_value->type, &sz, &al)) {
        ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
                "cannot determine size of addressable local");
        return NULL;
      }
      alloc = eval_alloc_new(ev, sz, al, EVAL_ORIGIN_FRAME);
      if (alloc == NULL) {
        return NULL;
      }
      alloc->root_slot = &frame->local_values[info.root_index];
      alloc->root_type = info.root_value->type;
      frame->local_allocs[info.root_index] = alloc;
      eval_sync_alloc_from_value(ev, alloc);
      if (ev->failed) {
        return NULL;
      }
    }
    if (info.offset >= alloc->size) {
      ev_fail(ev, form, ANL_DIAG_PLACE_INVALID,
              "place offset is outside its allocation");
      return NULL;
    }
    anl_sem_type *ptype = rt_type_wrapped(ev, ANL_SEM_PTR_MUT, info.value->type);
    anl_eval_value *out = val_new(ev, ptype);
    if (out != NULL) {
      out->as.integer = alloc->base + (uint64_t)info.offset;
    }
    return out;
  }

  if (atom_is(head, "ptr.load")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "ptr.load takes one pointer");
      return NULL;
    }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    uint64_t addr = 0;
    if (pv == NULL) {
      return NULL;
    }
    if (!eval_pointer_addr(pv, &addr)) {
      ev_fail(ev, items[1], ANL_DIAG_TYPE_MISMATCH,
              "ptr.load requires a raw pointer");
      return NULL;
    }
    anl_sem_type *target = pv->type->inner;
    eval_alloc *alloc = NULL;
    size_t off = 0;
    size_t width = 0;
    if (eval_ptr_check_access(ev, addr, target, true, &alloc, &off, &width) ==
        NULL) {
      return NULL;
    }
    anl_eval_value *out = val_new(ev, target);
    if (out == NULL) {
      return NULL;
    }
    if (!eval_deserialize_scalar(ev, alloc, off, target, out)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "cannot load raw pointer target type");
      return NULL;
    }
    return out;
  }

  if (atom_is(head, "ptr.store")) {
    if (len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "ptr.store takes a pointer and a value");
      return NULL;
    }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *val = frame_temp(ev, frame, items[2], items[2]);
    uint64_t addr = 0;
    if (pv == NULL || val == NULL) {
      return NULL;
    }
    if (!eval_pointer_addr(pv, &addr) || pv->type->kind != ANL_SEM_PTR_MUT) {
      ev_fail(ev, items[1], ANL_DIAG_TYPE_MISMATCH,
              "ptr.store requires a mutable raw pointer");
      return NULL;
    }
    anl_sem_type *target = pv->type->inner;
    eval_alloc *alloc = NULL;
    size_t off = 0;
    size_t width = 0;
    if (eval_ptr_check_access(ev, addr, target, false, &alloc, &off, &width) ==
        NULL) {
      return NULL;
    }
    if (!eval_serialize_scalar(ev, alloc, off, target, val)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "cannot store raw pointer target type");
      return NULL;
    }
    eval_sync_alloc_to_value(ev, alloc);
    if (ev->failed) {
      return NULL;
    }
    return val_unit(ev);
  }

  if (atom_is(head, "ptr.offset")) {
    if (len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "ptr.offset takes a pointer and an offset");
      return NULL;
    }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    uint64_t addr = 0;
    if (pv == NULL || ov == NULL) {
      return NULL;
    }
    if (!eval_pointer_addr(pv, &addr)) {
      ev_fail(ev, items[1], ANL_DIAG_TYPE_MISMATCH,
              "ptr.offset requires a raw pointer");
      return NULL;
    }
    if (ov->type == NULL || ov->type->kind != ANL_SEM_INT ||
        ov->type->bits != 64u || !ov->type->is_signed) {
      ev_fail(ev, items[2], ANL_DIAG_TYPE_MISMATCH,
              "ptr.offset requires an i64 offset");
      return NULL;
    }
    int64_t delta = (int64_t)ov->as.integer;
    uint64_t result = 0;
    if (delta >= 0) {
      uint64_t d = (uint64_t)delta;
      if (addr > (uint64_t)INT64_MAX ||
          d > (uint64_t)INT64_MAX - addr) {
        return eval_trap(ev, "raw memory error: address overflow");
      }
      result = addr + d;
    } else {
      uint64_t mag = (uint64_t)(-(delta + 1)) + 1u;
      if (addr < mag) {
        return eval_trap(ev, "raw memory error: address overflow");
      }
      result = addr - mag;
      if (result > (uint64_t)INT64_MAX) {
        return eval_trap(ev, "raw memory error: address overflow");
      }
    }
    anl_eval_value *out = val_new(ev, pv->type);
    if (out != NULL) {
      out->as.integer = result;
    }
    return out;
  }

  if (atom_is(head, "ptr.to_u64")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "ptr.to_u64 takes one pointer");
      return NULL;
    }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    uint64_t addr = 0;
    if (pv == NULL) {
      return NULL;
    }
    if (!eval_pointer_addr(pv, &addr)) {
      ev_fail(ev, items[1], ANL_DIAG_TYPE_MISMATCH,
              "ptr.to_u64 requires a raw pointer");
      return NULL;
    }
    return val_u64(ev, addr);
  }

  if (atom_is(head, "ptr.from_u64")) {
    if (len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "ptr.from_u64 takes a target type and an address");
      return NULL;
    }
    anl_sem_type *target = NULL;
    if (!eval_resolve_type(ev, items[1], &target) || target == NULL) {
      return NULL;
    }
    anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
    if (nv == NULL) {
      return NULL;
    }
    if (nv->type == NULL || nv->type->kind != ANL_SEM_INT ||
        nv->type->bits != 64u || nv->type->is_signed) {
      ev_fail(ev, items[2], ANL_DIAG_TYPE_MISMATCH,
              "ptr.from_u64 requires a u64 address");
      return NULL;
    }
    anl_sem_type *ptype = rt_type_wrapped(ev, ANL_SEM_PTR_MUT, target);
    anl_eval_value *out = val_new(ev, ptype);
    if (out != NULL) {
      out->as.integer = nv->as.integer;
    }
    return out;
  }

  if (atom_is(head, "ptr.null")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "ptr.null takes one target type");
      return NULL;
    }
    anl_sem_type *target = NULL;
    if (!eval_resolve_type(ev, items[1], &target) || target == NULL) {
      return NULL;
    }
    anl_sem_type *ptype = rt_type_wrapped(ev, ANL_SEM_PTR_MUT, target);
    anl_eval_value *out = val_new(ev, ptype);
    if (out != NULL) {
      out->as.integer = 0;
    }
    return out;
  }

  if (atom_is(head, "ptr.is_null")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "ptr.is_null takes one pointer");
      return NULL;
    }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    uint64_t addr = 0;
    if (pv == NULL) {
      return NULL;
    }
    if (!eval_pointer_addr(pv, &addr)) {
      ev_fail(ev, items[1], ANL_DIAG_TYPE_MISMATCH,
              "ptr.is_null requires a raw pointer");
      return NULL;
    }
    return val_bool(ev, addr == 0u);
  }

  if (atom_is(head, "ptr.eq")) {
    if (len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "ptr.eq takes two pointers");
      return NULL;
    }
    anl_eval_value *av = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *bv = frame_temp(ev, frame, items[2], items[2]);
    uint64_t aaddr = 0;
    uint64_t baddr = 0;
    if (av == NULL || bv == NULL) {
      return NULL;
    }
    if (!eval_pointer_addr(av, &aaddr) || !eval_pointer_addr(bv, &baddr)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
              "ptr.eq requires raw pointers");
      return NULL;
    }
    return val_bool(ev, aaddr == baddr);
  }

  ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid ptr.* instruction");
  return NULL;
}

static uint32_t sync_next_generation(uint32_t generation) {
  generation += 1u;
  if (generation == 0u) {
    generation = 1u;
  }
  return generation;
}

static int64_t sync_handle_make(size_t slot, uint32_t generation) {
  return (int64_t)(((uint64_t)generation << 16) | (uint64_t)(slot + 1u));
}

static bool sync_handle_decode(int64_t handle, size_t *slot_out,
                               uint32_t *generation_out) {
  if (handle <= 0) {
    return false;
  }
  uint64_t raw = (uint64_t)handle;
  uint64_t slot_plus_one = raw & 0xffffu;
  uint64_t generation = raw >> 16;
  if (slot_plus_one == 0u || slot_plus_one > EVAL_SYNC_SLOT_COUNT ||
      generation == 0u || generation > 0xffffffffu) {
    return false;
  }
  *slot_out = (size_t)(slot_plus_one - 1u);
  *generation_out = (uint32_t)generation;
  return true;
}

static eval_sync_atomic_slot *sync_atomic_lookup(anl_eval_ctx *ev,
                                                 int64_t handle) {
  size_t slot = 0;
  uint32_t generation = 0;
  if (!sync_handle_decode(handle, &slot, &generation)) {
    return NULL;
  }
  eval_sync_atomic_slot *s = &ev->sync_atomics[slot];
  if (!s->used || s->generation != generation) {
    return NULL;
  }
  return s;
}

static int64_t sync_atomic_alloc(anl_eval_ctx *ev, uint64_t value,
                                 bool u64) {
  for (size_t i = 0; i < EVAL_SYNC_SLOT_COUNT; ++i) {
    eval_sync_atomic_slot *s = &ev->sync_atomics[i];
    if (!s->used) {
      if (s->generation == 0u) {
        s->generation = 1u;
      }
      s->used = true;
      s->value = u64 ? value : (value & 0xffffffffu);
      return sync_handle_make(i, s->generation);
    }
  }
  return 0;
}

static eval_sync_mutex_slot *sync_mutex_lookup(anl_eval_ctx *ev,
                                               int64_t handle) {
  size_t slot = 0;
  uint32_t generation = 0;
  if (!sync_handle_decode(handle, &slot, &generation)) {
    return NULL;
  }
  eval_sync_mutex_slot *s = &ev->sync_mutexes[slot];
  if (!s->used || s->generation != generation) {
    return NULL;
  }
  return s;
}

static int64_t sync_mutex_alloc(anl_eval_ctx *ev) {
  for (size_t i = 0; i < EVAL_SYNC_SLOT_COUNT; ++i) {
    eval_sync_mutex_slot *s = &ev->sync_mutexes[i];
    if (!s->used) {
      if (s->generation == 0u) {
        s->generation = 1u;
      }
      s->used = true;
      s->locked = false;
      s->owner = 0u;
      return sync_handle_make(i, s->generation);
    }
  }
  return 0;
}

static eval_sync_condvar_slot *sync_condvar_lookup(anl_eval_ctx *ev,
                                                   int64_t handle) {
  size_t slot = 0;
  uint32_t generation = 0;
  if (!sync_handle_decode(handle, &slot, &generation)) {
    return NULL;
  }
  eval_sync_condvar_slot *s = &ev->sync_condvars[slot];
  if (!s->used || s->generation != generation) {
    return NULL;
  }
  return s;
}

static int64_t sync_condvar_alloc(anl_eval_ctx *ev) {
  for (size_t i = 0; i < EVAL_SYNC_SLOT_COUNT; ++i) {
    eval_sync_condvar_slot *s = &ev->sync_condvars[i];
    if (!s->used) {
      if (s->generation == 0u) {
        s->generation = 1u;
      }
      s->used = true;
      return sync_handle_make(i, s->generation);
    }
  }
  return 0;
}

static eval_sync_thread_slot *sync_thread_lookup(anl_eval_ctx *ev,
                                                 int64_t handle) {
  size_t slot = 0;
  uint32_t generation = 0;
  if (!sync_handle_decode(handle, &slot, &generation)) {
    return NULL;
  }
  eval_sync_thread_slot *s = &ev->sync_threads[slot];
  if (!s->used || s->generation != generation) {
    return NULL;
  }
  return s;
}

static int64_t sync_thread_alloc(anl_eval_ctx *ev) {
  for (size_t i = 0; i < EVAL_SYNC_SLOT_COUNT; ++i) {
    eval_sync_thread_slot *s = &ev->sync_threads[i];
    if (!s->used) {
      if (s->generation == 0u) {
        s->generation = 1u;
      }
      s->used = true;
      s->result = 0u;
      return sync_handle_make(i, s->generation);
    }
  }
  return 0;
}

static bool sync_int_operand(anl_eval_ctx *ev, anl_eval_frame *frame,
                             const anl_sexpr *form, const anl_sexpr *item,
                             anl_eval_value **out) {
  anl_eval_value *v = frame_temp(ev, frame, item, item);
  if (v == NULL) {
    return false;
  }
  if (v->type == NULL || v->type->kind != ANL_SEM_INT) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
            "sync builtin requires integer operands");
    return false;
  }
  *out = v;
  return true;
}

static int64_t sync_handle_value(const anl_eval_value *v) {
  return raw_signed(v->as.integer, v->type->bits);
}

static uint64_t sync_u64_value(const anl_eval_value *v) {
  return v->as.integer & int_mask(v->type->bits);
}

static uint32_t sync_order_value(const anl_eval_value *v) {
  return (uint32_t)(v->as.integer & 0xffffffffu);
}

static anl_eval_value *eval_sync_op(anl_eval_ctx *ev, anl_eval_frame *frame,
                                    const anl_sexpr *form) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];
  const uint64_t current_thread = ev->sync_thread;

  if (atom_is(head, "sync.atomic_new_u64") ||
      atom_is(head, "sync.atomic_new_u32")) {
    const bool u64 = atom_is(head, "sync.atomic_new_u64");
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid sync.atomic_new");
      return NULL;
    }
    anl_eval_value *vv = NULL;
    if (!sync_int_operand(ev, frame, form, items[1], &vv)) {
      return NULL;
    }
    int64_t h = sync_atomic_alloc(ev, sync_u64_value(vv), u64);
    return val_i64(ev, h);
  }
  if (atom_is(head, "sync.atomic_free")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid sync.atomic_free");
      return NULL;
    }
    anl_eval_value *hv = NULL;
    if (!sync_int_operand(ev, frame, form, items[1], &hv)) {
      return NULL;
    }
    eval_sync_atomic_slot *s = sync_atomic_lookup(ev, sync_handle_value(hv));
    if (s == NULL) {
      return val_bool(ev, false);
    }
    s->used = false;
    s->value = 0u;
    s->generation = sync_next_generation(s->generation);
    return val_bool(ev, true);
  }
  if (atom_is(head, "sync.atomic_load_u64") ||
      atom_is(head, "sync.atomic_load_u32")) {
    const bool u64 = atom_is(head, "sync.atomic_load_u64");
    if (len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid sync.atomic_load");
      return NULL;
    }
    anl_eval_value *hv = NULL, *ov = NULL;
    if (!sync_int_operand(ev, frame, form, items[1], &hv) ||
        !sync_int_operand(ev, frame, form, items[2], &ov)) {
      return NULL;
    }
    if (sync_order_value(ov) > 4u) {
      return u64 ? val_u64(ev, 0u) : val_u32(ev, 0u);
    }
    eval_sync_atomic_slot *s = sync_atomic_lookup(ev, sync_handle_value(hv));
    if (s == NULL) {
      return u64 ? val_u64(ev, 0u) : val_u32(ev, 0u);
    }
    if (u64) {
      return val_u64(ev, s->value);
    }
    return val_u32(ev, (uint32_t)(s->value & 0xffffffffu));
  }
  if (atom_is(head, "sync.atomic_store_u64") ||
      atom_is(head, "sync.atomic_store_u32")) {
    const bool u64 = atom_is(head, "sync.atomic_store_u64");
    if (len != 4) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid sync.atomic_store");
      return NULL;
    }
    anl_eval_value *hv = NULL, *vv = NULL, *ov = NULL;
    if (!sync_int_operand(ev, frame, form, items[1], &hv) ||
        !sync_int_operand(ev, frame, form, items[2], &vv) ||
        !sync_int_operand(ev, frame, form, items[3], &ov)) {
      return NULL;
    }
    if (sync_order_value(ov) > 4u) {
      return val_bool(ev, false);
    }
    eval_sync_atomic_slot *s = sync_atomic_lookup(ev, sync_handle_value(hv));
    if (s == NULL) {
      return val_bool(ev, false);
    }
    uint64_t value = sync_u64_value(vv);
    s->value = u64 ? value : (value & 0xffffffffu);
    return val_bool(ev, true);
  }
  if (atom_is(head, "sync.atomic_add_u64") ||
      atom_is(head, "sync.atomic_add_u32") ||
      atom_is(head, "sync.atomic_sub_u64") ||
      atom_is(head, "sync.atomic_sub_u32")) {
    const bool u64 = atom_is(head, "sync.atomic_add_u64") ||
                     atom_is(head, "sync.atomic_sub_u64");
    const bool add = atom_is(head, "sync.atomic_add_u64") ||
                     atom_is(head, "sync.atomic_add_u32");
    if (len != 4) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid sync.atomic_add/sub");
      return NULL;
    }
    anl_eval_value *hv = NULL, *vv = NULL, *ov = NULL;
    if (!sync_int_operand(ev, frame, form, items[1], &hv) ||
        !sync_int_operand(ev, frame, form, items[2], &vv) ||
        !sync_int_operand(ev, frame, form, items[3], &ov)) {
      return NULL;
    }
    if (sync_order_value(ov) > 4u) {
      return u64 ? val_u64(ev, 0u) : val_u32(ev, 0u);
    }
    eval_sync_atomic_slot *s = sync_atomic_lookup(ev, sync_handle_value(hv));
    if (s == NULL) {
      return u64 ? val_u64(ev, 0u) : val_u32(ev, 0u);
    }
    if (u64) {
      uint64_t old = s->value;
      uint64_t delta = sync_u64_value(vv);
      s->value = add ? (old + delta) : (old - delta);
      return val_u64(ev, old);
    }
    uint32_t old = (uint32_t)(s->value & 0xffffffffu);
    uint32_t delta = (uint32_t)(sync_u64_value(vv) & 0xffffffffu);
    uint32_t next = add ? (uint32_t)(old + delta)
                        : (uint32_t)(old - delta);
    s->value = (uint64_t)next;
    return val_u32(ev, old);
  }
  if (atom_is(head, "sync.atomic_cas_u64") ||
      atom_is(head, "sync.atomic_cas_u32")) {
    const bool u64 = atom_is(head, "sync.atomic_cas_u64");
    if (len != 5) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid sync.atomic_cas");
      return NULL;
    }
    anl_eval_value *hv = NULL, *evv = NULL, *dv = NULL, *ov = NULL;
    if (!sync_int_operand(ev, frame, form, items[1], &hv) ||
        !sync_int_operand(ev, frame, form, items[2], &evv) ||
        !sync_int_operand(ev, frame, form, items[3], &dv) ||
        !sync_int_operand(ev, frame, form, items[4], &ov)) {
      return NULL;
    }
    if (sync_order_value(ov) > 4u) {
      return val_bool(ev, false);
    }
    eval_sync_atomic_slot *s = sync_atomic_lookup(ev, sync_handle_value(hv));
    if (s == NULL) {
      return val_bool(ev, false);
    }
    if (u64) {
      uint64_t expected = sync_u64_value(evv);
      uint64_t desired = sync_u64_value(dv);
      if (s->value != expected) {
        return val_bool(ev, false);
      }
      s->value = desired;
      return val_bool(ev, true);
    }
    uint32_t expected = (uint32_t)(sync_u64_value(evv) & 0xffffffffu);
    uint32_t desired = (uint32_t)(sync_u64_value(dv) & 0xffffffffu);
    if ((uint32_t)(s->value & 0xffffffffu) != expected) {
      return val_bool(ev, false);
    }
    s->value = (uint64_t)desired;
    return val_bool(ev, true);
  }
  if (atom_is(head, "sync.mutex_new")) {
    if (len != 1) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid sync.mutex_new");
      return NULL;
    }
    return val_i64(ev, sync_mutex_alloc(ev));
  }
  if (atom_is(head, "sync.mutex_free") ||
      atom_is(head, "sync.mutex_lock") ||
      atom_is(head, "sync.mutex_try_lock") ||
      atom_is(head, "sync.mutex_unlock")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid sync mutex op");
      return NULL;
    }
    anl_eval_value *hv = NULL;
    if (!sync_int_operand(ev, frame, form, items[1], &hv)) {
      return NULL;
    }
    eval_sync_mutex_slot *s = sync_mutex_lookup(ev, sync_handle_value(hv));
    if (atom_is(head, "sync.mutex_free")) {
      if (s == NULL || s->locked) {
        return val_bool(ev, false);
      }
      s->used = false;
      s->owner = 0u;
      s->generation = sync_next_generation(s->generation);
      return val_bool(ev, true);
    }
    if (atom_is(head, "sync.mutex_unlock")) {
      if (s == NULL || !s->locked || s->owner != current_thread) {
        return val_bool(ev, false);
      }
      s->locked = false;
      s->owner = 0u;
      return val_bool(ev, true);
    }
    if (s == NULL) {
      return val_bool(ev, false);
    }
    if (atom_is(head, "sync.mutex_try_lock")) {
      if (s->locked) {
        return val_bool(ev, false);
      }
      s->locked = true;
      s->owner = current_thread;
      return val_bool(ev, true);
    }
    if (s->locked) {
      if (s->owner == current_thread) {
        return val_bool(ev, false);
      }
      return eval_trap(ev, "sync error: would block on mutex lock");
    }
    s->locked = true;
    s->owner = current_thread;
    return val_bool(ev, true);
  }
  if (atom_is(head, "sync.condvar_new")) {
    if (len != 1) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid sync.condvar_new");
      return NULL;
    }
    return val_i64(ev, sync_condvar_alloc(ev));
  }
  if (atom_is(head, "sync.condvar_free") ||
      atom_is(head, "sync.condvar_signal") ||
      atom_is(head, "sync.condvar_broadcast")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid sync condvar op");
      return NULL;
    }
    anl_eval_value *cv = NULL;
    if (!sync_int_operand(ev, frame, form, items[1], &cv)) {
      return NULL;
    }
    eval_sync_condvar_slot *s =
        sync_condvar_lookup(ev, sync_handle_value(cv));
    if (s == NULL) {
      return val_bool(ev, false);
    }
    if (atom_is(head, "sync.condvar_free")) {
      s->used = false;
      s->generation = sync_next_generation(s->generation);
    }
    return val_bool(ev, true);
  }
  if (atom_is(head, "sync.condvar_wait")) {
    if (len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid sync.condvar_wait");
      return NULL;
    }
    anl_eval_value *cv = NULL, *mv = NULL;
    if (!sync_int_operand(ev, frame, form, items[1], &cv) ||
        !sync_int_operand(ev, frame, form, items[2], &mv)) {
      return NULL;
    }
    eval_sync_condvar_slot *cs =
        sync_condvar_lookup(ev, sync_handle_value(cv));
    eval_sync_mutex_slot *ms = sync_mutex_lookup(ev, sync_handle_value(mv));
    if (cs == NULL || ms == NULL) {
      return val_bool(ev, false);
    }
    if (!ms->locked || ms->owner != current_thread) {
      return val_bool(ev, false);
    }
    return eval_trap(ev, "sync error: would block on condvar wait");
  }
  if (atom_is(head, "sync.thread_id")) {
    if (len != 1) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid sync.thread_id");
      return NULL;
    }
    return val_u64(ev, current_thread);
  }
  if (atom_is(head, "sync.tls_get")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid sync.tls_get");
      return NULL;
    }
    anl_eval_value *sv = NULL;
    if (!sync_int_operand(ev, frame, form, items[1], &sv)) {
      return NULL;
    }
    uint32_t slot = (uint32_t)(sync_u64_value(sv) & 0xffffffffu);
    if (slot >= EVAL_SYNC_TLS_COUNT) {
      return val_u64(ev, 0u);
    }
    return val_u64(ev, ev->sync_tls[slot]);
  }
  if (atom_is(head, "sync.tls_set")) {
    if (len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid sync.tls_set");
      return NULL;
    }
    anl_eval_value *sv = NULL, *vv = NULL;
    if (!sync_int_operand(ev, frame, form, items[1], &sv) ||
        !sync_int_operand(ev, frame, form, items[2], &vv)) {
      return NULL;
    }
    uint32_t slot = (uint32_t)(sync_u64_value(sv) & 0xffffffffu);
    if (slot >= EVAL_SYNC_TLS_COUNT) {
      return val_bool(ev, false);
    }
    ev->sync_tls[slot] = sync_u64_value(vv);
    return val_bool(ev, true);
  }
  ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
          "unsupported sync instruction in eval");
  return NULL;
}

static bool sync_thread_fn_signature_ok(const anl_eval_value *fv) {
  if (fv == NULL || fv->type == NULL || fv->type->kind != ANL_SEM_FN) {
    return false;
  }
  const anl_sem_type *t = fv->type;
  if (t->fn_param_count != 1u || t->fn_params == NULL ||
      t->fn_params[0] == NULL || t->fn_ret == NULL) {
    return false;
  }
  const anl_sem_type *p = t->fn_params[0];
  const anl_sem_type *r = t->fn_ret;
  return p->kind == ANL_SEM_INT && p->bits == 64u && !p->is_signed &&
         r->kind == ANL_SEM_INT && r->bits == 64u && !r->is_signed &&
         (t->fn_effects & ANL_EFFECT_TASK) != 0u;
}

static anl_eval_value *eval_thread_op(anl_eval_ctx *ev, anl_eval_frame *frame,
                                      const anl_sexpr *form) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];
  if (atom_is(head, "thread.spawn")) {
    if (len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid thread.spawn");
      return NULL;
    }
    anl_eval_value *fv = frame_temp(ev, frame, items[1], items[1]);
    if (fv == NULL) {
      return NULL;
    }
    if (!sync_thread_fn_signature_ok(fv)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
              "thread.spawn worker must be (fn (params u64) (ret u64) "
              "(effects ... task))");
      return NULL;
    }
    anl_eval_value *arg = frame_temp(ev, frame, items[2], items[2]);
    if (arg == NULL) {
      return NULL;
    }
    if (arg->type == NULL || arg->type->kind != ANL_SEM_INT ||
        arg->type->bits != 64u || arg->type->is_signed) {
      ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
              "thread.spawn argument requires u64");
      return NULL;
    }
    if (!eval_build_fn_table(ev)) {
      return NULL;
    }
    const size_t index = fv->as.fn_index;
    if (index >= ev->fn_count) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "function value index out of range");
      return NULL;
    }
    const anl_fn_entry *entry = ev->fn_table[index];
    if (entry == NULL || entry->name == NULL || !is_atom(entry->name)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "invalid function table entry");
      return NULL;
    }
    anl_sem_type *target_sig = NULL;
    if (!anl_check_resolve_fn_signature(ev->chk, entry->name, &target_sig) ||
        target_sig == NULL) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "cannot resolve thread.spawn worker signature");
      return NULL;
    }
    if (!anl_sem_type_equal(fv->type, target_sig)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "function value signature mismatch");
      return NULL;
    }
    int64_t handle = sync_thread_alloc(ev);
    if (handle == 0) {
      return val_i64(ev, 0);
    }
    eval_sync_thread_slot *slot = sync_thread_lookup(ev, handle);
    if (slot == NULL) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "thread handle allocation failed");
      return NULL;
    }
    const uint64_t new_id = ev->sync_next_thread_id;
    ev->sync_next_thread_id += 1u;
    const uint64_t saved_thread = ev->sync_thread;
    const uint64_t saved_async_scope = anl_async_current_scope();
    uint64_t saved_tls[EVAL_SYNC_TLS_COUNT];
    memcpy(saved_tls, ev->sync_tls, sizeof(saved_tls));
    ev->sync_thread = new_id;
    anl_async_set_scope(new_id);
    memset(ev->sync_tls, 0, sizeof(ev->sync_tls));
    anl_eval_value *result = NULL;
    const bool ok = eval_function(ev, entry->name->as.atom.data,
                                  entry->name->as.atom.len, &arg, 1u,
                                  &result);
    ev->sync_thread = saved_thread;
    anl_async_set_scope(saved_async_scope);
    anl_async_release_scope(new_id);
    memcpy(ev->sync_tls, saved_tls, sizeof(saved_tls));
    if (!ok || result == NULL) {
      slot->used = false;
      slot->result = 0u;
      slot->generation = sync_next_generation(slot->generation);
      return NULL;
    }
    if (result->type == NULL || result->type->kind != ANL_SEM_INT ||
        result->type->bits != 64u || result->type->is_signed) {
      slot->used = false;
      slot->result = 0u;
      slot->generation = sync_next_generation(slot->generation);
      ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
              "thread.spawn worker must return u64");
      return NULL;
    }
    slot->result = sync_u64_value(result);
    return val_i64(ev, handle);
  }
  if (atom_is(head, "thread.join")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid thread.join");
      return NULL;
    }
    anl_eval_value *hv = NULL;
    if (!sync_int_operand(ev, frame, form, items[1], &hv)) {
      return NULL;
    }
    eval_sync_thread_slot *slot = sync_thread_lookup(ev, sync_handle_value(hv));
    if (slot == NULL) {
      return val_u64(ev, 0u);
    }
    const uint64_t result = slot->result;
    slot->used = false;
    slot->result = 0u;
    slot->generation = sync_next_generation(slot->generation);
    return val_u64(ev, result);
  }
  ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
          "unsupported thread instruction in eval");
  return NULL;
}

static bool eval_slice_bound_value(anl_eval_ctx *ev, anl_eval_frame *frame,
                                   const anl_sexpr *operand, uint64_t *out) {
  if (is_atom(operand) && is_temp_atom(operand)) {
    anl_eval_value *v = frame_temp(ev, frame, operand, operand);
    if (v == NULL) {
      return false;
    }
    if (v->type == NULL || v->type->kind != ANL_SEM_INT ||
        v->type->bits > 64u) {
      ev_fail(ev, operand, ANL_DIAG_TYPE_MISMATCH,
              "slice bounds must be integers");
      return false;
    }
    if (v->type->is_signed) {
      const int64_t signed_value = raw_signed(v->as.integer, v->type->bits);
      *out = signed_value < 0 ? UINT64_MAX : (uint64_t)signed_value;
    } else {
      *out = v->as.integer & int_mask(v->type->bits);
    }
    return true;
  }
  bool ok = false;
  const int64_t literal = parse_int_atom(operand, false, &ok);
  if (!ok || literal < 0) {
    ev_fail(ev, operand, ANL_DIAG_TYPE_INVALID,
            "slice bounds are out of range");
    return false;
  }
  *out = (uint64_t)literal;
  return true;
}

static void eval_drop_value_tree(anl_eval_ctx *ev, anl_eval_value *value) {
  (void)ev;
  if (value == NULL || value->type == NULL) return;
  if (value->is_method_value) {
    if (!value->as.method.dyn &&
        (value->as.method.mode == 3 || value->as.method.mode == 4)) {
      if (value->as.method.recv != NULL && !value->as.method.consumed) {
        eval_drop_value_tree(ev, value->as.method.recv);
      }
      value->as.method.recv = NULL;
      value->as.method.consumed = true;
    }
    return;
  }
  switch (value->type->kind) {
    case ANL_SEM_CLOSURE:
      if (value->as.closure.consumed) return;
      value->as.closure.consumed = true;
      if (value->as.closure.env != NULL) {
        anl_eval_value *env = value->as.closure.env;
        for (size_t i = env->as.aggregate.count; i > 0; --i) {
          if (env->as.aggregate.items != NULL) {
            eval_drop_value_tree(ev, env->as.aggregate.items[i - 1u]);
            env->as.aggregate.items[i - 1u] = NULL;
          }
        }
        env->as.aggregate.items = NULL;
        env->as.aggregate.count = 0;
        value->as.closure.env = NULL;
      }
      return;
    case ANL_SEM_DYN:
      if (value->as.dyn.data != NULL) {
        eval_drop_value_tree(ev, value->as.dyn.data);
        value->as.dyn.data = NULL;
      }
      if (value->owner_alloc != NULL &&
          value->owner_alloc->state == EVAL_ALLOC_ALIVE) {
        value->owner_alloc->state = EVAL_ALLOC_FREED;
      }
      return;
    case ANL_SEM_OWN:
    case ANL_SEM_SHARED:
      if (value->owner_alloc != NULL &&
          value->owner_alloc->state == EVAL_ALLOC_ALIVE) {
        value->owner_alloc->state = EVAL_ALLOC_FREED;
      }
      return;
    case ANL_SEM_ARRAY:
      for (size_t i = 0; i < value->as.aggregate.count; ++i) {
        eval_drop_value_tree(ev, value->as.aggregate.items[i]);
      }
      return;
    case ANL_SEM_RESULT:
      if (value->as.result.ok && value->as.result.payload != NULL) {
        eval_drop_value_tree(ev, value->as.result.payload);
      }
      return;
    case ANL_SEM_NAMED:
      if (value->type->named != NULL &&
          value->type->named->kind == ANL_NAMED_STRUCT) {
        for (size_t i = 0; i < value->as.aggregate.count; ++i) {
          eval_drop_value_tree(ev, value->as.aggregate.items[i]);
        }
      } else if (value->type->named != NULL &&
                 value->type->named->kind == ANL_NAMED_ENUM) {
        for (size_t i = 0; i < value->as.enum_value.count; ++i) {
          eval_drop_value_tree(ev, value->as.enum_value.items[i]);
        }
      }
      return;
    default:
      return;
  }
}

static bool eval_parse_slot_atom(const anl_sexpr *atom, size_t *out) {
  if (!is_atom(atom) || atom->as.atom.len == 0) return false;
  size_t v = 0;
  for (size_t i = 0; i < atom->as.atom.len; ++i) {
    unsigned char c = (unsigned char)atom->as.atom.data[i];
    if (c < '0' || c > '9') return false;
    if (v > ((size_t)-1 - (size_t)(c - '0')) / 10u) return false;
    v = v * 10u + (size_t)(c - '0');
  }
  *out = v;
  return true;
}

static anl_eval_value *eval_method_make_concrete(anl_eval_ctx *ev,
                                                 anl_eval_frame *frame,
                                                 const anl_sexpr *form) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  if (len < 6u || len > 7u || !is_atom(items[1]) || !is_atom(items[2]) ||
      !is_atom(items[3]) || !is_atom(items[4]) || !is_list(items[5])) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
            "malformed method.make.concrete instruction");
    return NULL;
  }
  int mode = -1;
  if (atom_is(items[4], "static")) mode = 0;
  else if (atom_is(items[4], "ref")) mode = 1;
  else if (atom_is(items[4], "ref-mut")) mode = 2;
  else if (atom_is(items[4], "own")) mode = 3;
  else if (atom_is(items[4], "capture-ref")) mode = 4;
  if (mode < 0 || (mode == 0 ? len != 6u : len != 7u)) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
            "malformed method.make.concrete instruction");
    return NULL;
  }
  anl_sem_type *fn_type = NULL;
  if (!eval_resolve_type(ev, items[5], &fn_type) || fn_type == NULL ||
      fn_type->kind != ANL_SEM_FN) {
    ev_fail(ev, items[5], ANL_DIAG_TYPE_INVALID,
            "method.make.concrete requires a function value type");
    return NULL;
  }
  anl_eval_value *recv = NULL;
  if (mode != 0) {
    recv = frame_temp(ev, frame, items[6], items[6]);
    if (recv == NULL) return NULL;
  }
  anl_eval_value *out = val_new(ev, fn_type);
  if (out == NULL) return NULL;
  out->is_method_value = true;
  out->as.method.dyn = false;
  out->as.method.linear = fn_type->fn_linear;
  out->as.method.consumed = false;
  out->as.method.mode = mode;
  out->as.method.symbol = items[3];
  out->as.method.trait = items[1];
  out->as.method.method = items[2];
  out->as.method.recv = recv;
  out->as.method.cell = NULL;
  if (mode == 4) {
    anl_eval_value **cell = (anl_eval_value **)ev_alloc(
        ev, sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
    if (cell == NULL) return NULL;
    *cell = recv;
    out->as.method.cell = cell;
  }
  return out;
}

static anl_eval_value *eval_method_make_dyn(anl_eval_ctx *ev,
                                            anl_eval_frame *frame,
                                            const anl_sexpr *form) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  if (form->as.list.len != 8u || !is_atom(items[1]) || !is_atom(items[2]) ||
      !is_atom(items[3]) || !is_atom(items[4]) || !is_atom(items[5]) ||
      !is_list(items[6])) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
            "malformed method.make.dyn instruction");
    return NULL;
  }
  if (!atom_is(items[4], "ref") && !atom_is(items[4], "ref-mut")) {
    ev_fail(ev, items[4], ANL_DIAG_TYPE_INVALID,
            "malformed method.make.dyn receiver kind");
    return NULL;
  }
  const bool method_mut = atom_is(items[5], "mut");
  if (!method_mut && !atom_is(items[5], "shared")) {
    ev_fail(ev, items[5], ANL_DIAG_TYPE_INVALID,
            "malformed method.make.dyn receiver kind");
    return NULL;
  }
  size_t slot = 0;
  if (!eval_parse_slot_atom(items[3], &slot)) {
    ev_fail(ev, items[3], ANL_DIAG_TYPE_INVALID,
            "malformed method.make.dyn vtable slot");
    return NULL;
  }
  anl_sem_type *fn_type = NULL;
  if (!eval_resolve_type(ev, items[6], &fn_type) || fn_type == NULL ||
      fn_type->kind != ANL_SEM_FN) {
    ev_fail(ev, items[6], ANL_DIAG_TYPE_INVALID,
            "method.make.dyn requires a function value type");
    return NULL;
  }
  anl_eval_value *recv = frame_temp(ev, frame, items[7], items[7]);
  if (recv == NULL) return NULL;
  anl_eval_value *out = val_new(ev, fn_type);
  if (out == NULL) return NULL;
  out->is_method_value = true;
  out->as.method.dyn = true;
  out->as.method.linear = fn_type->fn_linear;
  out->as.method.consumed = false;
  out->as.method.method_mut = method_mut;
  out->as.method.mode = atom_is(items[4], "ref-mut") ? 2 : 1;
  out->as.method.slot = slot;
  out->as.method.symbol = NULL;
  out->as.method.trait = items[1];
  out->as.method.method = items[2];
  out->as.method.recv = recv;
  out->as.method.cell = NULL;
  return out;
}

static anl_eval_value *eval_call_method_indirect(anl_eval_ctx *ev,
                                                 anl_eval_frame *frame,
                                                 const anl_sexpr *form,
                                                 anl_eval_value *fv) {
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const size_t arg_count = len - 2u;
  if (fv->type->fn_param_count != arg_count) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
            "indirect call argument count mismatch");
    return NULL;
  }
  if (fv->as.method.linear && fv->as.method.consumed) {
    ev_fail(ev, form, ANL_DIAG_E_INIT_READ,
            "method value capture already consumed");
    return NULL;
  }
  anl_eval_value **args = NULL;
  if (arg_count > 0u) {
    args = (anl_eval_value **)ev_alloc(
        ev, arg_count * sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
    if (args == NULL) return NULL;
    for (size_t i = 0; i < arg_count; ++i) {
      anl_eval_value *v = frame_temp(ev, frame, items[i + 2], items[i + 2]);
      if (v == NULL) return NULL;
      if (fv->type->fn_params != NULL &&
          !anl_sem_type_equal(v->type, fv->type->fn_params[i])) {
        ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
                "indirect call argument type mismatch");
        return NULL;
      }
      args[i] = v;
    }
  }
  const anl_sexpr *symbol = fv->as.method.symbol;
  anl_eval_value *prefix = NULL;
  if (!fv->as.method.dyn) {
    if (fv->as.method.mode == 0) {
      prefix = NULL;
    } else if (fv->as.method.mode == 1 ||
               fv->as.method.mode == 2) {
      prefix = fv->as.method.recv;
    } else if (fv->as.method.mode == 3) {
      if (fv->as.method.recv == NULL) {
        ev_fail(ev, form, ANL_DIAG_E_INIT_READ,
                "method value capture already consumed");
        return NULL;
      }
      prefix = fv->as.method.recv;
    } else if (fv->as.method.mode == 4) {
      if (fv->as.method.cell == NULL || *fv->as.method.cell == NULL) {
        ev_fail(ev, form, ANL_DIAG_E_INIT_READ,
                "method value capture is not available");
        return NULL;
      }
      const anl_sexpr *region = fv->type->fn_method_region;
      if (region == NULL) {
        ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
                "method value region marker missing");
        return NULL;
      }
      anl_sem_type *ref_type = rt_type_region_ref(
          ev, ANL_SEM_REF, region, (*fv->as.method.cell)->type);
      if (ref_type == NULL) return NULL;
      prefix = val_new(ev, ref_type);
      if (prefix == NULL) return NULL;
      prefix->as.place = fv->as.method.cell;
    }
  } else {
    anl_eval_value *recv = fv->as.method.recv;
    if (recv == NULL || recv->as.place == NULL || *recv->as.place == NULL ||
        (*recv->as.place)->type == NULL ||
        (*recv->as.place)->type->kind != ANL_SEM_DYN ||
        (*recv->as.place)->as.dyn.data == NULL ||
        (*recv->as.place)->as.dyn.vtable == NULL) {
      ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
              "method value receiver does not match Self");
      return NULL;
    }
    anl_eval_value *dyn_val = *recv->as.place;
    const eval_dyn_vtable *vt = dyn_val->as.dyn.vtable;
    if (fv->as.method.slot >= vt->slot_count || vt->slots == NULL) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "method value vtable slot is out of range");
      return NULL;
    }
    const eval_dyn_slot *slot = &vt->slots[fv->as.method.slot];
    if (!slot->has_receiver || !is_atom(slot->symbol)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "method value vtable slot is not callable");
      return NULL;
    }
    symbol = slot->symbol;
    anl_eval_value *payload = dyn_val->as.dyn.data;
    if (payload == NULL || payload->type == NULL) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "trait object payload is not initialized");
      return NULL;
    }
    const anl_sexpr *region =
        recv->type != NULL &&
                (recv->type->kind == ANL_SEM_REF ||
                 recv->type->kind == ANL_SEM_REF_MUT)
            ? recv->type->region
            : NULL;
    anl_sem_type *ref_type = rt_type_region_ref(
        ev, fv->as.method.method_mut ? ANL_SEM_REF_MUT : ANL_SEM_REF,
        region, payload->type);
    if (ref_type == NULL) return NULL;
    prefix = val_new(ev, ref_type);
    if (prefix == NULL) return NULL;
    prefix->as.place = &dyn_val->as.dyn.data;
  }
  const size_t total = arg_count + (prefix != NULL ? 1u : 0u);
  anl_eval_value **full = NULL;
  if (total > 0u) {
    full = (anl_eval_value **)ev_alloc(
        ev, total * sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
    if (full == NULL) return NULL;
    size_t at = 0u;
    if (prefix != NULL) full[at++] = prefix;
    for (size_t i = 0; i < arg_count; ++i) full[at++] = args[i];
  }
  if (symbol == NULL || !is_atom(symbol)) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
            "method value has no callable target");
    return NULL;
  }
  anl_eval_value *result = NULL;
  if (!eval_function(ev, symbol->as.atom.data, symbol->as.atom.len, full,
                     total, &result)) {
    return NULL;
  }
  if (fv->as.method.linear) fv->as.method.consumed = true;
  if (!fv->as.method.dyn && fv->as.method.mode == 3) {
    fv->as.method.recv = NULL;
  }
  return result;
}

static anl_eval_value *eval_op(anl_eval_ctx *ev, anl_eval_frame *frame,
                              const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len == 0 ||
      !is_atom(form->as.list.items[0])) {
    ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid instruction");
    return NULL;
  }
  const anl_sexpr **items = (const anl_sexpr **)form->as.list.items;
  const size_t len = form->as.list.len;
  const anl_sexpr *head = items[0];

  if (atom_is(head, "unsafe")) {
    if (len != 2 || !is_list(items[1])) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid unsafe wrapper");
      return NULL;
    }
    return eval_op(ev, frame, items[1]);
  }
  if (is_atom(head) && head->as.atom.len >= 5u &&
      memcmp(head->as.atom.data, "sync.", 5u) == 0) {
    return eval_sync_op(ev, frame, form);
  }
  if (is_atom(head) && head->as.atom.len >= 7u &&
      memcmp(head->as.atom.data, "thread.", 7u) == 0) {
    return eval_thread_op(ev, frame, form);
  }
  if (atom_is(head, "ptr.addr") || atom_is(head, "ptr.load") ||
      atom_is(head, "ptr.store") || atom_is(head, "ptr.offset") ||
      atom_is(head, "ptr.to_u64") || atom_is(head, "ptr.from_u64") ||
      atom_is(head, "ptr.null") || atom_is(head, "ptr.is_null") ||
      atom_is(head, "ptr.eq")) {
    return eval_ptr_op(ev, frame, form);
  }
  if (atom_is(head, "const")) {
    return eval_const(ev, form);
  }
  if (atom_is(head, "fnref")) {
    if (len != 2 || !is_atom(items[1])) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid fnref form");
      return NULL;
    }
    if (!eval_build_fn_table(ev)) {
      return NULL;
    }
    size_t index = 0;
    if (!eval_fn_table_find(ev, items[1], &index)) {
      ev_fail(ev, items[1], ANL_DIAG_UNKNOWN_NAME, "unknown function in fnref");
      return NULL;
    }
    anl_sem_type *sig = NULL;
    if (!anl_check_resolve_fn_signature(ev->chk, items[1], &sig) ||
        sig == NULL) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "cannot resolve fnref function signature");
      return NULL;
    }
    anl_eval_value *v = val_new(ev, sig);
    if (v == NULL) {
      return NULL;
    }
    v->as.fn_index = index;
    return v;
  }
  if (atom_is(head, "call.indirect")) {
    if (len < 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid call.indirect form");
      return NULL;
    }
    anl_eval_value *fv = frame_temp(ev, frame, items[1], items[1]);
    if (fv == NULL) {
      return NULL;
    }
    if (fv->type == NULL || fv->type->kind != ANL_SEM_FN) {
      ev_fail(ev, items[1], ANL_DIAG_TYPE_INVALID,
              "call.indirect requires a function value");
      return NULL;
    }
    if (fv->is_method_value) {
      return eval_call_method_indirect(ev, frame, form, fv);
    }
    if (!eval_build_fn_table(ev)) {
      return NULL;
    }
    size_t index = fv->as.fn_index;
    if (index >= ev->fn_count) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "function value index out of range");
      return NULL;
    }
    const anl_fn_entry *entry = ev->fn_table[index];
    if (entry == NULL || entry->name == NULL || !is_atom(entry->name)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "invalid function table entry");
      return NULL;
    }
    anl_sem_type *target_sig = NULL;
    if (!anl_check_resolve_fn_signature(ev->chk, entry->name, &target_sig) ||
        target_sig == NULL) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "cannot resolve indirect call signature");
      return NULL;
    }
    if (!anl_sem_type_equal(fv->type, target_sig)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "function value signature mismatch");
      return NULL;
    }
    const size_t arg_count = len - 2u;
    if (fv->type->fn_param_count != arg_count) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "indirect call argument count mismatch");
      return NULL;
    }
    anl_eval_value **args = NULL;
    if (arg_count > 0) {
      args = (anl_eval_value **)ev_alloc(
          ev, arg_count * sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
      if (args == NULL) {
        return NULL;
      }
      for (size_t i = 0; i < arg_count; ++i) {
        anl_eval_value *v = frame_temp(ev, frame, items[i + 2], items[i + 2]);
        if (v == NULL) {
          return NULL;
        }
        if (fv->type->fn_params != NULL &&
            !anl_sem_type_equal(v->type, fv->type->fn_params[i])) {
          ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
                  "indirect call argument type mismatch");
          return NULL;
        }
        args[i] = v;
      }
    }
    anl_eval_value *result = NULL;
    if (!eval_function(ev, entry->name->as.atom.data,
                       entry->name->as.atom.len, args, arg_count, &result)) {
      return NULL;
    }
    return result;
  }
  if (atom_is(head, "capture.env")) {
    if (len < 2u) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "capture.env requires at least one capture");
      return NULL;
    }
    const size_t count = len - 1u;
    anl_sem_type **capture_types = (anl_sem_type **)ev_alloc(
        ev, count * sizeof(anl_sem_type *), _Alignof(anl_sem_type *));
    anl_capture_kind *capture_kinds = (anl_capture_kind *)ev_alloc(
        ev, count * sizeof(anl_capture_kind), _Alignof(anl_capture_kind));
    const anl_sexpr **capture_regions = (const anl_sexpr **)ev_alloc(
        ev, count * sizeof(const anl_sexpr *), _Alignof(const anl_sexpr *));
    anl_eval_value **capture_values = (anl_eval_value **)ev_alloc(
        ev, count * sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
    if (capture_types == NULL || capture_kinds == NULL ||
        capture_regions == NULL || capture_values == NULL) {
      return NULL;
    }
    for (size_t i = 0; i < count; ++i) {
      capture_regions[i] = NULL;
      const anl_sexpr *cap = items[i + 1u];
      const bool is_copy = is_form(cap, "copy");
      const bool is_move = is_form(cap, "move");
      const bool is_borrow = is_form(cap, "borrow");
      const bool is_borrow_mut = is_form(cap, "borrow-mut");
      const bool is_loan = is_borrow || is_borrow_mut;
      const size_t want = is_copy || is_move ? 2u : 3u;
      if ((!is_copy && !is_move && !is_loan) ||
          cap->as.list.len != want) {
        ev_fail(ev, cap, ANL_DIAG_TYPE_INVALID,
                "malformed capture.env operand");
        return NULL;
      }
      const anl_sexpr *place = cap->as.list.items[want - 1u];
      if (is_loan) {
        const anl_sexpr *region = cap->as.list.items[1];
        anl_eval_value **slot = NULL;
        if (!resolve_place(ev, frame, place, &slot)) return NULL;
        if (slot == NULL || *slot == NULL) {
          ev_fail(ev, place, ANL_DIAG_E_INIT_READ,
                  "closure capture place is uninitialized");
          return NULL;
        }
        if (!anl_check_resolve_place(frame->fc, place, &capture_types[i]) ||
            capture_types[i] == NULL) {
          ev_fail(ev, place, ANL_DIAG_TYPE_INVALID,
                  "cannot resolve closure capture type");
          return NULL;
        }
        /* S3b-h: borrowing a handle local borrows its payload cell, so the
         * capture slot type is the payload `T` and the reference points at
         * the handle's payload rather than the handle slot. */
        anl_eval_value **ref_place = slot;
        if ((capture_types[i]->kind == ANL_SEM_OWN ||
             capture_types[i]->kind == ANL_SEM_SHARED) &&
            (*slot)->as.place != NULL) {
          ref_place = (*slot)->as.place;
          capture_types[i] = capture_types[i]->inner;
        }
        anl_sem_type *ref_type = rt_type_region_ref(
            ev, is_borrow_mut ? ANL_SEM_REF_MUT : ANL_SEM_REF, region,
            capture_types[i]);
        anl_eval_value *ref = val_new(ev, ref_type);
        if (ref == NULL) return NULL;
        ref->as.place = ref_place;
        capture_values[i] = ref;
        capture_kinds[i] = is_borrow_mut ? ANL_CAPTURE_BORROW_MUT
                                         : ANL_CAPTURE_BORROW;
        capture_regions[i] = region;
        continue;
      }
      if (is_move) {
        anl_eval_value **slot = NULL;
        if (!resolve_place(ev, frame, place, &slot)) return NULL;
        if (slot == NULL || *slot == NULL) {
          ev_fail(ev, place, ANL_DIAG_E_INIT_READ,
                  "closure capture place is uninitialized");
          return NULL;
        }
        capture_values[i] = *slot;
        *slot = NULL;
        capture_types[i] = capture_values[i]->type;
        if (capture_types[i] == NULL) {
          ev_fail(ev, place, ANL_DIAG_TYPE_INVALID,
                  "cannot resolve closure capture type");
          return NULL;
        }
        capture_kinds[i] = ANL_CAPTURE_MOVE;
        continue;
      }
      if (!anl_check_resolve_place(frame->fc, place, &capture_types[i]) ||
          capture_types[i] == NULL) {
        ev_fail(ev, place, ANL_DIAG_TYPE_INVALID,
                "cannot resolve closure capture type");
        return NULL;
      }
      capture_values[i] = eval_operand(ev, frame, place);
      if (capture_values[i] == NULL) return NULL;
      capture_kinds[i] = ANL_CAPTURE_COPY;
    }
    anl_sem_type *env_type = NULL;
    if (!anl_check_capture_env_type_full(ev->chk, capture_kinds,
                                         capture_regions, capture_types,
                                         count, &env_type) ||
        env_type == NULL) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "cannot construct closure capture environment");
      return NULL;
    }
    anl_eval_value *env = val_new(ev, env_type);
    if (env == NULL) return NULL;
    env->as.aggregate.items = capture_values;
    env->as.aggregate.count = count;
    return env;
  }
  if (atom_is(head, "capture.get")) {
    if (len != 3u) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "capture.get requires environment and slot index");
      return NULL;
    }
    anl_eval_value *env = eval_operand(ev, frame, items[1]);
    if (env == NULL) return NULL;
    if (env->type == NULL || env->type->kind != ANL_SEM_CAPTURE_ENV) {
      ev_fail(ev, items[1], ANL_DIAG_TYPE_INVALID,
              "capture.get requires a capture environment");
      return NULL;
    }
    size_t index = 0;
    if (!eval_parse_slot_atom(items[2], &index) ||
        index >= env->as.aggregate.count ||
        env->as.aggregate.items == NULL) {
      ev_fail(ev, items[2], ANL_DIAG_TYPE_INVALID,
              "capture slot index is out of range");
      return NULL;
    }
    if (env->as.aggregate.items[index] == NULL) {
      ev_fail(ev, form, ANL_DIAG_E_INIT_READ,
              "closure capture slot is uninitialized");
      return NULL;
    }
    anl_eval_value *slot_value = env->as.aggregate.items[index];
    if (env->type->captures != NULL &&
        env->type->captures[index].kind == ANL_CAPTURE_MOVE) {
      env->as.aggregate.items[index] = NULL;
    }
    return slot_value;
  }
  if (atom_is(head, "capture.set")) {
    if (len != 4u) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "capture.set requires environment, slot index and value");
      return NULL;
    }
    anl_eval_value *env = eval_operand(ev, frame, items[1]);
    if (env == NULL) return NULL;
    if (env->type == NULL || env->type->kind != ANL_SEM_CAPTURE_ENV) {
      ev_fail(ev, items[1], ANL_DIAG_TYPE_INVALID,
              "capture.set requires a capture environment");
      return NULL;
    }
    size_t index = 0;
    if (!eval_parse_slot_atom(items[2], &index) ||
        index >= env->as.aggregate.count ||
        env->as.aggregate.items == NULL) {
      ev_fail(ev, items[2], ANL_DIAG_TYPE_INVALID,
              "capture slot index is out of range");
      return NULL;
    }
    const anl_capture_kind kind =
        env->type->captures != NULL ? env->type->captures[index].kind
                                    : ANL_CAPTURE_COPY;
    if (kind != ANL_CAPTURE_MOVE) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              kind == ANL_CAPTURE_COPY
                  ? "cannot mutate copy capture"
                  : kind == ANL_CAPTURE_BORROW
                        ? "cannot mutate shared borrow capture"
                        : kind == ANL_CAPTURE_BORROW_MUT
                              ? "cannot mutate borrow-mut capture"
                              : "closure capture mode is not supported in "
                                "this version");
      return NULL;
    }
    anl_eval_value *value = frame_temp(ev, frame, items[3], items[3]);
    if (value == NULL) return NULL;
    if (env->type->captures != NULL &&
        !anl_sem_type_equal(value->type, env->type->captures[index].type)) {
      ev_fail(ev, items[3], ANL_DIAG_TYPE_MISMATCH,
              "capture.set value type mismatch");
      return NULL;
    }
    anl_eval_value *old = env->as.aggregate.items[index];
    if (old != NULL) {
      eval_drop_value_tree(ev, old);
    }
    env->as.aggregate.items[index] = value;
    return val_unit(ev);
  }
  if (atom_is(head, "closure.make")) {
    if (len != 3u || !is_atom(items[2])) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "closure.make requires environment and lift symbol");
      return NULL;
    }
    anl_eval_value *env = eval_operand(ev, frame, items[1]);
    if (env == NULL) return NULL;
    if (env->type == NULL || env->type->kind != ANL_SEM_CAPTURE_ENV) {
      ev_fail(ev, items[1], ANL_DIAG_TYPE_INVALID,
              "closure.make requires a capture environment");
      return NULL;
    }
    anl_sem_type *closure_type = NULL;
    if (!anl_check_closure_make_type(ev->chk, env->type, items[2],
                                     &closure_type) ||
        closure_type == NULL) {
      ev_fail(ev, items[2], ANL_DIAG_TYPE_INVALID,
              "cannot resolve closure lift function");
      return NULL;
    }
    if (!eval_build_fn_table(ev)) return NULL;
    size_t index = 0;
    if (!eval_fn_table_find(ev, items[2], &index)) {
      ev_fail(ev, items[2], ANL_DIAG_UNKNOWN_NAME,
              "unknown closure lift function");
      return NULL;
    }
    anl_eval_value *value = val_new(ev, closure_type);
    if (value == NULL) return NULL;
    value->as.closure.fn_index = index;
    value->as.closure.env = env;
    value->as.closure.consumed = false;
    return value;
  }
  if (atom_is(head, "call.closure")) {
    if (len < 2u) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "call.closure requires a closure value");
      return NULL;
    }
    anl_eval_value *fv = eval_operand(ev, frame, items[1]);
    if (fv == NULL) return NULL;
    if (fv->type == NULL || fv->type->kind != ANL_SEM_CLOSURE) {
      ev_fail(ev, items[1], ANL_DIAG_TYPE_INVALID,
              "call.closure requires a closure value");
      return NULL;
    }
    if (fv->as.closure.consumed || fv->as.closure.env == NULL) {
      ev_fail(ev, items[1], ANL_DIAG_E_INIT_READ,
              "use of consumed closure");
      return NULL;
    }
    const size_t arg_count = len - 2u;
    if (fv->type->fn_param_count != arg_count) {
      ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
              "call.fn argument count does not match closure signature");
      return NULL;
    }
    anl_eval_value **full = (anl_eval_value **)ev_alloc(
        ev, (arg_count + 1u) * sizeof(anl_eval_value *),
        _Alignof(anl_eval_value *));
    if (full == NULL) return NULL;
    full[0] = fv->as.closure.env;
    for (size_t i = 0; i < arg_count; ++i) {
      anl_eval_value *arg = frame_temp(ev, frame, items[i + 2u],
                                       items[i + 2u]);
      if (arg == NULL) return NULL;
      if (fv->type->fn_params != NULL &&
          !anl_sem_type_equal(arg->type, fv->type->fn_params[i])) {
        ev_fail(ev, form, ANL_DIAG_TYPE_MISMATCH,
                "call.fn argument type mismatch");
        return NULL;
      }
      full[i + 1u] = arg;
    }
    if (!eval_build_fn_table(ev)) return NULL;
    const size_t index = fv->as.closure.fn_index;
    if (index >= ev->fn_count) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "closure lift function index out of range");
      return NULL;
    }
    const anl_fn_entry *entry = ev->fn_table[index];
    if (entry == NULL || entry->name == NULL || !is_atom(entry->name)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "invalid closure lift function entry");
      return NULL;
    }
    anl_eval_value *result = NULL;
    if (!eval_function(ev, entry->name->as.atom.data,
                       entry->name->as.atom.len, full, arg_count + 1u,
                       &result)) {
      return NULL;
    }
    return result;
  }
  if (atom_is(head, "closure.drop")) {
    if (len != 2u) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "closure.drop takes one closure operand");
      return NULL;
    }
    anl_eval_value *value = eval_operand(ev, frame, items[1]);
    if (value == NULL) return NULL;
    if (value->type == NULL || value->type->kind != ANL_SEM_CLOSURE) {
      ev_fail(ev, items[1], ANL_DIAG_TYPE_INVALID,
              "closure.drop requires a closure value");
      return NULL;
    }
    if (value->as.closure.consumed) {
      ev_fail(ev, items[1], ANL_DIAG_E_INIT_READ,
              "use of consumed closure");
      return NULL;
    }
    eval_drop_value_tree(ev, value);
    return val_unit(ev);
  }
  if (atom_is(head, "copy") || atom_is(head, "move")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "copy/move takes one place");
      return NULL;
    }
    anl_eval_value **slot = NULL;
    if (!resolve_place(ev, frame, items[1], &slot)) {
      return NULL;
    }
    anl_eval_value *value = read_place(ev, slot, items[1]);
    if (value == NULL) {
      return NULL;
    }
    if (atom_is(head, "move") && *slot != NULL) {
      *slot = NULL;
      eval_sync_store_slot(ev, slot);
      if (ev->failed) {
        return NULL;
      }
    }
    return value;
  }
  if (atom_is(head, "store")) {
    if (len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid store");
      return NULL;
    }
    anl_eval_value **slot = NULL;
    if (!resolve_place(ev, frame, items[1], &slot)) {
      return NULL;
    }
    anl_eval_value *value = frame_temp(ev, frame, items[2], items[2]);
    if (value == NULL) {
      return NULL;
    }
    *slot = value;
    eval_sync_store_slot(ev, slot);
    if (ev->failed) {
      return NULL;
    }
    return val_unit(ev);
  }
  if ((atom_is(head, "own.drop") || atom_is(head, "shared.drop")) &&
      len == 2) {
    anl_eval_value *handle = frame_temp(ev, frame, items[1], items[1]);
    if (handle == NULL) {
      return NULL;
    }
    if (handle->owner_alloc != NULL &&
        handle->owner_alloc->state == EVAL_ALLOC_ALIVE) {
      handle->owner_alloc->state = EVAL_ALLOC_FREED;
    }
    return val_unit(ev);
  }
  if (atom_is(head, "region.close") && len == 2) {
    anl_eval_value *token = frame_temp(ev, frame, items[1], items[1]);
    if (token == NULL) {
      return NULL;
    }
    if (token->region_name != NULL) {
      for (eval_alloc *a = ev->allocs; a != NULL; a = a->next) {
        if (a->origin == EVAL_ORIGIN_REGION &&
            a->state == EVAL_ALLOC_ALIVE && a->region != NULL &&
            atoms_equal(a->region, token->region_name)) {
          a->state = EVAL_ALLOC_CLOSED;
        }
      }
    }
    return val_unit(ev);
  }
  if (atom_is(head, "dyn.make.concrete")) {
    return eval_dyn_make(ev, frame, form);
  }
  if (atom_is(head, "call.dyn.concrete")) {
    return eval_call_dyn_concrete(ev, frame, form);
  }
  if (atom_is(head, "method.make.concrete")) {
    return eval_method_make_concrete(ev, frame, form);
  }
  if (atom_is(head, "method.make.dyn")) {
    return eval_method_make_dyn(ev, frame, form);
  }
  if (atom_is(head, "drop") && len == 2) {
    if (!(is_atom(items[1]) && is_temp_atom(items[1]))) {
      anl_eval_value **slot = NULL;
      if (resolve_place(ev, frame, items[1], &slot)) {
        if (*slot == NULL) return val_unit(ev);
      } else if (ev->failed) {
        return NULL;
      }
    }
    anl_eval_value *dropped = eval_operand(ev, frame, items[1]);
    if (dropped == NULL) return NULL;
    eval_drop_value_tree(ev, dropped);
    return val_unit(ev);
  }
  if (atom_is(head, "drop") || atom_is(head, "loan.end") ||
      atom_is(head, "region.close") || atom_is(head, "shared.drop") ||
      atom_is(head, "own.drop")) {
    return val_unit(ev);
  }
  if (atom_is(head, "arith")) {
    return eval_arith(ev, frame, form);
  }
  if (atom_is(head, "shift")) {
    return eval_shift(ev, frame, form);
  }
  if (atom_is(head, "bit")) {
    return eval_bit(ev, frame, form);
  }
  if (atom_is(head, "unary")) {
    return eval_unary(ev, frame, form);
  }
  if (atom_is(head, "float")) {
    return eval_float(ev, frame, form);
  }
  if (atom_is(head, "cmp")) {
    return eval_cmp(ev, frame, form);
  }
  if (atom_is(head, "select")) {
    return eval_select(ev, frame, form);
  }
  if (atom_is(head, "cast")) {
    return eval_cast(ev, frame, form);
  }
  if (atom_is(head, "make.struct")) {
    return eval_make_struct(ev, frame, form);
  }
  if (atom_is(head, "make.enum")) {
    return eval_make_enum(ev, frame, form);
  }
  if (atom_is(head, "make.array")) {
    return eval_make_array(ev, frame, form);
  }
  if (atom_is(head, "tag")) {
    return eval_make_tag(ev, frame, form);
  }
  if (atom_is(head, "own.new") || atom_is(head, "shared.new")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "handle constructor takes one value");
      return NULL;
    }
    anl_eval_value *payload = frame_temp(ev, frame, items[1], items[1]);
    if (payload == NULL) {
      return NULL;
    }
    anl_eval_value **cell = (anl_eval_value **)ev_alloc(
        ev, sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
    if (cell == NULL) {
      return NULL;
    }
    *cell = payload;
    anl_sem_type *type = rt_type_wrapped(
        ev, atom_is(head, "own.new") ? ANL_SEM_OWN : ANL_SEM_SHARED,
        payload->type);
    anl_eval_value *out = val_new(ev, type);
    if (out != NULL) {
      out->as.place = cell;
      size_t sz = 0;
      size_t al = 1;
      if (!eval_type_size_align(ev, payload->type, &sz, &al)) {
        ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
                "handle payload layout unavailable");
        return NULL;
      }
      eval_alloc *alloc = eval_alloc_new(
          ev, sz, al, atom_is(head, "own.new") ? EVAL_ORIGIN_OWN
                                                : EVAL_ORIGIN_SHARED);
      if (alloc == NULL) {
        return NULL;
      }
      alloc->root_slot = cell;
      alloc->root_type = payload->type;
      out->owner_alloc = alloc;
      eval_sync_alloc_from_value(ev, alloc);
      if (ev->failed) {
        return NULL;
      }
    }
    return out;
  }
  if (atom_is(head, "shared.clone")) {
    if (len != 2) {
      return NULL;
    }
    anl_eval_value *handle = frame_temp(ev, frame, items[1], items[1]);
    if (handle == NULL) {
      return NULL;
    }
    anl_eval_value *out = val_new(ev, handle->type);
    if (out != NULL) {
      out->as.place = handle->as.place;
      out->owner_alloc = handle->owner_alloc;
    }
    return out;
  }
  if (atom_is(head, "own.take")) {
    if (len != 2) {
      return NULL;
    }
    anl_eval_value *handle = frame_temp(ev, frame, items[1], items[1]);
    if (handle == NULL || handle->as.place == NULL) {
      return NULL;
    }
    if (handle->owner_alloc != NULL &&
        handle->owner_alloc->state == EVAL_ALLOC_ALIVE) {
      handle->owner_alloc->state = EVAL_ALLOC_FREED;
    }
    return *handle->as.place;
  }
  if (atom_is(head, "borrow.shared") || atom_is(head, "borrow.mut")) {
    anl_eval_value **slot = NULL;
    if (!resolve_place(ev, frame, items[3], &slot)) {
      return NULL;
    }
    anl_eval_value *target = read_place(ev, slot, items[3]);
    if (target == NULL) {
      return NULL;
    }
    anl_sem_type *type = rt_type_region_ref(
        ev, atom_is(head, "borrow.mut") ? ANL_SEM_REF_MUT : ANL_SEM_REF,
        items[2], target->type);
    anl_eval_value *out = val_new(ev, type);
    if (out != NULL) {
      out->as.place = slot;
    }
    return out;
  }
  if (atom_is(head, "reborrow.shared") || atom_is(head, "reborrow.mut")) {
    anl_eval_value *source = frame_temp(ev, frame, items[3], items[3]);
    if (source == NULL) {
      return NULL;
    }
    anl_sem_type *type = rt_type_region_ref(
        ev, atom_is(head, "reborrow.mut") ? ANL_SEM_REF_MUT : ANL_SEM_REF,
        items[2], source->type->inner);
    anl_eval_value *out = val_new(ev, type);
    if (out != NULL) {
      out->as.place = source->as.place;
    }
    return out;
  }
  if (atom_is(head, "shared.borrow")) {
    anl_eval_value *handle = frame_temp(ev, frame, items[3], items[3]);
    if (handle == NULL) {
      return NULL;
    }
    anl_sem_type *type = rt_type_region_ref(ev, ANL_SEM_REF, items[2],
                                           handle->type->inner);
    anl_eval_value *out = val_new(ev, type);
    if (out != NULL) {
      out->as.place = handle->as.place;
    }
    return out;
  }
  if (atom_is(head, "region.open")) {
    anl_sem_type *type = rt_type_basic(ev, ANL_SEM_REGION_TOKEN, 0, false);
    anl_eval_value *token = val_new(ev, type);
    if (token != NULL && len >= 2 && is_atom(items[1])) {
      token->region_name = items[1];
    }
    return token;
  }
  if (atom_is(head, "region.alloc")) {
    anl_eval_value *payload = frame_temp(ev, frame, items[2], items[2]);
    if (payload == NULL) {
      return NULL;
    }
    anl_eval_value **cell = (anl_eval_value **)ev_alloc(
        ev, sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
    if (cell == NULL) {
      return NULL;
    }
    *cell = payload;
    anl_sem_type *type = rt_type_region_ref(ev, ANL_SEM_REF_MUT, items[1],
                                           payload->type);
    anl_eval_value *out = val_new(ev, type);
    if (out != NULL) {
      out->as.place = cell;
      size_t sz = 0;
      size_t al = 1;
      if (!eval_type_size_align(ev, payload->type, &sz, &al)) {
        ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
                "region allocation layout unavailable");
        return NULL;
      }
      eval_alloc *alloc = eval_alloc_new(ev, sz, al, EVAL_ORIGIN_REGION);
      if (alloc == NULL) {
        return NULL;
      }
      alloc->root_slot = cell;
      alloc->root_type = payload->type;
      alloc->region = is_atom(items[1]) ? items[1] : NULL;
      out->owner_alloc = alloc;
      eval_sync_alloc_from_value(ev, alloc);
      if (ev->failed) {
        return NULL;
      }
    }
    return out;
  }
  if (atom_is(head, "slice.from.shared") || atom_is(head, "slice.from.mut")) {
    if (len != 6 || !is_atom(items[4]) || !is_atom(items[5])) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid slice.from form");
      return NULL;
    }
    anl_eval_value **slot = NULL;
    if (!resolve_place(ev, frame, items[3], &slot)) {
      return NULL;
    }
    anl_eval_value *array = read_place(ev, slot, items[3]);
    if (array == NULL) {
      return NULL;
    }
    if (array->type->kind != ANL_SEM_ARRAY) {
      ev_fail(ev, form, ANL_DIAG_UNSUPPORTED,
              "slice.from requires a fixed array");
      return NULL;
    }
    uint64_t start = 0;
    uint64_t count = 0;
    if (!eval_slice_bound_value(ev, frame, items[4], &start) ||
        !eval_slice_bound_value(ev, frame, items[5], &count)) {
      return NULL;
    }
    const uint64_t capacity = (uint64_t)array->as.aggregate.count;
    if (start > capacity || count > capacity - start) {
      return eval_proven_trap(ev, ANL_TRAP_SLICE_BOUNDS_MESSAGE);
    }
    anl_sem_type *type = rt_type_region_ref(
        ev, atom_is(head, "slice.from.mut") ? ANL_SEM_SLICE_MUT : ANL_SEM_SLICE,
        items[1], array->type->element);
    anl_eval_value *slice = val_new(ev, type);
    if (slice != NULL) {
      /* A zero-length slice at start == capacity must never form an
       * out-of-range element pointer; keep the base pointer so later checked
       * indexing sees length 0 and falls back deterministically. */
      slice->as.slice.place =
          count == 0u || array->as.aggregate.items == NULL
              ? array->as.aggregate.items
              : &array->as.aggregate.items[(size_t)start];
      slice->as.slice.length = (size_t)count;
    }
    return slice;
  }
  if (atom_is(head, "slice.len")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid slice.len");
      return NULL;
    }
    anl_eval_value *slice = frame_temp(ev, frame, items[1], items[1]);
    if (slice == NULL ||
        (slice->type->kind != ANL_SEM_SLICE &&
         slice->type->kind != ANL_SEM_SLICE_MUT)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "slice.len requires a slice");
      return NULL;
    }
    anl_sem_type *u64 = rt_type_basic(ev, ANL_SEM_INT, 64, false);
    return val_int(ev, u64, (uint64_t)slice->as.slice.length);
  }
  if (atom_is(head, "index.checked.shared") ||
      atom_is(head, "index.checked.mut") ||
      atom_is(head, "index.proven.shared") ||
      atom_is(head, "index.proven.mut")) {
    return eval_index(ev, frame, form);
  }
  if (atom_is(head, "bytes.borrow_elem.shared") ||
      atom_is(head, "bytes.borrow_elem.mut")) {
    return eval_bytes_borrow_elem(ev, frame, form);
  }
  if (atom_is(head, "result.is-ok") || atom_is(head, "result.take-ok") ||
      atom_is(head, "result.take-err") ||
      atom_is(head, "result.make-ok") || atom_is(head, "result.make-err")) {
    return eval_result_op(ev, frame, form);
  }
  if (atom_is(head, "call")) {
    if (len < 2 || !is_atom(items[1])) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid call");
      return NULL;
    }
    anl_eval_value **args = NULL;
    const size_t arg_count = len - 2u;
    if (arg_count > 0) {
      args = (anl_eval_value **)ev_alloc(ev, arg_count * sizeof(anl_eval_value *),
                                        _Alignof(anl_eval_value *));
      if (args == NULL) {
        return NULL;
      }
      for (size_t i = 0; i < arg_count; ++i) {
        anl_eval_value *v = frame_temp(ev, frame, items[i + 2], items[i + 2]);
        if (v == NULL) {
          return NULL;
        }
        args[i] = v;
      }
    }
    anl_eval_value *result = NULL;
    if (!eval_function(ev, items[1]->as.atom.data, items[1]->as.atom.len, args,
                       arg_count, &result)) {
      return NULL;
    }
    return result;
  }
  if (atom_is(head, "string")) {
    if (form->as.list.len != 2 || items[1]->kind != ANL_SEXPR_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid string literal");
      return NULL;
    }
    return val_string(ev, items[1]->as.string.data, items[1]->as.string.len);
  }
  if (atom_is(head, "str.len")) {
    if (form->as.list.len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.len");
      return NULL;
    }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    if (sv == NULL || sv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.len requires string");
      return NULL;
    }
    anl_sem_type *u64 = rt_type_basic(ev, ANL_SEM_INT, 64, false);
    return val_int(ev, u64, (uint64_t)sv->as.string_value.len);
  }
  if (atom_is(head, "str.eq")) {
    if (form->as.list.len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.eq");
      return NULL;
    }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL || a->type->kind != ANL_SEM_STRING ||
        b->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.eq requires strings");
      return NULL;
    }
    bool eq = a->as.string_value.len == b->as.string_value.len &&
              (a->as.string_value.len == 0 ||
               memcmp(a->as.string_value.data, b->as.string_value.data,
                      a->as.string_value.len) == 0);
    return val_bool(ev, eq);
  }
  if (atom_is(head, "str.concat")) {
    if (form->as.list.len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.concat");
      return NULL;
    }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL || a->type->kind != ANL_SEM_STRING ||
        b->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.concat requires strings");
      return NULL;
    }
    if (a->as.string_value.len > (size_t)-1 - b->as.string_value.len) {
      ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "string concat length overflow");
      return NULL;
    }
    size_t total = a->as.string_value.len + b->as.string_value.len;
    char *buf = (char *)ev_alloc(ev, total > 0 ? total : 1u, 1);
    if (buf == NULL) return NULL;
    if (a->as.string_value.len > 0)
      memcpy(buf, a->as.string_value.data, a->as.string_value.len);
    if (b->as.string_value.len > 0)
      memcpy(buf + a->as.string_value.len, b->as.string_value.data, b->as.string_value.len);
    return val_string(ev, buf, total);
  }
  if (atom_is(head, "str.slice")) {
    if (form->as.list.len != 4) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.slice");
      return NULL;
    }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *stv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *lnv = frame_temp(ev, frame, items[3], items[3]);
    if (sv == NULL || stv == NULL || lnv == NULL ||
        sv->type->kind != ANL_SEM_STRING || stv->type->kind != ANL_SEM_INT ||
        lnv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.slice requires string and u64 bounds");
      return NULL;
    }
    size_t slen = sv->as.string_value.len;
    size_t start = (size_t)stv->as.integer;
    size_t take = (size_t)lnv->as.integer;
    if (start > slen) start = slen;
    if (take > slen - start) take = slen - start;
    return val_string(ev, sv->as.string_value.data + start, take);
  }
  if (atom_is(head, "str.pin")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.pin"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    if (sv == NULL || sv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.pin requires string"); return NULL;
    }
    eval_pin_ref *pr = (eval_pin_ref *)malloc(sizeof(eval_pin_ref));
    if (pr == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    /* Keep an owned copy of the bytes: the input string may be a zero-copy
       view into bytes storage that is later modified or freed while the pin
       handle is still live (for example the anhttp3 event queue pins slices
       of stream staging buffers). */
    char *owned = (char *)malloc(sv->as.string_value.len > 0
                                     ? sv->as.string_value.len
                                     : 1u);
    if (owned == NULL) {
      free(pr);
      ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory");
      return NULL;
    }
    if (sv->as.string_value.len > 0)
      memcpy(owned, sv->as.string_value.data, sv->as.string_value.len);
    pr->data = owned;
    pr->len = sv->as.string_value.len;
    return val_i64(ev, (intptr_t)pr);
  }
  if (atom_is(head, "str.unpin")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.unpin"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.unpin requires handle"); return NULL;
    }
    const int64_t pin_id = raw_signed(hv->as.integer, 64);
    eval_pin_ref *pr = pin_id > 0 ? (eval_pin_ref *)(intptr_t)pin_id : NULL;
    if (pr != NULL) {
      free((void *)pr->data);
      free(pr);
    }
    return val_unit(ev);
  }
  if (atom_is(head, "str.pinned")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.pinned"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.pinned requires handle"); return NULL;
    }
    const int64_t pin_id = raw_signed(hv->as.integer, 64);
    eval_pin_ref *pr = pin_id > 0 ? (eval_pin_ref *)(intptr_t)pin_id : NULL;
    if (pr == NULL) return val_string(ev, "", 0);
    /* Return an arena-owned copy so callers may keep the string value after
       str.unpin releases the pin handle (strings live for the whole program
       in the interpreter model). */
    char *copy = (char *)ev_alloc(ev, pr->len > 0 ? pr->len : 1u, 1);
    if (copy == NULL) {
      ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory");
      return NULL;
    }
    if (pr->len > 0) memcpy(copy, pr->data, pr->len);
    return val_string(ev, copy, pr->len);
  }
  if (atom_is(head, "str.find")) {
    if (form->as.list.len != 4) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.find");
      return NULL;
    }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *stv = frame_temp(ev, frame, items[3], items[3]);
    if (sv == NULL || nv == NULL || stv == NULL ||
        sv->type->kind != ANL_SEM_STRING || nv->type->kind != ANL_SEM_STRING ||
        stv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.find requires strings and u64");
      return NULL;
    }
    size_t sl = sv->as.string_value.len, nl = nv->as.string_value.len;
    size_t start = (size_t)stv->as.integer;
    uint64_t found = UINT64_MAX;
    if (start <= sl) {
      if (nl == 0) found = (uint64_t)start;
      else {
        for (size_t i = start; i + nl <= sl; ++i) {
          if (memcmp(sv->as.string_value.data + i, nv->as.string_value.data, nl) == 0) {
            found = (uint64_t)i; break;
          }
        }
      }
    }
    anl_sem_type *u64 = rt_type_basic(ev, ANL_SEM_INT, 64, false);
    return val_int(ev, u64, found);
  }
  if (atom_is(head, "slice.sum_u32") || atom_is(head, "slice.count_u32") ||
      atom_is(head, "slice.max_u32") || atom_is(head, "slice.min_u32") ||
      atom_is(head, "slice.fill_u32") || atom_is(head, "slice.copy_u32") ||
      atom_is(head, "slice.set_u32")) {
    const bool is_fill = atom_is(head, "slice.fill_u32");
    const bool is_copy = atom_is(head, "slice.copy_u32");
    const bool is_set = atom_is(head, "slice.set_u32");
    const bool is_sum = atom_is(head, "slice.sum_u32");
    const bool is_count = atom_is(head, "slice.count_u32");
    const bool is_max = atom_is(head, "slice.max_u32");
    const bool is_min = atom_is(head, "slice.min_u32");
    size_t need = is_sum ? 2u : ((is_fill || is_copy || is_set) ? 4u : 3u);
    if (len != need) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid slice op"); return NULL; }
    anl_eval_value *sl = frame_temp(ev, frame, items[1], items[1]);
    if (sl == NULL || (sl->type->kind != ANL_SEM_SLICE &&
                       sl->type->kind != ANL_SEM_SLICE_MUT)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "slice op requires slice"); return NULL;
    }
    anl_eval_value **items_arr = sl->as.slice.place;
    size_t count = sl->as.slice.length;
    anl_sem_type *u64t = rt_type_basic(ev, ANL_SEM_INT, 64, false);
    anl_sem_type *u32t = rt_type_basic(ev, ANL_SEM_INT, 32, false);
    if (is_sum) {
      uint64_t total = 0;
      for (size_t i = 0; i < count; ++i)
        total += (uint32_t)(items_arr[i] ? items_arr[i]->as.integer : 0);
      return val_int(ev, u64t, total);
    }
    if (is_count) {
      anl_eval_value *vv = frame_temp(ev, frame, items[2], items[2]);
      if (vv == NULL) return NULL;
      uint32_t val = (uint32_t)vv->as.integer;
      uint64_t found = 0;
      for (size_t i = 0; i < count; ++i)
        if ((uint32_t)(items_arr[i] ? items_arr[i]->as.integer : 0) == val) found++;
      return val_int(ev, u64t, found);
    }
    if (is_max || is_min) {
      anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
      if (fv == NULL) return NULL;
      if (count == 0) return val_int(ev, u32t, (uint32_t)fv->as.integer);
      uint32_t best = (uint32_t)(items_arr[0] ? items_arr[0]->as.integer : 0);
      for (size_t i = 1; i < count; ++i) {
        uint32_t x = (uint32_t)(items_arr[i] ? items_arr[i]->as.integer : 0);
        if ((is_max && x > best) || (is_min && x < best)) best = x;
      }
      return val_int(ev, u32t, best);
    }
    if (is_fill) {
      anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
      anl_eval_value *vv = frame_temp(ev, frame, items[3], items[3]);
      if (nv == NULL || vv == NULL) return NULL;
      size_t n = (size_t)nv->as.integer;
      if (n > count) n = count;
      uint32_t val = (uint32_t)vv->as.integer;
      for (size_t i = 0; i < n; ++i) items_arr[i] = val_int(ev, u32t, val);
      return val_unit(ev);
    }
    if (is_set) {
      anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
      anl_eval_value *vv = frame_temp(ev, frame, items[3], items[3]);
      if (iv == NULL || vv == NULL) return NULL;
      size_t idx = (size_t)iv->as.integer;
      if (idx < count) {
        items_arr[idx] = val_int(ev, u32t, (uint32_t)vv->as.integer);
        return val_bool(ev, true);
      }
      return val_bool(ev, false);
    }
    /* copy_u32 */
    anl_eval_value *src = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *nv = frame_temp(ev, frame, items[3], items[3]);
    if (src == NULL || nv == NULL ||
        (src->type->kind != ANL_SEM_SLICE && src->type->kind != ANL_SEM_SLICE_MUT)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "slice.copy_u32 requires slices"); return NULL;
    }
    size_t n = (size_t)nv->as.integer;
    if (n > count) n = count;
    if (n > src->as.slice.length) n = src->as.slice.length;
    for (size_t i = 0; i < n; ++i) {
      anl_eval_value *sv = src->as.slice.place[i];
      uint32_t val = sv ? (uint32_t)sv->as.integer : 0;
      items_arr[i] = val_int(ev, u32t, val);
    }
    return val_unit(ev);
  }
  if (atom_is(head, "slice.swap_u32") || atom_is(head, "slice.reverse_u32") ||
      atom_is(head, "slice.sort_u32")) {
    const bool is_swap = atom_is(head, "slice.swap_u32");
    const bool is_reverse = atom_is(head, "slice.reverse_u32");
    size_t need = is_swap ? 4u : 2u;
    if (len != need) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid slice op"); return NULL; }
    anl_eval_value *sl = frame_temp(ev, frame, items[1], items[1]);
    if (sl == NULL || sl->type->kind != ANL_SEM_SLICE_MUT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "slice mutation requires slice-mut"); return NULL;
    }
    anl_eval_value **arr = sl->as.slice.place;
    size_t count = sl->as.slice.length;
    anl_sem_type *u32t = rt_type_basic(ev, ANL_SEM_INT, 32, false);
    if (is_swap) {
      anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
      anl_eval_value *jv = frame_temp(ev, frame, items[3], items[3]);
      if (iv == NULL || jv == NULL) return NULL;
      size_t i = (size_t)iv->as.integer, j = (size_t)jv->as.integer;
      if (i >= count || j >= count) return val_bool(ev, false);
      anl_eval_value *tmp = arr[i]; arr[i] = arr[j]; arr[j] = tmp;
      return val_bool(ev, true);
    }
    if (is_reverse) {
      for (size_t i = 0; i < count / 2u; ++i) {
        anl_eval_value *tmp = arr[i]; arr[i] = arr[count - 1u - i]; arr[count - 1u - i] = tmp;
      }
      return val_unit(ev);
    }
    /* insertion sort */
    for (size_t i = 1; i < count; ++i) {
      anl_eval_value *key = arr[i];
      uint32_t kv = key ? (uint32_t)key->as.integer : 0;
      size_t j = i;
      while (j > 0) {
        uint32_t prev = arr[j - 1] ? (uint32_t)arr[j - 1]->as.integer : 0;
        if (prev <= kv) break;
        arr[j] = arr[j - 1];
        j -= 1;
      }
      arr[j] = key ? key : val_int(ev, u32t, kv);
    }
    return val_unit(ev);
  }
  if (atom_is(head, "str.trim_start") || atom_is(head, "str.trim_end") ||
      atom_is(head, "str.to_upper") || atom_is(head, "str.to_lower")) {
    if (form->as.list.len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid string transform"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    if (sv == NULL || sv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "string transform requires string"); return NULL;
    }
    const char *data = sv->as.string_value.data;
    size_t slen = sv->as.string_value.len;
    if (atom_is(head, "str.trim_start")) {
      size_t b = 0;
      while (b < slen && (unsigned char)data[b] <= 0x20u) b++;
      return val_string(ev, data + b, slen - b);
    }
    if (atom_is(head, "str.trim_end")) {
      size_t e = slen;
      while (e > 0 && (unsigned char)data[e - 1u] <= 0x20u) e--;
      return val_string(ev, data, e);
    }
    bool upper = atom_is(head, "str.to_upper");
    char *buf = (char *)ev_alloc(ev, slen > 0 ? slen : 1u, 1);
    if (buf == NULL) return NULL;
    for (size_t i = 0; i < slen; ++i) {
      unsigned char c = (unsigned char)data[i];
      if (upper && c >= 'a' && c <= 'z') c = (unsigned char)(c - 32u);
      else if (!upper && c >= 'A' && c <= 'Z') c = (unsigned char)(c + 32u);
      buf[i] = (char)c;
    }
    return val_string(ev, buf, slen);
  }
  if (atom_is(head, "str.compare")) {
    if (form->as.list.len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.compare"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL || a->type->kind != ANL_SEM_STRING || b->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.compare requires strings"); return NULL;
    }
    size_t al = a->as.string_value.len, bl = b->as.string_value.len;
    size_t m = al < bl ? al : bl;
    int res = 0;
    for (size_t i = 0; i < m; ++i) {
      unsigned char ca = (unsigned char)a->as.string_value.data[i];
      unsigned char cb = (unsigned char)b->as.string_value.data[i];
      if (ca < cb) { res = -1; break; }
      if (ca > cb) { res = 1; break; }
    }
    if (res == 0) res = al == bl ? 0 : (al < bl ? -1 : 1);
    anl_sem_type *i32 = rt_type_basic(ev, ANL_SEM_INT, 32, true);
    return val_int(ev, i32, (uint64_t)(int64_t)res);
  }
  if (atom_is(head, "str.rfind")) {
    if (form->as.list.len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.rfind"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *stv = frame_temp(ev, frame, items[3], items[3]);
    if (sv == NULL || nv == NULL || stv == NULL || sv->type->kind != ANL_SEM_STRING ||
        nv->type->kind != ANL_SEM_STRING || stv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.rfind requires strings and u64"); return NULL;
    }
    size_t sl = sv->as.string_value.len, nl = nv->as.string_value.len;
    uint64_t start = stv->as.integer;
    uint64_t found = UINT64_MAX;
    if (nl == 0) {
      found = start <= sl ? start : sl;
    } else if (nl <= sl) {
      size_t maxs = sl - nl;
      size_t s0 = start <= maxs ? (size_t)start : maxs;
      for (;;) {
        if (memcmp(sv->as.string_value.data + s0, nv->as.string_value.data, nl) == 0) {
          found = (uint64_t)s0; break;
        }
        if (s0 == 0) break;
        s0 -= 1;
      }
    }
    anl_sem_type *u64 = rt_type_basic(ev, ANL_SEM_INT, 64, false);
    return val_int(ev, u64, found);
  }
  if (atom_is(head, "str.byte_at")) {
    if (form->as.list.len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.byte_at"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    if (sv == NULL || iv == NULL || sv->type->kind != ANL_SEM_STRING || iv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.byte_at requires string and u64"); return NULL;
    }
    size_t idx = (size_t)iv->as.integer;
    uint8_t b = idx < sv->as.string_value.len ? (uint8_t)sv->as.string_value.data[idx] : 0u;
    anl_sem_type *u8 = rt_type_basic(ev, ANL_SEM_INT, 8, false);
    return val_int(ev, u8, (uint64_t)b);
  }
  if (atom_is(head, "str.parse_digits8")) {
    if (form->as.list.len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.parse_digits8"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    if (sv == NULL || pv == NULL || sv->type->kind != ANL_SEM_STRING || pv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.parse_digits8 requires string and u64"); return NULL;
    }
    uint64_t pos = pv->as.integer;
    size_t n = sv->as.string_value.len;
    uint64_t val = 0, cnt = 0;
    while (cnt < 8u && pos < n) {
      unsigned char b = (unsigned char)sv->as.string_value.data[pos];
      if (b < '0' || b > '9') break;
      val = val * 10u + (uint64_t)(b - '0');
      pos++; cnt++;
    }
    return val_u64(ev, (val << 4) | cnt);
  }
  if (atom_is(head, "str.count_digits8_unchecked")) {
    if (form->as.list.len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "invalid str.count_digits8_unchecked");
      return NULL;
    }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    if (sv == NULL || ov == NULL || sv->type->kind != ANL_SEM_STRING ||
        ov->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "str.count_digits8_unchecked requires string and u64");
      return NULL;
    }
    const uint64_t off = ov->as.integer;
    const uint64_t slen = (uint64_t)sv->as.string_value.len;
    uint64_t cnt = 0u;
    for (uint64_t i = 0; i < 8u; ++i) {
      if (off > slen || i >= slen - off) break;
      const unsigned char b =
          (unsigned char)sv->as.string_value.data[(size_t)(off + i)];
      if (b < '0' || b > '9') break;
      cnt += 1u;
    }
    return val_u64(ev, cnt);
  }
  if (atom_is(head, "str.parse_digits8_unchecked")) {
    if (form->as.list.len != 4) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "invalid str.parse_digits8_unchecked");
      return NULL;
    }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *cv = frame_temp(ev, frame, items[3], items[3]);
    if (sv == NULL || ov == NULL || cv == NULL ||
        sv->type->kind != ANL_SEM_STRING || ov->type->kind != ANL_SEM_INT ||
        cv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "str.parse_digits8_unchecked requires string, u64 and u64");
      return NULL;
    }
    const uint64_t off = ov->as.integer;
    const uint64_t count = cv->as.integer;
    const uint64_t slen = (uint64_t)sv->as.string_value.len;
    uint64_t val = 0u;
    for (uint64_t i = 0; i < count && i < 8u; ++i) {
      if (off > slen || i >= slen - off) break;
      const unsigned char b =
          (unsigned char)sv->as.string_value.data[(size_t)(off + i)];
      if (b < '0' || b > '9') break;
      val = val * 10u + (uint64_t)(b - '0');
    }
    return val_u64(ev, val);
  }
  if (atom_is(head, "str.find_special_slow")) {
    if (form->as.list.len != 7) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.find_special_slow"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
    if (sv == NULL || fv == NULL || sv->type->kind != ANL_SEM_STRING || fv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.find_special_slow requires string and u64"); return NULL;
    }
    uint32_t cls[4];
    for (size_t k = 0; k < 4; ++k) {
      anl_eval_value *v = frame_temp(ev, frame, items[3 + k], items[3 + k]);
      if (v == NULL || v->type->kind != ANL_SEM_INT) {
        ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.find_special_slow requires u32 class bytes"); return NULL;
      }
      cls[k] = (uint32_t)(v->as.integer & 0xffu);
    }
    uint64_t from = fv->as.integer;
    size_t n = sv->as.string_value.len;
    uint64_t r = 18446744073709551615ull;
    if (from < (uint64_t)n) {
      for (size_t i = (size_t)from; i < n; ++i) {
        uint32_t b = (unsigned char)sv->as.string_value.data[i];
        if (b == cls[0] || b == cls[1] || b < cls[2] || b > cls[3]) { r = (uint64_t)i; break; }
      }
    }
    return val_u64(ev, r);
  }
  if (atom_is(head, "str.scan_quoted")) {
    if (form->as.list.len != 7) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.scan_quoted"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
    if (sv == NULL || fv == NULL || sv->type->kind != ANL_SEM_STRING || fv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.scan_quoted requires string and u64"); return NULL;
    }
    uint32_t cls[4];
    for (size_t k = 0; k < 4; ++k) {
      anl_eval_value *v = frame_temp(ev, frame, items[3 + k], items[3 + k]);
      if (v == NULL || v->type->kind != ANL_SEM_INT) {
        ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.scan_quoted requires u32 class bytes"); return NULL;
      }
      cls[k] = (uint32_t)(v->as.integer & 0xffu);
    }
    uint64_t from = fv->as.integer;
    size_t n = sv->as.string_value.len;
    int64_t r = 0;
    if (from < (uint64_t)n) {
      for (size_t i = (size_t)from; i < n; ++i) {
        uint32_t b = (unsigned char)sv->as.string_value.data[i];
        if (b == cls[0]) { r = (int64_t)(i + 1u); break; }
        if (b == cls[1] || b < cls[2] || b > cls[3]) { r = -(int64_t)(i + 1u); break; }
      }
    }
    return val_i64(ev, r);
  }
  if (atom_is(head, "str.find_special")) {
    if (form->as.list.len != 7) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.find_special"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
    if (sv == NULL || fv == NULL || sv->type->kind != ANL_SEM_STRING || fv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.find_special requires string and u64"); return NULL;
    }
    uint32_t cls[4];
    for (size_t k = 0; k < 4; ++k) {
      anl_eval_value *v = frame_temp(ev, frame, items[3 + k], items[3 + k]);
      if (v == NULL || v->type->kind != ANL_SEM_INT) {
        ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.find_special requires u32 class bytes"); return NULL;
      }
      cls[k] = (uint32_t)(v->as.integer & 0xffu);
    }
    uint64_t from = fv->as.integer;
    size_t n = sv->as.string_value.len;
    uint64_t r = 18446744073709551615ull;
    if (from < (uint64_t)n) {
      for (size_t i = (size_t)from; i < n; ++i) {
        uint32_t b = (unsigned char)sv->as.string_value.data[i];
        if (b == cls[0] || b == cls[1] || b < cls[2] || b > cls[3]) { r = (uint64_t)i; break; }
      }
    }
    return val_u64(ev, r);
  }
  if (atom_is(head, "str.load_u32_le") || atom_is(head, "str.load_u64_le")) {
    const bool is64 = atom_is(head, "str.load_u64_le");
    if (form->as.list.len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.load"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    if (sv == NULL || iv == NULL || sv->type->kind != ANL_SEM_STRING || iv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.load requires string and u64"); return NULL;
    }
    uint64_t pos = iv->as.integer;
    size_t n = is64 ? 8u : 4u;
    if (pos > sv->as.string_value.len || sv->as.string_value.len - pos < n) {
      return is64 ? val_u64(ev, 0u) : val_u32(ev, 0u);
    }
    const unsigned char *d = (const unsigned char *)sv->as.string_value.data + pos;
    uint64_t v = 0;
    for (size_t k = 0; k < n; ++k) v |= ((uint64_t)d[k]) << (8u * k);
    return is64 ? val_u64(ev, v) : val_u32(ev, (uint32_t)v);
  }
  if (atom_is(head, "str.load_u32_le_unchecked") ||
      atom_is(head, "str.load_u64_le_unchecked") ||
      atom_is(head, "str.load_u16_le_unchecked") ||
      atom_is(head, "str.byte_at_unchecked")) {
    const bool is64 = atom_is(head, "str.load_u64_le_unchecked");
    const bool is16 = atom_is(head, "str.load_u16_le_unchecked");
    const bool isbyte = atom_is(head, "str.byte_at_unchecked");
    if (form->as.list.len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.load unchecked");
      return NULL;
    }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    if (sv == NULL || iv == NULL || sv->type->kind != ANL_SEM_STRING ||
        iv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.load unchecked requires string and u64");
      return NULL;
    }
    const uint64_t pos = iv->as.integer;
    const uint64_t slen = (uint64_t)sv->as.string_value.len;
    const size_t width = is64 ? 8u : (is16 ? 2u : (isbyte ? 1u : 4u));
    if (pos > slen || slen - pos < (uint64_t)width)
      return is64 ? val_u64(ev, 0u) : val_u32(ev, 0u);
    const unsigned char *d = (const unsigned char *)sv->as.string_value.data + (size_t)pos;
    uint64_t v = 0;
    for (size_t k = 0; k < width; ++k) v |= ((uint64_t)d[k]) << (8u * k);
    return is64 ? val_u64(ev, v) : val_u32(ev, (uint32_t)v);
  }
  if (atom_is(head, "str.slice_unchecked")) {
    if (form->as.list.len != 4) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.slice_unchecked");
      return NULL;
    }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *bv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *evv = frame_temp(ev, frame, items[3], items[3]);
    if (sv == NULL || bv == NULL || evv == NULL ||
        sv->type->kind != ANL_SEM_STRING || bv->type->kind != ANL_SEM_INT ||
        evv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.slice_unchecked requires string and u64 bounds");
      return NULL;
    }
    const uint64_t slen = (uint64_t)sv->as.string_value.len;
    uint64_t start = bv->as.integer > slen ? slen : bv->as.integer;
    uint64_t end = evv->as.integer > slen ? slen : evv->as.integer;
    if (end < start) end = start;
    return val_string(ev, sv->as.string_value.data + (size_t)start,
                      (size_t)(end - start));
  }
  if (atom_is(head, "simd.splat_u8") || atom_is(head, "simd.splat_u8_32")) {
    const bool wide = atom_is(head, "simd.splat_u8_32");
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid simd.splat_u8"); return NULL; }
    anl_eval_value *xv = frame_temp(ev, frame, items[1], items[1]);
    if (xv == NULL || xv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "simd.splat_u8 requires u32"); return NULL;
    }
    uint8_t bytes[32];
    const size_t width = wide ? 32u : 16u;
    const uint8_t b = (uint8_t)(xv->as.integer & 0xFFu);
    for (size_t i = 0; i < width; ++i) bytes[i] = b;
    return val_vector(ev, bytes, wide ? 256u : 128u);
  }
  if (atom_is(head, "simd.load_str16") || atom_is(head, "simd.load_str32") ||
      atom_is(head, "simd.load_str16_unchecked") || atom_is(head, "simd.load_str32_unchecked")) {
    const bool wide = atom_is(head, "simd.load_str32") ||
                      atom_is(head, "simd.load_str32_unchecked");
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid simd.load_str"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    if (sv == NULL || ov == NULL || sv->type->kind != ANL_SEM_STRING ||
        ov->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "simd.load_str requires string and u64");
      return NULL;
    }
    const uint64_t off = ov->as.integer;
    const uint64_t slen = (uint64_t)sv->as.string_value.len;
    const size_t width = wide ? 32u : 16u;
    uint8_t bytes[32];
    for (size_t i = 0; i < width; ++i) {
      const uint64_t ii = (uint64_t)i;
      if (off < slen && ii < slen - off) {
        bytes[i] = (uint8_t)sv->as.string_value.data[(size_t)(off + ii)];
      } else {
        bytes[i] = 0u;
      }
    }
    return val_vector(ev, bytes, wide ? 256u : 128u);
  }
  if (atom_is(head, "simd.eq") || atom_is(head, "simd.lt") ||
      atom_is(head, "simd.gt") || atom_is(head, "simd.and") ||
      atom_is(head, "simd.or") || atom_is(head, "simd.xor") ||
      atom_is(head, "simd.shuffle_u8")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid simd binary op"); return NULL; }
    anl_eval_value *av = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *bv = frame_temp(ev, frame, items[2], items[2]);
    const size_t aw = vector_byte_width(av);
    const size_t bw = vector_byte_width(bv);
    if (aw == 0u || aw != bw) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "simd binary op requires matching u8x16 or u8x32 operands");
      return NULL;
    }
    const bool is_eq = atom_is(head, "simd.eq");
    const bool is_lt = atom_is(head, "simd.lt");
    const bool is_gt = atom_is(head, "simd.gt");
    const bool is_and = atom_is(head, "simd.and");
    const bool is_or = atom_is(head, "simd.or");
    const bool is_shuffle = atom_is(head, "simd.shuffle_u8");
    uint8_t out[32];
    for (size_t i = 0; i < aw; ++i) {
      const uint8_t x = av->as.vector_value[i];
      const uint8_t y = bv->as.vector_value[i];
      uint8_t r = 0u;
      if (is_eq) r = (x == y) ? 0xFFu : 0u;
      else if (is_lt) r = (x < y) ? 0xFFu : 0u;
      else if (is_gt) r = (x > y) ? 0xFFu : 0u;
      else if (is_and) r = (uint8_t)(x & y);
      else if (is_or) r = (uint8_t)(x | y);
      else if (is_shuffle) {
        if ((y & 0x80u) != 0u) {
          r = 0u;
        } else {
          const size_t lane = (aw == 32u) ? (i & ~(size_t)15u) : 0u;
          r = av->as.vector_value[lane + (size_t)(y & 0x0fu)];
        }
      } else r = (uint8_t)(x ^ y);
      out[i] = r;
    }
    return val_vector(ev, out, (unsigned)(aw * 8u));
  }
  if (atom_is(head, "simd.shr_u8") || atom_is(head, "simd.shl_u8")) {
    const bool is_shl = atom_is(head, "simd.shl_u8");
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid simd byte shift"); return NULL; }
    anl_eval_value *vv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
    const size_t width = vector_byte_width(vv);
    if (width == 0u || nv == NULL || nv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "simd byte shift requires u8x16/u8x32 and u32");
      return NULL;
    }
    const uint64_t n = nv->as.integer;
    uint8_t out[32];
    for (size_t i = 0; i < width; ++i) {
      if (n >= 8u) out[i] = 0u;
      else if (is_shl) out[i] = (uint8_t)((uint32_t)vv->as.vector_value[i] << n);
      else out[i] = (uint8_t)(vv->as.vector_value[i] >> n);
    }
    return val_vector(ev, out, (unsigned)(width * 8u));
  }
  if (atom_is(head, "simd.sub_u8") || atom_is(head, "simd.add_u8")) {
    const bool is_add = atom_is(head, "simd.add_u8");
    if (len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "invalid simd byte add/sub");
      return NULL;
    }
    anl_eval_value *vv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *kv = frame_temp(ev, frame, items[2], items[2]);
    const size_t width = vector_byte_width(vv);
    if (width == 0u || kv == NULL || kv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "simd byte add/sub requires u8x16/u8x32 and u32");
      return NULL;
    }
    const uint8_t k = (uint8_t)(kv->as.integer & 0xFFu);
    uint8_t out[32];
    for (size_t i = 0; i < width; ++i) {
      out[i] = is_add
                   ? (uint8_t)(vv->as.vector_value[i] + k)
                   : (uint8_t)(vv->as.vector_value[i] - k);
    }
    return val_vector(ev, out, (unsigned)(width * 8u));
  }
  if (atom_is(head, "simd.not")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid simd.not"); return NULL; }
    anl_eval_value *vv = frame_temp(ev, frame, items[1], items[1]);
    const size_t width = vector_byte_width(vv);
    if (width == 0u) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "simd.not requires u8x16 or u8x32"); return NULL;
    }
    uint8_t out[32];
    for (size_t i = 0; i < width; ++i) out[i] = (uint8_t)(~vv->as.vector_value[i]);
    return val_vector(ev, out, (unsigned)(width * 8u));
  }
  if (atom_is(head, "simd.movemask")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid simd.movemask"); return NULL; }
    anl_eval_value *vv = frame_temp(ev, frame, items[1], items[1]);
    const size_t width = vector_byte_width(vv);
    if (width == 0u) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "simd.movemask requires u8x16 or u8x32"); return NULL;
    }
    uint32_t mask = 0u;
    for (size_t i = 0; i < width; ++i) {
      if ((vv->as.vector_value[i] & 0x80u) != 0u)
        mask |= (uint32_t)1u << (unsigned)i;
    }
    return val_u32(ev, mask);
  }
  if (atom_is(head, "simd.extract")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid simd.extract"); return NULL; }
    anl_eval_value *vv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    const size_t width = vector_byte_width(vv);
    if (width == 0u || iv == NULL || iv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "simd.extract requires u8x16/u8x32 and u64");
      return NULL;
    }
    const uint64_t idx = iv->as.integer;
    const uint32_t r = idx < (uint64_t)width
                           ? (uint32_t)vv->as.vector_value[(size_t)idx] : 0u;
    return val_u32(ev, r);
  }
  if (atom_is(head, "slice.index_of_u32") || atom_is(head, "slice.last_index_of_u32") ||
      atom_is(head, "slice.binary_search_u32")) {
    const bool is_first = atom_is(head, "slice.index_of_u32");
    const bool is_last = atom_is(head, "slice.last_index_of_u32");
    if (form->as.list.len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid slice search"); return NULL; }
    anl_eval_value *sl = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *kv = frame_temp(ev, frame, items[2], items[2]);
    if (sl == NULL || kv == NULL ||
        (sl->type->kind != ANL_SEM_SLICE && sl->type->kind != ANL_SEM_SLICE_MUT)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "slice search requires slice and key"); return NULL;
    }
    anl_eval_value **arr = sl->as.slice.place;
    size_t count = sl->as.slice.length;
    uint32_t key = (uint32_t)kv->as.integer;
    uint64_t found = UINT64_MAX;
    if (is_first) {
      for (size_t i = 0; i < count; ++i)
        if ((uint32_t)(arr[i] ? arr[i]->as.integer : 0) == key) { found = i; break; }
    } else if (is_last) {
      for (size_t i = count; i > 0; --i)
        if ((uint32_t)(arr[i - 1u] ? arr[i - 1u]->as.integer : 0) == key) { found = i - 1u; break; }
    } else {
      size_t lo = 0, hi = count;
      while (lo < hi) {
        size_t mid = lo + (hi - lo) / 2u;
        uint32_t v = (uint32_t)(arr[mid] ? arr[mid]->as.integer : 0);
        if (v == key) { found = mid; break; }
        if (v < key) lo = mid + 1u; else hi = mid;
      }
    }
    anl_sem_type *u64 = rt_type_basic(ev, ANL_SEM_INT, 64, false);
    return val_int(ev, u64, found);
  }
  if (atom_is(head, "str.from_u64")) {
    if (form->as.list.len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.from_u64"); return NULL; }
    anl_eval_value *nv = frame_temp(ev, frame, items[1], items[1]);
    if (nv == NULL || nv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.from_u64 requires u64"); return NULL;
    }
    char tmp[32];
    int n = snprintf(tmp, sizeof(tmp), "%llu", (unsigned long long)nv->as.integer);
    if (n < 0) return NULL;
    char *buf = (char *)ev_alloc(ev, (size_t)n, 1);
    if (buf == NULL) return NULL;
    memcpy(buf, tmp, (size_t)n);
    return val_string(ev, buf, (size_t)n);
  }
  if (atom_is(head, "str.from_f64")) {
    if (form->as.list.len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.from_f64"); return NULL; }
    anl_eval_value *fv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    if (fv == NULL || pv == NULL || fv->type->kind != ANL_SEM_FLOAT || pv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.from_f64 requires f64 and u32"); return NULL;
    }
    unsigned prec = (unsigned)(pv->as.integer & 0xffffffffu);
    if (prec > 64u) prec = 64u;
    char tmp[256];
    int n = snprintf(tmp, sizeof(tmp), "%.*f", (int)prec, fv->as.floating);
    if (n < 0) return val_string(ev, "", 0);
    if ((size_t)n >= sizeof(tmp)) n = (int)(sizeof(tmp) - 1u);
    char *buf = (char *)ev_alloc(ev, (size_t)n > 0u ? (size_t)n : 1u, 1);
    if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (n > 0) memcpy(buf, tmp, (size_t)n);
    return val_string(ev, buf, (size_t)n);
  }
  if (atom_is(head, "str.from_u64_hex")) {
    if (form->as.list.len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.from_u64_hex"); return NULL; }
    anl_eval_value *nv = frame_temp(ev, frame, items[1], items[1]);
    if (nv == NULL || nv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.from_u64_hex requires u64"); return NULL;
    }
    char tmp[32];
    int n = snprintf(tmp, sizeof(tmp), "%llx", (unsigned long long)nv->as.integer);
    if (n < 0) return NULL;
    char *buf = (char *)ev_alloc(ev, (size_t)n, 1);
    if (buf == NULL) return NULL;
    memcpy(buf, tmp, (size_t)n);
    return val_string(ev, buf, (size_t)n);
  }
  if (atom_is(head, "str.from_i64")) {
    if (form->as.list.len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.from_i64"); return NULL; }
    anl_eval_value *nv = frame_temp(ev, frame, items[1], items[1]);
    if (nv == NULL || nv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.from_i64 requires i64"); return NULL;
    }
    int64_t val = raw_signed(nv->as.integer, 64);
    char tmp[32];
    int n = snprintf(tmp, sizeof(tmp), "%lld", (long long)val);
    if (n < 0) return NULL;
    char *buf = (char *)ev_alloc(ev, (size_t)n, 1);
    if (buf == NULL) return NULL;
    memcpy(buf, tmp, (size_t)n);
    return val_string(ev, buf, (size_t)n);
  }
  if (atom_is(head, "slice.rotate_left_u32") || atom_is(head, "slice.rotate_right_u32")) {
    if (form->as.list.len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid slice rotate"); return NULL; }
    anl_eval_value *sl = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *kv = frame_temp(ev, frame, items[2], items[2]);
    if (sl == NULL || kv == NULL || sl->type->kind != ANL_SEM_SLICE_MUT || kv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "slice rotate requires slice-mut and u64"); return NULL;
    }
    anl_eval_value **arr = sl->as.slice.place;
    size_t count = sl->as.slice.length;
    if (count > 1) {
      size_t k = (size_t)(kv->as.integer % (uint64_t)count);
      if (k != 0) {
        if (atom_is(head, "slice.rotate_right_u32")) k = count - k;
        for (size_t i = 0; i < k / 2u; ++i) {
          anl_eval_value *t = arr[i]; arr[i] = arr[k - 1u - i]; arr[k - 1u - i] = t;
        }
        for (size_t i = 0; i < (count - k) / 2u; ++i) {
          size_t l = k + i, r = count - 1u - i;
          anl_eval_value *t = arr[l]; arr[l] = arr[r]; arr[r] = t;
        }
        for (size_t i = 0; i < count / 2u; ++i) {
          anl_eval_value *t = arr[i]; arr[i] = arr[count - 1u - i]; arr[count - 1u - i] = t;
        }
      }
    }
    return val_unit(ev);
  }
  if (atom_is(head, "str.repeat")) {
    if (form->as.list.len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.repeat"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
    if (sv == NULL || nv == NULL || sv->type->kind != ANL_SEM_STRING || nv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.repeat requires string and u64"); return NULL;
    }
    size_t slen = sv->as.string_value.len, cnt = (size_t)nv->as.integer;
    if (cnt != 0 && slen > (size_t)-1 / cnt) {
      ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "string repeat length overflow");
      return NULL;
    }
    size_t total = slen * cnt;
    char *buf = (char *)ev_alloc(ev, total > 0 ? total : 1u, 1);
    if (buf == NULL) return NULL;
    for (size_t i = 0; i < cnt; ++i)
      if (slen > 0) memcpy(buf + i * slen, sv->as.string_value.data, slen);
    return val_string(ev, buf, total);
  }
  if (atom_is(head, "str.trim")) {
    if (form->as.list.len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.trim"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    if (sv == NULL || sv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.trim requires string"); return NULL;
    }
    size_t b = 0, e = sv->as.string_value.len;
    while (b < e && (unsigned char)sv->as.string_value.data[b] <= 0x20u) b++;
    while (e > b && (unsigned char)sv->as.string_value.data[e - 1u] <= 0x20u) e--;
    return val_string(ev, sv->as.string_value.data + b, e - b);
  }
  if (atom_is(head, "str.join")) {
    if (form->as.list.len != 3) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.join");
      return NULL;
    }
    anl_eval_value *parts = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *sep = frame_temp(ev, frame, items[2], items[2]);
    if (parts == NULL || sep == NULL ||
        (parts->type->kind != ANL_SEM_SLICE && parts->type->kind != ANL_SEM_SLICE_MUT) ||
        sep->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.join requires string slice and separator");
      return NULL;
    }
    size_t n = parts->as.slice.length;
    size_t total = 0;
    for (size_t i = 0; i < n; ++i) {
      anl_eval_value *pv = parts->as.slice.place[i];
      if (pv == NULL || pv->type->kind != ANL_SEM_STRING) {
        ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.join element is not string");
        return NULL;
      }
      if (pv->as.string_value.len > (size_t)-1 - total) {
        ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "string join length overflow");
        return NULL;
      }
      total += pv->as.string_value.len;
      if (i > 0) {
        if (sep->as.string_value.len > (size_t)-1 - total) {
          ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "string join length overflow");
          return NULL;
        }
        total += sep->as.string_value.len;
      }
    }
    char *buf = (char *)ev_alloc(ev, total > 0 ? total : 1u, 1);
    if (buf == NULL) return NULL;
    size_t pos = 0;
    for (size_t i = 0; i < n; ++i) {
      if (i > 0 && sep->as.string_value.len > 0) {
        memcpy(buf + pos, sep->as.string_value.data, sep->as.string_value.len);
        pos += sep->as.string_value.len;
      }
      anl_eval_value *pv = parts->as.slice.place[i];
      if (pv->as.string_value.len > 0) {
        memcpy(buf + pos, pv->as.string_value.data, pv->as.string_value.len);
        pos += pv->as.string_value.len;
      }
    }
    return val_string(ev, buf, total);
  }
  if (atom_is(head, "str.replace")) {
    if (form->as.list.len != 4) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.replace");
      return NULL;
    }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *tv = frame_temp(ev, frame, items[3], items[3]);
    if (sv == NULL || fv == NULL || tv == NULL ||
        sv->type->kind != ANL_SEM_STRING || fv->type->kind != ANL_SEM_STRING ||
        tv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.replace requires strings");
      return NULL;
    }
    size_t sl = sv->as.string_value.len, fl = fv->as.string_value.len,
           tl = tv->as.string_value.len;
    if (fl == 0) return val_string(ev, sv->as.string_value.data, sl);
    size_t count = 0;
    for (size_t i = 0; i + fl <= sl; ) {
      if (memcmp(sv->as.string_value.data + i, fv->as.string_value.data, fl) == 0) {
        count += 1; i += fl;
      } else i += 1;
    }
    size_t total;
    if (tl > fl) {
      if (count != 0 && count > ((size_t)-1 - sl) / (tl - fl)) {
        ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "string replace length overflow");
        return NULL;
      }
      total = sl + count * (tl - fl);
    } else if (tl < fl) {
      size_t shrink = count * (fl - tl);
      if (shrink > sl) {
        ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "string replace length underflow");
        return NULL;
      }
      total = sl - shrink;
    } else {
      total = sl;
    }
    char *buf = (char *)ev_alloc(ev, total > 0 ? total : 1u, 1);
    if (buf == NULL) return NULL;
    size_t i = 0, pos = 0;
    while (i < sl) {
      if (i + fl <= sl &&
          memcmp(sv->as.string_value.data + i, fv->as.string_value.data, fl) == 0) {
        if (tl > 0) memcpy(buf + pos, tv->as.string_value.data, tl);
        pos += tl; i += fl;
      } else {
        buf[pos++] = sv->as.string_value.data[i++];
      }
    }
    return val_string(ev, buf, total);
  }
  if (atom_is(head, "bytes.new")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.new"); return NULL; }
    anl_eval_value *nv = frame_temp(ev, frame, items[1], items[1]);
    if (nv == NULL || nv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.new requires u64"); return NULL; }
    size_t cap = (size_t)nv->as.integer;
    if (cap == 0) cap = 4;
    eval_bytes *v = (eval_bytes *)calloc(1, sizeof(eval_bytes));
    if (v == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    v->data = (unsigned char *)malloc(cap);
    if (v->data == NULL) { free(v); ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    v->len = 0; v->cap = cap;
    eval_bytes_register_live(ev, v);
    return val_i64(ev, (intptr_t)v);
  }
  if (atom_is(head, "bytes.new_from_raw")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.new_from_raw"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
    if (pv == NULL || nv == NULL || nv->type->kind != ANL_SEM_INT ||
        (pv->type->kind != ANL_SEM_PTR && pv->type->kind != ANL_SEM_PTR_MUT)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.new_from_raw requires raw pointer and u64");
      return NULL;
    }
    const uint64_t n = (uint64_t)nv->as.integer;
    if (n > EVAL_RAW_BYTES_MAX) return val_i64(ev, 0);
    const uint64_t addr = (uint64_t)pv->as.integer;
    if (n > 0u && addr == 0u) return val_i64(ev, 0);
    eval_alloc *a = NULL;
    size_t off = 0;
    if (n > 0u) {
      a = eval_raw_span(ev, addr, n, false, &off);
      if (a == NULL) return val_i64(ev, 0);
    }
    const size_t cap = n == 0u ? 4u : (size_t)n;
    eval_bytes *v = (eval_bytes *)calloc(1, sizeof(eval_bytes));
    if (v == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    v->data = (unsigned char *)malloc(cap);
    if (v->data == NULL) { free(v); return val_i64(ev, 0); }
    if (n > 0u) memcpy(v->data, a->bytes + off, (size_t)n);
    v->len = (size_t)n; v->cap = cap;
    eval_bytes_register_live(ev, v);
    return val_i64(ev, (intptr_t)v);
  }
  if (atom_is(head, "bytes.append_raw")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.append_raw"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *nv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || pv == NULL || nv == NULL ||
        hv->type->kind != ANL_SEM_INT || nv->type->kind != ANL_SEM_INT ||
        (pv->type->kind != ANL_SEM_PTR && pv->type->kind != ANL_SEM_PTR_MUT)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.append_raw requires handle, raw pointer and u64");
      return NULL;
    }
    const intptr_t hraw = (intptr_t)raw_signed(hv->as.integer, 64);
    eval_bytes *v = eval_bytes_find_live(ev, hraw);
    if (v == NULL) return val_bool(ev, false);
    const uint64_t n = (uint64_t)nv->as.integer;
    if (n == 0u) return val_bool(ev, true);
    if (n > EVAL_RAW_BYTES_MAX) return val_bool(ev, false);
    const uint64_t addr = (uint64_t)pv->as.integer;
    if (addr == 0u) return val_bool(ev, false);
    size_t off = 0;
    eval_alloc *a = eval_raw_span(ev, addr, n, false, &off);
    if (a == NULL) return val_bool(ev, false);
    unsigned char *tmp = (unsigned char *)malloc((size_t)n);
    if (tmp == NULL) return val_bool(ev, false);
    memcpy(tmp, a->bytes + off, (size_t)n);
    if (!eval_bytes_room(v, (size_t)n)) { free(tmp); return val_bool(ev, false); }
    memcpy(v->data + v->len, tmp, (size_t)n);
    v->len += (size_t)n;
    free(tmp);
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.copy_to_raw")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.copy_to_raw"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *pv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *nv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || ov == NULL || pv == NULL || nv == NULL ||
        hv->type->kind != ANL_SEM_INT || ov->type->kind != ANL_SEM_INT ||
        nv->type->kind != ANL_SEM_INT ||
        pv->type->kind != ANL_SEM_PTR_MUT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "bytes.copy_to_raw requires handle, offset, mutable raw pointer and u64");
      return NULL;
    }
    const intptr_t hraw = (intptr_t)raw_signed(hv->as.integer, 64);
    eval_bytes *v = eval_bytes_find_live(ev, hraw);
    if (v == NULL) return val_bool(ev, false);
    const uint64_t src_off = (uint64_t)ov->as.integer;
    const uint64_t n = (uint64_t)nv->as.integer;
    if (src_off > (uint64_t)v->len ||
        n > (uint64_t)v->len - src_off) {
      return val_bool(ev, false);
    }
    if (n == 0u) return val_bool(ev, true);
    if (n > EVAL_RAW_BYTES_MAX) return val_bool(ev, false);
    const uint64_t addr = (uint64_t)pv->as.integer;
    if (addr == 0u) return val_bool(ev, false);
    size_t off = 0;
    eval_alloc *a = eval_raw_span(ev, addr, n, true, &off);
    if (a == NULL) return val_bool(ev, false);
    memcpy(a->bytes + off, v->data + (size_t)src_off, (size_t)n);
    eval_alloc_init_mark(a, off, (size_t)n);
    eval_sync_alloc_to_value(ev, a);
    if (ev->failed) return NULL;
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.append_u8")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.append_u8"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *vv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || vv == NULL || hv->type->kind != ANL_SEM_INT || vv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.append_u8 requires handle and u32"); return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    if (!eval_bytes_room(v, 1u)) return val_bool(ev, false);
    v->data[v->len++] = (unsigned char)(vv->as.integer & 0xffu);
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.append2_u8")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.append2_u8"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *av = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *bv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || av == NULL || bv == NULL ||
        hv->type->kind != ANL_SEM_INT || av->type->kind != ANL_SEM_INT || bv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.append2_u8 requires handle and two u32"); return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    if (!eval_bytes_room(v, 2u)) return val_bool(ev, false);
    v->data[v->len++] = (unsigned char)(av->as.integer & 0xffu);
    v->data[v->len++] = (unsigned char)(bv->as.integer & 0xffu);
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.append_str")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.append_str"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *sv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || sv == NULL || hv->type->kind != ANL_SEM_INT ||
        sv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.append_str requires handle and string");
      return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    size_t n = sv->as.string_value.len;
    if (!eval_bytes_room(v, n)) return val_bool(ev, false);
    if (n > 0) memcpy(v->data + v->len, sv->as.string_value.data, n);
    v->len += n;
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.append_range")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.append_range"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *sv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *av = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *evv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || sv == NULL || av == NULL || evv == NULL ||
        hv->type->kind != ANL_SEM_INT || sv->type->kind != ANL_SEM_STRING ||
        av->type->kind != ANL_SEM_INT || evv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.append_range requires handle, string, u64, u64");
      return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    if (v == NULL) return val_bool(ev, false);
    size_t n = sv->as.string_value.len;
    size_t s0 = (size_t)av->as.integer;
    size_t e0 = (size_t)evv->as.integer;
    if (s0 > n) s0 = n;
    if (e0 > n) e0 = n;
    if (e0 > s0) {
      size_t cnt = e0 - s0;
      if (!eval_bytes_room(v, cnt)) return val_bool(ev, false);
      memcpy(v->data + v->len, sv->as.string_value.data + s0, cnt);
      v->len += cnt;
    }
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.append_range_u8") || atom_is(head, "bytes.append_range2_u8")) {
    const bool two = atom_is(head, "bytes.append_range2_u8");
    size_t arity = two ? 7u : 6u;
    if (len != arity) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes range u8 append"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *sv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *av = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *bv = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *v0v = frame_temp(ev, frame, items[5], items[5]);
    if (hv == NULL || sv == NULL || av == NULL || bv == NULL || v0v == NULL ||
        hv->type->kind != ANL_SEM_INT || sv->type->kind != ANL_SEM_STRING ||
        av->type->kind != ANL_SEM_INT || bv->type->kind != ANL_SEM_INT ||
        v0v->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes range u8 append requires handle, string, u64, u64, u32");
      return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    if (!eval_bytes_room(v, two ? 2u : 1u)) return val_bool(ev, false);
    size_t n = sv->as.string_value.len;
    size_t s0 = (size_t)av->as.integer;
    size_t e0 = (size_t)bv->as.integer;
    if (s0 > n) s0 = n;
    if (e0 > n) e0 = n;
    if (e0 > s0) {
      size_t cnt = e0 - s0;
      if (!eval_bytes_room(v, cnt)) return val_bool(ev, false);
      memcpy(v->data + v->len, sv->as.string_value.data + s0, cnt);
      v->len += cnt;
    }
    v->data[v->len++] = (unsigned char)(v0v->as.integer & 0xffu);
    if (two) {
      anl_eval_value *v1v = frame_temp(ev, frame, items[6], items[6]);
      if (v1v == NULL || v1v->type->kind != ANL_SEM_INT) {
        ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.append_range2_u8 requires second u32");
        return NULL;
      }
      v->data[v->len++] = (unsigned char)(v1v->as.integer & 0xffu);
    }
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.len")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.len"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.len requires handle"); return NULL; }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    return val_u64(ev, v ? (uint64_t)v->len : 0u);
  }
  if (atom_is(head, "bytes.is_live")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.is_live"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.is_live requires handle"); return NULL; }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    return val_bool(ev, v != NULL);
  }
  if (atom_is(head, "bytes.to_string")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.to_string"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.to_string requires handle"); return NULL; }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    size_t n = v != NULL ? v->len : 0u;
    char *buf = (char *)ev_alloc(ev, n > 0u ? n : 1u, 1);
    if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (n > 0) memcpy(buf, v->data, n);
    return val_string(ev, buf, n);
  }
  if (atom_is(head, "bytes.take_string")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.take_string"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.take_string requires handle"); return NULL; }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    size_t n = v != NULL ? v->len : 0u;
    char *buf = (char *)ev_alloc(ev, n > 0u ? n : 1u, 1);
    if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (n > 0) memcpy(buf, v->data, n);
    return val_string(ev, buf, n);
  }
  if (atom_is(head, "bytes.free")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.free"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.free requires handle"); return NULL; }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    if (v != NULL) {
      eval_bytes_unregister_live(ev, v);
      eval_backing_detach(ev, v, false);
      free(v->data);
      free(v);
    }
    return val_unit(ev);
  }
  if (atom_is(head, "bytes.get_u8")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.get_u8"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *fv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || iv == NULL || fv == NULL ||
        hv->type->kind != ANL_SEM_INT || iv->type->kind != ANL_SEM_INT ||
        fv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.get_u8 requires handle, index, fallback"); return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    const uint64_t idx = iv->as.integer;
    if (v == NULL || idx >= (uint64_t)v->len)
      return val_u32(ev, (uint32_t)fv->as.integer);
    return val_u32(ev, (uint32_t)v->data[(size_t)idx]);
  }
  if (atom_is(head, "bytes.set_u8")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.set_u8"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *vv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || iv == NULL || vv == NULL ||
        hv->type->kind != ANL_SEM_INT || iv->type->kind != ANL_SEM_INT ||
        vv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.set_u8 requires handle, index, value"); return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    const uint64_t idx = iv->as.integer;
    if (v == NULL || idx >= (uint64_t)v->len) return val_bool(ev, false);
    v->data[(size_t)idx] = (unsigned char)(vv->as.integer & 0xffu);
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.copy_within")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.copy_within"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *dv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *sv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *nv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || dv == NULL || sv == NULL || nv == NULL ||
        hv->type->kind != ANL_SEM_INT || dv->type->kind != ANL_SEM_INT ||
        sv->type->kind != ANL_SEM_INT || nv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.copy_within requires handle, dst, src, n"); return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    if (v == NULL) return val_bool(ev, false);
    const uint64_t dst = dv->as.integer;
    const uint64_t src = sv->as.integer;
    const uint64_t n = nv->as.integer;
    const uint64_t vlen = (uint64_t)v->len;
    if (dst > vlen || src > vlen || n > vlen - src || n > vlen - dst)
      return val_bool(ev, false);
    if (n > 0u && dst != src)
      memmove(v->data + (size_t)dst, v->data + (size_t)src, (size_t)n);
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.xor_pattern")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.xor_pattern"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *nv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *pv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || ov == NULL || nv == NULL || pv == NULL ||
        hv->type->kind != ANL_SEM_INT || ov->type->kind != ANL_SEM_INT ||
        nv->type->kind != ANL_SEM_INT || pv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "bytes.xor_pattern requires handle, off, len, pattern");
      return NULL;
    }
    const intptr_t hraw = (intptr_t)raw_signed(hv->as.integer, 64);
    eval_bytes *v = eval_bytes_find_live(ev, hraw);
    if (v == NULL) return val_bool(ev, false);
    const uint64_t off = ov->as.integer;
    const uint64_t count = nv->as.integer;
    const uint64_t hlen = (uint64_t)v->len;
    if (off > hlen || count > hlen - off)
      return val_bool(ev, false);
    const size_t plen = pv->as.string_value.len;
    if (count == 0u || plen == 0u) return val_bool(ev, true);
    const unsigned char *pat = (const unsigned char *)pv->as.string_value.data;
    for (uint64_t i = 0; i < count; ++i) {
      v->data[(size_t)(off + i)] ^= pat[(size_t)(i % (uint64_t)plen)];
    }
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.xor_pattern_unchecked")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.xor_pattern_unchecked"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *nv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *pv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || ov == NULL || nv == NULL || pv == NULL ||
        hv->type->kind != ANL_SEM_INT || ov->type->kind != ANL_SEM_INT ||
        nv->type->kind != ANL_SEM_INT || pv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "bytes.xor_pattern_unchecked requires handle, off, len, pattern");
      return NULL;
    }
    const intptr_t hraw = (intptr_t)raw_signed(hv->as.integer, 64);
    eval_bytes *v = eval_bytes_find_live(ev, hraw);
    if (v == NULL) return val_bool(ev, false);
    const uint64_t off = ov->as.integer;
    const uint64_t count = nv->as.integer;
    const size_t plen = pv->as.string_value.len;
    if (count == 0u || plen == 0u) return val_bool(ev, true);
    const unsigned char *pat = (const unsigned char *)pv->as.string_value.data;
    for (uint64_t i = 0; i < count; ++i) {
      v->data[(size_t)(off + i)] ^= pat[(size_t)(i % (uint64_t)plen)];
    }
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.copy_from_str")) {
    if (len != 6) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.copy_from_str"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *dv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *sv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *av = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *evv = frame_temp(ev, frame, items[5], items[5]);
    if (hv == NULL || dv == NULL || sv == NULL || av == NULL || evv == NULL ||
        hv->type->kind != ANL_SEM_INT || dv->type->kind != ANL_SEM_INT ||
        sv->type->kind != ANL_SEM_STRING || av->type->kind != ANL_SEM_INT ||
        evv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "bytes.copy_from_str requires handle, dst, string, start, end");
      return NULL;
    }
    const intptr_t hraw = (intptr_t)raw_signed(hv->as.integer, 64);
    eval_bytes *v = eval_bytes_find_live(ev, hraw);
    if (v == NULL) return val_bool(ev, false);
    const uint64_t slen = (uint64_t)sv->as.string_value.len;
    uint64_t s0 = av->as.integer;
    uint64_t e0 = evv->as.integer;
    if (s0 > slen) s0 = slen;
    if (e0 > slen) e0 = slen;
    if (s0 > e0) s0 = e0;
    const uint64_t cnt = e0 - s0;
    const uint64_t dst = dv->as.integer;
    const uint64_t hlen = (uint64_t)v->len;
    if (dst > hlen || cnt > hlen - dst)
      return val_bool(ev, false);
    if (cnt > 0u)
      memmove(v->data + (size_t)dst, sv->as.string_value.data + (size_t)s0, (size_t)cnt);
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.load_u64_le")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.load_u64_le"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *dv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || ov == NULL || dv == NULL ||
        hv->type->kind != ANL_SEM_INT || ov->type->kind != ANL_SEM_INT ||
        dv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.load_u64_le requires handle, off, default");
      return NULL;
    }
    const uint64_t dflt = dv->as.integer;
    const intptr_t hraw = (intptr_t)raw_signed(hv->as.integer, 64);
    eval_bytes *v = eval_bytes_find_live(ev, hraw);
    if (v == NULL) return val_u64(ev, dflt);
    const uint64_t off = ov->as.integer;
    const uint64_t hlen = (uint64_t)v->len;
    if (off > hlen || hlen - off < 8u) return val_u64(ev, dflt);
    uint64_t out = 0;
    for (size_t k = 0; k < 8u; ++k)
      out |= ((uint64_t)v->data[(size_t)off + k]) << (8u * k);
    return val_u64(ev, out);
  }
  if (atom_is(head, "bytes.store_u64_le")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.store_u64_le"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *vv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || ov == NULL || vv == NULL ||
        hv->type->kind != ANL_SEM_INT || ov->type->kind != ANL_SEM_INT ||
        vv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.store_u64_le requires handle, off, value");
      return NULL;
    }
    const intptr_t hraw = (intptr_t)raw_signed(hv->as.integer, 64);
    eval_bytes *v = eval_bytes_find_live(ev, hraw);
    if (v == NULL) return val_bool(ev, false);
    const uint64_t off = ov->as.integer;
    const uint64_t hlen = (uint64_t)v->len;
    if (off > hlen || hlen - off < 8u) return val_bool(ev, false);
    const uint64_t value = vv->as.integer;
    for (size_t k = 0; k < 8u; ++k)
      v->data[(size_t)off + k] = (unsigned char)((value >> (8u * k)) & 0xffu);
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.load_u32_le")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.load_u32_le"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *dv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || ov == NULL || dv == NULL ||
        hv->type->kind != ANL_SEM_INT || ov->type->kind != ANL_SEM_INT ||
        dv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.load_u32_le requires handle, off, default");
      return NULL;
    }
    const uint64_t dflt = dv->as.integer;
    const intptr_t hraw = (intptr_t)raw_signed(hv->as.integer, 64);
    eval_bytes *v = eval_bytes_find_live(ev, hraw);
    if (v == NULL) return val_u64(ev, dflt);
    const uint64_t off = ov->as.integer;
    const uint64_t hlen = (uint64_t)v->len;
    if (off > hlen || hlen - off < 4u) return val_u64(ev, dflt);
    uint64_t out = 0;
    for (size_t k = 0; k < 4u; ++k)
      out |= ((uint64_t)v->data[(size_t)off + k]) << (8u * k);
    return val_u64(ev, out);
  }
  if (atom_is(head, "bytes.store_u32_le")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.store_u32_le"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *vv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || ov == NULL || vv == NULL ||
        hv->type->kind != ANL_SEM_INT || ov->type->kind != ANL_SEM_INT ||
        vv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.store_u32_le requires handle, off, value");
      return NULL;
    }
    const intptr_t hraw = (intptr_t)raw_signed(hv->as.integer, 64);
    eval_bytes *v = eval_bytes_find_live(ev, hraw);
    if (v == NULL) return val_bool(ev, false);
    const uint64_t off = ov->as.integer;
    const uint64_t hlen = (uint64_t)v->len;
    if (off > hlen || hlen - off < 4u) return val_bool(ev, false);
    const uint64_t value = vv->as.integer;
    for (size_t k = 0; k < 4u; ++k)
      v->data[(size_t)off + k] = (unsigned char)((value >> (8u * k)) & 0xffu);
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.slice_to_string") || atom_is(head, "bytes.as_string")) {
    const bool is_view = atom_is(head, "bytes.as_string");
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes slice"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *sv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *lv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || sv == NULL || lv == NULL ||
        hv->type->kind != ANL_SEM_INT || sv->type->kind != ANL_SEM_INT ||
        lv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              is_view ? "bytes.as_string requires handle, start, len"
                      : "bytes.slice_to_string requires handle, start, len");
      return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    const uint64_t start0 = sv->as.integer;
    const uint64_t take0 = lv->as.integer;
    if (v == NULL) {
      if (is_view) return val_string(ev, "", 0);
      char *buf = (char *)ev_alloc(ev, 1u, 1);
      if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
      return val_string(ev, buf, 0);
    }
    const uint64_t vlen = (uint64_t)v->len;
    const uint64_t start = start0 > vlen ? vlen : start0;
    const uint64_t avail = vlen - start;
    const uint64_t take = take0 > avail ? avail : take0;
    if (is_view) {
      if (take == 0u) return val_string(ev, "", 0);
      return val_string(ev, (const char *)v->data + (size_t)start, (size_t)take);
    }
    char *buf = (char *)ev_alloc(ev, take > 0u ? (size_t)take : 1u, 1);
    if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (take > 0u) memcpy(buf, v->data + (size_t)start, (size_t)take);
    return val_string(ev, buf, (size_t)take);
  }
  if (atom_is(head, "bytes.slice_to_string_unchecked")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.slice_to_string_unchecked"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *lv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || ov == NULL || lv == NULL ||
        hv->type->kind != ANL_SEM_INT || ov->type->kind != ANL_SEM_INT ||
        lv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "bytes.slice_to_string_unchecked requires handle, off, len");
      return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    if (v == NULL) return val_string(ev, "", 0);
    const uint64_t vlen = (uint64_t)v->len;
    const uint64_t off0 = ov->as.integer;
    const uint64_t take0 = lv->as.integer;
    const uint64_t start = off0 > vlen ? vlen : off0;
    const uint64_t avail = vlen - start;
    const uint64_t take = take0 > avail ? avail : take0;
    if (take == 0u) return val_string(ev, "", 0);
    return val_string(ev, (const char *)v->data + (size_t)start, (size_t)take);
  }
  if (atom_is(head, "bytes.copy_within_unchecked")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.copy_within_unchecked"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *dv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *sv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *nv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || dv == NULL || sv == NULL || nv == NULL ||
        hv->type->kind != ANL_SEM_INT || dv->type->kind != ANL_SEM_INT ||
        sv->type->kind != ANL_SEM_INT || nv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "bytes.copy_within_unchecked requires handle, dst, src, n");
      return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    if (v == NULL) return val_bool(ev, false);
    const uint64_t dst = dv->as.integer;
    const uint64_t src = sv->as.integer;
    const uint64_t n = nv->as.integer;
    const uint64_t vlen = (uint64_t)v->len;
    if (dst > vlen || src > vlen || n > vlen - src || n > vlen - dst)
      return val_bool(ev, false);
    if (n > 0u && dst != src)
      memmove(v->data + (size_t)dst, v->data + (size_t)src, (size_t)n);
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.copy_from_str_unchecked")) {
    if (len != 6) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.copy_from_str_unchecked"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *dv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *sv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *av = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *lv = frame_temp(ev, frame, items[5], items[5]);
    if (hv == NULL || dv == NULL || sv == NULL || av == NULL || lv == NULL ||
        hv->type->kind != ANL_SEM_INT || dv->type->kind != ANL_SEM_INT ||
        sv->type->kind != ANL_SEM_STRING || av->type->kind != ANL_SEM_INT ||
        lv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "bytes.copy_from_str_unchecked requires handle, dst, string, start, len");
      return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    if (v == NULL) return val_bool(ev, false);
    const uint64_t slen = (uint64_t)sv->as.string_value.len;
    const uint64_t start = av->as.integer;
    const uint64_t n = lv->as.integer;
    const uint64_t dst = dv->as.integer;
    const uint64_t hlen = (uint64_t)v->len;
    if (start > slen || n > slen - start || dst > hlen || n > hlen - dst)
      return val_bool(ev, false);
    if (n > 0u)
      memmove(v->data + (size_t)dst, sv->as.string_value.data + (size_t)start, (size_t)n);
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.load_u64_le_unchecked")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.load_u64_le_unchecked"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || ov == NULL ||
        hv->type->kind != ANL_SEM_INT || ov->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.load_u64_le_unchecked requires handle and off");
      return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    if (v == NULL) return val_u64(ev, 0u);
    const uint64_t off = ov->as.integer;
    const uint64_t hlen = (uint64_t)v->len;
    if (off > hlen || hlen - off < 8u) return val_u64(ev, 0u);
    uint64_t out = 0;
    for (size_t k = 0; k < 8u; ++k)
      out |= ((uint64_t)v->data[(size_t)off + k]) << (8u * k);
    return val_u64(ev, out);
  }
  if (atom_is(head, "bytes.store_u64_le_unchecked")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.store_u64_le_unchecked"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *vv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || ov == NULL || vv == NULL ||
        hv->type->kind != ANL_SEM_INT || ov->type->kind != ANL_SEM_INT ||
        vv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "bytes.store_u64_le_unchecked requires handle, off, value");
      return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    if (v == NULL) return val_bool(ev, false);
    const uint64_t off = ov->as.integer;
    const uint64_t hlen = (uint64_t)v->len;
    if (off > hlen || hlen - off < 8u) return val_bool(ev, false);
    const uint64_t value = vv->as.integer;
    for (size_t k = 0; k < 8u; ++k)
      v->data[(size_t)off + k] = (unsigned char)((value >> (8u * k)) & 0xffu);
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.truncate")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.truncate"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || nv == NULL ||
        hv->type->kind != ANL_SEM_INT || nv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.truncate requires handle and newlen"); return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    const uint64_t newlen = nv->as.integer;
    if (v == NULL || newlen > (uint64_t)v->len) return val_bool(ev, false);
    v->len = (size_t)newlen;
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.reserve")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.reserve"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || nv == NULL ||
        hv->type->kind != ANL_SEM_INT || nv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.reserve requires handle and cap"); return NULL;
    }
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(hv->as.integer, 64));
    const uint64_t cap = nv->as.integer;
    if (v == NULL) return val_bool(ev, false);
    if (cap <= (uint64_t)v->cap) return val_bool(ev, true);
    if (cap > (uint64_t)INT64_MAX || cap > (uint64_t)SIZE_MAX) return val_bool(ev, false);
    unsigned char *nd = (unsigned char *)realloc(v->data, (size_t)cap);
    if (nd == NULL) return val_bool(ev, false);
    v->data = nd; v->cap = (size_t)cap;
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.set_len")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.set_len"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || nv == NULL ||
        hv->type->kind != ANL_SEM_INT || nv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.set_len requires handle and newlen"); return NULL;
    }
    const intptr_t hraw = (intptr_t)raw_signed(hv->as.integer, 64);
    const uint64_t newlen = nv->as.integer;
    eval_bytes *v = eval_bytes_find_live(ev, hraw);
    if (v == NULL) return val_bool(ev, false);
    if (newlen > (uint64_t)v->cap) return val_bool(ev, false);
    if (newlen > (uint64_t)v->len)
      memset(v->data + v->len, 0, (size_t)(newlen - (uint64_t)v->len));
    v->len = (size_t)newlen;
    return val_bool(ev, true);
  }
  if (atom_is(head, "bytes.capacity")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.capacity"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.capacity requires handle"); return NULL;
    }
    const intptr_t hraw = (intptr_t)raw_signed(hv->as.integer, 64);
    eval_bytes *v = eval_bytes_find_live(ev, hraw);
    if (v == NULL) return val_u64(ev, 0u);
    return val_u64(ev, (uint64_t)v->cap);
  }
  if (atom_is(head, "bytes.data_addr")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.data_addr"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.data_addr requires handle");
      return NULL;
    }
    const intptr_t hraw = (intptr_t)raw_signed(hv->as.integer, 64);
    eval_bytes *v = eval_bytes_find_live(ev, hraw);
    if (v == NULL || v->data == NULL || v->cap == 0u) {
      return val_u64(ev, 0u);
    }
    eval_alloc *a = eval_backing_attach(ev, v, false, v->data, v->cap);
    if (a == NULL) return NULL;
    return val_u64(ev, a->base);
  }
  if (atom_is(head, "bytes.zeroize")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bytes.zeroize"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bytes.zeroize requires handle");
      return NULL;
    }
    const intptr_t hraw = (intptr_t)raw_signed(hv->as.integer, 64);
    eval_bytes *v = eval_bytes_find_live(ev, hraw);
    if (v == NULL) return val_bool(ev, false);
    if (v->data != NULL && v->cap > 0u)
      anl_crypto_zeroize(v->data, (long)v->cap);
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.new_u32")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.new_u32"); return NULL; }
    anl_eval_value *nv = frame_temp(ev, frame, items[1], items[1]);
    if (nv == NULL || nv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.new_u32 requires u64"); return NULL; }
    size_t cap = (size_t)nv->as.integer;
    if (cap == 0) cap = 4;
    if (cap > (size_t)-1 / sizeof(uint32_t)) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "vec capacity overflow"); return NULL; }
    eval_vec_u32 *v = (eval_vec_u32 *)calloc(1, sizeof(eval_vec_u32));
    if (v == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    v->data = (uint32_t *)malloc(cap * sizeof(uint32_t));
    if (v->data == NULL) { free(v); ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    v->len = 0; v->cap = cap;
    return val_i64(ev, (intptr_t)v);
  }
  if (atom_is(head, "vec.push_u32")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.push_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *vv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || vv == NULL || hv->type->kind != ANL_SEM_INT || vv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.push_u32 requires handle and value"); return NULL;
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v == NULL) return val_bool(ev, false);
    if (v->len == v->cap) {
      size_t nc = v->cap * 2u;
      if (nc <= v->cap) return val_bool(ev, false);
      uint32_t *nd = (uint32_t *)realloc(v->data, nc * sizeof(uint32_t));
      if (nd == NULL) return val_bool(ev, false);
      v->data = nd; v->cap = nc;
    }
    v->data[v->len++] = (uint32_t)(vv->as.integer & 0xffffffffu);
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.len_u32")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.len_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.len_u32 requires handle"); return NULL; }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    return val_u64(ev, v ? (uint64_t)v->len : 0u);
  }
  if (atom_is(head, "vec.data_addr_u32")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.data_addr_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.data_addr_u32 requires handle");
      return NULL;
    }
    const intptr_t hraw = (intptr_t)raw_signed(hv->as.integer, 64);
    if (hraw <= 0) return val_u64(ev, 0u);
    eval_vec_u32 *v = (eval_vec_u32 *)hraw;
    if (v == NULL || v->data == NULL || v->cap == 0u) {
      return val_u64(ev, 0u);
    }
    const size_t total = v->cap * sizeof(uint32_t);
    eval_alloc *a = eval_backing_attach(ev, v, true, (uint8_t *)v->data,
                                        total);
    if (a == NULL) return NULL;
    return val_u64(ev, a->base);
  }
  if (atom_is(head, "vec.append_str_u32")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.append_str_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *sv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || sv == NULL || hv->type->kind != ANL_SEM_INT ||
        sv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.append_str_u32 requires handle and string");
      return NULL;
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v == NULL) return val_bool(ev, false);
    size_t n = sv->as.string_value.len;
    if (n == 0) return val_bool(ev, true);
    if (v->len > (size_t)-1 - n) return val_bool(ev, false);
    size_t need = v->len + n;
    if (need > v->cap) {
      size_t nc = v->cap;
      if (nc > (size_t)-1 / 2u) return val_bool(ev, false);
      while (nc < need) {
        if (nc > ((size_t)-1 / 2u) / sizeof(uint32_t)) { nc = need; break; }
        nc *= 2u;
      }
      if (nc < need) nc = need;
      if (nc > (size_t)-1 / sizeof(uint32_t)) return val_bool(ev, false);
      uint32_t *nd = (uint32_t *)realloc(v->data, nc * sizeof(uint32_t));
      if (nd == NULL) return val_bool(ev, false);
      v->data = nd; v->cap = nc;
    }
    for (size_t i = 0; i < n; ++i)
      v->data[v->len + i] = (uint32_t)(unsigned char)sv->as.string_value.data[i];
    v->len += n;
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.append_u32_2")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.append_u32_2"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *av = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *bv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || av == NULL || bv == NULL || hv->type->kind != ANL_SEM_INT ||
        av->type->kind != ANL_SEM_INT || bv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.append_u32_2 requires handle and u32 values"); return NULL;
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v == NULL) return val_bool(ev, false);
    if (v->len > (size_t)-1 - 2u) return val_bool(ev, false);
    size_t need = v->len + 2u;
    if (need > v->cap) {
      size_t nc = v->cap;
      if (nc > (size_t)-1 / 2u) return val_bool(ev, false);
      while (nc < need) { if (nc > ((size_t)-1 / 2u) / sizeof(uint32_t)) { nc = need; break; } nc *= 2u; }
      if (nc < need) nc = need;
      if (nc > (size_t)-1 / sizeof(uint32_t)) return val_bool(ev, false);
      uint32_t *nd = (uint32_t *)realloc(v->data, nc * sizeof(uint32_t));
      if (nd == NULL) return val_bool(ev, false);
      v->data = nd; v->cap = nc;
    }
    v->data[v->len] = (uint32_t)(av->as.integer & 0xffffffffu);
    v->data[v->len + 1] = (uint32_t)(bv->as.integer & 0xffffffffu);
    v->len += 2u;
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.pop_u32_2")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.pop_u32_2"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.pop_u32_2 requires handle"); return NULL; }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v == NULL || v->len < 2u) return val_i64(ev, 0);
    v->len -= 2u;
    uint64_t a = (uint64_t)v->data[v->len];
    uint64_t b = (uint64_t)v->data[v->len + 1u];
    return val_i64(ev, (int64_t)(a | (b << 32)));
  }
  if (atom_is(head, "vec.set_u32_3")) {
    if (len != 6) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.set_u32_3"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *av = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *bv = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *cv = frame_temp(ev, frame, items[5], items[5]);
    if (hv == NULL || iv == NULL || av == NULL || bv == NULL || cv == NULL ||
        hv->type->kind != ANL_SEM_INT || iv->type->kind != ANL_SEM_INT ||
        av->type->kind != ANL_SEM_INT || bv->type->kind != ANL_SEM_INT ||
        cv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.set_u32_3 requires handle, index, values"); return NULL;
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    uint64_t idx = iv->as.integer;
    if (v == NULL || idx > (uint64_t)v->len || (uint64_t)v->len - idx < 3u) return val_bool(ev, false);
    v->data[idx] = (uint32_t)(av->as.integer & 0xffffffffu);
    v->data[idx + 1u] = (uint32_t)(bv->as.integer & 0xffffffffu);
    v->data[idx + 2u] = (uint32_t)(cv->as.integer & 0xffffffffu);
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.append_u32_6")) {
    if (len != 8) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.append_u32_6"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.append_u32_6 requires handle"); return NULL; }
    uint32_t vals[6];
    for (size_t k = 0; k < 6; ++k) {
      anl_eval_value *vv = frame_temp(ev, frame, items[2 + k], items[2 + k]);
      if (vv == NULL || vv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.append_u32_6 requires u32 values"); return NULL; }
      vals[k] = (uint32_t)(vv->as.integer & 0xffffffffu);
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v == NULL) return val_bool(ev, false);
    if (v->len > (size_t)-1 - 6u) return val_bool(ev, false);
    size_t need = v->len + 6u;
    if (need > v->cap) {
      size_t nc = v->cap;
      if (nc > (size_t)-1 / 2u) return val_bool(ev, false);
      while (nc < need) {
        if (nc > ((size_t)-1 / 2u) / sizeof(uint32_t)) { nc = need; break; }
        nc *= 2u;
      }
      if (nc < need) nc = need;
      if (nc > (size_t)-1 / sizeof(uint32_t)) return val_bool(ev, false);
      uint32_t *nd = (uint32_t *)realloc(v->data, nc * sizeof(uint32_t));
      if (nd == NULL) return val_bool(ev, false);
      v->data = nd; v->cap = nc;
    }
    for (size_t k = 0; k < 6; ++k) v->data[v->len + k] = vals[k];
    v->len += 6u;
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.append_u32_5")) {
    if (len != 7) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.append_u32_5"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.append_u32_5 requires handle"); return NULL; }
    uint32_t vals[5];
    for (size_t k = 0; k < 5; ++k) {
      anl_eval_value *vv = frame_temp(ev, frame, items[2 + k], items[2 + k]);
      if (vv == NULL || vv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.append_u32_5 requires u32 values"); return NULL; }
      vals[k] = (uint32_t)(vv->as.integer & 0xffffffffu);
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v == NULL) return val_bool(ev, false);
    if (v->len > (size_t)-1 - 5u) return val_bool(ev, false);
    size_t need = v->len + 5u;
    if (need > v->cap) {
      size_t nc = v->cap;
      if (nc > (size_t)-1 / 2u) return val_bool(ev, false);
      while (nc < need) {
        if (nc > ((size_t)-1 / 2u) / sizeof(uint32_t)) { nc = need; break; }
        nc *= 2u;
      }
      if (nc < need) nc = need;
      if (nc > (size_t)-1 / sizeof(uint32_t)) return val_bool(ev, false);
      uint32_t *nd = (uint32_t *)realloc(v->data, nc * sizeof(uint32_t));
      if (nd == NULL) return val_bool(ev, false);
      v->data = nd; v->cap = nc;
    }
    for (size_t k = 0; k < 5; ++k) v->data[v->len + k] = vals[k];
    v->len += 5u;
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.set_u32_2")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.set_u32_2"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *av = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *bv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || iv == NULL || av == NULL || bv == NULL ||
        hv->type->kind != ANL_SEM_INT || iv->type->kind != ANL_SEM_INT ||
        av->type->kind != ANL_SEM_INT || bv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.set_u32_2 requires handle, index, two u32 values"); return NULL;
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    uint64_t idx = iv->as.integer;
    if (v == NULL || idx > (uint64_t)v->len || (uint64_t)v->len - idx < 2u) return val_bool(ev, false);
    v->data[idx] = (uint32_t)(av->as.integer & 0xffffffffu);
    v->data[idx + 1u] = (uint32_t)(bv->as.integer & 0xffffffffu);
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.replace_u32_2")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.replace_u32_2"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *av = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *bv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || iv == NULL || av == NULL || bv == NULL ||
        hv->type->kind != ANL_SEM_INT || iv->type->kind != ANL_SEM_INT ||
        av->type->kind != ANL_SEM_INT || bv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.replace_u32_2 requires handle, index, values"); return NULL;
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    uint64_t idx = iv->as.integer;
    if (v == NULL || idx > (uint64_t)v->len || (uint64_t)v->len - idx < 2u) {
      return val_i64(ev, 0);
    }
    uint64_t old = (uint64_t)v->data[idx] | ((uint64_t)v->data[idx + 1u] << 32);
    v->data[idx] = (uint32_t)(av->as.integer & 0xffffffffu);
    v->data[idx + 1u] = (uint32_t)(bv->as.integer & 0xffffffffu);
    return val_i64(ev, (int64_t)old);
  }
  if (atom_is(head, "vec.write_u32_5")) {
    if (len != 8) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.write_u32_5"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || iv == NULL || hv->type->kind != ANL_SEM_INT || iv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.write_u32_5 requires handle and index"); return NULL;
    }
    uint32_t vals[5];
    for (size_t k = 0; k < 5; ++k) {
      anl_eval_value *vv = frame_temp(ev, frame, items[3 + k], items[3 + k]);
      if (vv == NULL || vv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.write_u32_5 requires u32 values"); return NULL; }
      vals[k] = (uint32_t)(vv->as.integer & 0xffffffffu);
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v == NULL) return val_bool(ev, false);
    uint64_t idx = iv->as.integer;
    if (idx > (uint64_t)-1 - 5u) return val_bool(ev, false);
    uint64_t need = idx + 5u;
    if (need > v->cap) {
      size_t nc = v->cap ? v->cap : 4u;
      while (nc < need) {
        if (nc > ((size_t)-1 / 2u) / sizeof(uint32_t)) { nc = (size_t)need; break; }
        nc *= 2u;
      }
      if (nc < need) nc = (size_t)need;
      if (nc > (size_t)-1 / sizeof(uint32_t)) return val_bool(ev, false);
      uint32_t *nd = (uint32_t *)realloc(v->data, nc * sizeof(uint32_t));
      if (nd == NULL) return val_bool(ev, false);
      v->data = nd; v->cap = nc;
    }
    for (size_t k = 0; k < 5; ++k) v->data[(size_t)idx + k] = vals[k];
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.exchange_u32_2")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.exchange_u32_2"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *av = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *bv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || iv == NULL || av == NULL || bv == NULL ||
        hv->type->kind != ANL_SEM_INT || iv->type->kind != ANL_SEM_INT ||
        av->type->kind != ANL_SEM_INT || bv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.exchange_u32_2 requires handle, index, values"); return NULL;
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    uint64_t idx = iv->as.integer;
    if (v == NULL || idx > (uint64_t)v->cap || (uint64_t)v->cap - idx < 2u) return val_i64(ev, 0);
    uint64_t old = (uint64_t)v->data[idx] | ((uint64_t)v->data[idx + 1u] << 32);
    v->data[idx] = (uint32_t)(av->as.integer & 0xffffffffu);
    v->data[idx + 1u] = (uint32_t)(bv->as.integer & 0xffffffffu);
    return val_i64(ev, (int64_t)old);
  }
  if (atom_is(head, "vec.set_len_u32")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.set_len_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *lv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || lv == NULL || hv->type->kind != ANL_SEM_INT || lv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.set_len_u32 requires handle and length"); return NULL;
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    uint64_t nl = lv->as.integer;
    if (v == NULL || nl > (uint64_t)v->cap) return val_bool(ev, false);
    v->len = (size_t)nl;
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.append_u32_4")) {
    if (len != 6) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.append_u32_4"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.append_u32_4 requires handle"); return NULL; }
    uint32_t vals[4];
    for (size_t k = 0; k < 4; ++k) {
      anl_eval_value *vv = frame_temp(ev, frame, items[2 + k], items[2 + k]);
      if (vv == NULL || vv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.append_u32_4 requires u32 values"); return NULL; }
      vals[k] = (uint32_t)(vv->as.integer & 0xffffffffu);
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v == NULL) return val_bool(ev, false);
    if (v->len > (size_t)-1 - 4u) return val_bool(ev, false);
    size_t need = v->len + 4u;
    if (need > v->cap) {
      size_t nc = v->cap;
      if (nc > (size_t)-1 / 2u) return val_bool(ev, false);
      while (nc < need) {
        if (nc > ((size_t)-1 / 2u) / sizeof(uint32_t)) { nc = need; break; }
        nc *= 2u;
      }
      if (nc < need) nc = need;
      if (nc > (size_t)-1 / sizeof(uint32_t)) return val_bool(ev, false);
      uint32_t *nd = (uint32_t *)realloc(v->data, nc * sizeof(uint32_t));
      if (nd == NULL) return val_bool(ev, false);
      v->data = nd; v->cap = nc;
    }
    for (size_t k = 0; k < 4; ++k) v->data[v->len + k] = vals[k];
    v->len += 4u;
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.slice_to_string_u32")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.slice_to_string_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *stv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *lnv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || stv == NULL || lnv == NULL ||
        hv->type->kind != ANL_SEM_INT || stv->type->kind != ANL_SEM_INT ||
        lnv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.slice_to_string_u32 requires handle, u64, u64");
      return NULL;
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    size_t n = v != NULL ? v->len : 0u;
    size_t start = (size_t)stv->as.integer;
    size_t take = (size_t)lnv->as.integer;
    if (start > n) start = n;
    if (take > n - start) take = n - start;
    char *buf = (char *)ev_alloc(ev, take > 0u ? take : 1u, 1);
    if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    for (size_t i = 0; i < take; ++i)
      buf[i] = (char)(v->data[start + i] & 0xffu);
    return val_string(ev, buf, take);
  }
  if (atom_is(head, "vec.get_u32")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.get_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *fv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || iv == NULL || fv == NULL) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.get_u32"); return NULL; }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    uint64_t i = iv->as.integer;
    if (v == NULL || i >= (uint64_t)v->len) return val_u32(ev, (uint32_t)(fv->as.integer & 0xffffffffu));
    return val_u32(ev, v->data[i]);
  }
  if (atom_is(head, "vec.set_u32")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.set_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *vv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || iv == NULL || vv == NULL) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.set_u32"); return NULL; }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    uint64_t i = iv->as.integer;
    if (v == NULL || i >= (uint64_t)v->len) return val_bool(ev, false);
    v->data[i] = (uint32_t)(vv->as.integer & 0xffffffffu);
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.get_u32_unchecked")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.get_u32_unchecked"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || iv == NULL || hv->type->kind != ANL_SEM_INT ||
        iv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.get_u32_unchecked requires handle and index");
      return NULL;
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    const uint64_t i = iv->as.integer;
    if (v == NULL || i >= (uint64_t)v->len) return val_u32(ev, 0u);
    return val_u32(ev, v->data[(size_t)i]);
  }
  if (atom_is(head, "vec.set_u32_unchecked")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.set_u32_unchecked"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *vv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || iv == NULL || vv == NULL ||
        hv->type->kind != ANL_SEM_INT || iv->type->kind != ANL_SEM_INT ||
        vv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.set_u32_unchecked requires handle, index, value");
      return NULL;
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    const uint64_t i = iv->as.integer;
    if (v == NULL || i >= (uint64_t)v->len) return val_bool(ev, false);
    v->data[(size_t)i] = (uint32_t)(vv->as.integer & 0xffffffffu);
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.append_u32_unchecked")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.append_u32_unchecked"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *vv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || vv == NULL || hv->type->kind != ANL_SEM_INT ||
        vv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.append_u32_unchecked requires handle and value");
      return NULL;
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v == NULL) return val_bool(ev, false);
    if (v->len >= v->cap) return val_bool(ev, false);
    v->data[v->len++] = (uint32_t)(vv->as.integer & 0xffffffffu);
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.append_u32_4_unchecked") ||
      atom_is(head, "vec.append_u32_5_unchecked")) {
    const bool is5 = atom_is(head, "vec.append_u32_5_unchecked");
    const size_t count = is5 ? 5u : 4u;
    if (len != count + 2u) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.append_u32_unchecked");
      return NULL;
    }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.append_u32_unchecked requires handle");
      return NULL;
    }
    uint32_t vals[5];
    for (size_t k = 0; k < count; ++k) {
      anl_eval_value *vv = frame_temp(ev, frame, items[2 + k], items[2 + k]);
      if (vv == NULL || vv->type->kind != ANL_SEM_INT) {
        ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.append_u32_unchecked requires u32 values");
        return NULL;
      }
      vals[k] = (uint32_t)(vv->as.integer & 0xffffffffu);
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v == NULL) return val_bool(ev, false);
    if (v->len > (size_t)-1 - count || v->len + count > v->cap)
      return val_bool(ev, false);
    for (size_t k = 0; k < count; ++k) v->data[v->len + k] = vals[k];
    v->len += count;
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.pop_u32")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.pop_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.pop_u32 requires handle"); return NULL; }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v == NULL || v->len == 0) return val_u32(ev, 0);
    v->len--;
    return val_u32(ev, v->data[v->len]);
  }
  if (atom_is(head, "vec.clear_u32")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.clear_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.clear_u32 requires handle"); return NULL; }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v != NULL) v->len = 0;
    return val_unit(ev);
  }
  if (atom_is(head, "vec.reserve_u32")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.reserve_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *cv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || cv == NULL) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.reserve_u32"); return NULL; }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    size_t want = (size_t)cv->as.integer;
    if (v == NULL) return val_bool(ev, false);
    if (want <= v->cap) return val_bool(ev, true);
    if (want > (size_t)-1 / sizeof(uint32_t)) return val_bool(ev, false);
    uint32_t *nd = (uint32_t *)realloc(v->data, want * sizeof(uint32_t));
    if (nd == NULL) return val_bool(ev, false);
    v->data = nd; v->cap = want;
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.swap_u32")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.swap_u32"); return NULL; }
    anl_eval_value *av = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *bv = frame_temp(ev, frame, items[2], items[2]);
    if (av == NULL || bv == NULL || av->type->kind != ANL_SEM_INT || bv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.swap_u32 requires handles"); return NULL; }
    eval_vec_u32 *a = (eval_vec_u32 *)(intptr_t)raw_signed(av->as.integer, 64);
    eval_vec_u32 *b = (eval_vec_u32 *)(intptr_t)raw_signed(bv->as.integer, 64);
    if (a == NULL || b == NULL) return val_bool(ev, false);
    eval_vec_u32 tmp = *a; *a = *b; *b = tmp;
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.capacity_u32")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.capacity_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.capacity_u32 requires handle"); return NULL; }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    return val_u64(ev, v ? (uint64_t)v->cap : 0u);
  }
  if (atom_is(head, "vec.shrink_u32")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.shrink_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.shrink_u32 requires handle"); return NULL; }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v == NULL) return val_bool(ev, false);
    size_t want = v->len > 4u ? v->len : 4u;
    if (want >= v->cap) return val_bool(ev, true);
    uint32_t *nd = (uint32_t *)realloc(v->data, want * sizeof(uint32_t));
    if (nd == NULL) return val_bool(ev, false);
    v->data = nd; v->cap = want;
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.copy_within_u32")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.copy_within_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *dv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *sv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *nv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || dv == NULL || sv == NULL || nv == NULL ||
        hv->type->kind != ANL_SEM_INT || dv->type->kind != ANL_SEM_INT ||
        sv->type->kind != ANL_SEM_INT || nv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.copy_within_u32 requires handle, dst, src, n"); return NULL;
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v == NULL) return val_bool(ev, false);
    const uint64_t dst = dv->as.integer;
    const uint64_t src = sv->as.integer;
    const uint64_t n = nv->as.integer;
    const uint64_t vlen = (uint64_t)v->len;
    if (src > vlen || dst > vlen || n > vlen - src || n > vlen - dst)
      return val_bool(ev, false);
    if (n > 0u) {
      memmove(v->data + (size_t)dst, v->data + (size_t)src,
              (size_t)n * sizeof(uint32_t));
    }
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.fill_u32")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.fill_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *dv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *vv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *nv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || dv == NULL || vv == NULL || nv == NULL ||
        hv->type->kind != ANL_SEM_INT || dv->type->kind != ANL_SEM_INT ||
        vv->type->kind != ANL_SEM_INT || nv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.fill_u32 requires handle, dst, value, n"); return NULL;
    }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v == NULL) return val_bool(ev, false);
    const uint64_t dst = dv->as.integer;
    const uint64_t n = nv->as.integer;
    const uint64_t vlen = (uint64_t)v->len;
    if (dst > vlen || n > vlen - dst) return val_bool(ev, false);
    const uint32_t val = (uint32_t)(vv->as.integer & 0xffffffffu);
    for (uint64_t i = 0; i < n; ++i) v->data[(size_t)(dst + i)] = val;
    return val_bool(ev, true);
  }
  if (atom_is(head, "vec.to_string_u32")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.to_string_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.to_string_u32 requires handle"); return NULL; }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    size_t n = v != NULL ? v->len : 0u;
    char *buf = (char *)ev_alloc(ev, n > 0u ? n : 1u, 1);
    if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    for (size_t i = 0; i < n; ++i) buf[i] = (char)(v->data[i] & 0xffu);
    return val_string(ev, buf, n);
  }
  if (atom_is(head, "vec.free_u32")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid vec.free_u32"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "vec.free_u32 requires handle"); return NULL; }
    eval_vec_u32 *v = (eval_vec_u32 *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (v != NULL) {
      eval_backing_detach(ev, v, true);
      free(v->data);
      free(v);
    }
    return val_unit(ev);
  }
  if (atom_is(head, "process.run")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid process.run"); return NULL; }
    anl_eval_value *cv = frame_temp(ev, frame, items[1], items[1]);
    if (cv == NULL || cv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "process.run requires string"); return NULL; }
    char *cmd = eval_cstr(ev, cv->as.string_value.data, cv->as.string_value.len);
    if (cmd == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    int rc = system(cmd);
    int64_t code = -1;
#ifdef _WIN32
    if (rc >= 0) code = rc;
#else
    if (rc >= 0 && ((rc & 0x7f) == 0)) code = (rc >> 8) & 0xff;
#endif
    return val_i64(ev, code);
  }
  if (atom_is(head, "process.pid")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid process.pid"); return NULL; }
    return val_u64(ev, (uint64_t)getpid());
  }
  if (atom_is(head, "process.cwd")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid process.cwd"); return NULL; }
    char buf[4096];
    if (getcwd(buf, sizeof(buf)) == NULL) return val_string(ev, "", 0);
    size_t n = strlen(buf);
    char *out = (char *)ev_alloc(ev, n > 0u ? n : 1u, 1);
    if (out == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (n > 0u) memcpy(out, buf, n);
    return val_string(ev, out, n);
  }
  if (atom_is(head, "process.chdir")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid process.chdir"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    if (pv == NULL || pv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "process.chdir requires string"); return NULL; }
    long rc = anl_process_chdir(pv->as.string_value.data, (long)pv->as.string_value.len);
    return val_bool(ev, rc != 0);
  }
  if (atom_is(head, "process.spawn_argv")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid process.spawn_argv"); return NULL; }
    anl_eval_value *av = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *mv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *tv = frame_temp(ev, frame, items[4], items[4]);
    if (av == NULL || iv == NULL || mv == NULL || tv == NULL ||
        av->type->kind != ANL_SEM_STRING || iv->type->kind != ANL_SEM_STRING ||
        mv->type->kind != ANL_SEM_INT || tv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "process.spawn_argv requires string, string, u64, i64"); return NULL;
    }
    uint64_t max_out = mv->as.integer;
    int64_t timeout = raw_signed(tv->as.integer, 64);
    unsigned long timeout_ms = timeout > 0 ? (unsigned long)timeout : 0ul;
    long h = anl_process_capture(av->as.string_value.data, (long)av->as.string_value.len,
                                 iv->as.string_value.data, (long)iv->as.string_value.len,
                                 (unsigned long)max_out, timeout_ms);
    return val_i64(ev, (int64_t)h);
  }
  if (atom_is(head, "process.result_error") || atom_is(head, "process.result_exit_code") ||
      atom_is(head, "process.result_signal") || atom_is(head, "process.result_free")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid process result operation"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "process result operation requires handle"); return NULL; }
    long h = (long)raw_signed(hv->as.integer, 64);
    if (atom_is(head, "process.result_error")) return val_i64(ev, (int64_t)anl_process_result_error(h));
    if (atom_is(head, "process.result_exit_code")) return val_i64(ev, (int64_t)anl_process_result_exit_code(h));
    if (atom_is(head, "process.result_signal")) return val_i64(ev, (int64_t)anl_process_result_signal(h));
    return val_bool(ev, anl_process_result_free(h) != 0);
  }
  if (atom_is(head, "process.result_stdout") || atom_is(head, "process.result_stderr")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid process result string"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "process result string requires handle"); return NULL; }
    long h = (long)raw_signed(hv->as.integer, 64);
    long which = atom_is(head, "process.result_stdout") ? 0l : 1l;
    int64_t n = 0;
    char *buf = anl_process_result_string(h, which, &n);
    if (buf == NULL || n <= 0) {
      if (buf != NULL) anl_process_free_buf(buf);
      return val_string(ev, "", 0);
    }
    char *copy = (char *)ev_alloc(ev, (size_t)n, 1);
    if (copy == NULL) { anl_process_free_buf(buf); ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    memcpy(copy, buf, (size_t)n);
    anl_process_free_buf(buf);
    return val_string(ev, copy, (size_t)n);
  }
  if (atom_is(head, "process.spawn_child")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid process.spawn_child"); return NULL; }
    anl_eval_value *av = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *wv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *evv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *mv = frame_temp(ev, frame, items[4], items[4]);
    if (av == NULL || wv == NULL || evv == NULL || mv == NULL ||
        av->type->kind != ANL_SEM_STRING || wv->type->kind != ANL_SEM_STRING ||
        evv->type->kind != ANL_SEM_STRING || mv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "process.spawn_child requires string, string, string, i64");
      return NULL;
    }
    int64_t mode = raw_signed(mv->as.integer, 64);
    int64_t h = anl_process_spawn_child(av->as.string_value.data, (int64_t)av->as.string_value.len,
                                        wv->as.string_value.data, (int64_t)wv->as.string_value.len,
                                        evv->as.string_value.data, (int64_t)evv->as.string_value.len,
                                        mode);
    return val_i64(ev, h);
  }
  if (atom_is(head, "process.child_info") || atom_is(head, "process.child_wait") ||
      atom_is(head, "process.kill_pid") || atom_is(head, "process.signal_set")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid process child/signal op"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL || a->type->kind != ANL_SEM_INT ||
        b->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "process child/signal op requires i64, i64");
      return NULL;
    }
    int64_t x = raw_signed(a->as.integer, 64);
    int64_t y = raw_signed(b->as.integer, 64);
    if (atom_is(head, "process.child_info")) return val_i64(ev, anl_process_child_info(x, y));
    if (atom_is(head, "process.child_wait")) return val_i64(ev, anl_process_child_wait(x, y));
    if (atom_is(head, "process.kill_pid")) return val_i64(ev, anl_process_kill_pid(x, y));
    return val_i64(ev, anl_process_signal_set(x, y));
  }
  if (atom_is(head, "process.child_close_io")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid process.child_close_io"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL || a->type->kind != ANL_SEM_INT ||
        b->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "process.child_close_io requires i64, i64");
      return NULL;
    }
    long h = (long)raw_signed(a->as.integer, 64);
    long which = (long)raw_signed(b->as.integer, 64);
    return val_bool(ev, anl_process_child_close_io(h, which) != 0);
  }
  if (atom_is(head, "process.child_free")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid process.child_free"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    if (a == NULL || a->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "process.child_free requires i64");
      return NULL;
    }
    long h = (long)raw_signed(a->as.integer, 64);
    return val_bool(ev, anl_process_child_free(h) != 0);
  }
  if (atom_is(head, "process.child_write")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid process.child_write"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *dv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *tv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || dv == NULL || tv == NULL ||
        hv->type->kind != ANL_SEM_INT || dv->type->kind != ANL_SEM_STRING ||
        tv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "process.child_write requires i64, string, i64");
      return NULL;
    }
    int64_t h = raw_signed(hv->as.integer, 64);
    int64_t tout = raw_signed(tv->as.integer, 64);
    return val_i64(ev, anl_process_child_write(h, dv->as.string_value.data,
                                               (int64_t)dv->as.string_value.len, tout));
  }
  if (atom_is(head, "bit.popcount_u32") || atom_is(head, "bit.clz_u32") || atom_is(head, "bit.ctz_u32")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bit intrinsic"); return NULL; }
    anl_eval_value *nv = frame_temp(ev, frame, items[1], items[1]);
    if (nv == NULL || nv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bit intrinsic requires u32"); return NULL; }
    uint32_t x = (uint32_t)(nv->as.integer & 0xffffffffu);
    uint32_t r = atom_is(head, "bit.popcount_u32") ? (uint32_t)__builtin_popcount(x) :
                 atom_is(head, "bit.clz_u32") ? (x ? (uint32_t)__builtin_clz(x) : (uint32_t)32) :
                                                (x ? (uint32_t)__builtin_ctz(x) : (uint32_t)32);
    return val_u32(ev, r);
  }
  if (atom_is(head, "bit.popcount_u64") || atom_is(head, "bit.clz_u64") || atom_is(head, "bit.ctz_u64")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid bit intrinsic"); return NULL; }
    anl_eval_value *nv = frame_temp(ev, frame, items[1], items[1]);
    if (nv == NULL || nv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "bit intrinsic requires u64"); return NULL; }
    uint64_t x = nv->as.integer;
    uint64_t r = atom_is(head, "bit.popcount_u64") ? (uint64_t)__builtin_popcountll(x) :
                 atom_is(head, "bit.clz_u64") ? (x ? (uint64_t)__builtin_clzll(x) : (uint64_t)64) :
                                                (x ? (uint64_t)__builtin_ctzll(x) : (uint64_t)64);
    return val_u64(ev, r);
  }
  if (atom_is(head, "coro.new")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid coro.new"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
    if (sv == NULL || nv == NULL || sv->type->kind != ANL_SEM_INT || nv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "coro.new requires i64 and u32"); return NULL; }
    void *h = anl_coro_new((long)raw_signed(sv->as.integer, 64), (long)(nv->as.integer & 0xffffffffu));
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "coro.new_typed")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid coro.new_typed"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *dv = frame_temp(ev, frame, items[3], items[3]);
    if (sv == NULL || nv == NULL || dv == NULL ||
        sv->type->kind != ANL_SEM_INT || nv->type->kind != ANL_SEM_INT ||
        dv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "coro.new_typed requires i64 state, u32 slots and string type descriptor");
      return NULL;
    }
    void *h = anl_coro_new_typed(
        (int64_t)raw_signed(sv->as.integer, 64),
        (int64_t)(nv->as.integer & 0xffffffffu),
        (const uint8_t *)dv->as.string_value.data,
        (int64_t)dv->as.string_value.len);
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "coro.free") || atom_is(head, "coro.set_state") || atom_is(head, "coro.set_done")) {
    if ((atom_is(head, "coro.free") && len != 2) || (!atom_is(head, "coro.free") && len != 3)) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid coro statement"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "coro statement requires handle"); return NULL; }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (atom_is(head, "coro.free")) anl_coro_free(h);
    else {
      anl_eval_value *vv = frame_temp(ev, frame, items[2], items[2]);
      if (vv == NULL) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "coro setter missing value"); return NULL; }
      if (atom_is(head, "coro.set_state")) anl_coro_set_state(h, (long)raw_signed(vv->as.integer, 64));
      else anl_coro_set_done(h, vv->as.boolean ? 1 : 0);
    }
    return val_unit(ev);
  }
  if (atom_is(head, "coro.state") || atom_is(head, "coro.done")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid coro query"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "coro query requires handle"); return NULL; }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    if (atom_is(head, "coro.done")) return val_bool(ev, anl_coro_get_done(h) != 0);
    return val_i64(ev, (int64_t)anl_coro_get_state(h));
  }
  if (atom_is(head, "coro.slot_get") || atom_is(head, "coro.slot_set")) {
    const bool setop = atom_is(head, "coro.slot_set");
    if (len != (setop ? 4u : 3u)) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid coro slot op"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || iv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "coro slot op requires handle and index"); return NULL; }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    long idx = (long)(iv->as.integer & 0xffffffffu);
    if (setop) {
      anl_eval_value *vv = frame_temp(ev, frame, items[3], items[3]);
      if (vv == NULL || vv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "coro.slot_set requires i64 value"); return NULL; }
      return val_bool(ev, anl_coro_slot_set(h, idx, (long)raw_signed(vv->as.integer, 64)) != 0);
    }
    return val_i64(ev, (int64_t)anl_coro_slot_get(h, idx));
  }
  if (atom_is(head, "coro.slot_get_typed") || atom_is(head, "coro.slot_set_typed")) {
    const bool setop = atom_is(head, "coro.slot_set_typed");
    if (len != (setop ? 5u : 4u)) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid coro typed slot op");
      return NULL;
    }
    int code = eval_coro_type_code(items[3]);
    anl_sem_type *slot_type = NULL;
    const bool is_string = atom_is(items[3], "string");
    if (code < 0 && !is_string) {
      ev_fail(ev, items[3], ANL_DIAG_TYPE_INVALID,
              "coro typed slots require a Copy scalar type");
      return NULL;
    }
    if (!eval_resolve_type(ev, items[3], &slot_type)) return NULL;
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || iv == NULL || hv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "coro typed slot op requires handle and index");
      return NULL;
    }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    long idx = (long)(iv->as.integer & 0xffffffffu);
    if (is_string) {
      if (setop) {
        anl_eval_value *vv = frame_temp(ev, frame, items[4], items[4]);
        if (vv == NULL) return NULL;
        if (vv->type->kind != ANL_SEM_STRING) {
          ev_fail(ev, items[4], ANL_DIAG_TYPE_MISMATCH,
                  "coro.slot_set_typed value type mismatch");
          return NULL;
        }
        int64_t ok = anl_coro_slot_set_string(
            h, idx, vv->as.string_value.data, (int64_t)vv->as.string_value.len);
        return val_bool(ev, ok != 0);
      }
      anl_coro_string s = anl_coro_slot_get_string(h, idx);
      return val_string(ev, s.data != NULL ? s.data : "", (size_t)s.len);
    }
    if (setop) {
      anl_eval_value *vv = frame_temp(ev, frame, items[4], items[4]);
      if (vv == NULL) return NULL;
      bool match = slot_type->kind == ANL_SEM_BOOL
                       ? vv->type->kind == ANL_SEM_BOOL
                       : slot_type->kind == ANL_SEM_FLOAT
                             ? (vv->type->kind == ANL_SEM_FLOAT &&
                                vv->type->bits == slot_type->bits)
                             : (vv->type->kind == ANL_SEM_INT &&
                                vv->type->bits == slot_type->bits &&
                                vv->type->is_signed == slot_type->is_signed);
      if (!match) {
        ev_fail(ev, items[4], ANL_DIAG_TYPE_MISMATCH,
                "coro.slot_set_typed value type mismatch");
        return NULL;
      }
      uint64_t raw = 0;
      if (vv->type->kind == ANL_SEM_BOOL) {
        raw = vv->as.boolean ? 1u : 0u;
      } else if (slot_type->kind == ANL_SEM_FLOAT) {
        if (slot_type->bits == 32u) {
          raw = (uint64_t)vv->f32_bits;
        } else {
          double d = vv->as.floating;
          memcpy(&raw, &d, sizeof(raw));
        }
      } else {
        raw = vv->as.integer;
      }
      return val_bool(ev, anl_coro_slot_set_typed(h, idx, code, raw) != 0);
    }
    uint64_t raw = anl_coro_slot_get_typed(h, idx, code);
    if (slot_type->kind == ANL_SEM_BOOL)
      return val_bool(ev, raw != 0u);
    if (slot_type->kind == ANL_SEM_FLOAT) {
      if (slot_type->bits == 32u)
        return val_float32_bits(ev, slot_type, (uint32_t)raw);
      double d = 0.0;
      memcpy(&d, &raw, sizeof(d));
      return val_float(ev, slot_type, d);
    }
    return val_int(ev, slot_type, raw);
  }
  if (atom_is(head, "coro.slot_type") || atom_is(head, "coro.slot_width") ||
      atom_is(head, "coro.slot_align") || atom_is(head, "coro.slot_offset")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid coro slot layout query"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *iv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || iv == NULL || hv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "coro slot layout query requires handle and index");
      return NULL;
    }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    int64_t idx = (int64_t)(iv->as.integer & 0xffffffffu);
    if (atom_is(head, "coro.slot_offset"))
      return val_u64(ev, (uint64_t)anl_coro_slot_offset(h, idx));
    int64_t r = atom_is(head, "coro.slot_type") ? anl_coro_slot_type(h, idx)
              : atom_is(head, "coro.slot_width") ? anl_coro_slot_width(h, idx)
                                                 : anl_coro_slot_align(h, idx);
    return val_u32(ev, (uint32_t)r);
  }
  if (atom_is(head, "coro.data_offset") || atom_is(head, "coro.data_size")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid coro layout query"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "coro layout query requires handle");
      return NULL;
    }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    return val_u64(ev, (uint64_t)(atom_is(head, "coro.data_offset")
                                    ? anl_coro_data_offset(h)
                                    : anl_coro_data_size(h)));
  }
  if (atom_is(head, "async.timer_new")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid async.timer_new"); return NULL; }
    anl_eval_value *av = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *bv = frame_temp(ev, frame, items[2], items[2]);
    if (av == NULL || bv == NULL || av->type->kind != ANL_SEM_INT || bv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "async.timer_new requires i64 args"); return NULL; }
    void *h = anl_timer_new((long)raw_signed(av->as.integer, 64), (long)raw_signed(bv->as.integer, 64));
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "async.timer_read")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid async.timer_read"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "async.timer_read requires handle"); return NULL; }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    return val_i64(ev, (int64_t)anl_timer_read(h));
  }
  if (atom_is(head, "async.timer_fd")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid async.timer_fd"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "async.timer_fd requires handle"); return NULL; }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    return val_i64(ev, (int64_t)anl_timer_handle_fd(h));
  }
  if (atom_is(head, "async.timer_close")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid async.timer_close"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "async.timer_close requires handle"); return NULL; }
    anl_timer_close((void *)(intptr_t)raw_signed(hv->as.integer, 64));
    return val_unit(ev);
  }
  if (atom_is(head, "async.new")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid async.new"); return NULL; }
    return val_i64(ev, (int64_t)(intptr_t)anl_async_new());
  }
  if (atom_is(head, "async.add") || atom_is(head, "async.remove") ||
      atom_is(head, "async.wait") || atom_is(head, "async.ready_handle") || atom_is(head, "async.ready_events")) {
    if ((atom_is(head, "async.add") && len != 4) ||
        (!atom_is(head, "async.add") && len != 3)) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid async op"); return NULL; }
    anl_eval_value *lv = frame_temp(ev, frame, items[1], items[1]);
    if (lv == NULL || lv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "async op requires loop handle"); return NULL; }
    void *loop = (void *)(intptr_t)raw_signed(lv->as.integer, 64);
    if (atom_is(head, "async.add")) {
      anl_eval_value *hv = frame_temp(ev, frame, items[2], items[2]);
      anl_eval_value *evv = frame_temp(ev, frame, items[3], items[3]);
      if (hv == NULL || evv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "async.add requires handles and events"); return NULL; }
      long ok = anl_async_add(loop, (void *)(intptr_t)raw_signed(hv->as.integer, 64), (long)(evv->as.integer & 0xffffffffu));
      return val_bool(ev, ok != 0);
    }
    anl_eval_value *xv = frame_temp(ev, frame, items[2], items[2]);
    if (xv == NULL || xv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "async op requires i64 arg"); return NULL; }
    long x = (long)raw_signed(xv->as.integer, 64);
    if (atom_is(head, "async.remove")) return val_bool(ev, anl_async_remove(loop, (void *)(intptr_t)x) != 0);
    if (atom_is(head, "async.wait")) return val_i64(ev, (int64_t)anl_async_wait(loop, x));
    if (atom_is(head, "async.ready_handle")) return val_i64(ev, (int64_t)anl_async_ready_handle(loop, x));
    return val_u32(ev, (uint32_t)anl_async_ready_events(loop, x));
  }
  if (atom_is(head, "async.close")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid async.close"); return NULL; }
    anl_eval_value *lv = frame_temp(ev, frame, items[1], items[1]);
    if (lv == NULL || lv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "async.close requires handle"); return NULL; }
    anl_async_close((void *)(intptr_t)raw_signed(lv->as.integer, 64));
    return val_unit(ev);
  }
  if (atom_is(head, "async.wake_new")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid async.wake_new"); return NULL; }
    anl_eval_value *lv = frame_temp(ev, frame, items[1], items[1]);
    if (lv == NULL || lv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "async.wake_new requires loop handle"); return NULL; }
    void *wh = anl_async_wake_new((void *)(intptr_t)raw_signed(lv->as.integer, 64));
    return val_i64(ev, (int64_t)(intptr_t)wh);
  }
  if (atom_is(head, "async.wake") || atom_is(head, "async.stop") ||
      atom_is(head, "async.stopped") || atom_is(head, "async.wake_close")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid async wake op"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "async wake op requires handle"); return NULL; }
    void *wh = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    int64_t r = atom_is(head, "async.wake") ? anl_async_wake(wh)
              : atom_is(head, "async.stop") ? anl_async_stop(wh)
              : atom_is(head, "async.stopped") ? anl_async_stopped(wh)
              : anl_async_wake_close(wh);
    return val_bool(ev, r != 0);
  }
  if (atom_is(head, "file.chmod")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file.chmod"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *mv = frame_temp(ev, frame, items[2], items[2]);
    if (pv == NULL || mv == NULL || pv->type->kind != ANL_SEM_STRING || mv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file.chmod requires path and mode"); return NULL; }
    long r = anl_fs_chmod(pv->as.string_value.data, (long)pv->as.string_value.len, (long)(mv->as.integer & 0xffffffffu));
    return val_bool(ev, r != 0);
  }
  if (atom_is(head, "file.symlink")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file.symlink"); return NULL; }
    anl_eval_value *tv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    if (tv == NULL || pv == NULL || tv->type->kind != ANL_SEM_STRING || pv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file.symlink requires strings"); return NULL; }
    long r = anl_fs_symlink(tv->as.string_value.data, (long)tv->as.string_value.len, pv->as.string_value.data, (long)pv->as.string_value.len);
    return val_bool(ev, r != 0);
  }
  if (atom_is(head, "file.walk_or")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file.walk_or"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *dv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *evv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *fv = frame_temp(ev, frame, items[4], items[4]);
    if (pv == NULL || dv == NULL || evv == NULL || fv == NULL || pv->type->kind != ANL_SEM_STRING || fv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file.walk_or requires path, depth, entries, fallback"); return NULL; }
    int64_t outlen = -1;
    char *res = anl_fs_walk(pv->as.string_value.data, (long)pv->as.string_value.len, (long)(dv->as.integer & 0xffffffffu), (long)(evv->as.integer & 0xffffffffu), &outlen);
    const char *src = (const char *)res;
    size_t olen = res && outlen >= 0 ? (size_t)outlen : fv->as.string_value.len;
    if (!res || outlen < 0) src = fv->as.string_value.data;
    char *copy = (char *)ev_alloc(ev, olen > 0u ? olen : 1u, 1);
    if (copy == NULL) { if (res) anl_fs_free(res); ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (olen > 0u) memcpy(copy, src, olen);
    if (res) anl_fs_free(res);
    return val_string(ev, copy, olen);
  }
  if (atom_is(head, "file.kind") || atom_is(head, "file.mtime") || atom_is(head, "file.mode")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file metadata op"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    if (pv == NULL || pv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file metadata op requires string"); return NULL; }
    long r = atom_is(head, "file.kind") ? anl_fs_kind(pv->as.string_value.data, (long)pv->as.string_value.len) :
             atom_is(head, "file.mtime") ? anl_fs_mtime(pv->as.string_value.data, (long)pv->as.string_value.len) :
             anl_fs_mode(pv->as.string_value.data, (long)pv->as.string_value.len);
    return val_i64(ev, (int64_t)r);
  }
  if (atom_is(head, "file.list_dir_or") || atom_is(head, "file.realpath_or")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file path query"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
    if (pv == NULL || fv == NULL || pv->type->kind != ANL_SEM_STRING || fv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file path query requires strings"); return NULL; }
    int64_t outlen = -1;
    char *res = atom_is(head, "file.list_dir_or")
      ? anl_fs_list_dir(pv->as.string_value.data, (long)pv->as.string_value.len, &outlen)
      : anl_fs_realpath(pv->as.string_value.data, (long)pv->as.string_value.len, &outlen);
    const char *fsrc = res;
    size_t fslen = res && outlen >= 0 ? (size_t)outlen : fv->as.string_value.len;
    if (!res || outlen < 0) fsrc = fv->as.string_value.data;
    char *copy = (char *)ev_alloc(ev, fslen > 0u ? fslen : 1u, 1);
    if (copy == NULL) { if (res) anl_fs_free(res); ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (fslen > 0u) memcpy(copy, fsrc, fslen);
    if (res) anl_fs_free(res);
    return val_string(ev, copy, fslen);
  }
  if (atom_is(head, "net.udp_bind")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.udp_bind"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || pv == NULL || hv->type->kind != ANL_SEM_STRING || pv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.udp_bind requires string and u32"); return NULL; }
    void *h = anl_net_udp_bind(hv->as.string_value.data, (long)hv->as.string_value.len, (long)(pv->as.integer & 0xffffffffu));
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "net.udp_send_last")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.udp_send_last"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *dv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *tv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || dv == NULL || tv == NULL || hv->type->kind != ANL_SEM_INT || dv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.udp_send_last requires handle, string, timeout"); return NULL; }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    (void)tv;
    long n = anl_net_udp_send_last(h, (const unsigned char *)dv->as.string_value.data, (long)dv->as.string_value.len);
    return val_i64(ev, (int64_t)n);
  }
  if (atom_is(head, "net.udp_recvfrom_or")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.udp_recvfrom_or"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *mv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *tv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *fv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || mv == NULL || tv == NULL || fv == NULL || hv->type->kind != ANL_SEM_INT || fv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.udp_recvfrom_or requires handle, max_len, timeout, fallback"); return NULL; }
    uint64_t maxlen = mv->as.integer;
    char *out = NULL; size_t outlen = 0; int ok = 0;
    if (maxlen <= 1048576u) {
      size_t l = (size_t)maxlen;
      char *buf = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
      if (buf != NULL) {
        void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
        long n = anl_net_udp_recvfrom(h, (unsigned char *)buf, (long)l, (long)raw_signed(tv->as.integer, 64));
        if (n >= 0) { out = buf; outlen = (size_t)n; ok = 1; }
      }
    }
    if (!ok) {
      size_t l = fv->as.string_value.len;
      char *copy = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
      if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
      if (l > 0u) memcpy(copy, fv->as.string_value.data, l);
      out = copy; outlen = l;
    }
    return val_string(ev, out, outlen);
  }
  if (atom_is(head, "net.udp_connect")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.udp_connect"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || pv == NULL || hv->type->kind != ANL_SEM_STRING || pv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.udp_connect requires string and u32"); return NULL; }
    void *h = anl_net_udp_connect(hv->as.string_value.data, (long)hv->as.string_value.len, (long)(pv->as.integer & 0xffffffffu));
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "net.resolve_or")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.resolve_or"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || fv == NULL || hv->type->kind != ANL_SEM_STRING || fv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.resolve_or requires strings"); return NULL; }
    char buf[64];
    long n = anl_net_resolve(hv->as.string_value.data, (long)hv->as.string_value.len, buf, (long)sizeof(buf));
    size_t outlen = n > 0 ? (size_t)n : fv->as.string_value.len;
    const char *src = n > 0 ? buf : fv->as.string_value.data;
    char *copy = (char *)ev_alloc(ev, outlen > 0u ? outlen : 1u, 1);
    if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (outlen > 0u) memcpy(copy, src, outlen);
    return val_string(ev, copy, outlen);
  }
  if (atom_is(head, "net.unix_listen")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.unix_listen"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *bv = frame_temp(ev, frame, items[2], items[2]);
    if (pv == NULL || bv == NULL || pv->type->kind != ANL_SEM_STRING || bv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.unix_listen requires string and u32"); return NULL; }
    void *h = anl_net_unix_listen(pv->as.string_value.data, (long)pv->as.string_value.len, (long)(bv->as.integer & 0xffffffffu));
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "net.unix_connect")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.unix_connect"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *tv = frame_temp(ev, frame, items[2], items[2]);
    if (pv == NULL || tv == NULL || pv->type->kind != ANL_SEM_STRING || tv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.unix_connect requires string and i64"); return NULL; }
    void *h = anl_net_unix_connect(pv->as.string_value.data, (long)pv->as.string_value.len, (long)raw_signed(tv->as.integer, 64));
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "net.unix_accept")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.unix_accept"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *tv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || tv == NULL || hv->type->kind != ANL_SEM_INT || tv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.unix_accept requires handle and timeout"); return NULL; }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    void *r = anl_net_unix_accept(h, (long)raw_signed(tv->as.integer, 64));
    return val_i64(ev, (int64_t)(intptr_t)r);
  }
  if (atom_is(head, "net.unix_dgram_bind") || atom_is(head, "net.unix_dgram_connect")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net unix dgram endpoint op"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    if (pv == NULL || pv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net unix dgram endpoint op requires string path"); return NULL; }
    void *h = atom_is(head, "net.unix_dgram_bind")
      ? anl_net_unix_dgram_bind(pv->as.string_value.data, (long)pv->as.string_value.len)
      : anl_net_unix_dgram_connect(pv->as.string_value.data, (long)pv->as.string_value.len);
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "net.unix_dgram_send_to")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.unix_dgram_send_to"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *dv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *tv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || pv == NULL || dv == NULL || tv == NULL ||
        hv->type->kind != ANL_SEM_INT || pv->type->kind != ANL_SEM_STRING ||
        dv->type->kind != ANL_SEM_STRING || tv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.unix_dgram_send_to requires i64, string, string, i64"); return NULL;
    }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    long n = anl_net_unix_dgram_send_to(h, pv->as.string_value.data, (long)pv->as.string_value.len,
                                        (const unsigned char *)dv->as.string_value.data,
                                        (long)dv->as.string_value.len,
                                        (long)raw_signed(tv->as.integer, 64));
    return val_i64(ev, (int64_t)n);
  }
  if (atom_is(head, "tls.listen")) {
    if (len != 6) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.listen"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *bv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *cv = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *kv = frame_temp(ev, frame, items[5], items[5]);
    if (hv == NULL || pv == NULL || bv == NULL || cv == NULL || kv == NULL ||
        hv->type->kind != ANL_SEM_STRING || cv->type->kind != ANL_SEM_STRING || kv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.listen requires string, u32, u32, string, string"); return NULL;
    }
    void *h = anl_tls_listen(hv->as.string_value.data, (long)hv->as.string_value.len, (long)(pv->as.integer & 0xffffffffu),
                           (long)(bv->as.integer & 0xffffffffu), cv->as.string_value.data, (long)cv->as.string_value.len,
                           kv->as.string_value.data, (long)kv->as.string_value.len);
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "tls.accept")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.accept"); return NULL; }
    anl_eval_value *lv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *tv = frame_temp(ev, frame, items[2], items[2]);
    if (lv == NULL || tv == NULL || lv->type->kind != ANL_SEM_INT || tv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.accept requires i64"); return NULL; }
    void *h = anl_tls_accept((void *)(intptr_t)raw_signed(lv->as.integer, 64), (long)raw_signed(tv->as.integer, 64));
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "str.parse_f64_or")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid str.parse_f64_or"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
    if (sv == NULL || fv == NULL || sv->type->kind != ANL_SEM_STRING || fv->type->kind != ANL_SEM_FLOAT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "str.parse_f64_or requires string and f64"); return NULL; }
    double out = fv->as.floating;
    long ok = anl_parse_f64(sv->as.string_value.data, (long)sv->as.string_value.len, &out);
    return val_float(ev, rt_type_basic(ev, ANL_SEM_FLOAT, 64, false), ok ? out : fv->as.floating);
  }
  if (atom_is(head, "time.utc_part")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid time.utc_part"); return NULL; }
    anl_eval_value *tv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    if (tv == NULL || pv == NULL || tv->type->kind != ANL_SEM_INT || pv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "time.utc_part requires i64 and u32"); return NULL; }
    long r = anl_time_utc_part((long)raw_signed(tv->as.integer, 64), (long)(pv->as.integer & 0xffffffffu));
    return val_i64(ev, (int64_t)r);
  }
  if (atom_is(head, "time.iso8601_utc_or")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid time.iso8601_utc_or"); return NULL; }
    anl_eval_value *tv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
    if (tv == NULL || fv == NULL || tv->type->kind != ANL_SEM_INT || fv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "time.iso8601_utc_or requires i64 and string"); return NULL; }
    char buf[33];
    long n = anl_time_format_utc((long)raw_signed(tv->as.integer, 64), buf, (long)sizeof(buf));
    const char *src = fv->as.string_value.data;
    size_t slen = fv->as.string_value.len;
    if (n >= 0) { src = buf; slen = (size_t)n; }
    char *copy = (char *)ev_alloc(ev, slen > 0u ? slen : 1u, 1);
    if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (slen > 0u) memcpy(copy, src, slen);
    return val_string(ev, copy, slen);
  }
  if (atom_is(head, "time.local_offset_minutes")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid time.local_offset_minutes"); return NULL; }
    anl_eval_value *tv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
    if (tv == NULL || fv == NULL || tv->type->kind != ANL_SEM_INT || fv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "time.local_offset_minutes requires i64 and i64"); return NULL; }
    long r = anl_time_local_offset_minutes((long)raw_signed(tv->as.integer, 64),
                                           (long)raw_signed(fv->as.integer, 64));
    return val_i64(ev, (int64_t)r);
  }
  if (atom_is(head, "tls.connect")) {
    if (len != 6) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.connect"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *tv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *cv = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *vv = frame_temp(ev, frame, items[5], items[5]);
    if (hv == NULL || pv == NULL || tv == NULL || cv == NULL || vv == NULL ||
        hv->type->kind != ANL_SEM_STRING || cv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.connect requires string, u32, i64, string, bool"); return NULL; }
    void *h = anl_tls_connect(hv->as.string_value.data, (long)hv->as.string_value.len, (long)(pv->as.integer & 0xffffffffu), (long)raw_signed(tv->as.integer, 64), cv->as.string_value.data, (long)cv->as.string_value.len, vv->as.boolean ? 1 : 0);
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "tls.send")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.send"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *dv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *tv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || dv == NULL || tv == NULL || hv->type->kind != ANL_SEM_INT || dv->type->kind != ANL_SEM_STRING || tv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.send requires handle and string"); return NULL; }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    return val_i64(ev, (int64_t)anl_tls_send(h, (const unsigned char *)dv->as.string_value.data, (long)dv->as.string_value.len, (long)raw_signed(tv->as.integer, 64)));
  }
  if (atom_is(head, "tls.recv_or")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.recv_or"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *mv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *tv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *fv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || mv == NULL || tv == NULL || fv == NULL || hv->type->kind != ANL_SEM_INT || fv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.recv_or requires handle, max_len, timeout, fallback"); return NULL; }
    uint64_t maxlen = mv->as.integer;
    char *out = NULL; size_t outlen = 0; int ok = 0;
    if (maxlen <= 1048576u) {
      size_t l = (size_t)maxlen;
      char *buf = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
      if (buf != NULL) {
        void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
        long n = anl_tls_recv(h, (unsigned char *)buf, (long)l, (long)raw_signed(tv->as.integer, 64));
        if (n >= 0) { out = buf; outlen = (size_t)n; ok = 1; }
      }
    }
    if (!ok) {
      size_t l = fv->as.string_value.len;
      char *copy = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
      if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
      if (l > 0u) memcpy(copy, fv->as.string_value.data, l);
      out = copy; outlen = l;
    }
    return val_string(ev, out, outlen);
  }
  if (atom_is(head, "tls.close")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.close"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.close requires handle"); return NULL; }
    anl_tls_close((void *)(intptr_t)raw_signed(hv->as.integer, 64));
    return val_unit(ev);
  }
  if (atom_is(head, "tls.connect_ex")) {
    if (len != 7) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.connect_ex"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *tv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *cv = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *vv = frame_temp(ev, frame, items[5], items[5]);
    anl_eval_value *av = frame_temp(ev, frame, items[6], items[6]);
    if (hv == NULL || pv == NULL || tv == NULL || cv == NULL || vv == NULL || av == NULL ||
        hv->type->kind != ANL_SEM_STRING || cv->type->kind != ANL_SEM_STRING || av->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.connect_ex requires string, u32, i64, string, bool, string"); return NULL;
    }
    void *h = anl_tls_connect_alpn(hv->as.string_value.data, (long)hv->as.string_value.len,
                                  (long)(pv->as.integer & 0xffffffffu), (long)raw_signed(tv->as.integer, 64),
                                  cv->as.string_value.data, (long)cv->as.string_value.len,
                                  vv->as.boolean ? 1 : 0,
                                  av->as.string_value.data, (long)av->as.string_value.len);
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "tls.listen_alpn")) {
    if (len != 7) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.listen_alpn"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *bv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *cv = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *kv = frame_temp(ev, frame, items[5], items[5]);
    anl_eval_value *av = frame_temp(ev, frame, items[6], items[6]);
    if (hv == NULL || pv == NULL || bv == NULL || cv == NULL || kv == NULL || av == NULL ||
        hv->type->kind != ANL_SEM_STRING || cv->type->kind != ANL_SEM_STRING ||
        kv->type->kind != ANL_SEM_STRING || av->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.listen_alpn requires string, u32, u32, string, string, string"); return NULL;
    }
    void *h = anl_tls_listen_alpn(hv->as.string_value.data, (long)hv->as.string_value.len,
                                 (long)(pv->as.integer & 0xffffffffu), (long)(bv->as.integer & 0xffffffffu),
                                 cv->as.string_value.data, (long)cv->as.string_value.len,
                                 kv->as.string_value.data, (long)kv->as.string_value.len,
                                 av->as.string_value.data, (long)av->as.string_value.len);
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "tls.listen_add_sni") || atom_is(head, "tls.server_ctx_add_sni")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls server add_sni"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *hn = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *cv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *kv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || hn == NULL || cv == NULL || kv == NULL ||
        hv->type->kind != ANL_SEM_INT || hn->type->kind != ANL_SEM_STRING ||
        cv->type->kind != ANL_SEM_STRING || kv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls server add_sni requires handle, hostname, cert, key"); return NULL;
    }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    long rc = atom_is(head, "tls.listen_add_sni")
      ? anl_tls_listen_add_sni(h, hn->as.string_value.data, (long)hn->as.string_value.len,
                               cv->as.string_value.data, (long)cv->as.string_value.len,
                               kv->as.string_value.data, (long)kv->as.string_value.len)
      : anl_tls_mem_server_ctx_add_sni(h, hn->as.string_value.data, (long)hn->as.string_value.len,
                                       cv->as.string_value.data, (long)cv->as.string_value.len,
                                       kv->as.string_value.data, (long)kv->as.string_value.len);
    return val_i64(ev, (int64_t)rc);
  }
  if (atom_is(head, "tls.listen_set_client_ca") || atom_is(head, "tls.server_ctx_set_client_ca")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls server set_client_ca"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *cv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *rv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || cv == NULL || rv == NULL ||
        hv->type->kind != ANL_SEM_INT || cv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls server set_client_ca requires handle, ca_file, require"); return NULL;
    }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    long rc = atom_is(head, "tls.listen_set_client_ca")
      ? anl_tls_listen_set_client_ca(h, cv->as.string_value.data, (long)cv->as.string_value.len,
                                     rv->as.boolean ? 1 : 0)
      : anl_tls_mem_server_ctx_set_client_ca(h, cv->as.string_value.data, (long)cv->as.string_value.len,
                                             rv->as.boolean ? 1 : 0);
    return val_i64(ev, (int64_t)rc);
  }
  if (atom_is(head, "tls.query_string")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.query_string"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *kv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *fv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *fb = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || kv == NULL || fv == NULL || fb == NULL ||
        hv->type->kind != ANL_SEM_INT || fb->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.query_string requires handle, kind, field, fallback"); return NULL;
    }
    char buf[16384];
    long n = anl_tls_query_string((void *)(intptr_t)raw_signed(hv->as.integer, 64),
                                  (long)(kv->as.integer & 0xffffffffu),
                                  (long)(fv->as.integer & 0xffffffffu),
                                  buf, (long)sizeof(buf));
    const char *src = fb->as.string_value.data;
    size_t slen = fb->as.string_value.len;
    if (n >= 0) { src = buf; slen = (size_t)n; }
    char *copy = (char *)ev_alloc(ev, slen > 0u ? slen : 1u, 1);
    if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (slen > 0u) memcpy(copy, src, slen);
    return val_string(ev, copy, slen);
  }
  if (atom_is(head, "tls.query_int")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.query_int"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *kv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *fv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *fb = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || kv == NULL || fv == NULL || fb == NULL ||
        hv->type->kind != ANL_SEM_INT || fb->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.query_int requires handle, kind, field, fallback"); return NULL;
    }
    long long out = 0;
    long ok = anl_tls_query_int((void *)(intptr_t)raw_signed(hv->as.integer, 64),
                                (long)(kv->as.integer & 0xffffffffu),
                                (long)(fv->as.integer & 0xffffffffu), &out);
    return val_i64(ev, ok ? (int64_t)out : (int64_t)raw_signed(fb->as.integer, 64));
  }
  if (atom_is(head, "tls.x509_parse")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.x509_parse"); return NULL; }
    anl_eval_value *dv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
    if (dv == NULL || fv == NULL || dv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.x509_parse requires string and u32"); return NULL;
    }
    void *h = anl_tls_x509_parse((const unsigned char *)dv->as.string_value.data,
                                 (long)dv->as.string_value.len,
                                 (long)(fv->as.integer & 0xffffffffu));
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "tls.x509_free")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.x509_free"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.x509_free requires handle"); return NULL; }
    anl_tls_x509_free((void *)(intptr_t)raw_signed(hv->as.integer, 64));
    return val_unit(ev);
  }
  if (atom_is(head, "tls.x509_verify")) {
    if (len != 7) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.x509_verify"); return NULL; }
    anl_eval_value *lv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *lf = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *cv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *cf = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *hv = frame_temp(ev, frame, items[5], items[5]);
    anl_eval_value *tv = frame_temp(ev, frame, items[6], items[6]);
    if (lv == NULL || lf == NULL || cv == NULL || cf == NULL || hv == NULL || tv == NULL ||
        lv->type->kind != ANL_SEM_STRING || cv->type->kind != ANL_SEM_STRING || hv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.x509_verify requires string, u32, string, u32, string, i64"); return NULL;
    }
    long rc = anl_tls_x509_verify((const unsigned char *)lv->as.string_value.data, (long)lv->as.string_value.len,
                                  (long)(lf->as.integer & 0xffffffffu),
                                  (const unsigned char *)cv->as.string_value.data, (long)cv->as.string_value.len,
                                  (long)(cf->as.integer & 0xffffffffu),
                                  hv->as.string_value.data, (long)hv->as.string_value.len,
                                  (long)raw_signed(tv->as.integer, 64));
    return val_i64(ev, (int64_t)rc);
  }
  if (atom_is(head, "tls.last_error")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.last_error"); return NULL; }
    return val_i64(ev, (int64_t)anl_tls_last_error());
  }
  if (atom_is(head, "tls.connect_session")) {
    if (len != 8) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.connect_session"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *tv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *cv = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *vv = frame_temp(ev, frame, items[5], items[5]);
    anl_eval_value *av = frame_temp(ev, frame, items[6], items[6]);
    anl_eval_value *tick = frame_temp(ev, frame, items[7], items[7]);
    if (hv == NULL || pv == NULL || tv == NULL || cv == NULL || vv == NULL || av == NULL || tick == NULL ||
        hv->type->kind != ANL_SEM_STRING || cv->type->kind != ANL_SEM_STRING ||
        av->type->kind != ANL_SEM_STRING || tick->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.connect_session requires string, u32, i64, string, bool, string, string"); return NULL;
    }
    void *h = anl_tls_connect_session(hv->as.string_value.data, (long)hv->as.string_value.len,
                                      (long)(pv->as.integer & 0xffffffffu), (long)raw_signed(tv->as.integer, 64),
                                      cv->as.string_value.data, (long)cv->as.string_value.len,
                                      vv->as.boolean ? 1 : 0,
                                      av->as.string_value.data, (long)av->as.string_value.len,
                                      (const unsigned char *)tick->as.string_value.data,
                                      (long)tick->as.string_value.len);
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "tls.client_new")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.client_new"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *cv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *vv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *av = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || cv == NULL || vv == NULL || av == NULL ||
        hv->type->kind != ANL_SEM_STRING || cv->type->kind != ANL_SEM_STRING ||
        av->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.client_new requires string, string, bool, string"); return NULL;
    }
    void *h = anl_tls_mem_client_new(hv->as.string_value.data, (long)hv->as.string_value.len,
                                     cv->as.string_value.data, (long)cv->as.string_value.len,
                                     vv->as.boolean ? 1 : 0,
                                     av->as.string_value.data, (long)av->as.string_value.len);
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "tls.server_ctx_new")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.server_ctx_new"); return NULL; }
    anl_eval_value *cv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *kv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *av = frame_temp(ev, frame, items[3], items[3]);
    if (cv == NULL || kv == NULL || av == NULL ||
        cv->type->kind != ANL_SEM_STRING || kv->type->kind != ANL_SEM_STRING ||
        av->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.server_ctx_new requires strings"); return NULL;
    }
    void *h = anl_tls_mem_server_ctx_new(cv->as.string_value.data, (long)cv->as.string_value.len,
                                         kv->as.string_value.data, (long)kv->as.string_value.len,
                                         av->as.string_value.data, (long)av->as.string_value.len);
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "tls.server_ctx_free")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.server_ctx_free"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.server_ctx_free requires handle"); return NULL; }
    anl_tls_mem_server_ctx_free((void *)(intptr_t)raw_signed(hv->as.integer, 64));
    return val_unit(ev);
  }
  if (atom_is(head, "tls.server_new")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.server_new"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.server_new requires handle"); return NULL; }
    void *h = anl_tls_mem_server_new((void *)(intptr_t)raw_signed(hv->as.integer, 64));
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "tls.handshake_step") || atom_is(head, "tls.read_step") || atom_is(head, "tls.write_step")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls step"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *dv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || dv == NULL || hv->type->kind != ANL_SEM_INT || dv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls step requires i64 and string"); return NULL;
    }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    const unsigned char *in = (const unsigned char *)dv->as.string_value.data;
    int64_t inlen = (int64_t)dv->as.string_value.len;
    int64_t outlen = 0;
    unsigned char *buf;
    if (atom_is(head, "tls.handshake_step")) buf = anl_tls_mem_step(h, in, inlen, &outlen);
    else if (atom_is(head, "tls.read_step")) buf = anl_tls_mem_read_step(h, in, inlen, &outlen);
    else buf = anl_tls_mem_write_step(h, in, inlen, &outlen);
    return val_tls_runtime_buf(ev, form, buf, outlen);
  }
  if (atom_is(head, "tls.take_out")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.take_out"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.take_out requires handle"); return NULL; }
    int64_t outlen = 0;
    unsigned char *buf = anl_tls_mem_take_out((void *)(intptr_t)raw_signed(hv->as.integer, 64), &outlen);
    return val_tls_runtime_buf(ev, form, buf, outlen);
  }
  if (atom_is(head, "tls.handshake_done")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.handshake_done"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.handshake_done requires handle"); return NULL; }
    long r = anl_tls_mem_handshake_done((void *)(intptr_t)raw_signed(hv->as.integer, 64));
    return val_i64(ev, (int64_t)r);
  }
  if (atom_is(head, "tls.set_deadline")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.set_deadline"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *tv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || tv == NULL || hv->type->kind != ANL_SEM_INT || tv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.set_deadline requires i64 and i64"); return NULL;
    }
    long r = anl_tls_mem_set_deadline((void *)(intptr_t)raw_signed(hv->as.integer, 64),
                                      (long)raw_signed(tv->as.integer, 64));
    return val_i64(ev, (int64_t)r);
  }
  if (atom_is(head, "tls.deadline_remaining")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.deadline_remaining"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.deadline_remaining requires handle"); return NULL; }
    long r = anl_tls_mem_deadline_remaining((void *)(intptr_t)raw_signed(hv->as.integer, 64));
    return val_i64(ev, (int64_t)r);
  }
  if (atom_is(head, "tls.session_ticket")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.session_ticket"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.session_ticket requires handle"); return NULL; }
    int64_t outlen = 0;
    unsigned char *buf = anl_tls_session_ticket((void *)(intptr_t)raw_signed(hv->as.integer, 64), &outlen);
    return val_tls_runtime_buf(ev, form, buf, outlen);
  }
  if (atom_is(head, "tls.session_set")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid tls.session_set"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *tv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || tv == NULL || hv->type->kind != ANL_SEM_INT || tv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "tls.session_set requires i64 and string"); return NULL;
    }
    long r = anl_tls_session_set((void *)(intptr_t)raw_signed(hv->as.integer, 64),
                                 (const unsigned char *)tv->as.string_value.data,
                                 (long)tv->as.string_value.len);
    return val_i64(ev, (int64_t)r);
  }
  if (atom_is(head, "math.sin") || atom_is(head, "math.cos") || atom_is(head, "math.tan") ||
      atom_is(head, "math.exp") || atom_is(head, "math.log") || atom_is(head, "math.log10")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid math op"); return NULL; }
    anl_eval_value *xv = frame_temp(ev, frame, items[1], items[1]);
    if (xv == NULL || xv->type->kind != ANL_SEM_FLOAT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "math op requires f64"); return NULL; }
    double x = xv->as.floating, r = 0.0;
    if (atom_is(head, "math.sin")) r = sin(x);
    else if (atom_is(head, "math.cos")) r = cos(x);
    else if (atom_is(head, "math.tan")) r = tan(x);
    else if (atom_is(head, "math.exp")) r = exp(x);
    else if (atom_is(head, "math.log")) r = log(x);
    else r = log10(x);
    return val_float(ev, rt_type_basic(ev, ANL_SEM_FLOAT, 64, false), r);
  }
  if (atom_is(head, "math.atan2") || atom_is(head, "math.pow")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid math binary op"); return NULL; }
    anl_eval_value *xv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *yv = frame_temp(ev, frame, items[2], items[2]);
    if (xv == NULL || yv == NULL || xv->type->kind != ANL_SEM_FLOAT || yv->type->kind != ANL_SEM_FLOAT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "math binary op requires f64"); return NULL; }
    double r = atom_is(head, "math.atan2") ? atan2(xv->as.floating, yv->as.floating) : pow(xv->as.floating, yv->as.floating);
    return val_float(ev, rt_type_basic(ev, ANL_SEM_FLOAT, 64, false), r);
  }
  if (atom_is(head, "net.tcp_connect") || atom_is(head, "net.tcp_listen")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net endpoint op"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *tv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || pv == NULL || tv == NULL || hv->type->kind != ANL_SEM_STRING || pv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net endpoint op requires string host and integer args"); return NULL;
    }
    long port = (long)(pv->as.integer & 0xffffffffu);
    long arg3 = atom_is(head, "net.tcp_listen") ? (long)(tv->as.integer & 0xffffffffu) : (long)raw_signed(tv->as.integer, 64);
    void *h = atom_is(head, "net.tcp_listen")
      ? anl_net_tcp_listen(hv->as.string_value.data, (long)hv->as.string_value.len, port, arg3)
      : anl_net_tcp_connect(hv->as.string_value.data, (long)hv->as.string_value.len, port, arg3);
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "net.tcp_accept")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.tcp_accept"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *tv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || tv == NULL || hv->type->kind != ANL_SEM_INT || tv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.tcp_accept requires handle and timeout"); return NULL; }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    void *r = anl_net_tcp_accept(h, (long)raw_signed(tv->as.integer, 64));
    return val_i64(ev, (int64_t)(intptr_t)r);
  }
  if (atom_is(head, "net.local_port")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.local_port"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.local_port requires handle"); return NULL; }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    return val_i64(ev, (int64_t)anl_net_local_port(h));
  }
  if (atom_is(head, "net.fd")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.fd"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.fd requires handle"); return NULL; }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    return val_i64(ev, (int64_t)anl_net_handle_fd(h));
  }
  if (atom_is(head, "net.wrap_fd")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.wrap_fd"); return NULL; }
    anl_eval_value *fv = frame_temp(ev, frame, items[1], items[1]);
    if (fv == NULL || fv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.wrap_fd requires fd"); return NULL; }
    void *h = anl_net_wrap_fd(raw_signed(fv->as.integer, 64));
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "net.send")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.send"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *dv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *tv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || dv == NULL || tv == NULL || hv->type->kind != ANL_SEM_INT || dv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.send requires handle, string, timeout"); return NULL; }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    long n = anl_net_send(h, (const unsigned char *)dv->as.string_value.data, (long)dv->as.string_value.len, (long)raw_signed(tv->as.integer, 64));
    return val_i64(ev, (int64_t)n);
  }
  if (atom_is(head, "net.recv_or")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.recv_or"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *mv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *tv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *fv = frame_temp(ev, frame, items[4], items[4]);
    if (hv == NULL || mv == NULL || tv == NULL || fv == NULL || hv->type->kind != ANL_SEM_INT || fv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.recv_or requires handle, max_len, timeout, fallback"); return NULL; }
    uint64_t maxlen = mv->as.integer;
    char *out = NULL;
    size_t outlen = 0;
    int ok = 0;
    if (maxlen <= 1048576u) {
      size_t l = (size_t)maxlen;
      char *buf = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
      if (buf != NULL) {
        void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
        long n = anl_net_recv(h, (unsigned char *)buf, (long)l, (long)raw_signed(tv->as.integer, 64));
        if (n >= 0) { out = buf; outlen = (size_t)n; ok = 1; }
      }
    }
    if (!ok) {
      size_t l = fv->as.string_value.len;
      char *copy = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
      if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
      if (l > 0u) memcpy(copy, fv->as.string_value.data, l);
      out = copy; outlen = l;
    }
    return val_string(ev, out, outlen);
  }
  if (atom_is(head, "net.wait_read") || atom_is(head, "net.wait_write")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.wait"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *tv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || tv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.wait requires handle and timeout"); return NULL; }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    return val_bool(ev, anl_net_wait(h, (long)raw_signed(tv->as.integer, 64), atom_is(head, "net.wait_write") ? 1 : 0) != 0);
  }
  if (atom_is(head, "net.close")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid net.close"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "net.close requires handle"); return NULL; }
    anl_net_close((void *)(intptr_t)raw_signed(hv->as.integer, 64));
    return val_unit(ev);
  }
  if (atom_is(head, "backend.name")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid backend.name"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    if (pv == NULL || pv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "backend.name requires string"); return NULL; }
    char buf[64];
    long n = anl_backend_name_copy(pv->as.string_value.data, (long)pv->as.string_value.len, buf, (long)sizeof(buf));
    if (n < 0) n = 0;
    char *copy = (char *)ev_alloc(ev, (size_t)n > 0u ? (size_t)n : 1u, 1);
    if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (n > 0) memcpy(copy, buf, (size_t)n);
    return val_string(ev, copy, (size_t)n);
  }
  if (atom_is(head, "backend.is")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid backend.is"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
    if (pv == NULL || nv == NULL || pv->type->kind != ANL_SEM_STRING || nv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "backend.is requires strings"); return NULL; }
    long ok = anl_backend_is(pv->as.string_value.data, (long)pv->as.string_value.len, nv->as.string_value.data, (long)nv->as.string_value.len);
    return val_bool(ev, ok != 0);
  }
  if (atom_is(head, "crypto.pbkdf2_sha256_hex_or")) {
    if (len != 6) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid crypto.pbkdf2_sha256_hex_or"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *sv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *iv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *ov = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *fv = frame_temp(ev, frame, items[5], items[5]);
    if (pv == NULL || sv == NULL || iv == NULL || ov == NULL || fv == NULL ||
        pv->type->kind != ANL_SEM_STRING || sv->type->kind != ANL_SEM_STRING || fv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto.pbkdf2_sha256_hex_or requires strings and u32 args"); return NULL;
    }
    char hex[129];
    long rc = anl_crypto_pbkdf2_sha256_hex((const unsigned char *)pv->as.string_value.data, (long)pv->as.string_value.len,
                                          (const unsigned char *)sv->as.string_value.data, (long)sv->as.string_value.len,
                                          (long)(iv->as.integer & 0xffffffffu), (long)(ov->as.integer & 0xffffffffu), hex);
    if (rc) {
      size_t hlen = (size_t)((ov->as.integer & 0xffffffffu) * 2u);
      char *copy = (char *)ev_alloc(ev, hlen > 0u ? hlen : 1u, 1);
      if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
      if (hlen > 0u) memcpy(copy, hex, hlen);
      return val_string(ev, copy, hlen);
    }
    size_t l = fv->as.string_value.len;
    char *copy = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
    if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (l > 0u) memcpy(copy, fv->as.string_value.data, l);
    return val_string(ev, copy, l);
  }
  if (atom_is(head, "crypto.aes_gcm_encrypt_or") || atom_is(head, "crypto.aes_gcm_decrypt_or") ||
      atom_is(head, "crypto.chacha20_poly1305_encrypt_or") || atom_is(head, "crypto.chacha20_poly1305_decrypt_or")) {
    if (len != 6) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid crypto aead op"); return NULL; }
    anl_eval_value *kv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *dv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *av = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *fv = frame_temp(ev, frame, items[5], items[5]);
    if (kv == NULL || nv == NULL || dv == NULL || av == NULL || fv == NULL ||
        kv->type->kind != ANL_SEM_STRING || nv->type->kind != ANL_SEM_STRING || dv->type->kind != ANL_SEM_STRING || av->type->kind != ANL_SEM_STRING || fv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto aead requires strings"); return NULL;
    }
    const unsigned char *kp = (const unsigned char *)kv->as.string_value.data;
    long kl = (long)kv->as.string_value.len;
    const unsigned char *np = (const unsigned char *)nv->as.string_value.data;
    long nl = (long)nv->as.string_value.len;
    const unsigned char *dp = (const unsigned char *)dv->as.string_value.data;
    long dl = (long)dv->as.string_value.len;
    const unsigned char *ap = (const unsigned char *)av->as.string_value.data;
    long al = (long)av->as.string_value.len;
    int64_t outlen = -1;
    unsigned char *res;
    if (atom_is(head, "crypto.aes_gcm_encrypt_or"))
      res = anl_crypto_aes_gcm_encrypt(kp, kl, np, nl, dp, dl, ap, al, &outlen);
    else if (atom_is(head, "crypto.aes_gcm_decrypt_or"))
      res = anl_crypto_aes_gcm_decrypt(kp, kl, np, nl, dp, dl, ap, al, &outlen);
    else if (atom_is(head, "crypto.chacha20_poly1305_encrypt_or"))
      res = anl_crypto_chacha20_poly1305_encrypt(kp, kl, np, nl, dp, dl, ap, al, &outlen);
    else
      res = anl_crypto_chacha20_poly1305_decrypt(kp, kl, np, nl, dp, dl, ap, al, &outlen);
    const char *src = (const char *)res;
    size_t olen = res && outlen >= 0 ? (size_t)outlen : fv->as.string_value.len;
    if (!res || outlen < 0) src = fv->as.string_value.data;
    char *copy = (char *)ev_alloc(ev, olen > 0u ? olen : 1u, 1);
    if (copy == NULL) { if (res) anl_crypto_free(res); ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (olen > 0u) memcpy(copy, src, olen);
    if (res) anl_crypto_free(res);
    return val_string(ev, copy, olen);
  }
  if (atom_is(head, "crypto.sha512_hex_or") || atom_is(head, "crypto.sha384_hex_or") || atom_is(head, "crypto.hmac_sha512_hex_or")) {
    const bool is_hmac = atom_is(head, "crypto.hmac_sha512_hex_or");
    const size_t flen = is_hmac ? 4u : 3u;
    if (len != flen) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid crypto op"); return NULL; }
    anl_eval_value *fb = frame_temp(ev, frame, items[len - 1u], items[len - 1u]);
    if (fb == NULL || fb->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto op requires string fallback"); return NULL; }
    char hex[129];
    int ok = 0;
    if (is_hmac) {
      anl_eval_value *kv = frame_temp(ev, frame, items[1], items[1]);
      anl_eval_value *mv = frame_temp(ev, frame, items[2], items[2]);
      if (kv == NULL || mv == NULL || kv->type->kind != ANL_SEM_STRING || mv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto hmac requires strings"); return NULL; }
      ok = anl_crypto_hmac_sha512_hex((const unsigned char *)kv->as.string_value.data, (long)kv->as.string_value.len,
                                     (const unsigned char *)mv->as.string_value.data, (long)mv->as.string_value.len, hex) != 0;
    } else {
      anl_eval_value *dv = frame_temp(ev, frame, items[1], items[1]);
      if (dv == NULL || dv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto digest requires string"); return NULL; }
      ok = atom_is(head, "crypto.sha512_hex_or")
        ? (anl_crypto_sha512_hex((const unsigned char *)dv->as.string_value.data, (long)dv->as.string_value.len, hex) != 0)
        : (anl_crypto_sha384_hex((const unsigned char *)dv->as.string_value.data, (long)dv->as.string_value.len, hex) != 0);
    }
    size_t hlen = atom_is(head, "crypto.sha384_hex_or") ? 96u : 128u;
    if (ok) {
      char *copy = (char *)ev_alloc(ev, hlen, 1);
      if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
      memcpy(copy, hex, hlen);
      return val_string(ev, copy, hlen);
    }
    size_t l = fb->as.string_value.len;
    char *copy = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
    if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (l > 0u) memcpy(copy, fb->as.string_value.data, l);
    return val_string(ev, copy, l);
  }
  if (atom_is(head, "crypto.sha256_hex_or") || atom_is(head, "crypto.hmac_sha256_hex_or") || atom_is(head, "crypto.random_bytes_or")) {
    if (atom_is(head, "crypto.sha256_hex_or") && len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid crypto op"); return NULL; }
    if (atom_is(head, "crypto.hmac_sha256_hex_or") && len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid crypto op"); return NULL; }
    if (atom_is(head, "crypto.random_bytes_or") && len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid crypto op"); return NULL; }
    anl_eval_value *fb = frame_temp(ev, frame, items[len - 1u], items[len - 1u]);
    if (fb == NULL || fb->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto op requires string fallback"); return NULL; }
    char hex[65];
    int ok = 0;
    if (atom_is(head, "crypto.sha256_hex_or")) {
      anl_eval_value *dv = frame_temp(ev, frame, items[1], items[1]);
      if (dv == NULL || dv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto op requires string"); return NULL; }
      ok = anl_crypto_sha256_hex((const unsigned char *)dv->as.string_value.data, (long)dv->as.string_value.len, hex) != 0;
    } else if (atom_is(head, "crypto.hmac_sha256_hex_or")) {
      anl_eval_value *kv = frame_temp(ev, frame, items[1], items[1]);
      anl_eval_value *mv = frame_temp(ev, frame, items[2], items[2]);
      if (kv == NULL || mv == NULL || kv->type->kind != ANL_SEM_STRING || mv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto op requires strings"); return NULL; }
      ok = anl_crypto_hmac_sha256_hex((const unsigned char *)kv->as.string_value.data, (long)kv->as.string_value.len,
                                      (const unsigned char *)mv->as.string_value.data, (long)mv->as.string_value.len, hex) != 0;
    } else {
      anl_eval_value *nv = frame_temp(ev, frame, items[1], items[1]);
      if (nv == NULL || nv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto.random requires u64 length"); return NULL; }
      uint64_t want = nv->as.integer;
      if (want <= 16u * 1024u * 1024u) {
        size_t l = (size_t)want;
        unsigned char *buf = (unsigned char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
        if (buf != NULL && anl_crypto_random(buf, (long)l) != 0) {
          if (l == 0u) { char *z = (char *)ev_alloc(ev, 1u, 1); if (z) z[0] = '\0'; return val_string(ev, z ? z : "", 0); }
          return val_string(ev, (char *)buf, l);
        }
      }
      ok = 0;
    }
    if (ok) {
      char *copy = (char *)ev_alloc(ev, 64u, 1);
      if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
      memcpy(copy, hex, 64u);
      return val_string(ev, copy, 64u);
    }
    size_t l = fb->as.string_value.len;
    char *copy = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
    if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (l > 0u) memcpy(copy, fb->as.string_value.data, l);
    return val_string(ev, copy, l);
  }
  if (atom_is(head, "crypto.sha1_hex_or") || atom_is(head, "crypto.hmac_sha1_hex_or")) {
    const bool is_hmac = atom_is(head, "crypto.hmac_sha1_hex_or");
    const size_t flen = is_hmac ? 4u : 3u;
    if (len != flen) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid crypto sha1 op"); return NULL; }
    anl_eval_value *fb = frame_temp(ev, frame, items[len - 1u], items[len - 1u]);
    if (fb == NULL || fb->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto sha1 op requires string fallback"); return NULL; }
    char hex[41];
    int ok = 0;
    if (is_hmac) {
      anl_eval_value *kv = frame_temp(ev, frame, items[1], items[1]);
      anl_eval_value *mv = frame_temp(ev, frame, items[2], items[2]);
      if (kv == NULL || mv == NULL || kv->type->kind != ANL_SEM_STRING || mv->type->kind != ANL_SEM_STRING) {
        ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto hmac sha1 requires strings"); return NULL;
      }
      ok = anl_crypto_hmac_sha1_hex((const unsigned char *)kv->as.string_value.data, (long)kv->as.string_value.len,
                                    (const unsigned char *)mv->as.string_value.data, (long)mv->as.string_value.len, hex) != 0;
    } else {
      anl_eval_value *dv = frame_temp(ev, frame, items[1], items[1]);
      if (dv == NULL || dv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto sha1 requires string"); return NULL; }
      ok = anl_crypto_sha1_hex((const unsigned char *)dv->as.string_value.data, (long)dv->as.string_value.len, hex) != 0;
    }
    if (ok) {
      char *copy = (char *)ev_alloc(ev, 40u, 1);
      if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
      memcpy(copy, hex, 40u);
      return val_string(ev, copy, 40u);
    }
    size_t l = fb->as.string_value.len;
    char *copy = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
    if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (l > 0u) memcpy(copy, fb->as.string_value.data, l);
    return val_string(ev, copy, l);
  }
  if (atom_is(head, "crypto.hkdf_sha256_or") || atom_is(head, "crypto.hkdf_sha512_or")) {
    if (len != 6) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid crypto hkdf op"); return NULL; }
    anl_eval_value *iv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *sv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *fv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *ov = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *fb = frame_temp(ev, frame, items[5], items[5]);
    if (iv == NULL || sv == NULL || fv == NULL || ov == NULL || fb == NULL ||
        iv->type->kind != ANL_SEM_STRING || sv->type->kind != ANL_SEM_STRING ||
        fv->type->kind != ANL_SEM_STRING || ov->type->kind != ANL_SEM_INT ||
        fb->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto hkdf op requires strings and u32 out_len"); return NULL;
    }
    long outlen = (long)(ov->as.integer & 0xffffffffu);
    unsigned char *res = atom_is(head, "crypto.hkdf_sha256_or")
      ? anl_crypto_hkdf_sha256((const unsigned char *)iv->as.string_value.data, (long)iv->as.string_value.len,
                               (const unsigned char *)sv->as.string_value.data, (long)sv->as.string_value.len,
                               (const unsigned char *)fv->as.string_value.data, (long)fv->as.string_value.len,
                               outlen)
      : anl_crypto_hkdf_sha512((const unsigned char *)iv->as.string_value.data, (long)iv->as.string_value.len,
                               (const unsigned char *)sv->as.string_value.data, (long)sv->as.string_value.len,
                               (const unsigned char *)fv->as.string_value.data, (long)fv->as.string_value.len,
                               outlen);
    if (res != NULL) {
      size_t n = (size_t)outlen;
      char *copy = (char *)ev_alloc(ev, n > 0u ? n : 1u, 1);
      if (copy == NULL) { anl_crypto_free(res); ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
      if (n > 0u) memcpy(copy, res, n);
      anl_crypto_zeroize(res, outlen);
      anl_crypto_free(res);
      return val_string(ev, copy, n);
    }
    size_t l = fb->as.string_value.len;
    char *copy = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
    if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (l > 0u) memcpy(copy, fb->as.string_value.data, l);
    return val_string(ev, copy, l);
  }
  if (atom_is(head, "crypto.ct_equal")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid crypto.ct_equal"); return NULL; }
    anl_eval_value *av = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *bv = frame_temp(ev, frame, items[2], items[2]);
    if (av == NULL || bv == NULL || av->type->kind != ANL_SEM_STRING || bv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto.ct_equal requires strings"); return NULL;
    }
    long eq = anl_crypto_ct_equal((const unsigned char *)av->as.string_value.data, (long)av->as.string_value.len,
                                  (const unsigned char *)bv->as.string_value.data, (long)bv->as.string_value.len);
    return val_bool(ev, eq != 0);
  }
  if (atom_is(head, "crypto.ed25519_keygen") || atom_is(head, "crypto.x25519_keygen")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid crypto keygen"); return NULL; }
    int64_t h = atom_is(head, "crypto.ed25519_keygen")
        ? anl_crypto_ed25519_keygen() : anl_crypto_x25519_keygen();
    return val_i64(ev, h);
  }
  if (atom_is(head, "crypto.ed25519_key_from_seed") || atom_is(head, "crypto.x25519_key_from_secret")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid crypto key import"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    if (sv == NULL || sv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto key import requires string"); return NULL;
    }
    int64_t h = atom_is(head, "crypto.ed25519_key_from_seed")
        ? anl_crypto_ed25519_key_from_seed((const unsigned char *)sv->as.string_value.data, (long)sv->as.string_value.len)
        : anl_crypto_x25519_key_from_secret((const unsigned char *)sv->as.string_value.data, (long)sv->as.string_value.len);
    return val_i64(ev, h);
  }
  if (atom_is(head, "crypto.ed25519_public_key_or") || atom_is(head, "crypto.x25519_public_key_or") ||
      atom_is(head, "crypto.ed25519_sign_or") || atom_is(head, "crypto.x25519_shared_secret_or")) {
    const bool is_sign = atom_is(head, "crypto.ed25519_sign_or");
    const bool is_shared = atom_is(head, "crypto.x25519_shared_secret_or");
    if (len != (is_sign || is_shared ? 4u : 3u)) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid crypto key op"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *mv = NULL;
    anl_eval_value *fb = NULL;
    if (is_sign || is_shared) {
      mv = frame_temp(ev, frame, items[2], items[2]);
      fb = frame_temp(ev, frame, items[3], items[3]);
    } else {
      fb = frame_temp(ev, frame, items[2], items[2]);
    }
    if (hv == NULL || fb == NULL || hv->type->kind != ANL_SEM_INT || fb->type->kind != ANL_SEM_STRING ||
        ((is_sign || is_shared) && (mv == NULL || mv->type->kind != ANL_SEM_STRING))) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto key op requires handle, string, fallback"); return NULL;
    }
    unsigned char out[64];
    long rc = 0;
    size_t olen = 0;
    if (atom_is(head, "crypto.ed25519_public_key_or")) {
      rc = anl_crypto_ed25519_public_key((int64_t)raw_signed(hv->as.integer, 64), out);
      olen = 32;
    } else if (atom_is(head, "crypto.x25519_public_key_or")) {
      rc = anl_crypto_x25519_public_key((int64_t)raw_signed(hv->as.integer, 64), out);
      olen = 32;
    } else if (is_sign) {
      rc = anl_crypto_ed25519_sign((int64_t)raw_signed(hv->as.integer, 64),
                                   (const unsigned char *)mv->as.string_value.data,
                                   (long)mv->as.string_value.len, out);
      olen = 64;
    } else {
      rc = anl_crypto_x25519_shared_secret((int64_t)raw_signed(hv->as.integer, 64),
                                           (const unsigned char *)mv->as.string_value.data,
                                           (long)mv->as.string_value.len, out);
      olen = 32;
    }
    if (rc != 0) {
      char *copy = (char *)ev_alloc(ev, olen, 1);
      if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
      memcpy(copy, out, olen);
      if (is_shared) anl_crypto_zeroize(out, (int64_t)sizeof(out));
      return val_string(ev, copy, olen);
    }
    if (is_shared) anl_crypto_zeroize(out, (int64_t)sizeof(out));
    size_t l = fb->as.string_value.len;
    char *copy = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
    if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (l > 0u) memcpy(copy, fb->as.string_value.data, l);
    return val_string(ev, copy, l);
  }
  if (atom_is(head, "crypto.ed25519_verify")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid crypto.ed25519_verify"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *mv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *sv = frame_temp(ev, frame, items[3], items[3]);
    if (pv == NULL || mv == NULL || sv == NULL ||
        pv->type->kind != ANL_SEM_STRING || mv->type->kind != ANL_SEM_STRING ||
        sv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto.ed25519_verify requires strings"); return NULL;
    }
    long ok = anl_crypto_ed25519_verify((const unsigned char *)pv->as.string_value.data,
                                        (long)pv->as.string_value.len,
                                        (const unsigned char *)mv->as.string_value.data,
                                        (long)mv->as.string_value.len,
                                        (const unsigned char *)sv->as.string_value.data,
                                        (long)sv->as.string_value.len);
    return val_bool(ev, ok != 0);
  }
  if (atom_is(head, "crypto.ed25519_free") || atom_is(head, "crypto.x25519_free")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid crypto key free"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "crypto key free requires handle"); return NULL;
    }
    int64_t h = (int64_t)raw_signed(hv->as.integer, 64);
    if (atom_is(head, "crypto.ed25519_free")) anl_crypto_ed25519_free(h);
    else anl_crypto_x25519_free(h);
    return val_unit(ev);
  }
  if (atom_is(head, "regex.compile")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid regex.compile"); return NULL; }
    anl_eval_value *sv = frame_temp(ev, frame, items[1], items[1]);
    if (sv == NULL || sv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "regex.compile requires string"); return NULL; }
    void *h = anl_regex_compile(sv->as.string_value.data, (long)sv->as.string_value.len);
    return val_i64(ev, (int64_t)(intptr_t)h);
  }
  if (atom_is(head, "regex.match")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid regex.match"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *sv = frame_temp(ev, frame, items[2], items[2]);
    if (hv == NULL || sv == NULL || hv->type->kind != ANL_SEM_INT || sv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "regex.match requires handle and string"); return NULL; }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    return val_bool(ev, anl_regex_match(h, sv->as.string_value.data, (long)sv->as.string_value.len) != 0);
  }
  if (atom_is(head, "regex.match_span")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid regex.match_span"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *sv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *pv = frame_temp(ev, frame, items[3], items[3]);
    if (hv == NULL || sv == NULL || pv == NULL ||
        hv->type->kind != ANL_SEM_INT || sv->type->kind != ANL_SEM_STRING ||
        pv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "regex.match_span requires handle, string, part");
      return NULL;
    }
    void *h = (void *)(intptr_t)raw_signed(hv->as.integer, 64);
    return val_i64(ev, anl_regex_match_span(h, sv->as.string_value.data,
                                            (long)sv->as.string_value.len,
                                            raw_signed(pv->as.integer, 64)));
  }
  if (atom_is(head, "regex.free")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid regex.free"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "regex.free requires handle"); return NULL; }
    anl_regex_free((void *)(intptr_t)raw_signed(hv->as.integer, 64));
    return val_unit(ev);
  }
  if (atom_is(head, "zlib.compress_or") || atom_is(head, "zlib.decompress_or") || atom_is(head, "zlib.gzip_compress_or") || atom_is(head, "zlib.gzip_decompress_or")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid zlib op"); return NULL; }
    anl_eval_value *dv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *pv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *fv = frame_temp(ev, frame, items[3], items[3]);
    if (dv == NULL || pv == NULL || fv == NULL || dv->type->kind != ANL_SEM_STRING || fv->type->kind != ANL_SEM_STRING || pv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "zlib op requires string data, int param, string fallback"); return NULL;
    }
    int64_t outlen = -1;
    unsigned char *out = NULL;
    if (atom_is(head, "zlib.compress_or") || atom_is(head, "zlib.gzip_compress_or")) {
      int64_t level = raw_signed(pv->as.integer, 64);
      if (atom_is(head, "zlib.gzip_compress_or"))
        out = anl_gzip_compress((const unsigned char *)dv->as.string_value.data, (long)dv->as.string_value.len, (long)level, &outlen);
      else
        out = anl_zlib_compress((const unsigned char *)dv->as.string_value.data, (long)dv->as.string_value.len, (long)level, &outlen);
    } else {
      uint64_t max_out = pv->as.integer;
      long mo = max_out > (uint64_t)INT64_MAX ? INT64_MAX : (long)max_out;
      if (atom_is(head, "zlib.gzip_decompress_or"))
        out = anl_gzip_decompress((const unsigned char *)dv->as.string_value.data, (long)dv->as.string_value.len, mo, &outlen);
      else
        out = anl_zlib_decompress((const unsigned char *)dv->as.string_value.data, (long)dv->as.string_value.len, mo, &outlen);
    }
    if (out == NULL || outlen < 0) {
      if (out) anl_zlib_free(out);
      size_t l = fv->as.string_value.len;
      char *copy = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
      if (copy == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
      if (l > 0u) memcpy(copy, fv->as.string_value.data, l);
      return val_string(ev, copy, l);
    }
    size_t l = (size_t)outlen;
    char *copy = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
    if (copy == NULL) { anl_zlib_free(out); ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (l > 0u) memcpy(copy, out, l);
    anl_zlib_free(out);
    return val_string(ev, copy, l);
  }
  if (atom_is(head, "time.unix_s")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid time.unix_s"); return NULL; }
    return val_i64(ev, (int64_t)time(NULL));
  }
  if (atom_is(head, "time.monotonic_ns")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid time.monotonic_ns"); return NULL; }
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return val_u64(ev, 0u);
    uint64_t ns = (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
    return val_u64(ev, ns);
  }
  if (atom_is(head, "time.sleep_ms")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid time.sleep_ms"); return NULL; }
    anl_eval_value *nv = frame_temp(ev, frame, items[1], items[1]);
    if (nv == NULL || nv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "time.sleep_ms requires u64"); return NULL; }
    uint64_t ms = nv->as.integer;
    struct timespec req;
    req.tv_sec = (time_t)(ms / 1000ull);
    req.tv_nsec = (long)((ms % 1000ull) * 1000000ull);
    nanosleep(&req, NULL);
    return val_unit(ev);
  }
  if (atom_is(head, "os.epoll_create") || atom_is(head, "os.eventfd_create") ||
      atom_is(head, "os.errno")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os op"); return NULL; }
    if (atom_is(head, "os.epoll_create")) return val_i64(ev, (int64_t)anl_os_epoll_create());
    if (atom_is(head, "os.eventfd_create")) return val_i64(ev, (int64_t)anl_os_eventfd_create());
    return val_i64(ev, (int64_t)anl_os_errno());
  }
  if (atom_is(head, "os.set_errno")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.set_errno"); return NULL; }
    anl_eval_value *vv = frame_temp(ev, frame, items[1], items[1]);
    if (vv == NULL || vv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.set_errno requires i64"); return NULL; }
    return val_i64(ev, (int64_t)anl_os_set_errno((long)raw_signed(vv->as.integer, 64)));
  }
  if (atom_is(head, "os.epoll_add") || atom_is(head, "os.epoll_mod")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.epoll_add/mod"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *c = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *d = frame_temp(ev, frame, items[4], items[4]);
    if (a == NULL || b == NULL || c == NULL || d == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT ||
        c->type->kind != ANL_SEM_INT || d->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.epoll_add/mod requires integers");
      return NULL;
    }
    long epfd = (long)raw_signed(a->as.integer, 64);
    long fd = (long)raw_signed(b->as.integer, 64);
    uint32_t events = (uint32_t)(c->as.integer & 0xffffffffu);
    uint64_t token = d->as.integer;
    int ok = atom_is(head, "os.epoll_add")
                 ? anl_os_epoll_add(epfd, fd, events, token)
                 : anl_os_epoll_mod(epfd, fd, events, token);
    return val_bool(ev, ok != 0);
  }
  if (atom_is(head, "os.epoll_del")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.epoll_del"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.epoll_del requires i64, i64");
      return NULL;
    }
    long epfd = (long)raw_signed(a->as.integer, 64);
    long fd = (long)raw_signed(b->as.integer, 64);
    return val_bool(ev, anl_os_epoll_del(epfd, fd) != 0);
  }
  if (atom_is(head, "os.epoll_wait")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.epoll_wait"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.epoll_wait requires i64, i64");
      return NULL;
    }
    long epfd = (long)raw_signed(a->as.integer, 64);
    long timeout_ms = (long)raw_signed(b->as.integer, 64);
    return val_i64(ev, (int64_t)anl_os_epoll_wait(epfd, timeout_ms));
  }
  if (atom_is(head, "os.epoll_event_token") || atom_is(head, "os.epoll_event_events")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.epoll_event_*"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    if (a == NULL || a->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.epoll_event_* requires u64");
      return NULL;
    }
    uint64_t index = a->as.integer;
    if (atom_is(head, "os.epoll_event_token")) return val_u64(ev, anl_os_epoll_event_token(index));
    return val_u32(ev, anl_os_epoll_event_events(index));
  }
  if (atom_is(head, "os.eventfd_signal")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.eventfd_signal"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.eventfd_signal requires i64, u64");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    return val_bool(ev, anl_os_eventfd_signal(fd, b->as.integer) != 0);
  }
  if (atom_is(head, "os.eventfd_drain")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.eventfd_drain"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    if (a == NULL || a->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.eventfd_drain requires i64");
      return NULL;
    }
    return val_u64(ev, anl_os_eventfd_drain((long)raw_signed(a->as.integer, 64)));
  }
  if (atom_is(head, "os.fd_close") || atom_is(head, "os.fd_set_nonblock")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os fd op"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    if (a == NULL || a->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os fd op requires i64");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    int ok = atom_is(head, "os.fd_close") ? anl_os_fd_close(fd)
                                          : anl_os_fd_set_nonblock(fd);
    return val_bool(ev, ok != 0);
  }
  if (atom_is(head, "os.read") || atom_is(head, "os.recv")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os read/recv"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os read/recv requires i64, u64");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint64_t maxlen = b->as.integer;
    if (maxlen > (uint64_t)16777216u) maxlen = (uint64_t)16777216u;
    size_t l = (size_t)maxlen;
    char *buf = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
    if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    long n = atom_is(head, "os.read")
                 ? anl_os_read(fd, buf, (long)l)
                 : anl_os_recv(fd, buf, (long)l);
    if (n <= 0) return val_string_keep_errno(ev, "", 0);
    return val_string_keep_errno(ev, buf, (size_t)n);
  }
  if (atom_is(head, "os.write") || atom_is(head, "os.send")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os write/send"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL || a->type->kind != ANL_SEM_INT ||
        b->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os write/send requires i64, string");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    long n = atom_is(head, "os.write")
                 ? anl_os_write(fd, b->as.string_value.data,
                                (long)b->as.string_value.len)
                 : anl_os_send(fd, b->as.string_value.data,
                               (long)b->as.string_value.len);
    return val_i64_keep_errno(ev, (int64_t)n);
  }
  if (atom_is(head, "os.read_into") || atom_is(head, "os.write_from") ||
      atom_is(head, "os.recv_into") || atom_is(head, "os.send_from") ||
      atom_is(head, "os.recvfrom_v4_into")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os zero-copy I/O"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *c = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *d = frame_temp(ev, frame, items[4], items[4]);
    if (a == NULL || b == NULL || c == NULL || d == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT ||
        c->type->kind != ANL_SEM_INT || d->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os zero-copy I/O requires i64 fd, i64 handle, u64 off, u64 len");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    eval_bytes *v = eval_bytes_find_live(ev, (intptr_t)raw_signed(b->as.integer, 64));
    if (v == NULL) {
      errno = EINVAL;
      return val_i64_keep_errno(ev, -1);
    }
    const uint64_t off = c->as.integer;
    const uint64_t nlen = d->as.integer;
    const uint64_t hlen = (uint64_t)v->len;
    if (off > hlen || nlen > hlen - off) {
      errno = EINVAL;
      return val_i64_keep_errno(ev, -1);
    }
    if (nlen == 0) return val_i64_keep_errno(ev, 0);
    unsigned char *buf = v->data + (size_t)off;
    long n;
    if (atom_is(head, "os.read_into"))
      n = anl_os_read_into(fd, buf, (long)nlen);
    else if (atom_is(head, "os.recv_into"))
      n = anl_os_recv_into(fd, buf, (long)nlen);
    else if (atom_is(head, "os.write_from"))
      n = anl_os_write(fd, buf, (long)nlen);
    else if (atom_is(head, "os.send_from"))
      n = anl_os_send(fd, buf, (long)nlen);
    else
      n = anl_os_recvfrom_v4(fd, buf, (long)nlen);
    return val_i64_keep_errno(ev, (int64_t)n);
  }
  if (atom_is(head, "os.file_open_read") || atom_is(head, "os.file_open_write") ||
      atom_is(head, "os.file_open_append")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os file open"); return NULL; }
    anl_eval_value *p = frame_temp(ev, frame, items[1], items[1]);
    if (p == NULL || p->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os file open requires string");
      return NULL;
    }
    const char *path = p->as.string_value.data;
    long plen = (long)p->as.string_value.len;
    long fd = atom_is(head, "os.file_open_read")
                  ? anl_os_file_open_read(path, plen)
                  : atom_is(head, "os.file_open_write")
                        ? anl_os_file_open_write(path, plen)
                        : anl_os_file_open_append(path, plen);
    return val_i64_keep_errno(ev, (int64_t)fd);
  }
  if (atom_is(head, "os.seek")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.seek"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *c = frame_temp(ev, frame, items[3], items[3]);
    if (a == NULL || b == NULL || c == NULL || a->type->kind != ANL_SEM_INT ||
        b->type->kind != ANL_SEM_INT || c->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.seek requires i64, i64, u32");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    long off = (long)raw_signed(b->as.integer, 64);
    uint32_t whence = (uint32_t)(c->as.integer & 0xffffffffu);
    return val_i64_keep_errno(ev, (int64_t)anl_os_seek(fd, off, whence));
  }
  if (atom_is(head, "os.socket_stream") || atom_is(head, "os.socket_dgram")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os socket op"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    if (a == NULL || a->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os socket op requires u32 domain");
      return NULL;
    }
    uint32_t domain = (uint32_t)(a->as.integer & 0xffffffffu);
    long fd = atom_is(head, "os.socket_stream") ? anl_os_socket_stream(domain)
                                                : anl_os_socket_dgram(domain);
    return val_i64_keep_errno(ev, (int64_t)fd);
  }
  if (atom_is(head, "os.bind_v4") || atom_is(head, "os.connect_v4")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os bind/connect_v4"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *c = frame_temp(ev, frame, items[3], items[3]);
    if (a == NULL || b == NULL || c == NULL || a->type->kind != ANL_SEM_INT ||
        b->type->kind != ANL_SEM_STRING || c->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os bind/connect_v4 requires i64, string, u32");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint32_t port = (uint32_t)(c->as.integer & 0xffffffffu);
    if (atom_is(head, "os.bind_v4")) {
      int ok = anl_os_bind_v4(fd, b->as.string_value.data,
                              (long)b->as.string_value.len, port);
      return val_bool_keep_errno(ev, ok != 0);
    }
    return val_i64_keep_errno(ev, (int64_t)anl_os_connect_v4(fd, b->as.string_value.data,
                                                  (long)b->as.string_value.len,
                                                  port));
  }
  if (atom_is(head, "os.sendto_v4")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.sendto_v4"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *c = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *d = frame_temp(ev, frame, items[4], items[4]);
    if (a == NULL || b == NULL || c == NULL || d == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_STRING ||
        c->type->kind != ANL_SEM_STRING || d->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.sendto_v4 requires i64 fd, string data, string ip, u32 port");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint32_t port = (uint32_t)(d->as.integer & 0xffffffffu);
    long n = anl_os_sendto_v4(fd, b->as.string_value.data,
                              (long)b->as.string_value.len,
                              c->as.string_value.data,
                              (long)c->as.string_value.len, port);
    return val_i64_keep_errno(ev, (int64_t)n);
  }
  if (atom_is(head, "os.recvfrom_v4")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.recvfrom_v4"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.recvfrom_v4 requires i64, u64");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint64_t maxlen = b->as.integer;
    if (maxlen > (uint64_t)16777216u) maxlen = (uint64_t)16777216u;
    size_t l = (size_t)maxlen;
    char *buf = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
    if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    long n = anl_os_recvfrom_v4(fd, buf, (long)l);
    if (n <= 0) return val_string_keep_errno(ev, "", 0);
    return val_string_keep_errno(ev, buf, (size_t)n);
  }
  if (atom_is(head, "os.recvfrom_v4_peer_ip")) {
    if (len != 1) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.recvfrom_v4_peer_ip takes no operands");
      return NULL;
    }
    char buf[16];
    long n = anl_os_recvfrom_v4_peer_ip(buf, (long)sizeof buf);
    if (n < 0) n = 0;
    int saved_errno = errno;
    char *copy = (char *)ev_alloc(ev, (size_t)n > 0u ? (size_t)n : 1u, 1);
    if (copy == NULL) {
      ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory");
      return NULL;
    }
    if (n > 0) memcpy(copy, buf, (size_t)n);
    errno = saved_errno;
    return val_string_keep_errno(ev, copy, (size_t)n);
  }
  if (atom_is(head, "os.recvfrom_v4_peer_port")) {
    if (len != 1) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.recvfrom_v4_peer_port takes no operands");
      return NULL;
    }
    return val_i64_keep_errno(ev, anl_os_recvfrom_v4_peer_port());
  }
  if (atom_is(head, "os.listen") || atom_is(head, "os.shutdown")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os listen/shutdown"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL || a->type->kind != ANL_SEM_INT ||
        b->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os listen/shutdown requires i64, u32");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint32_t v = (uint32_t)(b->as.integer & 0xffffffffu);
    int ok = atom_is(head, "os.listen") ? anl_os_listen(fd, v)
                                        : anl_os_shutdown(fd, v);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.accept") || atom_is(head, "os.local_port") ||
      atom_is(head, "os.socket_error") || atom_is(head, "os.set_reuseaddr")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os fd op"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    if (a == NULL || a->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os fd op requires i64");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    if (atom_is(head, "os.accept")) return val_i64_keep_errno(ev, (int64_t)anl_os_accept(fd));
    if (atom_is(head, "os.local_port")) return val_i64_keep_errno(ev, (int64_t)anl_os_local_port(fd));
    if (atom_is(head, "os.socket_error")) return val_i64_keep_errno(ev, (int64_t)anl_os_socket_error(fd));
    return val_bool_keep_errno(ev, anl_os_set_reuseaddr(fd) != 0);
  }
  if (atom_is(head, "os.setsockopt")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.setsockopt"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *c = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *d = frame_temp(ev, frame, items[4], items[4]);
    if (a == NULL || b == NULL || c == NULL || d == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT ||
        c->type->kind != ANL_SEM_INT || d->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.setsockopt requires i64 fd, u32 level, u32 optname, u32 optval");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint32_t level = (uint32_t)(b->as.integer & 0xffffffffu);
    uint32_t optname = (uint32_t)(c->as.integer & 0xffffffffu);
    uint32_t optval = (uint32_t)(d->as.integer & 0xffffffffu);
    return val_i64_keep_errno(ev, anl_os_setsockopt(fd, level, optname, optval));
  }
  if (atom_is(head, "os.setsockopt_ip_mreq")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.setsockopt_ip_mreq"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *c = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *d = frame_temp(ev, frame, items[4], items[4]);
    if (a == NULL || b == NULL || c == NULL || d == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT ||
        c->type->kind != ANL_SEM_STRING || d->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.setsockopt_ip_mreq requires i64 fd, u32 option, string group_ip, string iface_ip");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint32_t option = (uint32_t)(b->as.integer & 0xffffffffu);
    long r = anl_os_setsockopt_ip_mreq(
        fd, option, c->as.string_value.data, (long)c->as.string_value.len,
        d->as.string_value.data, (long)d->as.string_value.len);
    return val_i64_keep_errno(ev, (int64_t)r);
  }
  if (atom_is(head, "os.setsockopt_ip_u8")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.setsockopt_ip_u8"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *c = frame_temp(ev, frame, items[3], items[3]);
    if (a == NULL || b == NULL || c == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT ||
        c->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.setsockopt_ip_u8 requires i64 fd, u32 option, u32 value");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint32_t option = (uint32_t)(b->as.integer & 0xffffffffu);
    uint32_t value = (uint32_t)(c->as.integer & 0xffffffffu);
    return val_i64_keep_errno(ev, anl_os_setsockopt_ip_u8(fd, option, value));
  }
  if (atom_is(head, "os.getsockopt_ip_u8")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.getsockopt_ip_u8"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.getsockopt_ip_u8 requires i64 fd and u32 option");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint32_t option = (uint32_t)(b->as.integer & 0xffffffffu);
    return val_i64_keep_errno(ev, anl_os_getsockopt_ip_u8(fd, option));
  }
  if (atom_is(head, "os.sol_socket") || atom_is(head, "os.so_reuseaddr") ||
      atom_is(head, "os.so_reuseport") || atom_is(head, "os.so_keepalive") ||
      atom_is(head, "os.ipproto_ip") || atom_is(head, "os.ip_add_membership") ||
      atom_is(head, "os.ip_drop_membership") ||
      atom_is(head, "os.ip_multicast_ttl") ||
      atom_is(head, "os.ip_multicast_loop")) {
    if (len != 1) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os socket constant op takes no operands");
      return NULL;
    }
    if (atom_is(head, "os.sol_socket")) return val_u32(ev, 1u);
    if (atom_is(head, "os.so_reuseaddr")) return val_u32(ev, 2u);
    if (atom_is(head, "os.so_reuseport")) return val_u32(ev, 15u);
    if (atom_is(head, "os.so_keepalive")) return val_u32(ev, 9u);
    if (atom_is(head, "os.ipproto_ip")) return val_u32(ev, 0u);
    if (atom_is(head, "os.ip_add_membership")) return val_u32(ev, 35u);
    if (atom_is(head, "os.ip_drop_membership")) return val_u32(ev, 36u);
    if (atom_is(head, "os.ip_multicast_ttl")) return val_u32(ev, 33u);
    return val_u32(ev, 34u);
  }
  if (atom_is(head, "os.pipe") || atom_is(head, "os.pipe_write")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os pipe op"); return NULL; }
    long fd = atom_is(head, "os.pipe") ? anl_os_pipe() : anl_os_pipe_write();
    return val_i64_keep_errno(ev, (int64_t)fd);
  }
  if (atom_is(head, "os.dup")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.dup"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    if (a == NULL || a->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.dup requires i64");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    return val_i64_keep_errno(ev, (int64_t)anl_os_dup(fd));
  }
  if (atom_is(head, "os.dup2")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.dup2"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL || a->type->kind != ANL_SEM_INT ||
        b->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.dup2 requires i64, i64");
      return NULL;
    }
    long oldfd = (long)raw_signed(a->as.integer, 64);
    long newfd = (long)raw_signed(b->as.integer, 64);
    return val_i64_keep_errno(ev, (int64_t)anl_os_dup2(oldfd, newfd));
  }
  if (atom_is(head, "os.fcntl")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.fcntl"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *c = frame_temp(ev, frame, items[3], items[3]);
    if (a == NULL || b == NULL || c == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT ||
        c->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.fcntl requires i64, u32, i64");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint32_t cmd = (uint32_t)(b->as.integer & 0xffffffffu);
    long arg = (long)raw_signed(c->as.integer, 64);
    return val_i64_keep_errno(ev, (int64_t)anl_os_fcntl(fd, cmd, arg));
  }
  if (atom_is(head, "os.file_open_rw") || atom_is(head, "os.file_open_dir")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os file open rw/dir"); return NULL; }
    anl_eval_value *p = frame_temp(ev, frame, items[1], items[1]);
    if (p == NULL || p->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os file open rw/dir requires string");
      return NULL;
    }
    long fd = atom_is(head, "os.file_open_rw")
                  ? anl_os_file_open_rw(p->as.string_value.data, (long)p->as.string_value.len)
                  : anl_os_file_open_dir(p->as.string_value.data, (long)p->as.string_value.len);
    return val_i64_keep_errno(ev, (int64_t)fd);
  }
  if (atom_is(head, "os.file_open_exclusive")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.file_open_exclusive"); return NULL; }
    anl_eval_value *p = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *m = frame_temp(ev, frame, items[2], items[2]);
    if (p == NULL || m == NULL || p->type->kind != ANL_SEM_STRING ||
        m->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.file_open_exclusive requires string and u32");
      return NULL;
    }
    uint32_t mode = (uint32_t)(m->as.integer & 0xffffffffu);
    long fd = anl_os_file_open_exclusive(p->as.string_value.data,
                                          (long)p->as.string_value.len, mode);
    return val_i64_keep_errno(ev, (int64_t)fd);
  }
  if (atom_is(head, "os.pread")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.pread"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *d = frame_temp(ev, frame, items[3], items[3]);
    if (a == NULL || b == NULL || d == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT ||
        d->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.pread requires i64, i64, u64");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    long off = (long)raw_signed(b->as.integer, 64);
    uint64_t maxlen = d->as.integer;
    if (maxlen > (uint64_t)16777216u) maxlen = (uint64_t)16777216u;
    size_t l = (size_t)maxlen;
    char *buf = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
    if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    long n = anl_os_pread(fd, buf, (long)l, off);
    if (n <= 0) return val_string_keep_errno(ev, "", 0);
    return val_string_keep_errno(ev, buf, (size_t)n);
  }
  if (atom_is(head, "os.pwrite")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.pwrite"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *d = frame_temp(ev, frame, items[3], items[3]);
    if (a == NULL || b == NULL || d == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT ||
        d->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.pwrite requires i64, i64, string");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    long off = (long)raw_signed(b->as.integer, 64);
    long n = anl_os_pwrite(fd, d->as.string_value.data,
                            (long)d->as.string_value.len, off);
    return val_i64_keep_errno(ev, (int64_t)n);
  }
  if (atom_is(head, "os.ftruncate")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.ftruncate"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL || a->type->kind != ANL_SEM_INT ||
        b->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.ftruncate requires i64, i64");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    long length = (long)raw_signed(b->as.integer, 64);
    return val_bool_keep_errno(ev, anl_os_ftruncate(fd, length) != 0);
  }
  if (atom_is(head, "os.truncate")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.truncate"); return NULL; }
    anl_eval_value *p = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *l = frame_temp(ev, frame, items[2], items[2]);
    if (p == NULL || l == NULL || p->type->kind != ANL_SEM_STRING ||
        l->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.truncate requires string, i64");
      return NULL;
    }
    long length = (long)raw_signed(l->as.integer, 64);
    int ok = anl_os_truncate(p->as.string_value.data,
                              (long)p->as.string_value.len, length);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.fsync") || atom_is(head, "os.fdatasync")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os sync op"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    if (a == NULL || a->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os sync op requires i64");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    int ok = atom_is(head, "os.fsync") ? anl_os_fsync(fd) : anl_os_fdatasync(fd);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.chmod")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.chmod"); return NULL; }
    anl_eval_value *p = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *m = frame_temp(ev, frame, items[2], items[2]);
    if (p == NULL || m == NULL || p->type->kind != ANL_SEM_STRING ||
        m->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.chmod requires string, u32");
      return NULL;
    }
    uint32_t mode = (uint32_t)(m->as.integer & 0xffffffffu);
    int ok = anl_os_chmod(p->as.string_value.data,
                           (long)p->as.string_value.len, mode);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.fchmod")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.fchmod"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *m = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || m == NULL || a->type->kind != ANL_SEM_INT ||
        m->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.fchmod requires i64, u32");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint32_t mode = (uint32_t)(m->as.integer & 0xffffffffu);
    return val_bool_keep_errno(ev, anl_os_fchmod(fd, mode) != 0);
  }
  if (atom_is(head, "os.chown")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.chown"); return NULL; }
    anl_eval_value *p = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *u = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *g = frame_temp(ev, frame, items[3], items[3]);
    if (p == NULL || u == NULL || g == NULL ||
        p->type->kind != ANL_SEM_STRING || u->type->kind != ANL_SEM_INT ||
        g->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.chown requires string, i64, i64");
      return NULL;
    }
    long uid = (long)raw_signed(u->as.integer, 64);
    long gid = (long)raw_signed(g->as.integer, 64);
    int ok = anl_os_chown(p->as.string_value.data,
                           (long)p->as.string_value.len, uid, gid);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.fchown")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.fchown"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *u = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *g = frame_temp(ev, frame, items[3], items[3]);
    if (a == NULL || u == NULL || g == NULL ||
        a->type->kind != ANL_SEM_INT || u->type->kind != ANL_SEM_INT ||
        g->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.fchown requires i64, i64, i64");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    long uid = (long)raw_signed(u->as.integer, 64);
    long gid = (long)raw_signed(g->as.integer, 64);
    return val_bool_keep_errno(ev, anl_os_fchown(fd, uid, gid) != 0);
  }
  if (atom_is(head, "os.flock")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.flock"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *o = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || o == NULL || a->type->kind != ANL_SEM_INT ||
        o->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.flock requires i64, u32");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint32_t op = (uint32_t)(o->as.integer & 0xffffffffu);
    return val_i64_keep_errno(ev, (int64_t)anl_os_flock(fd, op));
  }
  if (atom_is(head, "os.fcntl_lock")) {
    if (len != 7) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.fcntl_lock"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *c = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *d = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *e = frame_temp(ev, frame, items[5], items[5]);
    anl_eval_value *f = frame_temp(ev, frame, items[6], items[6]);
    if (a == NULL || b == NULL || c == NULL || d == NULL || e == NULL || f == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT ||
        c->type->kind != ANL_SEM_INT || d->type->kind != ANL_SEM_INT ||
        e->type->kind != ANL_SEM_INT || f->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.fcntl_lock requires i64, u32, u32, u32, i64, i64");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint32_t cmd = (uint32_t)(b->as.integer & 0xffffffffu);
    uint32_t type = (uint32_t)(c->as.integer & 0xffffffffu);
    uint32_t whence = (uint32_t)(d->as.integer & 0xffffffffu);
    long start = (long)raw_signed(e->as.integer, 64);
    long length = (long)raw_signed(f->as.integer, 64);
    return val_i64_keep_errno(ev,
        (int64_t)anl_os_fcntl_lock(fd, cmd, type, whence, start, length));
  }
  if (atom_is(head, "os.stat_size") || atom_is(head, "os.stat_mode") ||
      atom_is(head, "os.stat_mtime") || atom_is(head, "os.stat_kind")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.stat_*"); return NULL; }
    anl_eval_value *p = frame_temp(ev, frame, items[1], items[1]);
    if (p == NULL || p->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.stat_* requires string path");
      return NULL;
    }
    const char *path = p->as.string_value.data;
    long plen = (long)p->as.string_value.len;
    if (atom_is(head, "os.stat_kind")) {
      long k = anl_os_stat_kind(path, plen);
      const int saved = errno;
      anl_eval_value *rv = val_u32(ev, (uint32_t)k);
      errno = saved;
      return rv;
    }
    long r = atom_is(head, "os.stat_size") ? anl_os_stat_size(path, plen) :
             atom_is(head, "os.stat_mode") ? anl_os_stat_mode(path, plen) :
                                             anl_os_stat_mtime(path, plen);
    return val_i64_keep_errno(ev, (int64_t)r);
  }
  if (atom_is(head, "os.fstat_size") || atom_is(head, "os.fstat_mode") ||
      atom_is(head, "os.fstat_mtime") || atom_is(head, "os.fstat_kind")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.fstat_*"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    if (a == NULL || a->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.fstat_* requires i64 fd");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    if (atom_is(head, "os.fstat_kind")) {
      long k = anl_os_fstat_kind(fd);
      const int saved = errno;
      anl_eval_value *rv = val_u32(ev, (uint32_t)k);
      errno = saved;
      return rv;
    }
    long r = atom_is(head, "os.fstat_size") ? anl_os_fstat_size(fd) :
             atom_is(head, "os.fstat_mode") ? anl_os_fstat_mode(fd) :
                                             anl_os_fstat_mtime(fd);
    return val_i64_keep_errno(ev, (int64_t)r);
  }
  if (atom_is(head, "os.rename") || atom_is(head, "os.symlink")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os rename/symlink"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL || a->type->kind != ANL_SEM_STRING ||
        b->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os rename/symlink requires two strings");
      return NULL;
    }
    int ok = atom_is(head, "os.rename")
                 ? anl_os_rename(a->as.string_value.data,
                                 (long)a->as.string_value.len,
                                 b->as.string_value.data,
                                 (long)b->as.string_value.len)
                 : anl_os_symlink(a->as.string_value.data,
                                  (long)a->as.string_value.len,
                                  b->as.string_value.data,
                                  (long)b->as.string_value.len);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.unlink") || atom_is(head, "os.rmdir")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os unlink/rmdir"); return NULL; }
    anl_eval_value *p = frame_temp(ev, frame, items[1], items[1]);
    if (p == NULL || p->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os unlink/rmdir requires string path");
      return NULL;
    }
    int ok = atom_is(head, "os.unlink")
                 ? anl_os_unlink(p->as.string_value.data,
                                 (long)p->as.string_value.len)
                 : anl_os_rmdir(p->as.string_value.data,
                                (long)p->as.string_value.len);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.mkdir")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.mkdir"); return NULL; }
    anl_eval_value *p = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *m = frame_temp(ev, frame, items[2], items[2]);
    if (p == NULL || m == NULL || p->type->kind != ANL_SEM_STRING ||
        m->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.mkdir requires string path and u32 mode");
      return NULL;
    }
    uint32_t mode = (uint32_t)(m->as.integer & 0xffffffffu);
    int ok = anl_os_mkdir(p->as.string_value.data,
                          (long)p->as.string_value.len, mode);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.io_uring_setup")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_setup"); return NULL; }
    anl_eval_value *e = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *p = frame_temp(ev, frame, items[2], items[2]);
    if (e == NULL || p == NULL || e->type->kind != ANL_SEM_INT ||
        p->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_setup requires u32, u64");
      return NULL;
    }
    uint32_t entries = (uint32_t)(e->as.integer & 0xffffffffu);
    uint64_t params_addr = p->as.integer;
    uint8_t *tmp = NULL;
    eval_alloc *alloc = NULL;
    size_t off = 0;
    uint64_t host = eval_externalize_args(ev, params_addr, 120u, &tmp, &alloc, &off);
    long r = anl_os_io_uring_setup(entries, host);
    int saved = errno;
    if (tmp != NULL && alloc != NULL) {
      memcpy(alloc->bytes + off, tmp, 120u);
      eval_alloc_init_mark(alloc, off, 120u);
    }
    errno = saved;
    return val_i64_keep_errno(ev, (int64_t)r);
  }
  if (atom_is(head, "os.io_uring_enter")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_enter"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *c = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *d = frame_temp(ev, frame, items[4], items[4]);
    if (a == NULL || b == NULL || c == NULL || d == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT ||
        c->type->kind != ANL_SEM_INT || d->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_enter requires i64, u32, u32, u32");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint32_t to_submit = (uint32_t)(b->as.integer & 0xffffffffu);
    uint32_t min_complete = (uint32_t)(c->as.integer & 0xffffffffu);
    uint32_t flags = (uint32_t)(d->as.integer & 0xffffffffu);
    long r = anl_os_io_uring_enter(fd, to_submit, min_complete, flags);
    return val_i64_keep_errno(ev, (int64_t)r);
  }
  if (atom_is(head, "os.io_uring_register")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_register"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *c = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *d = frame_temp(ev, frame, items[4], items[4]);
    if (a == NULL || b == NULL || c == NULL || d == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT ||
        c->type->kind != ANL_SEM_INT || d->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_register requires i64, u32, u64, u32");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint32_t opcode = (uint32_t)(b->as.integer & 0xffffffffu);
    uint64_t arg_addr = c->as.integer;
    uint32_t nr_args = (uint32_t)(d->as.integer & 0xffffffffu);
    long r = anl_os_io_uring_register(fd, opcode, arg_addr, nr_args);
    return val_i64_keep_errno(ev, (int64_t)r);
  }
  if (atom_is(head, "os.mmap_shared")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.mmap_shared"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *c = frame_temp(ev, frame, items[3], items[3]);
    if (a == NULL || b == NULL || c == NULL ||
        a->type->kind != ANL_SEM_INT || b->type->kind != ANL_SEM_INT ||
        c->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.mmap_shared requires i64, u64, u64");
      return NULL;
    }
    long fd = (long)raw_signed(a->as.integer, 64);
    uint64_t offset = b->as.integer;
    uint64_t mlen = c->as.integer;
    unsigned long r = anl_os_mmap_shared(fd, (unsigned long)offset,
                                         (unsigned long)mlen);
    int saved = errno;
    if (r != 0 && mlen > 0u && mlen <= (uint64_t)SIZE_MAX) {
      if (eval_alloc_register_external(ev, (uint64_t)r, (size_t)mlen) == NULL) {
        errno = saved;
        return NULL;
      }
    }
    anl_eval_value *rv = val_u64(ev, (uint64_t)r);
    errno = saved;
    return rv;
  }
  if (atom_is(head, "os.munmap")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.munmap"); return NULL; }
    anl_eval_value *a = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *b = frame_temp(ev, frame, items[2], items[2]);
    if (a == NULL || b == NULL || a->type->kind != ANL_SEM_INT ||
        b->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.munmap requires u64, u64");
      return NULL;
    }
    uint64_t addr = a->as.integer;
    uint64_t ulen = b->as.integer;
    int ok = anl_os_munmap(addr, (unsigned long)ulen);
    int saved = errno;
    if (ok != 0) {
      for (eval_alloc *al = ev->allocs; al != NULL; al = al->next) {
        if (al->external && al->state == EVAL_ALLOC_ALIVE &&
            al->base == addr) {
          al->state = EVAL_ALLOC_CLOSED;
        }
      }
    }
    errno = saved;
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.io_uring_init")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_init"); return NULL; }
    anl_eval_value *e = frame_temp(ev, frame, items[1], items[1]);
    if (e == NULL || e->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_init requires u32 entries");
      return NULL;
    }
    uint32_t entries = (uint32_t)(e->as.integer & 0xffffffffu);
    long r = anl_os_io_uring_init(entries);
    return val_i64_keep_errno(ev, (int64_t)r);
  }
  if (atom_is(head, "os.io_uring_prep_nop")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_prep_nop"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    if (h == NULL || h->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_prep_nop requires i64 handle");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    uint64_t ud = anl_os_io_uring_prep_nop(handle);
    int saved = errno;
    anl_eval_value *rv = val_u64(ev, ud);
    errno = saved;
    return rv;
  }
  if (atom_is(head, "os.io_uring_prep_timeout")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_prep_timeout"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *t = frame_temp(ev, frame, items[2], items[2]);
    if (h == NULL || t == NULL || h->type->kind != ANL_SEM_INT ||
        t->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_prep_timeout requires i64, u64");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    uint64_t timeout_ms = t->as.integer;
    uint64_t ud = anl_os_io_uring_prep_timeout(handle, timeout_ms);
    int saved = errno;
    anl_eval_value *rv = val_u64(ev, ud);
    errno = saved;
    return rv;
  }
  if (atom_is(head, "os.io_uring_prep_read") ||
      atom_is(head, "os.io_uring_prep_write")) {
    const bool is_read = atom_is(head, "os.io_uring_prep_read");
    if (len != 6) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_prep_read/write"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *f = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *b = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *l = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *o = frame_temp(ev, frame, items[5], items[5]);
    if (h == NULL || f == NULL || b == NULL || l == NULL || o == NULL ||
        h->type->kind != ANL_SEM_INT || f->type->kind != ANL_SEM_INT ||
        b->type->kind != ANL_SEM_INT || l->type->kind != ANL_SEM_INT ||
        o->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_prep_read/write requires i64, i64, u64, u32, u64");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    int64_t fd = raw_signed(f->as.integer, 64);
    uint64_t buf_addr = b->as.integer;
    uint32_t len_val = (uint32_t)(l->as.integer & 0xffffffffu);
    uint64_t offset = o->as.integer;
    eval_uring_buf *entry = NULL;
    uint64_t host_addr =
        eval_uring_prep_buf(ev, buf_addr, len_val, is_read ? 1 : 0, &entry);
    uint64_t ud = is_read
        ? anl_os_io_uring_prep_read(handle, fd, host_addr, len_val, offset)
        : anl_os_io_uring_prep_write(handle, fd, host_addr, len_val, offset);
    int saved = errno;
    if (ud != 0u && entry != NULL) {
      entry->handle = handle;
      entry->user_data = ud;
      entry->next = ev->uring_bufs;
      ev->uring_bufs = entry;
      entry = NULL;
    }
    if (entry != NULL) {
      free(entry->host);
      free(entry);
    }
    errno = saved;
    anl_eval_value *rv = val_u64(ev, ud);
    errno = saved;
    return rv;
  }
  if (atom_is(head, "os.io_uring_prep_poll")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_prep_poll"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *f = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *e = frame_temp(ev, frame, items[3], items[3]);
    if (h == NULL || f == NULL || e == NULL ||
        h->type->kind != ANL_SEM_INT || f->type->kind != ANL_SEM_INT ||
        e->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_prep_poll requires i64, i64, u32");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    int64_t fd = raw_signed(f->as.integer, 64);
    uint32_t events = (uint32_t)(e->as.integer & 0xffffffffu);
    uint64_t ud = anl_os_io_uring_prep_poll(handle, fd, events);
    int saved = errno;
    anl_eval_value *rv = val_u64(ev, ud);
    errno = saved;
    return rv;
  }
  if (atom_is(head, "os.io_uring_prep_close")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_prep_close"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *f = frame_temp(ev, frame, items[2], items[2]);
    if (h == NULL || f == NULL ||
        h->type->kind != ANL_SEM_INT || f->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_prep_close requires i64, i64");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    int64_t fd = raw_signed(f->as.integer, 64);
    uint64_t ud = anl_os_io_uring_prep_close(handle, fd);
    int saved = errno;
    anl_eval_value *rv = val_u64(ev, ud);
    errno = saved;
    return rv;
  }
  if (atom_is(head, "os.io_uring_prep_accept")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_prep_accept"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *f = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *g = frame_temp(ev, frame, items[3], items[3]);
    if (h == NULL || f == NULL || g == NULL ||
        h->type->kind != ANL_SEM_INT || f->type->kind != ANL_SEM_INT ||
        g->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_prep_accept requires i64, i64, u32");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    int64_t fd = raw_signed(f->as.integer, 64);
    uint32_t flags = (uint32_t)(g->as.integer & 0xffffffffu);
    uint64_t ud = anl_os_io_uring_prep_accept(handle, fd, flags);
    int saved = errno;
    anl_eval_value *rv = val_u64(ev, ud);
    errno = saved;
    return rv;
  }
  if (atom_is(head, "os.io_uring_prep_connect")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_prep_connect"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *f = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *i = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *p = frame_temp(ev, frame, items[4], items[4]);
    if (h == NULL || f == NULL || i == NULL || p == NULL ||
        h->type->kind != ANL_SEM_INT || f->type->kind != ANL_SEM_INT ||
        i->type->kind != ANL_SEM_STRING || p->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_prep_connect requires i64, i64, string, u32");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    int64_t fd = raw_signed(f->as.integer, 64);
    uint32_t port = (uint32_t)(p->as.integer & 0xffffffffu);
    uint64_t ud = anl_os_io_uring_prep_connect(handle, fd,
                                               i->as.string_value.data,
                                               (long)i->as.string_value.len,
                                               port);
    int saved = errno;
    anl_eval_value *rv = val_u64(ev, ud);
    errno = saved;
    return rv;
  }
  if (atom_is(head, "os.io_uring_submit")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_submit"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *m = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *t = frame_temp(ev, frame, items[3], items[3]);
    if (h == NULL || m == NULL || t == NULL ||
        h->type->kind != ANL_SEM_INT || m->type->kind != ANL_SEM_INT ||
        t->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_submit requires i64, i64, i64");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    int64_t min_complete = raw_signed(m->as.integer, 64);
    int64_t timeout_ms = raw_signed(t->as.integer, 64);
    long r = anl_os_io_uring_submit(handle, min_complete, timeout_ms);
    return val_i64_keep_errno(ev, (int64_t)r);
  }
  if (atom_is(head, "os.io_uring_peek")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_peek"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *m = frame_temp(ev, frame, items[2], items[2]);
    if (h == NULL || m == NULL || h->type->kind != ANL_SEM_INT ||
        m->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_peek requires i64, u32");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    uint32_t max_events = (uint32_t)(m->as.integer & 0xffffffffu);
    long r = anl_os_io_uring_peek(handle, max_events);
    int saved = errno;
    if (r > 0) {
      for (long i = 0; i < r; ++i) {
        uint64_t ud = anl_os_io_uring_user_data(handle, (uint64_t)i);
        eval_uring_buf **pp = &ev->uring_bufs;
        while (*pp != NULL) {
          eval_uring_buf *b = *pp;
          if (b->handle == handle && b->user_data == ud) {
            if (b->is_read) {
              long res = anl_os_io_uring_result(handle, (uint64_t)i);
              if (res > 0 && b->alloc != NULL &&
                  b->alloc->state == EVAL_ALLOC_ALIVE &&
                  b->off <= b->alloc->size &&
                  (size_t)res <= b->len) {
                memcpy(b->alloc->bytes + b->off, b->host, (size_t)res);
                eval_alloc_init_mark(b->alloc, b->off, (size_t)res);
              }
            }
            *pp = b->next;
            free(b->host);
            free(b);
          } else {
            pp = &b->next;
          }
        }
      }
    }
    errno = saved;
    return val_i64_keep_errno(ev, (int64_t)r);
  }
  if (atom_is(head, "os.io_uring_result")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_result"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *i = frame_temp(ev, frame, items[2], items[2]);
    if (h == NULL || i == NULL || h->type->kind != ANL_SEM_INT ||
        i->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_result requires i64, u64");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    uint64_t index = i->as.integer;
    long r = anl_os_io_uring_result(handle, index);
    return val_i64_keep_errno(ev, (int64_t)r);
  }
  if (atom_is(head, "os.io_uring_user_data")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_user_data"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *i = frame_temp(ev, frame, items[2], items[2]);
    if (h == NULL || i == NULL || h->type->kind != ANL_SEM_INT ||
        i->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_user_data requires i64, u64");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    uint64_t index = i->as.integer;
    uint64_t ud = anl_os_io_uring_user_data(handle, index);
    int saved = errno;
    anl_eval_value *rv = val_u64(ev, ud);
    errno = saved;
    return rv;
  }
  if (atom_is(head, "os.io_uring_destroy")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.io_uring_destroy"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    if (h == NULL || h->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.io_uring_destroy requires i64 handle");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    int ok = anl_os_io_uring_destroy(handle);
    int saved = errno;
    if (ok != 0) eval_uring_free_handle(ev, handle);
    errno = saved;
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.kqueue_create")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.kqueue_create"); return NULL; }
    long r = anl_os_kqueue_create();
    return val_i64_keep_errno(ev, (int64_t)r);
  }
  if (atom_is(head, "os.kqueue_close")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.kqueue_close"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    if (h == NULL || h->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.kqueue_close requires i64 handle");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    int ok = anl_os_kqueue_close((long)handle);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.kqueue_add")) {
    if (len != 8) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.kqueue_add"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fdv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *flv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *fgv = frame_temp(ev, frame, items[4], items[4]);
    anl_eval_value *ffv = frame_temp(ev, frame, items[5], items[5]);
    anl_eval_value *dv = frame_temp(ev, frame, items[6], items[6]);
    anl_eval_value *tv = frame_temp(ev, frame, items[7], items[7]);
    if (h == NULL || fdv == NULL || flv == NULL || fgv == NULL ||
        ffv == NULL || dv == NULL || tv == NULL ||
        h->type->kind != ANL_SEM_INT || fdv->type->kind != ANL_SEM_INT ||
        flv->type->kind != ANL_SEM_INT || fgv->type->kind != ANL_SEM_INT ||
        ffv->type->kind != ANL_SEM_INT || dv->type->kind != ANL_SEM_INT ||
        tv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.kqueue_add requires i64, i64, i32, u32, u32, i64, u64");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    int64_t fd = raw_signed(fdv->as.integer, 64);
    int32_t filter = (int32_t)raw_signed(flv->as.integer, 32);
    uint32_t flags = (uint32_t)(fgv->as.integer & 0xffffffffu);
    uint32_t fflags = (uint32_t)(ffv->as.integer & 0xffffffffu);
    int64_t data = raw_signed(dv->as.integer, 64);
    uint64_t token = tv->as.integer;
    int ok = anl_os_kqueue_add((long)handle, (long)fd, filter, flags, fflags,
                               data, token);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.kqueue_remove")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.kqueue_remove"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fdv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *flv = frame_temp(ev, frame, items[3], items[3]);
    if (h == NULL || fdv == NULL || flv == NULL ||
        h->type->kind != ANL_SEM_INT || fdv->type->kind != ANL_SEM_INT ||
        flv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.kqueue_remove requires i64, i64, i32");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    int64_t fd = raw_signed(fdv->as.integer, 64);
    int32_t filter = (int32_t)raw_signed(flv->as.integer, 32);
    int ok = anl_os_kqueue_remove((long)handle, (long)fd, filter);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.kqueue_wait")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.kqueue_wait"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *cv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *tv = frame_temp(ev, frame, items[3], items[3]);
    if (h == NULL || cv == NULL || tv == NULL ||
        h->type->kind != ANL_SEM_INT || cv->type->kind != ANL_SEM_INT ||
        tv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.kqueue_wait requires i64, u32, i64");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    uint32_t cap = (uint32_t)(cv->as.integer & 0xffffffffu);
    int64_t timeout_ms = raw_signed(tv->as.integer, 64);
    long r = anl_os_kqueue_wait((long)handle, cap, (long)timeout_ms);
    return val_i64_keep_errno(ev, (int64_t)r);
  }
  if (atom_is(head, "os.kqueue_event_token") ||
      atom_is(head, "os.kqueue_event_filter") ||
      atom_is(head, "os.kqueue_event_flags") ||
      atom_is(head, "os.kqueue_event_data")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.kqueue_event_*"); return NULL; }
    anl_eval_value *i = frame_temp(ev, frame, items[1], items[1]);
    if (i == NULL || i->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.kqueue_event_* requires u64 index");
      return NULL;
    }
    uint64_t index = i->as.integer;
    anl_eval_value *rv = NULL;
    if (atom_is(head, "os.kqueue_event_token")) {
      uint64_t v = anl_os_kqueue_event_token(index);
      int saved = errno;
      rv = val_u64(ev, v);
      errno = saved;
      return rv;
    }
    if (atom_is(head, "os.kqueue_event_filter")) {
      int32_t v = anl_os_kqueue_event_filter(index);
      int saved = errno;
      rv = val_int(ev, rt_type_basic(ev, ANL_SEM_INT, 32, true),
                   (uint64_t)(uint32_t)v);
      errno = saved;
      return rv;
    }
    if (atom_is(head, "os.kqueue_event_flags")) {
      uint32_t v = anl_os_kqueue_event_flags(index);
      int saved = errno;
      rv = val_u32(ev, v);
      errno = saved;
      return rv;
    }
    int64_t v = anl_os_kqueue_event_data(index);
    return val_i64_keep_errno(ev, v);
  }
  if (atom_is(head, "os.kqueue_timer_set")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.kqueue_timer_set"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *tk = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *tv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *iv = frame_temp(ev, frame, items[4], items[4]);
    if (h == NULL || tk == NULL || tv == NULL || iv == NULL ||
        h->type->kind != ANL_SEM_INT || tk->type->kind != ANL_SEM_INT ||
        tv->type->kind != ANL_SEM_INT || iv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.kqueue_timer_set requires i64, u64, i64, i64");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    uint64_t token = tk->as.integer;
    int64_t timeout_ms = raw_signed(tv->as.integer, 64);
    int64_t interval_ms = raw_signed(iv->as.integer, 64);
    int ok = anl_os_kqueue_timer_set((long)handle, token, timeout_ms,
                                     interval_ms);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.kqueue_user_trigger")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.kqueue_user_trigger"); return NULL; }
    anl_eval_value *h = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *tk = frame_temp(ev, frame, items[2], items[2]);
    if (h == NULL || tk == NULL || h->type->kind != ANL_SEM_INT ||
        tk->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.kqueue_user_trigger requires i64, u64");
      return NULL;
    }
    int64_t handle = raw_signed(h->as.integer, 64);
    uint64_t token = tk->as.integer;
    int ok = anl_os_kqueue_user_trigger((long)handle, token);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.iocp_create")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.iocp_create"); return NULL; }
    anl_eval_value *cv = frame_temp(ev, frame, items[1], items[1]);
    if (cv == NULL || cv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.iocp_create requires u32 concurrency");
      return NULL;
    }
    uint32_t concurrency = (uint32_t)(cv->as.integer & 0xffffffffu);
    long r = anl_os_iocp_create(concurrency);
    return val_i64_keep_errno(ev, (int64_t)r);
  }
  if (atom_is(head, "os.iocp_associate")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.iocp_associate"); return NULL; }
    anl_eval_value *iv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *hv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *kv = frame_temp(ev, frame, items[3], items[3]);
    if (iv == NULL || hv == NULL || kv == NULL ||
        iv->type->kind != ANL_SEM_INT || hv->type->kind != ANL_SEM_INT ||
        kv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.iocp_associate requires i64, i64, u64");
      return NULL;
    }
    int64_t iocp = raw_signed(iv->as.integer, 64);
    int64_t handle = raw_signed(hv->as.integer, 64);
    uint64_t key = kv->as.integer;
    int ok = anl_os_iocp_associate((long)iocp, (long)handle, key);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.iocp_post")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.iocp_post"); return NULL; }
    anl_eval_value *iv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *kv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *bv = frame_temp(ev, frame, items[3], items[3]);
    if (iv == NULL || kv == NULL || bv == NULL ||
        iv->type->kind != ANL_SEM_INT || kv->type->kind != ANL_SEM_INT ||
        bv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.iocp_post requires i64, u64, u64");
      return NULL;
    }
    int64_t iocp = raw_signed(iv->as.integer, 64);
    int ok = anl_os_iocp_post((long)iocp, kv->as.integer, bv->as.integer);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.iocp_cancel")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.iocp_cancel"); return NULL; }
    anl_eval_value *hv = frame_temp(ev, frame, items[1], items[1]);
    if (hv == NULL || hv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.iocp_cancel requires i64 handle");
      return NULL;
    }
    int64_t handle = raw_signed(hv->as.integer, 64);
    int ok = anl_os_iocp_cancel((long)handle);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.iocp_wait")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.iocp_wait"); return NULL; }
    anl_eval_value *iv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *tv = frame_temp(ev, frame, items[2], items[2]);
    if (iv == NULL || tv == NULL || iv->type->kind != ANL_SEM_INT ||
        tv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.iocp_wait requires i64, i64");
      return NULL;
    }
    int64_t iocp = raw_signed(iv->as.integer, 64);
    int64_t timeout_ms = raw_signed(tv->as.integer, 64);
    long r = anl_os_iocp_wait((long)iocp, (long)timeout_ms);
    return val_i64_keep_errno(ev, (int64_t)r);
  }
  if (atom_is(head, "os.iocp_event_key") ||
      atom_is(head, "os.iocp_event_bytes") ||
      atom_is(head, "os.iocp_event_status") ||
      atom_is(head, "os.iocp_event_token")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.iocp_event_*"); return NULL; }
    anl_eval_value *i = frame_temp(ev, frame, items[1], items[1]);
    if (i == NULL || i->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.iocp_event_* requires u64 index");
      return NULL;
    }
    uint64_t index = i->as.integer;
    uint64_t v;
    if (atom_is(head, "os.iocp_event_key"))
      v = anl_os_iocp_event_key(index);
    else if (atom_is(head, "os.iocp_event_bytes"))
      v = anl_os_iocp_event_bytes(index);
    else if (atom_is(head, "os.iocp_event_status"))
      v = anl_os_iocp_event_status(index);
    else
      v = anl_os_iocp_event_token(index);
    int saved = errno;
    anl_eval_value *rv = val_u64(ev, v);
    errno = saved;
    return rv;
  }
  if (atom_is(head, "os.iocp_close")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.iocp_close"); return NULL; }
    anl_eval_value *iv = frame_temp(ev, frame, items[1], items[1]);
    if (iv == NULL || iv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.iocp_close requires i64 iocp");
      return NULL;
    }
    int64_t iocp = raw_signed(iv->as.integer, 64);
    int ok = anl_os_iocp_close((long)iocp);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.iocp_overlapped_recv")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.iocp_overlapped_recv"); return NULL; }
    anl_eval_value *iv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *mv = frame_temp(ev, frame, items[3], items[3]);
    if (iv == NULL || fv == NULL || mv == NULL ||
        iv->type->kind != ANL_SEM_INT || fv->type->kind != ANL_SEM_INT ||
        mv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.iocp_overlapped_recv requires i64, i64, u64");
      return NULL;
    }
    int64_t iocp = raw_signed(iv->as.integer, 64);
    int64_t fd = raw_signed(fv->as.integer, 64);
    int ok = anl_os_iocp_overlapped_recv(iocp, fd, mv->as.integer);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.iocp_overlapped_send")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.iocp_overlapped_send"); return NULL; }
    anl_eval_value *iv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *dv = frame_temp(ev, frame, items[3], items[3]);
    if (iv == NULL || fv == NULL || dv == NULL ||
        iv->type->kind != ANL_SEM_INT || fv->type->kind != ANL_SEM_INT ||
        dv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.iocp_overlapped_send requires i64, i64, string");
      return NULL;
    }
    int64_t iocp = raw_signed(iv->as.integer, 64);
    int64_t fd = raw_signed(fv->as.integer, 64);
    int ok = anl_os_iocp_overlapped_send(
        iocp, fd, dv->as.string_value.data,
        (int64_t)dv->as.string_value.len);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.iocp_overlapped_accept")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.iocp_overlapped_accept"); return NULL; }
    anl_eval_value *iv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
    if (iv == NULL || fv == NULL ||
        iv->type->kind != ANL_SEM_INT || fv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.iocp_overlapped_accept requires i64, i64");
      return NULL;
    }
    int64_t iocp = raw_signed(iv->as.integer, 64);
    int64_t listen_fd = raw_signed(fv->as.integer, 64);
    int ok = anl_os_iocp_overlapped_accept(iocp, listen_fd);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.iocp_overlapped_connect")) {
    if (len != 5) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.iocp_overlapped_connect"); return NULL; }
    anl_eval_value *iv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *fv = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *ipv = frame_temp(ev, frame, items[3], items[3]);
    anl_eval_value *pv = frame_temp(ev, frame, items[4], items[4]);
    if (iv == NULL || fv == NULL || ipv == NULL || pv == NULL ||
        iv->type->kind != ANL_SEM_INT || fv->type->kind != ANL_SEM_INT ||
        ipv->type->kind != ANL_SEM_STRING || pv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
              "os.iocp_overlapped_connect requires i64, i64, string, u32");
      return NULL;
    }
    int64_t iocp = raw_signed(iv->as.integer, 64);
    int64_t fd = raw_signed(fv->as.integer, 64);
    uint32_t port = (uint32_t)(pv->as.integer & 0xffffffffu);
    int ok = anl_os_iocp_overlapped_connect(
        iocp, fd, ipv->as.string_value.data,
        (int64_t)ipv->as.string_value.len, port);
    return val_bool_keep_errno(ev, ok != 0);
  }
  if (atom_is(head, "os.iocp_event_fd")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.iocp_event_fd"); return NULL; }
    anl_eval_value *i = frame_temp(ev, frame, items[1], items[1]);
    if (i == NULL || i->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.iocp_event_fd requires u64 index");
      return NULL;
    }
    int64_t v = anl_os_iocp_event_fd(i->as.integer);
    return val_i64_keep_errno(ev, v);
  }
  if (atom_is(head, "os.iocp_recv_data")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid os.iocp_recv_data"); return NULL; }
    anl_eval_value *i = frame_temp(ev, frame, items[1], items[1]);
    if (i == NULL || i->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "os.iocp_recv_data requires u64 index");
      return NULL;
    }
    uint64_t index = i->as.integer;
    int64_t need = anl_os_iocp_recv_data(index, NULL, 0);
    if (need <= 0) return val_string_keep_errno(ev, "", 0);
    char *buf = (char *)ev_alloc(ev, (size_t)need, 1);
    if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    int64_t got = anl_os_iocp_recv_data(index, buf, need);
    if (got < 0) got = 0;
    if (got > need) got = need;
    return val_string_keep_errno(ev, buf, (size_t)got);
  }
  if (atom_is(head, "args.count")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid args.count"); return NULL; }
    return val_u64(ev, (uint64_t)g_eval_cmd_argc);
  }
  if (atom_is(head, "args.get")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid args.get"); return NULL; }
    anl_eval_value *iv = frame_temp(ev, frame, items[1], items[1]);
    if (iv == NULL || iv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "args.get requires u64"); return NULL; }
    uint64_t idx = iv->as.integer;
    if (idx >= (uint64_t)g_eval_cmd_argc || g_eval_cmd_args == NULL) return val_string(ev, "", 0);
    const char *s = g_eval_cmd_args[idx];
    size_t l = s != NULL ? strlen(s) : 0u;
    char *buf = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
    if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (l > 0u) memcpy(buf, s, l);
    return val_string(ev, buf, l);
  }
  if (atom_is(head, "env.get")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid env.get"); return NULL; }
    anl_eval_value *nv = frame_temp(ev, frame, items[1], items[1]);
    if (nv == NULL || nv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "env.get requires string"); return NULL; }
    char *nc = eval_cstr(ev, nv->as.string_value.data, nv->as.string_value.len);
    if (nc == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    const char *v = getenv(nc);
    if (v == NULL) return val_string(ev, "", 0);
    size_t l = strlen(v);
    char *buf = (char *)ev_alloc(ev, l > 0u ? l : 1u, 1);
    if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (l > 0u) memcpy(buf, v, l);
    return val_string(ev, buf, l);
  }
  if (atom_is(head, "env.has")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid env.has"); return NULL; }
    anl_eval_value *nv = frame_temp(ev, frame, items[1], items[1]);
    if (nv == NULL || nv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "env.has requires string"); return NULL; }
    char *nc = eval_cstr(ev, nv->as.string_value.data, nv->as.string_value.len);
    if (nc == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    return val_bool(ev, getenv(nc) != NULL);
  }
  if (atom_is(head, "env.unset")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid env.unset"); return NULL; }
    anl_eval_value *nv = frame_temp(ev, frame, items[1], items[1]);
    if (nv == NULL || nv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "env.unset requires string"); return NULL; }
    char *nc = eval_cstr(ev, nv->as.string_value.data, nv->as.string_value.len);
    if (nc == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    return val_bool(ev, unsetenv(nc) == 0);
  }
  if (atom_is(head, "env.set")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid env.set"); return NULL; }
    anl_eval_value *nv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *vv = frame_temp(ev, frame, items[2], items[2]);
    if (nv == NULL || vv == NULL || nv->type->kind != ANL_SEM_STRING || vv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "env.set requires strings"); return NULL;
    }
    char *nc = eval_cstr(ev, nv->as.string_value.data, nv->as.string_value.len);
    char *vc = eval_cstr(ev, vv->as.string_value.data, vv->as.string_value.len);
    if (nc == NULL || vc == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    return val_bool(ev, setenv(nc, vc, 1) == 0);
  }
  if (atom_is(head, "env.count")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid env.count"); return NULL; }
    return val_u64(ev, (uint64_t)anl_env_count());
  }
  if (atom_is(head, "env.entry_at")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid env.entry_at"); return NULL; }
    anl_eval_value *iv = frame_temp(ev, frame, items[1], items[1]);
    if (iv == NULL || iv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "env.entry_at requires u64"); return NULL; }
    uint64_t idx = iv->as.integer;
    if (idx > (uint64_t)INT64_MAX) return val_string(ev, "", 0);
    int64_t n = 0;
    char *buf = anl_env_entry_at((int64_t)idx, &n);
    if (buf == NULL || n <= 0) {
      if (buf != NULL) anl_process_free_buf(buf);
      return val_string(ev, "", 0);
    }
    char *copy = (char *)ev_alloc(ev, (size_t)n, 1);
    if (copy == NULL) { anl_process_free_buf(buf); ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    memcpy(copy, buf, (size_t)n);
    anl_process_free_buf(buf);
    return val_string(ev, copy, (size_t)n);
  }
  if (atom_is(head, "file.open")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file.open"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *mv = frame_temp(ev, frame, items[2], items[2]);
    if (pv == NULL || mv == NULL || pv->type->kind != ANL_SEM_STRING || mv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file.open requires strings"); return NULL;
    }
    char *pc = eval_cstr(ev, pv->as.string_value.data, pv->as.string_value.len);
    char *mc = eval_cstr(ev, mv->as.string_value.data, mv->as.string_value.len);
    if (pc == NULL || mc == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    FILE *fp = fopen(pc, mc);
    return val_i64(ev, fp != NULL ? (int64_t)(intptr_t)fp : (int64_t)-1);
  }
  if (atom_is(head, "file.read")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file.read"); return NULL; }
    anl_eval_value *fv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *nv = frame_temp(ev, frame, items[2], items[2]);
    if (fv == NULL || nv == NULL || fv->type->kind != ANL_SEM_INT || nv->type->kind != ANL_SEM_INT) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file.read requires fd and count"); return NULL;
    }
    FILE *fp = (FILE *)(intptr_t)raw_signed(fv->as.integer, 64);
    size_t want = (size_t)nv->as.integer;
    if (fp == NULL || want == 0) return val_string(ev, "", 0);
    char *buf = (char *)ev_alloc(ev, want, 1);
    if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    size_t got = fread(buf, 1, want, fp);
    return val_string(ev, buf, got);
  }
  if (atom_is(head, "file.write")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file.write"); return NULL; }
    anl_eval_value *fv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *dv = frame_temp(ev, frame, items[2], items[2]);
    if (fv == NULL || dv == NULL || fv->type->kind != ANL_SEM_INT || dv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file.write requires fd and string"); return NULL;
    }
    FILE *fp = (FILE *)(intptr_t)raw_signed(fv->as.integer, 64);
    if (fp == NULL) return val_i64(ev, -1);
    size_t wrote = fwrite(dv->as.string_value.data, 1, dv->as.string_value.len, fp);
    return val_i64(ev, (int64_t)wrote);
  }
  if (atom_is(head, "file.flush") || atom_is(head, "file.close")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file flush/close"); return NULL; }
    anl_eval_value *fv = frame_temp(ev, frame, items[1], items[1]);
    if (fv == NULL || fv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid fd"); return NULL; }
    FILE *fp = (FILE *)(intptr_t)raw_signed(fv->as.integer, 64);
    if (fp == NULL) return val_i64(ev, -1);
    int rc = atom_is(head, "file.flush") ? fflush(fp) : fclose(fp);
    return val_i64(ev, rc == 0 ? 0 : -1);
  }
  if (atom_is(head, "file.seek")) {
    if (len != 4) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file.seek"); return NULL; }
    anl_eval_value *fv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *ov = frame_temp(ev, frame, items[2], items[2]);
    anl_eval_value *wv = frame_temp(ev, frame, items[3], items[3]);
    if (fv == NULL || ov == NULL || wv == NULL) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file.seek"); return NULL; }
    FILE *fp = (FILE *)(intptr_t)raw_signed(fv->as.integer, 64);
    if (fp == NULL) return val_i64(ev, -1);
    if (fseek(fp, (long)raw_signed(ov->as.integer, 64), (int)wv->as.integer) != 0) return val_i64(ev, -1);
    return val_i64(ev, (int64_t)ftell(fp));
  }
  if (atom_is(head, "file.read_all")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file.read_all"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    if (pv == NULL || pv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file.read_all requires string"); return NULL; }
    char *pc = eval_cstr(ev, pv->as.string_value.data, pv->as.string_value.len);
    if (pc == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    FILE *fp = fopen(pc, "rb");
    if (fp == NULL) return val_string(ev, "", 0);
    if (fseek(fp, 0, SEEK_END) != 0) { fclose(fp); return val_string(ev, "", 0); }
    long sz = ftell(fp);
    if (sz < 0) { fclose(fp); return val_string(ev, "", 0); }
    rewind(fp);
    char *buf = (char *)ev_alloc(ev, sz > 0 ? (size_t)sz : 1u, 1);
    if (buf == NULL) { fclose(fp); ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    size_t got = sz > 0 ? fread(buf, 1, (size_t)sz, fp) : 0u;
    fclose(fp);
    return val_string(ev, buf, got);
  }
  if (atom_is(head, "file.write_all") || atom_is(head, "file.append_all")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file write_all"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *dv = frame_temp(ev, frame, items[2], items[2]);
    if (pv == NULL || dv == NULL || pv->type->kind != ANL_SEM_STRING || dv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file write_all requires strings"); return NULL;
    }
    char *pc = eval_cstr(ev, pv->as.string_value.data, pv->as.string_value.len);
    if (pc == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    FILE *fp = fopen(pc, atom_is(head, "file.write_all") ? "wb" : "ab");
    if (fp == NULL) return val_bool(ev, false);
    size_t want = dv->as.string_value.len;
    size_t wrote = want > 0 ? fwrite(dv->as.string_value.data, 1, want, fp) : 0u;
    int cr = fclose(fp);
    return val_bool(ev, wrote == want && cr == 0);
  }
  if (atom_is(head, "file.exists")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file.exists"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    if (pv == NULL || pv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file.exists requires string"); return NULL; }
    char *pc = eval_cstr(ev, pv->as.string_value.data, pv->as.string_value.len);
    if (pc == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    FILE *fp = fopen(pc, "rb");
    if (fp == NULL) return val_bool(ev, false);
    fclose(fp);
    return val_bool(ev, true);
  }
  if (atom_is(head, "file.last_error")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file.last_error"); return NULL; }
    return val_i64(ev, (int64_t)errno);
  }
  if (atom_is(head, "file.mkdir") || atom_is(head, "file.rmdir")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file mkdir/rmdir"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    if (pv == NULL || pv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file mkdir/rmdir requires string"); return NULL; }
    char *pc = eval_cstr(ev, pv->as.string_value.data, pv->as.string_value.len);
    if (pc == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    int rc = atom_is(head, "file.mkdir") ? mkdir(pc, 0755) : rmdir(pc);
    return val_bool(ev, rc == 0);
  }
  if (atom_is(head, "file.remove")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file.remove"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    if (pv == NULL || pv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file.remove requires string"); return NULL; }
    char *pc = eval_cstr(ev, pv->as.string_value.data, pv->as.string_value.len);
    if (pc == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    return val_bool(ev, remove(pc) == 0);
  }
  if (atom_is(head, "file.rename")) {
    if (len != 3) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file.rename"); return NULL; }
    anl_eval_value *av = frame_temp(ev, frame, items[1], items[1]);
    anl_eval_value *bv = frame_temp(ev, frame, items[2], items[2]);
    if (av == NULL || bv == NULL || av->type->kind != ANL_SEM_STRING || bv->type->kind != ANL_SEM_STRING) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file.rename requires strings"); return NULL;
    }
    char *ac = eval_cstr(ev, av->as.string_value.data, av->as.string_value.len);
    char *bc = eval_cstr(ev, bv->as.string_value.data, bv->as.string_value.len);
    if (ac == NULL || bc == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    return val_bool(ev, rename(ac, bc) == 0);
  }
  if (atom_is(head, "file.size")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid file.size"); return NULL; }
    anl_eval_value *pv = frame_temp(ev, frame, items[1], items[1]);
    if (pv == NULL || pv->type->kind != ANL_SEM_STRING) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "file.size requires string"); return NULL; }
    char *pc = eval_cstr(ev, pv->as.string_value.data, pv->as.string_value.len);
    if (pc == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    FILE *fp = fopen(pc, "rb");
    if (fp == NULL) return val_i64(ev, -1);
    if (fseek(fp, 0, SEEK_END) != 0) { fclose(fp); return val_i64(ev, -1); }
    long sz = ftell(fp);
    fclose(fp);
    return val_i64(ev, sz < 0 ? -1 : (int64_t)sz);
  }
  if (atom_is(head, "stdin.read")) {
    if (len != 2) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid stdin.read"); return NULL; }
    anl_eval_value *nv = frame_temp(ev, frame, items[1], items[1]);
    if (nv == NULL || nv->type->kind != ANL_SEM_INT) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "stdin.read requires u64"); return NULL; }
    size_t want = (size_t)nv->as.integer;
    if (want == 0) return val_string(ev, "", 0);
    char *buf = (char *)ev_alloc(ev, want, 1);
    if (buf == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    size_t got = fread(buf, 1, want, stdin);
    return val_string(ev, buf, got);
  }
  if (atom_is(head, "stdin.read_line")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid stdin.read_line"); return NULL; }
    size_t cap = 64u, n = 0u;
    char *tmp = (char *)malloc(cap);
    if (tmp == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    int ch;
    while ((ch = fgetc(stdin)) != EOF) {
      if (ch == '\n') break;
      if (n + 1u >= cap) {
        cap *= 2u;
        char *nt = (char *)realloc(tmp, cap);
        if (nt == NULL) { free(tmp); ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
        tmp = nt;
      }
      tmp[n++] = (char)ch;
    }
    if (n > 0u && tmp[n - 1u] == '\r') n--;
    char *buf = (char *)ev_alloc(ev, n > 0u ? n : 1u, 1);
    if (buf == NULL) { free(tmp); ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (n > 0u) memcpy(buf, tmp, n);
    free(tmp);
    return val_string(ev, buf, n);
  }
  if (atom_is(head, "stdin.read_all")) {
    if (len != 1) { ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid stdin.read_all"); return NULL; }
    size_t cap = 4096u, n = 0u;
    char *tmp = (char *)malloc(cap);
    if (tmp == NULL) { ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    for (;;) {
      if (n == cap) {
        cap *= 2u;
        char *nt = (char *)realloc(tmp, cap);
        if (nt == NULL) { free(tmp); ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
        tmp = nt;
      }
      size_t got = fread(tmp + n, 1, cap - n, stdin);
      n += got;
      if (got == 0u) break;
    }
    char *buf = (char *)ev_alloc(ev, n > 0u ? n : 1u, 1);
    if (buf == NULL) { free(tmp); ev_fail(ev, form, ANL_DIAG_OUT_OF_MEMORY, "out of memory"); return NULL; }
    if (n > 0u) memcpy(buf, tmp, n);
    free(tmp);
    return val_string(ev, buf, n);
  }
  if (atom_is(head, "print")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid print");
      return NULL;
    }
    if (items[1]->kind == ANL_SEXPR_STRING) {
      if (items[1]->as.string.len > 0)
        fwrite(items[1]->as.string.data, 1, items[1]->as.string.len, stdout);
      fflush(stdout);
      return val_unit(ev);
    }
    anl_eval_value *v = frame_temp(ev, frame, items[1], items[1]);
    if (v == NULL) return NULL;
    if (v->type->kind == ANL_SEM_STRING) {
      if (v->as.string_value.len > 0)
        fwrite(v->as.string_value.data, 1, v->as.string_value.len, stdout);
    } else if (v->type->kind == ANL_SEM_BOOL)
      fputs(v->as.boolean ? "true" : "false", stdout);
    else if (v->type->kind == ANL_SEM_INT) {
      if (v->type->is_signed)
        printf("%lld", (long long)raw_signed(v->as.integer, v->type->bits));
      else printf("%llu", (unsigned long long)v->as.integer);
    } else if (v->type->kind == ANL_SEM_FLOAT) printf("%g", v->as.floating);
    fflush(stdout);
    return val_unit(ev);
  }
  if (atom_is(head, "eprint")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid eprint");
      return NULL;
    }
    if (items[1]->kind == ANL_SEXPR_STRING) {
      if (items[1]->as.string.len > 0)
        fwrite(items[1]->as.string.data, 1, items[1]->as.string.len, stderr);
      fflush(stderr);
      return val_unit(ev);
    }
    anl_eval_value *v = frame_temp(ev, frame, items[1], items[1]);
    if (v == NULL) return NULL;
    if (v->type->kind == ANL_SEM_STRING) {
      if (v->as.string_value.len > 0)
        fwrite(v->as.string_value.data, 1, v->as.string_value.len, stderr);
    } else if (v->type->kind == ANL_SEM_BOOL)
      fputs(v->as.boolean ? "true" : "false", stderr);
    else if (v->type->kind == ANL_SEM_INT) {
      if (v->type->is_signed)
        fprintf(stderr, "%lld", (long long)raw_signed(v->as.integer, v->type->bits));
      else fprintf(stderr, "%llu", (unsigned long long)v->as.integer);
    } else if (v->type->kind == ANL_SEM_FLOAT) fprintf(stderr, "%g", v->as.floating);
    fflush(stderr);
    return val_unit(ev);
  }
  if (atom_is(head, "check.cond")) {
    if (len != 2) {
      ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid check.cond");
      return NULL;
    }
    anl_eval_value *cond = frame_temp(ev, frame, items[1], items[1]);
    if (cond == NULL) {
      return NULL;
    }
    if (!cond->as.boolean) {
      return eval_proven_trap(ev, ANL_TRAP_CONTRACT_MESSAGE);
    }
    return val_unit(ev);
  }
  if (atom_is(head, "call.extern") || atom_is(head, "call.fnptr") ||
      atom_is(head, "ffi.make") || atom_is(head, "ffi.get") ||
      atom_is(head, "export.fnptr") || atom_is(head, "lib.open") ||
      atom_is(head, "lib.symbol") || atom_is(head, "lib.close") ||
      atom_is(head, "extern.global.get") ||
      atom_is(head, "extern.global.set")) {
    return eval_ffi_op(ev, frame, form);
  }
  ev_fail(ev, form, ANL_DIAG_UNSUPPORTED, "unsupported instruction in eval");
  return NULL;
}

static bool exec_instruction(anl_eval_ctx *ev, anl_eval_frame *frame,
                             const anl_sexpr *form) {
  if (!is_list(form) || form->as.list.len == 0) {
    return ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid instruction");
  }
  if (is_form(form, "defer")) {
    if (form->as.list.len < 2) {
      return ev_fail(ev, form, ANL_DIAG_TYPE_INVALID,
                     "defer requires at least one instruction");
    }
    for (size_t i = 1; i < form->as.list.len; ++i) {
      if (!exec_instruction(ev, frame, form->as.list.items[i])) {
        return false;
      }
    }
    return true;
  }
  if (is_form(form, "let")) {
    if (form->as.list.len != 3) {
      return ev_fail(ev, form, ANL_DIAG_TYPE_INVALID, "invalid let");
    }
    anl_eval_value *v = eval_op(ev, frame, form->as.list.items[2]);
    if (v == NULL) {
      return false;
    }
    return frame_set_temp(ev, frame, form->as.list.items[1], v);
  }
  (void)eval_op(ev, frame, form);
  return !ev->failed;
}

static void eval_release_frame_allocs(anl_eval_frame *frame) {
  if (frame == NULL || frame->local_allocs == NULL) {
    return;
  }
  for (size_t i = 0; i < frame->local_count; ++i) {
    eval_alloc *a = frame->local_allocs[i];
    if (a != NULL && a->state == EVAL_ALLOC_ALIVE) {
      a->state = EVAL_ALLOC_FREED;
    }
  }
}

static bool eval_function(anl_eval_ctx *ev, const char *name, size_t name_len,
                          anl_eval_value **args, size_t arg_count,
                          anl_eval_value **out) {
  *out = NULL;
  if (ev->depth >= ANL_EVAL_MAX_DEPTH) {
    return ev_fail(ev, NULL, ANL_DIAG_E_CONTROL_FLOW, "call depth limit exceeded");
  }
  const anl_sexpr *decl = find_function_decl(ev->chk, name, name_len);
  if (decl == NULL) {
    return ev_fail(ev, NULL, ANL_DIAG_UNKNOWN_NAME, "unknown eval function");
  }
  anl_fn_ctx *fc = ev->chk->checked_functions;
  while (fc != NULL && fc->fn != decl) {
    fc = fc->next_checked;
  }
  if (fc == NULL || fc->blocks == NULL) {
    return ev_fail(ev, decl, ANL_DIAG_UNSUPPORTED,
                   "function has no Core body for evaluation");
  }
  ev->depth += 1;

  anl_eval_frame frame;
  memset(&frame, 0, sizeof(frame));
  frame.eval = ev;
  frame.fc = fc;
  size_t local_count = 0;
  for (const anl_local_binding *l = fc->locals; l != NULL; l = l->next) {
    local_count += 1;
  }
  frame.local_count = local_count;
  frame.local_values = (anl_eval_value **)ev_alloc(
      ev, local_count * sizeof(anl_eval_value *), _Alignof(anl_eval_value *));
  frame.local_allocs = (eval_alloc **)ev_alloc(
      ev, local_count * sizeof(eval_alloc *), _Alignof(eval_alloc *));
  frame.locals = (anl_eval_local *)ev_alloc(
      ev, local_count * sizeof(anl_eval_local), _Alignof(anl_eval_local));
  if (frame.locals != NULL) {
    memset(frame.locals, 0, local_count * sizeof(anl_eval_local));
  }
  if (local_count > 0 &&
      (frame.local_values == NULL || frame.local_allocs == NULL ||
       frame.locals == NULL)) {
    ev->depth -= 1;
    return false;
  }
  if (frame.local_values != NULL) {
    memset(frame.local_values, 0, local_count * sizeof(anl_eval_value *));
  }
  if (frame.local_allocs != NULL) {
    memset(frame.local_allocs, 0, local_count * sizeof(eval_alloc *));
  }
  size_t li = 0;
  for (const anl_local_binding *l = fc->locals; l != NULL; l = l->next) {
    frame.locals[li].name = l->name;
    frame.locals[li].index = li;
    li += 1;
  }

  size_t temp_count = 0;
  for (const anl_temp_binding *t = fc->temps; t != NULL; t = t->next) {
    temp_count += 1;
  }
  frame.temp_count = temp_count;
  frame.temps = (anl_eval_temp *)ev_alloc(
      ev, temp_count * sizeof(anl_eval_temp), _Alignof(anl_eval_temp));
  if (temp_count > 0 && frame.temps == NULL) {
    ev->depth -= 1;
    return false;
  }
  if (frame.temps != NULL) {
    memset(frame.temps, 0, temp_count * sizeof(anl_eval_temp));
  }
  size_t ti = 0;
  for (const anl_temp_binding *t = fc->temps; t != NULL; t = t->next) {
    frame.temps[ti].name = t->name;
    frame.temps[ti].value = NULL;
    ti += 1;
  }

  const anl_sexpr *params = find_fn_field(fc->fn, "params");
  if (params == NULL || params->as.list.len - 1u != arg_count) {
    eval_release_frame_allocs(&frame);
    ev->depth -= 1;
    return ev_fail(ev, decl, ANL_DIAG_TYPE_MISMATCH,
                   "evaluation argument count mismatch");
  }
  for (size_t i = 0; i < arg_count; ++i) {
    const anl_sexpr *name_atom = params->as.list.items[i + 1]->as.list.items[0];
    int slot = -1;
    for (size_t j = 0; j < frame.local_count; ++j) {
      if (atoms_equal(frame.locals[j].name, name_atom)) {
        slot = (int)frame.locals[j].index;
        break;
      }
    }
    if (slot < 0) {
      eval_release_frame_allocs(&frame);
      ev->depth -= 1;
      return ev_fail(ev, name_atom, ANL_DIAG_UNKNOWN_NAME,
                     "parameter local missing in frame");
    }
    frame.local_values[slot] = args[i];
  }

  size_t block = 0;
  for (;;) {
    const anl_sexpr *block_form = fc->blocks[block].form;
    const size_t blen = block_form->as.list.len;
    for (size_t j = 2; j + 1 < blen; ++j) {
      ev->steps += 1;
      if (ev->steps > ANL_EVAL_MAX_STEPS) {
        eval_release_frame_allocs(&frame);
        ev->depth -= 1;
        return ev_fail(ev, block_form, ANL_DIAG_E_CONTROL_FLOW,
                       "execution step limit exceeded");
      }
      if (!exec_instruction(ev, &frame, block_form->as.list.items[j])) {
        eval_release_frame_allocs(&frame);
        ev->depth -= 1;
        return false;
      }
    }
    const anl_sexpr *term = block_form->as.list.items[blen - 1];
    const anl_sexpr **t = (const anl_sexpr **)term->as.list.items;
    if (is_form(term, "return")) {
      if (term->as.list.len == 2) {
        *out = frame_temp(ev, &frame, t[1], t[1]);
      } else {
        *out = val_unit(ev);
      }
      eval_release_frame_allocs(&frame);
      ev->depth -= 1;
      return *out != NULL && !ev->failed;
    }
    if (is_form(term, "br")) {
      size_t target = 0;
      if (!find_block_index(fc, t[1], &target)) {
        eval_release_frame_allocs(&frame);
        ev->depth -= 1;
        return ev_fail(ev, term, ANL_DIAG_E_CONTROL_FLOW,
                       "unknown branch target");
      }
      block = target;
      continue;
    }
    if (is_form(term, "switch")) {
      anl_eval_value *scrutinee = frame_temp(ev, &frame, t[1], t[1]);
      if (scrutinee == NULL) {
        eval_release_frame_allocs(&frame);
        ev->depth -= 1;
        return false;
      }
      const anl_sexpr *default_label = NULL;
      const anl_sexpr *chosen = NULL;
      for (size_t i = 2; i < term->as.list.len; ++i) {
        const anl_sexpr *branch = t[i];
        const anl_sexpr **b = (const anl_sexpr **)branch->as.list.items;
        if (atom_is(b[0], "case")) {
          if (switch_case_matches(scrutinee, b[1])) {
            chosen = b[2];
            break;
          }
        } else if (atom_is(b[0], "default")) {
          default_label = b[1];
        }
      }
      if (chosen == NULL) {
        chosen = default_label;
      }
      size_t target = 0;
      if (chosen == NULL || !find_block_index(fc, chosen, &target)) {
        eval_release_frame_allocs(&frame);
        ev->depth -= 1;
        return ev_fail(ev, term, ANL_DIAG_E_CONTROL_FLOW,
                       "switch has no matching target");
      }
      block = target;
      continue;
    }
    if (is_form(term, "abort")) {
      ev->aborted = true;
      eval_release_frame_allocs(&frame);
      ev->depth -= 1;
      return ev_fail(ev, term, ANL_DIAG_E_CONTROL_FLOW, "program aborted");
    }
    eval_release_frame_allocs(&frame);
    ev->depth -= 1;
    return ev_fail(ev, term, ANL_DIAG_E_CONTROL_FLOW, "unknown terminator");
  }
}

anl_status anl_core_eval_args(const anl_checked_program *program,
                            const char *function_name,
                            size_t function_name_len,
                            const anl_eval_arg *args, size_t arg_count,
                            anl_arena *runtime_arena, anl_eval_value **out,
                            anl_diag_list *diags) {
  if (out != NULL) {
    *out = NULL;
  }
  if (program == NULL || program->checker == NULL || function_name == NULL ||
      runtime_arena == NULL || out == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  anl_eval_ctx ev;
  memset(&ev, 0, sizeof(ev));
  g_eval_trap_message[0] = '\0';
  g_eval_trap_exit_code = 1;
  ev.chk = program->checker;
  ev.arena = runtime_arena;
  ev.diags = diags;
  ev.sync_thread = 1u;
  ev.sync_next_thread_id = 2u;

  anl_status status = ANL_OK;
  anl_eval_value *result = NULL;
  const anl_sexpr *decl = find_function_decl(ev.chk, function_name,
                                            function_name_len);
  if (decl == NULL) {
    ev_fail(&ev, NULL, ANL_DIAG_UNKNOWN_NAME, "unknown eval function");
    status = ev.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    goto done;
  }
  const anl_sexpr *params = find_fn_field(decl, "params");
  if (params == NULL || params->as.list.len - 1u != arg_count) {
    ev_fail(&ev, decl, ANL_DIAG_TYPE_MISMATCH,
            "evaluation argument count mismatch");
    status = ev.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    goto done;
  }
  anl_eval_value **values = NULL;
  if (arg_count > 0) {
    values = (anl_eval_value **)ev_alloc(
        &ev, arg_count * sizeof(anl_eval_value *),
        _Alignof(anl_eval_value *));
    if (values == NULL) {
      status = ANL_ERR_OOM;
      goto done;
    }
    for (size_t i = 0; i < arg_count; ++i) {
      anl_sem_type *ptype = NULL;
      if (!eval_resolve_type(
              &ev, params->as.list.items[i + 1]->as.list.items[1], &ptype)) {
        status = ev.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
        goto done;
      }
      if (ptype->kind == ANL_SEM_BOOL && args[i].is_bool) {
        values[i] = val_bool(&ev, args[i].boolean);
      } else if (ptype->kind == ANL_SEM_INT && !args[i].is_bool &&
                 ptype->bits <= 64) {
        values[i] = val_int(&ev, ptype, args[i].integer);
      } else {
        ev_fail(&ev, decl, ANL_DIAG_TYPE_MISMATCH,
                "unsupported or mismatched evaluation argument");
        status = ev.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
        goto done;
      }
      if (values[i] == NULL) {
        status = ev.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
        goto done;
      }
    }
  }
  if (!eval_function(&ev, function_name, function_name_len, values,
                     arg_count, &result)) {
    status = ev.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    goto done;
  }
  *out = result;
done:
  eval_ffi_libs_close(&ev);
  return status;
}

anl_status anl_core_eval(const anl_checked_program *program,
                       const char *function_name, size_t function_name_len,
                       anl_arena *runtime_arena, anl_eval_value **out,
                       anl_diag_list *diags) {
  return anl_core_eval_args(program, function_name, function_name_len, NULL, 0,
                           runtime_arena, out, diags);
}

bool anl_eval_value_is_unit(const anl_eval_value *value) {
  return value != NULL && value->type != NULL &&
         value->type->kind == ANL_SEM_UNIT;
}

bool anl_eval_value_as_bool(const anl_eval_value *value, bool *out) {
  if (value == NULL || out == NULL || value->type == NULL ||
      value->type->kind != ANL_SEM_BOOL) {
    return false;
  }
  *out = value->as.boolean;
  return true;
}

bool anl_eval_value_as_i64(const anl_eval_value *value, int64_t *out) {
  if (value == NULL || out == NULL || value->type == NULL ||
      value->type->kind != ANL_SEM_INT || !value->type->is_signed ||
      value->type->bits > 64) {
    return false;
  }
  *out = raw_signed(value->as.integer, value->type->bits);
  return true;
}

bool anl_eval_value_as_u64(const anl_eval_value *value, uint64_t *out) {
  if (value == NULL || out == NULL || value->type == NULL ||
      value->type->kind != ANL_SEM_INT || value->type->is_signed ||
      value->type->bits > 64) {
    return false;
  }
  *out = value->as.integer & int_mask(value->type->bits);
  return true;
}

bool anl_eval_value_as_f64(const anl_eval_value *value, double *out) {
  if (value == NULL || out == NULL || value->type == NULL ||
      value->type->kind != ANL_SEM_FLOAT) {
    return false;
  }
  *out = value->as.floating;
  return true;
}
