#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include "anlangc/win_compat.h"
#include "anlangc/repro_manifest.h"
#include "anlangc/sha256.h"

#include <errno.h>
#include <limits.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#ifndef _WIN32
#include <sys/wait.h>
#include <unistd.h>
#endif

static void rm_err(char *err, size_t cap, const char *fmt, ...) {
  if (err == NULL || cap == 0u) return;
  va_list ap;
  va_start(ap, fmt);
  (void)vsnprintf(err, cap, fmt, ap);
  va_end(ap);
}

static bool rm_buf_str(anl_buf *out, const char *s) {
  if (s == NULL) s = "";
  return anl_buf_append(out, s, strlen(s));
}

static bool rm_buf_byte(anl_buf *out, unsigned char c) {
  return anl_buf_append_byte(out, c);
}

static bool rm_json_string(anl_buf *out, const char *s) {
  if (s == NULL) s = "";
  if (!rm_buf_byte(out, (unsigned char)'"')) return false;
  for (const unsigned char *p = (const unsigned char *)s; *p != '\0'; ++p) {
    unsigned char c = *p;
    char esc[8];
    const char *piece = NULL;
    size_t piece_len = 0;
    switch (c) {
    case '"': piece = "\\\""; piece_len = 2u; break;
    case '\\': piece = "\\\\"; piece_len = 2u; break;
    case '\b': piece = "\\b"; piece_len = 2u; break;
    case '\f': piece = "\\f"; piece_len = 2u; break;
    case '\n': piece = "\\n"; piece_len = 2u; break;
    case '\r': piece = "\\r"; piece_len = 2u; break;
    case '\t': piece = "\\t"; piece_len = 2u; break;
    default:
      if (c < 0x20u) {
        (void)snprintf(esc, sizeof esc, "\\u%04x", (unsigned)c);
        piece = esc;
        piece_len = 6u;
      }
      break;
    }
    if (piece != NULL) {
      if (!anl_buf_append(out, piece, piece_len)) return false;
    } else if (!rm_buf_byte(out, c)) {
      return false;
    }
  }
  return rm_buf_byte(out, (unsigned char)'"');
}

static bool rm_hex64_valid(const char *s, size_t len) {
  if (s == NULL || len != 64u) return false;
  for (size_t i = 0; i < len; ++i) {
    char c = s[i];
    if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
  }
  return true;
}

static bool rm_hex64_equal(const char *a, const char *b) {
  if (a == NULL || b == NULL) return false;
  for (size_t i = 0; i < 64u; ++i) {
    if (a[i] == '\0' || b[i] == '\0') return false;
    if (a[i] != b[i]) return false;
  }
  return a[64] == '\0' && b[64] == '\0';
}

static void rm_sha256_buf(const void *data, size_t len, char out_hex[65]) {
  anl_sha256_ctx ctx;
  anl_sha256_init(&ctx);
  if (len > 0u && data != NULL) anl_sha256_update(&ctx, data, len);
  anl_sha256_final_hex(&ctx, out_hex);
}

bool anl_repro_sha256_file(const char *path, char out_hex[65],
                           uint64_t *out_size) {
  if (path == NULL || out_hex == NULL) return false;
  FILE *f = fopen(path, "rb");
  if (f == NULL) return false;
  anl_sha256_ctx ctx;
  anl_sha256_init(&ctx);
  unsigned char chunk[65536];
  uint64_t total = 0u;
  bool ok = true;
  for (;;) {
    size_t n = fread(chunk, 1u, sizeof chunk, f);
    if (n > 0u) {
      anl_sha256_update(&ctx, chunk, n);
      total += (uint64_t)n;
    }
    if (n < sizeof chunk) {
      if (ferror(f) != 0) ok = false;
      break;
    }
  }
  if (fclose(f) != 0) ok = false;
  if (!ok) return false;
  anl_sha256_final_hex(&ctx, out_hex);
  if (out_size != NULL) *out_size = total;
  return true;
}

bool anl_repro_self_path(char *out, size_t cap) {
  if (out == NULL || cap < 2u) return false;
  long n = (long)readlink("/proc/self/exe", out, cap - 1u);
  if (n <= 0) return false;
  size_t len = (size_t)n;
  if (len >= cap) return false;
  out[len] = '\0';
  return true;
}

bool anl_repro_self_sha256(char out_hex[65]) {
  char path[4096];
  if (!anl_repro_self_path(path, sizeof path)) return false;
  return anl_repro_sha256_file(path, out_hex, NULL);
}

#ifdef _WIN32
bool anl_repro_clang_version(const char *clang_path, char *out, size_t cap) {
  if (clang_path == NULL || out == NULL || cap == 0u) return false;
  char cmd[8192];
  int n = snprintf(cmd, sizeof cmd, "\"%s\" --version", clang_path);
  if (n <= 0 || (size_t)n >= sizeof cmd) return false;
  FILE *p = _popen(cmd, "r");
  if (p == NULL) return false;
  char line[1024];
  bool ok = false;
  if (fgets(line, (int)sizeof line, p) != NULL) {
    size_t len = strlen(line);
    while (len > 0u &&
           (line[len - 1u] == '\n' || line[len - 1u] == '\r'))
      line[--len] = '\0';
    while (len > 0u && (line[len - 1u] == ' ' || line[len - 1u] == '\t'))
      line[--len] = '\0';
    if (len > 0u && len + 1u <= cap) {
      memcpy(out, line, len + 1u);
      ok = true;
    }
  }
  int rc = _pclose(p);
  return ok && rc == 0;
}
#else
bool anl_repro_clang_version(const char *clang_path, char *out, size_t cap) {
  if (clang_path == NULL || out == NULL || cap == 0u) return false;
  int fds[2];
  if (pipe(fds) != 0) return false;
  pid_t pid = fork();
  if (pid < 0) {
    close(fds[0]);
    close(fds[1]);
    return false;
  }
  if (pid == 0) {
    close(fds[0]);
    if (dup2(fds[1], STDOUT_FILENO) < 0) _exit(127);
    close(fds[1]);
    execl(clang_path, clang_path, "--version", (char *)NULL);
    execlp(clang_path, clang_path, "--version", (char *)NULL);
    _exit(127);
  }
  close(fds[1]);
  char line[512];
  size_t got = 0u;
  bool line_done = false;
  bool failed = false;
  for (;;) {
    unsigned char chunk[256];
    ssize_t n = read(fds[0], chunk, sizeof chunk);
    if (n < 0) {
      if (errno == EINTR) continue;
      failed = true;
      break;
    }
    if (n == 0) break;
    if (!line_done) {
      for (ssize_t i = 0; i < n; ++i) {
        unsigned char c = chunk[i];
        if (c == '\n' || c == '\r') {
          line_done = true;
          break;
        }
        if (got + 1u < sizeof line) line[got++] = (char)c;
      }
    }
  }
  close(fds[0]);
  int status = 0;
  bool waited = false;
  for (;;) {
    pid_t w = waitpid(pid, &status, 0);
    if (w == pid) {
      waited = true;
      break;
    }
    if (w < 0 && errno == EINTR) continue;
    break;
  }
  if (failed || !waited || !WIFEXITED(status) || WEXITSTATUS(status) != 0)
    return false;
  while (got > 0u && (line[got - 1u] == ' ' || line[got - 1u] == '\t'))
    got--;
  if (got == 0u || got + 1u > cap) return false;
  memcpy(out, line, got);
  out[got] = '\0';
  return true;
}
#endif

/* --- ELF64 debug section scan ------------------------------------------ */

static uint16_t rm_rd16(const unsigned char *p, bool be) {
  if (be) return (uint16_t)(((uint16_t)p[0] << 8) | (uint16_t)p[1]);
  return (uint16_t)(((uint16_t)p[1] << 8) | (uint16_t)p[0]);
}

static uint32_t rm_rd32(const unsigned char *p, bool be) {
  if (be) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) | (uint32_t)p[3];
  }
  return ((uint32_t)p[3] << 24) | ((uint32_t)p[2] << 16) |
         ((uint32_t)p[1] << 8) | (uint32_t)p[0];
}

static uint64_t rm_rd64le(const unsigned char *p, bool be) {
  if (be) {
    uint64_t v = 0u;
    for (size_t i = 0; i < 8u; ++i) v = (v << 8) | (uint64_t)p[i];
    return v;
  }
  uint64_t v = 0u;
  for (size_t i = 0; i < 8u; ++i) v |= (uint64_t)p[i] << (8u * i);
  return v;
}

static bool rm_seek(FILE *f, uint64_t off) {
#ifdef _WIN32
  if (off > (uint64_t)INT64_MAX) return false;
  return _fseeki64(f, (__int64)off, SEEK_SET) == 0;
#else
  if (off > (uint64_t)LONG_MAX) return false;
  return fseek(f, (long)off, SEEK_SET) == 0;
#endif
}

static bool rm_read_at(FILE *f, uint64_t off, void *buf, size_t n) {
  if (!rm_seek(f, off)) return false;
  return fread(buf, 1u, n, f) == n;
}

static bool rm_section_name_is_debug(const char *tab, uint64_t tab_size,
                                     uint32_t off) {
  if ((uint64_t)off >= tab_size) return false;
  uint64_t max = tab_size - (uint64_t)off;
  const char *s = tab + off;
  size_t n = 0u;
  while ((uint64_t)n < max && s[n] != '\0') n++;
  if (n >= 6u && memcmp(s, ".debug", 6u) == 0) return true;
  if (n >= 7u && memcmp(s, ".zdebug", 7u) == 0) return true;
  if (n == 10u && memcmp(s, ".gdb_index", 10u) == 0) return true;
  return false;
}

anl_repro_debug_scan anl_repro_file_debug_scan(const char *path) {
  if (path == NULL) return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
  struct stat st;
  if (stat(path, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size < 64)
    return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
  uint64_t file_size = (uint64_t)st.st_size;
  FILE *f = fopen(path, "rb");
  if (f == NULL) return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
  unsigned char ehdr[64];
  if (fread(ehdr, 1u, sizeof ehdr, f) != sizeof ehdr) {
    fclose(f);
    return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
  }
  if (ehdr[0] != 0x7fu || ehdr[1] != 'E' || ehdr[2] != 'L' || ehdr[3] != 'F') {
    fclose(f);
    return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
  }
  if (ehdr[4] != 2u) {
    fclose(f);
    return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
  }
  bool be = false;
  if (ehdr[5] == 1u) be = false;
  else if (ehdr[5] == 2u) be = true;
  else {
    fclose(f);
    return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
  }
  uint64_t shoff = rm_rd64le(ehdr + 40, be);
  uint16_t shentsize = rm_rd16(ehdr + 58, be);
  uint32_t shnum = rm_rd16(ehdr + 60, be);
  uint32_t shstrndx = rm_rd16(ehdr + 62, be);
  if (shentsize < 64u || shoff >= file_size) {
    fclose(f);
    return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
  }
  unsigned char sh0[64];
  if (shnum == 0u || shstrndx == 0xffffu) {
    if (!rm_read_at(f, shoff, sh0, sizeof sh0)) {
      fclose(f);
      return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
    }
    if (shnum == 0u) {
      uint64_t n = rm_rd64le(sh0 + 32, be);
      if (n == 0u || n > 65535u) {
        fclose(f);
        return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
      }
      shnum = (uint32_t)n;
    }
    if (shstrndx == 0xffffu) shstrndx = rm_rd32(sh0 + 40, be);
  }
  if (shnum == 0u || shnum > 65535u || shstrndx >= shnum) {
    fclose(f);
    return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
  }
  uint64_t table_bytes = (uint64_t)shnum * (uint64_t)shentsize;
  if (table_bytes > file_size - shoff) {
    fclose(f);
    return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
  }
  unsigned char shstr[64];
  uint64_t str_hdr_off = shoff + (uint64_t)shstrndx * (uint64_t)shentsize;
  if (!rm_read_at(f, str_hdr_off, shstr, sizeof shstr)) {
    fclose(f);
    return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
  }
  uint64_t str_off = rm_rd64le(shstr + 24, be);
  uint64_t str_size = rm_rd64le(shstr + 32, be);
  if (str_size == 0u || str_size > (64u * 1024u * 1024u) ||
      str_off > file_size || str_size > file_size - str_off ||
      str_size > (uint64_t)SIZE_MAX) {
    fclose(f);
    return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
  }
  char *strtab = (char *)malloc((size_t)str_size);
  if (strtab == NULL) {
    fclose(f);
    return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
  }
  if (!rm_read_at(f, str_off, strtab, (size_t)str_size)) {
    free(strtab);
    fclose(f);
    return ANL_REPRO_DEBUG_SCAN_UNKNOWN;
  }
  bool present = false;
  for (uint32_t i = 1u; i < shnum; ++i) {
    unsigned char sh[64];
    uint64_t off = shoff + (uint64_t)i * (uint64_t)shentsize;
    if (!rm_read_at(f, off, sh, sizeof sh)) break;
    uint32_t name_off = rm_rd32(sh, be);
    if (rm_section_name_is_debug(strtab, str_size, name_off)) {
      present = true;
      break;
    }
  }
  free(strtab);
  fclose(f);
  return present ? ANL_REPRO_DEBUG_SCAN_PRESENT : ANL_REPRO_DEBUG_SCAN_NONE;
}

/* --- canonical manifest rendering -------------------------------------- */

static bool rm_render_source_files(anl_buf *out,
                                    const anl_repro_manifest *m,
                                    bool include_paths) {
  for (size_t i = 0; i < m->source_file_count; ++i) {
    const anl_repro_source_file *f = &m->source_files[i];
    if (i > 0u && !rm_buf_byte(out, (unsigned char)',')) return false;
    if (!rm_buf_str(out, "{\"path\":") ||
        !rm_json_string(out, include_paths ? f->path : "") ||
        !rm_buf_str(out, ",\"sha256\":") ||
        !rm_json_string(out, f->sha256) ||
        !rm_buf_byte(out, (unsigned char)'}')) {
      return false;
    }
  }
  return rm_buf_byte(out, (unsigned char)']');
}

static bool rm_render_payload(anl_buf *out, const anl_repro_manifest *m,
                              bool include_paths) {
  char num[64];
  const char *source_path = include_paths ? m->source_path : "";
  const char *clang_path = include_paths ? m->clang_path : "";
  const char *artifact_path = include_paths ? m->artifact_path : "";
  int n = snprintf(num, sizeof num, "%d", m->schema_version);
  if (n <= 0 || (size_t)n >= sizeof num) return false;
  if (!rm_buf_str(out, "{\"schema\":") ||
      !rm_json_string(out, m->schema ? m->schema : "") ||
      !rm_buf_str(out, ",\"schema_version\":") || !rm_buf_str(out, num) ||
      !rm_buf_str(out, ",\"compiler\":{\"name\":") ||
      !rm_json_string(out, m->compiler_name) ||
      !rm_buf_str(out, ",\"version\":") ||
      !rm_json_string(out, m->compiler_version) ||
      !rm_buf_str(out, ",\"sha256\":") ||
      !rm_json_string(out, m->compiler_sha256) ||
      !rm_buf_str(out, "},\"source\":{\"path\":") ||
      !rm_json_string(out, source_path) ||
      !rm_buf_str(out, ",\"entry_sha256\":") ||
      !rm_json_string(out, m->source_entry_sha256) ||
      !rm_buf_str(out, ",\"expanded_sha256\":") ||
      !rm_json_string(out, m->source_expanded_sha256) ||
      !rm_buf_str(out, ",\"files\":[") ||
      !rm_render_source_files(out, m, include_paths)) {
    return false;
  }
  if (!rm_buf_str(out, "},\"target\":{\"triple\":") ||
      !rm_json_string(out, m->target_triple) ||
      !rm_buf_str(out, ",\"datalayout\":") ||
      !rm_json_string(out, m->target_datalayout) ||
      !rm_buf_str(out, "},\"mode\":{\"optimization\":") ||
      !rm_json_string(out, m->optimization) ||
      !rm_buf_str(out, ",\"debug\":") ||
      !rm_buf_str(out, m->debug ? "true" : "false") ||
      !rm_buf_str(out, ",\"debug_info\":") ||
      !rm_buf_str(out, m->debug_info ? "true" : "false") ||
      !rm_buf_str(out, ",\"cpu\":") ||
      !rm_json_string(out, m->cpu) ||
      !rm_buf_str(out, ",\"kind\":") || !rm_json_string(out, m->kind) ||
      !rm_buf_str(out, "},\"toolchain\":{\"clang\":{\"path\":") ||
      !rm_json_string(out, clang_path) ||
      !rm_buf_str(out, ",\"sha256\":") ||
      !rm_json_string(out, m->clang_sha256) ||
      !rm_buf_str(out, ",\"version\":") ||
      !rm_json_string(out, m->clang_version) ||
      !rm_buf_str(out, "}},\"artifact\":{\"path\":") ||
      !rm_json_string(out, artifact_path) ||
      !rm_buf_str(out, ",\"sha256\":") ||
      !rm_json_string(out, m->artifact_sha256)) {
    return false;
  }
  n = snprintf(num, sizeof num, "%llu",
               (unsigned long long)m->artifact_size);
  if (n <= 0 || (size_t)n >= sizeof num) return false;
  if (!rm_buf_str(out, ",\"size\":") || !rm_buf_str(out, num) ||
      !rm_buf_str(out, "}}")) {
    return false;
  }
  return true;
}

bool anl_repro_manifest_render(anl_repro_manifest *m, anl_buf *out) {
  if (m == NULL || out == NULL) return false;
  anl_buf neutral;
  anl_buf_init(&neutral);
  if (!rm_render_payload(&neutral, m, false)) {
    anl_buf_free(&neutral);
    return false;
  }
  char digest[65];
  rm_sha256_buf(neutral.data,
                neutral.len > 0u ? neutral.len : 0u, digest);
  anl_buf_free(&neutral);
  memcpy(m->manifest_sha256, digest, 65u);

  anl_buf full;
  anl_buf_init(&full);
  if (!rm_render_payload(&full, m, true)) {
    anl_buf_free(&full);
    return false;
  }
  /* full is a complete canonical JSON object ending with the root '}'. */
  if (full.len == 0u || full.data[full.len - 1u] != (unsigned char)'}') {
    anl_buf_free(&full);
    return false;
  }
  if (!anl_buf_append(out, full.data, full.len - 1u) ||
      !rm_buf_str(out, ",\"manifest_sha256\":") ||
      !rm_json_string(out, m->manifest_sha256) ||
      !rm_buf_str(out, "}\n")) {
    anl_buf_free(&full);
    return false;
  }
  anl_buf_free(&full);
  return true;
}

/* --- strict JSON parser ------------------------------------------------ */

typedef enum rm_json_type {
  RM_JSON_NULL = 0,
  RM_JSON_BOOL,
  RM_JSON_NUM,
  RM_JSON_STR,
  RM_JSON_ARR,
  RM_JSON_OBJ
} rm_json_type;

typedef struct rm_json_value rm_json_value;

typedef struct rm_json_member {
  char *key;
  size_t key_len;
  rm_json_value *value;
} rm_json_member;

struct rm_json_value {
  rm_json_type type;
  bool b;
  uint64_t num;
  char *str;
  size_t str_len;
  rm_json_value **items;
  size_t len;
  rm_json_member *members;
  size_t mlen;
};

typedef struct rm_json_parser {
  const char *s;
  size_t len;
  size_t pos;
  int depth;
  const char *err;
} rm_json_parser;

static void rm_parse_fail(rm_json_parser *p, const char *msg) {
  if (p->err == NULL) p->err = msg;
}

static void rm_parse_ws(rm_json_parser *p) {
  while (p->pos < p->len) {
    char c = p->s[p->pos];
    if (c == ' ' || c == '\t' || c == '\n' || c == '\r') p->pos++;
    else break;
  }
}

static bool rm_parse_hex4(rm_json_parser *p, unsigned *out) {
  if (p->pos + 4u > p->len) return false;
  unsigned v = 0u;
  for (size_t i = 0; i < 4u; ++i) {
    char c = p->s[p->pos + i];
    unsigned d;
    if (c >= '0' && c <= '9') d = (unsigned)(c - '0');
    else if (c >= 'a' && c <= 'f') d = (unsigned)(c - 'a' + 10);
    else if (c >= 'A' && c <= 'F') d = (unsigned)(c - 'A' + 10);
    else return false;
    v = (v << 4) | d;
  }
  p->pos += 4u;
  *out = v;
  return true;
}

static bool rm_append_utf8(anl_buf *b, unsigned cp) {
  unsigned char bytes[4];
  size_t n = 0u;
  if (cp <= 0x7fu) {
    bytes[0] = (unsigned char)cp;
    n = 1u;
  } else if (cp <= 0x7ffu) {
    bytes[0] = (unsigned char)(0xc0u | (cp >> 6));
    bytes[1] = (unsigned char)(0x80u | (cp & 0x3fu));
    n = 2u;
  } else if (cp <= 0xffffu) {
    bytes[0] = (unsigned char)(0xe0u | (cp >> 12));
    bytes[1] = (unsigned char)(0x80u | ((cp >> 6) & 0x3fu));
    bytes[2] = (unsigned char)(0x80u | (cp & 0x3fu));
    n = 3u;
  } else if (cp <= 0x10ffffu) {
    bytes[0] = (unsigned char)(0xf0u | (cp >> 18));
    bytes[1] = (unsigned char)(0x80u | ((cp >> 12) & 0x3fu));
    bytes[2] = (unsigned char)(0x80u | ((cp >> 6) & 0x3fu));
    bytes[3] = (unsigned char)(0x80u | (cp & 0x3fu));
    n = 4u;
  } else {
    return false;
  }
  return anl_buf_append(b, bytes, n);
}

static char *rm_parse_string(rm_json_parser *p, anl_arena *arena,
                             size_t *out_len) {
  if (p->pos >= p->len || p->s[p->pos] != '"') {
    rm_parse_fail(p, "expected JSON string");
    return NULL;
  }
  p->pos++;
  anl_buf tmp;
  anl_buf_init(&tmp);
  bool closed = false;
  while (p->pos < p->len) {
    unsigned char c = (unsigned char)p->s[p->pos++];
    if (c == '"') {
      closed = true;
      break;
    }
    if (c < 0x20u) {
      rm_parse_fail(p, "control character in JSON string");
      anl_buf_free(&tmp);
      return NULL;
    }
    if (c != '\\') {
      if (!rm_buf_byte(&tmp, c)) {
        rm_parse_fail(p, "out of memory");
        anl_buf_free(&tmp);
        return NULL;
      }
      continue;
    }
    if (p->pos >= p->len) {
      rm_parse_fail(p, "truncated JSON escape");
      anl_buf_free(&tmp);
      return NULL;
    }
    char e = p->s[p->pos++];
    unsigned char out_c = 0u;
    switch (e) {
    case '"': out_c = (unsigned char)'"'; break;
    case '\\': out_c = (unsigned char)'\\'; break;
    case '/': out_c = (unsigned char)'/'; break;
    case 'b': out_c = (unsigned char)'\b'; break;
    case 'f': out_c = (unsigned char)'\f'; break;
    case 'n': out_c = (unsigned char)'\n'; break;
    case 'r': out_c = (unsigned char)'\r'; break;
    case 't': out_c = (unsigned char)'\t'; break;
    case 'u': {
      unsigned cp = 0u;
      if (!rm_parse_hex4(p, &cp)) {
        rm_parse_fail(p, "invalid \\u escape");
        anl_buf_free(&tmp);
        return NULL;
      }
      if (cp >= 0xd800u && cp <= 0xdbffu) {
        if (p->pos + 2u > p->len || p->s[p->pos] != '\\' ||
            p->s[p->pos + 1u] != 'u') {
          rm_parse_fail(p, "unpaired high surrogate in JSON string");
          anl_buf_free(&tmp);
          return NULL;
        }
        p->pos += 2u;
        unsigned lo = 0u;
        if (!rm_parse_hex4(p, &lo) || lo < 0xdc00u || lo > 0xdfffu) {
          rm_parse_fail(p, "invalid low surrogate in JSON string");
          anl_buf_free(&tmp);
          return NULL;
        }
        cp = 0x10000u + ((cp - 0xd800u) << 10) + (lo - 0xdc00u);
      } else if (cp >= 0xdc00u && cp <= 0xdfffu) {
        rm_parse_fail(p, "unpaired low surrogate in JSON string");
        anl_buf_free(&tmp);
        return NULL;
      }
      if (!rm_append_utf8(&tmp, cp)) {
        rm_parse_fail(p, "invalid Unicode code point in JSON string");
        anl_buf_free(&tmp);
        return NULL;
      }
      continue;
    }
    default:
      rm_parse_fail(p, "invalid JSON escape");
      anl_buf_free(&tmp);
      return NULL;
    }
    if (!rm_buf_byte(&tmp, out_c)) {
      rm_parse_fail(p, "out of memory");
      anl_buf_free(&tmp);
      return NULL;
    }
  }
  if (!closed) {
    rm_parse_fail(p, "unterminated JSON string");
    anl_buf_free(&tmp);
    return NULL;
  }
  char *copy = anl_arena_strndup(
      arena, tmp.data != NULL ? (const char *)tmp.data : "", tmp.len);
  if (copy == NULL) {
    rm_parse_fail(p, "out of memory");
    anl_buf_free(&tmp);
    return NULL;
  }
  if (out_len != NULL) *out_len = tmp.len;
  anl_buf_free(&tmp);
  return copy;
}

static rm_json_value *rm_parse_value(rm_json_parser *p, anl_arena *arena);

static rm_json_value *rm_new_value(anl_arena *arena, rm_json_type type) {
  rm_json_value *v =
      (rm_json_value *)anl_arena_alloc(arena, sizeof *v, _Alignof(rm_json_value));
  if (v == NULL) return NULL;
  memset(v, 0, sizeof *v);
  v->type = type;
  return v;
}

static rm_json_value *rm_parse_array(rm_json_parser *p, anl_arena *arena) {
  p->pos++; /* '[' */
  rm_json_value *v = rm_new_value(arena, RM_JSON_ARR);
  if (v == NULL) {
    rm_parse_fail(p, "out of memory");
    return NULL;
  }
  anl_buf items;
  anl_buf_init(&items);
  rm_parse_ws(p);
  if (p->pos < p->len && p->s[p->pos] == ']') {
    p->pos++;
    anl_buf_free(&items);
    return v;
  }
  for (;;) {
    rm_parse_ws(p);
    rm_json_value *item = rm_parse_value(p, arena);
    if (item == NULL) {
      anl_buf_free(&items);
      return NULL;
    }
    if (!anl_buf_append(&items, &item, sizeof item)) {
      rm_parse_fail(p, "out of memory");
      anl_buf_free(&items);
      return NULL;
    }
    rm_parse_ws(p);
    if (p->pos >= p->len) {
      rm_parse_fail(p, "unterminated JSON array");
      anl_buf_free(&items);
      return NULL;
    }
    char c = p->s[p->pos++];
    if (c == ']') break;
    if (c != ',') {
      rm_parse_fail(p, "expected ',' or ']' in JSON array");
      anl_buf_free(&items);
      return NULL;
    }
  }
  size_t count = items.len / sizeof(rm_json_value *);
  v->items = (rm_json_value **)anl_arena_alloc(
      arena, count * sizeof(rm_json_value *), _Alignof(rm_json_value *));
  if (v->items == NULL) {
    rm_parse_fail(p, "out of memory");
    anl_buf_free(&items);
    return NULL;
  }
  if (count > 0u) memcpy(v->items, items.data, count * sizeof(rm_json_value *));
  v->len = count;
  anl_buf_free(&items);
  return v;
}

static rm_json_value *rm_parse_object(rm_json_parser *p, anl_arena *arena) {
  p->pos++; /* '{' */
  rm_json_value *v = rm_new_value(arena, RM_JSON_OBJ);
  if (v == NULL) {
    rm_parse_fail(p, "out of memory");
    return NULL;
  }
  anl_buf members;
  anl_buf_init(&members);
  rm_parse_ws(p);
  if (p->pos < p->len && p->s[p->pos] == '}') {
    p->pos++;
    anl_buf_free(&members);
    return v;
  }
  for (;;) {
    rm_parse_ws(p);
    size_t klen = 0u;
    char *key = rm_parse_string(p, arena, &klen);
    if (key == NULL) {
      anl_buf_free(&members);
      return NULL;
    }
    rm_parse_ws(p);
    if (p->pos >= p->len || p->s[p->pos] != ':') {
      rm_parse_fail(p, "expected ':' after JSON object key");
      anl_buf_free(&members);
      return NULL;
    }
    p->pos++;
    rm_parse_ws(p);
    rm_json_value *val = rm_parse_value(p, arena);
    if (val == NULL) {
      anl_buf_free(&members);
      return NULL;
    }
    size_t existing = members.len / sizeof(rm_json_member);
    const rm_json_member *arr =
        (const rm_json_member *)(const void *)members.data;
    for (size_t i = 0; i < existing; ++i) {
      if (arr[i].key_len == klen && memcmp(arr[i].key, key, klen) == 0) {
        rm_parse_fail(p, "duplicate key in JSON object");
        anl_buf_free(&members);
        return NULL;
      }
    }
    rm_json_member m;
    m.key = key;
    m.key_len = klen;
    m.value = val;
    if (!anl_buf_append(&members, &m, sizeof m)) {
      rm_parse_fail(p, "out of memory");
      anl_buf_free(&members);
      return NULL;
    }
    rm_parse_ws(p);
    if (p->pos >= p->len) {
      rm_parse_fail(p, "unterminated JSON object");
      anl_buf_free(&members);
      return NULL;
    }
    char c = p->s[p->pos++];
    if (c == '}') break;
    if (c != ',') {
      rm_parse_fail(p, "expected ',' or '}' in JSON object");
      anl_buf_free(&members);
      return NULL;
    }
  }
  size_t count = members.len / sizeof(rm_json_member);
  v->members = (rm_json_member *)anl_arena_alloc(
      arena, count * sizeof(rm_json_member), _Alignof(rm_json_member));
  if (v->members == NULL) {
    rm_parse_fail(p, "out of memory");
    anl_buf_free(&members);
    return NULL;
  }
  if (count > 0u) memcpy(v->members, members.data, count * sizeof(rm_json_member));
  v->mlen = count;
  anl_buf_free(&members);
  return v;
}

static rm_json_value *rm_parse_number(rm_json_parser *p, anl_arena *arena) {
  if (p->pos >= p->len) return NULL;
  size_t start = p->pos;
  if (p->s[p->pos] == '-') {
    rm_parse_fail(p, "negative numbers are not valid in this manifest schema");
    return NULL;
  }
  if (p->s[p->pos] < '0' || p->s[p->pos] > '9') {
    rm_parse_fail(p, "invalid JSON number");
    return NULL;
  }
  if (p->s[p->pos] == '0') {
    p->pos++;
    if (p->pos < p->len && p->s[p->pos] >= '0' && p->s[p->pos] <= '9') {
      rm_parse_fail(p, "leading zero in JSON number");
      return NULL;
    }
  } else {
    uint64_t v = 0u;
    while (p->pos < p->len && p->s[p->pos] >= '0' &&
           p->s[p->pos] <= '9') {
      unsigned digit = (unsigned)(p->s[p->pos] - '0');
      if (v > (UINT64_MAX - (uint64_t)digit) / 10u) {
        rm_parse_fail(p, "JSON integer overflow");
        return NULL;
      }
      v = v * 10u + (uint64_t)digit;
      p->pos++;
    }
    if (p->pos == start) {
      rm_parse_fail(p, "invalid JSON number");
      return NULL;
    }
  }
  if (p->pos < p->len) {
    char c = p->s[p->pos];
    if (c == '.' || c == 'e' || c == 'E') {
      rm_parse_fail(p, "non-integer JSON number");
      return NULL;
    }
  }
  uint64_t value = 0u;
  for (size_t i = start; i < p->pos; ++i) {
    value = value * 10u + (uint64_t)(p->s[i] - '0');
  }
  rm_json_value *v = rm_new_value(arena, RM_JSON_NUM);
  if (v == NULL) {
    rm_parse_fail(p, "out of memory");
    return NULL;
  }
  v->num = value;
  return v;
}

static rm_json_value *rm_parse_value(rm_json_parser *p, anl_arena *arena) {
  rm_parse_ws(p);
  if (p->pos >= p->len) {
    rm_parse_fail(p, "unexpected end of JSON");
    return NULL;
  }
  char c = p->s[p->pos];
  if (c == '{' || c == '[') {
    if (p->depth >= 16) {
      rm_parse_fail(p, "JSON nesting too deep");
      return NULL;
    }
    p->depth++;
    rm_json_value *v =
        c == '{' ? rm_parse_object(p, arena) : rm_parse_array(p, arena);
    p->depth--;
    return v;
  }
  if (c == '"') {
    size_t len = 0u;
    char *s = rm_parse_string(p, arena, &len);
    if (s == NULL) return NULL;
    if (strlen(s) != len) {
      rm_parse_fail(p, "NUL byte in JSON string");
      return NULL;
    }
    rm_json_value *v = rm_new_value(arena, RM_JSON_STR);
    if (v == NULL) {
      rm_parse_fail(p, "out of memory");
      return NULL;
    }
    v->str = s;
    v->str_len = len;
    return v;
  }
  if (c == 't') {
    if (p->pos + 4u <= p->len && memcmp(p->s + p->pos, "true", 4u) == 0) {
      p->pos += 4u;
      rm_json_value *v = rm_new_value(arena, RM_JSON_BOOL);
      if (v == NULL) {
        rm_parse_fail(p, "out of memory");
        return NULL;
      }
      v->b = true;
      return v;
    }
    rm_parse_fail(p, "invalid JSON literal");
    return NULL;
  }
  if (c == 'f') {
    if (p->pos + 5u <= p->len && memcmp(p->s + p->pos, "false", 5u) == 0) {
      p->pos += 5u;
      rm_json_value *v = rm_new_value(arena, RM_JSON_BOOL);
      if (v == NULL) {
        rm_parse_fail(p, "out of memory");
        return NULL;
      }
      v->b = false;
      return v;
    }
    rm_parse_fail(p, "invalid JSON literal");
    return NULL;
  }
  if (c == 'n') {
    if (p->pos + 4u <= p->len && memcmp(p->s + p->pos, "null", 4u) == 0) {
      p->pos += 4u;
      rm_json_value *v = rm_new_value(arena, RM_JSON_NULL);
      if (v == NULL) {
        rm_parse_fail(p, "out of memory");
        return NULL;
      }
      return v;
    }
    rm_parse_fail(p, "invalid JSON literal");
    return NULL;
  }
  if ((c >= '0' && c <= '9') || c == '-') {
    return rm_parse_number(p, arena);
  }
  rm_parse_fail(p, "invalid JSON value");
  return NULL;
}

/* --- schema extraction and validation ---------------------------------- */

static const rm_json_value *rm_obj_find(const rm_json_value *obj,
                                        const char *key) {
  if (obj == NULL || obj->type != RM_JSON_OBJ) return NULL;
  size_t klen = strlen(key);
  for (size_t i = 0; i < obj->mlen; ++i) {
    if (obj->members[i].key_len == klen &&
        memcmp(obj->members[i].key, key, klen) == 0) {
      return obj->members[i].value;
    }
  }
  return NULL;
}

static bool rm_obj_exact(const rm_json_value *obj,
                         const char *const *keys, size_t key_count,
                         const char *ctx, char *err, size_t cap) {
  if (obj == NULL || obj->type != RM_JSON_OBJ) {
    rm_err(err, cap, "%s must be a JSON object", ctx);
    return false;
  }
  for (size_t i = 0; i < key_count; ++i) {
    if (rm_obj_find(obj, keys[i]) == NULL) {
      rm_err(err, cap, "%s is missing field '%s'", ctx, keys[i]);
      return false;
    }
  }
  if (obj->mlen != key_count) {
    rm_err(err, cap, "%s has %zu fields, expected %zu", ctx, obj->mlen,
           key_count);
    return false;
  }
  for (size_t i = 0; i < obj->mlen; ++i) {
    bool known = false;
    for (size_t k = 0; k < key_count; ++k) {
      size_t kl = strlen(keys[k]);
      if (obj->members[i].key_len == kl &&
          memcmp(obj->members[i].key, keys[k], kl) == 0) {
        known = true;
        break;
      }
    }
    if (!known) {
      rm_err(err, cap, "%s has unknown field '%s'", ctx,
             obj->members[i].key);
      return false;
    }
  }
  return true;
}

static bool rm_get_obj(const rm_json_value *parent, const char *key,
                       const rm_json_value **out, char *err, size_t cap) {
  const rm_json_value *v = rm_obj_find(parent, key);
  if (v == NULL || v->type != RM_JSON_OBJ) {
    rm_err(err, cap, "field '%s' must be an object", key);
    return false;
  }
  *out = v;
  return true;
}

static bool rm_get_string(const rm_json_value *parent, const char *key,
                          bool allow_empty, const char **out, char *err,
                          size_t cap) {
  const rm_json_value *v = rm_obj_find(parent, key);
  if (v == NULL || v->type != RM_JSON_STR) {
    rm_err(err, cap, "field '%s' must be a string", key);
    return false;
  }
  if (!allow_empty && v->str_len == 0u) {
    rm_err(err, cap, "field '%s' must not be empty", key);
    return false;
  }
  *out = v->str;
  return true;
}

static bool rm_get_sha(const rm_json_value *parent, const char *key,
                       char out[65], char *err, size_t cap) {
  const char *s = NULL;
  if (!rm_get_string(parent, key, false, &s, err, cap)) return false;
  if (!rm_hex64_valid(s, strlen(s))) {
    rm_err(err, cap, "field '%s' must be 64 lowercase hex characters", key);
    return false;
  }
  memcpy(out, s, 65u);
  return true;
}

static bool rm_get_bool(const rm_json_value *parent, const char *key,
                        bool *out, char *err, size_t cap) {
  const rm_json_value *v = rm_obj_find(parent, key);
  if (v == NULL || v->type != RM_JSON_BOOL) {
    rm_err(err, cap, "field '%s' must be a boolean", key);
    return false;
  }
  *out = v->b;
  return true;
}

static bool rm_get_uint(const rm_json_value *parent, const char *key,
                        uint64_t *out, char *err, size_t cap) {
  const rm_json_value *v = rm_obj_find(parent, key);
  if (v == NULL || v->type != RM_JSON_NUM) {
    rm_err(err, cap, "field '%s' must be a non-negative integer", key);
    return false;
  }
  *out = v->num;
  return true;
}

static bool rm_mode_opt_valid(const char *s) {
  return strcmp(s, "O0") == 0 || strcmp(s, "O2") == 0;
}

static bool rm_cpu_valid(const char *s) {
  return strcmp(s, "baseline") == 0 || strcmp(s, "x86-64-v2") == 0 ||
         strcmp(s, "x86-64-v3") == 0 || strcmp(s, "native") == 0;
}

static bool rm_kind_valid(const char *s) {
  return strcmp(s, "exe") == 0 || strcmp(s, "shared") == 0 ||
         strcmp(s, "static") == 0 || strcmp(s, "anl-shared") == 0;
}

anl_status anl_repro_manifest_parse(anl_arena *arena, const char *json,
                                    size_t len, anl_repro_manifest *out,
                                    char *err, size_t errcap) {
  if (arena == NULL || json == NULL || out == NULL) {
    rm_err(err, errcap, "invalid argument");
    return ANL_ERR_INVALID_ARGUMENT;
  }
  memset(out, 0, sizeof *out);
  rm_json_parser p;
  memset(&p, 0, sizeof p);
  p.s = json;
  p.len = len;
  rm_parse_ws(&p);
  rm_json_value *root = rm_parse_value(&p, arena);
  if (root == NULL) {
    rm_err(err, errcap, "malformed manifest JSON: %s",
           p.err != NULL ? p.err : "parse error");
    return ANL_ERR_FORMAT;
  }
  rm_parse_ws(&p);
  if (p.pos != p.len) {
    rm_err(err, errcap, "malformed manifest JSON: trailing data");
    return ANL_ERR_FORMAT;
  }
  static const char *const top_keys[] = {
      "schema", "schema_version", "compiler", "source", "target",
      "mode", "toolchain", "artifact", "manifest_sha256"};
  static const char *const compiler_keys[] = {"name", "version", "sha256"};
  static const char *const source_keys[] = {
      "path", "entry_sha256", "expanded_sha256", "files"};
  static const char *const source_file_keys[] = {"path", "sha256"};
  static const char *const target_keys[] = {"triple", "datalayout"};
  static const char *const mode_keys[] = {
      "optimization", "debug", "debug_info", "cpu", "kind"};
  static const char *const toolchain_keys[] = {"clang"};
  static const char *const clang_keys[] = {"path", "sha256", "version"};
  static const char *const artifact_keys[] = {"path", "sha256", "size"};
  if (!rm_obj_exact(root, top_keys, sizeof top_keys / sizeof top_keys[0],
                    "manifest", err, errcap)) {
    return ANL_ERR_CHECK;
  }
  const rm_json_value *compiler = NULL, *source = NULL, *target = NULL;
  const rm_json_value *mode = NULL, *toolchain = NULL, *artifact = NULL;
  if (!rm_get_obj(root, "compiler", &compiler, err, errcap) ||
      !rm_get_obj(root, "source", &source, err, errcap) ||
      !rm_get_obj(root, "target", &target, err, errcap) ||
      !rm_get_obj(root, "mode", &mode, err, errcap) ||
      !rm_get_obj(root, "toolchain", &toolchain, err, errcap) ||
      !rm_get_obj(root, "artifact", &artifact, err, errcap)) {
    return ANL_ERR_CHECK;
  }
  if (!rm_obj_exact(compiler, compiler_keys,
                    sizeof compiler_keys / sizeof compiler_keys[0],
                    "compiler", err, errcap) ||
      !rm_obj_exact(source, source_keys,
                    sizeof source_keys / sizeof source_keys[0], "source", err,
                    errcap) ||
      !rm_obj_exact(target, target_keys,
                    sizeof target_keys / sizeof target_keys[0], "target", err,
                    errcap) ||
      !rm_obj_exact(mode, mode_keys, sizeof mode_keys / sizeof mode_keys[0],
                    "mode", err, errcap) ||
      !rm_obj_exact(toolchain, toolchain_keys,
                    sizeof toolchain_keys / sizeof toolchain_keys[0],
                    "toolchain", err, errcap) ||
      !rm_obj_exact(artifact, artifact_keys,
                    sizeof artifact_keys / sizeof artifact_keys[0],
                    "artifact", err, errcap)) {
    return ANL_ERR_CHECK;
  }
  const rm_json_value *clang = NULL;
  if (!rm_get_obj(toolchain, "clang", &clang, err, errcap) ||
      !rm_obj_exact(clang, clang_keys,
                    sizeof clang_keys / sizeof clang_keys[0], "clang", err,
                    errcap)) {
    return ANL_ERR_CHECK;
  }
  uint64_t schema_version = 0u;
  if (!rm_get_string(root, "schema", false, &out->schema, err, errcap) ||
      strcmp(out->schema, ANL_REPRO_MANIFEST_SCHEMA) != 0) {
    rm_err(err, errcap, "unsupported manifest schema '%s'",
           out->schema != NULL ? out->schema : "");
    return ANL_ERR_CHECK;
  }
  if (!rm_get_uint(root, "schema_version", &schema_version, err, errcap)) {
    return ANL_ERR_CHECK;
  }
  if (schema_version != (uint64_t)ANL_REPRO_MANIFEST_SCHEMA_VERSION) {
    rm_err(err, errcap, "unsupported manifest schema_version %llu",
           (unsigned long long)schema_version);
    return ANL_ERR_CHECK;
  }
  out->schema_version = (int)schema_version;

  if (!rm_get_string(compiler, "name", false, &out->compiler_name, err,
                     errcap) ||
      strcmp(out->compiler_name, "anlangc") != 0) {
    rm_err(err, errcap, "compiler.name must be 'anlangc'");
    return ANL_ERR_CHECK;
  }
  if (!rm_get_string(compiler, "version", false, &out->compiler_version, err,
                     errcap) ||
      !rm_get_sha(compiler, "sha256", out->compiler_sha256, err, errcap) ||
      !rm_get_string(source, "path", false, &out->source_path, err, errcap) ||
      !rm_get_sha(source, "entry_sha256", out->source_entry_sha256, err,
                  errcap) ||
      !rm_get_sha(source, "expanded_sha256", out->source_expanded_sha256, err,
                  errcap) ||
      !rm_get_string(target, "triple", false, &out->target_triple, err,
                     errcap) ||
      !rm_get_string(target, "datalayout", false, &out->target_datalayout, err,
                     errcap) ||
      !rm_get_string(mode, "optimization", false, &out->optimization, err,
                     errcap) ||
      !rm_get_bool(mode, "debug", &out->debug, err, errcap) ||
      !rm_get_bool(mode, "debug_info", &out->debug_info, err, errcap) ||
      !rm_get_string(mode, "cpu", false, &out->cpu, err, errcap) ||
      !rm_get_string(mode, "kind", false, &out->kind, err, errcap) ||
      !rm_get_string(clang, "path", false, &out->clang_path, err, errcap) ||
      !rm_get_sha(clang, "sha256", out->clang_sha256, err, errcap) ||
      !rm_get_string(clang, "version", false, &out->clang_version, err,
                     errcap) ||
      !rm_get_string(artifact, "path", false, &out->artifact_path, err,
                     errcap) ||
      !rm_get_sha(artifact, "sha256", out->artifact_sha256, err, errcap) ||
      !rm_get_uint(artifact, "size", &out->artifact_size, err, errcap) ||
      !rm_get_sha(root, "manifest_sha256", out->manifest_sha256, err,
                  errcap)) {
    return ANL_ERR_CHECK;
  }
  const rm_json_value *files = rm_obj_find(source, "files");
  if (files == NULL || files->type != RM_JSON_ARR ||
      files->len == 0u || files->len > 4096u) {
    rm_err(err, errcap, "source.files must be a non-empty array");
    return ANL_ERR_CHECK;
  }
  anl_repro_source_file *parsed_files = (anl_repro_source_file *)
      anl_arena_alloc(arena, files->len * sizeof(anl_repro_source_file),
                      _Alignof(anl_repro_source_file));
  if (parsed_files == NULL) {
    rm_err(err, errcap, "out of memory");
    return ANL_ERR_OOM;
  }
  memset(parsed_files, 0, files->len * sizeof(anl_repro_source_file));
  for (size_t i = 0; i < files->len; ++i) {
    const rm_json_value *entry = files->items[i];
    if (!rm_obj_exact(entry, source_file_keys,
                      sizeof source_file_keys / sizeof source_file_keys[0],
                      "source.files[]", err, errcap)) {
      return ANL_ERR_CHECK;
    }
    if (!rm_get_string(entry, "path", false, &parsed_files[i].path, err,
                       errcap) ||
        !rm_get_sha(entry, "sha256", parsed_files[i].sha256, err, errcap)) {
      return ANL_ERR_CHECK;
    }
  }
  out->source_files = parsed_files;
  out->source_file_count = files->len;
  if (!rm_mode_opt_valid(out->optimization)) {
    rm_err(err, errcap, "mode.optimization must be O0 or O2");
    return ANL_ERR_CHECK;
  }
  if (!rm_cpu_valid(out->cpu)) {
    rm_err(err, errcap, "mode.cpu '%s' is not a known profile", out->cpu);
    return ANL_ERR_CHECK;
  }
  if (!rm_kind_valid(out->kind)) {
    rm_err(err, errcap, "mode.kind '%s' is not a known build kind", out->kind);
    return ANL_ERR_CHECK;
  }
  if (out->debug != out->debug_info) {
    rm_err(err, errcap, "mode.debug and mode.debug_info disagree");
    return ANL_ERR_CHECK;
  }
  if ((out->debug && strcmp(out->optimization, "O0") != 0) ||
      (!out->debug && strcmp(out->optimization, "O2") != 0)) {
    rm_err(err, errcap,
           "mode.optimization '%s' disagrees with mode.debug=%s",
           out->optimization, out->debug ? "true" : "false");
    return ANL_ERR_CHECK;
  }
  if (strlen(out->compiler_version) == 0u || strlen(out->clang_version) == 0u) {
    rm_err(err, errcap, "compiler/clang version must not be empty");
    return ANL_ERR_CHECK;
  }
  anl_buf neutral;
  anl_buf_init(&neutral);
  if (!rm_render_payload(&neutral, out, false)) {
    anl_buf_free(&neutral);
    rm_err(err, errcap, "out of memory while verifying manifest digest");
    return ANL_ERR_OOM;
  }
  char digest[65];
  rm_sha256_buf(neutral.data, neutral.len, digest);
  anl_buf_free(&neutral);
  if (!rm_hex64_equal(digest, out->manifest_sha256)) {
    rm_err(err, errcap, "manifest_sha256 digest mismatch");
    return ANL_ERR_CHECK;
  }
  anl_buf canonical;
  anl_buf_init(&canonical);
  anl_repro_manifest copy = *out;
  if (!anl_repro_manifest_render(&copy, &canonical)) {
    anl_buf_free(&canonical);
    rm_err(err, errcap, "out of memory while canonicalizing manifest");
    return ANL_ERR_OOM;
  }
  bool canonical_ok = canonical.len == len && memcmp(canonical.data, json, len) == 0;
  anl_buf_free(&canonical);
  if (!canonical_ok) {
    rm_err(err, errcap, "manifest is not in canonical form");
    return ANL_ERR_FORMAT;
  }
  return ANL_OK;
}
