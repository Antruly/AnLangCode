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

## Limits

- Strings are not reclaimed individually during execution; long-running loops
  that create many distinct strings accumulate memory until process exit.
- The C-entry `main` wrapper is the current cleanup boundary; callbacks/threads
  entering through FFI must not outlive the process string arena.
- Future work: reference-counted strings or an explicit builder/arena API with
  user-controlled lifetime, plus stack/SSO representations for short strings.
