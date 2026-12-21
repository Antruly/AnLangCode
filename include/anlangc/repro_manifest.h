#ifndef ANLANG_REPRO_MANIFEST_H
#define ANLANG_REPRO_MANIFEST_H

#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/status.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/*
 * Deterministic build manifest for anlangc native artifacts
 * (docs/REPRODUCIBLE_BUILDS.md).
 *
 * The manifest is canonical compact JSON with a fixed key order. Path fields
 * (source.path, source.files[].path, toolchain.clang.path, artifact.path) are
 * excluded from the manifest_sha256 identity digest, so the same source built
 * into different output directories or with different TMPDIR values yields
 * identical non-path fields and an identical artifact SHA-256.
 */
#define ANL_REPRO_MANIFEST_SCHEMA_VERSION 1
#define ANL_REPRO_MANIFEST_SCHEMA "anlang.build-manifest/1"

typedef struct anl_repro_source_file {
  const char *path;
  char sha256[65];
} anl_repro_source_file;

typedef struct anl_repro_manifest {
  int schema_version;
  const char *schema;

  const char *compiler_name;
  const char *compiler_version;
  char compiler_sha256[65];

  const char *source_path;
  char source_entry_sha256[65];
  char source_expanded_sha256[65];
  const anl_repro_source_file *source_files;
  size_t source_file_count;

  const char *target_triple;
  const char *target_datalayout;

  const char *optimization;
  bool debug;
  bool debug_info;
  const char *cpu;
  const char *kind;

  const char *clang_path;
  char clang_sha256[65];
  const char *clang_version;

  const char *artifact_path;
  char artifact_sha256[65];
  uint64_t artifact_size;

  char manifest_sha256[65];
} anl_repro_manifest;

typedef enum anl_repro_debug_scan {
  ANL_REPRO_DEBUG_SCAN_UNKNOWN = 0,
  ANL_REPRO_DEBUG_SCAN_NONE = 1,
  ANL_REPRO_DEBUG_SCAN_PRESENT = 2
} anl_repro_debug_scan;

/* Hash a file (streaming) and optionally report its exact byte size. */
bool anl_repro_sha256_file(const char *path, char out_hex[65],
                           uint64_t *out_size);

/* Resolve the running compiler executable and its SHA-256. */
bool anl_repro_self_path(char *out, size_t cap);
bool anl_repro_self_sha256(char out_hex[65]);

/* Capture the first line of `<clang_path> --version`, trimmed. */
bool anl_repro_clang_version(const char *clang_path, char *out, size_t cap);

/*
 * Render the canonical manifest, computing manifest_sha256 over the canonical
 * payload with path fields neutralized (empty string) and without the digest
 * member itself. The output ends with a single LF.
 */
bool anl_repro_manifest_render(anl_repro_manifest *m, anl_buf *out);

/*
 * Strictly parse and validate a canonical manifest. Verifies the schema,
 * field types/ranges, canonical byte form and manifest_sha256 identity digest.
 * Parsed strings are allocated from `arena`.
 */
anl_status anl_repro_manifest_parse(anl_arena *arena, const char *json,
                                    size_t len, anl_repro_manifest *out,
                                    char *err, size_t errcap);

/*
 * Inspect an artifact file for ELF64 DWARF debug sections
 * (.debug*, .zdebug*, .gdb_index). Non-ELF or unsupported files return
 * ANL_REPRO_DEBUG_SCAN_UNKNOWN.
 */
anl_repro_debug_scan anl_repro_file_debug_scan(const char *path);

#endif
