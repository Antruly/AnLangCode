#ifndef ANLANG_THREAD_RUNTIME_H
#define ANLANG_THREAD_RUNTIME_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Native thread.spawn / thread.join runtime.
 *
 * Thread handles are positive int64_t values encoding a table slot index and
 * a per-slot generation counter.  The table has capacity 256.  A full table
 * or a failed pthread_create makes spawn return 0.  An unknown, stale,
 * already joined or non-positive handle makes join return 0 without waiting.
 *
 * fn is an AnLang worker compiled with C ABI int64_t (*)(int64_t); the u64
 * argument and result are carried as int64_t bit patterns.
 */

int64_t anl_thread_spawn(void *fn, uint64_t arg);
int64_t anl_thread_join(int64_t h);

#ifdef __cplusplus
}
#endif

#endif
