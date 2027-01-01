#!/usr/bin/env python3
"""Check that AI skills, MCP tools/resources, docs, stdlib and Make targets stay in sync."""
import importlib.util, re, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("anlang_mcp", ROOT / "mcp" / "anlang_mcp.py")
mcp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mcp)
ai_doc = (ROOT / "docs" / "AI_TOOLING.md").read_text()
skill = (ROOT / ".claude" / "skills" / "anlang" / "SKILL.md").read_text()
skill_dev = (ROOT / ".claude" / "skills" / "anlang-dev" / "SKILL.md").read_text()
readme = (ROOT / "README.md").read_text()
readme_cn = (ROOT / "README.zh-CN.md").read_text()
errors = []
for tool in mcp.TOOLS:
    name = tool["name"]
    if name not in ai_doc:
        errors.append(f"MCP tool missing from docs/AI_TOOLING.md: {name}")
for res in mcp.RESOURCES:
    if res["uri"] not in ai_doc:
        errors.append(f"MCP resource missing from docs/AI_TOOLING.md: {res['uri']}")
    if not (ROOT / res["path"]).exists():
        errors.append(f"MCP resource path missing: {res['path']}")
for doc_name, text in [("anlang", skill), ("anlang-dev", skill_dev)]:
    if "MCP" not in text or "make test" not in text:
        errors.append(f"skill {doc_name} missing MCP/test workflow references")
# stdlib modules must be documented, and the submodule copy must stay byte-identical
stdlib_doc = (ROOT / "docs" / "STDLIB.md").read_text()
submodule_stdlib_doc = ROOT / "anlang" / "docs" / "STDLIB.md"
if not submodule_stdlib_doc.is_file():
    errors.append("anlang/docs/STDLIB.md missing")
elif (ROOT / "docs" / "STDLIB.md").read_bytes() != submodule_stdlib_doc.read_bytes():
    errors.append("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
mods = []
for f in sorted((ROOT / "lib" / "std").glob("*.anl")):
    m = re.search(r"\(module\s+([^\s\)]+)", f.read_text())
    if m:
        mods.append(m.group(1))
        if m.group(1) not in stdlib_doc:
            errors.append(f"stdlib module missing from docs/STDLIB.md: {m.group(1)}")
mcp_text = (ROOT / "mcp" / "anlang_mcp.py").read_text()
if f"List {len(mods)} standard library modules" not in mcp_text:
    errors.append(f"mcp/anlang_mcp.py stdlib module count is not {len(mods)}")
# std.regex / std.zlib result APIs and std.strvec error/handle contract must
# stay documented across STDLIB.md, the anlang skill, MCP and AI_TOOLING.
api_tokens = ("regex_compile_result", "regex_match_result", "compile_result",
              "match_span", "matches_span", "zlib_result",
              "compress_result", "decompress_result",
              "gzip_compress_result", "gzip_decompress_result", "std.strvec")
for token in api_tokens:
    if token not in stdlib_doc:
        errors.append(f"docs/STDLIB.md missing API token: {token}")
for token in ("compile_result", "match_span", "matches_span", "zlib_result",
              "decompress_result", "gzip_compress_result",
              "gzip_decompress_result", "std.strvec", "fail-closed"):
    if token not in skill:
        errors.append(f".claude/skills/anlang/SKILL.md missing API token: {token}")
    if token not in mcp_text:
        errors.append(f"mcp/anlang_mcp.py missing API token: {token}")
for token in ("compile_result", "match_span", "zlib_result",
              "decompress_result", "gzip_decompress_result", "std.strvec"):
    if token not in ai_doc:
        errors.append(f"docs/AI_TOOLING.md missing API token: {token}")
# required Makefile targets
makefile = (ROOT / "Makefile").read_text()
for target in ["test", "sanitize", "mcp-test", "mem-test", "io-test",
               "test", "ffi-aggregate-test", "ffi-union-varargs-test", "ffi-multi-callback-test", "variadic-callbacks-test", "async-wakeup-test", "coro-string-test", "sanitize", "pattern-match-nested-test", "string-thread-test", "mcp-test", "mem-test", "io-test", "backend-test", "llvm-own-region-test", "region-parity-test", "proven-trap-test", "consistency-test", "agent-native-test", "agent-memory-test", "agent-journal-test", "agent-collab-test", "coro-typed-test", "coro-float-test", "coro-match-test", "coro-try-result-test", "language-completion-test", "syntax-sugar-contract-test", "slice-bounds-test", "deref-noncopy-test", "native-module-test", "native-module-import-test", "native-module-abi-dep-test", "pattern-match-test", "defer-test", "i128-test", "top-level-const-test", "anh-const-test", "traits-spec-test", "traits-test", "traits-default-test", "traits-generic-test", "traits-assoc-test", "traits-super-test", "traits-const-test", "traits-gat-spec-test", "traits-gat-syntax-test", "traits-gat-test", "traits-gat-generic-test", "traits-gat-contract-test", "traits-instcache-test", "traits-gat-7d-test", "traits-object-syntax-test", "traits-object-spec-test", "traits-object-safety-test", "traits-object-dyn-test", "traits-object-method-value-test", "traits-object-abi-test", "closures-spec-test", "closures-copy-test", "closures-move-test", "closures-borrow-test", "closures-borrow-mut-test", "closures-borrow-mut-call-test", "closures-borrow-mut-reborrow-test", "closures-borrow-mut-nested-test", "closures-borrow-mut-aggregate-test", "closures-borrow-mut-inner-test", "closures-bench-test", "closures-unsafe-test", "closures-interop-test", "closures-fuzz-test", "import-limits-test", "docs-drift-test", "fixture-discovery-test", "diagnostics-catalog-test", "ci-evidence-test", "sync-test", "release-readiness-test", "deb", "anhi-test", "dual-abi-test", "dual-abi-dynamic-test", "module-graph-test", "anla-cli-test", "repro-manifest-test", "fuzz-test", "fuzz-gate-test", "http2-hpack-test", "http2-frames-test", "visibility-test", "incremental-hash-test", "diag-test", "vec-test", "strbuf-test", "strbuf-hex-test", "strbuf-slice-test", "mstr-test", "mstr-fuzz-test", "mstr-view-test", "mstr-reclaim-test", "bench-mstr", "stdlib-evidence-test", "set-test", "map-test", "for-test", "safety-test", "deps-test", "property-test", "codec-test", "fs-result-test", "fs-adv-test", "fs-async-test", "fs-locking-test", "utf8-test", "utf8-stream-test", "unicode-case-test", "unicode-grapheme-test", "unicode-wordbreak-test", "json-query-test", "json-stream-test", "json-dom-test", "json-patch-test", "std-http1-test", "std-http2-test", "std-http3-test", "std-grpc-test", "std-protocols-test", "std-protocols2-test", "http-client-test", "http1-server-test", "anio-adapter-test", "anio-revendor-test", "tls-next-test", "tls-handshake-test", "tls-server-suite-test", "crypto-safe-test", "crypto-sign-test", "provider-conformance-test", "simd-test", "simd32-test", "simd-prims2-test", "bytes-prims3-test", "bytes-prims4-test", "unchecked-prims5-test", "prims6-test", "c-abi-test", "ffi-test", "bindgen-test", "bytes-raw-test", "manifest-test", "manifest-cli-test", "gopt-test", "gpair-test", "gres-test", "gdeque-test", "gdeque-each-test", "gstrmap-test", "gpq-test", "gmap-test", "gmap-each-test", "gset-test", "gvec-each-test", "generics-borrow-test", "generics-borrow-alias-test", "thread-test", "thread-arena-test", "thread-exit-test", "async-provider-test", "async-anio-test", "net-anio-test", "coro-sched-test", "coro-entry-test", "io-uring-test", "io-uring-ring-test", "io-uring-ops-test", "io-uring-sock-test", "kqueue-stub-test", "iocp-stub-test", "iocp-overlapped-stub-test", "win-iocp-test", "win-native-test", "win-suite-test", "win-packaging-test", "kqueue-compile-guard", "os-zero-copy-test", "reuseport-test", "os-udp-sendto-test", "os-udp-multicast-test", "process-time-test", "process-signals-test", "process-signal-watch-test", "net-unix-test", "bench", "ir-fuzz-test", "ir-fuzz-bench-test", "bench-size", "bench-size-update", "collections-bench", "collections-bench-update", "collections-bench-test", "strmap-arena-test"]:
    if not re.search(rf"^{re.escape(target)}:", makefile, re.M):
        errors.append(f"Makefile target missing: {target}")
# key docs must exist and reference the drift gate
for rel in ["docs/ANL_FORMAT.md", "docs/FUNCTION_VALUES.md", "docs/CONCURRENCY.md",
            "docs/DEBUGGING.md", "docs/LLVM_BACKEND.md", "docs/DUAL_ABI.md",
            "docs/WINDOWS.md", "docs/RAW_MEMORY.md", "docs/TRAITS.md",
            "docs/TRAITS_GAT.md", "docs/TRAITS_OBJECTS.md", "docs/DIAGNOSTICS.md",
            "docs/CLOSURES.md"]:
    if not (ROOT / rel).is_file() or (ROOT / rel).stat().st_size == 0:
        errors.append(f"key doc missing: {rel}")
mutable_global_msg = "mutable global declarations are not supported in AnLang 1.x"
for rel, needles in [
    ("docs/ANL_FORMAT.md", (mutable_global_msg, "(var ...)", "(global ...)",
                            "(static ...)", "(mutable ...)", "原子/TLS")),
    ("docs/CORE_IR.md", (mutable_global_msg, "(var ...)", "(global ...)",
                         "(static ...)", "(mutable ...)", "原子/TLS")),
    ("docs/VALIDATOR.md", (mutable_global_msg, "(var ...)", "(global ...)",
                           "(static ...)", "(mutable ...)")),
    ("docs/DIAGNOSTICS.md", (mutable_global_msg, "(var ...)", "(global ...)",
                             "(static ...)", "(mutable ...)")),
]:
    doc_text = (ROOT / rel).read_text()
    for needle in needles:
        if needle not in doc_text:
            errors.append(f"{rel} missing mutable-global contract {needle!r}")
traits_doc = (ROOT / "docs" / "TRAITS.md").read_text()
objects_doc = (ROOT / "docs" / "TRAITS_OBJECTS.md").read_text()
completion_doc = (ROOT / "docs" / "LANGUAGE_COMPLETION.md").read_text()
for needle in ("## 8. 错误码表", "E_TRAIT_BOUND", "E_ORPHAN_IMPL",
               "E_IMPL_CONFLICT", "E_TRAIT_METHOD",
               "no impl of trait", "impl target type must be a concrete",
               "where clauses are not supported in this version",
               "make traits-test", "tests/traits_smoke.py"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
for needle in ("docs/TRAITS.md", "make traits-spec-test", "tests/traits_spec_smoke.py",
               "make pattern-match-test", "tests/pattern_match_smoke.py",
               "pattern-match", "make traits-test", "tests/traits_smoke.py"):
    if needle not in completion_doc:
        errors.append(f"docs/LANGUAGE_COMPLETION.md missing {needle!r}")
for needle in ("pattern-match-test", "tests/pattern_match_smoke.py"):
    if needle not in ai_doc:
        errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
if not (ROOT / "tests" / "pattern_match_smoke.py").is_file():
    errors.append("tests/pattern_match_smoke.py missing")
if "pattern-match-nested-test" not in ai_doc or "tests/pattern_match_nested_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing pattern-match-nested-test reference")
if not (ROOT / "tests" / "pattern_match_nested_smoke.py").is_file():
    errors.append("tests/pattern_match_nested_smoke.py missing")
if "pattern-match-nested-test" not in makefile:
    errors.append("Makefile target missing: pattern-match-nested-test")
if "tests/pattern_match_nested_smoke.py" not in makefile:
    errors.append("Makefile does not run tests/pattern_match_nested_smoke.py")
anl_format_doc = (ROOT / "docs" / "ANL_FORMAT.md").read_text()
for needle in ("(match", "通配", "穷尽", "不可达", "重复", "struct"):
    if needle not in anl_format_doc:
        errors.append(f"docs/ANL_FORMAT.md missing match pattern text {needle!r}")
for needle in ("traits-spec-test", "tests/traits_spec_smoke.py",
               "traits-test", "tests/traits_smoke.py"):
    if needle not in ai_doc:
        errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
if "docs-drift-test" not in ai_doc or "tests/docs_drift_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing docs-drift-test reference")
if "fixture-discovery-test" not in ai_doc or "tests/fixture_discovery_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing fixture-discovery-test reference")
if not (ROOT / "tests" / "fixture_discovery_smoke.py").is_file():
    errors.append("tests/fixture_discovery_smoke.py missing")
if ("diagnostics-catalog-test" not in ai_doc or
        "tests/diagnostics_catalog_smoke.py" not in ai_doc or
        "docs/DIAGNOSTICS.md" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing diagnostics-catalog-test/docs/DIAGNOSTICS.md reference")
if not (ROOT / "tests" / "diagnostics_catalog_smoke.py").is_file():
    errors.append("tests/diagnostics_catalog_smoke.py missing")
if not (ROOT / "tests" / "cases" / "EXPECTED.json").is_file():
    errors.append("tests/cases/EXPECTED.json missing")
if "make ffi-test" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing make ffi-test entry")
if ("make bindgen-test" not in ai_doc or
        "tests/bindgen_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing make bindgen-test entry")
if ("bindgen-test" not in makefile or
        "tests/bindgen_smoke.py" not in makefile):
    errors.append("Makefile missing bindgen-test target")
if not (ROOT / "tests" / "bindgen_smoke.py").is_file():
    errors.append("tests/bindgen_smoke.py missing")
for label, text in (("docs/C_FFI.md", (ROOT / "docs" / "C_FFI.md").read_text()),):
    for needle in ("anlangc bindgen", "make bindgen-test",
                   "tests/bindgen_smoke.py", "BINDGEN_OK",
                   "本地引号 `#include`", "include-once", "16 MiB"):
        if needle not in text:
            errors.append(f"{label} missing {needle!r}")
if ("make ffi-aggregate-test" not in ai_doc or
        "tests/ffi_aggregate_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing make ffi-aggregate-test entry")
if ("make ffi-union-varargs-test" not in ai_doc or
        "tests/ffi_union_varargs_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing make ffi-union-varargs-test entry")
if ("make ffi-multi-callback-test" not in ai_doc or
        "tests/ffi-multi-callback_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing make ffi-multi-callback-test entry")
if ("make variadic-callbacks-test" not in ai_doc or
        "tests/variadic_callbacks_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing make variadic-callbacks-test entry")
if ("variadic-callbacks-test" not in makefile or
        "tests/variadic_callbacks_smoke.py" not in makefile):
    errors.append("Makefile missing variadic-callbacks-test target")
if not (ROOT / "tests" / "variadic_callbacks_smoke.py").is_file():
    errors.append("tests/variadic_callbacks_smoke.py missing")
if "variadic-callbacks-test" not in completion_doc or \
        "tests/variadic_callbacks_smoke.py" not in completion_doc:
    errors.append("docs/LANGUAGE_COMPLETION.md missing variadic-callbacks-test reference")
if "variadic-callbacks-test" not in skill_dev:
    errors.append(".claude/skills/anlang-dev/SKILL.md missing variadic-callbacks-test entry")
if "make proven-trap-test" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing make proven-trap-test entry")
for needle in ("make ir-fuzz-test", "make bench-size", "tests/ir_fuzz_smoke.py",
               "tests/bench_size_smoke.py", "tests/bench/size_baseline.json"):
    if needle not in ai_doc:
        errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
for rel in ("tests/ir_fuzz_smoke.py", "tests/bench_size_smoke.py",
            "tests/ir_fuzz_bench_smoke.py", "tests/bench/size_baseline.json"):
    if not (ROOT / rel).is_file():
        errors.append(f"required fuzz/bench file missing: {rel}")
bench_doc = (ROOT / "docs" / "BENCHMARKS.md").read_text()
for needle in ("make bench-size", "tests/bench/size_baseline.json",
               "tests/bench_size_smoke.py"):
    if needle not in bench_doc:
        errors.append(f"docs/BENCHMARKS.md missing {needle!r}")
ci_text = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
if "make pattern-match-nested-test" not in ci_text:
    errors.append("CI workflow missing make pattern-match-nested-test step")
if "make ffi-test" not in ci_text:
    errors.append("CI workflow missing make ffi-test step")
if "make bindgen-test" not in ci_text:
    errors.append("CI workflow missing make bindgen-test step")
if "make ffi-aggregate-test" not in ci_text:
    errors.append("CI workflow missing make ffi-aggregate-test step")
if "make ffi-union-varargs-test" not in ci_text:
    errors.append("CI workflow missing make ffi-union-varargs-test step")
if "make ffi-multi-callback-test" not in ci_text:
    errors.append("CI workflow missing make ffi-multi-callback-test step")
if "make variadic-callbacks-test" not in ci_text:
    errors.append("CI workflow missing make variadic-callbacks-test step")
for needle in ("make ir-fuzz-test", "make bench-size", "make ir-fuzz-bench-test"):
    if needle not in ci_text:
        errors.append(f"CI workflow missing {needle} step")
if "make traits-spec-test" not in ci_text:
    errors.append("CI workflow missing make traits-spec-test step")
if "make traits-test" not in ci_text:
    errors.append("CI workflow missing make traits-test step")
if "make traits-default-test" not in ci_text:
    errors.append("CI workflow missing make traits-default-test step")
if "make traits-generic-test" not in ci_text:
    errors.append("CI workflow missing make traits-generic-test step")
if "traits-generic-test" not in ai_doc or "tests/traits_generic_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-generic-test reference")
if "traits-assoc-test" not in ai_doc or "tests/traits_assoc_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-assoc-test reference")
if "make traits-assoc-test" not in ci_text:
    errors.append("CI workflow missing make traits-assoc-test step")
for needle in ("traits-assoc-test", "tests/traits_assoc_smoke.py"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
if "traits-super-test" not in ai_doc or "tests/traits_super_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-super-test reference")
if "make traits-super-test" not in ci_text:
    errors.append("CI workflow missing make traits-super-test step")
for needle in ("traits-super-test", "tests/traits_super_smoke.py",
               "supertrait", "E_TRAIT_BOUND"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
if "traits-super-test" not in completion_doc or "tests/traits_super_smoke.py" not in completion_doc:
    errors.append("docs/LANGUAGE_COMPLETION.md missing traits-super-test reference")
if "traits-const-test" not in ai_doc or "tests/traits_const_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-const-test reference")
if "make traits-const-test" not in ci_text:
    errors.append("CI workflow missing make traits-const-test step")
for needle in ("traits-const-test", "tests/traits_const_smoke.py"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
if "traits-gat-spec-test" not in ai_doc or "tests/traits_gat_spec_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-gat-spec-test reference")
if "make traits-gat-spec-test" not in ci_text:
    errors.append("CI workflow missing make traits-gat-spec-test step")
if "traits-gat-spec-test" not in makefile or "tests/traits_gat_spec_smoke.py" not in makefile:
    errors.append("Makefile missing traits-gat-spec-test target or test script")
for needle in ("traits-gat-spec-test", "tests/traits_gat_spec_smoke.py", "TRAITS_GAT.md"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
if "associated type type-params must not be empty" not in traits_doc:
    errors.append("docs/TRAITS.md missing empty GAT parameter diagnostic text")
if "traits-gat-syntax-test" not in ai_doc or "tests/traits_gat_syntax_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-gat-syntax-test reference")
if "make traits-gat-syntax-test" not in ci_text:
    errors.append("CI workflow missing make traits-gat-syntax-test step")
if "traits-gat-syntax-test" not in makefile or "tests/traits_gat_syntax_smoke.py" not in makefile:
    errors.append("Makefile missing traits-gat-syntax-test target or test script")
for needle in ("traits-gat-syntax-test", "tests/traits_gat_syntax_smoke.py", "TRAITS_GAT.md"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
if not (ROOT / "docs" / "TRAITS_GAT.md").is_file():
    errors.append("docs/TRAITS_GAT.md missing")
if not (ROOT / "tests" / "traits_gat_spec_smoke.py").is_file():
    errors.append("tests/traits_gat_spec_smoke.py missing")
if not (ROOT / "tests" / "traits_gat_syntax_smoke.py").is_file():
    errors.append("tests/traits_gat_syntax_smoke.py missing")
if "traits-gat-test" not in ai_doc or "tests/traits_gat_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-gat-test reference")
if "make traits-gat-test" not in ci_text:
    errors.append("CI workflow missing make traits-gat-test step")
if "traits-gat-test" not in makefile or "tests/traits_gat_smoke.py" not in makefile:
    errors.append("Makefile missing traits-gat-test target or test script")
for needle in ("traits-gat-test", "tests/traits_gat_smoke.py", "TRAITS_GAT.md"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
if not (ROOT / "tests" / "traits_gat_smoke.py").is_file():
    errors.append("tests/traits_gat_smoke.py missing")
if "traits-gat-generic-test" not in ai_doc or "tests/traits_gat_generic_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-gat-generic-test reference")
if "make traits-gat-generic-test" not in ci_text:
    errors.append("CI workflow missing make traits-gat-generic-test step")
if "traits-gat-generic-test" not in makefile or "tests/traits_gat_generic_smoke.py" not in makefile:
    errors.append("Makefile missing traits-gat-generic-test target or test script")
for needle in ("traits-gat-generic-test", "tests/traits_gat_generic_smoke.py", "TRAITS_GAT.md"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
if not (ROOT / "tests" / "traits_gat_generic_smoke.py").is_file():
    errors.append("tests/traits_gat_generic_smoke.py missing")
if "traits-gat-contract-test" not in ai_doc or "tests/traits_gat_contract_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-gat-contract-test reference")
if "make traits-gat-contract-test" not in ci_text:
    errors.append("CI workflow missing make traits-gat-contract-test step")
if "traits-gat-contract-test" not in makefile or "tests/traits_gat_contract_smoke.py" not in makefile:
    errors.append("Makefile missing traits-gat-contract-test target or test script")
for needle in ("traits-gat-contract-test", "tests/traits_gat_contract_smoke.py", "TRAITS_GAT.md"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
if not (ROOT / "tests" / "traits_gat_contract_smoke.py").is_file():
    errors.append("tests/traits_gat_contract_smoke.py missing")
if "traits-instcache-test" not in ai_doc or "tests/traits_instcache_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-instcache-test reference")
if "make traits-instcache-test" not in ci_text:
    errors.append("CI workflow missing make traits-instcache-test step")
if "traits-instcache-test" not in makefile or "tests/traits_instcache_smoke.py" not in makefile:
    errors.append("Makefile missing traits-instcache-test target or test script")
for needle in ("traits-instcache-test", "tests/traits_instcache_smoke.py",
               "TRAITS.md", "contract-hash", "codegen-hash"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
for needle in ("(contract-hash", "(codegen-hash", "traits-instcache-test"):
    if needle not in anl_format_doc:
        errors.append(f"docs/ANL_FORMAT.md missing {needle!r}")
if "traits-instcache-test" not in stdlib_doc:
    errors.append("docs/STDLIB.md missing traits-instcache-test reference")
if not (ROOT / "tests" / "traits_instcache_smoke.py").is_file():
    errors.append("tests/traits_instcache_smoke.py missing")
if "traits-gat-7d-test" not in ai_doc or "tests/traits_gat_7d_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-gat-7d-test reference")
if "make traits-gat-7d-test" not in ci_text:
    errors.append("CI workflow missing make traits-gat-7d-test step")
if "traits-gat-7d-test" not in makefile or "tests/traits_gat_7d_smoke.py" not in makefile:
    errors.append("Makefile missing traits-gat-7d-test target or test script")
for needle in ("traits-gat-7d-test", "tests/traits_gat_7d_smoke.py", "TRAITS_GAT.md"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
if not (ROOT / "tests" / "traits_gat_7d_smoke.py").is_file():
    errors.append("tests/traits_gat_7d_smoke.py missing")
if "traits-object-syntax-test" not in ai_doc or "tests/traits_object_syntax_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-object-syntax-test reference")
if "make traits-object-syntax-test" not in ci_text:
    errors.append("CI workflow missing make traits-object-syntax-test step")
if "traits-object-syntax-test" not in makefile or "tests/traits_object_syntax_smoke.py" not in makefile:
    errors.append("Makefile missing traits-object-syntax-test target or test script")
for needle in ("traits-object-syntax-test", "tests/traits_object_syntax_smoke.py", "TRAITS_OBJECTS.md"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
if not (ROOT / "tests" / "traits_object_syntax_smoke.py").is_file():
    errors.append("tests/traits_object_syntax_smoke.py missing")
if "traits-object-spec-test" not in ai_doc or "tests/traits_objects_spec_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-object-spec-test reference")
if "make traits-object-spec-test" not in ci_text:
    errors.append("CI workflow missing make traits-object-spec-test step")
if "traits-object-spec-test" not in makefile or "tests/traits_objects_spec_smoke.py" not in makefile:
    errors.append("Makefile missing traits-object-spec-test target or test script")
for needle in ("traits-object-spec-test", "tests/traits_objects_spec_smoke.py", "TRAITS_OBJECTS.md"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
if not (ROOT / "docs" / "TRAITS_OBJECTS.md").is_file():
    errors.append("docs/TRAITS_OBJECTS.md missing")
if not (ROOT / "tests" / "traits_objects_spec_smoke.py").is_file():
    errors.append("tests/traits_objects_spec_smoke.py missing")
if "traits-object-safety-test" not in ai_doc or "tests/traits_object_safety_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-object-safety-test reference")
if "make traits-object-safety-test" not in ci_text:
    errors.append("CI workflow missing make traits-object-safety-test step")
if "traits-object-safety-test" not in makefile or "tests/traits_object_safety_smoke.py" not in makefile:
    errors.append("Makefile missing traits-object-safety-test target or test script")
for needle in ("traits-object-safety-test", "tests/traits_object_safety_smoke.py",
               "TRAITS_OBJECT_SAFETY_OK", "TRAITS_OBJECTS.md"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
if not (ROOT / "tests" / "traits_object_safety_smoke.py").is_file():
    errors.append("tests/traits_object_safety_smoke.py missing")
if "traits-object-dyn-test" not in ai_doc or "tests/traits_object_dyn_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-object-dyn-test reference")
if "make traits-object-dyn-test" not in ci_text:
    errors.append("CI workflow missing make traits-object-dyn-test step")
if "traits-object-dyn-test" not in makefile or "tests/traits_object_dyn_smoke.py" not in makefile:
    errors.append("Makefile missing traits-object-dyn-test target or test script")
for needle in ("traits-object-dyn-test", "tests/traits_object_dyn_smoke.py",
               "TRAITS_OBJECT_DYN_OK", "TRAITS_OBJECTS.md"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
if not (ROOT / "tests" / "traits_object_dyn_smoke.py").is_file():
    errors.append("tests/traits_object_dyn_smoke.py missing")
if "traits-object-method-value-test" not in ai_doc or "tests/traits_object_method_value_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-object-method-value-test reference")
if "make traits-object-method-value-test" not in ci_text:
    errors.append("CI workflow missing make traits-object-method-value-test step")
if "traits-object-method-value-test" not in makefile or "tests/traits_object_method_value_smoke.py" not in makefile:
    errors.append("Makefile missing traits-object-method-value-test target or test script")
for needle in ("traits-object-method-value-test",
               "tests/traits_object_method_value_smoke.py",
               "TRAITS_OBJECT_METHOD_VALUE_OK", "TRAITS_OBJECTS.md"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
if not (ROOT / "tests" / "traits_object_method_value_smoke.py").is_file():
    errors.append("tests/traits_object_method_value_smoke.py missing")
if "traits-object-method-value-test" not in stdlib_doc:
    errors.append("docs/STDLIB.md missing traits-object-method-value-test reference")
if "阶段 8D" not in stdlib_doc:
    errors.append("docs/STDLIB.md missing stage 8D status text")
if "traits-object-abi-test" not in ai_doc or "tests/traits_object_abi_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing traits-object-abi-test reference")
if "make traits-object-abi-test" not in ci_text:
    errors.append("CI workflow missing make traits-object-abi-test step")
if "traits-object-abi-test" not in makefile or "tests/traits_object_abi_smoke.py" not in makefile:
    errors.append("Makefile missing traits-object-abi-test target or test script")
for needle in ("traits-object-abi-test", "tests/traits_object_abi_smoke.py",
               "TRAITS_OBJECT_ABI_OK", "trait-objects", "TRAITS_OBJECTS.md"):
    if needle not in traits_doc:
        errors.append(f"docs/TRAITS.md missing {needle!r}")
for needle in ("traits-object-abi-test", "tests/traits_object_abi_smoke.py",
               "TRAITS_OBJECT_ABI_OK", "trait-objects", "abi-version"):
    if needle not in objects_doc:
        errors.append(f"docs/TRAITS_OBJECTS.md missing {needle!r}")
if not (ROOT / "tests" / "traits_object_abi_smoke.py").is_file():
    errors.append("tests/traits_object_abi_smoke.py missing")
if "traits-object-abi-test" not in stdlib_doc:
    errors.append("docs/STDLIB.md missing traits-object-abi-test reference")
if "阶段 8E" not in stdlib_doc:
    errors.append("docs/STDLIB.md missing stage 8E status text")
if "traits-const-test" not in completion_doc or "tests/traits_const_smoke.py" not in completion_doc:
    errors.append("docs/LANGUAGE_COMPLETION.md missing traits-const-test reference")
if "make fixture-discovery-test" not in ci_text:
    errors.append("CI workflow missing make fixture-discovery-test step")
if "make proven-trap-test" not in ci_text:
    errors.append("CI workflow missing make proven-trap-test step")
if "region-parity-test" not in ai_doc or "tests/region_parity_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing region-parity-test entry")
if "region-parity-test" not in makefile or "tests/region_parity_smoke.py" not in makefile:
    errors.append("Makefile missing region-parity-test target")
if not (ROOT / "tests" / "region_parity_smoke.py").is_file():
    errors.append("tests/region_parity_smoke.py missing")
if "make region-parity-test" not in ci_text:
    errors.append("CI workflow missing make region-parity-test step")
if "make diagnostics-catalog-test" not in ci_text:
    errors.append("CI workflow missing make diagnostics-catalog-test step")
if "net-anio-test" not in ai_doc or "tests/net_anio_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing net anio test entry")
if "net-anio-test" not in makefile:
    errors.append("Makefile target missing: net-anio-test")
if "tests/net_anio_smoke.py" not in makefile:
    errors.append("Makefile does not run tests/net_anio_smoke.py")
if "make net-anio-test" not in ci_text:
    errors.append("CI workflow missing make net-anio-test step")
if not (ROOT / "tests" / "net_anio_smoke.py").is_file():
    errors.append("tests/net_anio_smoke.py missing")
if "async-wakeup-test" not in ai_doc or "tests/async_wakeup_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing async-wakeup-test entry")
if "async-wakeup-test" not in makefile or "tests/async_wakeup_smoke.py" not in makefile:
    errors.append("Makefile missing async-wakeup-test target or test script")
if "async-wakeup-test" not in ci_text:
    errors.append("CI workflow missing async-wakeup-test step")
if not (ROOT / "tests" / "async_wakeup_smoke.py").is_file():
    errors.append("tests/async_wakeup_smoke.py missing")
if "async-wakeup-test" not in completion_doc:
    errors.append("docs/LANGUAGE_COMPLETION.md missing async-wakeup-test reference")
async_migration = (ROOT / "docs" / "ASYNC_ANIO_MIGRATION.md").read_text()
if "net-anio-test" not in async_migration or "tests/net_anio_smoke.py" not in async_migration:
    errors.append("docs/ASYNC_ANIO_MIGRATION.md missing net-anio-test reference")
if "top-level-const-test" not in ai_doc or "tests/top_level_const_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing top-level const test entry")
if "top-level-const-test" not in makefile:
    errors.append("Makefile target missing: top-level-const-test")
if "tests/top_level_const_smoke.py" not in makefile:
    errors.append("Makefile does not run tests/top_level_const_smoke.py")
if "make top-level-const-test" not in ci_text:
    errors.append("CI workflow missing make top-level-const-test step")
if "anh-const-test" not in ai_doc or "tests/anh_const_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing anh-const-test reference")
if "anh-const-test" not in makefile:
    errors.append("Makefile target missing: anh-const-test")
if "tests/anh_const_smoke.py" not in makefile:
    errors.append("Makefile does not run tests/anh_const_smoke.py")
if "make anh-const-test" not in ci_text:
    errors.append("CI workflow missing make anh-const-test step")
if not (ROOT / "tests" / "anh_const_smoke.py").is_file():
    errors.append("tests/anh_const_smoke.py missing")
for needle in ("make pattern-match-test", "make pattern-match-nested-test"):
    if needle not in ci_text:
        errors.append(f"CI workflow missing {needle} step")
if "defer-test" not in ai_doc or "tests/defer_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing defer test entry")
if "defer-test" not in makefile:
    errors.append("Makefile target missing: defer-test")
if "tests/defer_smoke.py" not in makefile:
    errors.append("Makefile does not run tests/defer_smoke.py")
if "make defer-test" not in ci_text:
    errors.append("CI workflow missing make defer-test step")
if not (ROOT / "tests" / "defer_smoke.py").is_file():
    errors.append("tests/defer_smoke.py missing")
if "slice-bounds-test" not in ai_doc or "tests/slice_bounds_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing slice bounds test entry")
if "slice-bounds-test" not in makefile:
    errors.append("Makefile target missing: slice-bounds-test")
if "tests/slice_bounds_smoke.py" not in makefile:
    errors.append("Makefile does not run tests/slice_bounds_smoke.py")
if "make slice-bounds-test" not in ci_text:
    errors.append("CI workflow missing make slice-bounds-test step")
if "deref-noncopy-test" not in ai_doc or "tests/deref_noncopy_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing deref non-copy test entry")
if "deref-noncopy-test" not in makefile:
    errors.append("Makefile target missing: deref-noncopy-test")
if "tests/deref_noncopy_smoke.py" not in makefile:
    errors.append("Makefile does not run tests/deref_noncopy_smoke.py")
if "make deref-noncopy-test" not in ci_text:
    errors.append("CI workflow missing make deref-noncopy-test step")
if not (ROOT / "tests" / "deref_noncopy_smoke.py").is_file():
    errors.append("tests/deref_noncopy_smoke.py missing")
deref_format = (ROOT / "docs" / "ANL_FORMAT.md").read_text()
for needle in ("(deref R)", "move", "cannot move out of an immutable reference"):
    if needle not in deref_format:
        errors.append(f"docs/ANL_FORMAT.md missing deref non-copy contract {needle!r}")
if "deref of non-Copy values is not supported" in deref_format:
    errors.append("docs/ANL_FORMAT.md still documents removed non-Copy deref gap")
deref_completion = (ROOT / "docs" / "LANGUAGE_COMPLETION.md").read_text()
for needle in ("deref-noncopy-test", "tests/deref_noncopy_smoke.py"):
    if needle not in deref_completion:
        errors.append(f"docs/LANGUAGE_COMPLETION.md missing deref non-copy ref {needle!r}")
if "deref of non-Copy values is not supported" in deref_completion:
    errors.append("docs/LANGUAGE_COMPLETION.md still documents removed non-Copy deref gap")
deref_llvm = (ROOT / "docs" / "LLVM_BACKEND.md").read_text()
if "deref" not in deref_llvm or "tests/deref_noncopy_smoke.py" not in deref_llvm:
    errors.append("docs/LLVM_BACKEND.md missing deref non-copy lowering note")
if "deref-noncopy-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing deref-noncopy-test entry")
if ("string-thread-test" not in ai_doc or
        "tests/string_thread_safety_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing string thread safety test entry")
if ("string-thread-test" not in makefile or
        "tests/string_thread_safety_smoke.py" not in makefile):
    errors.append("Makefile missing string-thread-test target")
if "string-thread-test" not in ci_text:
    errors.append("CI workflow missing string-thread-test step")
if ("thread-exit-test" not in ai_doc or
        "tests/thread_exit_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing thread exit test entry")
if ("thread-exit-test" not in makefile or
        "tests/thread_exit_smoke.py" not in makefile):
    errors.append("Makefile missing thread-exit-test target")
if "thread-exit-test" not in ci_text:
    errors.append("CI workflow missing thread-exit-test step")
if "process-signal-watch-test" not in ai_doc or "tests/process_signal_watch_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing process signal watch test entry")
if "process-signal-watch-test" not in makefile:
    errors.append("Makefile target missing: process-signal-watch-test")
if "tests/process_signal_watch_smoke.py" not in makefile:
    errors.append("Makefile does not run tests/process_signal_watch_smoke.py")
if "make process-signal-watch-test" not in ci_text:
    errors.append("CI workflow missing make process-signal-watch-test step")
if ("reuseport-test" not in ai_doc or
        "tests/os_setsockopt_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing reuseport-test entry")
if ("reuseport-test" not in makefile or
        "tests/os_setsockopt_smoke.py" not in makefile):
    errors.append("Makefile missing reuseport-test target")
if "reuseport-test" not in ci_text:
    errors.append("CI workflow missing reuseport-test step")
if not (ROOT / "tests" / "os_setsockopt_smoke.py").is_file():
    errors.append("tests/os_setsockopt_smoke.py missing")
if ("os-udp-sendto-test" not in ai_doc or
        "tests/os_udp_sendto_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing os-udp-sendto-test entry")
if ("os-udp-sendto-test" not in makefile or
        "tests/os_udp_sendto_smoke.py" not in makefile):
    errors.append("Makefile missing os-udp-sendto-test target")
if "os-udp-sendto-test" not in ci_text:
    errors.append("CI workflow missing os-udp-sendto-test step")
if not (ROOT / "tests" / "os_udp_sendto_smoke.py").is_file():
    errors.append("tests/os_udp_sendto_smoke.py missing")
if ("os-udp-multicast-test" not in ai_doc or
        "tests/os_udp_multicast_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing os-udp-multicast-test entry")
if ("os-udp-multicast-test" not in makefile or
        "tests/os_udp_multicast_smoke.py" not in makefile):
    errors.append("Makefile missing os-udp-multicast-test target")
if "os-udp-multicast-test" not in ci_text:
    errors.append("CI workflow missing os-udp-multicast-test step")
if not (ROOT / "tests" / "os_udp_multicast_smoke.py").is_file():
    errors.append("tests/os_udp_multicast_smoke.py missing")
cffi_doc = (ROOT / "docs" / "C_FFI.md").read_text()
for needle in ("make ffi-test", "tests/ffi_smoke.py",
               "make ffi-aggregate-test", "tests/ffi_aggregate_smoke.py",
               "make ffi-union-varargs-test",
               "tests/ffi_union_varargs_smoke.py",
               "FFI_UNION_VARARGS_OK",
               "make ffi-multi-callback-test",
               "tests/ffi-multi-callback_smoke.py",
               "make variadic-callbacks-test",
               "tests/variadic_callbacks_smoke.py",
               "VARIADIC_CALLBACKS_OK"):
    if needle not in cffi_doc:
        errors.append(f"docs/C_FFI.md missing {needle}")
for needle in ("make native-module-test", "tests/native_module_runtime_smoke.py"):
    if needle not in ai_doc:
        errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
if "make native-module-test" not in ci_text:
    errors.append("CI workflow missing make native-module-test step")
for needle in ("make native-module-import-test",
               "tests/native_module_import_smoke.py",
               "NATIVE_MODULE_IMPORT_OK"):
    if needle not in ai_doc:
        errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
if "make native-module-import-test" not in ci_text:
    errors.append("CI workflow missing make native-module-import-test step")
dual_doc = (ROOT / "docs" / "DUAL_ABI.md").read_text()
for needle in ("make native-module-test", "tests/native_module_runtime_smoke.py",
               "make native-module-import-test",
               "tests/native_module_import_smoke.py",
               "NATIVE_MODULE_IMPORT_OK", "### 2.7",
               "libanlangrt.so.1", "lib.open"):
    if needle not in dual_doc:
        errors.append(f"docs/DUAL_ABI.md missing {needle!r}")
if "native-module-test" not in cffi_doc:
    errors.append("docs/C_FFI.md missing native-module-test reference")
if "native-module-import-test" not in makefile or \
        "tests/native_module_import_smoke.py" not in makefile:
    errors.append("Makefile missing native-module-import-test target")
for needle in ("make native-module-abi-dep-test",
               "tests/native_module_abi_dep_smoke.py",
               "NATIVE_MODULE_ABI_DEP_OK"):
    if needle not in ai_doc:
        errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
if "make native-module-abi-dep-test" not in ci_text:
    errors.append("CI workflow missing make native-module-abi-dep-test step")
for needle in ("make native-module-abi-dep-test",
               "tests/native_module_abi_dep_smoke.py",
               "NATIVE_MODULE_ABI_DEP_OK"):
    if needle not in dual_doc:
        errors.append(f"docs/DUAL_ABI.md missing {needle!r}")
if "native-module-abi-dep-test" not in makefile or \
        "tests/native_module_abi_dep_smoke.py" not in makefile:
    errors.append("Makefile missing native-module-abi-dep-test target")
for rel in ("runtime/anl_module_runtime.c", "runtime/anl_module_runtime.h",
            "runtime/libanlangrt.map", "tests/native_module_runtime_smoke.py",
            "tests/native_module_import_smoke.py",
            "tests/native_module_abi_dep_smoke.py"):
    if not (ROOT / rel).is_file():
        errors.append(f"required native module runtime file missing: {rel}")
repro_doc_path = ROOT / "docs" / "REPRODUCIBLE_BUILDS.md"
if not repro_doc_path.is_file() or repro_doc_path.stat().st_size == 0:
    errors.append("docs/REPRODUCIBLE_BUILDS.md missing or empty")
else:
    repro_doc = repro_doc_path.read_text()
    for needle in ("anlang.build-manifest/1", "manifest_sha256",
                   "--repro-manifest", "verify-repro-manifest",
                   "make repro-manifest-test", "tests/repro_manifest_smoke.py",
                   "debug_info"):
        if needle not in repro_doc:
            errors.append(f"docs/REPRODUCIBLE_BUILDS.md missing {needle!r}")
compiler_doc = (ROOT / "docs" / "COMPILER.md").read_text()
for needle in ("--repro-manifest", "verify-repro-manifest",
               "REPRODUCIBLE_BUILDS.md"):
    if needle not in compiler_doc:
        errors.append(f"docs/COMPILER.md missing {needle!r}")
if ("repro-manifest-test" not in ai_doc or
        "tests/repro_manifest_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing repro manifest test entry")
if ("repro-manifest-test" not in makefile or
        "tests/repro_manifest_smoke.py" not in makefile):
    errors.append("Makefile missing repro-manifest-test target")
if not (ROOT / "tests" / "repro_manifest_smoke.py").is_file():
    errors.append("tests/repro_manifest_smoke.py missing")
if "make repro-manifest-test" not in ci_text:
    errors.append("CI workflow missing make repro-manifest-test step")
if ("release-readiness-test" not in ai_doc or
        "tests/release-readiness_smoke.py" not in ai_doc or
        "docs/RELEASE_READINESS.md" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing release-readiness-test entry")
if ("release-readiness-test" not in makefile or
        "tests/release-readiness_smoke.py" not in makefile):
    errors.append("Makefile missing release-readiness-test target")
if "make release-readiness-test" not in ci_text:
    errors.append("CI workflow missing make release-readiness-test step")
for rel in ("docs/RELEASE_READINESS.md", "tests/release-readiness_smoke.py",
            "scripts/release_readiness.py", "scripts/package_deb.py"):
    if not (ROOT / rel).is_file():
        errors.append(f"release readiness file missing: {rel}")
if "make deb" not in ai_doc or "package_deb.py" not in makefile:
    errors.append("deb packaging not wired into AI_TOOLING/Makefile")
if "BACKLOG_AUDIT.md" not in (ROOT / "docs" / "RELEASE_READINESS.md").read_text():
    errors.append("docs/RELEASE_READINESS.md missing BACKLOG_AUDIT.md reference")
if not (ROOT / "anlang" / "VERSION").is_file():
    errors.append("anlang/VERSION missing")
if "repro-manifest-test" not in completion_doc:
    errors.append("docs/LANGUAGE_COMPLETION.md missing repro-manifest-test reference")
if "REPRODUCIBLE_BUILDS.md" not in completion_doc:
    errors.append("docs/LANGUAGE_COMPLETION.md missing REPRODUCIBLE_BUILDS.md reference")
if ("collections-bench-test" not in ai_doc or
        "tests/collections_bench_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing collections benchmark test entry")
if "collections-bench-test" not in makefile or "tests/collections_bench_smoke.py" not in makefile:
    errors.append("Makefile missing collections-bench-test target")
if "make collections-bench-test" not in ci_text:
    errors.append("CI workflow missing make collections-bench-test step")
if not (ROOT / "tests" / "collections_bench_smoke.py").is_file():
    errors.append("tests/collections_bench_smoke.py missing")
if not (ROOT / "tests" / "bench" / "collections_bench.py").is_file():
    errors.append("tests/bench/collections_bench.py missing")
bench_doc_check = (ROOT / "docs" / "BENCHMARKS.md").read_text()
for needle in ("collections-bench", "tests/bench/collections_bench.py",
               "tests/collections_bench_smoke.py",
               "tests/bench/collections_baseline.json"):
    if needle not in bench_doc_check:
        errors.append(f"docs/BENCHMARKS.md missing {needle!r}")
if not (ROOT / "tests" / "bench" / "collections_baseline.json").is_file():
    errors.append("tests/bench/collections_baseline.json missing")
if "win-packaging-test" not in ai_doc or "tests/win_packaging_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing win-packaging-test entry")
if "win-packaging-test" not in makefile or "tests/win_packaging_smoke.py" not in makefile:
    errors.append("Makefile missing win-packaging-test target")
if "make win-packaging-test" not in ci_text:
    errors.append("CI workflow missing make win-packaging-test step")
for rel in ("scripts/win_package.py", "scripts/win_package.sh",
            "tests/win_packaging_smoke.py", "packaging/windows/install.cmd",
            "packaging/windows/uninstall.cmd", "packaging/windows/smoke.cmd"):
    if not (ROOT / rel).is_file():
        errors.append(f"required Windows packaging file missing: {rel}")
if "win-packaging-test" not in completion_doc:
    errors.append("docs/LANGUAGE_COMPLETION.md missing win-packaging-test reference")
if ("agent-native-test" not in ai_doc or
        "tests/agent_native_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing agent-native test entry")
if ("agent-native-test" not in makefile or
        "tests/agent_native_smoke.py" not in makefile):
    errors.append("Makefile missing agent-native-test target")
if not (ROOT / "tests" / "agent_native_smoke.py").is_file():
    errors.append("tests/agent_native_smoke.py missing")
if "make agent-native-test" not in ci_text:
    errors.append("CI workflow missing make agent-native-test step")
if ("agent-journal-test" not in ai_doc or
        "tests/agent_journal_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing agent-journal test entry")
if ("agent-journal-test" not in makefile or
        "tests/agent_journal_smoke.py" not in makefile):
    errors.append("Makefile missing agent-journal-test target")
if not (ROOT / "tests" / "agent_journal_smoke.py").is_file():
    errors.append("tests/agent_journal_smoke.py missing")
if "make agent-journal-test" not in ci_text:
    errors.append("CI workflow missing make agent-journal-test step")
agent_doc_path = ROOT / "docs" / "AGENT_NATIVE.md"
if not agent_doc_path.is_file() or agent_doc_path.stat().st_size == 0:
    errors.append("docs/AGENT_NATIVE.md missing or empty")
else:
    agent_doc = agent_doc_path.read_text()
    for needle in ("std.agent", "make agent-native-test",
                   "tests/agent_native_smoke.py", "anlang.tool/1",
                   "anlang.policy/1", "audit_verify", "audit_replay",
                   "std.agent_journal", "make agent-journal-test",
                   "tests/agent_journal_smoke.py", "anlang.journal/1",
                   "std.agent_collab", "make agent-collab-test",
                   "tests/agent_collab_smoke.py", "anlang.collab/1",
                   "未验证"):
        if needle not in agent_doc:
            errors.append(f"docs/AGENT_NATIVE.md missing {needle!r}")
if ("agent-collab-test" not in ai_doc or
        "tests/agent_collab_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing agent-collab test entry")
if ("agent-collab-test" not in makefile or
        "tests/agent_collab_smoke.py" not in makefile):
    errors.append("Makefile missing agent-collab-test target")
if not (ROOT / "tests" / "agent_collab_smoke.py").is_file():
    errors.append("tests/agent_collab_smoke.py missing")
if "make agent-collab-test" not in ci_text:
    errors.append("CI workflow missing make agent-collab-test step")
if "coro-typed-test" not in ai_doc or "tests/coro_typed_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing coro-typed-test entry")
if "coro-typed-test" not in makefile or "tests/coro_typed_smoke.py" not in makefile:
    errors.append("Makefile missing coro-typed-test target")
if "make coro-typed-test" not in ci_text:
    errors.append("CI workflow missing make coro-typed-test step")
if not (ROOT / "tests" / "coro_typed_smoke.py").is_file():
    errors.append("tests/coro_typed_smoke.py missing")
if not (ROOT / "docs" / "COROUTINES.md").is_file() or (ROOT / "docs" / "COROUTINES.md").stat().st_size == 0:
    errors.append("docs/COROUTINES.md missing or empty")
if "COROUTINES.md" not in (ROOT / "docs" / "COMPILER.md").read_text():
    errors.append("docs/COMPILER.md missing COROUTINES.md link")
if "coro-typed-test" not in completion_doc:
    errors.append("docs/LANGUAGE_COMPLETION.md missing coro-typed-test reference")
if "coro-float-test" not in ai_doc or "tests/coro_float_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing coro-float-test entry")
if "coro-float-test" not in makefile or "tests/coro_float_smoke.py" not in makefile:
    errors.append("Makefile missing coro-float-test target")
if "make coro-float-test" not in ci_text:
    errors.append("CI workflow missing make coro-float-test step")
if not (ROOT / "tests" / "coro_float_smoke.py").is_file():
    errors.append("tests/coro_float_smoke.py missing")
if "coro-float-test" not in completion_doc:
    errors.append("docs/LANGUAGE_COMPLETION.md missing coro-float-test reference")
if ("coro-string-test" not in ai_doc or
        "tests/coro_string_slots_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing coro-string-test entry")
if ("coro-string-test" not in makefile or
        "tests/coro_string_slots_smoke.py" not in makefile):
    errors.append("Makefile missing coro-string-test target")
if "make coro-string-test" not in ci_text:
    errors.append("CI workflow missing make coro-string-test step")
if not (ROOT / "tests" / "coro_string_slots_smoke.py").is_file():
    errors.append("tests/coro_string_slots_smoke.py missing")
if "coro-string-test" not in completion_doc:
    errors.append("docs/LANGUAGE_COMPLETION.md missing coro-string-test reference")
if "coro-string-test" not in stdlib_doc:
    errors.append("docs/STDLIB.md missing coro-string-test reference")
if "coro-match-test" not in ai_doc or "tests/coro_match_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing coro-match-test entry")
if "coro-match-test" not in makefile or "tests/coro_match_smoke.py" not in makefile:
    errors.append("Makefile missing coro-match-test target")
if "make coro-match-test" not in ci_text:
    errors.append("CI workflow missing make coro-match-test step")
if not (ROOT / "tests" / "coro_match_smoke.py").is_file():
    errors.append("tests/coro_match_smoke.py missing")
if "coro-match-test" not in completion_doc:
    errors.append("docs/LANGUAGE_COMPLETION.md missing coro-match-test reference")
if ("coro-try-result-test" not in ai_doc or
        "tests/coro_try_result_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing coro-try-result-test entry")
if ("coro-try-result-test" not in makefile or
        "tests/coro_try_result_smoke.py" not in makefile):
    errors.append("Makefile missing coro-try-result-test target")
if "make coro-try-result-test" not in ci_text:
    errors.append("CI workflow missing make coro-try-result-test step")
if not (ROOT / "tests" / "coro_try_result_smoke.py").is_file():
    errors.append("tests/coro_try_result_smoke.py missing")
if "coro-try-result-test" not in completion_doc:
    errors.append("docs/LANGUAGE_COMPLETION.md missing coro-try-result-test reference")
if ("syntax-sugar-contract-test" not in ai_doc or
        "tests/syntax_sugar_contract_smoke.py" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing syntax-sugar-contract-test entry")
if ("syntax-sugar-contract-test" not in makefile or
        "tests/syntax_sugar_contract_smoke.py" not in makefile):
    errors.append("Makefile missing syntax-sugar-contract-test target")
if "make syntax-sugar-contract-test" not in ci_text:
    errors.append("CI workflow missing make syntax-sugar-contract-test step")
if not (ROOT / "tests" / "syntax_sugar_contract_smoke.py").is_file():
    errors.append("tests/syntax_sugar_contract_smoke.py missing")
if "syntax-sugar-contract-test" not in completion_doc:
    errors.append("docs/LANGUAGE_COMPLETION.md missing syntax-sugar-contract-test reference")
for needle in ("syntax-sugar-contract-test", "COROUTINES.md"):
    if needle not in completion_doc:
        errors.append(f"docs/LANGUAGE_COMPLETION.md missing {needle!r}")
if (ROOT / "docs" / "STDLIB.md").read_bytes() != submodule_stdlib_doc.read_bytes():
    errors.append("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
for needle in ("coro-try-result-test", "(try"):
    if needle not in stdlib_doc:
        errors.append(f"docs/STDLIB.md missing {needle!r}")
for needle in ("coro-try-result-test", "(try"):
    if needle not in (ROOT / "docs" / "COROUTINES.md").read_text():
        errors.append(f"docs/COROUTINES.md missing {needle!r}")
for needle in ("coro-try-result-test", "(try"):
    if needle not in (ROOT / "docs" / "CONCURRENCY.md").read_text():
        errors.append(f"docs/CONCURRENCY.md missing {needle!r}")
# bilingual README links
if "README.zh-CN.md" not in readme:
    errors.append("README.md missing Chinese language link")
if "README.md" not in readme_cn:
    errors.append("README.zh-CN.md missing English language link")
refresh_script = ROOT / "tests" / "stdlib_evidence_refresh_3_smoke.py"
if not refresh_script.is_file():
    errors.append("tests/stdlib_evidence_refresh_3_smoke.py missing")
if "stdlib_evidence_refresh_3_smoke.py" not in makefile:
    errors.append("Makefile stdlib-evidence-test missing refresh smoke script")
if "stdlib_evidence_refresh_3_smoke.py" not in ci_text:
    errors.append("CI workflow missing stdlib_evidence_refresh_3_smoke.py step")
for needle in ("tests/stdlib_evidence_refresh_3_smoke.py",
               "STDLIB EVIDENCE REFRESH 3 OK",
               "docs/evidence/STDLIB_EVIDENCE.md"):
    if needle not in ai_doc:
        errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
for needle in ("阶段 7C", "阶段 7D", "进行中（未验证）",
               "8B–8E", "Windows 10 VM", "kqueue / macOS / BSD"):
    if needle not in completion_doc:
        errors.append(f"docs/LANGUAGE_COMPLETION.md missing refresh status {needle!r}")
backlog_text = (ROOT / "BACKLOG_AUDIT.md").read_text()
for needle in ("仍缺证据项（2026-12-22 证据刷新",
               "GAT 阶段 7C", "GAT 阶段 7D",
               "trait objects 阶段 8B–8E",
               "Windows VM", "kqueue / macOS / BSD"):
    if needle not in backlog_text:
        errors.append(f"BACKLOG_AUDIT.md missing refresh status {needle!r}")
if "stdlib-evidence-refresh-3" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing stdlib-evidence-refresh-3 entry")
refresh4_script = ROOT / "tests" / "stdlib_evidence_refresh_4_smoke.py"
if not refresh4_script.is_file():
    errors.append("tests/stdlib_evidence_refresh_4_smoke.py missing")
if "stdlib_evidence_refresh_4_smoke.py" not in makefile:
    errors.append("Makefile stdlib-evidence-test missing refresh 4 smoke script")
if "stdlib_evidence_refresh_4_smoke.py" not in ci_text:
    errors.append("CI workflow missing stdlib_evidence_refresh_4_smoke.py step")
for needle in ("tests/stdlib_evidence_refresh_4_smoke.py",
               "STDLIB EVIDENCE REFRESH 4 OK",
               "docs/evidence/STDLIB_EVIDENCE.md"):
    if needle not in ai_doc:
        errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
for needle in ("阶段 7C", "阶段 7D", "阶段 8B", "阶段 8C",
               "阶段 8D", "阶段 8E", "进行中（未验证）",
               "traits-gat-generic-test", "traits-gat-contract-test",
               "traits-object-safety-test", "traits-object-dyn-test"):
    if needle not in completion_doc:
        errors.append(f"docs/LANGUAGE_COMPLETION.md missing refresh 4 status {needle!r}")
for needle in ("GAT 阶段 7C（已完成/已验证）",
               "GAT 阶段 7D（已完成/已验证）",
               "trait objects 阶段 8B–8E（8B/8C/8D 已验证，8E 进行中/未验证）",
               "Windows VM", "kqueue / macOS / BSD"):
    if needle not in backlog_text:
        errors.append(f"BACKLOG_AUDIT.md missing refresh 4 status {needle!r}")
if "stdlib-evidence-refresh-4" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing stdlib-evidence-refresh-4 entry")
if "strmap-test" not in ai_doc or "tests/strmap_arena_smoke.py" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing strmap arena test entry")
if "strmap-arena-test" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing strmap-arena-test entry")
if "strmap-test" not in makefile or "tests/strmap_arena_smoke.py" not in makefile:
    errors.append("Makefile missing strmap-test arena smoke script")
if "strmap-arena-test" not in makefile:
    errors.append("Makefile missing strmap-arena-test target")
if "make strmap-test" not in ci_text:
    errors.append("CI workflow missing make strmap-test step")
if not (ROOT / "tests" / "strmap_arena_smoke.py").is_file():
    errors.append("tests/strmap_arena_smoke.py missing")
stdlib_mem_doc = (ROOT / "docs" / "STDLIB_MEM.md").read_text()
for needle in ("10(d2)", "STRMAP_ARENA_OK", "tests/strmap_arena_smoke.py"):
    if needle not in stdlib_mem_doc:
        errors.append(f"docs/STDLIB_MEM.md missing 10(d2) evidence {needle!r}")
if "STRMAP_ARENA_OK" not in (ROOT / "tests" / "strmap_arena_smoke.py").read_text():
    errors.append("tests/strmap_arena_smoke.py missing STRMAP_ARENA_OK marker")
if "strmap" not in (ROOT / "docs" / "STDLIB.md").read_text() or "10(d2)" not in (ROOT / "docs" / "STDLIB.md").read_text():
    errors.append("docs/STDLIB.md missing std.strmap 10(d2) arena notes")
closures_doc_path = ROOT / "docs" / "CLOSURES.md"
if not closures_doc_path.is_file() or closures_doc_path.stat().st_size == 0:
    errors.append("docs/CLOSURES.md missing or empty")
else:
    closures_doc = closures_doc_path.read_text()
    for needle in ("## 1. 背景与当前状态", "## 11. 分阶段实现路线图与每阶段门禁",
                   "## 12. 非目标、风险与同步清单",
                   "(closure", "(captures", "(move NAME)", "(borrow NAME)",
                   "(borrow-mut NAME)", "E_TYPE_INVALID", "E_UNKNOWN_NAME",
                   "E_EFFECT_MISMATCH", "E_UNSAFE_CONTEXT", "E_INIT_READ",
                   "E_UNCONSUMED_VALUE", "E_LOAN_CONFLICT", "E_REGION_ESCAPE",
                   "E_UNSUPPORTED", "closures_codegen", ".anh",
                   "make closures-spec-test", "tests/closures_spec_smoke.py",
                   "CLOSURES_SPEC_OK", "ANL_FORMAT.md",
                   "LANGUAGE_COMPLETION.md", "不修改 `src/`"):
        if needle not in closures_doc:
            errors.append(f"docs/CLOSURES.md missing {needle!r}")
if ("closures-spec-test" not in ai_doc or
        "tests/closures_spec_smoke.py" not in ai_doc or
        "docs/CLOSURES.md" not in ai_doc or "CLOSURES_SPEC_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure spec test/doc entry")
if "closures-spec-test" not in makefile or "tests/closures_spec_smoke.py" not in makefile:
    errors.append("Makefile missing closures-spec-test target")
if "make closures-spec-test" not in ci_text:
    errors.append("CI workflow missing make closures-spec-test step")
if not (ROOT / "tests" / "closures_spec_smoke.py").is_file():
    errors.append("tests/closures_spec_smoke.py missing")
anl_format_closures = (ROOT / "docs" / "ANL_FORMAT.md").read_text()
for needle in ("[CLOSURES.md](CLOSURES.md)", "closures-spec-test",
               "closures_spec_smoke.py", "没有闭包"):
    if needle not in anl_format_closures:
        errors.append(f"docs/ANL_FORMAT.md missing closure spec ref {needle!r}")
for needle in ("docs/CLOSURES.md", "[CLOSURES.md](CLOSURES.md)",
               "closures-spec-test", "tests/closures_spec_smoke.py",
               "没有闭包语法"):
    if needle not in completion_doc:
        errors.append(f"docs/LANGUAGE_COMPLETION.md missing closure spec ref {needle!r}")
for needle in ("CLOSURES.md", "closures-spec-test"):
    if needle not in stdlib_doc:
        errors.append(f"docs/STDLIB.md missing closure spec ref {needle!r}")
if "closures-spec-test" not in (ROOT / "CHANGELOG.md").read_text() or "docs/CLOSURES.md" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closure spec entry")
if ("closures-copy-test" not in ai_doc or
        "tests/closures_copy_smoke.py" not in ai_doc or
        "CLOSURES_COPY_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure copy test entry")
if "closures-copy-test" not in makefile or "tests/closures_copy_smoke.py" not in makefile:
    errors.append("Makefile missing closures-copy-test target")
if "make closures-copy-test" not in ci_text:
    errors.append("CI workflow missing make closures-copy-test step")
if not (ROOT / "tests" / "closures_copy_smoke.py").is_file():
    errors.append("tests/closures_copy_smoke.py missing")
for needle in ("make closures-copy-test", "tests/closures_copy_smoke.py", "CLOSURES_COPY_OK"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S1 closure note {needle!r}")
if "closures-copy-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-copy-test entry")
if ("closures-move-test" not in ai_doc or
        "tests/closures_move_smoke.py" not in ai_doc or
        "CLOSURES_MOVE_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure move test entry")
if "closures-move-test" not in makefile or "tests/closures_move_smoke.py" not in makefile:
    errors.append("Makefile missing closures-move-test target")
if "make closures-move-test" not in ci_text:
    errors.append("CI workflow missing make closures-move-test step")
if not (ROOT / "tests" / "closures_move_smoke.py").is_file():
    errors.append("tests/closures_move_smoke.py missing")
for needle in ("make closures-move-test", "tests/closures_move_smoke.py", "CLOSURES_MOVE_OK"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S2 closure note {needle!r}")
if "closures-move-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-move-test entry")
if ("closures-borrow-test" not in ai_doc or
        "tests/closures_borrow_smoke.py" not in ai_doc or
        "CLOSURES_BORROW_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure borrow test entry")
if "closures-borrow-test" not in makefile or "tests/closures_borrow_smoke.py" not in makefile:
    errors.append("Makefile missing closures-borrow-test target")
if "make closures-borrow-test" not in ci_text:
    errors.append("CI workflow missing make closures-borrow-test step")
if not (ROOT / "tests" / "closures_borrow_smoke.py").is_file():
    errors.append("tests/closures_borrow_smoke.py missing")
for needle in ("make closures-borrow-test", "tests/closures_borrow_smoke.py", "CLOSURES_BORROW_OK"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S3a closure note {needle!r}")
if "closures-borrow-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-borrow-test entry")
if ("closures-borrow-mut-test" not in ai_doc or
        "tests/closures_borrow_mut_smoke.py" not in ai_doc or
        "CLOSURES_BORROW_MUT_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure borrow-mut test entry")
if "closures-borrow-mut-test" not in makefile or "tests/closures_borrow_mut_smoke.py" not in makefile:
    errors.append("Makefile missing closures-borrow-mut-test target")
if "make closures-borrow-mut-test" not in ci_text:
    errors.append("CI workflow missing make closures-borrow-mut-test step")
if not (ROOT / "tests" / "closures_borrow_mut_smoke.py").is_file():
    errors.append("tests/closures_borrow_mut_smoke.py missing")
for needle in ("make closures-borrow-mut-test", "tests/closures_borrow_mut_smoke.py", "CLOSURES_BORROW_MUT_OK"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S3b closure note {needle!r}")
if "closures-borrow-mut-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-borrow-mut-test entry")
if ("closures-borrow-mut-call-test" not in ai_doc or
        "tests/closures_borrow_mut_call_smoke.py" not in ai_doc or
        "CLOSURES_BORROW_MUT_CALL_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure borrow-mut-call test entry")
if "closures-borrow-mut-call-test" not in makefile or "tests/closures_borrow_mut_call_smoke.py" not in makefile:
    errors.append("Makefile missing closures-borrow-mut-call-test target")
if "make closures-borrow-mut-call-test" not in ci_text:
    errors.append("CI workflow missing make closures-borrow-mut-call-test step")
if not (ROOT / "tests" / "closures_borrow_mut_call_smoke.py").is_file():
    errors.append("tests/closures_borrow_mut_call_smoke.py missing")
for needle in ("make closures-borrow-mut-call-test", "tests/closures_borrow_mut_call_smoke.py", "CLOSURES_BORROW_MUT_CALL_OK"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S3b-b closure note {needle!r}")
if "closures-borrow-mut-call-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-borrow-mut-call-test entry")
if ("closures-borrow-mut-reborrow-test" not in ai_doc or
        "tests/closures_borrow_mut_reborrow_smoke.py" not in ai_doc or
        "CLOSURES_BORROW_MUT_REBORROW_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure borrow-mut reborrow test entry")
if ("closures-borrow-mut-reborrow-test" not in makefile or
        "tests/closures_borrow_mut_reborrow_smoke.py" not in makefile):
    errors.append("Makefile missing closures-borrow-mut-reborrow-test target")
if "make closures-borrow-mut-reborrow-test" not in ci_text:
    errors.append("CI workflow missing make closures-borrow-mut-reborrow-test step")
if not (ROOT / "tests" / "closures_borrow_mut_reborrow_smoke.py").is_file():
    errors.append("tests/closures_borrow_mut_reborrow_smoke.py missing")
for needle in ("make closures-borrow-mut-reborrow-test",
               "tests/closures_borrow_mut_reborrow_smoke.py",
               "CLOSURES_BORROW_MUT_REBORROW_OK"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S3b-c closure note {needle!r}")
if "closures-borrow-mut-reborrow-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-borrow-mut-reborrow-test entry")
if ("closures-borrow-mut-reborrow-test" not in completion_doc or
        "tests/closures_borrow_mut_reborrow_smoke.py" not in completion_doc):
    errors.append("docs/LANGUAGE_COMPLETION.md missing closure borrow-mut reborrow gate reference")
if "closures-borrow-mut-reborrow-test" not in skill_dev:
    errors.append(".claude/skills/anlang-dev/SKILL.md missing closures-borrow-mut-reborrow-test entry")
if ("closures-borrow-mut-nested-test" not in ai_doc or
        "tests/closures_borrow_mut_nested_smoke.py" not in ai_doc or
        "CLOSURES_BORROW_MUT_NESTED_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure borrow-mut nested test entry")
if ("closures-borrow-mut-nested-test" not in makefile or
        "tests/closures_borrow_mut_nested_smoke.py" not in makefile):
    errors.append("Makefile missing closures-borrow-mut-nested-test target")
if "make closures-borrow-mut-nested-test" not in ci_text:
    errors.append("CI workflow missing make closures-borrow-mut-nested-test step")
if not (ROOT / "tests" / "closures_borrow_mut_nested_smoke.py").is_file():
    errors.append("tests/closures_borrow_mut_nested_smoke.py missing")
for needle in ("make closures-borrow-mut-nested-test",
               "tests/closures_borrow_mut_nested_smoke.py",
               "CLOSURES_BORROW_MUT_NESTED_OK"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S3b-d closure note {needle!r}")
if "closures-borrow-mut-nested-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-borrow-mut-nested-test entry")
if ("closures-borrow-mut-nested-test" not in completion_doc or
        "tests/closures_borrow_mut_nested_smoke.py" not in completion_doc):
    errors.append("docs/LANGUAGE_COMPLETION.md missing closure borrow-mut nested gate reference")
if "closures-borrow-mut-nested-test" not in skill_dev:
    errors.append(".claude/skills/anlang-dev/SKILL.md missing closures-borrow-mut-nested-test entry")
if ("closures-borrow-mut-aggregate-test" not in ai_doc or
        "tests/closures_borrow_mut_aggregate_smoke.py" not in ai_doc or
        "CLOSURES_BORROW_MUT_AGGREGATE_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure borrow-mut aggregate test entry")
if ("closures-borrow-mut-aggregate-test" not in makefile or
        "tests/closures_borrow_mut_aggregate_smoke.py" not in makefile):
    errors.append("Makefile missing closures-borrow-mut-aggregate-test target")
if "make closures-borrow-mut-aggregate-test" not in ci_text:
    errors.append("CI workflow missing make closures-borrow-mut-aggregate-test step")
if not (ROOT / "tests" / "closures_borrow_mut_aggregate_smoke.py").is_file():
    errors.append("tests/closures_borrow_mut_aggregate_smoke.py missing")
for needle in ("make closures-borrow-mut-aggregate-test",
               "tests/closures_borrow_mut_aggregate_smoke.py",
               "CLOSURES_BORROW_MUT_AGGREGATE_OK"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S3b-e closure note {needle!r}")
if "closures-borrow-mut-aggregate-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-borrow-mut-aggregate-test entry")
if ("closures-borrow-mut-aggregate-test" not in completion_doc or
        "tests/closures_borrow_mut_aggregate_smoke.py" not in completion_doc):
    errors.append("docs/LANGUAGE_COMPLETION.md missing closure borrow-mut aggregate gate reference")
if "closures-borrow-mut-aggregate-test" not in skill_dev:
    errors.append(".claude/skills/anlang-dev/SKILL.md missing closures-borrow-mut-aggregate-test entry")
if ("closures-borrow-mut-inner-test" not in ai_doc or
        "tests/closures_borrow_mut_inner_smoke.py" not in ai_doc or
        "CLOSURES_BORROW_MUT_INNER_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure borrow-mut inner test entry")
if ("closures-borrow-mut-inner-test" not in makefile or
        "tests/closures_borrow_mut_inner_smoke.py" not in makefile):
    errors.append("Makefile missing closures-borrow-mut-inner-test target")
if "make closures-borrow-mut-inner-test" not in ci_text:
    errors.append("CI workflow missing make closures-borrow-mut-inner-test step")
if not (ROOT / "tests" / "closures_borrow_mut_inner_smoke.py").is_file():
    errors.append("tests/closures_borrow_mut_inner_smoke.py missing")
for needle in ("make closures-borrow-mut-inner-test",
               "tests/closures_borrow_mut_inner_smoke.py",
               "CLOSURES_BORROW_MUT_INNER_OK", "S3b-f"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S3b-f closure note {needle!r}")
if "closures-borrow-mut-inner-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-borrow-mut-inner-test entry")
if ("closures-borrow-mut-inner-test" not in completion_doc or
        "tests/closures_borrow_mut_inner_smoke.py" not in completion_doc):
    errors.append("docs/LANGUAGE_COMPLETION.md missing closure borrow-mut inner gate reference")
if "closures-borrow-mut-inner-test" not in skill_dev:
    errors.append(".claude/skills/anlang-dev/SKILL.md missing closures-borrow-mut-inner-test entry")
if ("closures-borrow-mut-outer-agg-test" not in ai_doc or
        "tests/closures_borrow_mut_outer_agg_smoke.py" not in ai_doc or
        "CLOSURES_BORROW_MUT_OUTER_AGG_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure borrow-mut outer agg test entry")
if ("closures-borrow-mut-outer-agg-test" not in makefile or
        "tests/closures_borrow_mut_outer_agg_smoke.py" not in makefile):
    errors.append("Makefile missing closures-borrow-mut-outer-agg-test target")
if "make closures-borrow-mut-outer-agg-test" not in ci_text:
    errors.append("CI workflow missing make closures-borrow-mut-outer-agg-test step")
if not (ROOT / "tests" / "closures_borrow_mut_outer_agg_smoke.py").is_file():
    errors.append("tests/closures_borrow_mut_outer_agg_smoke.py missing")
for needle in ("make closures-borrow-mut-outer-agg-test",
               "tests/closures_borrow_mut_outer_agg_smoke.py",
               "CLOSURES_BORROW_MUT_OUTER_AGG_OK", "S3b-g"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S3b-g closure note {needle!r}")
if "closures-borrow-mut-outer-agg-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-borrow-mut-outer-agg-test entry")
if ("closures-borrow-mut-outer-agg-test" not in completion_doc or
        "tests/closures_borrow_mut_outer_agg_smoke.py" not in completion_doc):
    errors.append("docs/LANGUAGE_COMPLETION.md missing closure borrow-mut outer agg gate reference")
if "closures-borrow-mut-outer-agg-test" not in skill_dev:
    errors.append(".claude/skills/anlang-dev/SKILL.md missing closures-borrow-mut-outer-agg-test entry")
if ("closures-borrow-mut-handle-test" not in ai_doc or
        "tests/closures_borrow_mut_handle_smoke.py" not in ai_doc or
        "CLOSURES_BORROW_MUT_HANDLE_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure borrow-mut handle test entry")
if ("closures-borrow-mut-handle-test" not in makefile or
        "tests/closures_borrow_mut_handle_smoke.py" not in makefile):
    errors.append("Makefile missing closures-borrow-mut-handle-test target")
if "make closures-borrow-mut-handle-test" not in ci_text:
    errors.append("CI workflow missing make closures-borrow-mut-handle-test step")
if not (ROOT / "tests" / "closures_borrow_mut_handle_smoke.py").is_file():
    errors.append("tests/closures_borrow_mut_handle_smoke.py missing")
for needle in ("make closures-borrow-mut-handle-test",
               "tests/closures_borrow_mut_handle_smoke.py",
               "CLOSURES_BORROW_MUT_HANDLE_OK", "S3b-h"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S3b-h closure note {needle!r}")
if "closures-borrow-mut-handle-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-borrow-mut-handle-test entry")
if ("closures-borrow-mut-handle-test" not in completion_doc or
        "tests/closures_borrow_mut_handle_smoke.py" not in completion_doc):
    errors.append("docs/LANGUAGE_COMPLETION.md missing closure borrow-mut handle gate reference")
if "closures-borrow-mut-handle-test" not in skill_dev:
    errors.append(".claude/skills/anlang-dev/SKILL.md missing closures-borrow-mut-handle-test entry")
if ("closures-borrow-mut-agg-arg-test" not in ai_doc or
        "tests/closures_borrow_mut_agg_arg_smoke.py" not in ai_doc or
        "CLOSURES_BORROW_MUT_AGG_ARG_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure borrow-mut agg arg test entry")
if ("closures-borrow-mut-agg-arg-test" not in makefile or
        "tests/closures_borrow_mut_agg_arg_smoke.py" not in makefile):
    errors.append("Makefile missing closures-borrow-mut-agg-arg-test target")
if "make closures-borrow-mut-agg-arg-test" not in ci_text:
    errors.append("CI workflow missing make closures-borrow-mut-agg-arg-test step")
if not (ROOT / "tests" / "closures_borrow_mut_agg_arg_smoke.py").is_file():
    errors.append("tests/closures_borrow_mut_agg_arg_smoke.py missing")
for needle in ("make closures-borrow-mut-agg-arg-test",
               "tests/closures_borrow_mut_agg_arg_smoke.py",
               "CLOSURES_BORROW_MUT_AGG_ARG_OK", "S3b-i"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S3b-i closure note {needle!r}")
if "closures-borrow-mut-agg-arg-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-borrow-mut-agg-arg-test entry")
if ("closures-borrow-mut-agg-arg-test" not in completion_doc or
        "tests/closures_borrow_mut_agg_arg_smoke.py" not in completion_doc):
    errors.append("docs/LANGUAGE_COMPLETION.md missing closure borrow-mut agg arg gate reference")
if "closures-borrow-mut-agg-arg-test" not in skill_dev:
    errors.append(".claude/skills/anlang-dev/SKILL.md missing closures-borrow-mut-agg-arg-test entry")
if "closures-borrow-mut-agg-arg-test" not in skill:
    errors.append(".claude/skills/anlang/SKILL.md missing closures-borrow-mut-agg-arg-test entry")
if ("closures-borrow-mut-match-test" not in ai_doc or
        "tests/closures_borrow_mut_match_smoke.py" not in ai_doc or
        "CLOSURES_BORROW_MUT_MATCH_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure borrow-mut match test entry")
if ("closures-borrow-mut-match-test" not in makefile or
        "tests/closures_borrow_mut_match_smoke.py" not in makefile):
    errors.append("Makefile missing closures-borrow-mut-match-test target")
if "make closures-borrow-mut-match-test" not in ci_text:
    errors.append("CI workflow missing make closures-borrow-mut-match-test step")
if not (ROOT / "tests" / "closures_borrow_mut_match_smoke.py").is_file():
    errors.append("tests/closures_borrow_mut_match_smoke.py missing")
for needle in ("make closures-borrow-mut-match-test",
               "tests/closures_borrow_mut_match_smoke.py",
               "CLOSURES_BORROW_MUT_MATCH_OK", "S3b-j"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S3b-j closure note {needle!r}")
if "closures-borrow-mut-match-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-borrow-mut-match-test entry")
if ("closures-borrow-mut-match-test" not in completion_doc or
        "tests/closures_borrow_mut_match_smoke.py" not in completion_doc):
    errors.append("docs/LANGUAGE_COMPLETION.md missing closure borrow-mut match gate reference")
if "closures-borrow-mut-match-test" not in skill_dev:
    errors.append(".claude/skills/anlang-dev/SKILL.md missing closures-borrow-mut-match-test entry")
if "closures-borrow-mut-match-test" not in skill:
    errors.append(".claude/skills/anlang/SKILL.md missing closures-borrow-mut-match-test entry")
if ("closures-unsafe-test" not in ai_doc or
        "tests/closures_unsafe_smoke.py" not in ai_doc or
        "CLOSURES_UNSAFE_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure unsafe test entry")
if "closures-unsafe-test" not in makefile or "tests/closures_unsafe_smoke.py" not in makefile:
    errors.append("Makefile missing closures-unsafe-test target")
if "make closures-unsafe-test" not in ci_text:
    errors.append("CI workflow missing make closures-unsafe-test step")
if not (ROOT / "tests" / "closures_unsafe_smoke.py").is_file():
    errors.append("tests/closures_unsafe_smoke.py missing")
for needle in ("make closures-unsafe-test", "tests/closures_unsafe_smoke.py", "CLOSURES_UNSAFE_OK"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S3c closure note {needle!r}")
if "closures-unsafe-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-unsafe-test entry")
if ("closures-interop-test" not in ai_doc or
        "tests/closures_interop_smoke.py" not in ai_doc or
        "CLOSURES_INTEROP_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure interop test entry")
if "closures-interop-test" not in makefile or "tests/closures_interop_smoke.py" not in makefile:
    errors.append("Makefile missing closures-interop-test target")
if "make closures-interop-test" not in ci_text:
    errors.append("CI workflow missing make closures-interop-test step")
if not (ROOT / "tests" / "closures_interop_smoke.py").is_file():
    errors.append("tests/closures_interop_smoke.py missing")
for needle in ("make closures-interop-test", "tests/closures_interop_smoke.py", "CLOSURES_INTEROP_OK"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S4-a closure note {needle!r}")
for needle in ("S4-b", "缓存指纹", "anlinstcache", "1.0 仅预留"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S4-b cache audit note {needle!r}")
if "S4-b" not in ai_doc or "缓存指纹" not in ai_doc:
    errors.append("docs/AI_TOOLING.md missing S4-b cache audit entry")
if "closures-interop-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-interop-test entry")
if ("import-limits-test" not in ai_doc or
        "tests/import_limits_smoke.py" not in ai_doc or
        "IMPORT_LIMITS_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing import-limits-test entry")
if "import-limits-test" not in skill_dev:
    errors.append(".claude/skills/anlang-dev/SKILL.md missing import-limits-test entry")
if ("import-limits-test" not in makefile or
        "tests/import_limits_smoke.py" not in makefile):
    errors.append("Makefile missing import-limits-test target or test script")
if "make import-limits-test" not in ci_text:
    errors.append("CI workflow missing make import-limits-test step")
if not (ROOT / "tests" / "import_limits_smoke.py").is_file():
    errors.append("tests/import_limits_smoke.py missing")
if ("import-limits-test" not in completion_doc or
        "tests/import_limits_smoke.py" not in completion_doc):
    errors.append("docs/LANGUAGE_COMPLETION.md missing import-limits-test reference")
for rel in ("docs/MODULES.md", "docs/WINDOWS.md"):
    if "import-limits-test" not in (ROOT / rel).read_text():
        errors.append(f"{rel} missing import-limits-test reference")
if "S4-b" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing S4-b closure cache audit entry")
if ("closures-fuzz-test" not in ai_doc or
        "tests/closures_fuzz_smoke.py" not in ai_doc or
        "CLOSURES_FUZZ_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure fuzz test entry")
if ("closures-fuzz-test" not in makefile or
        "tests/closures_fuzz_smoke.py" not in makefile):
    errors.append("Makefile missing closures-fuzz-test target")
if "make closures-fuzz-test" not in ci_text:
    errors.append("CI workflow missing make closures-fuzz-test step")
if not (ROOT / "tests" / "closures_fuzz_smoke.py").is_file():
    errors.append("tests/closures_fuzz_smoke.py missing")
for needle in ("make closures-fuzz-test", "tests/closures_fuzz_smoke.py",
               "CLOSURES_FUZZ_OK"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S6 closure fuzz note {needle!r}")
if "closures-fuzz-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-fuzz-test entry")
if ("closures-bench-test" not in ai_doc or
        "tests/closure_bench_smoke.py" not in ai_doc or
        "CLOSURES_BENCH_OK" not in ai_doc):
    errors.append("docs/AI_TOOLING.md missing closure bench test entry")
if ("closures-bench-test" not in makefile or
        "tests/closure_bench_smoke.py" not in makefile):
    errors.append("Makefile missing closures-bench-test target")
if "make closures-bench-test" not in ci_text:
    errors.append("CI workflow missing make closures-bench-test step")
if not (ROOT / "tests" / "closure_bench_smoke.py").is_file():
    errors.append("tests/closure_bench_smoke.py missing")
for needle in ("make closures-bench-test", "tests/closure_bench_smoke.py",
               "CLOSURES_BENCH_OK"):
    if needle not in closures_doc:
        errors.append(f"docs/CLOSURES.md missing S6 closure bench note {needle!r}")
if "closures-bench-test" not in (ROOT / "CHANGELOG.md").read_text():
    errors.append("CHANGELOG.md missing closures-bench-test entry")
for needle in ("make closures-bench-test", "tests/closure_bench_smoke.py",
               "CLOSURES_BENCH_OK"):
    if needle not in (ROOT / "docs" / "BENCHMARKS.md").read_text():
        errors.append(f"docs/BENCHMARKS.md missing {needle!r}")
if "closures-bench-test" not in skill_dev:
    errors.append(".claude/skills/anlang-dev/SKILL.md missing closures-bench-test entry")
security_doc_path = ROOT / "docs" / "SECURITY_TESTING.md"
if not security_doc_path.is_file():
    errors.append("docs/SECURITY_TESTING.md missing")
else:
    security_doc = security_doc_path.read_text()
    for needle in ("make closures-fuzz-test", "tests/closures_fuzz_smoke.py",
                   "CLOSURES_FUZZ_OK", "Malformed `.anh` interface corpus",
                   "0x5EED0F0E"):
        if needle not in security_doc:
            errors.append(f"docs/SECURITY_TESTING.md missing {needle!r}")
    if "0x5EED0F0E" not in closures_doc:
        errors.append("docs/CLOSURES.md missing .anh corpus seed 0x5EED0F0E")
    for needle in ("make closures-bench-test", "tests/closure_bench_smoke.py",
                   "CLOSURES_BENCH_OK"):
        if needle not in security_doc:
            errors.append(f"docs/SECURITY_TESTING.md missing {needle!r}")
if ("closures-fuzz-test" not in completion_doc or
        "tests/closures_fuzz_smoke.py" not in completion_doc):
    errors.append("docs/LANGUAGE_COMPLETION.md missing closure fuzz gate reference")
if ("closures-bench-test" not in completion_doc or
        "tests/closure_bench_smoke.py" not in completion_doc):
    errors.append("docs/LANGUAGE_COMPLETION.md missing closure bench gate reference")
if errors:
    print("sync check failed:")
    for e in errors:
        print(" -", e)
    sys.exit(1)
print(f"sync check ok: {len(mcp.TOOLS)} MCP tools, {len(mcp.RESOURCES)} resources, {len(mods)} stdlib modules")
