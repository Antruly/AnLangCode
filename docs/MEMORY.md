# String and runtime memory strategy

## Current strategy (v0.1)

Immutable `string` values are Copy. `str.concat`, `str.join`, `str.replace`,
`str.repeat`, `str.from_u64`, `str.from_i64`, `str.to_upper` and `str.to_lower`
allocate immutable byte buffers from a process-lifetime string arena.

- Every allocation has a 16-byte header containing a `next` pointer.
- `anl_alloc_or_abort(size)` links the block into the global `anl_str_head` list and
  returns the 16-byte-aligned payload pointer.
- Length arithmetic is checked before allocation; overflow aborts.
- Allocation failure aborts instead of returning a partially initialized value.
- The generated `main` calls `anl_str_cleanup()` before returning; abort paths also
  call cleanup before `abort()`, so all registered string blocks are `free`d at
  process exit. This keeps ASan/LSAN leak checks clean.

### Explicit mutable buffers (`std.mstr`)

For growable mutable byte buffers, use the pure-AnLang `std.mstr` module
(`anlang/lib/std/mstr.anl`) described in [MUTABLE_STRING.md](MUTABLE_STRING.md).
A caller-owned `pool` owns a fixed table of reusable, generation-checked slots;
each live `u64` handle (`(generation << 32) | (slot + 1)`) owns one independent
`bytes` data buffer. `free` releases that data buffer immediately, marks the
slot as a tombstone and advances the generation, so stale, repeated or forged
handles are rejected before any data access. `clear`/`reset`/`reuse` keep the
allocated capacity for reuse; `slice`/`view`/`finish`/`dup` provide independent
copies or documented borrow views (`view` is valid only until the next
modification or `free` of that handle). All operations require the `alloc`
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
  entering through FFI must not outlive the process string arena.
- Future work: reference-counted strings or further stack/SSO representations for
  short strings; explicit growable buffers with per-string reclamation are already
  provided by `std.mstr` rather than reference-counted `string` values.
