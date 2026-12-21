#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define ANL_CORO_MAGIC 0x5543524f
#define ANL_CORO_MAX_SLOTS 256

/* Typed slot codes shared by the interpreter runtime, the Core builtins and
   the LLVM lowering (see docs/COROUTINES.md).  Descriptor string characters:
     'c' i8    'B' u8    'b' bool
     'h' i16   'H' u16
     'i' i32   'I' u32
     'l' i64   'L' u64
     'f' f32   'd' f64
   Float slots store raw IEEE-754 bit patterns (low 32 bits for f32) and
   are transported through the typed API as uint64_t bit patterns, never as
   numeric i64 conversions. */
typedef enum anl_coro_type_code {
  ANL_CORO_T_I8 = 0,
  ANL_CORO_T_U8 = 1,
  ANL_CORO_T_BOOL = 2,
  ANL_CORO_T_I16 = 3,
  ANL_CORO_T_U16 = 4,
  ANL_CORO_T_I32 = 5,
  ANL_CORO_T_U32 = 6,
  ANL_CORO_T_I64 = 7,
  ANL_CORO_T_U64 = 8,
  ANL_CORO_T_F32 = 9,
  ANL_CORO_T_F64 = 10
} anl_coro_type_code;

/* Runtime state header layout mirrored by LLVM `%anl.coro.state`:
   { i32, i32, i64, i64, i64, i64, ptr } (48 bytes, align 8). */
typedef struct anl_coro_handle {
  uint32_t magic;
  uint32_t nslots;
  int64_t state;
  int64_t done;
  uint64_t data_offset;
  uint64_t data_size;
  struct anl_coro_handle *next_live;
  /* descriptor table starts at offset 48; each entry is
     anl_coro_slot_desc (8 bytes, mirrored by LLVM `%anl.coro.slot`);
     slot payload starts at offset data_offset (8-byte aligned). */
} anl_coro_handle;

/* Slot descriptor layout mirrored by LLVM `%anl.coro.slot`:
   { i8, i8, i8, i8, i32 } (8 bytes, align 4). */
typedef struct anl_coro_slot_desc {
  uint8_t type;
  uint8_t width;
  uint8_t align;
  uint8_t reserved;
  uint32_t offset;
} anl_coro_slot_desc;

_Static_assert(sizeof(anl_coro_handle) == 48u, "coro header layout");
_Static_assert(sizeof(anl_coro_slot_desc) == 8u, "coro slot desc layout");

/* Thread-local liveness list: forged/stale handles are rejected by pointer
   membership before any dereference, so invalid handles are safe (no crash or
   use-after-free). Valid handles are only used from their owning thread. */
static _Thread_local anl_coro_handle *g_coro_live = NULL;

static bool coro_type_info(uint8_t type, uint8_t *width, uint8_t *align,
                           bool *is_signed, bool *is_bool) {
  switch (type) {
    case ANL_CORO_T_I8: *width = 1; *align = 1; *is_signed = true; *is_bool = false; return true;
    case ANL_CORO_T_U8: *width = 1; *align = 1; *is_signed = false; *is_bool = false; return true;
    case ANL_CORO_T_BOOL: *width = 1; *align = 1; *is_signed = false; *is_bool = true; return true;
    case ANL_CORO_T_I16: *width = 2; *align = 2; *is_signed = true; *is_bool = false; return true;
    case ANL_CORO_T_U16: *width = 2; *align = 2; *is_signed = false; *is_bool = false; return true;
    case ANL_CORO_T_I32: *width = 4; *align = 4; *is_signed = true; *is_bool = false; return true;
    case ANL_CORO_T_U32: *width = 4; *align = 4; *is_signed = false; *is_bool = false; return true;
    case ANL_CORO_T_I64: *width = 8; *align = 8; *is_signed = true; *is_bool = false; return true;
    case ANL_CORO_T_U64: *width = 8; *align = 8; *is_signed = false; *is_bool = false; return true;
    case ANL_CORO_T_F32: *width = 4; *align = 4; *is_signed = false; *is_bool = false; return true;
    case ANL_CORO_T_F64: *width = 8; *align = 8; *is_signed = false; *is_bool = false; return true;
    default: return false;
  }
}

static bool coro_desc_char_code(uint8_t ch, uint8_t *out) {
  switch (ch) {
    case 'c': *out = ANL_CORO_T_I8; return true;
    case 'B': *out = ANL_CORO_T_U8; return true;
    case 'b': *out = ANL_CORO_T_BOOL; return true;
    case 'h': *out = ANL_CORO_T_I16; return true;
    case 'H': *out = ANL_CORO_T_U16; return true;
    case 'i': *out = ANL_CORO_T_I32; return true;
    case 'I': *out = ANL_CORO_T_U32; return true;
    case 'l': *out = ANL_CORO_T_I64; return true;
    case 'L': *out = ANL_CORO_T_U64; return true;
    case 'f': *out = ANL_CORO_T_F32; return true;
    case 'd': *out = ANL_CORO_T_F64; return true;
    default: return false;
  }
}

static uint64_t coro_align_up(uint64_t value, uint64_t align) {
  if (align <= 1u) return value;
  uint64_t rem = value % align;
  if (rem == 0u) return value;
  return value + (align - rem);
}

static anl_coro_slot_desc *coro_desc(anl_coro_handle *c, int64_t idx) {
  return (anl_coro_slot_desc *)((uint8_t *)c + sizeof(*c)) + (size_t)idx;
}

static anl_coro_handle *coro_check(void *h) {
  if (!h) return NULL;
  for (anl_coro_handle *p = g_coro_live; p != NULL; p = p->next_live) {
    if ((void *)p == h) {
      if (p->magic != ANL_CORO_MAGIC || p->nslots > ANL_CORO_MAX_SLOTS)
        return NULL;
      uint64_t desc_bytes = (uint64_t)p->nslots * sizeof(anl_coro_slot_desc);
      uint64_t min_off = (uint64_t)sizeof(*p);
      if (desc_bytes > UINT64_MAX - min_off) return NULL;
      min_off += desc_bytes;
      if (p->data_offset < min_off || p->data_offset % 8u != 0u) return NULL;
      if (p->data_size > UINT64_MAX - p->data_offset) return NULL;
      return p;
    }
  }
  return NULL;
}

static void *coro_alloc(int64_t initial_state, int64_t nslots,
                        const uint8_t *types) {
  if (nslots < 0 || nslots > ANL_CORO_MAX_SLOTS) return NULL;
  const uint64_t desc_size = sizeof(anl_coro_slot_desc);
  uint64_t desc_bytes = (uint64_t)nslots * desc_size;
  uint64_t data_offset = coro_align_up(sizeof(anl_coro_handle) + desc_bytes, 8u);
  uint64_t off = 0;
  uint8_t widths[ANL_CORO_MAX_SLOTS];
  uint8_t aligns[ANL_CORO_MAX_SLOTS];
  uint8_t codes[ANL_CORO_MAX_SLOTS];
  for (int64_t i = 0; i < nslots; ++i) {
    uint8_t code = types != NULL ? types[i] : (uint8_t)ANL_CORO_T_I64;
    uint8_t w = 0, a = 0;
    bool sg = false, bl = false;
    if (!coro_type_info(code, &w, &a, &sg, &bl)) return NULL;
    if (off > UINT64_MAX - (uint64_t)a) return NULL;
    off = coro_align_up(off, a);
    if (off > UINT64_MAX - (uint64_t)w) return NULL;
    widths[i] = w;
    aligns[i] = a;
    codes[i] = code;
    off += w;
  }
  uint64_t data_size = off;
  if (data_offset > UINT64_MAX - data_size) return NULL;
  uint64_t total = data_offset + data_size;
  anl_coro_handle *c = (anl_coro_handle *)calloc(1u, (size_t)total);
  if (!c) return NULL;
  c->magic = ANL_CORO_MAGIC;
  c->nslots = (uint32_t)nslots;
  c->state = initial_state;
  c->done = 0;
  c->data_offset = data_offset;
  c->data_size = data_size;
  off = 0;
  for (int64_t i = 0; i < nslots; ++i) {
    off = coro_align_up(off, aligns[i]);
    anl_coro_slot_desc *d = coro_desc(c, i);
    d->type = codes[i];
    d->width = widths[i];
    d->align = aligns[i];
    d->reserved = 0;
    d->offset = (uint32_t)off;
    off += widths[i];
  }
  c->next_live = g_coro_live;
  g_coro_live = c;
  return c;
}

void *anl_coro_new(int64_t initial_state, int64_t nslots) {
  return coro_alloc(initial_state, nslots, NULL);
}

void *anl_coro_new_typed(int64_t initial_state, int64_t nslots,
                         const uint8_t *types, int64_t types_len) {
  if (nslots < 0 || nslots > ANL_CORO_MAX_SLOTS) return NULL;
  if (types_len != nslots) return NULL;
  if (nslots > 0 && types == NULL) return NULL;
  uint8_t codes[ANL_CORO_MAX_SLOTS];
  for (int64_t i = 0; i < nslots; ++i) {
    if (!coro_desc_char_code(types[i], &codes[i])) return NULL;
  }
  return coro_alloc(initial_state, nslots, codes);
}

void anl_coro_free(void *h) {
  anl_coro_handle *c = coro_check(h);
  if (!c) return;
  anl_coro_handle **pp = &g_coro_live;
  while (*pp != NULL && *pp != c) pp = &(*pp)->next_live;
  if (*pp != c) return;
  *pp = c->next_live;
  c->next_live = NULL;
  c->magic = 0;
  free(c);
}

int64_t anl_coro_get_state(void *h) {
  anl_coro_handle *c = coro_check(h);
  return c ? c->state : -1;
}

void anl_coro_set_state(void *h, int64_t state) {
  anl_coro_handle *c = coro_check(h);
  if (c) c->state = state;
}

static bool coro_slot_read(anl_coro_handle *c, int64_t idx, uint8_t code,
                           uint64_t *out) {
  if (!c || idx < 0 || (uint64_t)idx >= (uint64_t)c->nslots) return false;
  const anl_coro_slot_desc *d = coro_desc(c, idx);
  uint8_t w = 0, a = 0;
  bool sg = false, bl = false;
  if (!coro_type_info(d->type, &w, &a, &sg, &bl)) return false;
  if (d->type != code || d->width != w || d->align != a) return false;
  if ((uint64_t)d->offset > c->data_size ||
      (uint64_t)w > c->data_size - (uint64_t)d->offset)
    return false;
  const uint8_t *data = (const uint8_t *)c + c->data_offset + d->offset;
  uint64_t raw = 0;
  for (uint8_t k = 0; k < w; ++k)
    raw |= (uint64_t)data[k] << (8u * k);
  if (bl) {
    raw = raw != 0u ? 1u : 0u;
  } else if (sg && w < 8u) {
    uint64_t sign = (uint64_t)1u << (8u * w - 1u);
    if (raw & sign) raw |= ~(UINT64_MAX >> (64u - 8u * w));
  }
  *out = raw;
  return true;
}

static bool coro_slot_write(anl_coro_handle *c, int64_t idx, uint8_t code,
                            uint64_t value) {
  if (!c || idx < 0 || (uint64_t)idx >= (uint64_t)c->nslots) return false;
  const anl_coro_slot_desc *d = coro_desc(c, idx);
  uint8_t w = 0, a = 0;
  bool sg = false, bl = false;
  if (!coro_type_info(d->type, &w, &a, &sg, &bl)) return false;
  if (d->type != code || d->width != w || d->align != a) return false;
  if ((uint64_t)d->offset > c->data_size ||
      (uint64_t)w > c->data_size - (uint64_t)d->offset)
    return false;
  uint8_t *data = (uint8_t *)c + c->data_offset + d->offset;
  if (bl) value = value != 0u ? 1u : 0u;
  for (uint8_t k = 0; k < w; ++k)
    data[k] = (uint8_t)((value >> (8u * k)) & 0xffu);
  return true;
}

int64_t anl_coro_slot_get(void *h, int64_t idx) {
  anl_coro_handle *c = coro_check(h);
  if (!c || idx < 0 || (uint64_t)idx >= (uint64_t)c->nslots) return 0;
  const anl_coro_slot_desc *d = coro_desc(c, idx);
  uint64_t raw = 0;
  if (!coro_slot_read(c, idx, d->type, &raw)) return 0;
  return (int64_t)raw;
}

int64_t anl_coro_slot_set(void *h, int64_t idx, int64_t value) {
  anl_coro_handle *c = coro_check(h);
  if (!c || idx < 0 || (uint64_t)idx >= (uint64_t)c->nslots) return 0;
  const anl_coro_slot_desc *d = coro_desc(c, idx);
  return coro_slot_write(c, idx, d->type, (uint64_t)value) ? 1 : 0;
}

uint64_t anl_coro_slot_get_typed(void *h, int64_t idx, int64_t typecode) {
  anl_coro_handle *c = coro_check(h);
  if (!c || typecode < (int64_t)ANL_CORO_T_I8 ||
      typecode > (int64_t)ANL_CORO_T_F64)
    return 0;
  uint64_t raw = 0;
  if (!coro_slot_read(c, idx, (uint8_t)typecode, &raw)) return 0;
  return raw;
}

int64_t anl_coro_slot_set_typed(void *h, int64_t idx, int64_t typecode,
                                uint64_t value) {
  anl_coro_handle *c = coro_check(h);
  if (!c || typecode < (int64_t)ANL_CORO_T_I8 ||
      typecode > (int64_t)ANL_CORO_T_F64)
    return 0;
  return coro_slot_write(c, idx, (uint8_t)typecode, value) ? 1 : 0;
}

static bool coro_slot_query(void *h, int64_t idx, anl_coro_slot_desc *out) {
  anl_coro_handle *c = coro_check(h);
  if (!c || idx < 0 || (uint64_t)idx >= (uint64_t)c->nslots) return false;
  *out = *coro_desc(c, idx);
  return true;
}

int64_t anl_coro_slot_type(void *h, int64_t idx) {
  anl_coro_slot_desc d;
  if (!coro_slot_query(h, idx, &d)) return 0;
  return (int64_t)d.type + 1;
}

int64_t anl_coro_slot_width(void *h, int64_t idx) {
  anl_coro_slot_desc d;
  if (!coro_slot_query(h, idx, &d)) return 0;
  return (int64_t)d.width;
}

int64_t anl_coro_slot_align(void *h, int64_t idx) {
  anl_coro_slot_desc d;
  if (!coro_slot_query(h, idx, &d)) return 0;
  return (int64_t)d.align;
}

int64_t anl_coro_slot_offset(void *h, int64_t idx) {
  anl_coro_slot_desc d;
  if (!coro_slot_query(h, idx, &d)) return -1;
  return (int64_t)d.offset;
}

int64_t anl_coro_data_offset(void *h) {
  anl_coro_handle *c = coro_check(h);
  return c ? (int64_t)c->data_offset : 0;
}

int64_t anl_coro_data_size(void *h) {
  anl_coro_handle *c = coro_check(h);
  return c ? (int64_t)c->data_size : 0;
}

int64_t anl_coro_get_done(void *h) {
  anl_coro_handle *c = coro_check(h);
  return c ? (c->done ? 1 : 0) : 1;
}

void anl_coro_set_done(void *h, int64_t flag) {
  anl_coro_handle *c = coro_check(h);
  if (c) c->done = flag ? 1 : 0;
}
