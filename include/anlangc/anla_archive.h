#ifndef ANLANG_ANLA_ARCHIVE_H
#define ANLANG_ANLA_ARCHIVE_H

#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/status.h"

#include <stdbool.h>
#include <stddef.h>

/*
 * Deterministic .anla native archive packaging (docs/DUAL_ABI.md).
 *
 * An .anla archive is a standard ar archive (so clang/ld can link it) with a
 * fixed member order and fixed deterministic header fields (mtime 0, uid/gid
 * 0, mode 100644, fixed ASCII names):
 *
 *   1. module.anlo   ELF64 native object with embedded .anlmeta
 *   2. module.anh    native interface header
 *   3. anla.manifest checksum manifest (format/version/metadata + entries)
 *
 * The manifest records the SHA-256 and size of the first two members. The
 * CLI verifies manifest version, metadata compatibility, checksums, member
 * bounds, fixed member order and path safety before listing/extracting, and
 * the build consumer validates the manifest whenever it is present.
 */
#define ANL_ANLA_MANIFEST_VERSION 1
#define ANL_ANLA_FORMAT_VERSION 1
#define ANL_ANLA_MEMBER_COUNT 3u

typedef struct anl_anla_member {
  const char *name;
  const unsigned char *data;
  size_t size;
  char sha256[65];
} anl_anla_member;

typedef struct anl_anla_info {
  int format_version;
  const char *module_id;
  int abi_version;
  int layout_version;
  const char *target;
  const char *compiler;
  const char *contract_hash;
  const char *codegen_hash;
  anl_anla_member members[ANL_ANLA_MEMBER_COUNT];
  size_t member_count;
  char archive_sha256[65];
} anl_anla_info;

/* True when the ar archive has a member named anla.manifest. */
bool anl_anla_has_manifest(const unsigned char *data, size_t len);

/*
 * Strictly parse and verify an in-memory .anla archive: ar framing, fixed
 * member order, safe member paths, manifest version/fields, entry sizes and
 * SHA-256 checksums, .anh/.anlo/.anlmeta compatibility and matching metadata.
 */
anl_status anl_anla_verify_bytes(anl_arena *arena, const unsigned char *data,
                                 size_t len, anl_anla_info *out, char *err,
                                 size_t errcap);

/*
 * Validate <anlo> + <anh>, build a deterministic manifest and ar archive,
 * and write it to <out_path>.
 */
anl_status anl_anla_create_file(anl_arena *arena, const char *anlo_path,
                                const char *anh_path, const char *out_path,
                                anl_anla_info *out_info, char *err,
                                size_t errcap);

/* Read and strictly verify an .anla archive from disk. */
anl_status anl_anla_read_file(anl_arena *arena, const char *archive_path,
                              anl_buf *raw, anl_anla_info *out_info,
                              char *err, size_t errcap);

/*
 * Verify an .anla archive and extract all members into <out_dir>. Member
 * paths are validated before any destination directory/file is created.
 */
anl_status anl_anla_extract_file(anl_arena *arena, const char *archive_path,
                                 const char *out_dir, anl_anla_info *out_info,
                                 char *err, size_t errcap);

#endif
