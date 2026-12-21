#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include "anlangc/anla_archive.h"
#include "anlangc/dual_abi.h"
#include "anlangc/sha256.h"
#include "anlangc/win_compat.h"

#include <errno.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static const char *const k_anla_members[ANL_ANLA_MEMBER_COUNT] = {
    "module.anlo",
    "module.anh",
    "anla.manifest",
};

#define ANLA_MEMBER_ANLO 0u
#define ANLA_MEMBER_ANH 1u
#define ANLA_MEMBER_MANIFEST 2u

static void anla_err(char *err, size_t cap, const char *fmt, ...) {
  if (err == NULL || cap == 0u) return;
  va_list ap;
  va_start(ap, fmt);
  (void)vsnprintf(err, cap, fmt, ap);
  va_end(ap);
}

static void sha256_hex(const unsigned char *data, size_t len, char out[65]) {
  anl_sha256_ctx ctx;
  anl_sha256_init(&ctx);
  if (len > 0u && data != NULL) anl_sha256_update(&ctx, data, len);
  anl_sha256_final_hex(&ctx, out);
}

static bool hex_equal_ci(const char *a, const char *b) {
  if (a == NULL || b == NULL) return false;
  for (size_t i = 0; i < 64u; ++i) {
    char ca = a[i];
    char cb = b[i];
    if (ca >= 'A' && ca <= 'F') ca = (char)(ca - 'A' + 'a');
    if (cb >= 'A' && cb <= 'F') cb = (char)(cb - 'A' + 'a');
    if (ca != cb) return false;
  }
  return a[64] == '\0' && b[64] == '\0';
}

static bool ident_dot_chars(const char *s, size_t n) {
  if (s == NULL || n == 0u) return false;
  unsigned char c0 = (unsigned char)s[0];
  if (!((c0 >= 'A' && c0 <= 'Z') || (c0 >= 'a' && c0 <= 'z') ||
        c0 == '_')) {
    return false;
  }
  for (size_t i = 1; i < n; ++i) {
    unsigned char c = (unsigned char)s[i];
    if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
          (c >= '0' && c <= '9') || c == '_' || c == '.')) {
      return false;
    }
  }
  return true;
}

static bool valid_field_text(const char *s, size_t n) {
  if (s == NULL || n == 0u) return false;
  for (size_t i = 0; i < n; ++i) {
    unsigned char c = (unsigned char)s[i];
    if (c < 0x21u || c > 0x7eu) return false;
  }
  return true;
}

static bool parse_uint_slice(const char *s, size_t n, size_t *out) {
  if (s == NULL || n == 0u || n > 20u) return false;
  size_t v = 0;
  for (size_t i = 0; i < n; ++i) {
    char c = s[i];
    if (c < '0' || c > '9') return false;
    size_t digit = (size_t)(c - '0');
    if (v > (((size_t)-1) - digit) / 10u) return false;
    v = v * 10u + digit;
  }
  *out = v;
  return true;
}

static bool parse_positive_int_slice(const char *s, size_t n, int *out) {
  size_t v = 0;
  if (!parse_uint_slice(s, n, &v) || v == 0u || v > 2147483647u) return false;
  *out = (int)v;
  return true;
}

static anl_status read_file_limited(const char *path, anl_buf *out, char *err,
                                    size_t errcap) {
  FILE *f = fopen(path, "rb");
  if (f == NULL) {
    anla_err(err, errcap, "cannot read '%s': %s", path, strerror(errno));
    return ANL_ERR_IO;
  }
  unsigned char chunk[8192];
  anl_status st = ANL_OK;
  for (;;) {
    size_t n = fread(chunk, 1u, sizeof chunk, f);
    if (n > 0u) {
      if (out->len > ((size_t)256u << 20) - n ||
          !anl_buf_append(out, chunk, n)) {
        anla_err(err, errcap, "file too large or out of memory: '%s'", path);
        st = ANL_ERR_OOM;
        break;
      }
    }
    if (n < sizeof chunk) {
      if (ferror(f) != 0) {
        anla_err(err, errcap, "cannot read '%s'", path);
        st = ANL_ERR_IO;
      }
      break;
    }
  }
  if (fclose(f) != 0 && st == ANL_OK) {
    anla_err(err, errcap, "cannot close '%s'", path);
    st = ANL_ERR_IO;
  }
  return st;
}

static bool write_file_all(const char *path, const unsigned char *data,
                           size_t len, char *err, size_t errcap) {
  FILE *f = fopen(path, "wb");
  if (f == NULL) {
    anla_err(err, errcap, "cannot write '%s': %s", path, strerror(errno));
    return false;
  }
  bool ok = true;
  if (len > 0u && fwrite(data, 1u, len, f) != len) {
    anla_err(err, errcap, "cannot write '%s'", path);
    ok = false;
  }
  if (fclose(f) != 0 && ok) {
    anla_err(err, errcap, "cannot close '%s'", path);
    ok = false;
  }
  return ok;
}

/* Deterministic ar header: fixed names, mtime 0, uid/gid 0, mode 100644. */
static bool ar_append_member(anl_buf *out, const char *name,
                             const unsigned char *data, size_t size, char *err,
                             size_t errcap) {
  size_t nlen = strlen(name);
  if (nlen == 0u || nlen + 1u > 16u) {
    anla_err(err, errcap, "member name is too long for ar header: %s", name);
    return false;
  }
  char num[32];
  int nn = snprintf(num, sizeof num, "%zu", size);
  if (nn <= 0 || (size_t)nn > 10u) {
    anla_err(err, errcap, "member is too large for ar header: %s", name);
    return false;
  }
  unsigned char hdr[60];
  memset(hdr, ' ', sizeof hdr);
  memcpy(hdr, name, nlen);
  hdr[nlen] = '/';
  hdr[16] = '0';
  hdr[28] = '0';
  hdr[34] = '0';
  memcpy(hdr + 40, "100644", 6u);
  memcpy(hdr + 48, num, (size_t)nn);
  hdr[58] = '`';
  hdr[59] = '\n';
  if (!anl_buf_append(out, hdr, sizeof hdr)) return false;
  if (size > 0u && !anl_buf_append(out, data, size)) return false;
  if ((size & 1u) != 0u && !anl_buf_append_byte(out, (unsigned char)'\n')) {
    return false;
  }
  return true;
}

static bool ar_parse_decimal(const unsigned char *p, size_t width,
                             size_t *out) {
  size_t v = 0;
  bool any = false;
  for (size_t i = 0; i < width; ++i) {
    unsigned char c = p[i];
    if (c == ' ') {
      if (!any) continue;
      for (size_t j = i; j < width; ++j) {
        if (p[j] != ' ') return false;
      }
      break;
    }
    if (c < '0' || c > '9') return false;
    size_t digit = (size_t)(c - '0');
    if (v > (((size_t)-1) - digit) / 10u) return false;
    v = v * 10u + digit;
    any = true;
  }
  if (!any) return false;
  *out = v;
  return true;
}

static bool ar_header_name(const unsigned char *hdr, char out[17]) {
  if (memchr(hdr, '\0', 16u) != NULL) return false;
  size_t len = 16u;
  while (len > 0u && hdr[len - 1u] == ' ') len--;
  if (len > 0u && hdr[len - 1u] == '/') len--;
  memcpy(out, hdr, len);
  out[len] = '\0';
  return len > 0u;
}

static bool safe_member_name(const char *name) {
  size_t n = strlen(name);
  if (n == 0u) return false;
  for (size_t i = 0; i < n; ++i) {
    unsigned char c = (unsigned char)name[i];
    if (c == '/' || c == '\\' || c < 0x20u || c == 0x7fu) return false;
    if (c == '.' && i + 1u < n && name[i + 1u] == '.') return false;
  }
  return true;
}

static int canonical_member_index(const char *name) {
  for (size_t i = 0; i < ANL_ANLA_MEMBER_COUNT; ++i) {
    if (strcmp(name, k_anla_members[i]) == 0) return (int)i;
  }
  return -1;
}

bool anl_anla_has_manifest(const unsigned char *data, size_t len) {
  if (data == NULL || len < 8u || memcmp(data, "!<arch>\n", 8u) != 0) {
    return false;
  }
  size_t pos = 8u;
  while (pos < len) {
    if (len - pos < 60u) return false;
    const unsigned char *hdr = data + pos;
    if (hdr[58] != '`' || hdr[59] != '\n') return false;
    char name[17];
    if (!ar_header_name(hdr, name)) return false;
    if (strcmp(name, k_anla_members[ANLA_MEMBER_MANIFEST]) == 0) return true;
    size_t msize = 0;
    if (!ar_parse_decimal(hdr + 48, 10u, &msize)) return false;
    size_t body = pos + 60u;
    if (msize > len - body) return false;
    size_t advance = msize + (msize & 1u);
    if (advance > len - body) return false;
    pos = body + advance;
  }
  return false;
}

static bool take_prefix(const char *line, size_t len, const char *prefix,
                        const char **rest, size_t *rest_len) {
  size_t plen = strlen(prefix);
  if (len < plen || memcmp(line, prefix, plen) != 0) return false;
  *rest = line + plen;
  *rest_len = len - plen;
  return true;
}

static char *arena_strdup_slice(anl_arena *arena, const char *s, size_t n) {
  return anl_arena_strndup(arena, s, n);
}

static bool parse_entry_line(const char *line, size_t len, const char *name,
                             size_t *size_out, char sha_out[65]) {
  char prefix[64];
  int pn = snprintf(prefix, sizeof prefix, "entry=%s size=", name);
  if (pn <= 0 || (size_t)pn >= sizeof prefix) return false;
  const char *rest = NULL;
  size_t rest_len = 0;
  if (!take_prefix(line, len, prefix, &rest, &rest_len)) return false;
  const char marker[] = " sha256=";
  const size_t mlen = sizeof marker - 1u;
  size_t found = (size_t)-1;
  for (size_t i = 0; i + mlen <= rest_len; ++i) {
    if (memcmp(rest + i, marker, mlen) == 0) {
      if (found != (size_t)-1) return false;
      found = i;
    }
  }
  if (found == (size_t)-1) return false;
  if (!parse_uint_slice(rest, found, size_out)) return false;
  const char *sha = rest + found + mlen;
  size_t sha_len = rest_len - found - mlen;
  if (sha_len != 64u || !anl_dual_hex64(sha, sha_len)) return false;
  memcpy(sha_out, sha, 64u);
  sha_out[64] = '\0';
  return true;
}

static anl_status parse_manifest(anl_arena *arena, const unsigned char *data,
                                 size_t len, anl_anla_info *info, char *err,
                                 size_t errcap) {
  if (memchr(data, '\0', len) != NULL) {
    anla_err(err, errcap, "manifest contains NUL bytes");
    return ANL_ERR_FORMAT;
  }
  const char *text = (const char *)data;
  size_t pos = 0;
  size_t line_no = 0;
  while (pos < len) {
    size_t end = pos;
    while (end < len && text[end] != '\n') end++;
    if (end == len) {
      anla_err(err, errcap, "malformed manifest: missing trailing newline");
      return ANL_ERR_FORMAT;
    }
    const char *line = text + pos;
    size_t llen = end - pos;
    pos = end + 1u;
    line_no += 1u;
    const char *rest = NULL;
    size_t rest_len = 0;
    switch (line_no) {
      case 1u: {
        if (!take_prefix(line, llen, "anla-manifest ", &rest, &rest_len)) {
          anla_err(err, errcap, "invalid anla manifest header");
          return ANL_ERR_FORMAT;
        }
        int version = 0;
        if (!parse_positive_int_slice(rest, rest_len, &version)) {
          anla_err(err, errcap, "invalid anla manifest version");
          return ANL_ERR_FORMAT;
        }
        if (version != ANL_ANLA_MANIFEST_VERSION) {
          anla_err(err, errcap, "unsupported anla manifest version %d", version);
          return ANL_ERR_FORMAT;
        }
        break;
      }
      case 2u: {
        if (!take_prefix(line, llen, "format=", &rest, &rest_len)) {
          anla_err(err, errcap, "invalid manifest format line");
          return ANL_ERR_FORMAT;
        }
        int fmt = 0;
        if (!parse_positive_int_slice(rest, rest_len, &fmt)) {
          anla_err(err, errcap, "invalid anla archive format version");
          return ANL_ERR_FORMAT;
        }
        if (fmt != ANL_ANLA_FORMAT_VERSION) {
          anla_err(err, errcap, "unsupported anla archive format version %d",
                   fmt);
          return ANL_ERR_FORMAT;
        }
        info->format_version = fmt;
        break;
      }
      case 3u: {
        if (!take_prefix(line, llen, "module=", &rest, &rest_len) ||
            !ident_dot_chars(rest, rest_len)) {
          anla_err(err, errcap, "invalid module id in manifest");
          return ANL_ERR_FORMAT;
        }
        info->module_id = arena_strdup_slice(arena, rest, rest_len);
        if (info->module_id == NULL) return ANL_ERR_OOM;
        break;
      }
      case 4u: {
        if (!take_prefix(line, llen, "abi=", &rest, &rest_len) ||
            !parse_positive_int_slice(rest, rest_len, &info->abi_version)) {
          anla_err(err, errcap, "invalid abi field in manifest");
          return ANL_ERR_FORMAT;
        }
        break;
      }
      case 5u: {
        if (!take_prefix(line, llen, "layout=", &rest, &rest_len) ||
            !parse_positive_int_slice(rest, rest_len, &info->layout_version)) {
          anla_err(err, errcap, "invalid layout field in manifest");
          return ANL_ERR_FORMAT;
        }
        break;
      }
      case 6u: {
        if (!take_prefix(line, llen, "target=", &rest, &rest_len) ||
            !valid_field_text(rest, rest_len)) {
          anla_err(err, errcap, "invalid target field in manifest");
          return ANL_ERR_FORMAT;
        }
        info->target = arena_strdup_slice(arena, rest, rest_len);
        if (info->target == NULL) return ANL_ERR_OOM;
        break;
      }
      case 7u: {
        if (!take_prefix(line, llen, "compiler=", &rest, &rest_len) ||
            !valid_field_text(rest, rest_len)) {
          anla_err(err, errcap, "invalid compiler field in manifest");
          return ANL_ERR_FORMAT;
        }
        info->compiler = arena_strdup_slice(arena, rest, rest_len);
        if (info->compiler == NULL) return ANL_ERR_OOM;
        break;
      }
      case 8u: {
        if (!take_prefix(line, llen, "contract=", &rest, &rest_len) ||
            rest_len != 64u || !anl_dual_hex64(rest, rest_len)) {
          anla_err(err, errcap, "invalid contract hash in manifest");
          return ANL_ERR_FORMAT;
        }
        info->contract_hash = arena_strdup_slice(arena, rest, rest_len);
        if (info->contract_hash == NULL) return ANL_ERR_OOM;
        break;
      }
      case 9u: {
        if (!take_prefix(line, llen, "codegen=", &rest, &rest_len) ||
            rest_len != 64u || !anl_dual_hex64(rest, rest_len)) {
          anla_err(err, errcap, "invalid codegen hash in manifest");
          return ANL_ERR_FORMAT;
        }
        info->codegen_hash = arena_strdup_slice(arena, rest, rest_len);
        if (info->codegen_hash == NULL) return ANL_ERR_OOM;
        break;
      }
      case 10u:
      case 11u: {
        size_t midx = line_no == 10u ? ANLA_MEMBER_ANLO : ANLA_MEMBER_ANH;
        size_t msize = 0;
        char msha[65];
        if (!parse_entry_line(line, llen, k_anla_members[midx], &msize, msha)) {
          anla_err(err, errcap, "invalid manifest entry line %zu", line_no);
          return ANL_ERR_FORMAT;
        }
        if (msize != info->members[midx].size) {
          anla_err(err, errcap, "manifest size mismatch for %s",
                   k_anla_members[midx]);
          return ANL_ERR_FORMAT;
        }
        if (!hex_equal_ci(msha, info->members[midx].sha256)) {
          anla_err(err, errcap, "checksum mismatch for %s",
                   k_anla_members[midx]);
          return ANL_ERR_FORMAT;
        }
        break;
      }
      default:
        anla_err(err, errcap, "unexpected extra manifest line %zu", line_no);
        return ANL_ERR_FORMAT;
    }
  }
  if (line_no != 11u) {
    anla_err(err, errcap, "malformed manifest: truncated after %zu lines",
             line_no);
    return ANL_ERR_FORMAT;
  }
  if (info->module_id == NULL || info->target == NULL ||
      info->compiler == NULL || info->contract_hash == NULL ||
      info->codegen_hash == NULL || info->abi_version <= 0 ||
      info->layout_version <= 0) {
    anla_err(err, errcap, "manifest is missing required fields");
    return ANL_ERR_FORMAT;
  }
  return ANL_OK;
}

static bool meta_core_match(const anl_dual_meta *manifest,
                            const anl_dual_meta *other, const char *other_name,
                            char *err, size_t errcap) {
  if (manifest->module_id == NULL || other->module_id == NULL ||
      strcmp(manifest->module_id, other->module_id) != 0) {
    anla_err(err, errcap, "manifest module id mismatch: %s is %s",
             other_name, other->module_id != NULL ? other->module_id
                                                  : "<missing>");
    return false;
  }
  if (manifest->abi_version != other->abi_version ||
      manifest->layout_version != other->layout_version) {
    anla_err(err, errcap, "manifest ABI/layout mismatch: %s", other_name);
    return false;
  }
  if (manifest->target == NULL || other->target == NULL ||
      strcmp(manifest->target, other->target) != 0) {
    anla_err(err, errcap, "manifest target mismatch: %s is %s", other_name,
             other->target != NULL ? other->target : "<missing>");
    return false;
  }
  if (manifest->compiler == NULL || other->compiler == NULL ||
      strcmp(manifest->compiler, other->compiler) != 0) {
    anla_err(err, errcap, "manifest compiler mismatch: %s is %s", other_name,
             other->compiler != NULL ? other->compiler : "<missing>");
    return false;
  }
  if (!hex_equal_ci(manifest->contract_hash, other->contract_hash)) {
    anla_err(err, errcap, "manifest contract hash mismatch: %s", other_name);
    return false;
  }
  if (!hex_equal_ci(manifest->codegen_hash, other->codegen_hash)) {
    anla_err(err, errcap, "manifest codegen hash mismatch: %s", other_name);
    return false;
  }
  return true;
}

static anl_status verify_dual_parts(anl_arena *arena,
                                    const anl_dual_meta *manifest_meta,
                                    const unsigned char *anlo, size_t anlo_len,
                                    const unsigned char *anh, size_t anh_len,
                                    char *err, size_t errcap) {
  anl_dual_interface iface;
  memset(&iface, 0, sizeof iface);
  anl_status st = anl_dual_interface_parse(arena, (const char *)anh, anh_len,
                                           &iface, err, errcap);
  if (st != ANL_OK) return st;
  st = anl_dual_meta_compatible(&iface.meta, err, errcap);
  if (st != ANL_OK) return st;
  anl_dual_meta binmeta;
  memset(&binmeta, 0, sizeof binmeta);
  st = anl_dual_parse_object_meta(arena, anlo, anlo_len, &binmeta, err, errcap);
  if (st != ANL_OK) return st;
  st = anl_dual_meta_compatible(&binmeta, err, errcap);
  if (st != ANL_OK) return st;
  st = anl_dual_meta_match(&iface.meta, &binmeta, err, errcap);
  if (st != ANL_OK) return st;
  if (manifest_meta != NULL) {
    if (!meta_core_match(manifest_meta, &iface.meta, "interface", err, errcap) ||
        !meta_core_match(manifest_meta, &binmeta, "object", err, errcap)) {
      return ANL_ERR_CHECK;
    }
  }
  return ANL_OK;
}

anl_status anl_anla_verify_bytes(anl_arena *arena, const unsigned char *data,
                                 size_t len, anl_anla_info *out, char *err,
                                 size_t errcap) {
  if (arena == NULL || data == NULL || out == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  memset(out, 0, sizeof *out);
  out->format_version = 0;
  out->member_count = ANL_ANLA_MEMBER_COUNT;
  for (size_t i = 0; i < ANL_ANLA_MEMBER_COUNT; ++i) {
    out->members[i].name = k_anla_members[i];
    out->members[i].data = NULL;
    out->members[i].size = 0;
    out->members[i].sha256[0] = '\0';
  }
  if (len < 8u || memcmp(data, "!<arch>\n", 8u) != 0) {
    anla_err(err, errcap, "not an ar archive");
    return ANL_ERR_FORMAT;
  }
  size_t pos = 8u;
  size_t member_idx = 0;
  bool seen[ANL_ANLA_MEMBER_COUNT] = {false, false, false};
  while (pos < len) {
    if (len - pos < 60u) {
      anla_err(err, errcap, "truncated ar member header");
      return ANL_ERR_FORMAT;
    }
    const unsigned char *hdr = data + pos;
    if (hdr[58] != '`' || hdr[59] != '\n') {
      anla_err(err, errcap, "invalid ar member header");
      return ANL_ERR_FORMAT;
    }
    char name[17];
    if (!ar_header_name(hdr, name)) {
      anla_err(err, errcap, "invalid ar member name");
      return ANL_ERR_FORMAT;
    }
    if (!safe_member_name(name)) {
      anla_err(err, errcap, "unsafe archive member path: %s", name);
      return ANL_ERR_FORMAT;
    }
    int cidx = canonical_member_index(name);
    if (cidx < 0) {
      anla_err(err, errcap, "unexpected archive member: %s", name);
      return ANL_ERR_FORMAT;
    }
    if (seen[cidx]) {
      anla_err(err, errcap, "duplicate archive member: %s", name);
      return ANL_ERR_FORMAT;
    }
    if ((size_t)cidx != member_idx) {
      anla_err(err, errcap, "archive members out of order: got %s", name);
      return ANL_ERR_FORMAT;
    }
    size_t msize = 0;
    if (!ar_parse_decimal(hdr + 48, 10u, &msize)) {
      anla_err(err, errcap, "invalid ar member size for %s", name);
      return ANL_ERR_FORMAT;
    }
    size_t body = pos + 60u;
    if (msize > len - body) {
      anla_err(err, errcap, "truncated ar member %s", name);
      return ANL_ERR_FORMAT;
    }
    if ((msize & 1u) != 0u) {
      if (msize + 1u > len - body) {
        anla_err(err, errcap, "truncated ar member padding for %s", name);
        return ANL_ERR_FORMAT;
      }
      if (data[body + msize] != '\n') {
        anla_err(err, errcap, "invalid ar member padding for %s", name);
        return ANL_ERR_FORMAT;
      }
    }
    anl_anla_member *m = &out->members[cidx];
    m->data = data + body;
    m->size = msize;
    sha256_hex(m->data, m->size, m->sha256);
    seen[cidx] = true;
    member_idx += 1u;
    pos = body + msize + (msize & 1u);
  }
  if (member_idx < ANL_ANLA_MEMBER_COUNT) {
    if (!seen[ANLA_MEMBER_ANLO]) {
      anla_err(err, errcap, "archive missing member %s",
               k_anla_members[ANLA_MEMBER_ANLO]);
    } else if (!seen[ANLA_MEMBER_ANH]) {
      anla_err(err, errcap, "archive missing member %s",
               k_anla_members[ANLA_MEMBER_ANH]);
    } else {
      anla_err(err, errcap, "archive missing manifest member %s",
               k_anla_members[ANLA_MEMBER_MANIFEST]);
    }
    return ANL_ERR_FORMAT;
  }
  sha256_hex(data, len, out->archive_sha256);
  anl_status st = parse_manifest(arena, out->members[ANLA_MEMBER_MANIFEST].data,
                                 out->members[ANLA_MEMBER_MANIFEST].size, out,
                                 err, errcap);
  if (st != ANL_OK) return st;
  anl_dual_meta manifest_meta;
  memset(&manifest_meta, 0, sizeof manifest_meta);
  manifest_meta.module_id = out->module_id;
  manifest_meta.abi_version = out->abi_version;
  manifest_meta.layout_version = out->layout_version;
  manifest_meta.target = out->target;
  manifest_meta.compiler = out->compiler;
  manifest_meta.contract_hash = out->contract_hash;
  manifest_meta.codegen_hash = out->codegen_hash;
  st = anl_dual_meta_compatible(&manifest_meta, err, errcap);
  if (st != ANL_OK) return st;
  return verify_dual_parts(arena, &manifest_meta,
                           out->members[ANLA_MEMBER_ANLO].data,
                           out->members[ANLA_MEMBER_ANLO].size,
                           out->members[ANLA_MEMBER_ANH].data,
                           out->members[ANLA_MEMBER_ANH].size, err, errcap);
}

static bool buf_printf(anl_buf *out, char *err, size_t errcap,
                       const char *fmt, ...) {
  char tmp[4096];
  va_list ap;
  va_start(ap, fmt);
  int n = vsnprintf(tmp, sizeof tmp, fmt, ap);
  va_end(ap);
  if (n <= 0 || (size_t)n >= sizeof tmp) {
    anla_err(err, errcap, "manifest line is too long");
    return false;
  }
  if (!anl_buf_append(out, tmp, (size_t)n)) {
    anla_err(err, errcap, "out of memory");
    return false;
  }
  return true;
}

anl_status anl_anla_create_file(anl_arena *arena, const char *anlo_path,
                                const char *anh_path, const char *out_path,
                                anl_anla_info *out_info, char *err,
                                size_t errcap) {
  if (arena == NULL || anlo_path == NULL || anh_path == NULL ||
      out_path == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  anl_buf anlo;
  anl_buf anh;
  anl_buf manifest;
  anl_buf archive;
  anl_buf_init(&anlo);
  anl_buf_init(&anh);
  anl_buf_init(&manifest);
  anl_buf_init(&archive);
  anl_status st = read_file_limited(anlo_path, &anlo, err, errcap);
  if (st == ANL_OK) st = read_file_limited(anh_path, &anh, err, errcap);
  if (st == ANL_OK) {
    st = verify_dual_parts(arena, NULL,
                           anlo.data != NULL ? anlo.data
                                             : (const unsigned char *)"",
                           anlo.len,
                           anh.data != NULL ? anh.data
                                            : (const unsigned char *)"",
                           anh.len, err, errcap);
  }
  if (st != ANL_OK) goto done;
  anl_dual_interface iface;
  memset(&iface, 0, sizeof iface);
  st = anl_dual_interface_parse(arena,
                                anh.data != NULL ? (const char *)anh.data : "",
                                anh.len, &iface, err, errcap);
  if (st != ANL_OK) goto done;
  const anl_dual_meta *meta = &iface.meta;
  char anlo_sha[65];
  char anh_sha[65];
  sha256_hex(anlo.data, anlo.len, anlo_sha);
  sha256_hex(anh.data, anh.len, anh_sha);
  bool ok = buf_printf(&manifest, err, errcap, "anla-manifest %d\n",
                       ANL_ANLA_MANIFEST_VERSION) &&
            buf_printf(&manifest, err, errcap, "format=%d\n",
                       ANL_ANLA_FORMAT_VERSION) &&
            buf_printf(&manifest, err, errcap, "module=%s\n",
                       meta->module_id) &&
            buf_printf(&manifest, err, errcap, "abi=%d\n",
                       meta->abi_version) &&
            buf_printf(&manifest, err, errcap, "layout=%d\n",
                       meta->layout_version) &&
            buf_printf(&manifest, err, errcap, "target=%s\n", meta->target) &&
            buf_printf(&manifest, err, errcap, "compiler=%s\n",
                       meta->compiler) &&
            buf_printf(&manifest, err, errcap, "contract=%s\n",
                       meta->contract_hash) &&
            buf_printf(&manifest, err, errcap, "codegen=%s\n",
                       meta->codegen_hash) &&
            buf_printf(&manifest, err, errcap,
                       "entry=module.anlo size=%zu sha256=%s\n", anlo.len,
                       anlo_sha) &&
            buf_printf(&manifest, err, errcap,
                       "entry=module.anh size=%zu sha256=%s\n", anh.len,
                       anh_sha);
  if (!ok) {
    st = (err != NULL && strstr(err, "too long") != NULL) ? ANL_ERR_FORMAT
                                                          : ANL_ERR_OOM;
    goto done;
  }
  if (!anl_buf_append(&archive, "!<arch>\n", 8u) ||
      !ar_append_member(&archive, k_anla_members[ANLA_MEMBER_ANLO],
                        anlo.data, anlo.len, err, errcap) ||
      !ar_append_member(&archive, k_anla_members[ANLA_MEMBER_ANH], anh.data,
                        anh.len, err, errcap) ||
      !ar_append_member(&archive, k_anla_members[ANLA_MEMBER_MANIFEST],
                        manifest.data, manifest.len, err, errcap)) {
    if (err != NULL && err[0] == '\0') anla_err(err, errcap, "out of memory");
    st = (err != NULL && strstr(err, "too long") != NULL) ||
                 (err != NULL && strstr(err, "too large") != NULL)
             ? ANL_ERR_FORMAT
             : ANL_ERR_OOM;
    goto done;
  }
  anl_anla_info info;
  st = anl_anla_verify_bytes(arena, archive.data, archive.len, &info, err,
                             errcap);
  if (st != ANL_OK) goto done;
  if (!write_file_all(out_path, archive.data, archive.len, err, errcap)) {
    st = ANL_ERR_IO;
    goto done;
  }
  if (out_info != NULL) {
    *out_info = info;
    for (size_t i = 0; i < ANL_ANLA_MEMBER_COUNT; ++i) {
      out_info->members[i].data = NULL;
    }
  }
  st = ANL_OK;
done:
  anl_buf_free(&archive);
  anl_buf_free(&manifest);
  anl_buf_free(&anh);
  anl_buf_free(&anlo);
  return st;
}

anl_status anl_anla_read_file(anl_arena *arena, const char *archive_path,
                              anl_buf *raw, anl_anla_info *out_info,
                              char *err, size_t errcap) {
  if (arena == NULL || archive_path == NULL || raw == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  anl_buf_init(raw);
  anl_status st = read_file_limited(archive_path, raw, err, errcap);
  if (st != ANL_OK) {
    anl_buf_free(raw);
    return st;
  }
  st = anl_anla_verify_bytes(
      arena, raw->data != NULL ? raw->data : (const unsigned char *)"",
      raw->len, out_info, err, errcap);
  if (st != ANL_OK) {
    anl_buf_free(raw);
    return st;
  }
  return ANL_OK;
}

static bool ensure_extract_dir(const char *out_dir, char *err, size_t errcap) {
  struct stat st;
  if (lstat(out_dir, &st) == 0) {
    if (S_ISLNK(st.st_mode) || !S_ISDIR(st.st_mode)) {
      anla_err(err, errcap, "extract target is not a directory: %s", out_dir);
      return false;
    }
    return true;
  }
  if (errno != ENOENT) {
    anla_err(err, errcap, "cannot stat '%s': %s", out_dir, strerror(errno));
    return false;
  }
  if (mkdir(out_dir, 0755) != 0) {
    anla_err(err, errcap, "cannot create directory '%s': %s", out_dir,
             strerror(errno));
    return false;
  }
  return true;
}

anl_status anl_anla_extract_file(anl_arena *arena, const char *archive_path,
                                 const char *out_dir, anl_anla_info *out_info,
                                 char *err, size_t errcap) {
  if (arena == NULL || archive_path == NULL || out_dir == NULL ||
      out_dir[0] == '\0') {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  anl_buf raw;
  anl_anla_info info;
  anl_status st = anl_anla_read_file(arena, archive_path, &raw, &info, err,
                                     errcap);
  if (st != ANL_OK) return st;
  if (!ensure_extract_dir(out_dir, err, errcap)) {
    anl_buf_free(&raw);
    return ANL_ERR_IO;
  }
  for (size_t i = 0; i < ANL_ANLA_MEMBER_COUNT; ++i) {
    const char *name = info.members[i].name;
    if (!safe_member_name(name)) {
      anla_err(err, errcap, "unsafe archive member path: %s", name);
      anl_buf_free(&raw);
      return ANL_ERR_FORMAT;
    }
    size_t dlen = strlen(out_dir);
    bool slash = out_dir[dlen - 1u] == '/';
    char path[4096];
    int n = snprintf(path, sizeof path, slash ? "%s%s" : "%s/%s", out_dir,
                     name);
    if (n <= 0 || (size_t)n >= sizeof path) {
      anla_err(err, errcap, "output path is too long");
      anl_buf_free(&raw);
      return ANL_ERR_IO;
    }
    struct stat stbuf;
    if (lstat(path, &stbuf) == 0 && !S_ISREG(stbuf.st_mode)) {
      anla_err(err, errcap, "refusing to overwrite non-regular path: %s",
               path);
      anl_buf_free(&raw);
      return ANL_ERR_IO;
    }
    if (!write_file_all(path, info.members[i].data, info.members[i].size, err,
                        errcap)) {
      anl_buf_free(&raw);
      return ANL_ERR_IO;
    }
  }
  if (out_info != NULL) {
    *out_info = info;
    for (size_t i = 0; i < ANL_ANLA_MEMBER_COUNT; ++i) {
      out_info->members[i].data = NULL;
    }
  }
  anl_buf_free(&raw);
  return ANL_OK;
}
