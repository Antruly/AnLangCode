#include "anlangc/win_compat.h"
#include "anlangc/anl_manifest.h"
#include "anlangc/buf.h"
#include "anlangc/checked.h"
#include "anlangc/sha256.h"

#include <errno.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define MANIFEST_MAX_BYTES ((size_t)1048576u)
#define MANIFEST_MAX_ITEMS ((size_t)256u)
#define MANIFEST_RULE "MANIFEST"

static const char *manifest_vformat(anl_arena *arena, const char *fmt,
                                    va_list ap) {
  va_list copy;
  va_copy(copy, ap);
  int need = vsnprintf(NULL, 0, fmt, copy);
  va_end(copy);
  if (need < 0) {
    return NULL;
  }
  size_t n = (size_t)need;
  char *msg = (char *)anl_arena_alloc(arena, n + 1u, 1);
  if (msg == NULL) {
    return NULL;
  }
  vsnprintf(msg, n + 1u, fmt, ap);
  return msg;
}

static const char *manifest_format(anl_arena *arena, const char *fmt, ...) {
  va_list ap;
  va_start(ap, fmt);
  const char *msg = manifest_vformat(arena, fmt, ap);
  va_end(ap);
  return msg;
}

static anl_status manifest_emit(anl_arena *arena, anl_diag_list *diags,
                                anl_status status, anl_diag_code code,
                                size_t offset, const char *fmt, ...) {
  va_list ap;
  va_start(ap, fmt);
  const char *msg = manifest_vformat(arena, fmt, ap);
  va_end(ap);
  if (msg == NULL) {
    return ANL_ERR_OOM;
  }
  if (diags != NULL) {
    anl_diag d;
    d.code = code;
    d.rule = MANIFEST_RULE;
    d.node = 0;
    d.span.start = offset;
    d.span.end = offset;
    d.message = msg;
    if (!anl_diag_list_push(diags, d)) {
      return ANL_ERR_OOM;
    }
  }
  return status;
}

static bool ascii_alpha(unsigned char c) {
  return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z');
}

static bool ascii_digit(unsigned char c) {
  return c >= '0' && c <= '9';
}

static bool ident_start(unsigned char c) {
  return ascii_alpha(c) || c == '_';
}

static bool ident_char(unsigned char c) {
  return ascii_alpha(c) || ascii_digit(c) || c == '_' || c == '-';
}

typedef enum manifest_table {
  MANIFEST_TABLE_TOP = 0,
  MANIFEST_TABLE_PACKAGE,
  MANIFEST_TABLE_DEPENDENCIES,
  MANIFEST_TABLE_BUILD
} manifest_table;

typedef enum manifest_val_kind {
  MANIFEST_VAL_STRING = 0,
  MANIFEST_VAL_ARRAY,
  MANIFEST_VAL_INLINE_TABLE
} manifest_val_kind;

typedef struct manifest_str_item {
  const char *str;
  size_t len;
  size_t offset;
} manifest_str_item;

typedef struct manifest_inline_entry {
  const char *key;
  size_t key_offset;
  const char *str;
  size_t len;
  size_t value_offset;
} manifest_inline_entry;

typedef struct manifest_kv {
  manifest_table table;
  const char *key;
  size_t key_offset;
  manifest_val_kind kind;
  size_t val_offset;
  const char *str;
  size_t str_len;
  manifest_str_item *items;
  size_t item_count;
  manifest_inline_entry *entries;
  size_t entry_count;
} manifest_kv;

typedef struct manifest_parser {
  anl_arena *arena;
  anl_diag_list *diags;
  const char *src;
  size_t len;
  size_t pos;
  manifest_table table;
  bool seen_package;
  bool seen_dependencies;
  bool seen_build;
  size_t package_header_offset;
  manifest_kv *kvs;
  size_t kv_count;
  size_t kv_cap;
} manifest_parser;

static const char *manifest_kind_name(manifest_val_kind kind) {
  switch (kind) {
    case MANIFEST_VAL_STRING:
      return "string";
    case MANIFEST_VAL_ARRAY:
      return "array";
    case MANIFEST_VAL_INLINE_TABLE:
      return "inline table";
  }
  return "value";
}

static const char *manifest_table_name(manifest_table table) {
  switch (table) {
    case MANIFEST_TABLE_TOP:
      return "top-level";
    case MANIFEST_TABLE_PACKAGE:
      return "[package]";
    case MANIFEST_TABLE_DEPENDENCIES:
      return "[dependencies]";
    case MANIFEST_TABLE_BUILD:
      return "[build]";
  }
  return "table";
}

static anl_status mp_format_err(manifest_parser *p, anl_status status,
                                anl_diag_code code, size_t offset,
                                const char *fmt, ...) {
  va_list ap;
  va_start(ap, fmt);
  const char *msg = manifest_vformat(p->arena, fmt, ap);
  va_end(ap);
  if (msg == NULL) {
    return ANL_ERR_OOM;
  }
  if (p->diags != NULL) {
    anl_diag d;
    d.code = code;
    d.rule = MANIFEST_RULE;
    d.node = 0;
    size_t off = offset <= p->len ? offset : p->len;
    d.span.start = off;
    d.span.end = off;
    d.message = msg;
    if (!anl_diag_list_push(p->diags, d)) {
      return ANL_ERR_OOM;
    }
  }
  return status;
}

static anl_status mp_syntax(manifest_parser *p, size_t offset,
                            const char *fmt, ...) {
  va_list ap;
  va_start(ap, fmt);
  const char *msg = manifest_vformat(p->arena, fmt, ap);
  va_end(ap);
  if (msg == NULL) {
    return ANL_ERR_OOM;
  }
  if (p->diags != NULL) {
    anl_diag d;
    d.code = ANL_DIAG_FORMAT;
    d.rule = MANIFEST_RULE;
    d.node = 0;
    size_t off = offset <= p->len ? offset : p->len;
    d.span.start = off;
    d.span.end = off;
    d.message = msg;
    if (!anl_diag_list_push(p->diags, d)) {
      return ANL_ERR_OOM;
    }
  }
  return ANL_ERR_FORMAT;
}

static void manifest_kv_free(manifest_kv *kv) {
  free(kv->items);
  free(kv->entries);
  kv->items = NULL;
  kv->entries = NULL;
  kv->item_count = 0;
  kv->entry_count = 0;
}

static void manifest_parser_cleanup(manifest_parser *p) {
  for (size_t i = 0; i < p->kv_count; ++i) {
    manifest_kv_free(&p->kvs[i]);
  }
  free(p->kvs);
  p->kvs = NULL;
  p->kv_count = 0;
  p->kv_cap = 0;
}

static char *manifest_copy_buf(anl_arena *arena, const anl_buf *buf) {
  const char *data = buf->data != NULL ? (const char *)buf->data : "";
  return anl_arena_strndup(arena, data, buf->len);
}

static bool is_hws(const char *src, size_t pos) {
  return src[pos] == ' ' || src[pos] == '\t';
}

static anl_status mp_skip_line_after_item(manifest_parser *p,
                                          const char *what) {
  while (p->pos < p->len && is_hws(p->src, p->pos)) {
    p->pos += 1u;
  }
  if (p->pos < p->len && p->src[p->pos] == '#') {
    while (p->pos < p->len && p->src[p->pos] != '\n' && p->src[p->pos] != '\r') {
      p->pos += 1u;
    }
  }
  if (p->pos >= p->len) {
    return ANL_OK;
  }
  if (p->src[p->pos] == '\n') {
    p->pos += 1u;
    return ANL_OK;
  }
  if (p->src[p->pos] == '\r') {
    if (p->pos + 1u < p->len && p->src[p->pos + 1u] == '\n') {
      p->pos += 2u;
      return ANL_OK;
    }
    return mp_syntax(p, p->pos,
                     "carriage return without newline is not supported");
  }
  return mp_syntax(p, p->pos, "unexpected trailing characters after %s",
                   what);
}

static anl_status mp_parse_string(manifest_parser *p, const char **out_str,
                                  size_t *out_len, size_t *out_offset) {
  size_t start = p->pos;
  p->pos += 1u;
  anl_buf b;
  anl_buf_init(&b);
  for (;;) {
    if (p->pos >= p->len) {
      anl_buf_free(&b);
      return mp_syntax(p, start, "unclosed string literal");
    }
    unsigned char c = (unsigned char)p->src[p->pos];
    if (c == '\n' || c == '\r') {
      anl_buf_free(&b);
      return mp_syntax(p, start, "unclosed string literal");
    }
    if (c == '"') {
      p->pos += 1u;
      break;
    }
    if (c == '\\') {
      size_t esc = p->pos;
      p->pos += 1u;
      if (p->pos >= p->len) {
        anl_buf_free(&b);
        return mp_syntax(p, esc, "unclosed string escape sequence");
      }
      unsigned char e = (unsigned char)p->src[p->pos];
      unsigned char decoded = 0;
      if (e == '"') decoded = '"';
      else if (e == '\\') decoded = '\\';
      else if (e == 'n') decoded = '\n';
      else if (e == 'r') decoded = '\r';
      else if (e == 't') decoded = '\t';
      else {
        anl_buf_free(&b);
        return mp_syntax(
            p, esc,
            "unsupported escape sequence (expected \\\", \\\\, \\n, \\r or \\t)");
      }
      if (!anl_buf_append_byte(&b, decoded)) {
        anl_buf_free(&b);
        return ANL_ERR_OOM;
      }
      p->pos += 1u;
      continue;
    }
    if (c < 0x20u && c != '\t') {
      anl_buf_free(&b);
      return mp_syntax(p, p->pos, "unescaped control character in string");
    }
    if (!anl_buf_append_byte(&b, c)) {
      anl_buf_free(&b);
      return ANL_ERR_OOM;
    }
    p->pos += 1u;
  }
  char *str = manifest_copy_buf(p->arena, &b);
  size_t len = b.len;
  anl_buf_free(&b);
  if (str == NULL) {
    return ANL_ERR_OOM;
  }
  *out_str = str;
  *out_len = len;
  *out_offset = start;
  return ANL_OK;
}

static anl_status mp_parse_array(manifest_parser *p, manifest_kv *kv) {
  size_t start = p->pos;
  p->pos += 1u;
  manifest_str_item *items = NULL;
  size_t count = 0;
  size_t cap = 0;
  while (p->pos < p->len && is_hws(p->src, p->pos)) {
    p->pos += 1u;
  }
  if (p->pos >= p->len) {
    free(items);
    return mp_syntax(p, start, "unclosed array (expected ']')");
  }
  if (p->src[p->pos] == '\n' || p->src[p->pos] == '\r') {
    free(items);
    return mp_syntax(p, start, "multi-line arrays are not supported");
  }
  if (p->src[p->pos] == ']') {
    p->pos += 1u;
    kv->items = items;
    kv->item_count = 0;
    kv->kind = MANIFEST_VAL_ARRAY;
    kv->val_offset = start;
    return ANL_OK;
  }
  for (;;) {
    while (p->pos < p->len && is_hws(p->src, p->pos)) {
      p->pos += 1u;
    }
    if (p->pos >= p->len) {
      free(items);
      return mp_syntax(p, start, "unclosed array (expected ']')");
    }
    char c = p->src[p->pos];
    if (c == '\n' || c == '\r') {
      free(items);
      return mp_syntax(p, start, "multi-line arrays are not supported");
    }
    if (count >= MANIFEST_MAX_ITEMS) {
      free(items);
      return mp_syntax(p, p->pos, "array exceeds 256 items");
    }
    if (c != '"') {
      free(items);
      return mp_syntax(p, p->pos,
                       "array elements must be double-quoted strings");
    }
    if (p->pos + 2u < p->len && p->src[p->pos + 1u] == '"' &&
        p->src[p->pos + 2u] == '"') {
      free(items);
      return mp_syntax(p, p->pos, "multi-line strings are not supported");
    }
    const char *str = NULL;
    size_t len = 0;
    size_t offset = 0;
    anl_status st = mp_parse_string(p, &str, &len, &offset);
    if (st != ANL_OK) {
      free(items);
      return st;
    }
    if (count == cap) {
      size_t ncap = cap == 0 ? 4u : cap * 2u;
      if (ncap > MANIFEST_MAX_ITEMS) {
        ncap = MANIFEST_MAX_ITEMS;
      }
      manifest_str_item *grown =
          (manifest_str_item *)realloc(items, ncap * sizeof(*items));
      if (grown == NULL) {
        free(items);
        return ANL_ERR_OOM;
      }
      items = grown;
      cap = ncap;
    }
    items[count].str = str;
    items[count].len = len;
    items[count].offset = offset;
    count += 1u;

    while (p->pos < p->len && is_hws(p->src, p->pos)) {
      p->pos += 1u;
    }
    if (p->pos >= p->len) {
      free(items);
      return mp_syntax(p, start, "unclosed array (expected ']')");
    }
    c = p->src[p->pos];
    if (c == '\n' || c == '\r') {
      free(items);
      return mp_syntax(p, start, "multi-line arrays are not supported");
    }
    if (c == ',') {
      p->pos += 1u;
      while (p->pos < p->len && is_hws(p->src, p->pos)) {
        p->pos += 1u;
      }
      if (p->pos >= p->len) {
        free(items);
        return mp_syntax(p, start, "unclosed array (expected ']')");
      }
      if (p->src[p->pos] == '\n' || p->src[p->pos] == '\r') {
        free(items);
        return mp_syntax(p, start, "multi-line arrays are not supported");
      }
      if (p->src[p->pos] == ']') {
        free(items);
        return mp_syntax(p, p->pos,
                         "trailing comma in array is not supported");
      }
      continue;
    }
    if (c == ']') {
      p->pos += 1u;
      break;
    }
    free(items);
    return mp_syntax(p, p->pos, "expected ',' or ']' in array");
  }
  kv->items = items;
  kv->item_count = count;
  kv->kind = MANIFEST_VAL_ARRAY;
  kv->val_offset = start;
  return ANL_OK;
}

static anl_status mp_parse_inline_table(manifest_parser *p, manifest_kv *kv) {
  size_t start = p->pos;
  p->pos += 1u;
  manifest_inline_entry *entries = NULL;
  size_t count = 0;
  size_t cap = 0;
  while (p->pos < p->len && is_hws(p->src, p->pos)) {
    p->pos += 1u;
  }
  if (p->pos >= p->len) {
    free(entries);
    return mp_syntax(p, start, "unclosed inline table (expected '}')");
  }
  if (p->src[p->pos] == '\n' || p->src[p->pos] == '\r') {
    free(entries);
    return mp_syntax(p, start, "multi-line inline tables are not supported");
  }
  if (p->src[p->pos] == '}') {
    p->pos += 1u;
    kv->entries = entries;
    kv->entry_count = 0;
    kv->kind = MANIFEST_VAL_INLINE_TABLE;
    kv->val_offset = start;
    return ANL_OK;
  }
  for (;;) {
    while (p->pos < p->len && is_hws(p->src, p->pos)) {
      p->pos += 1u;
    }
    if (p->pos >= p->len) {
      free(entries);
      return mp_syntax(p, start, "unclosed inline table (expected '}')");
    }
    if (p->src[p->pos] == '\n' || p->src[p->pos] == '\r') {
      free(entries);
      return mp_syntax(p, start, "multi-line inline tables are not supported");
    }
    size_t key_start = p->pos;
    unsigned char kc = (unsigned char)p->src[p->pos];
    if (kc == '"' || kc == '\'') {
      free(entries);
      return mp_syntax(p, key_start, "quoted keys are not supported");
    }
    if (!ident_start(kc)) {
      free(entries);
      return mp_syntax(p, key_start,
                       "invalid key in inline table (expected "
                       "[A-Za-z_][A-Za-z0-9_-]*)");
    }
    p->pos += 1u;
    while (p->pos < p->len && ident_char((unsigned char)p->src[p->pos])) {
      p->pos += 1u;
    }
    size_t key_len = p->pos - key_start;
    const char *key =
        anl_arena_strndup(p->arena, p->src + key_start, key_len);
    if (key == NULL) {
      free(entries);
      return ANL_ERR_OOM;
    }
    while (p->pos < p->len && is_hws(p->src, p->pos)) {
      p->pos += 1u;
    }
    if (p->pos < p->len && p->src[p->pos] == '.') {
      free(entries);
      return mp_syntax(p, p->pos, "dotted keys are not supported");
    }
    if (p->pos >= p->len || p->src[p->pos] != '=') {
      free(entries);
      return mp_syntax(p, p->pos < p->len ? p->pos : p->len,
                       "expected '=' after key '%s'", key);
    }
    p->pos += 1u;
    while (p->pos < p->len && is_hws(p->src, p->pos)) {
      p->pos += 1u;
    }
    if (p->pos >= p->len || p->src[p->pos] == '\n' ||
        p->src[p->pos] == '\r') {
      free(entries);
      return mp_syntax(p, p->pos < p->len ? p->pos : p->len,
                       "missing value for key '%s'", key);
    }
    if (p->src[p->pos] != '"') {
      free(entries);
      return mp_syntax(p, p->pos,
                       "inline table values must be double-quoted strings");
    }
    if (p->pos + 2u < p->len && p->src[p->pos + 1u] == '"' &&
        p->src[p->pos + 2u] == '"') {
      free(entries);
      return mp_syntax(p, p->pos, "multi-line strings are not supported");
    }
    const char *str = NULL;
    size_t len = 0;
    size_t value_offset = 0;
    anl_status st = mp_parse_string(p, &str, &len, &value_offset);
    if (st != ANL_OK) {
      free(entries);
      return st;
    }
    for (size_t i = 0; i < count; ++i) {
      if (strcmp(entries[i].key, key) == 0) {
        free(entries);
        return mp_format_err(p, ANL_ERR_CHECK, ANL_DIAG_DUPLICATE_NAME,
                             key_start,
                             "duplicate key '%s' in inline table", key);
      }
    }
    if (count == cap) {
      size_t ncap = cap == 0 ? 4u : cap * 2u;
      manifest_inline_entry *grown = (manifest_inline_entry *)realloc(
          entries, ncap * sizeof(*entries));
      if (grown == NULL) {
        free(entries);
        return ANL_ERR_OOM;
      }
      entries = grown;
      cap = ncap;
    }
    entries[count].key = key;
    entries[count].key_offset = key_start;
    entries[count].str = str;
    entries[count].len = len;
    entries[count].value_offset = value_offset;
    count += 1u;

    while (p->pos < p->len && is_hws(p->src, p->pos)) {
      p->pos += 1u;
    }
    if (p->pos >= p->len) {
      free(entries);
      return mp_syntax(p, start, "unclosed inline table (expected '}')");
    }
    char c = p->src[p->pos];
    if (c == '\n' || c == '\r') {
      free(entries);
      return mp_syntax(p, start, "multi-line inline tables are not supported");
    }
    if (c == ',') {
      p->pos += 1u;
      while (p->pos < p->len && is_hws(p->src, p->pos)) {
        p->pos += 1u;
      }
      if (p->pos >= p->len) {
        free(entries);
        return mp_syntax(p, start, "unclosed inline table (expected '}')");
      }
      if (p->src[p->pos] == '\n' || p->src[p->pos] == '\r') {
        free(entries);
        return mp_syntax(p, start,
                         "multi-line inline tables are not supported");
      }
      if (p->src[p->pos] == '}') {
        free(entries);
        return mp_syntax(p, p->pos,
                         "trailing comma in inline table is not supported");
      }
      continue;
    }
    if (c == '}') {
      p->pos += 1u;
      break;
    }
    free(entries);
    return mp_syntax(p, p->pos, "expected ',' or '}' in inline table");
  }
  kv->entries = entries;
  kv->entry_count = count;
  kv->kind = MANIFEST_VAL_INLINE_TABLE;
  kv->val_offset = start;
  return ANL_OK;
}

static anl_status mp_parse_assignment(manifest_parser *p) {
  size_t key_start = p->pos;
  unsigned char kc = (unsigned char)p->src[p->pos];
  if (kc == '"' || kc == '\'') {
    return mp_syntax(p, key_start, "quoted keys are not supported");
  }
  if (!ident_start(kc)) {
    return mp_syntax(p, key_start,
                     "invalid key (expected [A-Za-z_][A-Za-z0-9_-]*)");
  }
  p->pos += 1u;
  while (p->pos < p->len && ident_char((unsigned char)p->src[p->pos])) {
    p->pos += 1u;
  }
  size_t key_len = p->pos - key_start;
  const char *key = anl_arena_strndup(p->arena, p->src + key_start, key_len);
  if (key == NULL) {
    return ANL_ERR_OOM;
  }
  while (p->pos < p->len && is_hws(p->src, p->pos)) {
    p->pos += 1u;
  }
  if (p->pos < p->len && p->src[p->pos] == '.') {
    return mp_syntax(p, p->pos, "dotted keys are not supported");
  }
  if (p->pos >= p->len || p->src[p->pos] != '=') {
    return mp_syntax(p, p->pos < p->len ? p->pos : p->len,
                     "expected '=' after key '%s'", key);
  }
  p->pos += 1u;
  while (p->pos < p->len && is_hws(p->src, p->pos)) {
    p->pos += 1u;
  }
  if (p->pos >= p->len || p->src[p->pos] == '\n' ||
      p->src[p->pos] == '\r') {
    return mp_syntax(p, p->pos < p->len ? p->pos : p->len,
                     "missing value for key '%s'", key);
  }
  manifest_kv kv;
  memset(&kv, 0, sizeof kv);
  kv.table = p->table;
  kv.key = key;
  kv.key_offset = key_start;
  kv.val_offset = p->pos;
  char vc = p->src[p->pos];
  anl_status st = ANL_OK;
  if (vc == '"') {
    if (p->pos + 2u < p->len && p->src[p->pos + 1u] == '"' &&
        p->src[p->pos + 2u] == '"') {
      return mp_syntax(p, p->pos, "multi-line strings are not supported");
    }
    size_t offset = 0;
    st = mp_parse_string(p, &kv.str, &kv.str_len, &offset);
    kv.kind = MANIFEST_VAL_STRING;
  } else if (vc == '[') {
    st = mp_parse_array(p, &kv);
  } else if (vc == '{') {
    st = mp_parse_inline_table(p, &kv);
  } else if (vc == '\'') {
    st = mp_syntax(p, p->pos, "single-quoted strings are not supported");
  } else {
    st = mp_syntax(p, p->pos,
                   "unsupported value (expected a double-quoted string, "
                   "string array or inline table)");
  }
  if (st != ANL_OK) {
    manifest_kv_free(&kv);
    return st;
  }
  st = mp_skip_line_after_item(p, "value");
  if (st != ANL_OK) {
    manifest_kv_free(&kv);
    return st;
  }
  for (size_t i = 0; i < p->kv_count; ++i) {
    if (p->kvs[i].table == kv.table &&
        strcmp(p->kvs[i].key, kv.key) == 0) {
      manifest_kv_free(&kv);
      return mp_format_err(p, ANL_ERR_CHECK, ANL_DIAG_DUPLICATE_NAME,
                           key_start, "duplicate key '%s' in %s", kv.key,
                           manifest_table_name(kv.table));
    }
  }
  if (kv.table == MANIFEST_TABLE_DEPENDENCIES) {
    size_t dep_count = 0;
    for (size_t i = 0; i < p->kv_count; ++i) {
      if (p->kvs[i].table == MANIFEST_TABLE_DEPENDENCIES) {
        dep_count += 1u;
      }
    }
    if (dep_count >= MANIFEST_MAX_ITEMS) {
      manifest_kv_free(&kv);
      return mp_syntax(p, key_start, "dependencies table exceeds 256 entries");
    }
  }
  if (p->kv_count == p->kv_cap) {
    size_t ncap = p->kv_cap == 0 ? 8u : p->kv_cap * 2u;
    manifest_kv *grown =
        (manifest_kv *)realloc(p->kvs, ncap * sizeof(*p->kvs));
    if (grown == NULL) {
      manifest_kv_free(&kv);
      return ANL_ERR_OOM;
    }
    p->kvs = grown;
    p->kv_cap = ncap;
  }
  p->kvs[p->kv_count++] = kv;
  return ANL_OK;
}

static anl_status mp_parse_header(manifest_parser *p) {
  size_t start = p->pos;
  p->pos += 1u;
  if (p->pos < p->len && p->src[p->pos] == '[') {
    return mp_syntax(p, start,
                     "array tables '[[...]]' are not supported");
  }
  while (p->pos < p->len && is_hws(p->src, p->pos)) {
    p->pos += 1u;
  }
  if (p->pos >= p->len || p->src[p->pos] == '\n' ||
      p->src[p->pos] == '\r') {
    return mp_syntax(p, start, "unclosed table header (expected ']')");
  }
  unsigned char c = (unsigned char)p->src[p->pos];
  if (c == '"' || c == '\'') {
    return mp_syntax(p, p->pos, "quoted table headers are not supported");
  }
  if (!ident_start(c)) {
    return mp_syntax(p, p->pos,
                     "invalid table header name (expected [A-Za-z_][A-Za-z0-9_-]*)");
  }
  size_t name_start = p->pos;
  p->pos += 1u;
  while (p->pos < p->len && ident_char((unsigned char)p->src[p->pos])) {
    p->pos += 1u;
  }
  size_t name_len = p->pos - name_start;
  const char *name =
      anl_arena_strndup(p->arena, p->src + name_start, name_len);
  if (name == NULL) {
    return ANL_ERR_OOM;
  }
  while (p->pos < p->len && is_hws(p->src, p->pos)) {
    p->pos += 1u;
  }
  if (p->pos < p->len && p->src[p->pos] == '.') {
    return mp_syntax(p, p->pos, "dotted table headers are not supported");
  }
  if (p->pos >= p->len || p->src[p->pos] != ']') {
    return mp_syntax(p, p->pos < p->len ? p->pos : p->len,
                     "expected ']' to close table header");
  }
  p->pos += 1u;
  anl_status st = mp_skip_line_after_item(p, "table header");
  if (st != ANL_OK) {
    return st;
  }
  if (strcmp(name, "package") == 0) {
    if (p->seen_package) {
      return mp_format_err(p, ANL_ERR_CHECK, ANL_DIAG_DUPLICATE_NAME, start,
                           "duplicate table header '[package]'");
    }
    p->seen_package = true;
    p->package_header_offset = start;
    p->table = MANIFEST_TABLE_PACKAGE;
  } else if (strcmp(name, "dependencies") == 0) {
    if (p->seen_dependencies) {
      return mp_format_err(p, ANL_ERR_CHECK, ANL_DIAG_DUPLICATE_NAME, start,
                           "duplicate table header '[dependencies]'");
    }
    p->seen_dependencies = true;
    p->table = MANIFEST_TABLE_DEPENDENCIES;
  } else if (strcmp(name, "build") == 0) {
    if (p->seen_build) {
      return mp_format_err(p, ANL_ERR_CHECK, ANL_DIAG_DUPLICATE_NAME, start,
                           "duplicate table header '[build]'");
    }
    p->seen_build = true;
    p->table = MANIFEST_TABLE_BUILD;
  } else {
    return mp_format_err(p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, start,
                         "unknown table '[%s]' (expected [package], "
                         "[dependencies] or [build])",
                         name);
  }
  return ANL_OK;
}

static anl_status mp_parse_document(manifest_parser *p) {
  p->table = MANIFEST_TABLE_TOP;
  while (p->pos < p->len) {
    while (p->pos < p->len && is_hws(p->src, p->pos)) {
      p->pos += 1u;
    }
    if (p->pos >= p->len) {
      break;
    }
    char c = p->src[p->pos];
    if (c == '\n') {
      p->pos += 1u;
      continue;
    }
    if (c == '\r') {
      if (p->pos + 1u < p->len && p->src[p->pos + 1u] == '\n') {
        p->pos += 2u;
        continue;
      }
      return mp_syntax(p, p->pos,
                       "carriage return without newline is not supported");
    }
    if (c == '#') {
      while (p->pos < p->len && p->src[p->pos] != '\n' &&
             p->src[p->pos] != '\r') {
        p->pos += 1u;
      }
      continue;
    }
    anl_status st = c == '[' ? mp_parse_header(p) : mp_parse_assignment(p);
    if (st != ANL_OK) {
      return st;
    }
  }
  return ANL_OK;
}

typedef struct manifest_seg {
  size_t start;
  size_t len;
} manifest_seg;

static bool manifest_seg_is(const char *raw, manifest_seg seg,
                            const char *lit) {
  size_t n = strlen(lit);
  return seg.len == n && memcmp(raw + seg.start, lit, n) == 0;
}

static anl_status manifest_normalize_path(manifest_parser *p,
                                          const char *raw, size_t offset,
                                          const char *what, bool allow_parent,
                                          char **out_norm) {
  if (raw[0] == '\0') {
    return mp_format_err(
        p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, offset,
        "invalid %s '': expected a non-empty relative path", what);
  }
  if (raw[0] == '/' ||
      (raw[0] != '\0' && ascii_alpha((unsigned char)raw[0]) &&
       raw[1] == ':')) {
    return mp_format_err(
        p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, offset,
        "invalid %s '%s': absolute paths are not allowed (expected a "
        "relative path)",
        what, raw);
  }
  for (size_t i = 0; raw[i] != '\0'; ++i) {
    unsigned char c = (unsigned char)raw[i];
    if (c == '\\' || c == '~' || c == '$' || c == '*' || c == '?' ||
        c == '[') {
      return mp_format_err(
          p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, offset,
          "invalid %s '%s': forbidden character in path (expected '/' "
          "separators and no \\, ~, $, *, ? or [)",
          what, raw);
    }
  }
  manifest_seg *segs = NULL;
  size_t count = 0;
  size_t cap = 0;
  size_t i = 0;
  size_t raw_len = strlen(raw);
  while (i < raw_len) {
    size_t start = i;
    while (i < raw_len && raw[i] != '/') {
      i += 1u;
    }
    size_t len = i - start;
    if (i < raw_len) {
      i += 1u;
    }
    if (len == 0) {
      continue;
    }
    manifest_seg seg;
    seg.start = start;
    seg.len = len;
    if (manifest_seg_is(raw, seg, ".")) {
      continue;
    }
    if (manifest_seg_is(raw, seg, "..")) {
      if (allow_parent) {
        if (count > 0 && !manifest_seg_is(raw, segs[count - 1u], "..")) {
          count -= 1u;
        } else {
          if (count == cap) {
            size_t ncap = cap == 0 ? 8u : cap * 2u;
            manifest_seg *grown =
                (manifest_seg *)realloc(segs, ncap * sizeof(*segs));
            if (grown == NULL) {
              free(segs);
              return ANL_ERR_OOM;
            }
            segs = grown;
            cap = ncap;
          }
          segs[count++] = (manifest_seg){start, 2u};
        }
      } else {
        if (count == 0) {
          free(segs);
          return mp_format_err(
              p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, offset,
              "invalid %s '%s': path escapes the package root", what, raw);
        }
        count -= 1u;
      }
      continue;
    }
    if (count == cap) {
      size_t ncap = cap == 0 ? 8u : cap * 2u;
      manifest_seg *grown =
          (manifest_seg *)realloc(segs, ncap * sizeof(*segs));
      if (grown == NULL) {
        free(segs);
        return ANL_ERR_OOM;
      }
      segs = grown;
      cap = ncap;
    }
    segs[count++] = seg;
  }
  anl_buf norm;
  anl_buf_init(&norm);
  bool ok = true;
  for (size_t s = 0; s < count && ok; ++s) {
    if (s > 0) {
      ok = anl_buf_append_byte(&norm, (unsigned char)'/');
    }
    if (ok) {
      ok = anl_buf_append(&norm, raw + segs[s].start, segs[s].len);
    }
  }
  free(segs);
  if (!ok) {
    anl_buf_free(&norm);
    return ANL_ERR_OOM;
  }
  char *copy = manifest_copy_buf(p->arena, &norm);
  anl_buf_free(&norm);
  if (copy == NULL) {
    return ANL_ERR_OOM;
  }
  *out_norm = copy;
  return ANL_OK;
}

static bool manifest_path_within(const char *root, const char *path) {
  if (strcmp(root, path) == 0) {
    return true;
  }
  size_t rl = strlen(root);
  if (rl == 1u && root[0] == '/') {
    return path[0] == '/';
  }
  if (strncmp(root, path, rl) != 0) {
    return false;
  }
  return path[rl] == '/';
}

static char *manifest_join_root(const char *root, const char *rel) {
  size_t rl = strlen(root);
  size_t nl = strlen(rel);
  bool root_only_slash = (rl == 1u && root[0] == '/')
#ifdef _WIN32
                         || (rl == 3u && root[1] == ':' && root[2] == '/')
#endif
      ;
  size_t need = rl + (root_only_slash ? 0u : 1u) + nl + 1u;
  char *out = (char *)malloc(need);
  if (out == NULL) {
    return NULL;
  }
  memcpy(out, root, rl);
  size_t at = rl;
  if (!root_only_slash) {
    out[at++] = '/';
  }
  if (nl > 0u) {
    memcpy(out + at, rel, nl);
  }
  out[at + nl] = '\0';
  return out;
}

static anl_status manifest_resolve_path(manifest_parser *p,
                                        const char *root_dir,
                                        const char *rel, const char *what,
                                        const char *raw, size_t offset,
                                        bool require_dir, bool require_within,
                                        char **out_canon) {
  char *joined = manifest_join_root(root_dir, rel);
  if (joined == NULL) {
    return ANL_ERR_OOM;
  }
  errno = 0;
  char *resolved = realpath(joined, NULL);
  free(joined);
  if (resolved == NULL) {
    int err = errno;
    return mp_format_err(
        p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, offset,
        "invalid %s '%s': cannot resolve path (%s; expected an existing "
        "directory)",
        what, raw, strerror(err));
  }
  if (require_dir) {
    struct stat st;
    if (stat(resolved, &st) != 0 || !S_ISDIR(st.st_mode)) {
      free(resolved);
      return mp_format_err(
          p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, offset,
          "invalid %s '%s': not a directory (expected an existing "
          "directory)",
          what, raw);
    }
  }
  if (require_within && !manifest_path_within(root_dir, resolved)) {
    free(resolved);
    return mp_format_err(
        p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, offset,
        "invalid %s '%s': resolves outside the package root", what, raw);
  }
  size_t rlen = strlen(resolved);
  char *copy = anl_arena_strndup(p->arena, resolved, rlen);
  free(resolved);
  if (copy == NULL) {
    return ANL_ERR_OOM;
  }
  *out_canon = copy;
  return ANL_OK;
}

static anl_status manifest_check_contained(manifest_parser *p,
                                           const char *root_dir,
                                           const char *rel,
                                           const char *what,
                                           const char *raw, size_t offset) {
  char *joined = manifest_join_root(root_dir, rel);
  if (joined == NULL) {
    return ANL_ERR_OOM;
  }
  char *candidate = joined;
  for (;;) {
    errno = 0;
    char *resolved = realpath(candidate, NULL);
    if (resolved != NULL) {
      bool inside = manifest_path_within(root_dir, resolved);
      free(resolved);
      bool root_short = strcmp(candidate, root_dir) == 0;
      if (!inside) {
        free(candidate);
        return mp_format_err(
            p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, offset,
            "invalid %s '%s': resolves outside the package root", what, raw);
      }
      if (root_short) {
        break;
      }
      /* The remaining suffix has no '..' because lexical normalization
         removed them, so the unresolved tail stays inside root_dir. */
      free(candidate);
      return ANL_OK;
    }
    int err = errno;
    if (err != ENOENT && err != ENOTDIR) {
      free(candidate);
      return mp_format_err(
          p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, offset,
          "invalid %s '%s': cannot resolve path (%s; expected a path "
          "inside the package root)",
          what, raw, strerror(err));
    }
    struct stat lst;
    if (lstat(candidate, &lst) == 0) {
      free(candidate);
      return mp_format_err(
          p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, offset,
          "invalid %s '%s': cannot resolve path (%s; expected a path "
          "inside the package root)",
          what, raw, strerror(err));
    }
    if (strcmp(candidate, root_dir) == 0) {
      free(candidate);
      return mp_format_err(
          p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, offset,
          "invalid %s '%s': cannot resolve package root (%s)", what, raw,
          strerror(err));
    }
    char *slash = strrchr(candidate, '/');
    if (slash == NULL) {
      free(candidate);
      return ANL_ERR_OOM;
    }
    if (slash == candidate) {
      if (candidate[1] == '\0') {
        free(candidate);
        return mp_format_err(
            p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, offset,
            "invalid %s '%s': cannot resolve path (%s)", what, raw,
            strerror(err));
      }
      candidate[1] = '\0';
    } else {
      *slash = '\0';
    }
  }
  free(candidate);
  return ANL_OK;
}

static bool manifest_package_name_valid(const char *name) {
  if (name[0] == '\0') {
    return false;
  }
  if (!ident_start((unsigned char)name[0])) {
    return false;
  }
  for (size_t i = 1; name[i] != '\0'; ++i) {
    unsigned char c = (unsigned char)name[i];
    if (!ident_char(c) && c != '.') {
      return false;
    }
  }
  return true;
}

static bool manifest_version_valid(const char *version) {
  if (version[0] == '\0') {
    return false;
  }
  for (size_t i = 0; version[i] != '\0'; ++i) {
    unsigned char c = (unsigned char)version[i];
    if (!ascii_alpha(c) && !ascii_digit(c) && c != '.' && c != '+' &&
        c != '-') {
      return false;
    }
  }
  return true;
}

static bool manifest_name_reserved(const char *name) {
  return strcmp(name, "std") == 0 || strncmp(name, "std.", 4u) == 0;
}

typedef struct manifest_collected {
  manifest_kv *name_pkg;
  manifest_kv *name_top;
  manifest_kv *version_pkg;
  manifest_kv *entry_top;
  manifest_kv *out_top;
  manifest_kv *output_top;
  manifest_kv *out_build;
  manifest_kv *include_top;
  manifest_kv *include_pkg;
} manifest_collected;

static anl_status manifest_validate_path_field(manifest_parser *p,
                                               const char *root_dir,
                                               manifest_kv *kv,
                                               const char *what) {
  if (kv == NULL) {
    return ANL_OK;
  }
  if (kv->kind != MANIFEST_VAL_STRING) {
    return mp_format_err(
        p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, kv->val_offset,
        "invalid %s: expected a string path (got %s)", what,
        manifest_kind_name(kv->kind));
  }
  char *norm = NULL;
  anl_status st = manifest_normalize_path(p, kv->str, kv->val_offset, what,
                                          false, &norm);
  if (st != ANL_OK) {
    return st;
  }
  if (norm[0] == '\0') {
    return mp_format_err(
        p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, kv->val_offset,
        "invalid %s '%s': resolves to the package root (expected a path "
        "below the package root)",
        what, kv->str);
  }
  return manifest_check_contained(p, root_dir, norm, what, kv->str,
                                  kv->val_offset);
}

static anl_status manifest_validate(manifest_parser *p,
                                    const char *root_dir, anl_manifest *m) {
  manifest_collected c;
  memset(&c, 0, sizeof c);
  for (size_t i = 0; i < p->kv_count; ++i) {
    manifest_kv *kv = &p->kvs[i];
    switch (kv->table) {
      case MANIFEST_TABLE_TOP:
        if (strcmp(kv->key, "name") == 0) c.name_top = kv;
        else if (strcmp(kv->key, "entry") == 0) c.entry_top = kv;
        else if (strcmp(kv->key, "out") == 0) c.out_top = kv;
        else if (strcmp(kv->key, "output") == 0) c.output_top = kv;
        else if (strcmp(kv->key, "include") == 0) c.include_top = kv;
        else
          return mp_format_err(
              p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, kv->key_offset,
              "unknown key '%s' at top level (expected name, entry, out, "
              "output or include)",
              kv->key);
        break;
      case MANIFEST_TABLE_PACKAGE:
        if (strcmp(kv->key, "name") == 0) c.name_pkg = kv;
        else if (strcmp(kv->key, "version") == 0) c.version_pkg = kv;
        else if (strcmp(kv->key, "include") == 0) c.include_pkg = kv;
        else
          return mp_format_err(
              p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, kv->key_offset,
              "unknown key '%s' in [package] (expected name, version or "
              "include)",
              kv->key);
        break;
      case MANIFEST_TABLE_BUILD:
        if (strcmp(kv->key, "out") == 0) c.out_build = kv;
        else
          return mp_format_err(
              p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, kv->key_offset,
              "unknown key '%s' in [build] (expected out)", kv->key);
        break;
      case MANIFEST_TABLE_DEPENDENCIES:
        break;
    }
  }
  if (c.name_pkg != NULL && c.name_top != NULL) {
    manifest_kv *later =
        c.name_pkg->key_offset >= c.name_top->key_offset ? c.name_pkg
                                                         : c.name_top;
    return mp_format_err(
        p, ANL_ERR_CHECK, ANL_DIAG_DUPLICATE_NAME, later->key_offset,
        "'name' is declared both at top level and in [package] (choose one)");
  }
  if (c.include_top != NULL && c.include_pkg != NULL) {
    manifest_kv *later = c.include_pkg->key_offset >=
                                 c.include_top->key_offset
                             ? c.include_pkg
                             : c.include_top;
    return mp_format_err(
        p, ANL_ERR_CHECK, ANL_DIAG_DUPLICATE_NAME, later->key_offset,
        "'include' is declared both at top level and in [package] "
        "(choose one)");
  }
  manifest_kv *outs[3];
  size_t out_count = 0;
  if (c.out_top != NULL) outs[out_count++] = c.out_top;
  if (c.output_top != NULL) outs[out_count++] = c.output_top;
  if (c.out_build != NULL) outs[out_count++] = c.out_build;
  if (out_count > 1u) {
    manifest_kv *later = outs[0];
    for (size_t i = 1; i < out_count; ++i) {
      if (outs[i]->key_offset > later->key_offset) {
        later = outs[i];
      }
    }
    return mp_format_err(
        p, ANL_ERR_CHECK, ANL_DIAG_DUPLICATE_NAME, later->key_offset,
        "output path is declared more than once (out, output and "
        "[build].out are mutually exclusive)");
  }

  manifest_kv *name_kv = c.name_pkg != NULL ? c.name_pkg : c.name_top;
  if (name_kv == NULL) {
    if (p->seen_package) {
      return mp_format_err(
          p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID,
          p->package_header_offset,
          "[package] requires 'name' (expected [package].name or top-level "
          "name string)");
    }
    return mp_format_err(
        p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, 0,
        "manifest requires a package name (expected [package].name or "
        "top-level name string)");
  }
  if (name_kv->kind != MANIFEST_VAL_STRING) {
    return mp_format_err(
        p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, name_kv->val_offset,
        "invalid package name: expected a string (got %s)",
        manifest_kind_name(name_kv->kind));
  }
  if (!manifest_package_name_valid(name_kv->str)) {
    return mp_format_err(
        p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, name_kv->val_offset,
        "invalid package name '%s' (expected non-empty "
        "[A-Za-z_][A-Za-z0-9_.-]*)",
        name_kv->str);
  }
  if (manifest_name_reserved(name_kv->str)) {
    return mp_format_err(
        p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, name_kv->val_offset,
        "reserved package name '%s' ('std' and 'std.*' are not allowed)",
        name_kv->str);
  }
  m->name = name_kv->str;

  if (c.version_pkg != NULL) {
    if (c.version_pkg->kind != MANIFEST_VAL_STRING) {
      return mp_format_err(
          p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID,
          c.version_pkg->val_offset,
          "invalid version: expected a string (got %s)",
          manifest_kind_name(c.version_pkg->kind));
    }
    if (!manifest_version_valid(c.version_pkg->str)) {
      return mp_format_err(
          p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID,
          c.version_pkg->val_offset,
          "invalid version '%s' (expected non-empty [0-9A-Za-z.+-])",
          c.version_pkg->str);
    }
    m->version = c.version_pkg->str;
  } else {
    m->version = anl_arena_strndup(p->arena, "0.0.0", 5u);
    if (m->version == NULL) {
      return ANL_ERR_OOM;
    }
  }

  m->include_count = 0;
  manifest_kv *include_kv =
      c.include_top != NULL ? c.include_top : c.include_pkg;
  if (include_kv != NULL) {
    if (include_kv->kind != MANIFEST_VAL_ARRAY) {
      return mp_format_err(
          p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, include_kv->val_offset,
          "'include' must be an array of strings (got %s)",
          manifest_kind_name(include_kv->kind));
    }
    for (size_t i = 0; i < include_kv->item_count; ++i) {
      manifest_str_item *item = &include_kv->items[i];
      char *norm = NULL;
      anl_status st = manifest_normalize_path(
          p, item->str, item->offset, "'include' entry", false, &norm);
      if (st != ANL_OK) {
        return st;
      }
      if (norm[0] == '\0') {
        return mp_format_err(
            p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, item->offset,
            "invalid 'include' entry '%s': resolves to the package root "
            "(expected a subdirectory below the package root)",
            item->str);
      }
      char *canon = NULL;
      st = manifest_resolve_path(p, root_dir, norm, "'include' entry",
                                 item->str, item->offset, true, true, &canon);
      if (st != ANL_OK) {
        return st;
      }
      for (size_t j = 0; j < m->include_count; ++j) {
        if (strcmp(m->includes[j], canon) == 0) {
          return mp_format_err(
              p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, item->offset,
              "duplicate 'include' entry '%s': resolves to the same "
              "directory as an earlier entry",
              item->str);
        }
      }
      if (m->include_count >= MANIFEST_MAX_ITEMS) {
        return mp_syntax(p, item->offset, "'include' exceeds 256 items");
      }
      m->includes[m->include_count++] = canon;
    }
  }

  anl_status st = manifest_validate_path_field(p, root_dir, c.entry_top,
                                               "'entry'");
  if (st != ANL_OK) return st;
  manifest_kv *out_kv = out_count == 1u ? outs[0] : NULL;
  const char *out_what = "'out'";
  if (out_kv == c.output_top) {
    out_what = "'output'";
  } else if (out_kv == c.out_build) {
    out_what = "'[build].out'";
  }
  st = manifest_validate_path_field(p, root_dir, out_kv, out_what);
  if (st != ANL_OK) return st;

  m->dep_count = 0;
  for (size_t i = 0; i < p->kv_count; ++i) {
    manifest_kv *kv = &p->kvs[i];
    if (kv->table != MANIFEST_TABLE_DEPENDENCIES) {
      continue;
    }
    if (manifest_name_reserved(kv->key)) {
      return mp_format_err(
          p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, kv->key_offset,
          "reserved dependency name '%s' ('std' and 'std.*' are not "
          "allowed)",
          kv->key);
    }
    if (kv->kind != MANIFEST_VAL_INLINE_TABLE) {
      return mp_format_err(
          p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, kv->val_offset,
          "dependency '%s' must be an inline table { path = \"...\" } "
          "(got %s)",
          kv->key, manifest_kind_name(kv->kind));
    }
    manifest_inline_entry *path_entry = NULL;
    for (size_t j = 0; j < kv->entry_count; ++j) {
      manifest_inline_entry *entry = &kv->entries[j];
      if (strcmp(entry->key, "path") != 0) {
        return mp_format_err(
            p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, entry->key_offset,
            "unknown key '%s' in dependency '%s' (expected only "
            "path = \"...\")",
            entry->key, kv->key);
      }
      path_entry = entry;
    }
    if (path_entry == NULL) {
      return mp_format_err(
          p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, kv->val_offset,
          "dependency '%s' is missing 'path' (expected { path = \"...\" })",
          kv->key);
    }
    const char *what =
        manifest_format(p->arena, "dependency '%s' path", kv->key);
    if (what == NULL) {
      return ANL_ERR_OOM;
    }
    char *norm = NULL;
    st = manifest_normalize_path(p, path_entry->str,
                                 path_entry->value_offset, what, true, &norm);
    if (st != ANL_OK) {
      return st;
    }
    char *canon = NULL;
    st = manifest_resolve_path(p, root_dir, norm, what, path_entry->str,
                               path_entry->value_offset, true, false, &canon);
    if (st != ANL_OK) {
      return st;
    }
    if (strcmp(canon, root_dir) == 0) {
      return mp_format_err(
          p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID,
          path_entry->value_offset,
          "invalid %s '%s': resolves to the package root (self-dependency "
          "is not allowed)",
          what, path_entry->str);
    }
    for (size_t j = 0; j < m->include_count; ++j) {
      if (strcmp(canon, m->includes[j]) == 0) {
        return mp_format_err(
            p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID,
            path_entry->value_offset,
            "invalid %s '%s': resolves to the same directory as an "
            "'include' root",
            what, path_entry->str);
      }
    }
    for (size_t j = 0; j < m->dep_count; ++j) {
      if (strcmp(canon, m->deps[j].canonical_dir) == 0) {
        return mp_format_err(
            p, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID,
            path_entry->value_offset,
            "invalid %s '%s': resolves to the same directory as "
            "dependency '%s'",
            what, path_entry->str, m->deps[j].name);
      }
    }
    if (m->dep_count >= MANIFEST_MAX_ITEMS) {
      return mp_syntax(p, kv->key_offset,
                       "dependencies table exceeds 256 entries");
    }
    m->deps[m->dep_count].name = kv->key;
    m->deps[m->dep_count].canonical_dir = canon;
    m->dep_count += 1u;
  }
  return ANL_OK;
}

static int manifest_dep_cmp(const void *left, const void *right) {
  const anl_manifest_dep *a = (const anl_manifest_dep *)left;
  const anl_manifest_dep *b = (const anl_manifest_dep *)right;
  return strcmp(a->name, b->name);
}

static anl_status manifest_read_file(const char *path, anl_buf *out,
                                     bool *oversize, int *err_out) {
  *oversize = false;
  *err_out = 0;
  errno = 0;
  FILE *file = fopen(path, "rb");
  if (file == NULL) {
    *err_out = errno;
    return ANL_ERR_IO;
  }
  unsigned char chunk[4096];
  anl_status st = ANL_OK;
  for (;;) {
    size_t got = fread(chunk, 1, sizeof chunk, file);
    if (got > 0) {
      if (out->len > MANIFEST_MAX_BYTES ||
          got > MANIFEST_MAX_BYTES - out->len) {
        *oversize = true;
        break;
      }
      if (!anl_buf_append(out, chunk, got)) {
        st = ANL_ERR_OOM;
        break;
      }
    }
    if (got < sizeof chunk) {
      if (ferror(file) != 0) {
        *err_out = errno;
        st = ANL_ERR_IO;
      }
      break;
    }
  }
  if (fclose(file) != 0 && st == ANL_OK && !*oversize) {
    *err_out = errno;
    st = ANL_ERR_IO;
  }
  return st;
}

static bool manifest_utf8_valid(const unsigned char *s, size_t len,
                                size_t *bad_pos) {
  size_t i = 0;
  while (i < len) {
    unsigned char c = s[i];
    if (c < 0x80u) {
      i += 1u;
      continue;
    }
    if (c >= 0xC2u && c <= 0xDFu) {
      if (i + 1u >= len || (s[i + 1u] & 0xC0u) != 0x80u) {
        *bad_pos = i;
        return false;
      }
      i += 2u;
      continue;
    }
    if (c >= 0xE0u && c <= 0xEFu) {
      if (i + 2u >= len) {
        *bad_pos = i;
        return false;
      }
      unsigned char c1 = s[i + 1u];
      unsigned char c2 = s[i + 2u];
      if ((c1 & 0xC0u) != 0x80u || (c2 & 0xC0u) != 0x80u ||
          (c == 0xE0u && c1 < 0xA0u) || (c == 0xEDu && c1 >= 0xA0u)) {
        *bad_pos = i;
        return false;
      }
      i += 3u;
      continue;
    }
    if (c >= 0xF0u && c <= 0xF4u) {
      if (i + 3u >= len) {
        *bad_pos = i;
        return false;
      }
      unsigned char c1 = s[i + 1u];
      unsigned char c2 = s[i + 2u];
      unsigned char c3 = s[i + 3u];
      if ((c1 & 0xC0u) != 0x80u || (c2 & 0xC0u) != 0x80u ||
          (c3 & 0xC0u) != 0x80u || (c == 0xF0u && c1 < 0x90u) ||
          (c == 0xF4u && c1 >= 0x90u)) {
        *bad_pos = i;
        return false;
      }
      i += 4u;
      continue;
    }
    *bad_pos = i;
    return false;
  }
  return true;
}

static char *manifest_dirname_arena(anl_arena *arena, const char *path) {
  const char *slash = strrchr(path, '/');
  if (slash == NULL) {
    return anl_arena_strndup(arena, ".", 1u);
  }
  if (slash == path) {
    return anl_arena_strndup(arena, "/", 1u);
  }
#ifdef _WIN32
  if (slash == path + 2 && path[1] == ':') {
    return anl_arena_strndup(arena, path, 3u);
  }
#endif
  return anl_arena_strndup(arena, path, (size_t)(slash - path));
}

anl_status anl_manifest_load(anl_arena *arena, const char *manifest_path,
                             anl_manifest **out, anl_diag_list *diags) {
  if (out != NULL) {
    *out = NULL;
  }
  if (arena == NULL || manifest_path == NULL || out == NULL ||
      diags == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  errno = 0;
  char *canonical = realpath(manifest_path, NULL);
  if (canonical == NULL) {
    int err = errno;
    return manifest_emit(
        arena, diags, ANL_ERR_IO, ANL_DIAG_IO, 0,
        "cannot resolve manifest '%s': %s", manifest_path, strerror(err));
  }
  anl_buf raw;
  anl_buf_init(&raw);
  bool oversize = false;
  int read_err = 0;
  anl_status st = manifest_read_file(canonical, &raw, &oversize, &read_err);
  if (st != ANL_OK) {
    anl_status rs = manifest_emit(
        arena, diags, st,
        st == ANL_ERR_OOM ? ANL_DIAG_OUT_OF_MEMORY : ANL_DIAG_IO, 0,
        "cannot read manifest '%s': %s", canonical, strerror(read_err));
    free(canonical);
    anl_buf_free(&raw);
    return rs;
  }
  if (oversize) {
    anl_status rs = manifest_emit(
        arena, diags, ANL_ERR_FORMAT, ANL_DIAG_FORMAT, 0,
        "manifest '%s' exceeds the 1 MiB size limit", canonical);
    free(canonical);
    anl_buf_free(&raw);
    return rs;
  }
  const unsigned char *bytes = raw.data != NULL ? raw.data : NULL;
  if (bytes != NULL) {
    for (size_t i = 0; i < raw.len; ++i) {
      if (bytes[i] == 0) {
        anl_status rs = manifest_emit(
            arena, diags, ANL_ERR_FORMAT, ANL_DIAG_FORMAT, i,
            "manifest contains a NUL byte at offset %zu", i);
        free(canonical);
        anl_buf_free(&raw);
        return rs;
      }
    }
    size_t bad_pos = 0;
    if (!manifest_utf8_valid(bytes, raw.len, &bad_pos)) {
      anl_status rs = manifest_emit(
          arena, diags, ANL_ERR_FORMAT, ANL_DIAG_FORMAT, bad_pos,
          "manifest is not valid UTF-8 at offset %zu", bad_pos);
      free(canonical);
      anl_buf_free(&raw);
      return rs;
    }
  }
  const char *src = bytes != NULL ? (const char *)bytes : "";
  char *manifest_copy =
      anl_arena_strndup(arena, canonical, strlen(canonical));
  char *root_dir = manifest_dirname_arena(arena, canonical);
  free(canonical);
  if (manifest_copy == NULL || root_dir == NULL) {
    anl_buf_free(&raw);
    return ANL_ERR_OOM;
  }
  anl_manifest *m = (anl_manifest *)anl_arena_alloc(
      arena, sizeof(anl_manifest), _Alignof(anl_manifest));
  if (m == NULL) {
    anl_buf_free(&raw);
    return ANL_ERR_OOM;
  }
  memset(m, 0, sizeof *m);
  m->manifest_path = manifest_copy;
  m->root_dir = root_dir;
  anl_sha256_ctx sha;
  anl_sha256_init(&sha);
  if (raw.len > 0u) {
    anl_sha256_update(&sha, src, raw.len);
  }
  anl_sha256_final_hex(&sha, m->manifest_sha256);

  manifest_parser parser;
  memset(&parser, 0, sizeof parser);
  parser.arena = arena;
  parser.diags = diags;
  parser.src = src;
  parser.len = raw.len;
  parser.pos = 0;
  parser.table = MANIFEST_TABLE_TOP;
  st = mp_parse_document(&parser);
  if (st == ANL_OK) {
    st = manifest_validate(&parser, root_dir, m);
  }
  if (st == ANL_OK && m->dep_count > 1u) {
    qsort(m->deps, m->dep_count, sizeof(m->deps[0]), manifest_dep_cmp);
  }
  manifest_parser_cleanup(&parser);
  anl_buf_free(&raw);
  if (st != ANL_OK) {
    return st;
  }
  *out = m;
  return ANL_OK;
}

static char *manifest_abs_path(const char *path) {
  if (anl_path_is_absolute(path)) {
    size_t n = strlen(path);
    char *copy = (char *)malloc(n + 1u);
    if (copy != NULL) {
      memcpy(copy, path, n + 1u);
    }
    return copy;
  }
  char *cwd = getcwd(NULL, 0);
  if (cwd == NULL) {
    return NULL;
  }
  size_t cl = strlen(cwd);
  size_t pl = strlen(path);
  bool need_slash = !(cl == 1u && cwd[0] == '/');
  size_t total = cl + (need_slash ? 1u : 0u) + pl + 1u;
  char *out = (char *)malloc(total);
  if (out != NULL) {
    memcpy(out, cwd, cl);
    size_t at = cl;
    if (need_slash) {
      out[at++] = '/';
    }
    memcpy(out + at, path, pl);
    out[at + pl] = '\0';
  }
  free(cwd);
  return out;
}

static char *manifest_normalize_abs(const char *path) {
  manifest_seg *segs = NULL;
  size_t count = 0;
  size_t cap = 0;
  size_t len = strlen(path);
  size_t i = 0;
  while (i < len) {
    size_t start = i;
    while (i < len && path[i] != '/') {
      i += 1u;
    }
    size_t seg_len = i - start;
    if (i < len) {
      i += 1u;
    }
    if (seg_len == 0) {
      continue;
    }
    manifest_seg seg = {start, seg_len};
    if (manifest_seg_is(path, seg, ".")) {
      continue;
    }
    if (manifest_seg_is(path, seg, "..")) {
      if (count > 0) {
        count -= 1u;
      }
      continue;
    }
    if (count == cap) {
      size_t ncap = cap == 0 ? 8u : cap * 2u;
      manifest_seg *grown =
          (manifest_seg *)realloc(segs, ncap * sizeof(*segs));
      if (grown == NULL) {
        free(segs);
        return NULL;
      }
      segs = grown;
      cap = ncap;
    }
    segs[count++] = seg;
  }
  anl_buf out;
  anl_buf_init(&out);
  bool ok = anl_buf_append_byte(&out, (unsigned char)'/');
  for (size_t s = 0; s < count && ok; ++s) {
    if (s > 0) {
      ok = anl_buf_append_byte(&out, (unsigned char)'/');
    }
    if (ok) {
      ok = anl_buf_append(&out, path + segs[s].start, segs[s].len);
    }
  }
  free(segs);
  if (!ok) {
    anl_buf_free(&out);
    return NULL;
  }
  char *result = (char *)malloc(out.len + 1u);
  if (result != NULL) {
    memcpy(result, out.data, out.len);
    result[out.len] = '\0';
  }
  anl_buf_free(&out);
  return result;
}

static char *manifest_entry_dir(const char *entry_path) {
  char *abs = manifest_abs_path(entry_path);
  if (abs == NULL) {
    return NULL;
  }
  char *resolved_entry = realpath(abs, NULL);
  if (resolved_entry != NULL) {
    free(abs);
    abs = resolved_entry;
  }
  char *slash = strrchr(abs, '/');
  if (slash == NULL) {
    free(abs);
    return NULL;
  }
  if (slash == abs) {
    abs[1] = '\0';
#ifdef _WIN32
  } else if (slash == abs + 2 && abs[1] == ':') {
    abs[2] = '/';
    abs[3] = '\0';
#endif
  } else {
    *slash = '\0';
  }
  char *canon = realpath(abs, NULL);
  if (canon != NULL) {
    free(abs);
    return canon;
  }
  char *norm = manifest_normalize_abs(abs);
  free(abs);
  return norm;
}

anl_status anl_manifest_find_root(anl_arena *arena, const char *entry_path,
                                  char **out_manifest_path,
                                  char **out_root_dir,
                                  anl_diag_list *diags) {
  if (out_manifest_path != NULL) {
    *out_manifest_path = NULL;
  }
  if (out_root_dir != NULL) {
    *out_root_dir = NULL;
  }
  if (arena == NULL || entry_path == NULL || out_manifest_path == NULL ||
      out_root_dir == NULL || diags == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  char *dir = manifest_entry_dir(entry_path);
  if (dir == NULL) {
    return manifest_emit(
        arena, diags, ANL_ERR_OOM, ANL_DIAG_OUT_OF_MEMORY, 0,
        "cannot resolve directory of entry '%s'", entry_path);
  }
  for (;;) {
    size_t dlen = strlen(dir);
    bool at_root = dlen == 1u && dir[0] == '/';
#ifdef _WIN32
    if (dlen == 2u && dir[1] == ':' &&
        ((dir[0] >= 'A' && dir[0] <= 'Z') ||
         (dir[0] >= 'a' && dir[0] <= 'z'))) {
      at_root = true;
    }
    if (dlen == 3u && dir[1] == ':' && dir[2] == '/' &&
        ((dir[0] >= 'A' && dir[0] <= 'Z') ||
         (dir[0] >= 'a' && dir[0] <= 'z'))) {
      at_root = true;
    }
#endif
    const char *suffix = at_root ? "anlang.toml" : "/anlang.toml";
    size_t slen = strlen(suffix);
    char *candidate = (char *)malloc(dlen + slen + 1u);
    if (candidate == NULL) {
      free(dir);
      return ANL_ERR_OOM;
    }
    memcpy(candidate, dir, dlen);
    memcpy(candidate + dlen, suffix, slen + 1u);
    struct stat lst;
    errno = 0;
    if (lstat(candidate, &lst) == 0) {
      struct stat st;
      if (stat(candidate, &st) == 0 && S_ISREG(st.st_mode)) {
        errno = 0;
        char *real = realpath(candidate, NULL);
        if (real == NULL) {
          int err = errno;
          anl_status rs = manifest_emit(
              arena, diags, ANL_ERR_IO, ANL_DIAG_IO, 0,
              "cannot resolve manifest '%s': %s", candidate, strerror(err));
          *out_manifest_path =
              anl_arena_strndup(arena, candidate, strlen(candidate));
          free(candidate);
          free(dir);
          return rs;
        }
        char *mpath = anl_arena_strndup(arena, real, strlen(real));
        char *rdir = manifest_dirname_arena(arena, real);
        free(real);
        free(candidate);
        free(dir);
        if (mpath == NULL || rdir == NULL) {
          return ANL_ERR_OOM;
        }
        *out_manifest_path = mpath;
        *out_root_dir = rdir;
        return ANL_OK;
      }
      anl_status rs = manifest_emit(
          arena, diags, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, 0,
          "manifest path '%s' is not a regular file (expected a readable "
          "regular file)",
          candidate);
      *out_manifest_path =
          anl_arena_strndup(arena, candidate, strlen(candidate));
      free(candidate);
      free(dir);
      return rs;
    }
    if (errno != ENOENT && errno != ENOTDIR) {
      int err = errno;
      anl_status rs = manifest_emit(
          arena, diags, ANL_ERR_IO, ANL_DIAG_IO, 0,
          "cannot inspect manifest path '%s': %s", candidate, strerror(err));
      *out_manifest_path =
          anl_arena_strndup(arena, candidate, strlen(candidate));
      free(candidate);
      free(dir);
      return rs;
    }
    free(candidate);
    if (at_root) {
      break;
    }
    char *slash = strrchr(dir, '/');
    if (slash == NULL) {
      break;
    }
    if (slash == dir) {
      dir[1] = '\0';
#ifdef _WIN32
    } else if (slash == dir + 2 && dir[1] == ':') {
      dir[2] = '/';
      dir[3] = '\0';
#endif
    } else {
      *slash = '\0';
    }
  }
  free(dir);
  return ANL_OK;
}



/* --- shared import resolver (docs/MODULES.md section 3) ----------------- */

struct anl_resolution_map {
  anl_arena arena;
  anl_resolved_import *items;
  size_t len;
  size_t cap;
};

static void res_map_init(struct anl_resolution_map *map) {
  anl_arena_init(&map->arena, 0);
  map->items = NULL;
  map->len = 0;
  map->cap = 0;
}

static void res_map_destroy_internal(struct anl_resolution_map *map) {
  anl_arena_destroy(&map->arena);
  free(map->items);
  map->items = NULL;
  map->len = 0;
  map->cap = 0;
}

struct anl_resolution_map *anl_resolution_map_new(void) {
  struct anl_resolution_map *map =
      (struct anl_resolution_map *)calloc(1u, sizeof(*map));
  if (map == NULL) {
    return NULL;
  }
  res_map_init(map);
  return map;
}

void anl_resolution_map_free(struct anl_resolution_map *map) {
  if (map == NULL) {
    return;
  }
  res_map_destroy_internal(map);
  free(map);
}

size_t anl_resolution_map_count(const struct anl_resolution_map *map) {
  return map != NULL ? map->len : 0u;
}

const anl_resolved_import *anl_resolution_map_at(
    const struct anl_resolution_map *map, size_t index) {
  if (map == NULL || index >= map->len) {
    return NULL;
  }
  return &map->items[index];
}

static const char *res_canonical_path(anl_arena *arena, const char *path) {
  if (path == NULL) {
    return NULL;
  }
  errno = 0;
  char *real = realpath(path, NULL);
  if (real != NULL) {
    const char *copy = anl_arena_strndup(arena, real, strlen(real));
    free(real);
    return copy;
  }
  char *abs = manifest_abs_path(path);
  if (abs == NULL) {
    return NULL;
  }
  char *norm = manifest_normalize_abs(abs);
  free(abs);
  if (norm == NULL) {
    return NULL;
  }
  const char *copy = anl_arena_strndup(arena, norm, strlen(norm));
  free(norm);
  return copy;
}

static char *res_join_n(const char *base, const char *spec, size_t spec_len) {
  size_t blen = strlen(base);
  bool need_slash = blen > 0u && base[blen - 1u] != '/';
  size_t total = 0;
  if (!anl_size_add(blen, need_slash ? 1u : 0u, &total) ||
      !anl_size_add(total, spec_len, &total) ||
      !anl_size_add(total, 1u, &total)) {
    return NULL;
  }
  char *out = (char *)malloc(total);
  if (out == NULL) {
    return NULL;
  }
  memcpy(out, base, blen);
  size_t at = blen;
  if (need_slash) {
    out[at++] = '/';
  }
  if (spec_len > 0u) {
    memcpy(out + at, spec, spec_len);
  }
  at += spec_len;
  out[at] = '\0';
  return out;
}

static bool res_probe_readable(const char *path) {
  FILE *f = fopen(path, "rb");
  if (f == NULL) {
    return false;
  }
  fclose(f);
  return true;
}

static bool res_spec_is_explicit_relative(const char *spec, size_t len) {
  if (len >= 2u && spec[0] == '.' && spec[1] == '/') {
    return true;
  }
  if (len >= 3u && spec[0] == '.' && spec[1] == '.' && spec[2] == '/') {
    return true;
  }
  return false;
}

static bool res_manifest_in_any_root(const anl_manifest *m, const char *path) {
  if (manifest_path_within(m->root_dir, path)) {
    return true;
  }
  for (size_t i = 0; i < m->include_count; ++i) {
    if (manifest_path_within(m->includes[i], path)) {
      return true;
    }
  }
  for (size_t i = 0; i < m->dep_count; ++i) {
    if (manifest_path_within(m->deps[i].canonical_dir, path)) {
      return true;
    }
  }
  return false;
}

typedef struct res_result {
  bool ok;
  const char *resolved;
  const char *kind;
  anl_status status;
  anl_diag_code code;
  const char *rule;
  const char *message;
} res_result;

typedef struct res_state {
  struct anl_resolution_map *map;
  const anl_manifest *manifest;
  const char *from_path;
  const char *from_loc;
  const char *spec;
  size_t spec_len;
  res_result result;
} res_state;

static bool res_fail(res_state *s, anl_status status, anl_diag_code code,
                     const char *rule, const char *fmt, ...) {
  va_list ap;
  va_start(ap, fmt);
  const char *msg = manifest_vformat(&s->map->arena, fmt, ap);
  va_end(ap);
  s->result.ok = false;
  s->result.resolved = NULL;
  s->result.kind = NULL;
  s->result.status = status;
  s->result.code = code;
  s->result.rule = rule;
  s->result.message = msg != NULL ? msg : "import resolution failed";
  return false;
}

static void res_fail_oom(res_state *s) {
  (void)res_fail(s, ANL_ERR_OOM, ANL_DIAG_OUT_OF_MEMORY, "MANIFEST",
                 "out of memory while resolving import '%s' from %s",
                 s->spec, s->from_loc);
}

static bool res_tried_note(anl_buf *tried, const char *desc,
                           const char *path) {
  if (tried->len > 0u) {
    if (!anl_buf_append(tried, ", ", 2u)) {
      return false;
    }
  }
  if (desc != NULL && desc[0] != '\0') {
    if (!anl_buf_append(tried, desc, strlen(desc)) ||
        !anl_buf_append_byte(tried, (unsigned char)':')) {
      return false;
    }
  }
  return anl_buf_append(tried, path, strlen(path));
}

typedef enum res_cand {
  RES_CAND_MISS = 0,
  RES_CAND_FOUND,
  RES_CAND_FAIL
} res_cand;

static res_cand res_try_candidate(res_state *s, const char *joined,
                                  const char *single_root, bool union_roots,
                                  const char *escape_what,
                                  char **out_canon) {
  *out_canon = NULL;
  if (joined == NULL) {
    res_fail_oom(s);
    return RES_CAND_FAIL;
  }
  char *lex = manifest_normalize_abs(joined);
  if (lex == NULL) {
    res_fail_oom(s);
    return RES_CAND_FAIL;
  }
  bool inside;
  if (single_root != NULL) {
    inside = manifest_path_within(single_root, lex);
  } else if (union_roots) {
    inside = res_manifest_in_any_root(s->manifest, lex);
  } else {
    inside = true;
  }
  free(lex);
  if (!inside) {
    (void)res_fail(s, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, "MANIFEST",
                   "import '%s' from %s escapes %s", s->spec, s->from_loc,
                   escape_what);
    return RES_CAND_FAIL;
  }
  struct stat lst;
  errno = 0;
  if (lstat(joined, &lst) != 0) {
    int err = errno;
    if (err == ENOENT || err == ENOTDIR) {
      return RES_CAND_MISS;
    }
    (void)res_fail(s, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, "MANIFEST",
                   "cannot inspect import '%s' from %s at candidate '%s': %s",
                   s->spec, s->from_loc, joined, strerror(err));
    return RES_CAND_FAIL;
  }
  errno = 0;
  char *real = realpath(joined, NULL);
  if (real == NULL) {
    int err = errno;
    (void)res_fail(s, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, "MANIFEST",
                   "import '%s' from %s candidate '%s' is not a resolvable "
                   "regular file: %s",
                   s->spec, s->from_loc, joined, strerror(err));
    return RES_CAND_FAIL;
  }
  if (single_root != NULL) {
    inside = manifest_path_within(single_root, real);
  } else if (union_roots) {
    inside = res_manifest_in_any_root(s->manifest, real);
  } else {
    inside = true;
  }
  if (!inside) {
    (void)res_fail(s, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, "MANIFEST",
                   "import '%s' from %s resolves to '%s', outside %s", s->spec,
                   s->from_loc, real, escape_what);
    free(real);
    return RES_CAND_FAIL;
  }
  struct stat st;
  if (stat(real, &st) != 0 || !S_ISREG(st.st_mode)) {
    (void)res_fail(s, ANL_ERR_CHECK, ANL_DIAG_TYPE_INVALID, "MANIFEST",
                   "import '%s' from %s candidate '%s' is not a regular file",
                   s->spec, s->from_loc, joined);
    free(real);
    return RES_CAND_FAIL;
  }
  FILE *probe = fopen(real, "rb");
  if (probe == NULL) {
    int err = errno;
    (void)res_fail(s, ANL_ERR_IO, ANL_DIAG_IO, "IMPORT",
                   "cannot read import '%s' from %s candidate '%s': %s",
                   s->spec, s->from_loc, real, strerror(err));
    free(real);
    return RES_CAND_FAIL;
  }
  fclose(probe);
  *out_canon = real;
  return RES_CAND_FOUND;
}

static void res_set_found(res_state *s, char *canon, const char *kind) {
  if (canon == NULL) {
    res_fail_oom(s);
    return;
  }
  const char *copy = anl_arena_strndup(&s->map->arena, canon, strlen(canon));
  free(canon);
  if (copy == NULL) {
    res_fail_oom(s);
    return;
  }
  s->result.ok = true;
  s->result.resolved = copy;
  s->result.kind = kind;
  s->result.status = ANL_OK;
  s->result.code = ANL_DIAG_NONE;
  s->result.rule = NULL;
  s->result.message = NULL;
}

static void res_resolve_manifest(res_state *s, const char *from_canon) {
  const anl_manifest *m = s->manifest;
  const char *spec = s->spec;
  size_t spec_len = s->spec_len;
  if (spec_len > 0u && anl_path_is_absolute(spec)) {
    char *joined = res_join_n("", spec, spec_len);
    char *canon = NULL;
    res_cand c =
        res_try_candidate(s, joined, NULL, false, "the filesystem", &canon);
    free(joined);
    if (c == RES_CAND_FOUND) {
      res_set_found(s, canon, "absolute");
    } else if (c == RES_CAND_MISS) {
      (void)res_fail(s, ANL_ERR_IO, ANL_DIAG_IO, "IMPORT",
                     "cannot resolve import '%s' from %s: absolute path not "
                     "found",
                     spec, s->from_loc);
    }
    return;
  }

  const char *dir = manifest_dirname_arena(&s->map->arena, from_canon);
  if (dir == NULL) {
    res_fail_oom(s);
    return;
  }

  if (res_spec_is_explicit_relative(spec, spec_len)) {
    char *joined = res_join_n(dir, spec, spec_len);
    char *canon = NULL;
    res_cand c = res_try_candidate(s, joined, NULL, true,
                                   "the declared import roots", &canon);
    free(joined);
    if (c == RES_CAND_FOUND) {
      res_set_found(s, canon, "relative");
    } else if (c == RES_CAND_MISS) {
      (void)res_fail(s, ANL_ERR_IO, ANL_DIAG_IO, "IMPORT",
                     "cannot resolve import '%s' from %s (explicit relative "
                     "path not found; tried root: %s)",
                     spec, s->from_loc, dir);
    }
    return;
  }

  bool std_spec = spec_len >= 4u && memcmp(spec, "std/", 4u) == 0;
  anl_buf tried;
  anl_buf_init(&tried);

  if (!std_spec) {
    if (!res_tried_note(&tried, "package", m->root_dir)) {
      anl_buf_free(&tried);
      res_fail_oom(s);
      return;
    }
    char *joined = res_join_n(m->root_dir, spec, spec_len);
    char *canon = NULL;
    res_cand c =
        res_try_candidate(s, joined, m->root_dir, false, "the package root",
                          &canon);
    free(joined);
    if (c == RES_CAND_FOUND) {
      anl_buf_free(&tried);
      res_set_found(s, canon, "package");
      return;
    }
    if (c == RES_CAND_FAIL) {
      anl_buf_free(&tried);
      return;
    }
  }

  for (size_t i = 0; i < m->include_count; ++i) {
    if (!res_tried_note(&tried, "include", m->includes[i])) {
      anl_buf_free(&tried);
      res_fail_oom(s);
      return;
    }
    char *joined = res_join_n(m->includes[i], spec, spec_len);
    char *canon = NULL;
    res_cand c = res_try_candidate(s, joined, m->includes[i], false,
                                   "the include root", &canon);
    free(joined);
    if (c == RES_CAND_FOUND) {
      anl_buf_free(&tried);
      res_set_found(s, canon, "include");
      return;
    }
    if (c == RES_CAND_FAIL) {
      anl_buf_free(&tried);
      return;
    }
  }

  for (size_t i = 0; i < m->dep_count; ++i) {
    if (strcmp(m->deps[i].name, "std") == 0) {
      continue;
    }
    if (!res_tried_note(&tried, m->deps[i].name,
                        m->deps[i].canonical_dir)) {
      anl_buf_free(&tried);
      res_fail_oom(s);
      return;
    }
    char *joined = res_join_n(m->deps[i].canonical_dir, spec, spec_len);
    char *canon = NULL;
    res_cand c = res_try_candidate(s, joined, m->deps[i].canonical_dir, false,
                                   "the dependency root", &canon);
    free(joined);
    if (c == RES_CAND_FOUND) {
      anl_buf_free(&tried);
      res_set_found(s, canon, "dependency");
      return;
    }
    if (c == RES_CAND_FAIL) {
      anl_buf_free(&tried);
      return;
    }
  }

  if (!std_spec) {
    if (!res_tried_note(&tried, "current", dir)) {
      anl_buf_free(&tried);
      res_fail_oom(s);
      return;
    }
    char *joined = res_join_n(dir, spec, spec_len);
    char *canon = NULL;
    res_cand c = res_try_candidate(s, joined, NULL, true,
                                   "the declared import roots", &canon);
    free(joined);
    if (c == RES_CAND_FOUND) {
      anl_buf_free(&tried);
      res_set_found(s, canon, "current");
      return;
    }
    if (c == RES_CAND_FAIL) {
      anl_buf_free(&tried);
      return;
    }
  }

  size_t tried_len = tried.len;
  if (tried_len > 0u && !anl_buf_append_byte(&tried, (unsigned char)'\0')) {
    anl_buf_free(&tried);
    res_fail_oom(s);
    return;
  }
  const char *tried_str = tried_len > 0u ? (const char *)tried.data : "(none)";
  (void)res_fail(s, ANL_ERR_IO, ANL_DIAG_IO, "IMPORT",
                 "cannot resolve import '%s' from %s (tried roots: %s)", spec,
                 s->from_loc, tried_str);
  anl_buf_free(&tried);
}

static char *res_legacy_std_ancestor(const char *from_path, const char *spec,
                                     size_t spec_len) {
  size_t cut = 0;
  size_t from_len = strlen(from_path);
  for (size_t i = from_len; i > 0; --i) {
    if (from_path[i - 1u] == '/' || from_path[i - 1u] == '\\') {
      cut = i;
      break;
    }
  }
  while (cut > 0u) {
    size_t p = cut;
    while (p > 0u &&
           (from_path[p - 1u] == '/' || from_path[p - 1u] == '\\')) {
      --p;
    }
    while (p > 0u &&
           !(from_path[p - 1u] == '/' || from_path[p - 1u] == '\\')) {
      --p;
    }
    if (p == 0u) {
      break;
    }
    cut = p;
    anl_buf cand;
    anl_buf_init(&cand);
    bool cand_ok = anl_buf_append(&cand, from_path, cut) &&
                   anl_buf_append(&cand, spec, spec_len) &&
                   anl_buf_append_byte(&cand, (unsigned char)'\0');
    if (!cand_ok) {
      anl_buf_free(&cand);
      return NULL;
    }
    if (res_probe_readable((const char *)cand.data)) {
      return (char *)cand.data;
    }
    anl_buf_free(&cand);
  }
  return NULL;
}

static anl_status res_legacy_impl(anl_arena *arena, const char *from_path,
                                  const char *spec, size_t spec_len,
                                  char **out_canonical) {
  if (arena == NULL || from_path == NULL || spec == NULL ||
      out_canonical == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  *out_canonical = NULL;
  anl_buf b;
  anl_buf_init(&b);
  bool ok = true;
  if (spec_len > 0u && anl_path_is_absolute(spec)) {
    ok = anl_buf_append(&b, spec, spec_len);
  } else {
    size_t from_len = strlen(from_path);
    size_t cut = 0;
    for (size_t i = from_len; i > 0; --i) {
      if (from_path[i - 1u] == '/' || from_path[i - 1u] == '\\') {
        cut = i;
        break;
      }
    }
    ok = anl_buf_append(&b, from_path, cut) &&
         anl_buf_append(&b, spec, spec_len) &&
         anl_buf_append_byte(&b, (unsigned char)'\0');
    if (!ok) {
      anl_buf_free(&b);
      return ANL_ERR_OOM;
    }
    const char *candidate = (const char *)b.data;
    if (!res_probe_readable(candidate)) {
      const char *inc_env = getenv("ANLANG_INCLUDE_PATH");
      if (inc_env != NULL && inc_env[0] != '\0') {
        const char *scan = inc_env;
        while (*scan != '\0') {
          const char *sep = strchr(scan, ':');
          size_t dl = sep != NULL ? (size_t)(sep - scan) : strlen(scan);
          if (dl > 0u) {
            anl_buf cand;
            anl_buf_init(&cand);
            bool cand_ok =
                anl_buf_append(&cand, scan, dl) &&
                anl_buf_append_byte(&cand, (unsigned char)'/') &&
                anl_buf_append(&cand, spec, spec_len) &&
                anl_buf_append_byte(&cand, (unsigned char)'\0');
            if (!cand_ok) {
              anl_buf_free(&cand);
              anl_buf_free(&b);
              return ANL_ERR_OOM;
            }
            if (res_probe_readable((const char *)cand.data)) {
              anl_buf_free(&b);
              b = cand;
              ok = true;
              break;
            }
            anl_buf_free(&cand);
          }
          if (sep == NULL) {
            break;
          }
          scan = sep + 1;
        }
      }
      if (!res_probe_readable((const char *)b.data) && spec_len > 4u &&
          memcmp(spec, "std/", 4u) == 0) {
        char *ancestor = res_legacy_std_ancestor(from_path, spec, spec_len);
        if (ancestor != NULL) {
          anl_buf_free(&b);
          b.data = (unsigned char *)ancestor;
          b.len = strlen(ancestor) + 1u;
          b.cap = b.len;
          ok = true;
        }
      }
    }
  }
  if (!ok) {
    anl_buf_free(&b);
    return ANL_ERR_OOM;
  }
  const char *data = b.data != NULL ? (const char *)b.data : "";
  size_t len = b.len;
  while (len > 0u && data[len - 1u] == '\0') {
    len -= 1u;
  }
  char *copy = anl_arena_strndup(arena, data, len);
  anl_buf_free(&b);
  if (copy == NULL) {
    return ANL_ERR_OOM;
  }
  *out_canonical = copy;
  return ANL_OK;
}

static const anl_resolved_import *res_map_find(
    const struct anl_resolution_map *map, const char *from,
    const char *spec, size_t spec_len) {
  for (size_t i = 0; i < map->len; ++i) {
    const anl_resolved_import *e = &map->items[i];
    if (e->spec_len == spec_len &&
        (spec_len == 0u || memcmp(e->spec, spec, spec_len) == 0) &&
        strcmp(e->from_path, from) == 0) {
      return e;
    }
  }
  return NULL;
}

static bool res_map_store(struct anl_resolution_map *map,
                          const res_state *s, size_t line, size_t column) {
  if (map->len == map->cap) {
    size_t ncap = map->cap == 0u ? 8u : map->cap * 2u;
    anl_resolved_import *grown = (anl_resolved_import *)realloc(
        map->items, ncap * sizeof(*map->items));
    if (grown == NULL) {
      return false;
    }
    map->items = grown;
    map->cap = ncap;
  }
  anl_resolved_import *e = &map->items[map->len];
  memset(e, 0, sizeof(*e));
  e->from_path = s->from_path;
  e->spec = s->spec;
  e->spec_len = s->spec_len;
  e->resolved_path = s->result.resolved;
  e->root_kind = s->result.kind;
  e->status = s->result.ok ? ANL_OK : s->result.status;
  e->diag_code = s->result.code;
  e->diag_rule = s->result.rule;
  e->diag_message = s->result.message;
  e->line = line;
  e->column = column;
  map->len += 1u;
  return true;
}

anl_status anl_resolve_import_at(anl_arena *arena, anl_import_context *ctx,
                                 const char *importing_path, const char *spec,
                                 size_t spec_len, size_t line, size_t column,
                                 char **out_canonical, anl_diag_list *diags) {
  if (out_canonical != NULL) {
    *out_canonical = NULL;
  }
  if (arena == NULL || importing_path == NULL ||
      (spec == NULL && spec_len > 0u) || out_canonical == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  if (spec == NULL) {
    spec = "";
  }
  if (ctx == NULL || ctx->manifest == NULL) {
    char *legacy_out = NULL;
    anl_status legacy_status =
        res_legacy_impl(arena, importing_path, spec, spec_len, &legacy_out);
    if (legacy_status == ANL_OK && ctx != NULL &&
        ctx->resolutions != NULL && legacy_out != NULL) {
      struct anl_resolution_map *map = ctx->resolutions;
      const char *from_canon = res_canonical_path(&map->arena, importing_path);
      const char *spec_copy = anl_arena_strndup(&map->arena, spec, spec_len);
      const char *res_canon = res_canonical_path(&map->arena, legacy_out);
      if (from_canon == NULL || spec_copy == NULL || res_canon == NULL) {
        return ANL_ERR_OOM;
      }
      if (res_map_find(map, from_canon, spec, spec_len) == NULL) {
        res_state legacy_state;
        memset(&legacy_state, 0, sizeof(legacy_state));
        legacy_state.map = map;
        legacy_state.from_path = from_canon;
        legacy_state.spec = spec_copy;
        legacy_state.spec_len = spec_len;
        legacy_state.result.ok = true;
        legacy_state.result.resolved = res_canon;
        legacy_state.result.kind = "legacy";
        legacy_state.result.status = ANL_OK;
        legacy_state.result.code = ANL_DIAG_NONE;
        if (!res_map_store(map, &legacy_state, 1u, 1u)) {
          return ANL_ERR_OOM;
        }
      }
    }
    if (legacy_status == ANL_OK) {
      *out_canonical = legacy_out;
    }
    return legacy_status;
  }
  if (line == 0u) {
    line = 1u;
  }
  if (column == 0u) {
    column = 1u;
  }

  struct anl_resolution_map local_map;
  struct anl_resolution_map *map = ctx->resolutions;
  bool temporary = false;
  if (map == NULL) {
    res_map_init(&local_map);
    map = &local_map;
    temporary = true;
  }

  const char *from_canon = res_canonical_path(&map->arena, importing_path);
  const char *spec_copy = anl_arena_strndup(&map->arena, spec, spec_len);
  const char *from_loc = NULL;
  if (from_canon == NULL || spec_copy == NULL) {
    if (temporary) {
      res_map_destroy_internal(&local_map);
    }
    return ANL_ERR_OOM;
  }
  from_loc = manifest_format(&map->arena, "%s:%zu:%zu", from_canon, line,
                             column);
  if (from_loc == NULL) {
    if (temporary) {
      res_map_destroy_internal(&local_map);
    }
    return ANL_ERR_OOM;
  }

  const anl_resolved_import *found = res_map_find(map, from_canon, spec, spec_len);
  res_result result;
  memset(&result, 0, sizeof(result));
  if (found != NULL) {
    result.ok = found->status == ANL_OK;
    result.resolved = found->resolved_path;
    result.kind = found->root_kind;
    result.status = found->status;
    result.code = found->diag_code;
    result.rule = found->diag_rule;
    result.message = found->diag_message;
  } else {
    res_state st;
    memset(&st, 0, sizeof(st));
    st.map = map;
    st.manifest = ctx->manifest;
    st.from_path = from_canon;
    st.from_loc = from_loc;
    st.spec = spec_copy;
    st.spec_len = spec_len;
    res_resolve_manifest(&st, from_canon);
    result = st.result;
    if (result.message == NULL && !result.ok) {
      result.status = ANL_ERR_OOM;
      result.code = ANL_DIAG_OUT_OF_MEMORY;
      result.rule = "MANIFEST";
      result.message = "out of memory while resolving import";
    }
    if (!res_map_store(map, &st, line, column)) {
      if (temporary) {
        res_map_destroy_internal(&local_map);
      }
      return ANL_ERR_OOM;
    }
  }

  anl_status status = result.ok ? ANL_OK : result.status;
  if (status == ANL_OK) {
    const char *target = result.resolved != NULL ? result.resolved : "";
    char *out;
    if (temporary) {
      out = anl_arena_strndup(arena, target, strlen(target));
      if (out == NULL) {
        status = ANL_ERR_OOM;
      }
    } else {
      out = (char *)target;
    }
    if (status == ANL_OK) {
      *out_canonical = out;
    }
  } else {
    const char *msg = result.message != NULL ? result.message : "import failed";
    if (diags != NULL) {
      const char *stored_msg = msg;
      if (temporary) {
        stored_msg = anl_arena_strndup(arena, msg, strlen(msg));
      }
      if (stored_msg == NULL) {
        status = ANL_ERR_OOM;
      } else {
        anl_diag d;
        d.code = result.code;
        d.rule = result.rule != NULL ? result.rule : "IMPORT";
        d.node = (size_t)-1;
        d.span.start = 0;
        d.span.end = 0;
        d.message = stored_msg;
        if (!anl_diag_list_push(diags, d)) {
          status = ANL_ERR_OOM;
        }
      }
    }
  }
  if (temporary) {
    res_map_destroy_internal(&local_map);
  }
  return status;
}

anl_status anl_resolve_import(anl_arena *arena, anl_import_context *ctx,
                              const char *importing_path, const char *spec,
                              size_t spec_len, char **out_canonical,
                              anl_diag_list *diags) {
  return anl_resolve_import_at(arena, ctx, importing_path, spec, spec_len, 1u,
                               1u, out_canonical, diags);
}
