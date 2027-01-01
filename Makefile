CC ?= cc
AR ?= ar

ifeq ($(origin CSTD), undefined)
C23_SUPPORTED := $(shell printf 'int main(void) { return 0; }\n' | $(CC) -x c -std=c23 -fsyntax-only - >/dev/null 2>&1 && echo yes || echo no)
ifeq ($(C23_SUPPORTED),yes)
CSTD := c23
else
CSTD := c17
endif
endif
CFLAGS ?= -O2 -g
CPPFLAGS += -Iinclude -D_GNU_SOURCE
WARNINGS := -std=$(CSTD) -Wall -Wextra -Wpedantic -Werror -Wconversion \
            -Wshadow -Wstrict-prototypes -Wmissing-prototypes -Wvla \
            -Wpointer-arith

SANITIZE ?= 0
ifeq ($(SANITIZE),1)
BUILD_DIR := build-san
SAN_FLAGS := -fsanitize=address,undefined -fno-omit-frame-pointer
else
BUILD_DIR := build
SAN_FLAGS :=
endif

ALL_CFLAGS := $(WARNINGS) $(CFLAGS) $(SAN_FLAGS)
LDFLAGS += $(SAN_FLAGS)
ifeq ($(shell uname -s),Linux)
LDLIBS += -ldl -lz -lm -lpthread
endif

LIB_SRC := src/util/status.c src/util/checked.c src/util/arena.c \
           src/util/buf.c src/util/sha256.c src/diag/diag.c \
           src/text/sexpr.c src/text/anl_manifest.c src/text/parser.c src/text/frontend.c src/text/anl_imports.c src/text/anl_module_graph.c src/text/format.c src/text/summary.c \
           src/layout.c src/validate/check.c src/validate/validate.c \
           src/ffi/ffi.c src/ffi/anldep.c src/ffi/bindgen.c \
           src/abi/dual_abi.c src/abi/anla_archive.c src/repro_manifest.c \
           src/eval/eval.c src/backend/llvm.c
APP_SRC := src/main.c
TEST_SRC := tests/runner.c

LIB_OBJ := $(patsubst src/%.c,$(BUILD_DIR)/obj/%.o,$(LIB_SRC))
APP_OBJ := $(patsubst src/%.c,$(BUILD_DIR)/obj/%.o,$(APP_SRC))
TEST_OBJ := $(patsubst tests/%.c,$(BUILD_DIR)/testobj/%.o,$(TEST_SRC))

LIB := $(BUILD_DIR)/libanlangc.a
JSON_LIB := $(BUILD_DIR)/libanlangrt.a
JSON_OBJ :=             $(BUILD_DIR)/jsonobj/anl_regex_runtime.o $(BUILD_DIR)/jsonobj/anl_zlib_runtime.o \
            $(BUILD_DIR)/jsonobj/anl_crypto_runtime.o $(BUILD_DIR)/jsonobj/anl_curve25519.o $(BUILD_DIR)/jsonobj/anl_backends.o \
            $(BUILD_DIR)/jsonobj/mt_md.o $(BUILD_DIR)/jsonobj/mt_sha256.o \
            $(BUILD_DIR)/jsonobj/mt_sha1.o $(BUILD_DIR)/jsonobj/mt_sha512.o \
            $(BUILD_DIR)/jsonobj/mt_md5.o $(BUILD_DIR)/jsonobj/mt_md2.o \
            $(BUILD_DIR)/jsonobj/mt_md4.o $(BUILD_DIR)/jsonobj/mt_ripemd160.o \
            $(BUILD_DIR)/jsonobj/mt_platform_util.o $(BUILD_DIR)/jsonobj/mt_entropy.o \
            $(BUILD_DIR)/jsonobj/mt_entropy_poll.o $(BUILD_DIR)/jsonobj/mt_timing.o $(BUILD_DIR)/jsonobj/mt_pkcs5.o \
            $(BUILD_DIR)/jsonobj/mt_aes.o $(BUILD_DIR)/jsonobj/mt_cipher.o \
            $(BUILD_DIR)/jsonobj/mt_cipher_wrap.o $(BUILD_DIR)/jsonobj/mt_gcm.o \
            $(BUILD_DIR)/jsonobj/mt_constant_time.o $(BUILD_DIR)/jsonobj/mt_chacha20.o \
            $(BUILD_DIR)/jsonobj/mt_poly1305.o $(BUILD_DIR)/jsonobj/mt_chachapoly.o \
            $(BUILD_DIR)/jsonobj/anl_net_runtime.o $(BUILD_DIR)/jsonobj/anl_async_runtime.o \
            $(BUILD_DIR)/jsonobj/anl_coro_runtime.o $(BUILD_DIR)/jsonobj/anl_fs_runtime.o $(BUILD_DIR)/jsonobj/anl_tls_runtime.o \
            $(BUILD_DIR)/jsonobj/anl_time_runtime.o $(BUILD_DIR)/jsonobj/anl_parse_runtime.o \
            $(BUILD_DIR)/jsonobj/anl_process_runtime.o \
            $(BUILD_DIR)/jsonobj/anl_os_runtime.o \
            $(BUILD_DIR)/jsonobj/anl_sync_runtime.o \
            $(BUILD_DIR)/jsonobj/anl_thread_runtime.o \
            $(BUILD_DIR)/jsonobj/anl_module_runtime.o
RT_SHARED := $(BUILD_DIR)/libanlangrt.so.1
RT_SHARED_LINK := $(BUILD_DIR)/libanlangrt.so
RT_OBJ := $(patsubst $(BUILD_DIR)/jsonobj/%.o,$(BUILD_DIR)/rtobj/%.o,$(JSON_OBJ))
TARGET := $(BUILD_DIR)/anlangc
TEST_BIN := $(BUILD_DIR)/anlangc-tests
TEST_FFI_LIB := $(BUILD_DIR)/libanltest.so
TEST_DEFS := -DANL_TEST_FFI_LIB='"$(TEST_FFI_LIB)"'

.PHONY: all test sanitize clean runtime-shared agent-collab-test traits-object-abi-test traits-instcache-test async-wakeup-test coro-string-test

all: $(TARGET) $(RT_SHARED) $(RT_SHARED_LINK)

runtime-shared: $(RT_SHARED) $(RT_SHARED_LINK)

$(BUILD_DIR):
	@mkdir -p $(BUILD_DIR)

$(LIB): $(LIB_OBJ) | $(BUILD_DIR)
	$(AR) rcs $@ $(LIB_OBJ)

$(JSON_LIB): $(JSON_OBJ) | $(BUILD_DIR)
	$(AR) rcs $@ $(JSON_OBJ)

$(BUILD_DIR)/jsonobj/anl_regex_runtime.o: runtime/anl_regex_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_zlib_runtime.o: runtime/anl_zlib_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_crypto_runtime.o: runtime/anl_crypto_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -Ithird_party/mbedtls/include -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_curve25519.o: runtime/anl_curve25519.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -Ithird_party/mbedtls/include -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_backends.o: runtime/anl_backends.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_net_runtime.o: runtime/anl_net_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_async_runtime.o: runtime/anl_async_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_coro_runtime.o: runtime/anl_coro_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_fs_runtime.o: runtime/anl_fs_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_tls_runtime.o: runtime/anl_tls_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_time_runtime.o: runtime/anl_time_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_process_runtime.o: runtime/anl_process_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_parse_runtime.o: runtime/anl_parse_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_os_runtime.o: runtime/anl_os_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_sync_runtime.o: runtime/anl_sync_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -pthread -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_thread_runtime.o: runtime/anl_thread_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -pthread -c $< -o $@

$(BUILD_DIR)/jsonobj/anl_module_runtime.o: runtime/anl_module_runtime.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -D_GNU_SOURCE -Iinclude -pthread -c $< -o $@

$(BUILD_DIR)/rtobj/anl_%.o: runtime/anl_%.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -fPIC $(SAN_FLAGS) -D_GNU_SOURCE -Iinclude -Ithird_party/mbedtls/include -pthread -c $< -o $@

$(BUILD_DIR)/rtobj/mt_%.o: third_party/mbedtls/library/%.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -fPIC $(SAN_FLAGS) -Iinclude -Ithird_party/mbedtls/include -w -c $< -o $@

$(JSON_OBJ) $(RT_OBJ): include/anlangc/version.h

$(RT_SHARED): $(RT_OBJ) runtime/libanlangrt.map | $(BUILD_DIR)
	$(CC) -shared -fPIC $(SAN_FLAGS) $(LDFLAGS) -Wl,-soname,$(notdir $@) -Wl,--version-script=runtime/libanlangrt.map -Wl,--build-id=none -Wl,-z,defs -o $@ $(RT_OBJ) -lz -lm -ldl -lpthread

$(RT_SHARED_LINK): $(RT_SHARED)
	ln -sf $(notdir $(RT_SHARED)) $@

$(BUILD_DIR)/jsonobj/mt_%.o: third_party/mbedtls/library/%.c | $(BUILD_DIR)
	@mkdir -p $(dir $@)
	$(CC) -O2 -Ithird_party/mbedtls/include -w -c $< -o $@

$(TARGET): $(APP_OBJ) $(LIB) $(JSON_LIB) | $(BUILD_DIR)
	$(CC) $(LDFLAGS) -o $@ $(APP_OBJ) $(LIB) $(JSON_LIB) $(LDLIBS)

$(TEST_BIN): $(TEST_OBJ) $(LIB) $(JSON_LIB) | $(BUILD_DIR)
	$(CC) $(LDFLAGS) -o $@ $(TEST_OBJ) $(LIB) $(JSON_LIB) $(LDLIBS)

$(BUILD_DIR)/obj/%.o: src/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CPPFLAGS) $(ALL_CFLAGS) -MMD -MP -c $< -o $@

$(BUILD_DIR)/testobj/%.o: tests/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CPPFLAGS) $(TEST_DEFS) $(ALL_CFLAGS) -MMD -MP -c $< -o $@

$(TEST_FFI_LIB): tests/ffi/testlib.c | $(BUILD_DIR)
	$(CC) -std=$(CSTD) -shared -fPIC -o $@ $<

test: $(TEST_BIN) $(TEST_FFI_LIB)
	@./$(TEST_BIN)

sanitize:
	@$(MAKE) SANITIZE=1 test

clean:
	@rm -rf build build-san

-include $(LIB_OBJ:.o=.d) $(APP_OBJ:.o=.d) $(TEST_OBJ:.o=.d)

bench: all
	python3 tests/bench/run_bench.py

bench-update: all
	python3 tests/bench/run_bench.py --update

bench-mstr: all
	python3 tests/bench/bench_mstr.py

bench-size: all
	@python3 tests/bench_size_smoke.py

bench-size-update: all
	@python3 tests/bench_size_smoke.py --update

collections-bench: all
	python3 tests/bench/collections_bench.py

collections-bench-update: all
	python3 tests/bench/collections_bench.py --update

collections-bench-test: all
	python3 tests/collections_bench_smoke.py

mcp-test: all
	python3 tests/mcp_smoke.py

mem-test: all
	python3 tests/mem_smoke.py
	python3 tests/mem_arena_smoke.py

mem-arena-test: all
	python3 tests/mem_arena_smoke.py

mem-handles-test: all
	python3 tests/mem_handles_smoke.py

mstr-test: all
	python3 tests/mstr_smoke.py

mstr-fuzz-test: all
	python3 tests/mstr_fuzz.py

mstr-view-test: all
	python3 tests/mstr_view_smoke.py

mstr-reclaim-test: all
	python3 tests/mstr_reclaim_smoke.py

strvec-test: all
	python3 tests/strvec_smoke.py

io-test: all
	python3 tests/io_smoke.py

backend-test: all
	python3 tests/backend_smoke.py

llvm-own-region-test: all
	python3 tests/llvm_own_region_smoke.py

region-parity-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/region_parity_smoke.py

proven-trap-test: all
	python3 tests/proven_trap_smoke.py

debug-test: all
	python3 tests/debug_line_smoke.py
	python3 tests/debug_import_smoke.py
	python3 tests/incremental_smoke.py
	python3 tests/anh_smoke.py

incremental-test: all
	python3 tests/incremental_smoke.py

incremental-hash-test: all
	python3 tests/incremental_hash_smoke.py

module-graph-test: all
	python3 tests/module_graph_smoke.py

import-limits-test: all
	python3 tests/import_limits_smoke.py

generics-syntax-test: all
	python3 tests/generics_syntax_smoke.py

generics-callbacks-syntax-test: all
	python3 tests/generics_callbacks_syntax.py

generics-callbacks-interp-test: all
	python3 tests/generics_callbacks_interp.py

generics-callbacks-backend-test: all
	python3 tests/generics_callbacks_backend.py

generics-check-test: all
	python3 tests/generics_check.py

generics-run-test: all
	python3 tests/generics_run.py

generics-interp-test: all
	python3 tests/generics_interp.py

generics-parity-test: all
	python3 tests/generics_parity.py

generics-interface-test: all
	python3 tests/generics_interface.py

generics-instcache-test: all
	python3 tests/generics_instcache.py

generics-dwarf-test: all
	python3 tests/generics_dwarf.py

consistency-test: all
	python3 tests/consistency.py

agent-native-test: all
	python3 tests/agent_native_smoke.py

agent-memory-test: all
	python3 tests/agent_memory_smoke.py

agent-journal-test: all
	python3 tests/agent_journal_smoke.py
agent-collab-test: all
	python3 tests/agent_collab_smoke.py

language-completion-test: all
	python3 tests/language_completion_smoke.py

syntax-sugar-contract-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/syntax_sugar_contract_smoke.py

closures-spec-test: all
	python3 tests/closures_spec_smoke.py

closures-copy-test: all
	python3 tests/closures_copy_smoke.py

closures-move-test: all
	python3 tests/closures_move_smoke.py

closures-borrow-test: all
	python3 tests/closures_borrow_smoke.py

closures-borrow-mut-test: all
	python3 tests/closures_borrow_mut_smoke.py

closures-borrow-mut-call-test: all
	python3 tests/closures_borrow_mut_call_smoke.py

closures-borrow-mut-reborrow-test: all
	python3 tests/closures_borrow_mut_reborrow_smoke.py

closures-borrow-mut-nested-test: all
	python3 tests/closures_borrow_mut_nested_smoke.py

closures-borrow-mut-aggregate-test: all
	python3 tests/closures_borrow_mut_aggregate_smoke.py

closures-borrow-mut-inner-test: all
	python3 tests/closures_borrow_mut_inner_smoke.py

closures-borrow-mut-outer-agg-test: all
	python3 tests/closures_borrow_mut_outer_agg_smoke.py

closures-borrow-mut-handle-test: all
	python3 tests/closures_borrow_mut_handle_smoke.py

closures-borrow-mut-agg-arg-test: all
	python3 tests/closures_borrow_mut_agg_arg_smoke.py

closures-borrow-mut-match-test: all
	python3 tests/closures_borrow_mut_match_smoke.py

closures-unsafe-test: all
	python3 tests/closures_unsafe_smoke.py

closures-interop-test: all
	python3 tests/closures_interop_smoke.py

closures-fuzz-test: all
	python3 tests/closures_fuzz_smoke.py

closures-bench-test: all
	python3 tests/closure_bench_smoke.py

pattern-match-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/pattern_match_smoke.py

pattern-match-nested-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/pattern_match_nested_smoke.py

defer-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/defer_smoke.py

slice-bounds-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/slice_bounds_smoke.py

deref-noncopy-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/deref_noncopy_smoke.py

i128-test: all
	python3 tests/i128_smoke.py
traits-spec-test: all
	python3 tests/traits_spec_smoke.py
top-level-const-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/top_level_const_smoke.py
anh-const-test: all
	python3 tests/anh_const_smoke.py

traits-test: all
	python3 tests/traits_smoke.py
traits-default-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_default_smoke.py
traits-generic-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_generic_smoke.py
traits-assoc-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_assoc_smoke.py
traits-super-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_super_smoke.py
traits-const-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_const_smoke.py
traits-gat-spec-test: all
	python3 tests/traits_gat_spec_smoke.py
traits-gat-syntax-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_gat_syntax_smoke.py
traits-gat-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_gat_smoke.py
traits-gat-generic-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_gat_generic_smoke.py
traits-gat-contract-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_gat_contract_smoke.py
traits-instcache-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_instcache_smoke.py
traits-gat-7d-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_gat_7d_smoke.py
traits-object-spec-test: all
	python3 tests/traits_objects_spec_smoke.py
traits-object-syntax-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_object_syntax_smoke.py
traits-object-safety-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_object_safety_smoke.py
traits-object-dyn-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_object_dyn_smoke.py
traits-object-method-value-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/traits_object_method_value_smoke.py
traits-object-abi-test: all
	python3 tests/traits_object_abi_smoke.py
docs-drift-test: all
	python3 tests/docs_drift_smoke.py

fixture-discovery-test: all
	python3 tests/fixture_discovery_smoke.py

diagnostics-catalog-test: all
	python3 tests/diagnostics_catalog_smoke.py

win-native-test: all
	python3 tests/win_native_smoke.py

win-suite-test: all
	python3 tests/win_suite_smoke.py

win-packaging-test: all
	python3 tests/win_packaging_smoke.py

sync-test:
	python3 scripts/check_sync.py

release-readiness-test: all
	python3 tests/release-readiness_smoke.py

deb: all
	python3 scripts/package_deb.py

ci-evidence-test:
	python3 tests/ci-crossplatform-evidence_smoke.py

stdlib-evidence-test: all
	python3 tests/stdlib_evidence_smoke.py
	python3 tests/stdlib_evidence_refresh_3_smoke.py
	python3 tests/stdlib_evidence_refresh_4_smoke.py

anhi-test: all
	python3 tests/anhi_smoke.py

anh-test: all
	python3 tests/anh_smoke.py

dual-abi-test: all
	python3 tests/dual_abi_smoke.py

dual-abi-dynamic-test: all
	python3 tests/dual_abi_dynamic_smoke.py

native-module-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/native_module_runtime_smoke.py

native-module-import-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/native_module_import_smoke.py

native-module-abi-dep-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/native_module_abi_dep_smoke.py

anla-cli-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/anla_cli_smoke.py

repro-manifest-test: all
	python3 tests/repro_manifest_smoke.py

fuzz-test: all
	python3 tests/fuzz_smoke.py

fuzz-gate-test: all
	python3 tests/fuzz_gate_smoke.py

ir-fuzz-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	@python3 tests/ir_fuzz_smoke.py

ir-fuzz-bench-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	@python3 tests/ir_fuzz_bench_smoke.py

visibility-test: all
	python3 tests/visibility_smoke.py

diag-test: all
	python3 tests/diag_smoke.py

vec-test: all
	python3 tests/vec_smoke.py

containers-test: all
	python3 tests/containers_smoke.py

deque-test: all
	python3 tests/containers_smoke.py

strmap-test: all
	python3 tests/strmap_smoke.py
	python3 tests/strmap_arena_smoke.py

strmap-arena-test: all
	python3 tests/strmap_arena_smoke.py

vec64-test: all
	python3 tests/vec64_smoke.py

gvec-test: all
	python3 tests/gvec_smoke.py

gvec-each-test: all
	python3 tests/gvec_each_smoke.py

generics-borrow-test: all
	python3 tests/generics_borrow_smoke.py

generics-borrow-alias-test: all
	python3 tests/generics_borrow_alias_smoke.py

manifest-test: all
	python3 tests/manifest_smoke.py

manifest-resolve-test: all
	python3 tests/manifest_resolve_smoke.py

manifest-cli-test: all
	python3 tests/manifest_cli_smoke.py

gopt-test: all
	python3 tests/gopt_smoke.py

gpair-test: all
	python3 tests/gpair_smoke.py

gres-test: all
	python3 tests/gres_smoke.py

gdeque-test: all
	python3 tests/gdeque_smoke.py

gdeque-each-test: all
	python3 tests/gdeque_each_smoke.py

gstrmap-test: all
	python3 tests/gstrmap_smoke.py

gpq-test: all
	python3 tests/gpq_smoke.py

gmap-test: all
	python3 tests/gmap_smoke.py

gset-test: all
	python3 tests/gset_smoke.py

gmap-each-test: all
	python3 tests/gmap_each_smoke.py
	python3 tests/gset_each_smoke.py

fnvalue-test: all
	python3 tests/fnvalue_smoke.py

rawptr-layout-test: all
	python3 tests/rawptr_layout_smoke.py

rawptr-ops-test: all
	python3 tests/rawptr_ops_smoke.py

sync-atomic-test: all
	python3 tests/sync_atomic_smoke.py

sync-mutex-test: all
	python3 tests/sync_mutex_smoke.py

sync-eval-test: all
	python3 tests/sync_eval_smoke.py

thread-eval-test: all
	python3 tests/thread_eval_smoke.py

thread-test: all
	python3 tests/thread_smoke.py

thread-arena-test: all
	python3 tests/thread_string_arena_smoke.py

thread-exit-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/thread_exit_smoke.py

string-thread-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/string_thread_safety_smoke.py

sync-runtime-test: all
	python3 tests/sync_runtime_smoke.py

sync-prim-test: all
	python3 tests/sync_smoke.py

rawptr-eval-test: all
	python3 tests/rawptr_eval_smoke.py

rawptr-llvm-test: all
	python3 tests/rawptr_llvm_smoke.py

rawptr-smoke-test: all
	python3 tests/rawptr_smoke.py

vec-bound-test: all
	python3 tests/vec_bound_smoke.py

vec-helpers-test: all
	python3 tests/vec_remove_smoke.py

strbuf-test: all
	python3 tests/strbuf_smoke.py

strbuf-hex-test: all
	python3 tests/strbuf_hex_smoke.py

strbuf-slice-test: all
	python3 tests/strbuf_slice_smoke.py

set-test: all
	python3 tests/set_smoke.py

set-ops-test: all
	python3 tests/set_ops_smoke.py

map-test: all
	python3 tests/map_smoke.py

map-helpers-test: all
	python3 tests/map_helpers_smoke.py

for-test: all
	python3 tests/for_smoke.py

safety-test: all
	python3 tests/safety_smoke.py

deps-test: all
	python3 tests/deps_smoke.py

property-test: all
	python3 tests/property_smoke.py
	python3 tests/property_collections.py

random-test: all
	python3 tests/random_smoke.py

json-test: all
	python3 tests/json_smoke.py
	python3 tests/json_corpus.py
	python3 tests/json_writer_smoke.py

json-writer-test: all
	python3 tests/json_writer_smoke.py

json-dom-test: all
	python3 tests/json_dom_smoke.py

json-stream-test: all
	python3 tests/json_stream_smoke.py

json-patch-test: all
	python3 tests/json_patch_smoke.py

json-unescape-test: all
	python3 tests/json_unescape_smoke.py

time-test: all
	python3 tests/time_smoke.py

time-parse-test: all
	python3 tests/time_parse_smoke.py

time-from-parts-test: all
	python3 tests/time_from_parts_smoke.py

time-offset-test: all
	python3 tests/time_offset_smoke.py

time-format-test: all
	python3 tests/time_format_smoke.py

time-http-test: all
	python3 tests/http_date_smoke.py

time-iso-week-test: all
	python3 tests/time_iso_week_smoke.py

time-offset-format-test: all
	python3 tests/time_offset_format_smoke.py

time-rfc2822-test: all
	python3 tests/rfc2822_date_smoke.py

time-date-test: all
	python3 tests/time_date_smoke.py

time-week-date-test: all
	python3 tests/time_week_date_smoke.py

time-of-day-test: all
	python3 tests/time_of_day_smoke.py

codec-test: all
	python3 tests/codec_smoke.py

base32-test: all
	python3 tests/base32_smoke.py

base58-test: all
	python3 tests/base58_smoke.py

b85-test: all
	python3 tests/b85_smoke.py

base32hex-test: all
	python3 tests/base32hex_smoke.py

base45-test: all
	python3 tests/base45_smoke.py

ascii85-test: all
	python3 tests/ascii85_smoke.py

quoted-printable-test: all
	python3 tests/quoted_printable_smoke.py

punycode-test: all
	python3 tests/punycode_smoke.py

base64-mime-test: all
	python3 tests/base64_mime_smoke.py

process-test: all
	python3 tests/process_smoke.py

process-time-test: all
	python3 tests/process_time_smoke.py

process-signals-test: all
	python3 tests/process_signals_smoke.py

process-signal-watch-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/process_signal_watch_smoke.py

fs-result-test: all
	python3 tests/fs_result_smoke.py

path-test: all
	python3 tests/path_normalize_smoke.py

glob-test: all
	python3 tests/path_glob_smoke.py

path-relative-test: all
	python3 tests/path_relative_smoke.py

path-extension-test: all
	python3 tests/path_extension_smoke.py

path-subpath-test: all
	python3 tests/path_subpath_smoke.py

path-components-test: all
	python3 tests/path_components_smoke.py

utf8-test: all
	python3 tests/utf8_smoke.py

utf8-sanitize-test: all
	python3 tests/utf8_sanitize_smoke.py

utf16-test: all
	python3 tests/utf8_utf16_smoke.py

utf16be-test: all
	python3 tests/utf8_utf16be_smoke.py

utf32le-test: all
	python3 tests/utf8_utf32le_smoke.py

utf32be-test: all
	python3 tests/utf8_utf32be_smoke.py

utf8-truncate-test: all
	python3 tests/utf8_truncate_smoke.py

utf8-props-test: all
	python3 tests/utf8_props_smoke.py

utf8-stream-test: all
	python3 tests/utf8_stream_smoke.py

unicode-case-test: all
	python3 tests/unicode_case_smoke.py

unicode-grapheme-test: all
	python3 tests/unicode_grapheme_smoke.py

unicode-wordbreak-test: all
	python3 tests/unicode_wordbreak_smoke.py

bench-json: all
	python3 tests/bench/bench_json.py

json-query-test: all
	python3 tests/json_query_smoke.py

json-pointer-test: all
	python3 tests/json_pointer_smoke.py
std-http1-test: all
	$(TARGET) check tests/std/http1_logic_test.anl
	$(TARGET) run tests/std/http1_logic_test.anl
	$(TARGET) build tests/std/http1_logic_test.anl -o $(BUILD_DIR)/std_http1_logic_test
	./$(BUILD_DIR)/std_http1_logic_test

std-http2-test: all
	$(TARGET) check tests/std/http2_logic_test.anl
	$(TARGET) run tests/std/http2_logic_test.anl
	$(TARGET) build tests/std/http2_logic_test.anl -o $(BUILD_DIR)/std_http2_logic_test
	./$(BUILD_DIR)/std_http2_logic_test

http2-hpack-test: all
	python3 tests/http2_hpack_smoke.py

http2-frames-test: all
	python3 tests/http2_frames_smoke.py

std-http3-test: all
	$(TARGET) check tests/std/http3_qpack_test.anl
	$(TARGET) run tests/std/http3_qpack_test.anl
	$(TARGET) build tests/std/http3_qpack_test.anl -o $(BUILD_DIR)/std_http3_qpack_test
	./$(BUILD_DIR)/std_http3_qpack_test
	$(TARGET) check tests/std/http3_frame_test.anl
	$(TARGET) run tests/std/http3_frame_test.anl
	$(TARGET) build tests/std/http3_frame_test.anl -o $(BUILD_DIR)/std_http3_frame_test
	./$(BUILD_DIR)/std_http3_frame_test
	$(TARGET) check tests/std/http3_conn_test.anl
	$(TARGET) run tests/std/http3_conn_test.anl
	$(TARGET) build tests/std/http3_conn_test.anl -o $(BUILD_DIR)/std_http3_conn_test
	./$(BUILD_DIR)/std_http3_conn_test

std-grpc-test: all
	$(TARGET) check tests/std/grpc_logic_test.anl
	$(TARGET) run tests/std/grpc_logic_test.anl
	$(TARGET) build tests/std/grpc_logic_test.anl -o $(BUILD_DIR)/std_grpc_logic_test
	./$(BUILD_DIR)/std_grpc_logic_test

std-protocols-test: all
	python3 tests/std_protocols_smoke.py

std-protocols2-test: all
	python3 tests/std_protocols2_smoke.py

anio-adapter-test: all
	python3 tests/anio_adapter_smoke.py

anio-revendor-test: all
	python3 tests/anio_revendor_smoke.py


regex-test: all
	python3 tests/regex_smoke.py

zlib-test: all
	python3 tests/zlib_smoke.py

crypto-test: all
	python3 tests/crypto_smoke.py

crypto-safe-test: all
	python3 tests/crypto_safe_smoke.py

crypto-sign-test: all
	python3 tests/crypto_sign_smoke.py

backends-test: all
	python3 tests/backends_smoke.py

net-test: all
	python3 tests/net_smoke.py

http-client-test: all
	python3 tests/http_client_smoke.py

http1-server-test: all
	python3 tests/http1_server_smoke.py

async-test: all
	python3 tests/async_smoke.py

coro-test: all
	python3 tests/coro_smoke.py

coro-yield-test: all
	python3 tests/coro_yield_smoke.py

coro-sched-test: all
	python3 tests/coro_sched_smoke.py

coro-entry-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/coro_entry_smoke.py

coro-typed-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/coro_typed_smoke.py

coro-float-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/coro_float_smoke.py

coro-match-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/coro_match_smoke.py

coro-try-result-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/coro_try_result_smoke.py

coro-string-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/coro_string_slots_smoke.py

fs-list-test: all
	python3 tests/fs_list_smoke.py

fs-stat-test: all
	python3 tests/fs_stat_smoke.py

net-resolve-test: all
	python3 tests/net_resolve_smoke.py

provider-test: all
	python3 tests/provider_conformance.py

provider-conformance-test: all
	python3 tests/provider_conformance_smoke.py
	python3 tests/provider_security_smoke.py
	python3 tests/provider_perf_smoke.py

hash-test: all
	python3 tests/hash_collections_smoke.py

async-timer-test: all
	python3 tests/async_timer_smoke.py

async-provider-test: all
	python3 tests/async_provider_smoke.py

async-anio-test: all
	python3 tests/async_anio_smoke.py

async-wakeup-test: all
	@$(MAKE) SANITIZE=1 build-san/anlangc
	python3 tests/async_wakeup_smoke.py

net-anio-test: all
	python3 tests/net_anio_smoke.py

os-test: all
	python3 tests/os_smoke.py

os-net-test: all
	python3 tests/os_net_smoke.py

reuseport-test: all
	python3 tests/os_setsockopt_smoke.py

os-udp-sendto-test: all
	python3 tests/os_udp_sendto_smoke.py

os-udp-multicast-test: all
	python3 tests/os_udp_multicast_smoke.py

os-fd-test: all
	python3 tests/os_fd_smoke.py

os-meta-test: all
	python3 tests/os_meta_smoke.py

os-zero-copy-test: all
	python3 tests/os_zero_copy_smoke.py

io-uring-test: all
	python3 tests/io_uring_smoke.py

io-uring-ring-test: all
	python3 tests/io_uring_ring_smoke.py

io-uring-ops-test: all
	python3 tests/io_uring_ops_smoke.py

io-uring-sock-test: all
	python3 tests/io_uring_sock_smoke.py

kqueue-stub-test: all
	python3 tests/kqueue_stub_smoke.py

iocp-stub-test: all
	python3 tests/iocp_stub_smoke.py

iocp-overlapped-stub-test: all
	python3 tests/iocp_overlapped_stub_smoke.py

win-iocp-test: all
	python3 tests/win_iocp_smoke.py

kqueue-compile-guard:
	clang -fsyntax-only -std=c17 -D_GNU_SOURCE runtime/anl_os_runtime.c

fs-walk-test: all
	python3 tests/fs_walk_smoke.py

aead-test: all
	python3 tests/aead_smoke.py

net-udp-test: all
	python3 tests/net_udp_smoke.py

net-udp-server-test: all
	python3 tests/net_udp_server_smoke.py

net-unix-test: all
	python3 tests/net_unix_smoke.py

ipv4-test: all
	python3 tests/ipv4_smoke.py

ipv6-test: all
	python3 tests/ipv6_smoke.py

cidr-v4-range-test: all
	python3 tests/cidr_v4_range_smoke.py

cidr-v6-range-test: all
	python3 tests/cidr_v6_range_smoke.py

net-mac-test: all
	python3 tests/net_mac_smoke.py

net-mac-u64-test: all
	python3 tests/net_mac_u64_smoke.py

net-ptr-test: all
	python3 tests/net_ptr_smoke.py

net-hostname-test: all
	python3 tests/net_hostname_smoke.py

cidr-overlap-test: all
	python3 tests/cidr_overlap_smoke.py

math-f64-test: all
	python3 tests/math_f64_smoke.py

math-int-test: all
	python3 tests/math_int_smoke.py

math-prime-test: all
	python3 tests/math_prime_smoke.py

math-next-prime-test: all
	python3 tests/math_next_prime_smoke.py

math-prev-prime-test: all
	python3 tests/math_prev_prime_smoke.py

math-ceil-test: all
	python3 tests/math_ceil_smoke.py

math-nth-root-test: all
	python3 tests/math_nth_root_smoke.py

math-div-test: all
	python3 tests/math_div_smoke.py

tls-test: all
	python3 tests/tls_smoke.py

tls-server-test: all
	python3 tests/tls_server_smoke.py

tls-next-test: all
	python3 tests/tls_next_smoke.py

tls-handshake-test: all
	python3 tests/tls_handshake_smoke.py

tls-server-suite-test: all
	python3 tests/tls_server_suite_smoke.py

parse-f64-test: all
	python3 tests/parse_f64_smoke.py

hash-crc-test: all
	python3 tests/hash_crc_smoke.py

adler-test: all
	python3 tests/hash_adler_smoke.py

hash-crc32c-test: all
	python3 tests/hash_crc32c_smoke.py

hash-crc16-test: all
	python3 tests/hash_crc16_smoke.py

hash-crc16-arc-test: all
	python3 tests/hash_crc16_arc_smoke.py

hash-crc16-modbus-test: all
	python3 tests/hash_crc16_modbus_smoke.py

hash-crc16-x25-kermit-test: all
	python3 tests/hash_crc16_x25_kermit_smoke.py

hash-crc16-dnp-usb-test: all
	python3 tests/hash_crc16_dnp_usb_smoke.py

hash-crc16-t10-dect-test: all
	python3 tests/hash_crc16_t10_dect_smoke.py

hash-crc16-cdma-gsm-test: all
	python3 tests/hash_crc16_cdma_gsm_smoke.py

hash-crc64-test: all
	python3 tests/hash_crc64_smoke.py

hash-crc32-bzip2-test: all
	python3 tests/hash_crc32_bzip2_smoke.py

hash-crc8-test: all
	python3 tests/hash_crc8_smoke.py

hash-crc8-dvb-sae-test: all
	python3 tests/hash_crc8_dvb_sae_smoke.py

hash-crc32-variants-test: all
	python3 tests/hash_crc32_variants_smoke.py

hash-murmur3-test: all
	python3 tests/hash_murmur3_smoke.py

hash-xxhash32-test: all
	python3 tests/hash_xxhash32_smoke.py

hash-siphash-test: all
	python3 tests/hash_siphash24_smoke.py

hash-xxhash64-test: all
	python3 tests/hash_xxhash64_smoke.py

fs-link-test: all
	python3 tests/fs_link_smoke.py

fs-adv-test: all
	python3 tests/fs_adv_smoke.py

fs-async-test: all
	python3 tests/fs_async_smoke.py

fs-locking-test: all
	python3 tests/fs_locking_smoke.py

string-escape-test: all
	python3 tests/string_escape_smoke.py

string-case-test: all
	python3 tests/string_case_smoke.py

loop-let-test: all
	python3 tests/loop_let_smoke.py

simd-test: all
	python3 tests/simd_smoke.py

native-prims-test: all
	python3 tests/native_prims_smoke.py

simd32-test: all
	python3 tests/simd32_smoke.py

simd-prims2-test: all
	python3 tests/simd_prims2_smoke.py

bytes-prims3-test: all
	python3 tests/bytes_prims3_smoke.py

bytes-prims4-test: all
	python3 tests/bytes_prims4_smoke.py

unchecked-prims5-test: all
	python3 tests/unchecked_prims5_smoke.py

prims6-test: all
	python3 tests/prims6_smoke.py

c-abi-test: all
	python3 tests/c_abi_smoke.py

ffi-test: all $(TEST_FFI_LIB)
	python3 tests/ffi_smoke.py

bindgen-test: all
	python3 tests/bindgen_smoke.py

ffi-aggregate-test: all $(TEST_FFI_LIB)
	python3 tests/ffi_aggregate_smoke.py

ffi-union-varargs-test: all $(TEST_FFI_LIB)
	python3 tests/ffi_union_varargs_smoke.py
	python3 tests/ffi_aggregate_smoke.py
	python3 tests/ffi_smoke.py

ffi-multi-callback-test: all $(TEST_FFI_LIB)
	python3 tests/ffi-multi-callback_smoke.py

variadic-callbacks-test: all $(TEST_FFI_LIB)
	python3 tests/variadic_callbacks_smoke.py

bytes-raw-test: all
	python3 tests/bytes_raw_smoke.py

bit-ext-test: all
	python3 tests/bit_ext_smoke.py

bit-gray-test: all
	python3 tests/bit_gray_smoke.py

z85-test: all
	python3 tests/codec_z85_smoke.py

base36-test: all
	python3 tests/codec_base36_smoke.py

crockford32-test: all
	python3 tests/codec_crockford32_smoke.py

zbase32-test: all
	python3 tests/codec_zbase32_smoke.py

base62-test: all
	python3 tests/codec_base62_smoke.py

string-ci-test: all
	python3 tests/string_ignore_case_smoke.py

string-uuid-test: all
	python3 tests/string_uuid_smoke.py

string-strip-test: all
	python3 tests/string_strip_smoke.py

fmt-radix-test: all
	python3 tests/fmt_radix_smoke.py

fmt-grouped-test: all
	python3 tests/fmt_grouped_smoke.py

fmt-base-test: all
	python3 tests/fmt_base_smoke.py

string-parse-radix-test: all
	python3 tests/string_parse_radix_smoke.py

vec-ops-test: all
	python3 tests/vec_ops_smoke.py

string-distance-test: all
	python3 tests/string_distance_smoke.py

fmt-radix-i64-test: all
	python3 tests/fmt_radix_i64_smoke.py

path-common-prefix-test: all
	python3 tests/path_common_prefix_smoke.py

string-parse-i64-radix-test: all
	python3 tests/string_parse_i64_radix_smoke.py

vec-rotate-test: all
	python3 tests/vec_rotate_smoke.py

path-with-stem-test: all
	python3 tests/path_with_stem_smoke.py

hash-combine-test: all
	python3 tests/hash_combine_smoke.py

math-comb-test: all
	python3 tests/math_comb_smoke.py

vec-dedup-test: all
	python3 tests/vec_dedup_smoke.py

set-helpers-test: all
	python3 tests/set_helpers_smoke.py

vec-sorted-test: all
	python3 tests/vec_sorted_smoke.py
