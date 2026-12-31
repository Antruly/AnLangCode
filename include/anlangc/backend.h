#ifndef ANLANG_BACKEND_H
#define ANLANG_BACKEND_H

#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/core.h"
#include "anlangc/diag.h"
#include "anlangc/ffi.h"
#include "anlangc/frontend.h"
#include "anlangc/anl_imports.h"
#include "anlangc/check.h"
#include "anlangc/status.h"

/* Target platform for emitted LLVM IR.  Linux keeps the historical header
 * byte-for-byte; the Windows GNU target emits an explicit COFF data layout
 * and the x86_64-pc-windows-gnu triple. */
typedef enum anl_llvm_target {
  ANL_LLVM_TARGET_LINUX = 0,
  ANL_LLVM_TARGET_WINDOWS_GNU = 1
} anl_llvm_target;

const char *anl_llvm_target_triple(anl_llvm_target target);
const char *anl_llvm_target_datalayout(anl_llvm_target target);
/* Effective data layout string for manifests/summaries, including the
 * canonical default for Linux whose textual IR header intentionally omits
 * the data layout line (docs/LLVM_BACKEND.md). */
const char *anl_llvm_target_effective_datalayout(anl_llvm_target target);
anl_llvm_target anl_llvm_host_target(void);

typedef struct anl_llvm_debug {
  const char *filename;
  const char *directory;
  const char *src_text;
  size_t src_len;
  const char *core_text;
  size_t core_len;
  const anl_anl_map_entry *map_entries;
  size_t map_count;
  const anl_expand_origin *origins;
  size_t origin_count;
  const anl_checked_instance *instances;
  size_t instance_count;
} anl_llvm_debug;

/* Emit textual LLVM IR for a parsed, validated Core module. */
anl_status anl_llvm_emit(anl_arena *arena, const anl_core_module *module,
                      anl_buf *out, anl_diag_list *diags);

/* Emit textual LLVM IR for a target CPU profile
 * (baseline, x86-64-v2, x86-64-v3, native). */
anl_status anl_llvm_emit_cpu(anl_arena *arena, const anl_core_module *module,
                             const char *cpu, anl_buf *out,
                             anl_diag_list *diags);

/* Emit LLVM IR with a binding environment for FFI and dynamic library ops. */
anl_status anl_llvm_emit_ffi(anl_arena *arena, const anl_core_module *module,
                           const anl_ffi_env *ffi, anl_buf *out,
                           anl_diag_list *diags);

/* Emit LLVM IR with DWARF line-table metadata from the debug context. */
anl_status anl_llvm_emit_debug(anl_arena *arena, const anl_core_module *module,
                               const anl_llvm_debug *dbg, anl_buf *out,
                               anl_diag_list *diags);

typedef struct anl_llvm_native_config {
  const char *module_id;       /* NULL disables native export renaming */
  size_t module_id_len;
  const char *const *exports;  /* public unqualified function names */
  size_t export_count;
  bool shared_runtime;         /* emit helpers as merged linkonce_odr */
  /* Native ABI guard symbols: library modules define them, consumers
   * reference them so a mismatched .anl.so fails in the dynamic loader. */
  const char *const *abi_symbols;
  size_t abi_symbol_count;
  bool abi_define;
  /* Guard symbols of direct native dependencies referenced by a native
   * library so a mismatched dependency binary is rejected at load time. */
  const char *const *abi_import_symbols;
  size_t abi_import_symbol_count;
} anl_llvm_native_config;

anl_status anl_llvm_emit_debug_cpu(anl_arena *arena, const anl_core_module *module,
                                   const anl_llvm_debug *dbg, const char *cpu,
                                   anl_buf *out, anl_diag_list *diags);

/* Emit textual LLVM IR for native ABI modules/consumers (dual ABI slice). */
anl_status anl_llvm_emit_native_cpu(anl_arena *arena,
                                    const anl_core_module *module,
                                    const anl_llvm_debug *dbg, const char *cpu,
                                    const anl_llvm_native_config *native,
                                    anl_buf *out, anl_diag_list *diags);

/* Emit textual LLVM IR for an explicit target platform. */
anl_status anl_llvm_emit_target(anl_arena *arena,
                                const anl_core_module *module,
                                const anl_llvm_debug *dbg, const char *cpu,
                                const anl_llvm_native_config *native,
                                anl_llvm_target target,
                                anl_buf *out, anl_diag_list *diags);

/* Emit textual LLVM IR with FFI bindings for an explicit target platform. */
anl_status anl_llvm_emit_ffi_target(anl_arena *arena,
                                    const anl_core_module *module,
                                    const anl_ffi_env *ffi,
                                    anl_llvm_target target,
                                    anl_buf *out, anl_diag_list *diags);

#endif
