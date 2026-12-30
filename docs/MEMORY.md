# String and runtime memory strategy

## Current strategy (v0.1)

Immutable `string` values are Copy. `str.concat`, `str.join`, `str.replace`,
`str.repeat`, `str.from_u64`, `str.from_i64`, `str.to_upper` and `str.to_lower`
allocate immutable byte buffers from a process-lifetime string arena.

- Every allocation has a 16-byte header containing a `next` pointer.
- `anl_alloc_or_abort(size)` links the block into the global `anl_str_head` list and
  returns the 16-byte-aligned payload pointer.
- The generated native runtime protects `anl_str_head`, the live `bytes` handle list
  (`anl_bytes_live_head`), and the string pin freelist (`anl_str_pin_freelist`) with
  an internal atomic spinlock (`@anl_str_lock`). Registration/unregistration is
  therefore safe under concurrent `std.thread` workers and concurrent calls into one
  compiled C ABI library (each `.so`/archive image has its own lock and list);
  `malloc`/`free` execute outside the lock. This does not make mutable user handles
  shared across threads race-free; callers still follow the rules in
  [CONCURRENCY.md](CONCURRENCY.md).
- `anl_alloc_or_abort` and `anl_str_free_tracked` lock only the list link/unlink
  operations; the reference interpreter's arena remains single-threaded and
  deterministic (interpreter `thread.spawn` runs workers synchronously).
- Length arithmetic is checked before allocation; overflow aborts.
- Allocation failure aborts instead of returning a partially initialized value.
- When the module uses `thread.spawn`/`thread.join`, the generated `main` calls
  `anl_thread_drain()` to block-join all residual workers before calling
  `anl_str_cleanup()` and returning; abort paths also call cleanup
  before `abort()`, so all registered string blocks are `free`d at process exit. This
  keeps ASan/LSAN leak checks clean. `anl_thread_drain()` skips the calling thread,
  is idempotent and joins unjoined workers (including nested children spawned by
  workers) before runtime cleanup, so arena blocks referenced by a live worker are
  not freed early. `anl_str_cleanup()` detaches the list under the same lock before
  freeing, so it cannot corrupt the list or race with concurrent unlink; C ABI
  shared/static libraries have no generated `main` and must stop/drain their own
  threads before process exit or unload.
- Coroutine owned-string slot buffers (`runtime/anl_coro_runtime.c`) use a separate
  process-lifetime list whose mutations and one-time `atexit` registration are
  protected by an internal `pthread_mutex_t` and `pthread_once`; remaining buffers
  are freed at process cleanup after the generated `main` has drained workers.
  Forged/stale coroutine handles remain thread-local and are rejected without
  dereference.
- C ABI `--shared` and `--static` libraries have no generated `main`; they never call
  `anl_str_cleanup()` themselves, so process-lifetime arena blocks remain allocated
  until process exit. The allocation, formatting, `bytes`/`vec`/`strbuf`, pin/unpin,
  and free paths are thread-safe for concurrent host threads; an explicit cleanup
  boundary for long-lived libraries that repeatedly `dlopen`/`dlclose` remains future
  work.

### Explicit mutable buffers (`std.mstr`)

For growable mutable byte buffers, use the pure-AnLang `std.mstr` module
(`anlang/lib/std/mstr.anl`) described in [MUTABLE_STRING.md](MUTABLE_STRING.md).
A caller-owned `pool` owns a fixed table of reusable, generation-checked slots;
each live `u64` handle (`(generation << 32) | (slot + 1)`) owns one independent
`bytes` data buffer. `free` releases that data buffer immediately, marks the
slot as a tombstone and advances the generation, so stale, repeated or forged
handles are rejected before any data access. `clear`/`reset`/`reuse` keep the
allocated capacity for reuse; `clear_and_release` drops the content and releases
the capacity back to an 8-byte minimum buffer while keeping the handle live;
`detach` transfers the content into an independent immutable string and
tombstones the slot immediately (zero-copy ownership transfer on native,
copy-then-release on the interpreter). `slice`/`view`/`finish`/`dup` provide
independent copies or documented borrow views (`view` is valid only until the
next modification or `free` of that handle). All operations require the `alloc`
effect, failures leave state unchanged, and buffer growth is capped at 16 MiB
(`ANL_MSTR_MAX_CAP = 16777216`, aligned with `std.mem`). The pool slot table is
fixed-size and reused, so repeated create/free does not grow metadata.

### `std.strbuf` compatibility layer

`std.strbuf` keeps its existing `i64` handle API, failure sentinels and output
semantics on top of the same shared `bytes` byte-buffer engine as `std.mstr`
(previously `vec<u32>`). It is a compatibility layer for existing callers, not
the preferred API for new code: old handles carry no generation check, so
callers must not use a handle after `free`. It remains available across at
least one minor version (current v0.1 and the next minor v0.2); removal
requires a separate proposal and explicit maintainer approval, and no removal
is planned in this design cycle. See [MUTABLE_STRING.md](MUTABLE_STRING.md) §7.3
for the full deprecation and compatibility timetable.

## Limits

- Immutable strings are not reclaimed individually during execution; long-running loops
  that create many distinct strings accumulate memory until process exit.
- The C-entry `main` wrapper is the current cleanup boundary; callbacks/threads
  entering through FFI must not outlive the process string arena. In C ABI shared or
  static libraries there is no generated `main`, so the arena stays process-lifetime
  and has no per-library reset today. The generated `main` drains residual workers
  before cleanup; in C ABI libraries or explicit cleanup paths, cleanup must still
  run only after all worker threads are joined and no thread is using a string from
  the arena.
- Future work: reference-counted strings or further stack/SSO representations for
  short strings; explicit growable buffers with per-string reclamation are already
  provided by `std.mstr` rather than reference-counted `string` values.
