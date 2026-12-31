#ifndef ANLANG_DUAL_ABI_H
#define ANLANG_DUAL_ABI_H

#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/sexpr.h"
#include "anlangc/status.h"

#include <stdbool.h>
#include <stddef.h>

/*
 * Native AnLang ABI v1 (docs/DUAL_ABI.md).
 *
 * The .anh sidecar interface and the .anlo object metadata both carry the
 * ABI/layout version, target triple, compiler version, contract hash and
 * codegen hash. Consumers reject imports when any of these disagree.
 */
#define ANL_DUAL_ABI_FORMAT 1
#define ANL_DUAL_ABI_VERSION 1
#define ANL_DUAL_LAYOUT_VERSION 1
#define ANL_DUAL_TARGET "x86_64-pc-linux-gnu"

typedef struct anl_dual_dep {
  const char *module_id;
  const char *contract_hash;
  const char *codegen_hash;
} anl_dual_dep;

typedef struct anl_dual_meta {
  const char *module_id;
  int abi_version;
  int layout_version;
  const char *target;
  const char *compiler;
  const char *contract_hash;
  const char *codegen_hash;
  const char **exports;
  size_t export_count;
  /* Optional native module dependencies (module id + interface hashes). */
  const anl_dual_dep *deps;
  size_t dep_count;
} anl_dual_meta;

typedef struct anl_dual_interface {
  const char *module_id;
  anl_dual_meta meta;
  const anl_sexpr *deps;
  const anl_sexpr *consts;
  const anl_sexpr *types;
  const anl_sexpr *functions;
} anl_dual_interface;

/* Stable native symbol for a public export: module.id + "__" + name. */
char *anl_dual_symbol_name(anl_arena *arena, const char *module_id,
                           size_t module_id_len, const char *name,
                           size_t name_len, size_t *out_len);

/*
 * Load-time ABI guard symbol name derived from the metadata:
 * anl_abi_v<abi>_l<layout>_<contract>_<codegen> with lowercase hashes.
 * Native library binaries define it (as a weak data symbol) and consumers
 * reference it, so swapping a .anl.so for one with a different interface fails
 * in the dynamic loader before main runs.
 */
char *anl_dual_abi_symbol(anl_arena *arena, const anl_dual_meta *meta);

bool anl_dual_hex64(const char *s, size_t len);

/* Validate version/layout/target/compiler against the running toolchain. */
anl_status anl_dual_meta_compatible(const anl_dual_meta *meta, char *err,
                                    size_t errcap);

/*
 * Format embedded .anlo metadata (key=value lines, trailing newline).
 * Exports are emitted one per line in the caller-provided order.
 */
anl_status anl_dual_meta_format(anl_arena *arena, const anl_dual_meta *meta,
                                anl_buf *out);

/* Parse embedded metadata. Strict: unknown/duplicate keys are rejected. */
anl_status anl_dual_meta_parse(anl_arena *arena, const char *text, size_t len,
                               anl_dual_meta *out, char *err, size_t errcap);

/*
 * Parse and validate a native .anh interface: strict canonical structure,
 * ABI metadata, and the contract hash recomputed from the interface body
 * with the (abi ...) line removed. Compatibility with the running compiler
 * is checked separately with anl_dual_meta_compatible.
 */
anl_status anl_dual_interface_parse(anl_arena *arena, const char *text,
                                    size_t len, anl_dual_interface *out,
                                    char *err, size_t errcap);

/*
 * Verify that a binary module metadata block matches its .anh interface
 * (module id, contract hash, codegen hash and export set).
 */
anl_status anl_dual_meta_match(const anl_dual_meta *iface,
                               const anl_dual_meta *bin, char *err,
                               size_t errcap);

/*
 * Read the .anlmeta section from an ELF .anlo object or from the first
 * object member carrying metadata in an .anla ar archive. Parsing is
 * strictly bounded and rejects truncated/malformed inputs.
 */
anl_status anl_dual_read_object_meta(anl_arena *arena, const char *path,
                                     anl_dual_meta *out, char *err,
                                     size_t errcap);

/*
 * Parse embedded .anlmeta metadata from an in-memory ELF64 .anlo object.
 * Strictly bounded; rejects non-ELF/truncated/malformed inputs.
 */
anl_status anl_dual_parse_object_meta(anl_arena *arena,
                                      const unsigned char *data, size_t len,
                                      anl_dual_meta *out, char *err,
                                      size_t errcap);

#endif
