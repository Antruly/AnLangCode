#ifndef ANLANG_ANL_MANIFEST_H
#define ANLANG_ANL_MANIFEST_H

#include "anlangc/arena.h"
#include "anlangc/diag.h"
#include "anlangc/status.h"

#include <stddef.h>

struct anl_resolution_map;

typedef struct anl_manifest_dep {
  const char *name;
  const char *canonical_dir;
} anl_manifest_dep;

/*
 * Parsed anlang.toml v1 manifest. Every pointer and every array element is
 * allocated from the arena passed to anl_manifest_load and remains valid for
 * the lifetime of that arena; callers do not free individual fields.
 */
typedef struct anl_manifest {
  const char *manifest_path;   /* realpath-resolved manifest path */
  const char *root_dir;        /* realpath-resolved package root directory */
  char manifest_sha256[65];    /* SHA-256 hex of the raw manifest bytes */
  const char *name;
  const char *version;
  const char *includes[256];
  size_t include_count;
  anl_manifest_dep deps[256];  /* sorted by name in ASCII byte order */
  size_t dep_count;
} anl_manifest;

typedef struct anl_import_context {
  const anl_manifest *manifest; /* NULL = legacy mode */
  struct anl_resolution_map *resolutions;
} anl_import_context;

/*
 * Walk upward from the canonical parent directory of entry_path to the
 * filesystem root and return the first regular file named anlang.toml.
 * The manifest path and root directory (the realpath-resolved manifest
 * target's directory) are arena-allocated. When no manifest exists, returns
 * ANL_OK with both outputs set to NULL (legacy mode). A manifest path that
 * exists but is not a regular file or cannot be inspected produces a
 * diagnostic.
 */
anl_status anl_manifest_find_root(anl_arena *arena, const char *entry_path,
                                  char **out_manifest_path, char **out_root_dir,
                                  anl_diag_list *diags);

/*
 * Read, parse and validate manifest_path per docs/MODULES.md section 2.
 * On success *out is an arena-allocated anl_manifest; on failure *out is NULL
 * and diags contains positioned MANIFEST diagnostics.
 */
anl_status anl_manifest_load(anl_arena *arena, const char *manifest_path,
                             anl_manifest **out, anl_diag_list *diags);

#endif
