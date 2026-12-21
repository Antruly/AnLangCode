---
name: AnLang
description: Write, inspect, validate, execute and optimize AnLang programs (.anl/.anlir) using anlangc CLI and the AnLang MCP server. Use for any task involving AnLang syntax, standard library, FFI, diagnostics, formatting, native builds or benchmarks.
---
# AnLang coding skill for AI agents

AnLang is an AI-first systems language. The canonical surface is `.anl` S-expressions, lowered to `.anlir` Core IR, statically checked/validated, then run by the interpreter or compiled to native code with LLVM/clang.

## Rules for generating AnLang

1. Always write `.anl` when possible; keep types, effects, ownership and `unsafe` explicit.
2. Validate before trusting code: run `anlangc check <file>` or MCP `anlang_check`.
3. Prefer standard library modules via `(import "...")` with `(only ...)` selective imports. Import paths are relative to the importing file.
4. Inside a module use `(call F arg...)`, not `(F arg...)`. Qualified imported functions use `module.id.name` after `(import "file.anl")`; selective imports expose short names.
5. Use `(doc "...")` on functions for machine-readable docs; use `;` line and `#| ... |#` block comments sparingly.
6. Respect ownership: non-Copy values move on read; use `let`/`set`/`drop`; `Copy` scalar/string/ref/slice can be copied. Borrow only with `with-borrow`/`with-borrow-mut`; never escape loan/region.
7. Safe code stays memory-safe; FFI, dynamic libraries and raw unsafe operations must be inside `(unsafe ...)`. Never remove `unsafe`.
8. Hot paths: use stdlib builtins (`std.array.sum_u32`, `slice.fill_u32`, `str.join`, `str.replace`, `str.repeat`, `str.trim`, `simd.*` / `std.simd`, `bytes.*` mutable byte buffers) rather than manual per-element `with-index` loops or repeated `str.concat`.
9. For loops over mutable slices prefer `std.array` functions; use native builtins where available. Avoid string concatenation in tight loops (each concat allocates); use join/replace helpers.
10. Print with `(print x)` / `(println x)` (strings, bool, int, float) or `std.io`; use `(eprint ...)` for stderr.
11. Standard library discovery: `std.io`, `std.fmt`, `std.string`, `std.strbuf` (compatibility string builder on the shared `bytes` engine; deprecated in favor of `std.mstr` for new code), `std.array`, `std.vec`, `std.map`, `std.set`, `std.math`, `std.bit`, `std.testing`, `std.fs`, `std.path`, `std.args`, `std.env`, `std.errno`, `std.time`, `std.random`, `std.process`, `std.codec`, `std.hash`, `std.json` (DOM build/mutate/serialize, typed RFC 6901 pointer get/set/remove/escape/unescape, pull streaming tokenizer with byte offsets), `std.http1` (HTTP/1.1 parser and chunked decoder, thin adapter over vendored Antruly/anhttp1), `std.http2` (HTTP/2 frames/HPACK/connection, thin adapter over vendored Antruly/anhttp2), `std.http3` (HTTP/3 frames/QPACK/Huffman/connection, thin adapter over vendored Antruly/anhttp3), `std.grpc` (gRPC frames/status/metadata/headers and protobuf wire/schema/message codec, thin adapter over vendored Antruly/angrpc), `std.utf8` (strict UTF-8/UTF-16/UTF-32 helpers, simple Unicode case mapping, property/category predicates, `trim_whitespace`, UAX #29 extended grapheme clusters (`grapheme_count`/`grapheme_next`/`grapheme_at`/`grapheme_slice`/`reverse_graphemes`) and full Unicode 16.0.0 NFC/NFD normalization (`normalize_nfc`/`normalize_nfd`/`is_normalized_nfc`/`is_normalized_nfd`); generated property/case/grapheme/normalization tables in `std.unicode_data`), `std.unicode_data`, `std.regex`, `std.zlib` (zlib+gzip), `std.crypto` (SHA-2/SHA-1 legacy + HMAC, AES-128/192/256-GCM, ChaCha20-Poly1305, PBKDF2, HKDF, CSPRNG, `ct_equal`, `zeroize_bytes`, PEM), `std.tls` (TLS client/server, X.509 parsing/validation, SPKI SHA-256/SHA-512 pinning), `std.net`, `std.async`, `std.anio` (async loop/timer/op model, thin adapter over vendored Antruly/anio), `std.anio_tcp`, `std.anio_udp`, `std.anio_pipe`, `std.anio_op_tcp` (thin adapters for the vendored anio TCP/UDP/pipe/op-TCP modules), `std.coro`, `std.sched` (cooperative stackless-coroutine scheduler over `std.async` with wait conditions on handles/timers, cancellation and fair FIFO), `std.sync`, `std.thread`, `std.mem` (arena/generation handles), `std.mstr` (pool + generation-checked mutable byte buffers with resettable capacity, per-string free and 16 MiB cap), `std.gvec` (generic `Vec<T>` container for u8/u32/u64 elements), `std.gopt` (generic `Option<T>` module), `std.gpair` (generic `Pair<T, U>` module), `std.gres` (generic `Res<T, E>` module), `std.gdeque` (generic `Deque<T>` ring deque module), `std.gstrmap` (generic string-key map module for u8/u32/u64 values), `std.gpq` (generic priority queue module for u8/u32/u64 elements with explicit pure comparator function values), `std.gmap` (generic hash map module for u8/u32/u64 keys and values with explicit pure hash/equality function values), `std.gset` (generic hash set module for u8/u32/u64 keys with explicit pure hash/equality function values), `std.backend`, `std.simd`/Core `simd.*` (u8x16/u8x32 SIMD byte scanning and nibble-table classification, unchecked `load_str16/32_unchecked`, per-byte `shr_u8`/`shl_u8`, `simd.sub_u8_16/32`/`add_u8_16/32` byte arithmetic, `simd.shuffle_u8`), `std.vec` (dynamic u32 vectors with `copy_within`/`fill_range`, `vec.data_addr_u32` raw buffer base address with capacity-change invalidation, plus caller-checked `vec.*_unchecked` access after `vec.reserve_u32(h, len+extra)`), and Core `bytes.*` mutable byte buffers (`get_u8`/`set_u8`/`copy_within`/`slice_to_string`/`as_string`/`truncate`/`reserve`/`set_len`/`capacity`, in-place 128B-unrolled SIMD `xor_pattern` and pre-checked `xor_pattern_unchecked`, bulk `copy_from_str`, `load_u64_le`/`store_u64_le`/`load_u32_le`/`store_u32_le`, and caller-checked `*_unchecked` copies/loads/stores/views, `bytes.data_addr`, plus raw-memory bridge `bytes.new_from_raw`/`bytes.append_raw`/`bytes.copy_to_raw` between `(rawptr u8)` C buffers and owned bytes handles in unsafe context), plus caller-checked Core `str.*_unchecked` loads/slices and `str.count_digits8_unchecked`/`str.parse_digits8_unchecked` (64-bit SWAR digit counting/parsing), and the unsafe raw pointer operations (`addr`, `ptr.from_u64`/`ptr.to_u64`/`ptr.offset`/`ptr.load`/`ptr.store`/`ptr.null`/`ptr.is_null`, pointer `eq`/`ne`) for raw buffer access. Use `std.fs` for file I/O (list_dir/readdir/readdir_entries/realpath/kind/mode/chmod/symlink/walk/walk_entries/glob/temp_dir/temp_file_write/remove_tree) and its pure-AnLang async worker-pool file API for loop/thread-safe jobs (async_pool_new/async_pool_poll/async_pool_shutdown/async_pool_free/async_read_file/async_write_file/async_job_poll/wait/cancel/state/error/result/free, bounded queue, ECANCELED before start), `std.args`/`std.env` for CLI/env, `std.fmt` for formatting, `std.crypto` for safe crypto and `std.tls` for blocking or memory-BIO stepwise TLS with X.509 validation, ALPN/SNI, session tickets and deadlines, `std.net`/`std.async`/`std.coro` for network/async/coroutines, `std.sync` for atomics/mutex/condvar/thread-id/TLS and `std.thread` for spawn/join threads (with `sync.*`/`thread.*` builtins), and `std.backend` to inspect provider selection. `std.http1`/`std.http2`/`std.http3`/`std.grpc` are thin adapters over the vendored Antruly/anhttp1, Antruly/anhttp2, Antruly/anhttp3 and Antruly/angrpc protocol libraries; the higher-level `std.http` facade remains deferred (Issue #105). `std.time` includes overflow-safe nanosecond duration conversions/arithmetic, blocking `sleep_ns`, monotonic elapsed helpers, OS local timezone offset (`local_offset_minutes*`/`time.local_offset_minutes`) and local ISO-8601/RFC 2822 formatting; `std.env` adds `remove`, `count`, `entry`, `name`, `value` iteration; `std.process` adds `chdir`, NUL-separated `argv_new`/`argv_add`/`argv_finish`/`argv_free`, shell-free `exec`/`exec_simple` returning `exec_result` (`ok stdout stderr exit_code signal` / `err code`) with stdin/stdout/stderr capture, output cap and timeout kill/reap, plus `error_name`. Platform backend status: `std.os` `io_uring` Linux backend, `kqueue`/IOCP compile-guarded backends verified as ENOSYS stubs on Linux (including `os.iocp_post`/`os.iocp_cancel` via `make win-iocp-test`); `std.async` `kqueue`/`iocp` providers still return ENOSYS on Linux.

## Canonical workflow

```sh
anlangc check file.anl             # parse + type + ownership + effects
anlangc run file.anl               # interpreter
anlangc run file.anl -- arg1 arg2  # interpreter with program args
anlangc native-run file.anl arg1   # native build + execute with args
anlangc build file.anl -o app      # native executable
anlangc build --shared lib.anl -o libfoo.so  # C ABI shared library from (export c), no main needed
anlangc build --static lib.anl -o libfoo.anla  # C ABI static library archive (bundles runtime), no main needed
anlangc build file.anl -o app --cpu native  # AVX2/ymm target profile (baseline|x86-64-v2|x86-64-v3|native)
anlangc --target windows build file.anl -o app.exe  # x86_64-pc-windows-gnu cross build (ANLANG_MINGW_GCC / x86_64-w64-mingw32-gcc)
anlangc --target windows emit-llvm file.anl  # Windows COFF datalayout + x86_64-pc-windows-gnu triple
anlangc build file.anl -o app --dry-run  # print clang/ar/linker argv without spawning tools (ANLANG_TARGET selects target too)
anlangc fmt -w file.anl            # canonical format
anlangc summary file.anl [symbol]  # JSON module summary
anlangc anhi file.anl [out.anhi]     # machine-readable interface JSON
anlangc --json check file.anl      # JSON diagnostics
make test && make consistency-test && make generics-syntax-test && make mcp-test   # repo verification
```
Inspect relevant docs: `docs/ANL_FORMAT.md`, `docs/STDLIB.md`, `docs/LLVM_BACKEND.md`, `docs/C_FFI.md`, `docs/BENCHMARKS.md`.

## AI tooling

The project `.mcp.json` exposes `mcp/anlang_mcp.py` with tools:
`anlang_check`, `anlang_run`, `anlang_native_run`, `anlang_build`, `anlang_emit_llvm`, `anlang_fmt`, `anlang_summary`, `anlang_anhi`, `anlang_deps`, `anlang_stdlib`, `anlang_tests`, `anlang_bench`, `anlang_consistency`, `anlang_backend_test`, `anlang_io_test`, `anlang_sync_test`, `anlang_provider_test`, `anlang_security_test`.
Use `anlang_stdlib` to discover standard library APIs before writing code instead of rereading all stdlib sources.
Resources: `anlang://docs/anl`, `anlang://docs/stdlib`, `anlang://docs/llvm`, `anlang://docs/benchmarks`, `anlang://docs/ffi`, `anlang://docs/backends`, `anlang://docs/memory`.

## Fix loop

When a diagnostic appears, map it back to the `.anl` line (diagnostics include JSON code/rule/line/column), fix the offending construct, rerun `anlang_check`, then run/native-run and relevant tests. Keep changes minimal and canonical; run `anlangc fmt` after edits.
