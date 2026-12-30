#ifndef ANLANG_CORO_RUNTIME_H
#define ANLANG_CORO_RUNTIME_H
#include <stdint.h>

/* Legacy all-i64 slot API (existing std.coro/std.sched ABI). */
void *anl_coro_new(int64_t initial_state, int64_t nslots);
void anl_coro_free(void *h);
int64_t anl_coro_get_state(void *h);
void anl_coro_set_state(void *h, int64_t state);
int64_t anl_coro_slot_get(void *h, int64_t idx);
int64_t anl_coro_slot_set(void *h, int64_t idx, int64_t value);
int64_t anl_coro_get_done(void *h);
void anl_coro_set_done(void *h, int64_t flag);

/* Typed slot API: descriptor bytes use 'c' i8, 'B' u8, 'b' bool,
   'h' i16, 'H' u16, 'i' i32, 'I' u32, 'l' i64, 'L' u64, 'f' f32, 'd' f64,
   's' string. typecode values are 0..11 in the same order (i8,u8,bool,i16,
   u16,i32,u32,i64,u64,f32,f64,string). Scalar slot widths/alignments are
   1/2/4/8 bytes matching the scalar (f32 = 4/4, f64 = 8/8); owned string
   slots are 16/8 ({ ptr, len }). Float values travel as raw IEEE-754 bit
   patterns (f32 in the low 32 bits) and are stored/read verbatim. */
void *anl_coro_new_typed(int64_t initial_state, int64_t nslots,
                         const uint8_t *types, int64_t types_len);
uint64_t anl_coro_slot_get_typed(void *h, int64_t idx, int64_t typecode);
int64_t anl_coro_slot_set_typed(void *h, int64_t idx, int64_t typecode,
                                uint64_t value);
/* Owned string slots (typecode 11, descriptor 's'). set copies the bytes
   into runtime-owned storage, replacing and freeing any previous value;
   get moves the owned value out of the slot (the slot becomes empty) and
   returns a process-lifetime view, so repeated get/free never double-free.
   Slot buffers are released on replacement, coro.free and done transition;
   all remaining buffers are released at process cleanup. The process-wide
   buffer list and its one-time atexit registration are synchronized
   internally; callers still stop worker threads before explicit cleanup. */
typedef struct anl_coro_string {
  const char *data;
  int64_t len;
} anl_coro_string;
int64_t anl_coro_slot_set_string(void *h, int64_t idx, const char *data,
                                 int64_t len);
anl_coro_string anl_coro_slot_get_string(void *h, int64_t idx);
void anl_coro_string_cleanup(void);
int64_t anl_coro_slot_type(void *h, int64_t idx);
int64_t anl_coro_slot_width(void *h, int64_t idx);
int64_t anl_coro_slot_align(void *h, int64_t idx);
int64_t anl_coro_slot_offset(void *h, int64_t idx);
int64_t anl_coro_data_offset(void *h);
int64_t anl_coro_data_size(void *h);
#endif
