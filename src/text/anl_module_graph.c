#include "anlangc/win_compat.h"
#include "anlangc/anl_module_graph.h"
#include "anlangc/sha256.h"
#include "anlangc/version.h"

#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#ifndef _WIN32
#include <unistd.h>
#endif

#define MG_MANIFEST_MAX_BYTES (16u * 1024u * 1024u)
#define MG_ARTIFACT_MAX_BYTES (64u * 1024u * 1024u)
#define MG_MAX_MODULES 4096u
#define MG_MAX_ORIGINS 200000u
#define MG_MAX_PATH_BYTES 32768u
#define MG_MAX_DEPS 4096u

typedef struct mg_prev_entry {
  char *module_id;
  char *path;
  char source_hash[65];
  char interface_hash[65];
  char key[65];
  char artifact[128];
  char artifact_hash[65];
} mg_prev_entry;

typedef struct mg_record {
  char *module_id;
  char *module_path;
  char source_hash[65];
  char interface_hash[65];
  char key[65];
  char artifact[128];
  char artifact_hash[65];
  char reason[40];
  char **dep_ids;
  char **dep_keys;
  size_t dep_count;
  bool is_root;
  bool reused;
  bool artifact_ready;
} mg_record;

struct anl_module_graph_session {
  char *cache_root;
  char *objects_dir;
  char *graphs_dir;
  char *manifest_path;
  char *entry_path;
  char *output_path;
  bool can_write;
  bool manifest_present;
  bool manifest_invalid;
  mg_prev_entry *prev;
  size_t prev_count;
  mg_record *records;
  size_t record_count;
  size_t record_cap;
};

static anl_module_graph_session *g_active_module_graph = NULL;

void anl_module_graph_set_active(anl_module_graph_session *session) {
  g_active_module_graph = session;
}

anl_module_graph_session *anl_module_graph_active(void) {
  return g_active_module_graph;
}

static char *mg_strdup(const char *s) {
  if (s == NULL) return NULL;
  size_t n = strlen(s);
  char *copy = (char *)malloc(n + 1u);
  if (copy != NULL) memcpy(copy, s, n + 1u);
  return copy;
}

static char *mg_strndup(const char *s, size_t n) {
  char *copy = (char *)malloc(n + 1u);
  if (copy == NULL) return NULL;
  if (n > 0u) memcpy(copy, s, n);
  copy[n] = '\0';
  return copy;
}

static bool mg_append(anl_buf *b, const void *data, size_t n) {
  if (n == 0u) return true;
  return anl_buf_append(b, data, n);
}

static bool mg_append_str(anl_buf *b, const char *s) {
  return mg_append(b, s, strlen(s));
}

static bool mg_append_byte(anl_buf *b, unsigned char c) {
  return anl_buf_append_byte(b, c);
}

static bool mg_hex64_valid(const char *s, size_t len) {
  if (len != 64u) return false;
  for (size_t i = 0; i < len; ++i) {
    char c = s[i];
    if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') ||
          (c >= 'A' && c <= 'F')))
      return false;
  }
  return true;
}

static bool mg_hex_encode_alloc(const char *data, size_t len, char **out) {
  static const char hex[] = "0123456789abcdef";
  if (len > (SIZE_MAX - 1u) / 2u) return false;
  char *s = (char *)malloc(len * 2u + 1u);
  if (s == NULL) return false;
  for (size_t i = 0; i < len; ++i) {
    unsigned char c = (unsigned char)data[i];
    s[i * 2u] = hex[c >> 4];
    s[i * 2u + 1u] = hex[c & 0x0fu];
  }
  s[len * 2u] = '\0';
  *out = s;
  return true;
}

static int mg_hex_digit(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

static bool mg_hex_decode_alloc(const char *hex, size_t hexlen, char **out,
                                size_t *out_len) {
  if ((hexlen & 1u) != 0u) return false;
  size_t n = hexlen / 2u;
  char *s = (char *)malloc(n + 1u);
  if (s == NULL) return false;
  for (size_t i = 0; i < n; ++i) {
    int hi = mg_hex_digit(hex[i * 2u]);
    int lo = mg_hex_digit(hex[i * 2u + 1u]);
    if (hi < 0 || lo < 0) {
      free(s);
      return false;
    }
    s[i] = (char)((hi << 4) | lo);
  }
  s[n] = '\0';
  *out = s;
  if (out_len != NULL) *out_len = n;
  return true;
}

static bool mg_token_safe(unsigned char c) {
  return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
         (c >= '0' && c <= '9') || c == '_' || c == '.' || c == '-';
}

static bool mg_encode_token_alloc(const char *s, char **out) {
  static const char hex[] = "0123456789abcdef";
  size_t n = strlen(s);
  anl_buf b;
  anl_buf_init(&b);
  bool ok = true;
  for (size_t i = 0; i < n && ok; ++i) {
    unsigned char c = (unsigned char)s[i];
    if (mg_token_safe(c)) {
      ok = mg_append_byte(&b, c);
    } else {
      char esc[3] = {'%', hex[c >> 4], hex[c & 0x0fu]};
      ok = mg_append(&b, esc, 3u);
    }
  }
  if (ok) ok = mg_append_byte(&b, (unsigned char)'\0');
  if (!ok) {
    anl_buf_free(&b);
    return false;
  }
  *out = (char *)b.data;
  return true;
}

static bool mg_decode_token_alloc(const char *s, size_t len, char **out) {
  anl_buf b;
  anl_buf_init(&b);
  bool ok = true;
  for (size_t i = 0; i < len && ok; ++i) {
    unsigned char c = (unsigned char)s[i];
    if (c == '%') {
      if (i + 2u >= len) {
        ok = false;
        break;
      }
      int hi = mg_hex_digit(s[i + 1u]);
      int lo = mg_hex_digit(s[i + 2u]);
      if (hi < 0 || lo < 0) {
        ok = false;
        break;
      }
      unsigned char decoded = (unsigned char)((hi << 4) | lo);
      if (decoded == 0u) {
        ok = false;
        break;
      }
      ok = mg_append_byte(&b, decoded);
      i += 2u;
    } else {
      ok = mg_append_byte(&b, c);
    }
  }
  if (ok) ok = mg_append_byte(&b, (unsigned char)'\0');
  if (!ok) {
    anl_buf_free(&b);
    return false;
  }
  *out = (char *)b.data;
  return true;
}

static bool mg_artifact_name_valid(const char *name, size_t name_len,
                                   const char *key) {
  if (name == NULL || key == NULL) return false;
  if (name_len != 70u) return false;
  if (memcmp(name + 64u, ".anlmo", 6u) != 0) return false;
  for (size_t i = 0; i < 64u; ++i) {
    if (name[i] != key[i]) return false;
  }
  return mg_hex64_valid(name, 64u);
}

static char *mg_path_join(const char *a, const char *b) {
  if (a == NULL || b == NULL) return NULL;
  size_t al = strlen(a), bl = strlen(b);
  bool slash = al > 0u && a[al - 1u] != '/';
  char *out = (char *)malloc(al + (slash ? 1u : 0u) + bl + 1u);
  if (out == NULL) return NULL;
  memcpy(out, a, al);
  size_t pos = al;
  if (slash) out[pos++] = '/';
  memcpy(out + pos, b, bl + 1u);
  return out;
}

static bool mg_mkdirs(const char *path) {
  if (path == NULL || path[0] == '\0') return false;
  size_t n = strlen(path);
  char *tmp = mg_strdup(path);
  if (tmp == NULL) return false;
  for (size_t i = 1; i < n; ++i) {
    if (tmp[i] != '/') continue;
    char saved = tmp[i];
    tmp[i] = '\0';
    if (mkdir(tmp, 0700) != 0 && errno != EEXIST) {
      free(tmp);
      return false;
    }
    tmp[i] = saved;
  }
#ifdef _WIN32
  if (_mkdir(path) != 0 && errno != EEXIST) {
    free(tmp);
    return false;
  }
#else
  if (mkdir(path, 0700) != 0 && errno != EEXIST) {
    free(tmp);
    return false;
  }
#endif
  free(tmp);
  return true;
}

static char *mg_canonical_path(const char *path) {
  if (path == NULL || path[0] == '\0') return mg_strdup("");
  char *rp = realpath(path, NULL);
  if (rp != NULL) return rp;
  const char *slash = strrchr(path, '/');
#ifdef _WIN32
  const char *bslash = strrchr(path, '\\');
  if (bslash != NULL && (slash == NULL || bslash > slash)) slash = bslash;
#endif
  char *dir = NULL;
  const char *base = path;
  if (slash != NULL) {
    size_t dl = (size_t)(slash - path);
    if (dl == 0u) {
      dir = mg_strdup("/");
    } else {
      char *dpart = mg_strndup(path, dl);
      if (dpart != NULL) {
        dir = realpath(dpart, NULL);
        free(dpart);
      }
    }
    base = slash + 1;
  } else {
    char *cwd = getcwd(NULL, 0);
    dir = cwd;
  }
  if (dir == NULL) return mg_strdup(path);
  char *joined = mg_path_join(dir, base);
  free(dir);
  return joined;
}

static bool mg_read_bounded(const char *path, anl_buf *out, size_t max_bytes,
                            bool *out_missing) {
  if (out_missing != NULL) *out_missing = false;
  struct stat st;
  if (lstat(path, &st) != 0) {
    if (errno == ENOENT && out_missing != NULL) *out_missing = true;
    return false;
  }
  if (!S_ISREG(st.st_mode)) return false;
  if (st.st_size < 0 || (uintmax_t)st.st_size > (uintmax_t)max_bytes)
    return false;
  FILE *f = fopen(path, "rb");
  if (f == NULL) return false;
  unsigned char chunk[4096];
  bool ok = true;
  while (ok) {
    size_t got = fread(chunk, 1, sizeof chunk, f);
    if (got > 0u && !mg_append(out, chunk, got)) ok = false;
    if (got < sizeof chunk) {
      if (ferror(f) != 0) ok = false;
      break;
    }
  }
  if (fclose(f) != 0) ok = false;
  if (ok && out->len > max_bytes) ok = false;
  return ok;
}

static bool mg_write_atomic(const char *path, const void *data, size_t len) {
  const char *slash = strrchr(path, '/');
#ifdef _WIN32
  const char *bslash = strrchr(path, '\\');
  if (bslash != NULL && (slash == NULL || bslash > slash)) slash = bslash;
#endif
  size_t dir_len = slash != NULL ? (size_t)(slash - path) + 1u : 0u;
  static const char suffix[] = ".anlangc-tmp-XXXXXX";
  size_t total = dir_len + sizeof suffix;
  char *tmpl = (char *)malloc(total);
  if (tmpl == NULL) return false;
  if (dir_len > 0u) memcpy(tmpl, path, dir_len);
  memcpy(tmpl + dir_len, suffix, sizeof suffix);
  int fd = mkstemp(tmpl);
  if (fd < 0) {
    free(tmpl);
    return false;
  }
  FILE *f = fdopen(fd, "wb");
  bool ok = f != NULL;
  if (f != NULL) {
    if (len > 0u && fwrite(data, 1, len, f) != len) ok = false;
    if (fclose(f) != 0) ok = false;
  } else {
    close(fd);
  }
#ifdef _WIN32
  if (ok && remove(path) != 0 && errno != ENOENT) ok = false;
#endif
  if (!ok || rename(tmpl, path) != 0) {
    unlink(tmpl);
    free(tmpl);
    return false;
  }
  free(tmpl);
  return true;
}

static void mg_sha256_bytes(const void *data, size_t len, char out[65]) {
  anl_sha256_ctx ctx;
  anl_sha256_init(&ctx);
  if (len > 0u) anl_sha256_update(&ctx, data, len);
  anl_sha256_final_hex(&ctx, out);
}

static void mg_hash_field_bytes(anl_sha256_ctx *ctx, const char *label,
                                const void *data, size_t len) {
  anl_sha256_update(ctx, label, strlen(label));
  uint8_t zero = 0u;
  anl_sha256_update(ctx, &zero, 1u);
  uint8_t lenbe[8];
  uint64_t v = (uint64_t)len;
  for (size_t i = 0; i < 8u; ++i)
    lenbe[i] = (uint8_t)(v >> (56u - 8u * (unsigned)i));
  anl_sha256_update(ctx, lenbe, 8u);
  if (len > 0u) anl_sha256_update(ctx, data, len);
}

static bool mg_parse_u64_span(const char *s, size_t len, uint64_t *out) {
  if (len == 0u) return false;
  uint64_t v = 0;
  for (size_t i = 0; i < len; ++i) {
    if (s[i] < '0' || s[i] > '9') return false;
    uint64_t d = (uint64_t)(s[i] - '0');
    if (v > (UINT64_MAX - d) / 10u) return false;
    v = v * 10u + d;
  }
  *out = v;
  return true;
}

/* --- canonical S-expression and interface hashing ---------------------- */

static bool mg_append_canonical_string(anl_buf *out, const char *s, size_t n) {
  static const char hex[] = "0123456789abcdef";
  if (!mg_append_byte(out, (unsigned char)'"')) return false;
  for (size_t i = 0; i < n; ++i) {
    unsigned char c = (unsigned char)s[i];
    if (c == '"' || c == '\\') {
      if (!mg_append_byte(out, (unsigned char)'\\') ||
          !mg_append_byte(out, c))
        return false;
    } else if (c == '\n') {
      if (!mg_append_str(out, "\\n")) return false;
    } else if (c == '\r') {
      if (!mg_append_str(out, "\\r")) return false;
    } else if (c == '\t') {
      if (!mg_append_str(out, "\\t")) return false;
    } else if (c < 32u) {
      char esc[6] = {'\\', 'u', '0', '0', hex[c >> 4], hex[c & 0x0fu]};
      if (!mg_append(out, esc, 6u)) return false;
    } else if (!mg_append_byte(out, c)) {
      return false;
    }
  }
  return mg_append_byte(out, (unsigned char)'"');
}

static bool mg_write_canonical(anl_buf *out, const anl_sexpr *e,
                               size_t depth) {
  if (e == NULL || depth > 256u) return false;
  if (e->kind == ANL_SEXPR_ATOM)
    return mg_append(out, e->as.atom.data, e->as.atom.len);
  if (e->kind == ANL_SEXPR_STRING)
    return mg_append_canonical_string(out, e->as.string.data,
                                      e->as.string.len);
  if (e->kind != ANL_SEXPR_LIST) return false;
  if (!mg_append_byte(out, (unsigned char)'(')) return false;
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (i > 0u && !mg_append_byte(out, (unsigned char)' ')) return false;
    if (!mg_write_canonical(out, e->as.list.items[i], depth + 1u))
      return false;
  }
  return mg_append_byte(out, (unsigned char)')');
}

static bool mg_atom_eq(const anl_sexpr *e, const char *s) {
  if (e == NULL || e->kind != ANL_SEXPR_ATOM) return false;
  size_t n = strlen(s);
  return e->as.atom.len == n && memcmp(e->as.atom.data, s, n) == 0;
}

static bool mg_form_is(const anl_sexpr *e, const char *head) {
  if (e == NULL || e->kind != ANL_SEXPR_LIST || e->as.list.len == 0u)
    return false;
  return mg_atom_eq(e->as.list.items[0], head);
}

static bool mg_form_has_child(const anl_sexpr *form, const char *name) {
  if (form == NULL || form->kind != ANL_SEXPR_LIST) return false;
  for (size_t i = 1; i < form->as.list.len; ++i)
    if (mg_form_is(form->as.list.items[i], name)) return true;
  return false;
}

static bool mg_interface_header_child(const anl_sexpr *child) {
  static const char *const heads[] = {
      "type-params", "regions", "outlives", "params", "ret",
      "yield",       "effects", "safety",  "export", "doc",
      "inline",      "locals",  "blocks",
  };
  if (child == NULL || child->kind != ANL_SEXPR_LIST ||
      child->as.list.len == 0u || child->as.list.items[0]->kind != ANL_SEXPR_ATOM)
    return false;
  const anl_sexpr *h = child->as.list.items[0];
  for (size_t i = 0; i < sizeof(heads) / sizeof(heads[0]); ++i) {
    size_t n = strlen(heads[i]);
    if (h->as.atom.len == n && memcmp(h->as.atom.data, heads[i], n) == 0)
      return true;
  }
  return false;
}

static bool mg_interface_emit_form(anl_buf *out, const anl_sexpr *item,
                                   bool *emitted) {
  *emitted = false;
  if (item == NULL || item->kind != ANL_SEXPR_LIST || item->as.list.len == 0u)
    return true;
  if (mg_form_has_child(item, "private")) return true;
  if (mg_form_is(item, "import") || mg_form_is(item, "module")) return true;
  if (mg_form_is(item, "fn") || mg_form_is(item, "coro")) {
    if (item->as.list.len < 2u) return true;
    bool generic = mg_form_has_child(item, "type-params");
    if (generic) {
      if (!mg_write_canonical(out, item, 0)) return false;
    } else {
      if (!mg_append_byte(out, (unsigned char)'(')) return false;
      if (!mg_write_canonical(out, item->as.list.items[0], 0)) return false;
      if (!mg_append_byte(out, (unsigned char)' ')) return false;
      if (!mg_write_canonical(out, item->as.list.items[1], 0)) return false;
      for (size_t i = 2u; i < item->as.list.len; ++i) {
        const anl_sexpr *child = item->as.list.items[i];
        if (!mg_interface_header_child(child)) continue;
        if (mg_form_is(child, "private") || mg_form_is(child, "pub")) continue;
        if (!mg_append_byte(out, (unsigned char)' ') ||
            !mg_write_canonical(out, child, 0))
          return false;
      }
      if (!mg_append_byte(out, (unsigned char)')')) return false;
    }
    *emitted = true;
    return true;
  }
  if (!mg_write_canonical(out, item, 0)) return false;
  *emitted = true;
  return true;
}

void anl_module_graph_compute_hashes(const anl_sexpr *root,
                                     const char *module_id,
                                     size_t module_id_len,
                                     char source_hash[65],
                                     char interface_hash[65]) {
  anl_buf source;
  anl_buf_init(&source);
  bool ok = mg_write_canonical(&source, root, 0);
  if (ok)
    mg_sha256_bytes(source.data != NULL ? source.data : (const unsigned char *)"",
                    source.len, source_hash);
  else
    source_hash[0] = '\0';
  anl_buf_free(&source);

  anl_buf iface;
  anl_buf_init(&iface);
  bool iok = mg_append_str(&iface, "(module ") &&
             mg_append(&iface, module_id, module_id_len) &&
             mg_append_str(&iface, ")\n");
  if (iok && root != NULL && root->kind == ANL_SEXPR_LIST) {
    for (size_t i = 2u; i < root->as.list.len && iok; ++i) {
      bool emitted = false;
      iok = mg_interface_emit_form(&iface, root->as.list.items[i], &emitted);
      if (iok && emitted) iok = mg_append_byte(&iface, (unsigned char)'\n');
    }
  }
  if (iok)
    mg_sha256_bytes(iface.data != NULL ? iface.data : (const unsigned char *)"",
                    iface.len, interface_hash);
  else
    interface_hash[0] = '\0';
  anl_buf_free(&iface);
}

/* --- manifest loading and artifact loading ----------------------------- */

static void mg_prev_free(mg_prev_entry *e) {
  if (e == NULL) return;
  free(e->module_id);
  free(e->path);
  e->module_id = NULL;
  e->path = NULL;
}

static void mg_prev_list_free(mg_prev_entry *entries, size_t count) {
  if (entries == NULL) return;
  for (size_t i = 0; i < count; ++i) mg_prev_free(&entries[i]);
  free(entries);
}

typedef struct mg_line {
  const char *s;
  size_t len;
} mg_line;

static bool mg_line_has_prefix(mg_line l, const char *prefix, size_t *off) {
  size_t n = strlen(prefix);
  if (l.len < n || memcmp(l.s, prefix, n) != 0) return false;
  if (off != NULL) *off = n;
  return true;
}

static bool mg_parse_hex_field(const char *value, size_t len, char **out) {
  size_t decoded_len = 0;
  if (!mg_hex_decode_alloc(value, len, out, &decoded_len)) return false;
  if (decoded_len == 0u || memchr(*out, '\0', decoded_len) != NULL ||
      decoded_len > MG_MAX_PATH_BYTES) {
    free(*out);
    *out = NULL;
    return false;
  }
  return true;
}

static bool mg_parse_dep_list(const char *value, size_t len, bool keys) {
  if (len == 1u && value[0] == '-') return true;
  size_t count = 0;
  size_t pos = 0;
  while (pos <= len) {
    size_t end = pos;
    while (end < len && value[end] != ',') ++end;
    size_t tok_len = end - pos;
    if (tok_len == 0u) return false;
    if (keys) {
      if (!mg_hex64_valid(value + pos, tok_len)) return false;
    } else {
      for (size_t i = 0; i < tok_len; ++i) {
        unsigned char c = (unsigned char)value[pos + i];
        if (c <= ' ' || c >= 127u || c == ',') return false;
      }
    }
    count++;
    if (count > MG_MAX_DEPS) return false;
    if (end == len) break;
    pos = end + 1u;
  }
  return count > 0u;
}

static bool mg_parse_manifest_entry(const char *s, size_t len,
                                    mg_prev_entry *out) {
  memset(out, 0, sizeof *out);
  static const char *const keys_order[] = {
      "module=", "path_hex=", "source_hash=", "interface_hash=",
      "key=", "deps=", "dep_keys=", "artifact=", "artifact_hash="};
  const char *p = s;
  size_t rem = len;
  const char *values[9] = {0};
  size_t vlen[9] = {0};
  for (size_t f = 0; f < 9u; ++f) {
    size_t kl = strlen(keys_order[f]);
    if (rem <= kl || memcmp(p, keys_order[f], kl) != 0) return false;
    p += kl;
    rem -= kl;
    size_t end = 0;
    while (end < rem && p[end] != ' ') ++end;
    if (end == 0u) return false;
    values[f] = p;
    vlen[f] = end;
    if (f + 1u < 9u) {
      if (end >= rem) return false;
      p += end + 1u;
      rem -= end + 1u;
    } else if (end != rem) {
      return false;
    }
  }
  char *module = NULL;
  if (!mg_decode_token_alloc(values[0], vlen[0], &module) || module[0] == '\0') {
    free(module);
    return false;
  }
  out->module_id = module;
  if (!mg_parse_hex_field(values[1], vlen[1], &out->path)) {
    mg_prev_free(out);
    return false;
  }
  if (!mg_hex64_valid(values[2], vlen[2]) ||
      !mg_hex64_valid(values[3], vlen[3]) ||
      !mg_hex64_valid(values[4], vlen[4]) ||
      !mg_hex64_valid(values[8], vlen[8])) {
    mg_prev_free(out);
    return false;
  }
  memcpy(out->source_hash, values[2], 64u);
  out->source_hash[64] = '\0';
  memcpy(out->interface_hash, values[3], 64u);
  out->interface_hash[64] = '\0';
  memcpy(out->key, values[4], 64u);
  out->key[64] = '\0';
  memcpy(out->artifact_hash, values[8], 64u);
  out->artifact_hash[64] = '\0';
  if (!mg_parse_dep_list(values[5], vlen[5], false) ||
      !mg_parse_dep_list(values[6], vlen[6], true)) {
    mg_prev_free(out);
    return false;
  }
  if (vlen[7] != 70u || memcmp(values[7] + 64u, ".anlmo", 6u) != 0 ||
      !mg_artifact_name_valid(values[7], vlen[7], out->key)) {
    mg_prev_free(out);
    return false;
  }
  memcpy(out->artifact, values[7], 70u);
  out->artifact[70] = '\0';
  return true;
}

static bool mg_load_manifest_entries(anl_module_graph_session *s,
                                     mg_prev_entry **out_entries,
                                     size_t *out_count, bool *out_invalid) {
  *out_entries = NULL;
  *out_count = 0;
  *out_invalid = false;
  anl_buf raw;
  anl_buf_init(&raw);
  bool missing = false;
  bool read_ok = mg_read_bounded(s->manifest_path, &raw, MG_MANIFEST_MAX_BYTES,
                                 &missing);
  if (!read_ok) {
    anl_buf_free(&raw);
    if (missing) return true;
    *out_invalid = true;
    return true;
  }
  const char *data = raw.data != NULL ? (const char *)raw.data : "";
  size_t len = raw.len;
  if (len == 0u || memchr(data, '\0', len) != NULL || data[len - 1u] != '\n') {
    *out_invalid = true;
    anl_buf_free(&raw);
    return true;
  }
  /* Find the final checksum line. */
  size_t last_end = len - 1u; /* position of final '\n' */
  size_t last_start = last_end;
  while (last_start > 0u && data[last_start - 1u] != '\n') last_start--;
  if (last_end - last_start < 9u ||
      memcmp(data + last_start, "checksum=", 9u) != 0 ||
      last_end - last_start != 9u + 64u) {
    *out_invalid = true;
    anl_buf_free(&raw);
    return true;
  }
  char got_hash[65];
  memcpy(got_hash, data + last_start + 9u, 64u);
  got_hash[64] = '\0';
  char want_hash[65];
  mg_sha256_bytes(data, last_start, want_hash);
  if (!mg_hex64_valid(got_hash, 64u) || strcmp(got_hash, want_hash) != 0) {
    *out_invalid = true;
    anl_buf_free(&raw);
    return true;
  }

  size_t pos = 0;
  size_t line_no = 0;
  bool ok = true;
  mg_prev_entry *entries = NULL;
  size_t count = 0;
  size_t cap = 0;
  while (pos < last_start && ok) {
    size_t end = pos;
    while (end < last_start && data[end] != '\n') end++;
    if (end >= last_start) { /* body must end with newline */
      ok = false;
      break;
    }
    mg_line line = {data + pos, end - pos};
    pos = end + 1u;
    line_no++;
    size_t off = 0;
    if (line_no == 1u) {
      ok = line.len == strlen("anlangc-module-graph 1") &&
           memcmp(line.s, "anlangc-module-graph 1",
                  line.len) == 0;
      continue;
    }
    if (line_no == 2u) {
      if (!mg_line_has_prefix(line, "version=", &off) ||
          line.len - off != strlen(ANLANG_VERSION_STRING) ||
          memcmp(line.s + off, ANLANG_VERSION_STRING, line.len - off) != 0)
        ok = false;
      continue;
    }
    char *decoded = NULL;
    if (line_no == 3u) {
      if (!mg_line_has_prefix(line, "entry_module=", &off) ||
          !mg_decode_token_alloc(line.s + off, line.len - off, &decoded)) {
        ok = false;
      } else if (decoded[0] == '\0') {
        ok = false;
      }
      free(decoded);
      continue;
    }
    if (line_no == 4u) {
      if (!mg_line_has_prefix(line, "entry_path_hex=", &off) ||
          !mg_parse_hex_field(line.s + off, line.len - off, &decoded)) {
        ok = false;
      } else if (strcmp(decoded, s->entry_path) != 0) {
        ok = false;
      }
      free(decoded);
      continue;
    }
    if (line_no == 5u) {
      if (!mg_line_has_prefix(line, "output_path_hex=", &off) ||
          !mg_parse_hex_field(line.s + off, line.len - off, &decoded)) {
        ok = false;
      } else if (strcmp(decoded, s->output_path) != 0) {
        ok = false;
      }
      free(decoded);
      continue;
    }
    if (!mg_line_has_prefix(line, "entry ", &off)) {
      ok = false;
      break;
    }
    mg_prev_entry ent;
    if (!mg_parse_manifest_entry(line.s + off, line.len - off, &ent)) {
      ok = false;
      break;
    }
    for (size_t i = 0; i < count; ++i) {
      if (strcmp(entries[i].module_id, ent.module_id) == 0) {
        mg_prev_free(&ent);
        ok = false;
        break;
      }
    }
    if (!ok) break;
    if (count >= MG_MAX_MODULES) {
      mg_prev_free(&ent);
      ok = false;
      break;
    }
    if (count == cap) {
      size_t ncap = cap == 0u ? 16u : cap * 2u;
      if (ncap > MG_MAX_MODULES) ncap = MG_MAX_MODULES;
      mg_prev_entry *grown =
          (mg_prev_entry *)realloc(entries, ncap * sizeof *grown);
      if (grown == NULL) {
        mg_prev_free(&ent);
        ok = false;
        break;
      }
      entries = grown;
      cap = ncap;
    }
    entries[count++] = ent;
  }
  anl_buf_free(&raw);
  if (!ok) {
    mg_prev_list_free(entries, count);
    *out_invalid = true;
    return true;
  }
  *out_entries = entries;
  *out_count = count;
  return true;
}

static const mg_prev_entry *mg_find_prev(const anl_module_graph_session *s,
                                         const char *module_id) {
  for (size_t i = 0; i < s->prev_count; ++i)
    if (strcmp(s->prev[i].module_id, module_id) == 0) return &s->prev[i];
  return NULL;
}

static bool mg_load_artifact_data(const anl_module_graph_session *s,
                                  const char *artifact_name,
                                  const char *expected_artifact_hash,
                                  const anl_module_graph_query *q,
                                  anl_buf *fragment_out,
                                  anl_module_graph_origin **origins_out,
                                  size_t *origin_count_out,
                                  bool *missing_out) {
  if (missing_out != NULL) *missing_out = false;
  char *path = mg_path_join(s->objects_dir, artifact_name);
  if (path == NULL) return false;
  anl_buf raw;
  anl_buf_init(&raw);
  bool missing = false;
  bool ok = mg_read_bounded(path, &raw, MG_ARTIFACT_MAX_BYTES, &missing);
  free(path);
  if (!ok) {
    anl_buf_free(&raw);
    if (missing_out != NULL) *missing_out = missing;
    return false;
  }
  const char *data = raw.data != NULL ? (const char *)raw.data : "";
  size_t len = raw.len;
  if (len == 0u || memchr(data, '\0', len) != NULL) {
    anl_buf_free(&raw);
    return false;
  }
  if (expected_artifact_hash != NULL) {
    char actual[65];
    mg_sha256_bytes(data, len, actual);
    if (strcmp(actual, expected_artifact_hash) != 0) {
      anl_buf_free(&raw);
      return false;
    }
  }
  /* Parse header up to the "--" delimiter line. */
  size_t pos = 0;
  size_t line_no = 0;
  size_t body_off = 0;
  size_t fragment_size = 0, origin_count = 0;
  char body_sha[65] = "";
  bool have_fragment_size = false, have_origin_count = false;
  bool have_body_sha = false;
  bool have_version = false, have_module = false, have_source = false;
  bool have_interface = false, have_key = false;
  bool header_ok = true;
  while (pos < len) {
    size_t end = pos;
    while (end < len && data[end] != '\n') end++;
    if (end >= len) {
      header_ok = false;
      break;
    }
    mg_line line = {data + pos, end - pos};
    pos = end + 1u;
    line_no++;
    size_t off = 0;
    if (line_no == 1u) {
      if (!(line.len == strlen("anlangc-module-object 1") &&
            memcmp(line.s, "anlangc-module-object 1", line.len) == 0))
        header_ok = false;
    } else if (line.len == 2u && memcmp(line.s, "--", 2u) == 0) {
      body_off = pos;
      break;
    } else if (mg_line_has_prefix(line, "version=", &off)) {
      if (have_version || line.len - off != strlen(ANLANG_VERSION_STRING) ||
          memcmp(line.s + off, ANLANG_VERSION_STRING, line.len - off) != 0)
        header_ok = false;
      have_version = true;
    } else if (mg_line_has_prefix(line, "module=", &off)) {
      char *module = NULL;
      if (have_module ||
          !mg_decode_token_alloc(line.s + off, line.len - off, &module) ||
          strcmp(module, q->module_id) != 0)
        header_ok = false;
      free(module);
      have_module = true;
    } else if (mg_line_has_prefix(line, "source_hash=", &off)) {
      if (have_source || line.len - off != 64u ||
          memcmp(line.s + off, q->source_hash, 64u) != 0)
        header_ok = false;
      have_source = true;
    } else if (mg_line_has_prefix(line, "interface_hash=", &off)) {
      if (have_interface || line.len - off != 64u ||
          memcmp(line.s + off, q->interface_hash, 64u) != 0)
        header_ok = false;
      have_interface = true;
    } else if (mg_line_has_prefix(line, "key=", &off)) {
      if (have_key || line.len - off != 64u ||
          memcmp(line.s + off, q->key, 64u) != 0)
        header_ok = false;
      have_key = true;
    } else if (mg_line_has_prefix(line, "fragment_size=", &off)) {
      uint64_t v = 0;
      if (have_fragment_size ||
          !mg_parse_u64_span(line.s + off, line.len - off, &v) ||
          v > (uint64_t)MG_ARTIFACT_MAX_BYTES)
        header_ok = false;
      else {
        have_fragment_size = true;
        fragment_size = (size_t)v;
      }
    } else if (mg_line_has_prefix(line, "origin_count=", &off)) {
      uint64_t v = 0;
      if (have_origin_count ||
          !mg_parse_u64_span(line.s + off, line.len - off, &v) ||
          v > (uint64_t)MG_MAX_ORIGINS)
        header_ok = false;
      else {
        have_origin_count = true;
        origin_count = (size_t)v;
      }
    } else if (mg_line_has_prefix(line, "body_sha256=", &off)) {
      if (have_body_sha || line.len - off != 64u ||
          !mg_hex64_valid(line.s + off, 64u))
        header_ok = false;
      else {
        have_body_sha = true;
        memcpy(body_sha, line.s + off, 64u);
        body_sha[64] = '\0';
      }
    } else if (line_no > 1u) {
      header_ok = false;
    }
    if (!header_ok) break;
  }
  if (!header_ok || body_off == 0u || !have_fragment_size ||
      !have_origin_count || !have_body_sha || !have_version ||
      !have_module || !have_source || !have_interface || !have_key ||
      fragment_size > len - body_off) {
    anl_buf_free(&raw);
    return false;
  }
  size_t body_len = len - body_off;
  char actual_body_sha[65];
  mg_sha256_bytes(data + body_off, body_len, actual_body_sha);
  if (strcmp(actual_body_sha, body_sha) != 0) {
    anl_buf_free(&raw);
    return false;
  }
  anl_module_graph_origin *origins = NULL;
  if (origin_count > 0u) {
    origins = (anl_module_graph_origin *)calloc(origin_count, sizeof *origins);
    if (origins == NULL) {
      anl_buf_free(&raw);
      return false;
    }
  }
  size_t opos = body_off + fragment_size;
  size_t parsed = 0;
  bool origins_ok = true;
  while (opos < len) {
    size_t end = opos;
    while (end < len && data[end] != '\n') end++;
    if (end >= len || parsed >= origin_count) {
      origins_ok = false;
      break;
    }
    mg_line line = {data + opos, end - opos};
    opos = end + 1u;
    size_t off = 0;
    if (!mg_line_has_prefix(line, "o ", &off)) {
      origins_ok = false;
      break;
    }
    size_t fields[4] = {0};
    const char *p = line.s + off;
    size_t rem = line.len - off;
    bool fields_ok = true;
    for (size_t f = 0; f < 4u; ++f) {
      size_t endf = 0;
      while (endf < rem && p[endf] != ' ') endf++;
      if (endf == 0u) {
        fields_ok = false;
        break;
      }
      uint64_t v = 0;
      if (!mg_parse_u64_span(p, endf, &v)) {
        fields_ok = false;
        break;
      }
      fields[f] = (size_t)v;
      if (f < 3u) {
        if (endf >= rem) {
          fields_ok = false;
          break;
        }
        p += endf + 1u;
        rem -= endf + 1u;
      } else {
        if (endf >= rem) {
          fields_ok = false;
          break;
        }
        p += endf + 1u;
        rem -= endf + 1u;
      }
    }
    if (!fields_ok || rem == 0u) {
      origins_ok = false;
      break;
    }
    char *file = NULL;
    size_t file_len = 0;
    if (!mg_parse_hex_field(p, rem, &file)) {
      origins_ok = false;
      break;
    }
    (void)file_len;
    if (fields[0] > fields[1] || fields[1] > fragment_size ||
        fields[2] == 0u || fields[3] == 0u) {
      free(file);
      origins_ok = false;
      break;
    }
    origins[parsed].out_start = fields[0];
    origins[parsed].out_end = fields[1];
    origins[parsed].line = fields[2];
    origins[parsed].col = fields[3];
    origins[parsed].file = mg_strdup(file);
    free(file);
    if (origins[parsed].file == NULL) {
      origins_ok = false;
      break;
    }
    parsed++;
  }
  if (!origins_ok || parsed != origin_count) {
    anl_module_graph_origins_free(origins, parsed);
    anl_buf_free(&raw);
    return false;
  }
  if (!mg_append(fragment_out, data + body_off, fragment_size)) {
    anl_module_graph_origins_free(origins, parsed);
    anl_buf_free(&raw);
    return false;
  }
  *origins_out = origins;
  *origin_count_out = parsed;
  anl_buf_free(&raw);
  return true;
}

/* --- session lifecycle -------------------------------------------------- */

anl_module_graph_session *anl_module_graph_session_new(
    const char *entry_path, const char *output_path) {
  anl_module_graph_session *s =
      (anl_module_graph_session *)calloc(1, sizeof *s);
  if (s == NULL) return NULL;
  const char *root = getenv("ANLANG_MODULE_GRAPH_DIR");
  char *root_owned = NULL;
  if (root == NULL || root[0] == '\0') {
    const char *xdg = getenv("XDG_CACHE_HOME");
    if (xdg != NULL && xdg[0] != '\0') {
      char *base = mg_path_join(xdg, "anlangc");
      if (base != NULL) root_owned = mg_path_join(base, "module-graph");
      free(base);
    }
    if (root_owned == NULL) {
      const char *home = getenv("HOME");
      if (home != NULL && home[0] != '\0') {
        char *base = mg_path_join(home, ".cache");
        if (base != NULL) {
          char *base2 = mg_path_join(base, "anlangc");
          free(base);
          if (base2 != NULL) root_owned = mg_path_join(base2, "module-graph");
          free(base2);
        }
      }
    }
    if (root_owned == NULL) {
      const char *tmp = getenv("TMPDIR");
      if (tmp == NULL || tmp[0] == '\0') tmp = "/tmp";
      root_owned = mg_path_join(tmp, "anlangc-module-graph");
    }
    root = root_owned;
  }
  if (root == NULL) {
    free(s);
    return NULL;
  }
  s->cache_root = mg_strdup(root);
  free(root_owned);
  s->objects_dir = mg_path_join(s->cache_root, "objects");
  s->graphs_dir = mg_path_join(s->cache_root, "graphs");
  if (s->cache_root == NULL || s->objects_dir == NULL ||
      s->graphs_dir == NULL) {
    anl_module_graph_session_free(s);
    return NULL;
  }
  s->can_write = mg_mkdirs(s->objects_dir) && mg_mkdirs(s->graphs_dir);
  s->entry_path = mg_canonical_path(entry_path);
  s->output_path = mg_canonical_path(output_path);
  if (s->entry_path == NULL || s->output_path == NULL) {
    anl_module_graph_session_free(s);
    return NULL;
  }
  anl_sha256_ctx ctx;
  anl_sha256_init(&ctx);
  mg_hash_field_bytes(&ctx, "entry", s->entry_path, strlen(s->entry_path));
  mg_hash_field_bytes(&ctx, "output", s->output_path, strlen(s->output_path));
  char mkey[65];
  anl_sha256_final_hex(&ctx, mkey);
  char name[80];
  snprintf(name, sizeof name, "%s.manifest", mkey);
  s->manifest_path = mg_path_join(s->graphs_dir, name);
  if (s->manifest_path == NULL) {
    anl_module_graph_session_free(s);
    return NULL;
  }
  if (!mg_load_manifest_entries(s, &s->prev, &s->prev_count,
                                &s->manifest_invalid)) {
    s->manifest_invalid = true;
  }
  s->manifest_present = s->prev_count > 0u || s->manifest_invalid;
  return s;
}

static void mg_record_free(mg_record *r) {
  if (r == NULL) return;
  free(r->module_id);
  free(r->module_path);
  for (size_t i = 0; i < r->dep_count; ++i) {
    free(r->dep_ids[i]);
    free(r->dep_keys[i]);
  }
  free(r->dep_ids);
  free(r->dep_keys);
  memset(r, 0, sizeof *r);
}

void anl_module_graph_session_free(anl_module_graph_session *s) {
  if (s == NULL) return;
  if (g_active_module_graph == s) g_active_module_graph = NULL;
  free(s->cache_root);
  free(s->objects_dir);
  free(s->graphs_dir);
  free(s->manifest_path);
  free(s->entry_path);
  free(s->output_path);
  for (size_t i = 0; i < s->record_count; ++i) mg_record_free(&s->records[i]);
  free(s->records);
  mg_prev_list_free(s->prev, s->prev_count);
  free(s);
}

static bool mg_compute_key(const anl_module_graph_query *q, char out[65]) {
  anl_sha256_ctx ctx;
  anl_sha256_init(&ctx);
  mg_hash_field_bytes(&ctx, "schema", "anlang-module-object-v1",
                      strlen("anlang-module-object-v1"));
  mg_hash_field_bytes(&ctx, "version", ANLANG_VERSION_STRING,
                      strlen(ANLANG_VERSION_STRING));
  mg_hash_field_bytes(&ctx, "module", q->module_id, strlen(q->module_id));
  mg_hash_field_bytes(&ctx, "path", q->module_path, strlen(q->module_path));
  const char *root = q->is_root ? "1" : "0";
  mg_hash_field_bytes(&ctx, "root", root, 1u);
  mg_hash_field_bytes(&ctx, "source", q->source_hash, strlen(q->source_hash));
  mg_hash_field_bytes(&ctx, "interface", q->interface_hash,
                      strlen(q->interface_hash));
  mg_hash_field_bytes(&ctx, "imports",
                      q->imports_desc != NULL ? q->imports_desc : "",
                      q->imports_desc != NULL ? q->imports_desc_len : 0u);
  anl_sha256_final_hex(&ctx, out);
  return true;
}

static mg_record *mg_find_record(anl_module_graph_session *s,
                                 const char *module_id) {
  for (size_t i = 0; i < s->record_count; ++i)
    if (strcmp(s->records[i].module_id, module_id) == 0)
      return &s->records[i];
  return NULL;
}

static mg_record *mg_add_record(anl_module_graph_session *s,
                                const anl_module_graph_query *q) {
  if (s->record_count >= MG_MAX_MODULES) return NULL;
  if (s->record_count == s->record_cap) {
    size_t ncap = s->record_cap == 0u ? 16u : s->record_cap * 2u;
    if (ncap > MG_MAX_MODULES) ncap = MG_MAX_MODULES;
    mg_record *grown = (mg_record *)realloc(s->records, ncap * sizeof *grown);
    if (grown == NULL) return NULL;
    s->records = grown;
    s->record_cap = ncap;
  }
  mg_record *r = &s->records[s->record_count];
  memset(r, 0, sizeof *r);
  r->module_id = mg_strdup(q->module_id);
  r->module_path = mg_strdup(q->module_path);
  if (r->module_id == NULL || r->module_path == NULL) {
    mg_record_free(r);
    return NULL;
  }
  if (q->dep_count > 0u) {
    r->dep_ids = (char **)calloc(q->dep_count, sizeof(char *));
    r->dep_keys = (char **)calloc(q->dep_count, sizeof(char *));
    if (r->dep_ids == NULL || r->dep_keys == NULL) {
      mg_record_free(r);
      return NULL;
    }
    for (size_t i = 0; i < q->dep_count; ++i) {
      r->dep_ids[i] = mg_strdup(q->dep_ids != NULL && q->dep_ids[i] != NULL
                                    ? q->dep_ids[i]
                                    : "");
      r->dep_keys[i] = mg_strdup(q->dep_keys != NULL && q->dep_keys[i] != NULL
                                     ? q->dep_keys[i]
                                     : "");
      if (r->dep_ids[i] == NULL || r->dep_keys[i] == NULL) {
        r->dep_count = i + 1u;
        mg_record_free(r);
        return NULL;
      }
    }
    r->dep_count = q->dep_count;
  }
  memset(r->source_hash, 0, sizeof r->source_hash);
  memset(r->interface_hash, 0, sizeof r->interface_hash);
  memset(r->key, 0, sizeof r->key);
  if (q->source_hash != NULL) memcpy(r->source_hash, q->source_hash, 65u);
  if (q->interface_hash != NULL)
    memcpy(r->interface_hash, q->interface_hash, 65u);
  memcpy(r->key, q->key, 65u);
  r->is_root = q->is_root;
  memcpy(r->artifact, q->key, 65u);
  memcpy(r->artifact + 64u, ".anlmo", 7u);
  s->record_count++;
  return r;
}

bool anl_module_graph_begin_module(
    anl_module_graph_session *s, anl_module_graph_query *q,
    anl_buf *fragment_out, anl_module_graph_origin **origins_out,
    size_t *origin_count_out, bool *hit_out) {
  if (origins_out != NULL) *origins_out = NULL;
  if (origin_count_out != NULL) *origin_count_out = 0u;
  if (hit_out != NULL) *hit_out = false;
  if (s == NULL || q == NULL) return false;
  mg_compute_key(q, q->key);
  mg_record *r = mg_find_record(s, q->module_id);
  if (r != NULL) {
    if (strcmp(r->key, q->key) != 0) return true;
    anl_buf tmp;
    anl_buf_init(&tmp);
    anl_module_graph_origin *origins = NULL;
    size_t ocount = 0;
    bool hit = mg_load_artifact_data(s, r->artifact, NULL, q, &tmp, &origins,
                                     &ocount, NULL);
    if (hit) {
      if (!mg_append(fragment_out, tmp.data, tmp.len)) {
        anl_module_graph_origins_free(origins, ocount);
        anl_buf_free(&tmp);
        return false;
      }
      if (origins_out != NULL) *origins_out = origins;
      else anl_module_graph_origins_free(origins, ocount);
      if (origin_count_out != NULL) *origin_count_out = ocount;
      if (hit_out != NULL) *hit_out = true;
    } else {
      anl_buf_free(&tmp);
    }
    return true;
  }
  r = mg_add_record(s, q);
  if (r == NULL) return false;
  const mg_prev_entry *prev = mg_find_prev(s, q->module_id);
  const char *reason = NULL;
  bool reuse = false;
  const char *prev_artifact = NULL;
  const char *prev_hash = NULL;
  if (prev == NULL) {
    reason = s->manifest_invalid ? "manifest-invalid" : "new";
  } else if (strcmp(prev->key, q->key) != 0) {
    if (strcmp(prev->interface_hash, q->interface_hash) != 0)
      reason = "interface-changed";
    else if (strcmp(prev->source_hash, q->source_hash) != 0)
      reason = "source-changed";
    else
      reason = "dependency-changed";
    snprintf(r->artifact, sizeof r->artifact, "%s.anlmo", q->key);
  } else if (!mg_artifact_name_valid(prev->artifact, strlen(prev->artifact),
                                      prev->key)) {
    reason = "manifest-invalid";
  } else {
    prev_artifact = prev->artifact;
    prev_hash = prev->artifact_hash;
    anl_buf tmp;
    anl_buf_init(&tmp);
    anl_module_graph_origin *origins = NULL;
    size_t ocount = 0;
    bool missing = false;
    bool ok = mg_load_artifact_data(s, prev_artifact, prev_hash, q, &tmp,
                                    &origins, &ocount, &missing);
    if (ok) {
      reuse = true;
      reason = "unchanged";
      memcpy(r->artifact, prev->artifact, sizeof r->artifact);
      memcpy(r->artifact_hash, prev->artifact_hash, 65u);
      r->artifact_ready = true;
      if (!mg_append(fragment_out, tmp.data, tmp.len)) {
        anl_module_graph_origins_free(origins, ocount);
        anl_buf_free(&tmp);
        return false;
      }
      if (origins_out != NULL) *origins_out = origins;
      else anl_module_graph_origins_free(origins, ocount);
      if (origin_count_out != NULL) *origin_count_out = ocount;
      if (hit_out != NULL) *hit_out = true;
    } else {
      reason = missing ? "artifact-missing" : "artifact-corrupt";
    }
    anl_buf_free(&tmp);
  }
  r->reused = reuse;
  snprintf(r->reason, sizeof r->reason, "%s", reason != NULL ? reason : "new");
  if (!reuse) {
    r->artifact_ready = false;
    snprintf(r->artifact, sizeof r->artifact, "%s.anlmo", q->key);
  }
  return true;
}

bool anl_module_graph_end_module(
    anl_module_graph_session *s, const anl_module_graph_query *q,
    const char *fragment, size_t fragment_len,
    const anl_module_graph_origin *origins, size_t origin_count) {
  if (s == NULL || q == NULL) return false;
  mg_record *r = mg_find_record(s, q->module_id);
  if (r == NULL) return false;
  anl_buf body;
  anl_buf_init(&body);
  bool ok = mg_append(&body, fragment, fragment_len);
  for (size_t i = 0; i < origin_count && ok; ++i) {
    const anl_module_graph_origin *o = &origins[i];
    char *file_hex = NULL;
    const char *file = o->file != NULL ? o->file : "";
    if (!mg_hex_encode_alloc(file, strlen(file), &file_hex)) {
      ok = false;
      break;
    }
    char line[256];
    int n = snprintf(line, sizeof line, "o %zu %zu %zu %zu ",
                     o->out_start, o->out_end, o->line, o->col);
    if (n <= 0 || (size_t)n >= sizeof line) {
      free(file_hex);
      ok = false;
      break;
    }
    ok = mg_append(&body, line, (size_t)n) && mg_append_str(&body, file_hex) &&
         mg_append_byte(&body, (unsigned char)'\n');
    free(file_hex);
  }
  if (ok) {
    char body_sha[65];
    mg_sha256_bytes(body.data != NULL ? body.data : (const unsigned char *)"",
                    body.len, body_sha);
    anl_buf artifact;
    anl_buf_init(&artifact);
    char *module_tok = NULL;
    if (!mg_encode_token_alloc(q->module_id, &module_tok)) {
      ok = false;
    }
    if (ok) {
      ok = mg_append_str(&artifact, "anlangc-module-object 1\n") &&
           mg_append_str(&artifact, "version=") &&
           mg_append_str(&artifact, ANLANG_VERSION_STRING) &&
           mg_append_byte(&artifact, (unsigned char)'\n') &&
           mg_append_str(&artifact, "module=") &&
           mg_append_str(&artifact, module_tok) &&
           mg_append_byte(&artifact, (unsigned char)'\n') &&
           mg_append_str(&artifact, "source_hash=") &&
           mg_append(&artifact, q->source_hash, 64u) &&
           mg_append_byte(&artifact, (unsigned char)'\n') &&
           mg_append_str(&artifact, "interface_hash=") &&
           mg_append(&artifact, q->interface_hash, 64u) &&
           mg_append_byte(&artifact, (unsigned char)'\n') &&
           mg_append_str(&artifact, "key=") &&
           mg_append(&artifact, q->key, 64u) &&
           mg_append_byte(&artifact, (unsigned char)'\n');
    }
    free(module_tok);
    char num[64];
    if (ok) {
      int n = snprintf(num, sizeof num, "fragment_size=%zu\n", fragment_len);
      ok = n > 0 && (size_t)n < sizeof num && mg_append(&artifact, num, (size_t)n);
    }
    if (ok) {
      int n = snprintf(num, sizeof num, "origin_count=%zu\n", origin_count);
      ok = n > 0 && (size_t)n < sizeof num && mg_append(&artifact, num, (size_t)n);
    }
    if (ok) {
      ok = mg_append_str(&artifact, "body_sha256=") &&
           mg_append_str(&artifact, body_sha) &&
           mg_append_str(&artifact, "\n--\n") &&
           mg_append(&artifact, body.data, body.len);
    }
    if (ok && s->can_write) {
      char *path = mg_path_join(s->objects_dir, r->artifact);
      if (path == NULL) {
        ok = false;
      } else {
        bool wrote = mg_write_atomic(
            path,
            artifact.data != NULL ? (const void *)artifact.data
                                  : (const void *)"",
            artifact.len);
        free(path);
        if (!wrote) {
          ok = false;
        } else {
          mg_sha256_bytes(
              artifact.data != NULL ? (const void *)artifact.data
                                    : (const void *)"",
              artifact.len, r->artifact_hash);
          r->artifact_ready = true;
        }
      }
    }
    anl_buf_free(&artifact);
  }
  anl_buf_free(&body);
  return ok;
}

void anl_module_graph_origins_free(anl_module_graph_origin *origins,
                                   size_t count) {
  if (origins == NULL) return;
  for (size_t i = 0; i < count; ++i) free(origins[i].file);
  free(origins);
}

/* --- manifest commit and reports ---------------------------------------- */

static int mg_record_cmp(const void *a, const void *b) {
  const mg_record *ra = *(const mg_record *const *)a;
  const mg_record *rb = *(const mg_record *const *)b;
  return strcmp(ra->module_id, rb->module_id);
}

bool anl_module_graph_commit(anl_module_graph_session *s) {
  if (s == NULL) return true;
  const mg_record **sorted = NULL;
  size_t n = 0;
  if (s->record_count > 0u) {
    sorted = (const mg_record **)calloc(s->record_count, sizeof *sorted);
    if (sorted == NULL) return false;
  }
  for (size_t i = 0; i < s->record_count; ++i) {
    if (!s->records[i].artifact_ready) continue;
    sorted[n++] = &s->records[i];
  }
  if (n > 1u) qsort(sorted, n, sizeof *sorted, mg_record_cmp);
  anl_buf body;
  anl_buf_init(&body);
  char *entry_hex = NULL;
  char *out_hex = NULL;
  const char *root_module = "";
  for (size_t i = 0; i < s->record_count; ++i)
    if (s->records[i].is_root) root_module = s->records[i].module_id;
  char *root_tok = NULL;
  bool ok = mg_encode_token_alloc(root_module, &root_tok);
  if (ok)
    ok = mg_hex_encode_alloc(s->entry_path, strlen(s->entry_path), &entry_hex);
  if (ok)
    ok = mg_hex_encode_alloc(s->output_path, strlen(s->output_path), &out_hex);
  if (ok) {
    ok = mg_append_str(&body, "anlangc-module-graph 1\n") &&
         mg_append_str(&body, "version=") &&
         mg_append_str(&body, ANLANG_VERSION_STRING) &&
         mg_append_byte(&body, (unsigned char)'\n') &&
         mg_append_str(&body, "entry_module=") &&
         mg_append_str(&body, root_tok != NULL ? root_tok : "") &&
         mg_append_byte(&body, (unsigned char)'\n') &&
         mg_append_str(&body, "entry_path_hex=") &&
         mg_append_str(&body, entry_hex != NULL ? entry_hex : "") &&
         mg_append_byte(&body, (unsigned char)'\n') &&
         mg_append_str(&body, "output_path_hex=") &&
         mg_append_str(&body, out_hex != NULL ? out_hex : "") &&
         mg_append_byte(&body, (unsigned char)'\n');
  }
  for (size_t i = 0; i < n && ok; ++i) {
    const mg_record *r = sorted[i];
    char *mod_tok = NULL;
    char *path_hex = NULL;
    if (!mg_encode_token_alloc(r->module_id, &mod_tok) ||
        !mg_hex_encode_alloc(r->module_path, strlen(r->module_path),
                             &path_hex)) {
      free(mod_tok);
      free(path_hex);
      ok = false;
      break;
    }
    ok = mg_append_str(&body, "entry module=") && mg_append_str(&body, mod_tok) &&
         mg_append_str(&body, " path_hex=") && mg_append_str(&body, path_hex) &&
         mg_append_str(&body, " source_hash=") &&
         mg_append(&body, r->source_hash, 64u) &&
         mg_append_str(&body, " interface_hash=") &&
         mg_append(&body, r->interface_hash, 64u) &&
         mg_append_str(&body, " key=") && mg_append(&body, r->key, 64u) &&
         mg_append_str(&body, " deps=");
    for (size_t d = 0; d < r->dep_count && ok; ++d) {
      if (d > 0u) ok = mg_append_byte(&body, (unsigned char)',');
      if (!ok) break;
      char *dep_tok = NULL;
      if (!mg_encode_token_alloc(r->dep_ids[d], &dep_tok)) {
        ok = false;
        break;
      }
      ok = mg_append_str(&body, dep_tok);
      free(dep_tok);
    }
    if (ok && r->dep_count == 0u) ok = mg_append_byte(&body, (unsigned char)'-');
    if (ok) ok = mg_append_str(&body, " dep_keys=");
    for (size_t d = 0; d < r->dep_count && ok; ++d) {
      if (d > 0u) ok = mg_append_byte(&body, (unsigned char)',');
      if (!ok) break;
      ok = mg_append_str(&body, r->dep_keys[d]);
    }
    if (ok && r->dep_count == 0u) ok = mg_append_byte(&body, (unsigned char)'-');
    if (ok) {
      ok = mg_append_str(&body, " artifact=") &&
           mg_append_str(&body, r->artifact) &&
           mg_append_str(&body, " artifact_hash=") &&
           mg_append(&body, r->artifact_hash, 64u) &&
           mg_append_byte(&body, (unsigned char)'\n');
    }
    free(mod_tok);
    free(path_hex);
  }
  free(root_tok);
  free(entry_hex);
  free(out_hex);
  free(sorted);
  if (!ok) {
    anl_buf_free(&body);
    return false;
  }
  char checksum[65];
  mg_sha256_bytes(body.data != NULL ? body.data : (const unsigned char *)"",
                  body.len, checksum);
  ok = mg_append_str(&body, "checksum=") && mg_append_str(&body, checksum) &&
       mg_append_byte(&body, (unsigned char)'\n');
  if (!ok) {
    anl_buf_free(&body);
    return false;
  }
  if (s->can_write) {
    anl_buf existing;
    anl_buf_init(&existing);
    bool missing = false;
    bool same = false;
    if (mg_read_bounded(s->manifest_path, &existing, MG_MANIFEST_MAX_BYTES,
                        &missing) &&
        existing.len == body.len &&
        (body.len == 0u || memcmp(existing.data, body.data, body.len) == 0))
      same = true;
    anl_buf_free(&existing);
    if (!same) {
      bool wrote = mg_write_atomic(
          s->manifest_path,
          body.data != NULL ? (const void *)body.data : (const void *)"",
          body.len);
      if (!wrote) ok = false;
    }
  }
  anl_buf_free(&body);
  return ok;
}

static bool mg_json_string(anl_buf *out, const char *s) {
  static const char hex[] = "0123456789abcdef";
  if (!mg_append_byte(out, (unsigned char)'"')) return false;
  if (s != NULL) {
    for (size_t i = 0; s[i] != '\0'; ++i) {
      unsigned char c = (unsigned char)s[i];
      if (c == '"' || c == '\\') {
        if (!mg_append_byte(out, (unsigned char)'\\') ||
            !mg_append_byte(out, c))
          return false;
      } else if (c == '\n') {
        if (!mg_append_str(out, "\\n")) return false;
      } else if (c == '\r') {
        if (!mg_append_str(out, "\\r")) return false;
      } else if (c == '\t') {
        if (!mg_append_str(out, "\\t")) return false;
      } else if (c < 32u) {
        char esc[6] = {'\\', 'u', '0', '0', hex[c >> 4], hex[c & 0x0fu]};
        if (!mg_append(out, esc, 6u)) return false;
      } else if (!mg_append_byte(out, c)) {
        return false;
      }
    }
  }
  return mg_append_byte(out, (unsigned char)'"');
}

int anl_module_graph_write_report(anl_module_graph_session *s,
                                  const char *json_path, bool log_lines) {
  if (s == NULL) return 0;
  const mg_record **sorted = NULL;
  if (s->record_count > 0u) {
    sorted = (const mg_record **)calloc(s->record_count, sizeof *sorted);
    if (sorted == NULL) return 1;
    for (size_t i = 0; i < s->record_count; ++i) sorted[i] = &s->records[i];
    qsort(sorted, s->record_count, sizeof *sorted, mg_record_cmp);
  }
  const char *root_module = "";
  for (size_t i = 0; i < s->record_count; ++i)
    if (s->records[i].is_root) root_module = s->records[i].module_id;
  if (json_path != NULL) {
    anl_buf out;
    anl_buf_init(&out);
    bool ok = mg_append_str(&out, "{\n  \"module_graph\": 1,\n  \"entry_module\": ") &&
              mg_json_string(&out, root_module) &&
              mg_append_str(&out, ",\n  \"entry_path\": ") &&
              mg_json_string(&out, s->entry_path) &&
              mg_append_str(&out, ",\n  \"output\": ") &&
              mg_json_string(&out, s->output_path) &&
              mg_append_str(&out, ",\n  \"manifest\": ") &&
              mg_json_string(&out, s->manifest_path) &&
              mg_append_str(&out, ",\n  \"modules\": [");
    for (size_t i = 0; i < s->record_count && ok; ++i) {
      const mg_record *r = sorted[i];
      ok = mg_append_str(&out, i == 0u ? "\n" : ",\n") &&
           mg_append_str(&out, "    {\n      \"module\": ") &&
           mg_json_string(&out, r->module_id) &&
           mg_append_str(&out, ",\n      \"path\": ") &&
           mg_json_string(&out, r->module_path) &&
           mg_append_str(&out, ",\n      \"status\": ") &&
           mg_json_string(&out, r->reused ? "reused" : "rebuilt") &&
           mg_append_str(&out, ",\n      \"reason\": ") &&
           mg_json_string(&out, r->reason) &&
           mg_append_str(&out, ",\n      \"source_hash\": ") &&
           mg_json_string(&out, r->source_hash) &&
           mg_append_str(&out, ",\n      \"interface_hash\": ") &&
           mg_json_string(&out, r->interface_hash) &&
           mg_append_str(&out, ",\n      \"key\": ") &&
           mg_json_string(&out, r->key) &&
           mg_append_str(&out, ",\n      \"artifact\": ") &&
           mg_json_string(&out, r->artifact) &&
           mg_append_str(&out, ",\n      \"artifact_hash\": ") &&
           mg_json_string(&out, r->artifact_hash) &&
           mg_append_str(&out, ",\n      \"dependencies\": [");
      for (size_t d = 0; d < r->dep_count && ok; ++d) {
        ok = mg_append_str(&out, d == 0u ? "" : ", ") &&
             mg_json_string(&out, r->dep_ids[d]);
      }
      if (ok)
        ok = mg_append_str(&out, "]\n    }");
    }
    if (ok) ok = mg_append_str(&out, s->record_count > 0u ? "\n  ],\n" : "],\n");
    if (ok) ok = mg_append_str(&out, "  \"rebuilt\": [");
    size_t rebuilt_count = 0;
    for (size_t i = 0; i < s->record_count && ok; ++i) {
      const mg_record *r = sorted[i];
      if (r->reused) continue;
      ok = mg_append_str(&out, rebuilt_count == 0u ? "" : ", ") &&
           mg_json_string(&out, r->module_id);
      if (ok) rebuilt_count++;
    }
    if (ok) ok = mg_append_str(&out, "],\n  \"reused\": [");
    size_t reused_count = 0;
    for (size_t i = 0; i < s->record_count && ok; ++i) {
      const mg_record *r = sorted[i];
      if (!r->reused) continue;
      ok = mg_append_str(&out, reused_count == 0u ? "" : ", ") &&
           mg_json_string(&out, r->module_id);
      if (ok) reused_count++;
    }
    char counts[128];
    int cn = snprintf(counts, sizeof counts,
                      "],\n  \"rebuilt_count\": %zu,\n  \"reused_count\": %zu\n}\n",
                      rebuilt_count, reused_count);
    if (ok && cn > 0 && (size_t)cn < sizeof counts)
      ok = mg_append(&out, counts, (size_t)cn);
    else
      ok = false;
    if (ok) {
      if (strcmp(json_path, "-") == 0) {
        if (out.len > 0u &&
            fwrite(out.data, 1, out.len, stdout) != out.len)
          ok = false;
      } else {
        ok = mg_write_atomic(
            json_path,
            out.data != NULL ? (const void *)out.data : (const void *)"",
            out.len);
      }
    }
    if (!ok) fprintf(stderr, "anlangc: cannot write module graph report '%s'\n",
                     json_path);
    anl_buf_free(&out);
    if (!ok) {
      free(sorted);
      return 1;
    }
  }
  if (log_lines) {
    for (size_t i = 0; i < s->record_count; ++i) {
      const mg_record *r = sorted[i];
      fprintf(stderr, "anlangc: module %s: %s (%s)\n", r->module_id,
              r->reused ? "reused" : "rebuilt", r->reason);
    }
  }
  free(sorted);
  return 0;
}
