#ifndef ANLANG_SYNC_RUNTIME_H
#define ANLANG_SYNC_RUNTIME_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Safe sync.* runtime.
 *
 * Handles are positive int64_t table indices combined with a per-slot
 * generation counter.  Zero, out-of-range, freed or stale handles are
 * rejected without touching freed storage.  Tables have capacity 256 per
 * kind; a full table makes the corresponding *_new return 0.
 *
 * Atomic memory order arguments use 0=relaxed, 1=acquire, 2=release,
 * 3=acq_rel, 4=seq_cst.  Any other value performs no operation and returns
 * 0/false.
 */

int64_t anl_sync_atomic_new_u64(uint64_t v);
int64_t anl_sync_atomic_new_u32(uint32_t v);
int32_t anl_sync_atomic_free(int64_t h);
uint64_t anl_sync_atomic_load_u64(int64_t h, int32_t ord);
uint32_t anl_sync_atomic_load_u32(int64_t h, int32_t ord);
int32_t anl_sync_atomic_store_u64(int64_t h, uint64_t v, int32_t ord);
int32_t anl_sync_atomic_store_u32(int64_t h, uint32_t v, int32_t ord);
uint64_t anl_sync_atomic_add_u64(int64_t h, uint64_t d, int32_t ord);
uint64_t anl_sync_atomic_sub_u64(int64_t h, uint64_t d, int32_t ord);
uint32_t anl_sync_atomic_add_u32(int64_t h, uint32_t d, int32_t ord);
uint32_t anl_sync_atomic_sub_u32(int64_t h, uint32_t d, int32_t ord);
int32_t anl_sync_atomic_cas_u64(int64_t h, uint64_t exp, uint64_t des,
                                int32_t ord);
int32_t anl_sync_atomic_cas_u32(int64_t h, uint32_t exp, uint32_t des,
                                int32_t ord);

int64_t anl_sync_mutex_new(void);
int32_t anl_sync_mutex_free(int64_t h);
int32_t anl_sync_mutex_lock(int64_t h);
int32_t anl_sync_mutex_try_lock(int64_t h);
int32_t anl_sync_mutex_unlock(int64_t h);

int64_t anl_sync_condvar_new(void);
int32_t anl_sync_condvar_free(int64_t cv);
int32_t anl_sync_condvar_signal(int64_t cv);
int32_t anl_sync_condvar_broadcast(int64_t cv);
int32_t anl_sync_condvar_wait(int64_t cv, int64_t m);

/* Thread identity: the process main thread is always id 1.  Other OS
 * threads are assigned sequential ids starting at 2 on their first call,
 * cached in thread-local storage.  Ids are not reclaimed until the
 * thread.spawn/join runtime stage exists.
 */
uint64_t anl_sync_thread_id(void);

/* 64 thread-local u64 slots per thread, default 0.  Out-of-range slots
 * (>= 64) read 0 and reject writes with false.
 */
uint64_t anl_sync_tls_get(uint32_t slot);
int32_t anl_sync_tls_set(uint32_t slot, uint64_t v);

#ifdef __cplusplus
}
#endif

#endif
