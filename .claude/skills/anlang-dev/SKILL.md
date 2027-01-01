---
name: anlang-dev
description: Develop the AnLang compiler, Core IR, validator, LLVM backend, standard library, benchmarks and AI integrations. Use when modifying C sources, adding stdlib functions, fixing validator/backend issues, or updating docs, skills and MCP.
---
# AnLang compiler / stdlib development

## Build and checks

```sh
make                 # C23 default
make test            # C test suite (runner.c)
make sanitize        # ASan + UBSan
make CSTD=c17 test   # C17 fallback
make bench           # 10 toolchain benchmark + baseline comparison
make bench-update    # update tests/bench/baseline.json after intentional changes
make collections-bench      # collection module benchmarks (10k/100k ops, JSON+Markdown, Python reference, CPU/RSS, 25% gate)
make collections-bench-update # update tests/bench/collections_baseline.json
make collections-bench-test # quick collections benchmark + property smoke and gate positive/negative tests
make mcp-test        # MCP stdio smoke test
make mem-test        # native ASan/LSAN leak smoke test
make io-test         # file/stdin/args/env dual-backend smoke test
make backend-test    # native backend own/shared/region/reborrow/check.cond
make llvm-own-region-test # LLVM region/own/shared/reborrow lifecycle, dual-backend parity, negative checks and ASan/UBSan smoke
make region-parity-test # full interpreter/native region/own/shared parity proofs: identical outputs, same diagnostic codes, runtime traps, ASan/LSan and sanitized builds
make consistency-test # interpreter/native output consistency + leak checks
make import-limits-test # import expansion dynamic tables: >64 modules, >32 imports, >1024 exported functions/types/consts, deterministic output, 1 MiB stack limit and negative invariants (`tests/import_limits_smoke.py`, `IMPORT_LIMITS_OK`)
make closures-spec-test # closure spec/rejection contract gate (`tests/closures_spec_smoke.py`, `CLOSURES_SPEC_OK`)
make closures-copy-test # S1 Copy-capture closure dual-backend/ASan gate (`tests/closures_copy_smoke.py`, `CLOSURES_COPY_OK`)
make closures-move-test # S2 owned-capture/mutable-state closure dual-backend/ASan gate (`tests/closures_move_smoke.py`, `CLOSURES_MOVE_OK`)
make closures-borrow-test # S3a shared-borrow capture closure dual-backend/ASan gate (`tests/closures_borrow_smoke.py`, `CLOSURES_BORROW_OK`)
make closures-borrow-mut-test # S3b-a/S3b-b mutable-borrow capture closure dual-backend/ASan gate (`tests/closures_borrow_mut_smoke.py`, `CLOSURES_BORROW_MUT_OK`)
make closures-borrow-mut-call-test # S3b-b mutable-borrow closure cross-function synchronous call dual-backend/ASan gate (`tests/closures_borrow_mut_call_smoke.py`, `CLOSURES_BORROW_MUT_CALL_OK`)
make closures-borrow-mut-reborrow-test # S3b-c mutable-borrow capture reborrow dual-backend/ASan gate (`tests/closures_borrow_mut_reborrow_smoke.py`, `CLOSURES_BORROW_MUT_REBORROW_OK`)
make closures-borrow-mut-nested-test # S3b-d outer closure move capture of nested mutable-borrow closure dual-backend/ASan gate (`tests/closures_borrow_mut_nested_smoke.py`, `CLOSURES_BORROW_MUT_NESTED_OK`)
make closures-borrow-mut-aggregate-test # S3b-e local aggregate storage of mutable-borrow closures dual-backend/ASan gate (`tests/closures_borrow_mut_aggregate_smoke.py`, `CLOSURES_BORROW_MUT_AGGREGATE_OK`)
make closures-borrow-mut-inner-test # S3b-f nested inner mutable-borrow closure capture dual-backend/ASan gate (`tests/closures_borrow_mut_inner_smoke.py`, `CLOSURES_BORROW_MUT_INNER_OK`)
make closures-borrow-mut-outer-agg-test # S3b-g outer closure move capture of mutable-borrow closure aggregates dual-backend/ASan gate (`tests/closures_borrow_mut_outer_agg_smoke.py`, `CLOSURES_BORROW_MUT_OUTER_AGG_OK`)
make closures-borrow-mut-handle-test # S3b-h `(own T)`/`(shared T)` handle payload borrow captures dual-backend/ASan gate (`tests/closures_borrow_mut_handle_smoke.py`, `CLOSURES_BORROW_MUT_HANDLE_OK`)
make closures-borrow-mut-agg-arg-test # S3b-i borrow-mut closure aggregate arguments across synchronous functions dual-backend/ASan gate (`tests/closures_borrow_mut_agg_arg_smoke.py`, `CLOSURES_BORROW_MUT_AGG_ARG_OK`)
make closures-borrow-mut-match-test # S3b-j match-result borrow-mut closure return dual-backend/ASan gate (`tests/closures_borrow_mut_match_smoke.py`, `CLOSURES_BORROW_MUT_MATCH_OK`)
make closures-unsafe-test # S3c unsafe closure minimal slice dual-backend/ASan gate (`tests/closures_unsafe_smoke.py`, `CLOSURES_UNSAFE_OK`)
make closures-interop-test # S4-a/S4-b closure interop rejection contract and cache/interface audit gate (`tests/closures_interop_smoke.py`, `CLOSURES_INTEROP_OK`)
make closures-fuzz-test # S6 closure fuzz/negative-corpus and valid-program dual-backend/ASan gate, including malformed `.anh` interface import/mutation corpus (`tests/closures_fuzz_smoke.py`, `CLOSURES_FUZZ_OK`)
make closures-bench-test # S6 closure call microbenchmark and binary-size gate (`tests/closure_bench_smoke.py`, `CLOSURES_BENCH_OK`)
make language-completion-test # audit docs/LANGUAGE_COMPLETION.md matrix refs, docs/CI sync and dual-backend positive/negative/gap probes
make pattern-match-test # match expression vertical slice: enum payload/bool/int/string/wildcard/struct/result patterns, exhaustiveness/duplicate/unreachable diagnostics, binding types, dual-backend parity + ASan (`tests/pattern_match_smoke.py`)
make coro-entry-test   # entry-file coro expansion, for/match/call statements, branch-local scopes, yield state preservation, negative diagnostics + ASan (`tests/coro_entry_smoke.py`)
make coro-typed-test   # typed coroutine scalar widths, typed slot layout/API, loop, imported modules, LLVM state/slot structs, negatives + ASan/LSan (`tests/coro_typed_smoke.py`)
make coro-float-test   # f32/f64 typed coroutine slots, IEEE-754 bit-pattern round-trip (NaN/Inf/-0.0), branch locals, LLVM bitcast lowering, imported modules, negatives + ASan/LSan (`tests/coro_float_smoke.py`)
make top-level-const-test # 顶层常量门禁：`(const NAME TYPE EXPR)` 纯效果标量/字符串/bool 编译期求值与类型/效果检查、跨模块导入可见性、重名/类型不匹配/循环引用/前向引用/非纯调用/unsupported 类型稳定诊断、解释器与 LLVM 原生对拍及 ASan/LSan（`tests/top_level_const_smoke.py`）；同时覆盖 LANG-02 1.x 可变全局拒绝：顶层/导入模块/函数内 `var`/`global`/`static`/`mutable` 在 `.anl` 与 `.anlir` 统一 `E_UNSUPPORTED` 稳定诊断与无副作用
make anh-const-test # 顶层常量 .anh 接口门禁：可选 `(consts ...)` 导出求值常量（排序、private 排除、无 const 模块字节不变）、`anh --check`/build 常量名/类型/值 mismatch、传统/原生 `.anh` 常量导入与负例、解释器/原生双后端对拍（`tests/anh_const_smoke.py`）
make coro-match-test   # coroutine match result/enum/struct patterns, nested bindings/wildcards, cross-yield typed slots, diagnostics/dual-backend + ASan/LSan (`tests/coro_match_smoke.py`)
make coro-try-result-test # coroutine Result/(try ...) error propagation: `(ret (result T))`/`(yield T)`, `(result.ok ...)`/`(result.err ...)`, try ok/err termination across yields/nested expressions, match coexistence, imported modules, std.sched task isolation, stable negatives, dual-backend + ASan/LSan (`tests/coro_try_result_smoke.py`)
make syntax-sugar-contract-test # syntax sugar 1.0 contract gate: `match`/`defer`/`coro`+`yield`/`(result T)`+`try` golden `.anlir` shapes, dual-backend stdout, stable rejection diagnostics, docs/sync/CI (`tests/syntax_sugar_contract_smoke.py`, SYNTAX_SUGAR_CONTRACT_OK)
make i128-test         # reject i128/u128 at .anl/Core parse/check with E_UNSUPPORTED; 64-bit boundary dual-backend + clang IR parity
make traits-test     # trait/impl/bounds/where 静态单态化垂直切片正反例与双后端对拍
make traits-default-test # trait 默认方法体正反例/impl 省略与覆盖/跨模块 .anh 契约/双后端与 ASan/LSan 对拍
make traits-generic-test # 泛型/blanket impl type-params/bounds/嵌套类型应用/递归 bound/coherence/孤儿/默认方法/import/.anlir/.anh/双后端与 ASan/LSan
make traits-assoc-test # 关联类型声明/绑定、trait 方法签名/默认体/call.trait 替换、泛型 impl 绑定、投影单态化、稳定诊断、.anlir/import/.anh、双后端与 ASan/LSan
make traits-const-test # 关联常量声明/绑定、`(const.trait (TRAIT TYPE) NAME)` 访问与 `(assoc-const ...)` 投影单态化、trait 默认体/impl 方法/泛型函数/泛型 impl、稳定诊断、.anlir/import/.anh、双后端与 ASan/LSan
make traits-spec-test # trait/impl 诊断契约与设计文档门禁
make traits-gat-spec-test # 阶段 7 GAT 规格门禁：docs/TRAITS_GAT.md 章节/禁词/链接、空 GAT 参数列表 E_TYPE_INVALID 与畸形形态稳定拒绝、退出码 1、无崩溃（tests/traits_gat_spec_smoke.py）
make traits-gat-syntax-test # 阶段 7A GAT 语法与数据模型门禁：`.anl`/`.anlir`/import 展开结构化保留 GAT 声明、impl 绑定与带实参投影，名称/元数/畸形/重复约束稳定诊断，空参数列表 `E_TYPE_INVALID associated type type-params must not be empty` 拒绝，阶段 2–6 非 GAT 双后端回归与 sanitized 编译器检查（tests/traits_gat_syntax_smoke.py）
make traits-gat-test # 阶段 7B GAT 具体实现门禁：具体 impl 绑定/投影解析、方法签名与默认体替换、泛型函数投影单态化、`const.trait` 目标归一化、递归预算/环检测、结构/枚举/result 绑定、负例/边界/`.anlir`/import、双后端逐行对拍与 ASan/LSan（tests/traits_gat_smoke.py）
make traits-gat-generic-test # 阶段 7C GAT 泛型 impl/supertrait 门禁：泛型 impl 本地 GAT 参数替换与 bounds 传递、supertrait 父 GAT 投影解析与传递闭包、coherence/孤儿规则、跨模块/`.anlir`、正反例/边界、双后端逐行对拍与 ASan/LSan（tests/traits_gat_generic_smoke.py）
make traits-gat-contract-test # 阶段 7C GAT `.anh` 契约门禁：`(traits ...)`/`(impls ...)` GAT 序列化、变更检测与畸形接口拒绝、无 trait/非 GAT `.anh` golden 字节与确定性 IR、双后端与 ASan/LSan（tests/traits_gat_contract_smoke.py）
make traits-instcache-test # 阶段 2C trait/impl `.anh` `(contract-hash ...)`/`(codegen-hash ...)` 确定性哈希、`anh --check`/导入同目录 `.anh` 契约变更检测、实例缓存键/`.anlcache` 失效与 impl 方法体复用、无 trait 模块字节不变、双后端与 ASan/LSan（tests/traits_instcache_smoke.py，输出 TRAITS_INSTCACHE_OK）
make traits-gat-7d-test # 阶段 7D GAT 空参数语义与全量验收门禁：空 `(type-params ())` `.anl`/`.anlir`/import 展开统一 E_TYPE_INVALID 诊断、空绑定 arity/shape、零元关联类型与 GAT 正例/边界双后端、`.anh` 契约/确定性 IR/ASan/LSan 与同步检查（tests/traits_gat_7d_smoke.py，输出 TRAITS_GAT_7D_OK）
make gmap-each-test  # std.gmap/std.gset 纯回调 each/fold 双后端测试（GMAP_EACH_OK/GSET_EACH_OK）
make traits-object-syntax-test # 阶段 8A trait 对象/方法值语法、类型与诊断码门禁：`.anl`/`.anlir`/import 展开结构化保留 `(dyn Trait)`、`(dyn.make ...)`、`(call.dyn ...)`、`(method ...)`，新增 `E_TRAIT_OBJECT` 与畸形/未知 trait/对象安全诊断，统一 `.anlir` dyn 拒绝路径，结构合法未实现执行路径统一 `E_UNSUPPORTED`/既有拒绝文本，非 trait 泛型与静态 trait 双后端回归及 ASan/LSan（tests/traits_object_syntax_smoke.py）
make traits-object-safety-test # 阶段 8B 对象安全、vtable 布局与静态构造门禁：对象安全矩阵稳定 `E_TRAIT_OBJECT`、`(dyn.make ...)` 胖指针/静态只读 vtable/thunk/drop 槽/槽序/ABI 版本 1/确定性 IR、`(drop ...)` 恰好一次消费释放、FFI/`(export c)` 拒绝、`call.dyn` 明确 `E_UNSUPPORTED`、解释器/原生 ASan/LSan 无泄漏与既有 traits-* 回归（tests/traits_object_safety_smoke.py，输出 `TRAITS_OBJECT_SAFETY_OK`）
make traits-object-dyn-test # 阶段 8C 动态分派 `call.dyn` 门禁：vtable 槽位查表与解释器/LLVM 原生间接调用、方法 thunk 接收者借用/可变借用与 owned 消费释放、效果合并、unsafe 上下文、借用对象区域逃逸诊断、`(method ...)` 8D 前拒绝保持、ASan/LSan 无泄漏、emit-llvm 两次 SHA-256 确定、FFI/公开导出拒绝（tests/traits_object_dyn_smoke.py，输出 `TRAITS_OBJECT_DYN_OK`）
make traits-object-method-value-test # 阶段 8D 方法值门禁：具体类型/[(dyn Trait)] 接收者方法值解析与类型检查、共享/可变借用与按值捕获线性消费释放、效果合并、函数类型兼容与 call.fn 调用、unsafe/区域目标与对象安全拒绝、fnref 回归、双后端 ASan/LSan、emit-llvm 两次 SHA-256 与无 trait 对象元数据回归（tests/traits_object_method_value_smoke.py，输出 `TRAITS_OBJECT_METHOD_VALUE_OK`）
make sync-test       # AI skills/MCP/docs/stdlib/Makefile sync check
make stdlib-evidence-test # stdlib acceptance evidence matrix, key smoke markers, dual-backend gap tests
make simd-test       # u8x16 SIMD builtins and std.simd parity
make simd32-test     # u8x32 / simd.shuffle_u8 / vec bulk copy / --cpu parity + objdump evidence
make simd-prims2-test # unchecked SIMD loads, per-byte shifts, nibble tables, bytes buffer ops
make bytes-prims3-test # in-place bytes SIMD xor_pattern, copy_from_str, load/store_u64_le, objdump evidence
make bytes-prims4-test # 128B-unrolled bytes xor_pattern/unchecked, set_len/capacity, load/store_u32_le, objdump evidence
make unchecked-prims5-test # unchecked str/vec/bytes hot-path reads/writes/copies, dual-backend parity, objdump evidence
make prims6-test      # simd.sub_u8/add_u8, unchecked digit parsers, vec/bytes data_addr + ptr access, objdump evidence
make c-abi-test       # anlangc build --shared/--static C ABI libraries + bytes <-> C bridge
make ffi-test         # .anlbind parse/layout/effects/unsafe, ffi-check/ffi-run/ffi-emit-llvm interpreter vs clang parity, libc/libm, float/small aggregate returns, callbacks, globals, .anldep policy, explicit rejections and ASan/LSan
make ffi-aggregate-test # FFI aggregate/float SysV call boundary: by-value aggregate args (eightbyte coercion/stack), small register and sret aggregate returns, mixed int/float and >6/>3 args, over-limit/aggregate callback E_UNSUPPORTED rejections, ASan/LSan
make ffi-union-varargs-test # FFI union/nested aggregate/variadic SysV ABI: by-value unions (SSE-only, merged INTEGER, >16-byte sret/byval, spills), nested aggregates, variadic promotions/aggregate varargs/%al SSE count, ABI IR assertions, negative diagnostics, interpreter vs clang parity, ASan/LSan, ffi-test/ffi-aggregate regressions (FFI_UNION_VARARGS_OK)
make ffi-multi-callback-test # FFI multi-callback calls: multiple callback args (same/mixed signatures, stack passing, 16-callback boundary, nested/reentrant callbacks, lib.symbol), callback signature/over-limit rejections, interpreter vs clang parity, ASan/LSan
make variadic-callbacks-test # FFI variadic callback arguments: exported C function pointers after `...` with default promotions, GP/stack slots, two/mixed callbacks, %al SSE count boundary, lib.symbol/call.fnptr, unsupported signature/invalid type/over-16 rejections, interpreter vs clang parity, ASan/LSan (VARIADIC_CALLBACKS_OK)
make bindgen-test    # offline C header bindgen: scalar/void/arbitrary-depth pointers with per-level const, typedef chains, struct/union/enum and baseline x86-64 SysV layout checks, C11 anonymous struct/union members (untagged declarator-less definitions recursively flattened into promoted fields with anonymous-member layout offsets/padding, union overlap and union-containing-struct offsets, typedef-anonymous outer aggregates; duplicate promoted names/empty/bitfield/flexible/void/function/named-anonymous-field/tagged-bare definitions rejected), fixed-size/nested array fields and array typedefs/parameters (decay), callback typedefs/direct/field/array/pointer parameters, file-scope global declarations (extern optional/multiple declarators/tentative, mutable vs top-level const and const-pointer mutability, real C globals extern.global.get/set), local quoted #include resolution (relative/subdir/nested, realpath include-once cycles, 32-depth/16MiB limits, system include skipped without --include-dir, file:line:col diagnostics), explicit --include-dir/-I angle-bracket #include search (ordered dirs/first-readable-regular wins/shadowing, subdirs/.., cross-dir nested angle, quoted-in-angle relative resolution, shared realpath include-once, conditional gating, missing silently skipped, absolute/empty/control/malformed/IO/unreadable-candidate/depth33/16MiB/CLI-exit2 diagnostics, real clang -I library dynamic/static parity, byte-stability without dirs or angle includes, no implicit system-header resolution), real clang C libraries with ffi-check/ffi-run/ffi-emit-llvm dynamic/static parity, bounded integer constant expressions for enum member values and array lengths (literals/char literals/operators/ternary/previously declared enum constants/bounded sizeof(TYPE), _Alignof(TYPE) and C23 alignof(TYPE) (exact alias; diagnostics use the source spelling; declarations named alignof stay ordinary identifiers) for baseline scalar/typedef/complete aggregate/enum/pointer/fixed/multidimensional array type names (alignof yields scalar/aggregate/element alignment as unsigned 64-bit; expressions/void/incomplete or unknown types/function or function-pointer or pointer-to-array declarators/zero or negative bounds/overflow/missing parens or empty/restrict/non-baseline rejected and _Alignof/alignof in #if/#elif rejected) and bounded integer casts `(TYPE) expr` to integer scalars/typedefs/complete enums (truncating sign/zero extension, `_Bool` normalization) including macro bodies and nested array bounds/object-like integer #define and #undef macros with nested expansion depth 32, quoted-include macros, function-like #define macro defined-ness visible only to defined/#ifdef/#ifndef/#elifdef/#elifndef/#undef (never expanded/evaluated; function-like redefinition always accepted, malformed parameter lists accepted, shared namespace last definition wins), identical redefinition allowed, empty/comment-only bodies accepted for include guards and rejected only when used in constant expressions, differing/malformed macros rejected; stable rejections for div-by-zero, bad shifts, unknown/forward/self/after-undef refs, function-like macro use in constant expressions/#if operands (E_UNSUPPORTED function-like macro 'NAME' is not supported in bindgen constant expressions), macro type names, unsupported sizeof/_Alignof/alignof forms (expressions/void/incomplete or unknown types/function or function-pointer or pointer-to-array declarators/zero or negative bounds/overflow/missing parens or empty/restrict/non-baseline) and sizeof/_Alignof/alignof in #if/#elif, casts in #if/#elif, non-integer/pointer/aggregate/array/void/function/incomplete-enum/unknown-type/anonymous-form/missing-operand/non-baseline casts, floats, strings, over-deep nesting), bounded integer conditional compilation (#if/#ifdef/#ifndef/#elif/#elifdef/#elifndef/#else/#endif with defined NAME/defined(NAME) covering both object-like and function-like macros, non-defined function-like operands rejected, undefined identifiers evaluating to 0, per-file 64-level conditional stack, inactive branches skipped without parsing/macros/quoted-include IO, include guards, #if 0 vs #if 1 around quoted includes, skipped comment/string/char/continuation handling, condition-gated diagnostics line mapping, real clang conditional C library dynamic/static parity, byte-stability for existing unconditional fixtures, #error/#warning directive semantics (active #error rejects E_UNSUPPORTED `#error directive in bindgen[: <text>]` with trimmed/comment-stripped text, anchors, included-file file:line:col prefixes, fail-fast and no output; inactive #error skipped; #warning ignored in active/inactive branches with byte-stable output; #errors still skipped), and stable rejections for unterminated/stray/duplicate-branch/malformed directives and expressions), file-scope and struct/union member-list `_Static_assert`/C23 `static_assert` checks evaluated by the same bounded constant-expression evaluator (optional plain/concatenated string message, emits nothing, member-list assertions emit no field and keep layout/output byte-identical including anonymous aggregate members, containing aggregate incomplete for self `sizeof`/`_Alignof`/`alignof`, zero condition `E_TYPE_INVALID` `static assertion failed in bindgen constant expression` with sanitized/truncated message anchored at keyword, `#if 0` skipped, enum-body/parameter-list/array-length positions `E_UNSUPPORTED` with `static assertions are only supported at file scope or inside struct/union member lists in bindgen`, malformed syntax `FORMAT`, real clang library with member assertions dynamic/static parity, byte-stability without assertions), variadic function prototypes on baseline x86-64 SysV only (trailing `...` after fixed params or bare C23 `...`, fixed-param validation, deterministic `(variadic true)` after `(ret ...)`, field ordering/reorder determinism, byte-stability without variadics, real clang `-std=c2x` variadic library with default argument promotions/dynamic+static two-backend parity, non-baseline/misplaced/repeated/missing-comma/`void`-mix/definition/field/typedef/global rejections, variadic callbacks still rejected), global-metadata/immutable-write tamper and negative matrix ; `restrict` accepted and ignored across pointer declarators after `*`, base position on pointer typedefs (`restrict ip`, `const restrict ip`/`restrict const ip`) and function-parameter array brackets (`[restrict N]`/`[restrict]`/`[const restrict N]`) in params/fields/typedefs/globals/callbacks/pointer-array params/sizeof/_Alignof/alignof (byte-identical to restrict-free output, real clang C99/C23 library dynamic/static parity), non-pointer `restrict` rejected with `restrict qualifier is only allowed on pointer types in bindgen`, array-bracket `restrict` in fields/typedefs/globals/type names rejected (`array qualifier 'restrict' is not supported by bindgen`), standalone `[const N]`/`static` parameter arrays unchanged, volatile/_Atomic unchanged (BINDGEN_OK)
make bytes-raw-test   # bytes.new_from_raw/append_raw/copy_to_raw dual-backend + unsafe checks
make unicode-case-test # Unicode case/property/trim dual-backend vectors + lookup performance sanity
make unicode-grapheme-test # Unicode UAX #29 grapheme clusters + NFC/NFD normalization dual-backend vectors + linear performance sanity
make unicode-wordbreak-test # Unicode UAX #29 word boundaries + UAX #14 line breaking + full case folding dual-backend vectors + linear performance sanity
make utf8-stream-test  # streaming UTF-8 decoder/encoder (chunk boundaries, replacement strategies, strict errors/stats) + fullwidth/halfwidth ASCII mapping dual-backend smoke + linear performance sanity
make crypto-safe-test  # SHA-1 legacy/HMAC, AES-128/192/256-GCM, ChaCha20-Poly1305, HKDF, ct_equal, zeroize_bytes, SPKI pinning dual-backend vectors/negative tests
make mstr-reclaim-test # std.mstr detach/clear_and_release/free reclaim lifecycle, large strings/aliasing/small bench and std.fs result error paths dual-backend ASan/UBSan test
make strvec-test       # std.strvec owned-string dynamic array dual-backend ASan/LSan smoke (copy/owned boundary, growth, bounds, invalid/freed/forged handles)
make fs-result-test    # std.fs result-style error API dual-backend smoke
make crypto-sign-test  # Ed25519 RFC 8032 sign/verify, X25519 RFC 7748 shared secret, opaque key handle lifecycle dual-backend vectors/negative tests
make fs-adv-test       # std.fs traversal/glob/metadata/temp/remove-tree dual-backend smoke
make fs-async-test     # std.fs async worker pool/queue/cancel/large-file dual-backend smoke
make fs-locking-test   # std.os/std.fs pread/pwrite/ftruncate/fsync/chmod/chown/flock/fcntl locks/atomic replace dual-backend smoke
make os-udp-sendto-test # std.os unconnected IPv4 UDP sendto_v4/recvfrom_v4/recvfrom_v4_into + source peer queries dual-backend ASan/fd-leak smoke
make json-stream-test  # std.json typed RFC 6901 pointer read/write + pull streaming tokenizer dual-backend/ASan/large/deep smoke
make json-patch-test   # std.json RFC 6902 JSON Patch + RFC 7396 JSON Merge Patch dual-backend vectors, atomic rollback, error classes, handle lifecycle, deep/large, ASan/LSAN
make async-anio-test   # std.async anio provider + std.sched op-token/deadline/cancel/echo dual-backend smoke (anio + epoll fallback)
make async-wakeup-test # std.async cross-thread wake/stop eventfd handles, foreign-thread/anio errors, negatives, dual-backend + ASan/LSan (ASYNC_WAKEUP_OK)
make win-iocp-test     # std.os IOCP post/cancel builtins: Linux ENOSYS stubs, diagnostics and LLVM lowering
make win-native-test   # Windows IR triple/datalayout, Linux IR fixture, driver dry-run, cross PE build
make net-unix-test     # std.net Unix domain stream/dgram socket 双后端 smoke（echo/错误路径/边界/句柄清理）
make win-suite-test    # Windows stdlib suite manifest/script gate + host interpreter/native golden runs
make win-packaging-test # reproducible Windows distribution zip/manifest/SHA-256, version consistency, script/tamper negatives, host layout smoke
make ci-evidence-test  # cross-platform GitHub Actions evidence matrix + real run log/blocker gate
make dual-abi-test     # native .anh/.anlo static ABI, metadata validation, link/reject tests
make dual-abi-dynamic-test # native .anl.so dynamic ABI, companion .anh, load-time guard, static/dynamic interop
make native-module-test # standalone libanlangrt.so.1 (SONAME/reproducible/hidden internals) + explicit typed .anl.so loader lifecycle
make native-module-import-test # native module v1 pure .anl source/stdlib imports (inlined self-contained; missing native .anh dependency rejects)
make native-module-abi-dep-test # native module .anh library dependencies: `.anh (deps ...)`/`.anlmeta dep=`, static .anlo/.anla + dynamic .anl.so transitive linking, missing/tampered/ABI/cycle negatives, determinism/cache/ASan
make anla-cli-test     # deterministic .anla archive CLI (create/list/extract, fixed order/timestamps/checksums, negative cases, ASan/LSan)
make repro-manifest-test # deterministic build manifest (`build --repro-manifest`, `verify-repro-manifest`; source/toolchain/artifact hashes, cross-dir/TMPDIR reproducibility, debug/release declarations, tamper negatives; docs/REPRODUCIBLE_BUILDS.md)
make process-signals-test # std.process spawn/wait/signal/stream/timeout/env/workdir dual-backend smoke
make process-signal-watch-test # std.process signal_watch/signal_unwatch POSIX self-pipe dual-backend + ASan/UBSan/LSan smoke
make agent-native-test # std.agent typed tool schema/args validation, least-privilege policy, HMAC audit chain/verify/replay dual-backend + ASan/LSan smoke
make agent-memory-test # std.agent_memory namespaced typed memory store (string/u64/bool), get/set/delete/list, versions/updates, canonical JSON, capacity + stable error codes dual-backend + ASan/LSan smoke
make agent-journal-test # std.agent_journal deterministic execution journal: numbered typed events, frozen time/random cursor, record/replay phases, tamper detection, canonical `anlang.journal/1` + capacity/stats dual-backend + ASan/LSan smoke
make http2-hpack-test  # std.http2 HPACK vectors/round-trip/errors + frame and stream state-machine validation dual-backend smoke
make http2-frames-test # std.http2_h2c h2c frame/connection layer: strict encode/parse, continuation/settings/ping/flow-control/RST/GOAWAY, loopback exchange and raw-wire negative scenarios dual-backend smoke
```

## Language/compiler workflow

- Surface `.anl` parsing/lowering: `src/text/frontend.c`.
- Core IR parser/checker/validator: `src/text/parser.c`, `src/validate/check.c`, `src/validate/validate.c`.
- Reference evaluator: `src/eval/eval.c`.
- LLVM IR backend: `src/backend/llvm.c`.
- CLI: `src/main.c`.
- Docs: `docs/ANL_FORMAT.md`, `docs/STDLIB.md`, `docs/LLVM_BACKEND.md`, `docs/BENCHMARKS.md`, `docs/C_FFI.md`, `docs/AGENT_NATIVE.md`.
- New Core instructions must be added consistently to parser opcode whitelist, checker, validator (effects/consumption), evaluator, LLVM backend, frontend, docs, tests and if relevant MCP/stdlib metadata.

## Standard library rules

- Vendored protocol libraries (`lib/vendor/anhttp1/`, `lib/vendor/anhttp2/`,
  `lib/vendor/anhttp3/`, `lib/vendor/angrpc/`) are synced with
  `scripts/vendor_anhttp1.sh`, `scripts/vendor_anhttp2.sh`,
  `scripts/vendor_anhttp3.sh` and `scripts/vendor_angrpc.sh`; after syncing,
  regenerate `lib/std/http1.anl`, `http2.anl`, `http3.anl` and `grpc.anl` with
  `scripts/gen_std_adapter.py` instead of editing the wrappers by hand.
- The vendored anio engine (`lib/vendor/anio/`, all five modules
  `anio.anl`, `anio_tcp.anl`, `anio_udp.anl`, `anio_pipe.anl`,
  `anio_op_tcp.anl`) is synced with `scripts/vendor_anio.sh`; the script also
  regenerates the thin adapters `lib/std/anio.anl` (`std.anio`),
  `lib/std/anio_tcp.anl`, `lib/std/anio_udp.anl`, `lib/std/anio_pipe.anl` and
  `lib/std/anio_op_tcp.anl` from the public vendor functions. Do not edit those
  adapters by hand; keep the vendored headers and script output idempotent.

- Prefer native optimized Core builtins/helpers for hot operations (slice sum/count/min/max/fill/copy/set, str.join/replace/repeat/trim, memmem/memcmp readonly, internal linkage) instead of per-element bounds-result branches or repeated concat allocations.
- Every new stdlib function must have `(doc "...")`, an entry in `docs/STDLIB.md`, a test in `examples/stdlib/coverage.anl` or `demo.anl`, and updated expected output in `tests/runner.c`.
- Semantics must be safe: clamp/check bounds, avoid shift >= width, check allocation length overflow, no unchecked raw pointer.
- Keep the LLVM backend and interpreter behavior identical; verify native builds for new stdlib tests.

## AI integration sync checklist

Whenever syntax, instructions, stdlib APIs, CLI commands, or diagnostics change:
1. Update `.claude/skills/anlang/SKILL.md` and `anlang-dev/SKILL.md` if relevant.
2. Update `mcp/anlang_mcp.py` tool descriptions/schemas or add new tools if needed.
3. Update `docs/AI_TOOLING.md` and machine-readable summaries.
4. Run `python3 tests/mcp_smoke.py` to verify MCP initialize/tools/list/call/resources.
5. Update benchmark expected outputs/baseline when workloads change.
