#include "anlangc/bindgen.h"
#include "anlangc/arena.h"
#include "anlangc/checked.h"
#include "anlangc/win_compat.h"

#include <errno.h>
#include <limits.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

typedef enum bg_tok_kind {
  BG_TOK_EOF = 0,
  BG_TOK_IDENT,
  BG_TOK_NUMBER,
  BG_TOK_PUNCT,
  BG_TOK_ELLIPSIS
} bg_tok_kind;

typedef struct bg_token {
  bg_tok_kind kind;
  const char *text;
  size_t len;
  size_t start;
  size_t end;
} bg_token;

static bool bg_is_static_assert_tok(const bg_token *t);

typedef enum bg_type_kind {
  BG_TYPE_SCALAR = 0,
  BG_TYPE_VOID,
  BG_TYPE_NAMED,
  BG_TYPE_PTR,
  BG_TYPE_ARRAY,
  BG_TYPE_FNPTR
} bg_type_kind;

typedef struct bg_type bg_type;
typedef struct bg_named bg_named;
typedef struct bg_cb_sig bg_cb_sig;

struct bg_type {
  bg_type_kind kind;
  const char *name;
  bg_named *named;
  bool is_const;
  bg_type *inner; /* pointer target or array element */
  size_t array_len;
  bool array_unspecified;
  bg_cb_sig *sig;
};

struct bg_cb_sig {
  bg_type *params;
  size_t param_count;
  bg_type ret;
};

typedef struct bg_declarator_result {
  bg_type type;
  bg_token name;
  bool has_name;
} bg_declarator_result;

typedef enum bg_named_kind {
  BG_NAMED_STRUCT = 0,
  BG_NAMED_UNION,
  BG_NAMED_ENUM
} bg_named_kind;

typedef enum bg_named_state {
  BG_NAMED_INCOMPLETE = 0,
  BG_NAMED_IN_PROGRESS,
  BG_NAMED_COMPLETE
} bg_named_state;

typedef struct bg_field {
  const char *name;
  size_t name_len;
  size_t name_start;
  size_t name_end;
  bg_type type;
  size_t offset;
} bg_field;

typedef struct bg_enum_value {
  const char *name;
  size_t name_len;
  int64_t svalue;
  uint64_t uvalue;
  const char *text;
} bg_enum_value;

struct bg_named {
  bg_named_kind kind;
  const char *tag;
  const char *emit_name;
  bg_named_state state;
  bg_field *fields;
  size_t field_count;
  size_t field_cap;
  bg_enum_value *values;
  size_t value_count;
  size_t value_cap;
  bg_type underlying;
  size_t size;
  size_t align;
  bool layout_ok;
};

typedef struct bg_typedef {
  const char *name;
  size_t name_len;
  bg_type type;
} bg_typedef;

typedef struct bg_param {
  bg_type type;
  const char *raw_name;
  size_t raw_len;
  bool has_raw;
  const char *name;
} bg_param;

typedef struct bg_fn {
  const char *symbol;
  size_t sym_len;
  size_t sym_start;
  size_t sym_end;
  bg_param *params;
  size_t param_count;
  bg_type ret;
  bool variadic;
} bg_fn;

typedef struct bg_global {
  const char *symbol;
  size_t sym_len;
  bg_type type;
  bool mutable_value;
} bg_global;

typedef struct bg_scalar_info {
  const char *name;
  size_t size;
  size_t align;
  unsigned bits;
  bool is_signed;
  bool is_integer;
} bg_scalar_info;

static const bg_scalar_info bg_scalar_infos[] = {
    {"c-char", 1, 1, 8, true, true},
    {"c-schar", 1, 1, 8, true, true},
    {"c-uchar", 1, 1, 8, false, true},
    {"c-short", 2, 2, 16, true, true},
    {"c-ushort", 2, 2, 16, false, true},
    {"c-int", 4, 4, 32, true, true},
    {"c-uint", 4, 4, 32, false, true},
    {"c-long", 8, 8, 64, true, true},
    {"c-ulong", 8, 8, 64, false, true},
    {"c-llong", 8, 8, 64, true, true},
    {"c-ullong", 8, 8, 64, false, true},
    {"c-bool", 1, 1, 8, false, false},
    {"c-size", 8, 8, 64, false, true},
    {"c-ssize", 8, 8, 64, true, true},
    {"c-ptrdiff", 8, 8, 64, true, true},
    {"c-float", 4, 4, 32, false, false},
    {"c-double", 8, 8, 64, false, false},
    {"c-int8", 1, 1, 8, true, true},
    {"c-uint8", 1, 1, 8, false, true},
    {"c-int16", 2, 2, 16, true, true},
    {"c-uint16", 2, 2, 16, false, true},
    {"c-int32", 4, 4, 32, true, true},
    {"c-uint32", 4, 4, 32, false, true},
    {"c-int64", 8, 8, 64, true, true},
    {"c-uint64", 8, 8, 64, false, true},
};

static const bg_scalar_info *bg_scalar_lookup(const char *name) {
  if (name == NULL) {
    return NULL;
  }
  for (size_t i = 0; i < sizeof bg_scalar_infos / sizeof bg_scalar_infos[0];
       ++i) {
    if (strcmp(bg_scalar_infos[i].name, name) == 0) {
      return &bg_scalar_infos[i];
    }
  }
  return NULL;
}

typedef struct bg_src_seg {
  size_t exp_start;
  size_t exp_end;
  bool top_level;
  size_t orig_offset;
  const char *path;
  size_t line;
  size_t col;
  size_t anchor;
} bg_src_seg;

#define BG_INCLUDE_MAX_DEPTH 32u
#define BG_INCLUDE_MAX_BYTES (16u * 1024u * 1024u)

typedef struct bg_include_state {
  anl_buf out;
  bg_src_seg *segs;
  size_t seg_count;
  size_t seg_cap;
  const char **visited;
  size_t visited_count;
  size_t visited_cap;
  size_t total_bytes;
  const char *source_path;
  const char *const *include_dirs;
  size_t include_dir_count;
} bg_include_state;

typedef struct bg_macro_event {
  size_t pos;
  bool is_define;
  bool function_like;
  const char *name;
  size_t name_len;
  const char *body;
  size_t body_len;
} bg_macro_event;

typedef struct bg_parser {
  anl_arena *arena;
  const char *src;
  size_t len;
  size_t pos;
  bg_token tok;
  bg_token peek;
  bool has_peek;
  anl_diag_list *diags;
  bool failed;
  bool oom;
  bool baseline_abi;
  bg_named **named;
  size_t named_count;
  size_t named_cap;
  bg_typedef *typedefs;
  size_t typedef_count;
  size_t typedef_cap;
  bg_fn *fns;
  size_t fn_count;
  size_t fn_cap;
  bg_global *globals;
  size_t global_count;
  size_t global_cap;
  const char *orig_src;
  size_t orig_len;
  bg_src_seg *segments;
  size_t segment_count;
  bg_macro_event *macro_events;
  size_t macro_event_count;
  size_t macro_event_cap;
} bg_parser;

static void *bg_alloc(bg_parser *p, size_t count, size_t size) {
  size_t bytes = 0;
  if (!anl_size_mul(count, size, &bytes)) {
    p->oom = true;
    return NULL;
  }
  if (bytes == 0u) {
    bytes = 1u;
  }
  void *memory = anl_arena_alloc(p->arena, bytes, _Alignof(max_align_t));
  if (memory == NULL) {
    p->oom = true;
  }
  return memory;
}

static bool bg_emit_diag_raw(bg_parser *p, size_t start, size_t end,
                             anl_diag_code code, const char *message,
                             size_t message_len) {
  if (!p->failed && p->diags != NULL) {
    char *copy =
        (char *)anl_arena_alloc(p->arena, message_len + 1u, 1u);
    if (copy == NULL) {
      p->oom = true;
    } else {
      if (message_len > 0u) {
        memcpy(copy, message, message_len);
      }
      copy[message_len] = '\0';
      anl_diag diag;
      memset(&diag, 0, sizeof diag);
      diag.code = code;
      diag.rule = code == ANL_DIAG_FORMAT ? "FORMAT" : "FFI";
      diag.node = (size_t)-1;
      diag.span.start = start;
      diag.span.end = end;
      diag.message = copy;
      if (!anl_diag_list_push(p->diags, diag)) {
        p->oom = true;
      }
    }
  }
  p->failed = true;
  return false;
}

static const bg_src_seg *bg_find_segment(bg_parser *p, size_t offset,
                                         size_t *seg_offset) {
  for (size_t i = 0; i < p->segment_count; ++i) {
    const bg_src_seg *seg = &p->segments[i];
    if (offset >= seg->exp_start && offset < seg->exp_end) {
      *seg_offset = offset - seg->exp_start;
      return seg;
    }
  }
  if (p->segment_count > 0u) {
    const bg_src_seg *seg = &p->segments[p->segment_count - 1u];
    if (offset >= seg->exp_end) {
      *seg_offset = seg->exp_end - seg->exp_start;
      return seg;
    }
  }
  return NULL;
}

static bool bg_failv(bg_parser *p, size_t start, size_t end,
                     anl_diag_code code, const char *fmt, va_list args) {
  if (!p->failed) {
    char body[512];
    int written = vsnprintf(body, sizeof body, fmt, args);
    if (written < 0) {
      written = 0;
    }
    if ((size_t)written >= sizeof body) {
      written = (int)sizeof body - 1;
    }
    size_t mapped_start = start;
    size_t mapped_end = end;
    const bg_src_seg *seg = NULL;
    size_t seg_offset = 0;
    if (p->segment_count > 0u) {
      seg = bg_find_segment(p, start, &seg_offset);
      if (seg != NULL) {
        const size_t seg_len = seg->exp_end - seg->exp_start;
        const size_t tail = end > start ? end - start : 0u;
        const size_t end_offset =
            seg_offset + (tail > seg_len - seg_offset ? seg_len - seg_offset
                                                      : tail);
        if (seg->top_level) {
          mapped_start = seg->orig_offset + seg_offset;
          mapped_end = seg->orig_offset + end_offset;
          if (mapped_start > p->orig_len) {
            mapped_start = p->orig_len;
          }
          if (mapped_end > p->orig_len) {
            mapped_end = p->orig_len;
          }
        } else {
          mapped_start = seg->anchor;
          mapped_end = seg->anchor;
        }
      }
    }
    char full[1024];
    const char *message = body;
    size_t message_len = (size_t)written;
    if (seg != NULL && !seg->top_level) {
      size_t line = seg->line;
      size_t col = seg->col;
      const size_t limit = seg->exp_start + seg_offset;
      for (size_t k = seg->exp_start; k < limit && k < p->len; ++k) {
        if (p->src[k] == '\n') {
          line += 1u;
          col = 1u;
        } else {
          col += 1u;
        }
      }
      const char *path = seg->path != NULL ? seg->path : "<include>";
      int n = snprintf(full, sizeof full, "%s:%zu:%zu: %s", path, line, col,
                       body);
      if (n < 0) {
        n = 0;
      }
      if ((size_t)n >= sizeof full) {
        n = (int)sizeof full - 1;
      }
      message = full;
      message_len = (size_t)n;
    }
    bg_emit_diag_raw(p, mapped_start, mapped_end, code, message, message_len);
  } else {
    p->failed = true;
  }
  return false;
}

static bool bg_fail(bg_parser *p, size_t start, size_t end,
                    anl_diag_code code, const char *fmt, ...) {
  va_list args;
  va_start(args, fmt);
  const bool ok = bg_failv(p, start, end, code, fmt, args);
  va_end(args);
  return ok;
}

static bool bg_pre_fail(bg_parser *p, bool top_level, const char *path,
                        size_t line, size_t col, size_t span_start,
                        size_t span_end, anl_diag_code code, const char *fmt,
                        ...) {
  if (!p->failed) {
    char body[512];
    va_list args;
    va_start(args, fmt);
    int written = vsnprintf(body, sizeof body, fmt, args);
    va_end(args);
    if (written < 0) {
      written = 0;
    }
    if ((size_t)written >= sizeof body) {
      written = (int)sizeof body - 1;
    }
    char full[1024];
    const char *message = body;
    size_t message_len = (size_t)written;
    if (!top_level) {
      const char *shown = path != NULL ? path : "<include>";
      int n = snprintf(full, sizeof full, "%s:%zu:%zu: %s", shown, line, col,
                       body);
      if (n < 0) {
        n = 0;
      }
      if ((size_t)n >= sizeof full) {
        n = (int)sizeof full - 1;
      }
      message = full;
      message_len = (size_t)n;
    }
    bg_emit_diag_raw(p, span_start, span_end, code, message, message_len);
  } else {
    p->failed = true;
  }
  return false;
}

static char *bg_strndup(bg_parser *p, const char *text, size_t length) {
  char *copy = (char *)anl_arena_alloc(p->arena, length + 1u, 1u);
  if (copy == NULL) {
    p->oom = true;
    return NULL;
  }
  if (length > 0u) {
    memcpy(copy, text, length);
  }
  copy[length] = '\0';
  return copy;
}

static void bg_pos_advance(const char *s, size_t from, size_t to,
                           size_t *line, size_t *col) {
  for (size_t i = from; i < to; ++i) {
    if (s[i] == '\n') {
      *line += 1u;
      *col = 1u;
    } else {
      *col += 1u;
    }
  }
}

static bool bg_visited_has(const bg_include_state *st, const char *path) {
  for (size_t i = 0; i < st->visited_count; ++i) {
    if (strcmp(st->visited[i], path) == 0) {
      return true;
    }
  }
  return false;
}

static bool bg_visited_add(bg_parser *p, bg_include_state *st,
                           const char *path) {
  if (st->visited_count == st->visited_cap) {
    const size_t new_cap =
        st->visited_cap == 0u ? 8u : st->visited_cap * 2u;
    const char **grown =
        (const char **)bg_alloc(p, new_cap, sizeof(const char *));
    if (grown == NULL) {
      return false;
    }
    if (st->visited_count > 0u) {
      memcpy(grown, st->visited, st->visited_count * sizeof(const char *));
    }
    st->visited = grown;
    st->visited_cap = new_cap;
  }
  st->visited[st->visited_count++] = path;
  return true;
}

static bool bg_copy_slice(bg_parser *p, bg_include_state *st,
                          const char *data, size_t start, size_t end,
                          bool top_level, const char *path, size_t line,
                          size_t col, size_t anchor) {
  if (end <= start) {
    return true;
  }
  const size_t exp_start = st->out.len;
  if (!anl_buf_append(&st->out, data + start, end - start)) {
    p->oom = true;
    return false;
  }
  if (st->seg_count == st->seg_cap) {
    const size_t new_cap = st->seg_cap == 0u ? 8u : st->seg_cap * 2u;
    bg_src_seg *grown =
        (bg_src_seg *)bg_alloc(p, new_cap, sizeof(bg_src_seg));
    if (grown == NULL) {
      return false;
    }
    if (st->seg_count > 0u) {
      memcpy(grown, st->segs, st->seg_count * sizeof(bg_src_seg));
    }
    st->segs = grown;
    st->seg_cap = new_cap;
  }
  bg_src_seg *seg = &st->segs[st->seg_count++];
  seg->exp_start = exp_start;
  seg->exp_end = st->out.len;
  seg->top_level = top_level;
  seg->orig_offset = start;
  seg->path = path;
  seg->line = line;
  seg->col = col;
  seg->anchor = anchor;
  return true;
}

static bool bg_append_separator(bg_parser *p, bg_include_state *st) {
  if (st->out.len > 0u &&
      st->out.data[st->out.len - 1u] != (unsigned char)'\n') {
    if (!anl_buf_append_byte(&st->out, (unsigned char)'\n')) {
      p->oom = true;
      return false;
    }
    if (st->seg_count > 0u) {
      st->segs[st->seg_count - 1u].exp_end = st->out.len;
    }
  }
  return true;
}

typedef enum bg_read_result {
  BG_READ_OK = 0,
  BG_READ_IO,
  BG_READ_TOO_BIG,
  BG_READ_OOM
} bg_read_result;

static bg_read_result bg_read_limited(const char *path, size_t max_bytes,
                                      anl_buf *out) {
  FILE *file = fopen(path, "rb");
  if (file == NULL) {
    return BG_READ_IO;
  }
  unsigned char chunk[4096];
  for (;;) {
    size_t got = fread(chunk, 1u, sizeof chunk, file);
    if (got > 0u) {
      if (out->len > max_bytes || got > max_bytes - out->len) {
        (void)fclose(file);
        return BG_READ_TOO_BIG;
      }
      if (!anl_buf_append(out, chunk, got)) {
        (void)fclose(file);
        return BG_READ_OOM;
      }
    }
    if (got < sizeof chunk) {
      if (ferror(file) != 0) {
        (void)fclose(file);
        return BG_READ_IO;
      }
      break;
    }
  }
  if (fclose(file) != 0) {
    return BG_READ_IO;
  }
  return BG_READ_OK;
}

static char *bg_join_include_path(bg_parser *p, const char *base_path,
                                  const char *inc, size_t inc_len) {
  size_t dir_len = 0;
  if (base_path != NULL) {
    const char *slash = strrchr(base_path, '/');
#ifdef _WIN32
    const char *backslash = strrchr(base_path, '\\');
    if (backslash != NULL && (slash == NULL || backslash > slash)) {
      slash = backslash;
    }
#endif
    if (slash != NULL) {
      dir_len = (size_t)(slash - base_path) + 1u;
    }
  }
  if (inc_len > SIZE_MAX - dir_len - 1u) {
    p->oom = true;
    return NULL;
  }
  const size_t total = dir_len + inc_len + 1u;
  char *joined = (char *)bg_alloc(p, total, 1u);
  if (joined == NULL) {
    return NULL;
  }
  if (dir_len > 0u) {
    memcpy(joined, base_path, dir_len);
  }
  memcpy(joined + dir_len, inc, inc_len);
  joined[total - 1u] = '\0';
  return joined;
}

typedef enum bg_angle_result {
  BG_ANGLE_MISSING = 0,
  BG_ANGLE_FOUND,
  BG_ANGLE_IO,
  BG_ANGLE_OOM
} bg_angle_result;

/* Searches include_dirs in order for <dir>/<name>. Missing candidates
 * (ENOENT/ENOTDIR) continue the search; other stat/realpath failures or a
 * non-regular candidate stop the search with BG_ANGLE_IO. */
static bg_angle_result bg_find_angle_include(bg_parser *p,
                                             const bg_include_state *st,
                                             const char *name,
                                             size_t name_len,
                                             char **canon_out) {
  if (st->include_dirs == NULL || st->include_dir_count == 0u) {
    return BG_ANGLE_MISSING;
  }
  for (size_t i = 0; i < st->include_dir_count; ++i) {
    const char *dir = st->include_dirs[i];
    if (dir == NULL || dir[0] == '\0') {
      continue;
    }
    const size_t dir_len = strlen(dir);
    const bool need_sep = dir[dir_len - 1u] != '/' && dir[dir_len - 1u] != '\\';
    const size_t sep = need_sep ? 1u : 0u;
    if (name_len > SIZE_MAX - dir_len - sep - 1u) {
      p->oom = true;
      return BG_ANGLE_OOM;
    }
    const size_t total = dir_len + sep + name_len + 1u;
    char *joined = (char *)bg_alloc(p, total, 1u);
    if (joined == NULL) {
      return BG_ANGLE_OOM;
    }
    memcpy(joined, dir, dir_len);
    if (need_sep) {
      joined[dir_len] = '/';
    }
    memcpy(joined + dir_len + sep, name, name_len);
    joined[total - 1u] = '\0';
    struct stat info;
    if (stat(joined, &info) != 0) {
      if (errno == ENOENT || errno == ENOTDIR) {
        continue;
      }
      return BG_ANGLE_IO;
    }
    if (!S_ISREG(info.st_mode)) {
      return BG_ANGLE_IO;
    }
    char *canon_raw = realpath(joined, NULL);
    if (canon_raw == NULL) {
      return BG_ANGLE_IO;
    }
    char *canon = bg_strndup(p, canon_raw, strlen(canon_raw));
    free(canon_raw);
    if (canon == NULL) {
      return BG_ANGLE_OOM;
    }
    *canon_out = canon;
    return BG_ANGLE_FOUND;
  }
  return BG_ANGLE_MISSING;
}

static bool bg_angle_name_is_absolute(const char *name) {
  if (name[0] == '/' || name[0] == '\\') {
    return true;
  }
  return ((name[0] >= 'A' && name[0] <= 'Z') ||
          (name[0] >= 'a' && name[0] <= 'z')) &&
         name[1] == ':';
}

static size_t bg_skip_directive_ws(const char *s, size_t n, size_t pos) {
  for (;;) {
    while (pos < n && (s[pos] == ' ' || s[pos] == '\t' || s[pos] == '\r' ||
                       s[pos] == '\f' || s[pos] == '\v')) {
      pos += 1u;
    }
    if (pos + 1u < n && s[pos] == '/' && s[pos + 1u] == '*') {
      pos += 2u;
      bool closed = false;
      while (pos + 1u < n) {
        if (s[pos] == '*' && s[pos + 1u] == '/') {
          pos += 2u;
          closed = true;
          break;
        }
        pos += 1u;
      }
      if (!closed) {
        return n;
      }
      continue;
    }
    if (pos + 1u < n && s[pos] == '/' && s[pos + 1u] == '/') {
      return n;
    }
    return pos;
  }
}

static size_t bg_directive_end(const char *s, size_t len, size_t i) {
  size_t k = i;
  while (k < len) {
    if (s[k] == '\\' && k + 1u < len && s[k + 1u] == '\n') {
      k += 2u;
      continue;
    }
    if (s[k] == '\\' && k + 2u < len && s[k + 1u] == '\r' &&
        s[k + 2u] == '\n') {
      k += 3u;
      continue;
    }
    if (s[k] == '\n') {
      return k + 1u;
    }
    k += 1u;
  }
  return len;
}

static bool bg_macro_event_push(bg_parser *p, bg_macro_event event) {
  if (p->macro_event_count == p->macro_event_cap) {
    const size_t new_cap =
        p->macro_event_cap == 0u ? 8u : p->macro_event_cap * 2u;
    bg_macro_event *grown =
        (bg_macro_event *)bg_alloc(p, new_cap, sizeof(bg_macro_event));
    if (grown == NULL) {
      return false;
    }
    if (p->macro_event_count > 0u) {
      memcpy(grown, p->macro_events,
             p->macro_event_count * sizeof(bg_macro_event));
    }
    p->macro_events = grown;
    p->macro_event_cap = new_cap;
  }
  p->macro_events[p->macro_event_count++] = event;
  return true;
}

/* Returns the active definition for `name` right now (during preprocessing,
 * after all events recorded so far). */
static const bg_macro_event *bg_macro_active_now(bg_parser *p,
                                                 const char *name,
                                                 size_t name_len) {
  const bg_macro_event *active = NULL;
  for (size_t i = 0; i < p->macro_event_count; ++i) {
    const bg_macro_event *ev = &p->macro_events[i];
    if (ev->name_len == name_len && memcmp(ev->name, name, name_len) == 0) {
      active = ev->is_define ? ev : NULL;
    }
  }
  return active;
}

/* Returns the active macro event visible at expanded-source offset `use_pos`,
 * or NULL when `name` is undefined there. Events are recorded in inclusion
 * order with nondecreasing positions, so later definitions/undefs only affect
 * uses at or after them. Callers check `function_like` to distinguish object-
 * like bodies from function-like defined-ness. */
static const bg_macro_event *bg_macro_lookup(bg_parser *p, size_t use_pos,
                                             const char *name,
                                             size_t name_len) {
  const bg_macro_event *active = NULL;
  for (size_t i = 0; i < p->macro_event_count; ++i) {
    const bg_macro_event *ev = &p->macro_events[i];
    if (ev->pos > use_pos) {
      continue;
    }
    if (ev->name_len == name_len && memcmp(ev->name, name, name_len) == 0) {
      active = ev->is_define ? ev : NULL;
    }
  }
  return active;
}

static bool bg_is_macro_ident_start(char c) {
  return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_';
}

static bool bg_is_macro_ident_char(char c) {
  return bg_is_macro_ident_start(c) || (c >= '0' && c <= '9');
}

static bool bg_handle_define(bg_parser *p, bg_include_state *st,
                             const char *file_path, bool top_level,
                             size_t line, size_t col,
                             size_t diag_start, size_t diag_end,
                             const char *logical, size_t n,
                             size_t after_word) {
  size_t pos = bg_skip_directive_ws(logical, n, after_word);
  if (pos >= n) {
    return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                       diag_end, ANL_DIAG_FORMAT,
                       "malformed #define directive: expected macro name");
  }
  if (!bg_is_macro_ident_start(logical[pos])) {
    return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                       diag_end, ANL_DIAG_FORMAT,
                       "malformed #define directive: invalid macro name");
  }
  const size_t name_start = pos;
  pos += 1u;
  while (pos < n && bg_is_macro_ident_char(logical[pos])) {
    pos += 1u;
  }
  const size_t name_len = pos - name_start;
  /* Function-like macro: '(' immediately follows the name with no
   * whitespace. Record only its defined-ness for #ifdef/#ifndef/defined and
   * #undef; it is never expanded or evaluated. Redefinition (including
   * object-like/function-like transitions) is always accepted without body
   * comparison, and malformed parameter lists keep being accepted as before. */
  if (pos < n && logical[pos] == '(') {
    char *name_copy = bg_strndup(p, logical + name_start, name_len);
    if (name_copy == NULL) {
      return false;
    }
    bg_macro_event ev;
    memset(&ev, 0, sizeof ev);
    ev.pos = st->out.len;
    ev.is_define = true;
    ev.function_like = true;
    ev.name = name_copy;
    ev.name_len = name_len;
    if (!bg_macro_event_push(p, ev)) {
      return false;
    }
    return true;
  }
  /* Empty object-like bodies (`#define GUARD` or comment-only) are valid C
   * and common include guards; record them with an empty body so they stay
   * accepted, and reject only when used in an integer constant expression. */
  size_t body_start = n;
  size_t body_len = 0;
  if (pos < n) {
    if (!(logical[pos] == ' ' || logical[pos] == '\t' ||
          logical[pos] == '\r' || logical[pos] == '\f' ||
          logical[pos] == '\v' ||
          (logical[pos] == '/' && pos + 1u < n &&
           (logical[pos + 1u] == '*' || logical[pos + 1u] == '/')))) {
      return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                         diag_end, ANL_DIAG_FORMAT,
                         "malformed #define directive: expected macro body");
    }
    body_start = bg_skip_directive_ws(logical, n, pos);
    size_t k = body_start;
    size_t last_sig = body_start;
    while (k < n) {
      if (logical[k] == '\'' || logical[k] == '"') {
        const char quote = logical[k];
        k += 1u;
        while (k < n && logical[k] != quote) {
          if (logical[k] == '\\' && k + 1u < n) {
            k += 1u;
          }
          k += 1u;
        }
        if (k < n) {
          k += 1u;
        }
        last_sig = k;
        continue;
      }
      if (logical[k] == '/' && k + 1u < n && logical[k + 1u] == '*') {
        k += 2u;
        bool closed = false;
        while (k + 1u < n) {
          if (logical[k] == '*' && logical[k + 1u] == '/') {
            k += 2u;
            closed = true;
            break;
          }
          k += 1u;
        }
        if (!closed) {
          k = n;
        }
        continue;
      }
      if (logical[k] == '/' && k + 1u < n && logical[k + 1u] == '/') {
        break;
      }
      if (logical[k] == ' ' || logical[k] == '\t' || logical[k] == '\r' ||
          logical[k] == '\f' || logical[k] == '\v') {
        k += 1u;
        continue;
      }
      last_sig = k + 1u;
      k += 1u;
    }
    if (last_sig > body_start) {
      body_len = last_sig - body_start;
    }
  }
  const bg_macro_event *active =
      bg_macro_active_now(p, logical + name_start, name_len);
  if (active != NULL && !active->function_like) {
    if (active->body_len == body_len &&
        memcmp(active->body, logical + body_start, body_len) == 0) {
      return true; /* identical redefinition is allowed */
    }
    return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                       diag_end, ANL_DIAG_FORMAT,
                       "differing redefinition of macro '%.*s'",
                       (int)name_len, logical + name_start);
  }
  char *name_copy = bg_strndup(p, logical + name_start, name_len);
  if (name_copy == NULL) {
    return false;
  }
  char *body_copy = bg_strndup(p, logical + body_start, body_len);
  if (body_copy == NULL) {
    return false;
  }
  bg_macro_event ev;
  memset(&ev, 0, sizeof ev);
  ev.pos = st->out.len;
  ev.is_define = true;
  ev.name = name_copy;
  ev.name_len = name_len;
  ev.body = body_copy;
  ev.body_len = body_len;
  if (!bg_macro_event_push(p, ev)) {
    return false;
  }
  return true;
}

static bool bg_handle_undef(bg_parser *p, bg_include_state *st,
                            const char *file_path, bool top_level,
                            size_t line, size_t col,
                            size_t diag_start, size_t diag_end,
                            const char *logical, size_t n,
                            size_t after_word) {
  size_t pos = bg_skip_directive_ws(logical, n, after_word);
  if (pos >= n) {
    return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                       diag_end, ANL_DIAG_FORMAT,
                       "malformed #undef directive: expected macro name");
  }
  if (!bg_is_macro_ident_start(logical[pos])) {
    return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                       diag_end, ANL_DIAG_FORMAT,
                       "malformed #undef directive: invalid macro name");
  }
  const size_t name_start = pos;
  pos += 1u;
  while (pos < n && bg_is_macro_ident_char(logical[pos])) {
    pos += 1u;
  }
  const size_t name_len = pos - name_start;
  const size_t after = bg_skip_directive_ws(logical, n, pos);
  if (after != n) {
    return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                       diag_end, ANL_DIAG_FORMAT,
                       "malformed #undef directive: unexpected tokens after "
                       "macro name");
  }
  char *name_copy = bg_strndup(p, logical + name_start, name_len);
  if (name_copy == NULL) {
    return false;
  }
  bg_macro_event ev;
  memset(&ev, 0, sizeof ev);
  ev.pos = st->out.len;
  ev.is_define = false;
  ev.name = name_copy;
  ev.name_len = name_len;
  ev.body = NULL;
  ev.body_len = 0;
  if (!bg_macro_event_push(p, ev)) {
    return false;
  }
  return true;
}

static bool bg_parse_pp_expr(bg_parser *p, bg_include_state *st,
                             bool top_level, const char *file_path,
                             size_t line, size_t col, size_t span_start,
                             size_t span_end, const char *logical, size_t n,
                             size_t expr_start, bool *out);

#define BG_COND_MAX_DEPTH 64u

typedef struct bg_cond_frame {
  bool parent_active;
  bool active;
  bool any_taken;
  bool saw_else;
  size_t open_line;
  size_t open_col;
  size_t open_diag_start;
  size_t open_diag_end;
} bg_cond_frame;

static bool bg_cond_active(const bg_cond_frame *stack, size_t count) {
  return count == 0u || stack[count - 1u].active;
}

static bool bg_directive_word_is(const char *logical, size_t word_start,
                                 size_t word_end, const char *word) {
  const size_t wlen = strlen(word);
  return word_end - word_start == wlen &&
         memcmp(logical + word_start, word, wlen) == 0;
}

static bool bg_is_conditional_word(const char *logical, size_t word_start,
                                   size_t word_end) {
  return bg_directive_word_is(logical, word_start, word_end, "if") ||
         bg_directive_word_is(logical, word_start, word_end, "ifdef") ||
         bg_directive_word_is(logical, word_start, word_end, "ifndef") ||
         bg_directive_word_is(logical, word_start, word_end, "elif") ||
         bg_directive_word_is(logical, word_start, word_end, "elifdef") ||
         bg_directive_word_is(logical, word_start, word_end, "elifndef") ||
         bg_directive_word_is(logical, word_start, word_end, "else") ||
         bg_directive_word_is(logical, word_start, word_end, "endif");
}

/* Parses an `#ifdef`/`#ifndef`/`#elifdef`/`#elifndef` macro name and reports
 * whether it is currently defined in the preprocessing macro table. */
static bool bg_parse_cond_name(bg_parser *p, bool top_level,
                               const char *file_path, size_t line, size_t col,
                               size_t diag_start, size_t diag_end,
                               const char *dir_word, const char *logical,
                               size_t n, size_t after_word, bool *defined) {
  size_t pos = bg_skip_directive_ws(logical, n, after_word);
  if (pos >= n) {
    return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                       diag_end, ANL_DIAG_FORMAT,
                       "malformed #%s directive: expected macro name",
                       dir_word);
  }
  if (!bg_is_macro_ident_start(logical[pos])) {
    return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                       diag_end, ANL_DIAG_FORMAT,
                       "malformed #%s directive: invalid macro name",
                       dir_word);
  }
  const size_t name_start = pos;
  pos += 1u;
  while (pos < n && bg_is_macro_ident_char(logical[pos])) {
    pos += 1u;
  }
  const size_t name_len = pos - name_start;
  const size_t after = bg_skip_directive_ws(logical, n, pos);
  if (after != n) {
    return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                       diag_end, ANL_DIAG_FORMAT,
                       "malformed #%s directive: unexpected tokens after "
                       "macro name",
                       dir_word);
  }
  *defined = bg_macro_active_now(p, logical + name_start, name_len) != NULL;
  return true;
}

static bool bg_handle_conditional(bg_parser *p, bg_include_state *st,
                                  bool top_level, const char *file_path,
                                  size_t line, size_t col, size_t diag_start,
                                  size_t diag_end, const char *logical,
                                  size_t n, size_t word_start,
                                  size_t word_end, size_t after_word,
                                  bg_cond_frame *stack, size_t *count) {
  const bool is_if =
      bg_directive_word_is(logical, word_start, word_end, "if");
  const bool is_ifdef =
      bg_directive_word_is(logical, word_start, word_end, "ifdef");
  const bool is_ifndef =
      bg_directive_word_is(logical, word_start, word_end, "ifndef");
  const bool is_elif =
      bg_directive_word_is(logical, word_start, word_end, "elif");
  const bool is_elifdef =
      bg_directive_word_is(logical, word_start, word_end, "elifdef");
  const bool is_elifndef =
      bg_directive_word_is(logical, word_start, word_end, "elifndef");
  const bool is_else =
      bg_directive_word_is(logical, word_start, word_end, "else");
  const bool is_endif =
      bg_directive_word_is(logical, word_start, word_end, "endif");
  if (is_if || is_ifdef || is_ifndef) {
    const bool parent_active = bg_cond_active(stack, *count);
    if (*count >= BG_COND_MAX_DEPTH) {
      return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                         diag_end, ANL_DIAG_UNSUPPORTED,
                         "conditional directive nesting exceeds limit of %u",
                         (unsigned)BG_COND_MAX_DEPTH);
    }
    bool cond = false;
    if (parent_active) {
      if (is_if) {
        if (!bg_parse_pp_expr(p, st, top_level, file_path, line, col,
                              diag_start, diag_end, logical, n, after_word,
                              &cond)) {
          return false;
        }
      } else {
        const char *word = is_ifdef ? "ifdef" : "ifndef";
        bool defined = false;
        if (!bg_parse_cond_name(p, top_level, file_path, line, col, diag_start,
                                diag_end, word, logical, n, after_word,
                                &defined)) {
          return false;
        }
        cond = is_ifndef ? !defined : defined;
      }
    }
    bg_cond_frame *frame = &stack[(*count)++];
    memset(frame, 0, sizeof *frame);
    frame->parent_active = parent_active;
    frame->active = parent_active && cond;
    frame->any_taken = parent_active && cond;
    frame->open_line = line;
    frame->open_col = col;
    frame->open_diag_start = diag_start;
    frame->open_diag_end = diag_end;
    return true;
  }
  const char *dir_word = is_elif      ? "elif"
                         : is_elifdef ? "elifdef"
                         : is_elifndef ? "elifndef"
                         : is_else    ? "else"
                                      : "endif";
  if (*count == 0u) {
    return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                       diag_end, ANL_DIAG_FORMAT,
                       "unexpected #%s without matching #if", dir_word);
  }
  bg_cond_frame *frame = &stack[*count - 1u];
  if (is_elif || is_elifdef || is_elifndef) {
    if (frame->saw_else) {
      return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                         diag_end, ANL_DIAG_FORMAT, "#%s after #else",
                         dir_word);
    }
    if (!frame->parent_active || frame->any_taken) {
      frame->active = false;
      return true;
    }
    bool cond = false;
    if (is_elif) {
      if (!bg_parse_pp_expr(p, st, top_level, file_path, line, col,
                            diag_start, diag_end, logical, n, after_word,
                            &cond)) {
        return false;
      }
    } else {
      bool defined = false;
      if (!bg_parse_cond_name(p, top_level, file_path, line, col, diag_start,
                              diag_end, dir_word, logical, n, after_word,
                              &defined)) {
        return false;
      }
      cond = is_elifndef ? !defined : defined;
    }
    frame->active = cond;
    if (cond) {
      frame->any_taken = true;
    }
    return true;
  }
  if (is_else) {
    if (frame->saw_else) {
      return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                         diag_end, ANL_DIAG_FORMAT, "#else after #else");
    }
    frame->saw_else = true;
    frame->active = frame->parent_active && !frame->any_taken;
    if (frame->active) {
      frame->any_taken = true;
    }
    return true;
  }
  if (is_endif) {
    *count -= 1u;
    return true;
  }
  return true;
}

/* Extracts the `#error` message from a logical directive line: skips leading
 * whitespace/comments after the directive word, drops block and line
 * comments, and trims trailing whitespace. Returns an arena copy (possibly
 * empty) or NULL on allocation failure. */
static char *bg_error_message_text(bg_parser *p, const char *logical,
                                   size_t n, size_t after_word) {
  size_t start = bg_skip_directive_ws(logical, n, after_word);
  char *text = (char *)bg_alloc(p, n - start + 1u, 1u);
  if (text == NULL) {
    return NULL;
  }
  size_t out = 0;
  size_t k = start;
  while (k < n) {
    if (logical[k] == '/' && k + 1u < n && logical[k + 1u] == '/') {
      break;
    }
    if (logical[k] == '/' && k + 1u < n && logical[k + 1u] == '*') {
      k += 2u;
      while (k + 1u < n &&
             !(logical[k] == '*' && logical[k + 1u] == '/')) {
        k += 1u;
      }
      if (k + 1u < n) {
        k += 2u;
      } else {
        k = n;
      }
      continue;
    }
    text[out++] = logical[k++];
  }
  while (out > 0u && (text[out - 1u] == ' ' || text[out - 1u] == '\t' ||
                      text[out - 1u] == '\r' || text[out - 1u] == '\f' ||
                      text[out - 1u] == '\v')) {
    out -= 1u;
  }
  text[out] = '\0';
  return text;
}

static bool bg_expand_file(bg_parser *p, bg_include_state *st,
                           const char *file_path, const char *data, size_t len,
                           bool top_level, size_t anchor, unsigned depth) {
  size_t i = 0;
  size_t copy_from = 0;
  size_t line = 1;
  size_t col = 1;
  size_t copy_line = 1;
  size_t copy_col = 1;
  bool in_block_comment = false;
  bool line_prefix = true;
  bg_cond_frame cond_stack[BG_COND_MAX_DEPTH];
  size_t cond_count = 0;
  while (i < len && !p->failed) {
    const bool active = bg_cond_active(cond_stack, cond_count);
    const char c = data[i];
    if (in_block_comment) {
      if (c == '*' && i + 1u < len && data[i + 1u] == '/') {
        bg_pos_advance(data, i, i + 2u, &line, &col);
        i += 2u;
        in_block_comment = false;
      } else {
        bg_pos_advance(data, i, i + 1u, &line, &col);
        i += 1u;
      }
      if (!active) {
        copy_from = i;
        copy_line = line;
        copy_col = col;
      }
      continue;
    }
    if (c == '/' && i + 1u < len && data[i + 1u] == '*') {
      in_block_comment = true;
      bg_pos_advance(data, i, i + 2u, &line, &col);
      i += 2u;
      line_prefix = false;
      if (!active) {
        copy_from = i;
        copy_line = line;
        copy_col = col;
      }
      continue;
    }
    if (c == '/' && i + 1u < len && data[i + 1u] == '/') {
      size_t j = i + 2u;
      while (j < len && data[j] != '\n') {
        j += 1u;
      }
      bg_pos_advance(data, i, j, &line, &col);
      i = j;
      line_prefix = false;
      if (!active) {
        copy_from = i;
        copy_line = line;
        copy_col = col;
      }
      continue;
    }
    if (!active) {
      /* Skipped branches: ignore strings/chars and line continuations so a
       * '#' inside them is never mistaken for a directive; update position
       * tracking so the next active slice keeps accurate file:line:col. */
      if (c == '\\' && i + 1u < len && data[i + 1u] == '\n') {
        bg_pos_advance(data, i, i + 2u, &line, &col);
        i += 2u;
        copy_from = i;
        copy_line = line;
        copy_col = col;
        continue;
      }
      if (c == '\\' && i + 2u < len && data[i + 1u] == '\r' &&
          data[i + 2u] == '\n') {
        bg_pos_advance(data, i, i + 3u, &line, &col);
        i += 3u;
        copy_from = i;
        copy_line = line;
        copy_col = col;
        continue;
      }
      if (c == '"' || c == '\'') {
        const char quote = c;
        size_t j = i + 1u;
        while (j < len) {
          const char ch = data[j];
          if (ch == '\\' && j + 1u < len) {
            if (data[j + 1u] == '\n') {
              j += 2u;
              continue;
            }
            if (data[j + 1u] == '\r' && j + 2u < len &&
                data[j + 2u] == '\n') {
              j += 3u;
              continue;
            }
            j += 2u;
            continue;
          }
          if (ch == quote) {
            j += 1u;
            break;
          }
          if (ch == '\n') {
            break;
          }
          j += 1u;
        }
        bg_pos_advance(data, i, j, &line, &col);
        i = j;
        line_prefix = false;
        copy_from = i;
        copy_line = line;
        copy_col = col;
        continue;
      }
    }
    if (line_prefix && c == '#') {
      const size_t dir_end = bg_directive_end(data, len, i);
      char *logical = (char *)bg_alloc(p, dir_end - i + 1u, 1u);
      if (logical == NULL) {
        return false;
      }
      size_t n = 0;
      size_t k = i;
      while (k < dir_end) {
        if (data[k] == '\\' && k + 1u < dir_end && data[k + 1u] == '\n') {
          k += 2u;
          continue;
        }
        if (data[k] == '\\' && k + 2u < dir_end && data[k + 1u] == '\r' &&
            data[k + 2u] == '\n') {
          k += 3u;
          continue;
        }
        if (data[k] == '\n') {
          break;
        }
        logical[n++] = data[k++];
      }
      logical[n] = '\0';
      size_t pos = bg_skip_directive_ws(logical, n, 1u);
      const size_t word_start = pos;
      while (pos < n &&
             ((logical[pos] >= 'a' && logical[pos] <= 'z') ||
              (logical[pos] >= 'A' && logical[pos] <= 'Z') ||
              (logical[pos] >= '0' && logical[pos] <= '9') ||
              logical[pos] == '_')) {
        pos += 1u;
      }
      const size_t after_word = pos;
      const bool is_include =
          pos - word_start == 7u &&
          memcmp(logical + word_start, "include", 7u) == 0;
      const bool is_define =
          pos - word_start == 6u &&
          memcmp(logical + word_start, "define", 6u) == 0;
      const bool is_undef =
          pos - word_start == 5u &&
          memcmp(logical + word_start, "undef", 5u) == 0;
      const bool is_error =
          pos - word_start == 5u &&
          memcmp(logical + word_start, "error", 5u) == 0;
      const bool is_warning =
          pos - word_start == 7u &&
          memcmp(logical + word_start, "warning", 7u) == 0;
      const bool is_cond =
          bg_is_conditional_word(logical, word_start, pos);
      if (is_cond) {
        if (active) {
          if (!bg_copy_slice(p, st, data, copy_from, i, top_level, file_path,
                             copy_line, copy_col, anchor)) {
            return false;
          }
        }
        if (!bg_handle_conditional(p, st, top_level, file_path, line, col,
                                   top_level ? i : anchor,
                                   top_level ? dir_end : anchor, logical, n,
                                   word_start, after_word, after_word,
                                   cond_stack, &cond_count)) {
          return false;
        }
        bg_pos_advance(data, i, dir_end, &line, &col);
        i = dir_end;
        copy_from = i;
        copy_line = line;
        copy_col = col;
        line_prefix = dir_end > 0u && data[dir_end - 1u] == '\n';
        continue;
      }
      if (!active) {
        bg_pos_advance(data, i, dir_end, &line, &col);
        i = dir_end;
        copy_from = i;
        copy_line = line;
        copy_col = col;
        line_prefix = dir_end > 0u && data[dir_end - 1u] == '\n';
        continue;
      }
      /* `#warning` is accepted and ignored in active branches (bindgen has no
       * warning channel); inactive branches already skipped all directives. */
      if (is_warning) {
        bg_pos_advance(data, i, dir_end, &line, &col);
        i = dir_end;
        line_prefix = dir_end > 0u && data[dir_end - 1u] == '\n';
        continue;
      }
      const size_t diag_start = top_level ? i : anchor;
      const size_t diag_end = top_level ? dir_end : anchor;
      /* Active `#error` rejects the header with a stable diagnostic carrying
       * the trimmed, comment-stripped remainder after the directive word. */
      if (is_error) {
        char *text = bg_error_message_text(p, logical, n, after_word);
        if (text == NULL) {
          return false;
        }
        if (text[0] == '\0') {
          return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                             diag_end, ANL_DIAG_UNSUPPORTED,
                             "#error directive in bindgen");
        }
        return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                           diag_end, ANL_DIAG_UNSUPPORTED,
                           "#error directive in bindgen: %s", text);
      }
      if (!is_include && !is_define && !is_undef) {
        bg_pos_advance(data, i, dir_end, &line, &col);
        i = dir_end;
        line_prefix = dir_end > 0u && data[dir_end - 1u] == '\n';
        continue;
      }
      if (is_define || is_undef) {
        if (!bg_copy_slice(p, st, data, copy_from, i, top_level, file_path,
                           copy_line, copy_col, anchor)) {
          return false;
        }
        const bool handled =
            is_define
                ? bg_handle_define(p, st, file_path, top_level, line, col,
                                   diag_start, diag_end, logical, n, after_word)
                : bg_handle_undef(p, st, file_path, top_level, line, col,
                                  diag_start, diag_end, logical, n, after_word);
        if (!handled) {
          return false;
        }
        bg_pos_advance(data, i, dir_end, &line, &col);
        i = dir_end;
        copy_from = i;
        copy_line = line;
        copy_col = col;
        line_prefix = dir_end > 0u && data[dir_end - 1u] == '\n';
        continue;
      }
      pos = bg_skip_directive_ws(logical, n, after_word);
      if (pos >= n) {
        return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                           diag_end, ANL_DIAG_FORMAT,
                           "malformed #include directive: expected quoted or "
                           "angle-bracket header name");
      }
      const char kind = logical[pos];
      if (kind == '<') {
        size_t close = pos + 1u;
        while (close < n && logical[close] != '>') {
          close += 1u;
        }
        if (close >= n) {
          return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                             diag_end, ANL_DIAG_FORMAT,
                             "unterminated angle-bracket include");
        }
        const size_t after =
            bg_skip_directive_ws(logical, n, close + 1u);
        if (after != n) {
          return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                             diag_end, ANL_DIAG_FORMAT,
                             "unexpected tokens after #include");
        }
        if (st->include_dir_count > 0u) {
          const size_t path_start = pos + 1u;
          const size_t path_len = close - path_start;
          if (path_len == 0u) {
            return bg_pre_fail(p, top_level, file_path, line, col,
                               diag_start, diag_end, ANL_DIAG_FORMAT,
                               "empty angle-bracket include path");
          }
          for (size_t q = 0; q < path_len; ++q) {
            const unsigned char ch =
                (unsigned char)logical[path_start + q];
            if (ch < 0x20u || ch == 0x7fu) {
              return bg_pre_fail(p, top_level, file_path, line, col,
                                 diag_start, diag_end, ANL_DIAG_FORMAT,
                                 "invalid character in angle-bracket include "
                                 "path");
            }
          }
          char *inc = bg_strndup(p, logical + path_start, path_len);
          if (inc == NULL) {
            return false;
          }
          if (bg_angle_name_is_absolute(inc)) {
            return bg_pre_fail(p, top_level, file_path, line, col,
                               diag_start, diag_end, ANL_DIAG_UNSUPPORTED,
                               "absolute angle-bracket include path '%s' is "
                               "not supported; use a relative header name",
                               inc);
          }
          char *canon = NULL;
          const bg_angle_result ar =
              bg_find_angle_include(p, st, inc, path_len, &canon);
          if (ar == BG_ANGLE_OOM) {
            return false;
          }
          if (ar == BG_ANGLE_IO) {
            return bg_pre_fail(p, top_level, file_path, line, col,
                               diag_start, diag_end, ANL_DIAG_IO,
                               "cannot read angle-bracket include '%s'", inc);
          }
          if (ar == BG_ANGLE_FOUND) {
            if (!bg_copy_slice(p, st, data, copy_from, i, top_level,
                               file_path, copy_line, copy_col, anchor)) {
              return false;
            }
            if (bg_visited_has(st, canon)) {
              bg_pos_advance(data, i, dir_end, &line, &col);
              i = dir_end;
              copy_from = i;
              copy_line = line;
              copy_col = col;
              line_prefix = dir_end > 0u && data[dir_end - 1u] == '\n';
              continue;
            }
            if (depth + 1u > BG_INCLUDE_MAX_DEPTH) {
              return bg_pre_fail(p, top_level, file_path, line, col,
                                 diag_start, diag_end, ANL_DIAG_UNSUPPORTED,
                                 "angle-bracket include nesting exceeds "
                                 "limit of %u",
                                 (unsigned)BG_INCLUDE_MAX_DEPTH);
            }
            anl_buf content;
            anl_buf_init(&content);
            const size_t remaining = BG_INCLUDE_MAX_BYTES - st->total_bytes;
            const bg_read_result rr =
                bg_read_limited(canon, remaining, &content);
            if (rr != BG_READ_OK) {
              anl_buf_free(&content);
              if (rr == BG_READ_OOM) {
                p->oom = true;
                return false;
              }
              if (rr == BG_READ_TOO_BIG) {
                return bg_pre_fail(p, top_level, file_path, line, col,
                                   diag_start, diag_end,
                                   ANL_DIAG_UNSUPPORTED,
                                   "total header input size exceeds limit of "
                                   "%u bytes",
                                   (unsigned)BG_INCLUDE_MAX_BYTES);
              }
              return bg_pre_fail(p, top_level, file_path, line, col,
                                 diag_start, diag_end, ANL_DIAG_IO,
                                 "cannot read angle-bracket include '%s'",
                                 inc);
            }
            st->total_bytes += content.len;
            if (!bg_visited_add(p, st, canon)) {
              anl_buf_free(&content);
              return false;
            }
            const size_t child_anchor = top_level ? i : anchor;
            const char *child_data =
                content.data != NULL ? (const char *)content.data : "";
            const bool expanded =
                bg_expand_file(p, st, canon, child_data, content.len, false,
                               child_anchor, depth + 1u);
            anl_buf_free(&content);
            if (!expanded) {
              return false;
            }
            if (!bg_append_separator(p, st)) {
              return false;
            }
          }
        }
        bg_pos_advance(data, i, dir_end, &line, &col);
        i = dir_end;
        line_prefix = dir_end > 0u && data[dir_end - 1u] == '\n';
        continue;
      }
      if (kind != '"') {
        return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                           diag_end, ANL_DIAG_FORMAT,
                           "malformed #include directive: expected quoted or "
                           "angle-bracket header name");
      }
      const size_t path_start = pos + 1u;
      size_t quote = path_start;
      while (quote < n && logical[quote] != '"') {
        quote += 1u;
      }
      if (quote >= n) {
        return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                           diag_end, ANL_DIAG_FORMAT,
                           "unterminated quoted include path");
      }
      const size_t path_len = quote - path_start;
      if (path_len == 0u) {
        return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                           diag_end, ANL_DIAG_FORMAT,
                           "empty quoted include path");
      }
      const size_t after_quote =
          bg_skip_directive_ws(logical, n, quote + 1u);
      if (after_quote != n) {
        return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                           diag_end, ANL_DIAG_FORMAT,
                           "unexpected tokens after #include");
      }
      for (size_t q = 0; q < path_len; ++q) {
        const unsigned char ch =
            (unsigned char)logical[path_start + q];
        if (ch < 0x20u || ch == 0x7fu) {
          return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                             diag_end, ANL_DIAG_FORMAT,
                             "invalid character in quoted include path");
        }
      }
      char *inc = bg_strndup(p, logical + path_start, path_len);
      if (inc == NULL) {
        return false;
      }
      if (anl_path_is_absolute(inc)) {
        return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                           diag_end, ANL_DIAG_UNSUPPORTED,
                           "absolute quoted include path '%s' is not "
                           "supported; use a path relative to the including "
                           "header",
                           inc);
      }
      if (file_path == NULL) {
        return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                           diag_end, ANL_DIAG_UNSUPPORTED,
                           "quoted include '%s' requires a header source path",
                           inc);
      }
      char *joined = bg_join_include_path(p, file_path, inc, path_len);
      if (joined == NULL) {
        return false;
      }
      char *canon_raw = realpath(joined, NULL);
      if (canon_raw == NULL) {
        return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                           diag_end, ANL_DIAG_IO,
                           "cannot read quoted include '%s'", inc);
      }
      char *canon = bg_strndup(p, canon_raw, strlen(canon_raw));
      free(canon_raw);
      if (canon == NULL) {
        return false;
      }
      if (!bg_copy_slice(p, st, data, copy_from, i, top_level, file_path,
                         copy_line, copy_col, anchor)) {
        return false;
      }
      if (bg_visited_has(st, canon)) {
        bg_pos_advance(data, i, dir_end, &line, &col);
        i = dir_end;
        copy_from = i;
        copy_line = line;
        copy_col = col;
        line_prefix = dir_end > 0u && data[dir_end - 1u] == '\n';
        continue;
      }
      if (depth + 1u > BG_INCLUDE_MAX_DEPTH) {
        return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                           diag_end, ANL_DIAG_UNSUPPORTED,
                           "quoted include nesting exceeds limit of %u",
                           (unsigned)BG_INCLUDE_MAX_DEPTH);
      }
      anl_buf content;
      anl_buf_init(&content);
      const size_t remaining = BG_INCLUDE_MAX_BYTES - st->total_bytes;
      const bg_read_result rr = bg_read_limited(canon, remaining, &content);
      if (rr != BG_READ_OK) {
        anl_buf_free(&content);
        if (rr == BG_READ_OOM) {
          p->oom = true;
          return false;
        }
        if (rr == BG_READ_TOO_BIG) {
          return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                             diag_end, ANL_DIAG_UNSUPPORTED,
                             "total header input size exceeds limit of %u "
                             "bytes",
                             (unsigned)BG_INCLUDE_MAX_BYTES);
        }
        return bg_pre_fail(p, top_level, file_path, line, col, diag_start,
                           diag_end, ANL_DIAG_IO,
                           "cannot read quoted include '%s'", inc);
      }
      st->total_bytes += content.len;
      if (!bg_visited_add(p, st, canon)) {
        anl_buf_free(&content);
        return false;
      }
      const size_t child_anchor = top_level ? i : anchor;
      const char *child_data =
          content.data != NULL ? (const char *)content.data : "";
      const bool expanded =
          bg_expand_file(p, st, canon, child_data, content.len, false,
                         child_anchor, depth + 1u);
      anl_buf_free(&content);
      if (!expanded) {
        return false;
      }
      if (!bg_append_separator(p, st)) {
        return false;
      }
      bg_pos_advance(data, i, dir_end, &line, &col);
      i = dir_end;
      copy_from = i;
      copy_line = line;
      copy_col = col;
      line_prefix = dir_end > 0u && data[dir_end - 1u] == '\n';
      continue;
    }
    bg_pos_advance(data, i, i + 1u, &line, &col);
    if (c == '\n') {
      line_prefix = true;
    } else if (c != ' ' && c != '\t' && c != '\r' && c != '\f' &&
               c != '\v') {
      line_prefix = false;
    }
    i += 1u;
    if (!active) {
      copy_from = i;
      copy_line = line;
      copy_col = col;
    }
  }
  if (p->failed) {
    return false;
  }
  if (cond_count > 0u) {
    const bg_cond_frame *frame = &cond_stack[cond_count - 1u];
    return bg_pre_fail(p, top_level, file_path, frame->open_line,
                       frame->open_col, frame->open_diag_start,
                       frame->open_diag_end, ANL_DIAG_FORMAT,
                       "unterminated conditional directive (missing #endif)");
  }
  return bg_copy_slice(p, st, data, copy_from, len, top_level, file_path,
                       copy_line, copy_col, anchor);
}

static bool bg_preprocess(bg_parser *p, const anl_bindgen_options *options,
                          anl_buf *out) {
  bg_include_state st;
  memset(&st, 0, sizeof st);
  anl_buf_init(&st.out);
  st.source_path = options->source_path;
  st.include_dirs = options->include_dirs;
  st.include_dir_count =
      options->include_dirs != NULL ? options->include_dir_count : 0u;
  if (p->orig_len > BG_INCLUDE_MAX_BYTES) {
    bg_fail(p, 0, p->orig_len, ANL_DIAG_UNSUPPORTED,
            "total header input size exceeds limit of %u bytes",
            (unsigned)BG_INCLUDE_MAX_BYTES);
    return false;
  }
  st.total_bytes = p->orig_len;
  const char *top_path = NULL;
  if (options->source_path != NULL && options->source_path[0] != '\0') {
    char *canon_raw = realpath(options->source_path, NULL);
    if (canon_raw != NULL) {
      size_t canon_len = strlen(canon_raw);
      char *canon = bg_strndup(p, canon_raw, canon_len);
      free(canon_raw);
      if (canon == NULL) {
        anl_buf_free(&st.out);
        return false;
      }
      top_path = canon;
    } else {
      top_path = bg_strndup(p, options->source_path,
                            strlen(options->source_path));
      if (top_path == NULL) {
        anl_buf_free(&st.out);
        return false;
      }
    }
    if (!bg_visited_add(p, &st, top_path)) {
      anl_buf_free(&st.out);
      return false;
    }
  }
  if (!bg_expand_file(p, &st, top_path, p->orig_src, p->orig_len, true, 0u,
                      0u)) {
    anl_buf_free(&st.out);
    return false;
  }
  p->segments = st.segs;
  p->segment_count = st.seg_count;
  *out = st.out;
  return true;
}

static bool bg_is_lower_name(const char *s, size_t length) {
  if (length == 0u || !(s[0] >= 'a' && s[0] <= 'z')) {
    return false;
  }
  for (size_t i = 1u; i < length; ++i) {
    const char c = s[i];
    if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_')) {
      return false;
    }
  }
  return true;
}

static bool bg_is_identifier(const char *s, size_t length) {
  if (length == 0u) {
    return false;
  }
  const char c0 = s[0];
  if (!((c0 >= 'A' && c0 <= 'Z') || (c0 >= 'a' && c0 <= 'z') || c0 == '_')) {
    return false;
  }
  for (size_t i = 1u; i < length; ++i) {
    const char c = s[i];
    if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
          (c >= '0' && c <= '9') || c == '_')) {
      return false;
    }
  }
  return true;
}

static bool bg_is_c_keyword(const char *s, size_t length) {
  static const char *const keywords[] = {
      "auto",     "break",    "case",     "char",   "const",
      "continue", "default",  "do",       "double", "else",
      "enum",     "extern",   "float",    "for",    "goto",
      "if",       "inline",   "int",      "long",   "register",
      "restrict", "return",   "short",    "signed", "sizeof",
      "static",   "struct",   "switch",   "typedef", "union",
      "unsigned", "void",     "volatile", "while",  "_Alignas",
      "_Alignof", "_Atomic",  "_Bool",    "_Complex", "_Generic",
      "_Imaginary", "_Noreturn", "_Static_assert", "_Thread_local",
  };
  for (size_t i = 0; i < sizeof keywords / sizeof keywords[0]; ++i) {
    const size_t n = strlen(keywords[i]);
    if (n == length && memcmp(keywords[i], s, n) == 0) {
      return true;
    }
  }
  return false;
}

static bool bg_is_qname(const char *s) {
  if (s == NULL || s[0] == '\0') {
    return false;
  }
  const size_t length = strlen(s);
  size_t start = 0;
  for (size_t i = 0; i <= length; ++i) {
    if (i == length || s[i] == '.') {
      if (!bg_is_lower_name(s + start, i - start)) {
        return false;
      }
      start = i + 1u;
    }
  }
  return true;
}

static bool bg_is_profile(const char *s) {
  if (s == NULL || !(s[0] >= 'a' && s[0] <= 'z')) {
    return false;
  }
  for (size_t i = 1u; s[i] != '\0'; ++i) {
    const char c = s[i];
    if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-')) {
      return false;
    }
  }
  return true;
}

static bool bg_is_safe_string(const char *s) {
  if (s == NULL || s[0] == '\0') {
    return false;
  }
  for (size_t i = 0; s[i] != '\0'; ++i) {
    const unsigned char c = (unsigned char)s[i];
    if (c < 0x20u || c == 0x7fu) {
      return false;
    }
  }
  return true;
}

static bool bg_tok_is(const bg_token *t, const char *keyword) {
  if (t->kind != BG_TOK_IDENT) {
    return false;
  }
  const size_t n = strlen(keyword);
  return t->len == n && memcmp(t->text, keyword, n) == 0;
}

static bool bg_is_punct(const bg_token *t, char c) {
  return t->kind == BG_TOK_PUNCT && t->len == 1u && t->text[0] == c;
}

static bg_token bg_lex(bg_parser *p) {
  const char *s = p->src;
  const size_t n = p->len;
  size_t i = p->pos;
  bg_token eof = {.kind = BG_TOK_EOF, .text = s + n, .len = 0,
                  .start = n, .end = n};
  if (p->failed) {
    return eof;
  }
  for (;;) {
    while (i < n) {
      const char c = s[i];
      if (c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\f' ||
          c == '\v') {
        i += 1u;
      } else {
        break;
      }
    }
    if (i + 1u < n && s[i] == '/' && s[i + 1u] == '/') {
      i += 2u;
      while (i < n && s[i] != '\n') {
        i += 1u;
      }
      continue;
    }
    if (i + 1u < n && s[i] == '/' && s[i + 1u] == '*') {
      const size_t start = i;
      i += 2u;
      bool closed = false;
      while (i + 1u < n) {
        if (s[i] == '*' && s[i + 1u] == '/') {
          i += 2u;
          closed = true;
          break;
        }
        i += 1u;
      }
      if (!closed) {
        p->pos = n;
        bg_fail(p, start, n, ANL_DIAG_FORMAT, "unterminated C comment");
        return eof;
      }
      continue;
    }
    if (i < n && s[i] == '#') {
      while (i < n) {
        if (s[i] == '\\' && i + 1u < n && s[i + 1u] == '\n') {
          i += 2u;
          continue;
        }
        if (s[i] == '\\' && i + 2u < n && s[i + 1u] == '\r' &&
            s[i + 2u] == '\n') {
          i += 3u;
          continue;
        }
        if (s[i] == '\n') {
          i += 1u;
          break;
        }
        i += 1u;
      }
      continue;
    }
    break;
  }

  p->pos = i;
  if (i >= n) {
    return eof;
  }
  const unsigned char c = (unsigned char)s[i];
  if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c == '_') {
    const size_t start = i;
    i += 1u;
    while (i < n) {
      const unsigned char d = (unsigned char)s[i];
      if ((d >= 'A' && d <= 'Z') || (d >= 'a' && d <= 'z') ||
          (d >= '0' && d <= '9') || d == '_') {
        i += 1u;
      } else {
        break;
      }
    }
    p->pos = i;
    bg_token tok = {.kind = BG_TOK_IDENT, .text = s + start,
                    .len = i - start, .start = start, .end = i};
    return tok;
  }
  if (c >= '0' && c <= '9') {
    const size_t start = i;
    i += 1u;
    while (i < n) {
      const unsigned char d = (unsigned char)s[i];
      if ((d >= '0' && d <= '9') || (d >= 'a' && d <= 'z') ||
          (d >= 'A' && d <= 'Z') || d == '_') {
        i += 1u;
      } else {
        break;
      }
    }
    p->pos = i;
    bg_token tok = {.kind = BG_TOK_NUMBER, .text = s + start,
                    .len = i - start, .start = start, .end = i};
    return tok;
  }
  if (c == '.' && i + 2u < n && s[i + 1u] == '.' && s[i + 2u] == '.') {
    p->pos = i + 3u;
    bg_token tok = {.kind = BG_TOK_ELLIPSIS, .text = s + i, .len = 3u,
                    .start = i, .end = i + 3u};
    return tok;
  }
  if (c == '(' || c == ')' || c == ',' || c == ';' || c == '*' || c == '[' ||
      c == ']' || c == '{' || c == '}' || c == '"' || c == '.' || c == '=' ||
      c == ':' || c == '-' || c == '+') {
    p->pos = i + 1u;
    bg_token tok = {.kind = BG_TOK_PUNCT, .text = s + i, .len = 1u,
                    .start = i, .end = i + 1u};
    return tok;
  }
  p->pos = i + 1u;
  bg_fail(p, i, i + 1u, ANL_DIAG_FORMAT,
          "unexpected character in C header");
  return eof;
}

static void bg_advance(bg_parser *p) {
  if (p->has_peek) {
    p->tok = p->peek;
    p->has_peek = false;
    return;
  }
  p->tok = bg_lex(p);
}

static const bg_token *bg_peek(bg_parser *p) {
  if (!p->has_peek) {
    p->peek = bg_lex(p);
    p->has_peek = true;
  }
  return &p->peek;
}

static const char *bg_alias_scalar_name(const char *s, size_t len) {
  static const struct {
    const char *name;
    const char *scalar;
  } aliases[] = {
      {"size_t", "c-size"},     {"ssize_t", "c-ssize"},
      {"ptrdiff_t", "c-ptrdiff"}, {"int8_t", "c-int8"},
      {"uint8_t", "c-uint8"},   {"int16_t", "c-int16"},
      {"uint16_t", "c-uint16"}, {"int32_t", "c-int32"},
      {"uint32_t", "c-uint32"}, {"int64_t", "c-int64"},
      {"uint64_t", "c-uint64"},
  };
  for (size_t i = 0; i < sizeof aliases / sizeof aliases[0]; ++i) {
    if (strlen(aliases[i].name) == len &&
        memcmp(aliases[i].name, s, len) == 0) {
      return aliases[i].scalar;
    }
  }
  return NULL;
}

static const char *bg_alias_scalar(const bg_token *t) {
  if (t->kind != BG_TOK_IDENT) {
    return NULL;
  }
  return bg_alias_scalar_name(t->text, t->len);
}

static bg_named *bg_push_named(bg_parser *p) {
  if (p->named_count == p->named_cap) {
    const size_t new_cap = p->named_cap == 0u ? 8u : p->named_cap * 2u;
    bg_named **grown = (bg_named **)bg_alloc(p, new_cap, sizeof(bg_named *));
    if (grown == NULL) {
      return NULL;
    }
    if (p->named_count > 0u) {
      memcpy(grown, p->named, p->named_count * sizeof(bg_named *));
    }
    p->named = grown;
    p->named_cap = new_cap;
  }
  bg_named *entry = (bg_named *)bg_alloc(p, 1u, sizeof(bg_named));
  if (entry == NULL) {
    return NULL;
  }
  memset(entry, 0, sizeof(*entry));
  p->named[p->named_count++] = entry;
  return entry;
}

static bg_named *bg_find_tag(bg_parser *p, const char *tag, size_t len) {
  for (size_t i = 0; i < p->named_count; ++i) {
    bg_named *entry = p->named[i];
    if (entry->tag != NULL && strlen(entry->tag) == len &&
        memcmp(entry->tag, tag, len) == 0) {
      return entry;
    }
  }
  return NULL;
}

static bool bg_emitted_name_exists(bg_parser *p, const char *name,
                                   size_t len) {
  for (size_t i = 0; i < p->named_count; ++i) {
    bg_named *entry = p->named[i];
    if (entry->emit_name != NULL && strlen(entry->emit_name) == len &&
        memcmp(entry->emit_name, name, len) == 0) {
      return true;
    }
  }
  return false;
}

static const bg_typedef *bg_find_typedef(bg_parser *p, const char *name,
                                         size_t len) {
  for (size_t i = 0; i < p->typedef_count; ++i) {
    if (p->typedefs[i].name_len == len &&
        memcmp(p->typedefs[i].name, name, len) == 0) {
      return &p->typedefs[i];
    }
  }
  return NULL;
}

static const char *bg_kind_name(bg_named_kind kind) {
  switch (kind) {
    case BG_NAMED_STRUCT:
      return "struct";
    case BG_NAMED_UNION:
      return "union";
    case BG_NAMED_ENUM:
      return "enum";
  }
  return "type";
}

static bool bg_parse_aggregate_body(bg_parser *p, bg_named *entry);
static bool bg_parse_static_assert(bg_parser *p);
static bool bg_parse_enum_body(bg_parser *p, bg_named *entry,
                               bg_type underlying);
static bool bg_parse_enum_underlying(bg_parser *p, bg_type *underlying,
                                     size_t *start, size_t *end);

typedef struct bg_cval {
  uint64_t bits; /* two's-complement 64-bit bit pattern */
  bool unsig;    /* true: unsigned 64-bit value; false: signed 64-bit */
} bg_cval;

/* Parses and evaluates a bounded integer constant expression starting at the
 * raw source offset `start` (used for enum member initializers and array
 * lengths). On success the main parser token stream is re-synced just past
 * the expression and *end_pos receives the offset of the first token after
 * the expression. */
static bool bg_parse_const_expr(bg_parser *p, const char *context,
                                size_t start, bg_cval *out, size_t *end_pos);

/* Returns the offset of the first non-blank, non-comment character at or
 * after `from` (source length when only blanks remain). */
static size_t bg_cexpr_scan_start(bg_parser *p, size_t from);

static bool bg_check_lower_type_name(bg_parser *p, const bg_token *t,
                                     const char *what) {
  if (bg_is_c_keyword(t->text, t->len) ||
      !bg_is_lower_name(t->text, t->len)) {
    return bg_fail(p, t->start, t->end, ANL_DIAG_E_FFI_ABI,
                   "%s '%.*s' is not a lowercase identifier required for an "
                   ".anlbind binding ID",
                   what, (int)t->len, t->text);
  }
  return true;
}

static bool bg_parse_tag_spec(bg_parser *p, bg_named_kind kind,
                              size_t kw_start, size_t kw_end, bool allow_anon,
                              bg_type *out) {
  if (!p->baseline_abi) {
    return bg_fail(
        p, kw_start, kw_end, ANL_DIAG_UNSUPPORTED,
        "struct/union/enum types require --target x86_64-unknown-linux-gnu "
        "and --c-abi sysv-amd64-v1 in bindgen");
  }
  bg_advance(p); /* consume struct/union/enum */
  const char *tag = NULL;
  size_t tag_len = 0;
  if (p->tok.kind == BG_TOK_IDENT) {
    const bg_token tag_tok = p->tok;
    if (!bg_is_c_keyword(tag_tok.text, tag_tok.len)) {
      if (!bg_is_lower_name(tag_tok.text, tag_tok.len)) {
        return bg_fail(
            p, tag_tok.start, tag_tok.end, ANL_DIAG_E_FFI_ABI,
            "type name '%.*s' is not a lowercase identifier required for an "
            ".anlbind binding ID",
            (int)tag_tok.len, tag_tok.text);
      }
      tag = bg_strndup(p, tag_tok.text, tag_tok.len);
      if (tag == NULL) {
        return false;
      }
      tag_len = tag_tok.len;
    } else {
      return bg_fail(p, tag_tok.start, tag_tok.end, ANL_DIAG_E_FFI_ABI,
                     "type name '%.*s' is a C keyword",
                     (int)tag_tok.len, tag_tok.text);
    }
    bg_advance(p);
  }
  (void)tag_len;

  bg_type underlying;
  memset(&underlying, 0, sizeof underlying);
  bool has_underlying = false;
  if (kind == BG_NAMED_ENUM && bg_is_punct(&p->tok, ':')) {
    bg_advance(p);
    size_t under_start = 0;
    size_t under_end = 0;
    if (!bg_parse_enum_underlying(p, &underlying, &under_start, &under_end)) {
      return false;
    }
    has_underlying = true;
  }

  const bool has_body = bg_is_punct(&p->tok, '{');
  if (!has_body) {
    if (tag == NULL) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                     "expected %s tag or definition",
                     bg_kind_name(kind));
    }
    if (has_underlying) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                     "forward declaration of enum with an explicit underlying "
                     "type is not supported by bindgen");
    }
    bg_named *entry = bg_find_tag(p, tag, tag_len);
    if (entry != NULL) {
      if (entry->kind != kind) {
        return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_E_FFI_ABI,
                       "tag '%s' redeclared with a different kind", tag);
      }
    } else {
      entry = bg_push_named(p);
      if (entry == NULL) {
        return false;
      }
      entry->kind = kind;
      entry->tag = tag;
      entry->emit_name = tag;
      entry->state = BG_NAMED_INCOMPLETE;
    }
    memset(out, 0, sizeof(*out));
    out->kind = BG_TYPE_NAMED;
    out->named = entry;
    return true;
  }

  if (tag == NULL && !allow_anon) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                   "anonymous %s types are not supported by bindgen",
                   bg_kind_name(kind));
  }

  bg_named *entry = NULL;
  if (tag != NULL) {
    entry = bg_find_tag(p, tag, tag_len);
    if (entry != NULL) {
      if (entry->kind != kind) {
        return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_E_FFI_ABI,
                       "tag '%s' redeclared with a different kind", tag);
      }
      if (entry->state != BG_NAMED_INCOMPLETE) {
        return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_E_FFI_ABI,
                       "redefinition of %s '%s'", bg_kind_name(kind), tag);
      }
    } else {
      entry = bg_push_named(p);
      if (entry == NULL) {
        return false;
      }
      entry->kind = kind;
      entry->tag = tag;
      entry->emit_name = tag;
    }
  } else {
    entry = bg_push_named(p);
    if (entry == NULL) {
      return false;
    }
    entry->kind = kind;
    entry->tag = NULL;
    entry->emit_name = NULL;
  }
  entry->state = BG_NAMED_IN_PROGRESS;

  if (kind == BG_NAMED_ENUM) {
    if (has_underlying) {
      entry->underlying = underlying;
    } else {
      memset(&entry->underlying, 0, sizeof entry->underlying);
      entry->underlying.kind = BG_TYPE_SCALAR;
      entry->underlying.name = "c-int";
    }
    if (!bg_parse_enum_body(p, entry, entry->underlying)) {
      return false;
    }
  } else {
    if (!bg_parse_aggregate_body(p, entry)) {
      return false;
    }
  }
  memset(out, 0, sizeof(*out));
  out->kind = BG_TYPE_NAMED;
  out->named = entry;
  return true;
}

static bool bg_parse_type_spec(bg_parser *p, bg_type *out,
                               bool allow_anon_agg, bool allow_anon_enum);

/* Parse an enum underlying type specifier after ':' before the body brace.
 * Kept separate from bg_parse_tag_spec's lookahead to preserve a clean
 * recursive type-specifier parser. */
static bool bg_validate_enum_underlying(bg_parser *p, bg_type *underlying,
                                        size_t start, size_t end) {
  if (underlying->kind != BG_TYPE_SCALAR) {
    return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                   "enum underlying type must be an integer scalar");
  }
  const bg_scalar_info *info = bg_scalar_lookup(underlying->name);
  if (info == NULL || !info->is_integer) {
    return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                   "enum underlying type must be an integer scalar");
  }
  underlying->is_const = false;
  return true;
}

typedef enum bg_decl_ctx {
  BG_DECL_TYPEDEF = 0,
  BG_DECL_FIELD,
  BG_DECL_PARAM,
  BG_DECL_CALLBACK_PARAM,
  BG_DECL_GLOBAL
} bg_decl_ctx;

typedef struct bg_array_dim {
  size_t length;
  bool unspecified;
  size_t start;
  size_t end;
} bg_array_dim;

static bool bg_copy_type(bg_parser *p, const bg_type *src, bg_type **out) {
  if (src == NULL) {
    p->oom = true;
    return false;
  }
  bg_type *copy = (bg_type *)bg_alloc(p, 1u, sizeof(bg_type));
  if (copy == NULL) {
    return false;
  }
  *copy = *src;
  *out = copy;
  return true;
}

static bool bg_type_add_const(bg_parser *p, bg_type type, bool add,
                              bg_type *out) {
  if (!add) {
    *out = type;
    return true;
  }
  if (type.kind == BG_TYPE_ARRAY) {
    if (type.inner == NULL) {
      *out = type;
      return true;
    }
    bg_type elem;
    if (!bg_type_add_const(p, *type.inner, true, &elem)) {
      return false;
    }
    bg_type *elem_copy = NULL;
    if (!bg_copy_type(p, &elem, &elem_copy)) {
      return false;
    }
    *out = type;
    out->is_const = false;
    out->inner = elem_copy;
    return true;
  }
  *out = type;
  out->is_const = true;
  return true;
}

static const char *bg_named_label(const bg_named *entry) {
  if (entry == NULL) {
    return "<anonymous>";
  }
  if (entry->emit_name != NULL) {
    return entry->emit_name;
  }
  if (entry->tag != NULL) {
    return entry->tag;
  }
  return "<anonymous>";
}

static bool bg_type_wrap_pointer(bg_parser *p, bg_type base, bool ptr_const,
                                 size_t start, size_t end, bg_type *out) {
  if (base.kind == BG_TYPE_ARRAY) {
    return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                   "pointer-to-array types are not supported by bindgen");
  }
  if (base.kind == BG_TYPE_FNPTR) {
    return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                   "pointer-to-pointer function pointer types are not supported "
                   "by bindgen");
  }
  bg_type *inner = NULL;
  if (!bg_copy_type(p, &base, &inner)) {
    return false;
  }
  bg_type ptr;
  memset(&ptr, 0, sizeof ptr);
  ptr.kind = BG_TYPE_PTR;
  ptr.inner = inner;
  ptr.is_const = ptr_const;
  *out = ptr;
  return true;
}

static bool bg_check_array_element(bg_parser *p, const bg_type *elem,
                                   size_t start, size_t end) {
  if (elem->kind == BG_TYPE_VOID) {
    return bg_fail(p, start, end, ANL_DIAG_TYPE_INVALID,
                   "array of void is not allowed");
  }
  if (elem->kind == BG_TYPE_FNPTR) {
    return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                   "array of function pointer types are not supported by "
                   "bindgen");
  }
  if (elem->kind == BG_TYPE_ARRAY) {
    if (elem->array_unspecified) {
      return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                     "array types with an unspecified inner dimension are not "
                     "supported by bindgen");
    }
    return true;
  }
  if (elem->kind == BG_TYPE_NAMED) {
    bg_named *entry = elem->named;
    if (entry == NULL) {
      return bg_fail(p, start, end, ANL_DIAG_E_FFI_ABI, "unknown named type");
    }
    if (entry->state == BG_NAMED_IN_PROGRESS) {
      return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                     "recursive by-value %s '%s' is not supported by bindgen",
                     bg_kind_name(entry->kind), bg_named_label(entry));
    }
    if (entry->state != BG_NAMED_COMPLETE) {
      return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                     "incomplete %s '%s' cannot be used as an array element in "
                     "bindgen",
                     bg_kind_name(entry->kind), bg_named_label(entry));
    }
  }
  return true;
}

static bool bg_type_wrap_array(bg_parser *p, bg_type elem, size_t length,
                               bool unspecified, size_t start, size_t end,
                               bg_type *out) {
  if (!unspecified && length == 0u) {
    return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                   "zero-length array types are not supported by bindgen");
  }
  if (!bg_check_array_element(p, &elem, start, end)) {
    return false;
  }
  bg_type *inner = NULL;
  if (!bg_copy_type(p, &elem, &inner)) {
    return false;
  }
  bg_type arr;
  memset(&arr, 0, sizeof arr);
  arr.kind = BG_TYPE_ARRAY;
  arr.inner = inner;
  arr.array_len = length;
  arr.array_unspecified = unspecified;
  *out = arr;
  return true;
}

typedef struct bg_star_list {
  bool *conses;
  size_t count;
  size_t cap;
  size_t start;
  size_t end;
} bg_star_list;

static bool bg_star_list_push(bg_parser *p, bg_star_list *list, bool is_const,
                              size_t start, size_t end) {
  if (list->count == list->cap) {
    const size_t new_cap = list->cap == 0u ? 4u : list->cap * 2u;
    bool *grown = (bool *)bg_alloc(p, new_cap, sizeof(bool));
    if (grown == NULL) {
      return false;
    }
    if (list->count > 0u) {
      memcpy(grown, list->conses, list->count * sizeof(bool));
    }
    list->conses = grown;
    list->cap = new_cap;
  }
  if (list->count == 0u) {
    list->start = start;
  }
  list->end = end;
  list->conses[list->count++] = is_const;
  return true;
}

static bool bg_parse_star_list(bg_parser *p, bg_star_list *out) {
  memset(out, 0, sizeof(*out));
  out->start = p->tok.start;
  out->end = p->tok.start;
  while (bg_is_punct(&p->tok, '*')) {
    const bg_token star = p->tok;
    bg_advance(p);
    bool is_const = false;
    for (;;) {
      if (bg_tok_is(&p->tok, "const")) {
        is_const = true;
        bg_advance(p);
        continue;
      }
      /* `restrict` is an aliasing hint only: accept it after `*` in any
       * order with `const` and ignore it (no ABI, layout or type effect). */
      if (bg_tok_is(&p->tok, "restrict")) {
        bg_advance(p);
        continue;
      }
      if (bg_tok_is(&p->tok, "volatile")) {
        return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                       "pointer qualifier '%.*s' is not supported by bindgen",
                       (int)p->tok.len, p->tok.text);
      }
      break;
    }
    if (!bg_star_list_push(p, out, is_const, star.start, star.end)) {
      return false;
    }
  }
  return true;
}

static bool bg_apply_star_list(bg_parser *p, bg_type base,
                               const bg_star_list *stars, size_t span_start,
                               size_t span_end, bg_type *out) {
  bg_type cur = base;
  for (size_t i = 0; i < stars->count; ++i) {
    const size_t start = stars->start < stars->end ? stars->start : span_start;
    const size_t end = stars->start < stars->end ? stars->end : span_end;
    bg_type next;
    if (!bg_type_wrap_pointer(p, cur, stars->conses[i], start, end, &next)) {
      return false;
    }
    cur = next;
  }
  *out = cur;
  return true;
}

static bool bg_parse_array_dim(bg_parser *p, bg_decl_ctx ctx, size_t dim_index,
                               bg_array_dim *out) {
  memset(out, 0, sizeof(*out));
  out->start = p->tok.start;
  /* p->pos points right after '['. Route expression heads that the main
   * lexer cannot tokenize ('~', '!', character literals) directly to the
   * constant-expression sub-lexer; everything else goes through the main
   * token stream so keyword/terminator checks keep working. */
  const size_t scan = bg_cexpr_scan_start(p, p->tok.end);
  const bool starts_expr =
      scan < p->len &&
      (p->src[scan] == '+' || p->src[scan] == '-' || p->src[scan] == '~' ||
       p->src[scan] == '!' || p->src[scan] == '(' || p->src[scan] == '\'');
  if (!starts_expr) {
    bg_advance(p); /* consume '['; lexes the dimension head token */
    if (p->tok.kind == BG_TOK_EOF) {
      return bg_fail(p, out->start, p->tok.end, ANL_DIAG_FORMAT,
                     "unterminated array declarator");
    }
    const bool is_param =
        ctx == BG_DECL_PARAM || ctx == BG_DECL_CALLBACK_PARAM;
    bool array_restrict = false;
    bool array_const = false;
    size_t array_const_start = 0;
    size_t array_const_end = 0;
    for (;;) {
      if (bg_tok_is(&p->tok, "static")) {
        return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                       "array types with 'static' are not supported by "
                       "bindgen");
      }
      if (bg_tok_is(&p->tok, "restrict")) {
        if (!is_param) {
          return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                         "array qualifier '%.*s' is not supported by bindgen",
                         (int)p->tok.len, p->tok.text);
        }
        /* In a function parameter array declarator `restrict` qualifies the
         * adjusted pointer parameter only: ignore it. */
        array_restrict = true;
        bg_advance(p);
        continue;
      }
      if (bg_tok_is(&p->tok, "const")) {
        if (!is_param) {
          return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                         "array qualifier '%.*s' is not supported by bindgen",
                         (int)p->tok.len, p->tok.text);
        }
        if (!array_const) {
          array_const_start = p->tok.start;
          array_const_end = p->tok.end;
        }
        array_const = true;
        bg_advance(p);
        continue;
      }
      if (bg_tok_is(&p->tok, "volatile")) {
        return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                       "array qualifier '%.*s' is not supported by bindgen",
                       (int)p->tok.len, p->tok.text);
      }
      break;
    }
    if (array_const && !array_restrict) {
      /* Preserve the existing rejection for `const` alone in array
       * brackets; only qualifier lists that include `restrict` are
       * accepted for parameter declarators. */
      return bg_fail(p, array_const_start, array_const_end,
                     ANL_DIAG_UNSUPPORTED,
                     "array qualifier 'const' is not supported by bindgen");
    }
    if (bg_is_punct(&p->tok, ']')) {
      out->unspecified = true;
      out->end = p->tok.end;
      bg_advance(p);
      if (ctx == BG_DECL_FIELD) {
        return bg_fail(p, out->start, out->end, ANL_DIAG_UNSUPPORTED,
                       "flexible array types are not supported by bindgen");
      }
      if (!is_param) {
        return bg_fail(p, out->start, out->end, ANL_DIAG_UNSUPPORTED,
                       "unspecified-length array types are not supported by "
                       "bindgen");
      }
      if (dim_index != 0u) {
        return bg_fail(p, out->start, out->end, ANL_DIAG_UNSUPPORTED,
                       "array types with an unspecified inner dimension are "
                       "not supported by bindgen");
      }
      return true;
    }
    if (p->tok.kind == BG_TOK_EOF) {
      return bg_fail(p, out->start, p->tok.end, ANL_DIAG_FORMAT,
                     "unterminated array declarator");
    }
  }
  const size_t expr_start = starts_expr ? scan : p->tok.start;
  bg_cval cval;
  size_t expr_end = 0;
  if (!bg_parse_const_expr(p, "array length", expr_start, &cval, &expr_end)) {
    return false;
  }
  if (!bg_is_punct(&p->tok, ']')) {
    if (p->tok.kind == BG_TOK_EOF) {
      return bg_fail(p, out->start, p->tok.end, ANL_DIAG_FORMAT,
                     "unterminated array declarator");
    }
    return bg_fail(p, expr_start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected ']' after array length in bindgen");
  }
  out->end = p->tok.end;
  bg_advance(p); /* consume ']' */
  const uint64_t mag = cval.bits;
  if (!cval.unsig && (int64_t)cval.bits < 0) {
    return bg_fail(p, expr_start, expr_end, ANL_DIAG_UNSUPPORTED,
                   "array length must be a positive integer constant in "
                   "bindgen");
  }
  if (mag == 0u) {
    return bg_fail(p, out->start, out->end, ANL_DIAG_UNSUPPORTED,
                   "zero-length array types are not supported by bindgen");
  }
  if (mag > (uint64_t)SIZE_MAX) {
    return bg_fail(p, expr_start, expr_end, ANL_DIAG_TYPE_INVALID,
                   "array length out of range in bindgen");
  }
  out->length = (size_t)mag;
  return true;
}

static bool bg_parse_type_spec_impl(bg_parser *p, bg_type *out,
                                    bool allow_anon_agg,
                                    bool allow_anon_enum) {
  bool scalar_saw = false;
  bool qual_const = false;
  bool qual_restrict = false;
  size_t restrict_start = 0;
  size_t restrict_end = 0;
  int sign = 0; /* 0 none, 1 signed, 2 unsigned */
  bool has_char = false;
  bool has_short = false;
  bool has_int = false;
  bool has_float = false;
  bool has_double = false;
  bool has_void = false;
  bool has_bool = false;
  int long_count = 0;
  const char *alias = NULL;
  bool has_special = false;
  bg_type special;
  memset(&special, 0, sizeof special);

  for (;;) {
    if (p->failed) {
      return false;
    }
    const bg_token *t = &p->tok;
    if (t->kind != BG_TOK_IDENT) {
      break;
    }
    if (bg_is_static_assert_tok(t)) {
      return bg_fail(p, t->start, t->end, ANL_DIAG_UNSUPPORTED,
                     "static assertions are only supported at file scope or "
                     "inside struct/union member lists in bindgen");
    }
    if (bg_tok_is(t, "const")) {
      qual_const = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "restrict")) {
      /* Valid only when the resolved base type is a pointer type (e.g. a
       * typedef of a pointer). Validate after typedef resolution below. */
      if (!qual_restrict) {
        restrict_start = t->start;
        restrict_end = t->end;
      }
      qual_restrict = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "volatile")) {
      return bg_fail(p, t->start, t->end, ANL_DIAG_UNSUPPORTED,
                     "qualifier '%.*s' is not supported by bindgen",
                     (int)t->len, t->text);
    }
    if (bg_tok_is(t, "_Atomic")) {
      return bg_fail(p, t->start, t->end, ANL_DIAG_UNSUPPORTED,
                     "_Atomic types are not supported by bindgen");
    }
    if (bg_tok_is(t, "struct") || bg_tok_is(t, "union") ||
        bg_tok_is(t, "enum")) {
      if (scalar_saw || has_special) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      bg_named_kind kind = bg_tok_is(t, "struct")
                               ? BG_NAMED_STRUCT
                               : (bg_tok_is(t, "union") ? BG_NAMED_UNION
                                                        : BG_NAMED_ENUM);
      const size_t kw_start = t->start;
      const size_t kw_end = t->end;
      const bool allow_anon =
          kind == BG_NAMED_ENUM ? allow_anon_enum : allow_anon_agg;
      if (!bg_parse_tag_spec(p, kind, kw_start, kw_end, allow_anon,
                             &special)) {
        return false;
      }
      has_special = true;
      continue;
    }
    if (bg_tok_is(t, "typedef")) {
      return bg_fail(p, t->start, t->end, ANL_DIAG_UNSUPPORTED,
                     "typedef declarations are not allowed in type "
                     "specifiers");
    }
    if (bg_tok_is(t, "static") || bg_tok_is(t, "inline") ||
        bg_tok_is(t, "register") || bg_tok_is(t, "auto") ||
        bg_tok_is(t, "extern")) {
      return bg_fail(
          p, t->start, t->end, ANL_DIAG_UNSUPPORTED,
          "storage or function specifier '%.*s' is not supported by bindgen",
          (int)t->len, t->text);
    }
    if (!scalar_saw && !has_special) {
      const char *mapped = bg_alias_scalar(t);
      if (mapped != NULL) {
        if (alias != NULL) {
          return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                         "invalid C type specifier combination");
        }
        alias = mapped;
        scalar_saw = true;
        bg_advance(p);
        continue;
      }
    }
    if (bg_tok_is(t, "signed")) {
      if (has_special || sign != 0) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      sign = 1;
      scalar_saw = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "unsigned")) {
      if (has_special || sign != 0) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      sign = 2;
      scalar_saw = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "char")) {
      if (has_special || has_char) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      has_char = true;
      scalar_saw = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "short")) {
      if (has_special || has_short) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      has_short = true;
      scalar_saw = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "int")) {
      if (has_special || has_int) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      has_int = true;
      scalar_saw = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "long")) {
      if (has_special) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      long_count += 1;
      if (long_count > 2) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      scalar_saw = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "float")) {
      if (has_special || has_float) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      has_float = true;
      scalar_saw = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "double")) {
      if (has_special || has_double) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      has_double = true;
      scalar_saw = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "void")) {
      if (has_special || has_void) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      has_void = true;
      scalar_saw = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "_Bool") || bg_tok_is(t, "bool")) {
      if (has_special || has_bool) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      has_bool = true;
      scalar_saw = true;
      bg_advance(p);
      continue;
    }
    if (!scalar_saw && !has_special) {
      const bg_typedef *td = bg_find_typedef(p, t->text, t->len);
      if (td != NULL) {
        special = td->type;
        has_special = true;
        bg_advance(p);
        continue;
      }
    }
    break;
  }
  if (!scalar_saw && !has_special) {
    if (p->tok.kind == BG_TOK_IDENT) {
      return bg_fail(
          p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
          "unsupported or undeclared C type '%.*s'; bindgen does not expand "
          "macros or system includes",
          (int)p->tok.len, p->tok.text);
    }
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected a C type");
  }
  if (qual_restrict && !(has_special && special.kind == BG_TYPE_PTR)) {
    return bg_fail(p, restrict_start, restrict_end, ANL_DIAG_UNSUPPORTED,
                   "restrict qualifier is only allowed on pointer types in "
                   "bindgen");
  }
  if (has_special) {
    if (scalar_saw || alias != NULL ||
        sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_float || has_double || has_void || has_bool) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "invalid C type specifier combination");
    }
    bg_type resolved;
    if (!bg_type_add_const(p, special, qual_const, &resolved)) {
      return false;
    }
    *out = resolved;
    return true;
  }
  memset(out, 0, sizeof(*out));
  if (alias != NULL) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_float || has_double || has_void || has_bool) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "invalid C type specifier combination");
    }
    out->kind = BG_TYPE_SCALAR;
    out->name = alias;
    out->is_const = qual_const;
    return true;
  }
  if (has_void) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_float || has_double || has_bool) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "invalid C type specifier combination");
    }
    out->kind = BG_TYPE_VOID;
    out->is_const = qual_const;
    return true;
  }
  if (has_bool) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_float || has_double) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "invalid C type specifier combination");
    }
    out->kind = BG_TYPE_SCALAR;
    out->name = "c-bool";
    out->is_const = qual_const;
    return true;
  }
  if (has_double && long_count > 0) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                   "long double is not supported by bindgen");
  }
  if (has_float) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_double) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "invalid C type specifier combination");
    }
    out->kind = BG_TYPE_SCALAR;
    out->name = "c-float";
    out->is_const = qual_const;
    return true;
  }
  if (has_double) {
    if (sign != 0 || has_char || has_short || has_int) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "invalid C type specifier combination");
    }
    out->kind = BG_TYPE_SCALAR;
    out->name = "c-double";
    out->is_const = qual_const;
    return true;
  }
  if (has_char) {
    if (has_short || has_int || long_count > 0) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "invalid C type specifier combination");
    }
    out->kind = BG_TYPE_SCALAR;
    out->name = sign == 1 ? "c-schar" : (sign == 2 ? "c-uchar" : "c-char");
    out->is_const = qual_const;
    return true;
  }
  if (has_short) {
    if (long_count > 0) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "invalid C type specifier combination");
    }
    out->kind = BG_TYPE_SCALAR;
    out->name = sign == 2 ? "c-ushort" : "c-short";
    out->is_const = qual_const;
    return true;
  }
  if (long_count > 0) {
    out->kind = BG_TYPE_SCALAR;
    if (long_count == 2) {
      out->name = sign == 2 ? "c-ullong" : "c-llong";
    } else {
      out->name = sign == 2 ? "c-ulong" : "c-long";
    }
    out->is_const = qual_const;
    return true;
  }
  if (has_int || sign != 0) {
    out->kind = BG_TYPE_SCALAR;
    out->name = sign == 2 ? "c-uint" : "c-int";
    out->is_const = qual_const;
    return true;
  }
  return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                 "invalid C type specifier combination");
}

static bool bg_parse_type_spec(bg_parser *p, bg_type *out,
                               bool allow_anon_agg, bool allow_anon_enum) {
  return bg_parse_type_spec_impl(p, out, allow_anon_agg, allow_anon_enum);
}

/* Parse an enum underlying type specifier after ':' before the body brace. */
static bool bg_parse_enum_underlying(bg_parser *p, bg_type *underlying,
                                     size_t *start, size_t *end) {
  if (p->tok.kind == BG_TOK_EOF) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected enum underlying type");
  }
  *start = p->tok.start;
  if (!bg_parse_type_spec(p, underlying, false, false)) {
    return false;
  }
  *end = p->tok.start;
  return bg_validate_enum_underlying(p, underlying, *start, *end);
}

static bool bg_push_type(bg_parser *p, bg_type **items, size_t *count,
                         size_t *cap, bg_type value) {
  if (*count == *cap) {
    const size_t new_cap = *cap == 0u ? 4u : *cap * 2u;
    bg_type *grown = (bg_type *)bg_alloc(p, new_cap, sizeof(bg_type));
    if (grown == NULL) {
      return false;
    }
    if (*count > 0u) {
      memcpy(grown, *items, *count * sizeof(bg_type));
    }
    *items = grown;
    *cap = new_cap;
  }
  (*items)[*count] = value;
  *count += 1u;
  return true;
}

static bool bg_validate_callback_sig(bg_parser *p, const bg_cb_sig *sig,
                                     size_t start, size_t end) {
  if (sig->param_count > 6u) {
    return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                   "callbacks with more than 6 parameters are not supported "
                   "by bindgen");
  }
  bool any_float = false;
  for (size_t i = 0; i < sig->param_count; ++i) {
    const bg_type *type = &sig->params[i];
    if (type->kind == BG_TYPE_VOID) {
      return bg_fail(
          p, start, end, ANL_DIAG_TYPE_INVALID,
          "void is only allowed as a function return type or pointer target");
    }
    if (type->kind == BG_TYPE_FNPTR) {
      return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                     "nested function pointer types in callbacks are not "
                     "supported by bindgen");
    }
    if (type->kind == BG_TYPE_NAMED) {
      if (type->named != NULL &&
          type->named->kind == BG_NAMED_ENUM &&
          type->named->state == BG_NAMED_COMPLETE) {
        continue;
      }
      return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                     "callbacks with aggregate parameters by value are not "
                     "supported by bindgen");
    }
    if (type->kind == BG_TYPE_PTR) {
      continue;
    }
    if (type->kind == BG_TYPE_ARRAY) {
      return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                     "array types in callback parameters are not supported "
                     "by bindgen after decay");
    }
    if (type->kind == BG_TYPE_SCALAR) {
      if (type->name != NULL &&
          (strcmp(type->name, "c-float") == 0 ||
           strcmp(type->name, "c-double") == 0)) {
        any_float = true;
      }
      continue;
    }
    return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                   "unsupported callback parameter type in bindgen");
  }
  if (any_float && sig->param_count > 3u) {
    return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                   "callbacks with floating-point parameters and more than 3 "
                   "parameters are not supported by bindgen");
  }
  switch (sig->ret.kind) {
    case BG_TYPE_VOID:
    case BG_TYPE_SCALAR:
    case BG_TYPE_PTR:
      return true;
    case BG_TYPE_NAMED:
      if (sig->ret.named != NULL &&
          sig->ret.named->kind == BG_NAMED_ENUM &&
          sig->ret.named->state == BG_NAMED_COMPLETE) {
        return true;
      }
      return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                     "callbacks with aggregate return types by value are not "
                     "supported by bindgen");
    case BG_TYPE_ARRAY:
      return bg_fail(p, start, end, ANL_DIAG_TYPE_INVALID,
                     "function cannot return an array type in bindgen");
    case BG_TYPE_FNPTR:
      return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                     "nested function pointer types in callbacks are not "
                     "supported by bindgen");
  }
  return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                 "unsupported callback return type in bindgen");
}

static bool bg_parse_declarator(bg_parser *p, bg_type base, bg_decl_ctx ctx,
                                bg_declarator_result *out);

static bool bg_parse_callback_params(bg_parser *p, bg_type **out_params,
                                     size_t *out_count) {
  if (!bg_is_punct(&p->tok, '(')) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected '(' in callback parameter list");
  }
  bg_advance(p);
  if (bg_is_punct(&p->tok, ')')) {
    bg_advance(p);
    *out_params = NULL;
    *out_count = 0u;
    return true;
  }
  if (bg_tok_is(&p->tok, "void") && bg_is_punct(bg_peek(p), ')')) {
    bg_advance(p);
    bg_advance(p);
    *out_params = NULL;
    *out_count = 0u;
    return true;
  }
  bg_type *params = NULL;
  size_t count = 0u;
  size_t cap = 0u;
  for (;;) {
    if (p->failed) {
      return false;
    }
    if (p->tok.kind == BG_TOK_ELLIPSIS) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                     "variadic callbacks are not supported by bindgen");
    }
    bg_type base;
    if (!bg_parse_type_spec(p, &base, false, false)) {
      return false;
    }
    bg_declarator_result decl;
    if (!bg_parse_declarator(p, base, BG_DECL_CALLBACK_PARAM, &decl)) {
      return false;
    }
    if (bg_is_punct(&p->tok, '(')) {
      return bg_fail(
          p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
          "function-type parameters are not supported by bindgen; use a "
          "function pointer callback");
    }
    if (!bg_push_type(p, &params, &count, &cap, decl.type)) {
      return false;
    }
    if (bg_is_punct(&p->tok, ',')) {
      bg_advance(p);
      if (bg_is_punct(&p->tok, ')')) {
        return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                       "trailing comma in callback parameter list");
      }
      continue;
    }
    if (bg_is_punct(&p->tok, ')')) {
      bg_advance(p);
      break;
    }
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected ',' or ')' in callback parameter list");
  }
  *out_params = params;
  *out_count = count;
  return true;
}

static bool bg_push_array_dim(bg_parser *p, bg_array_dim **items,
                              size_t *count, size_t *cap,
                              bg_array_dim value) {
  if (*count == *cap) {
    const size_t new_cap = *cap == 0u ? 4u : *cap * 2u;
    bg_array_dim *grown =
        (bg_array_dim *)bg_alloc(p, new_cap, sizeof(bg_array_dim));
    if (grown == NULL) {
      return false;
    }
    if (*count > 0u) {
      memcpy(grown, *items, *count * sizeof(bg_array_dim));
    }
    *items = grown;
    *cap = new_cap;
  }
  (*items)[(*count)++] = value;
  return true;
}

static bool bg_parse_declarator(bg_parser *p, bg_type base, bg_decl_ctx ctx,
                                bg_declarator_result *out) {
  memset(out, 0, sizeof(*out));
  const size_t decl_start = p->tok.start;
  bg_star_list lead;
  if (!bg_parse_star_list(p, &lead)) {
    return false;
  }
  if (bg_is_punct(&p->tok, '(')) {
    const size_t group_start = p->tok.start;
    bg_advance(p); /* consume '(' */
    bg_star_list inner;
    if (!bg_parse_star_list(p, &inner)) {
      return false;
    }
    if (inner.count == 0u) {
      return bg_fail(p, group_start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                     "parenthesized declarators without '*' are not "
                     "supported by bindgen");
    }
    if (inner.count > 1u) {
      return bg_fail(p, inner.start, inner.end, ANL_DIAG_UNSUPPORTED,
                     "pointer-to-pointer function pointer types are not "
                     "supported by bindgen");
    }
    if (p->tok.kind == BG_TOK_IDENT) {
      out->name = p->tok;
      out->has_name = true;
      bg_advance(p);
    }
    if (bg_is_punct(&p->tok, '[')) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                     "array of function pointer types are not supported by "
                     "bindgen");
    }
    if (bg_is_punct(&p->tok, '(')) {
      return bg_fail(
          p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
          "function returning a function pointer or pointer-to-array declarator "
        "is not supported by bindgen");
    }
    if (!bg_is_punct(&p->tok, ')')) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                     "expected ')' in function pointer declarator");
    }
    bg_advance(p);
    if (bg_is_punct(&p->tok, '[')) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                     "pointer-to-array types are not supported by bindgen");
    }
    if (!bg_is_punct(&p->tok, '(')) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                     "expected '(' after function pointer declarator");
    }
    bg_cb_sig *sig = (bg_cb_sig *)bg_alloc(p, 1u, sizeof(bg_cb_sig));
    if (sig == NULL) {
      return false;
    }
    memset(sig, 0, sizeof(*sig));
    if (!bg_parse_callback_params(p, &sig->params, &sig->param_count)) {
      return false;
    }
    bg_type ret;
    if (!bg_apply_star_list(p, base, &lead, decl_start, p->tok.start, &ret)) {
      return false;
    }
    sig->ret = ret;
    if (!bg_validate_callback_sig(p, sig, decl_start, p->tok.start)) {
      return false;
    }
    if (bg_is_punct(&p->tok, '[')) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "function cannot return an array type in bindgen");
    }
    memset(&out->type, 0, sizeof(out->type));
    out->type.kind = BG_TYPE_FNPTR;
    out->type.sig = sig;
    return true;
  }
  bg_type cur;
  if (!bg_apply_star_list(p, base, &lead, decl_start, p->tok.start, &cur)) {
    return false;
  }
  if (p->tok.kind == BG_TOK_IDENT) {
    out->name = p->tok;
    out->has_name = true;
    bg_advance(p);
  }
  bg_array_dim *dims = NULL;
  size_t dim_count = 0u;
  size_t dim_cap = 0u;
  while (bg_is_punct(&p->tok, '[')) {
    bg_array_dim dim;
    if (!bg_parse_array_dim(p, ctx, dim_count, &dim)) {
      return false;
    }
    if (!bg_push_array_dim(p, &dims, &dim_count, &dim_cap, dim)) {
      return false;
    }
  }
  for (size_t i = dim_count; i > 0u; --i) {
    const bg_array_dim *dim = &dims[i - 1u];
    bg_type next;
    if (!bg_type_wrap_array(p, cur, dim->length, dim->unspecified,
                            dim->start, dim->end, &next)) {
      return false;
    }
    cur = next;
  }
  if ((ctx == BG_DECL_PARAM || ctx == BG_DECL_CALLBACK_PARAM) &&
      cur.kind == BG_TYPE_ARRAY) {
    if (cur.inner == NULL) {
      return bg_fail(p, decl_start, p->tok.start, ANL_DIAG_E_FFI_ABI,
                     "unknown array element type");
    }
    if (cur.inner->kind == BG_TYPE_ARRAY) {
      return bg_fail(p, decl_start, p->tok.start, ANL_DIAG_UNSUPPORTED,
                     "multidimensional array parameters are not supported by "
                     "bindgen");
    }
    bg_type elem = *cur.inner;
    bg_type *inner = NULL;
    if (!bg_copy_type(p, &elem, &inner)) {
      return false;
    }
    bg_type ptr;
    memset(&ptr, 0, sizeof ptr);
    ptr.kind = BG_TYPE_PTR;
    ptr.inner = inner;
    cur = ptr;
  }
  out->type = cur;
  return true;
}

static bool bg_validate_value_type(bg_parser *p, const bg_type *type,
                                   size_t start, size_t end) {
  if (type->kind == BG_TYPE_VOID) {
    return bg_fail(
        p, start, end, ANL_DIAG_TYPE_INVALID,
        "void is only allowed as a function return type or pointer target");
  }
  if (type->kind == BG_TYPE_ARRAY) {
    if (type->inner == NULL) {
      return bg_fail(p, start, end, ANL_DIAG_E_FFI_ABI,
                     "unknown array element type");
    }
    if (type->array_unspecified) {
      return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                     "unspecified-length array types are not supported by "
                     "bindgen");
    }
    if (type->array_len == 0u) {
      return bg_fail(p, start, end, ANL_DIAG_UNSUPPORTED,
                     "zero-length array types are not supported by bindgen");
    }
    return bg_validate_value_type(p, type->inner, start, end);
  }
  if (type->kind == BG_TYPE_NAMED) {
    bg_named *entry = type->named;
    if (entry == NULL) {
      return bg_fail(p, start, end, ANL_DIAG_E_FFI_ABI,
                     "unknown named type");
    }
    if (entry->state != BG_NAMED_COMPLETE) {
      const char *nm = entry->emit_name != NULL
                           ? entry->emit_name
                           : (entry->tag != NULL ? entry->tag : "<anonymous>");
      if (entry->state == BG_NAMED_IN_PROGRESS) {
        return bg_fail(
            p, start, end, ANL_DIAG_UNSUPPORTED,
            "recursive by-value %s '%s' is not supported by bindgen",
            bg_kind_name(entry->kind), nm);
      }
      return bg_fail(
          p, start, end, ANL_DIAG_UNSUPPORTED,
          "incomplete %s '%s' cannot be used by value in bindgen",
          bg_kind_name(entry->kind), nm);
    }
  }
  return true;
}

static bool bg_align_up(size_t value, size_t alignment, size_t *out) {
  if (alignment == 0u || (alignment & (alignment - 1u)) != 0u ||
      value > SIZE_MAX - (alignment - 1u)) {
    return false;
  }
  *out = (value + alignment - 1u) & ~(alignment - 1u);
  return true;
}

static bool bg_type_layout(bg_parser *p, const bg_type *type, size_t *size,
                           size_t *align) {
  switch (type->kind) {
    case BG_TYPE_SCALAR: {
      const bg_scalar_info *info = bg_scalar_lookup(type->name);
      if (info == NULL) {
        return false;
      }
      *size = info->size;
      *align = info->align;
      return true;
    }
    case BG_TYPE_NAMED: {
      bg_named *entry = type->named;
      if (entry == NULL || entry->state != BG_NAMED_COMPLETE ||
          !entry->layout_ok) {
        return false;
      }
      *size = entry->size;
      *align = entry->align;
      return true;
    }
    case BG_TYPE_PTR:
    case BG_TYPE_FNPTR:
      *size = 8u;
      *align = 8u;
      return true;
    case BG_TYPE_ARRAY: {
      if (type->inner == NULL || type->array_unspecified ||
          type->array_len == 0u) {
        return false;
      }
      size_t elem_size = 0;
      size_t elem_align = 0;
      if (!bg_type_layout(p, type->inner, &elem_size, &elem_align) ||
          elem_size == 0u || elem_align == 0u ||
          elem_size > SIZE_MAX / type->array_len) {
        return false;
      }
      *size = elem_size * type->array_len;
      *align = elem_align;
      return true;
    }
    case BG_TYPE_VOID:
      break;
  }
  (void)p;
  return false;
}

typedef struct bg_member_decl {
  bool anonymous;
  bg_field field;
  bg_named *anon;
  size_t offset;
} bg_member_decl;

static bool bg_push_member(bg_parser *p, bg_member_decl **items,
                           size_t *count, size_t *cap, bg_member_decl item) {
  if (*count == *cap) {
    const size_t new_cap = *cap == 0u ? 4u : *cap * 2u;
    bg_member_decl *grown =
        (bg_member_decl *)bg_alloc(p, new_cap, sizeof(bg_member_decl));
    if (grown == NULL) {
      return false;
    }
    if (*count > 0u) {
      memcpy(grown, *items, *count * sizeof(bg_member_decl));
    }
    *items = grown;
    *cap = new_cap;
  }
  (*items)[(*count)++] = item;
  return true;
}

static bool bg_type_is_anonymous_aggregate(const bg_type *type) {
  return type->kind == BG_TYPE_NAMED && type->named != NULL &&
         type->named->emit_name == NULL && type->named->tag == NULL &&
         (type->named->kind == BG_NAMED_STRUCT ||
          type->named->kind == BG_NAMED_UNION);
}

static bool bg_push_field(bg_parser *p, bg_named *entry, bg_field field) {
  if (entry->field_count == entry->field_cap) {
    const size_t new_cap = entry->field_cap == 0u ? 4u : entry->field_cap * 2u;
    bg_field *grown = (bg_field *)bg_alloc(p, new_cap, sizeof(bg_field));
    if (grown == NULL) {
      return false;
    }
    if (entry->field_count > 0u) {
      memcpy(grown, entry->fields, entry->field_count * sizeof(bg_field));
    }
    entry->fields = grown;
    entry->field_cap = new_cap;
  }
  entry->fields[entry->field_count++] = field;
  return true;
}

static bool bg_parse_aggregate_body(bg_parser *p, bg_named *entry) {
  const size_t open_start = p->tok.start;
  bg_advance(p); /* consume '{' */
  bg_member_decl *members = NULL;
  size_t member_count = 0;
  size_t member_cap = 0;
  while (!p->failed && !bg_is_punct(&p->tok, '}')) {
    if (p->tok.kind == BG_TOK_EOF) {
      return bg_fail(p, open_start, p->tok.end, ANL_DIAG_FORMAT,
                     "unterminated %s definition", bg_kind_name(entry->kind));
    }
    if (bg_is_punct(&p->tok, ';')) {
      bg_advance(p);
      continue;
    }
    if (bg_is_static_assert_tok(&p->tok)) {
      if (!bg_parse_static_assert(p)) {
        return false;
      }
      continue;
    }
    const size_t member_start = p->tok.start;
    bg_type base;
    if (!bg_parse_type_spec(p, &base, true, false)) {
      return false;
    }
    const bool base_is_anon = bg_type_is_anonymous_aggregate(&base);
    if (bg_is_punct(&p->tok, ':')) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                     "bit-fields are not supported by bindgen");
    }
    if (bg_is_punct(&p->tok, ';')) {
      if (base_is_anon) {
        if (base.named->state != BG_NAMED_COMPLETE ||
            !base.named->layout_ok || base.named->size == 0u ||
            base.named->align == 0u) {
          return bg_fail(p, member_start, p->tok.end, ANL_DIAG_E_FFI_ABI,
                         "aggregate layout overflow or incomplete field "
                         "type");
        }
        bg_member_decl member;
        memset(&member, 0, sizeof member);
        member.anonymous = true;
        member.anon = base.named;
        if (!bg_push_member(p, &members, &member_count, &member_cap,
                            member)) {
          return false;
        }
        bg_advance(p); /* consume ';' */
        continue;
      }
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                     "expected field name");
    }
    if (base_is_anon) {
      return bg_fail(p, member_start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                     "anonymous %s types are not supported by bindgen",
                     bg_kind_name(base.named->kind));
    }
    for (;;) {
      if (p->failed) {
        return false;
      }
      bg_declarator_result decl;
      if (!bg_parse_declarator(p, base, BG_DECL_FIELD, &decl)) {
        return false;
      }
      if (!decl.has_name) {
        return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                       "expected field name");
      }
      const bg_token name_tok = decl.name;
      if (!bg_check_lower_type_name(p, &name_tok, "field name")) {
        return false;
      }
      char *field_name = bg_strndup(p, name_tok.text, name_tok.len);
      if (field_name == NULL) {
        return false;
      }
      if (bg_is_punct(&p->tok, ':')) {
        return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                       "bit-fields are not supported by bindgen");
      }
      if (bg_is_punct(&p->tok, '(')) {
        return bg_fail(
            p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
            "function-type fields are not supported by bindgen; use a "
            "function pointer callback");
      }
      if (!bg_validate_value_type(p, &decl.type, name_tok.start,
                                  name_tok.end)) {
        return false;
      }
      bg_member_decl member;
      memset(&member, 0, sizeof member);
      member.field.name = field_name;
      member.field.name_len = name_tok.len;
      member.field.name_start = name_tok.start;
      member.field.name_end = name_tok.end;
      member.field.type = decl.type;
      if (!bg_push_member(p, &members, &member_count, &member_cap, member)) {
        return false;
      }
      if (bg_is_punct(&p->tok, ',')) {
        bg_advance(p);
        if (bg_is_punct(&p->tok, ';') || bg_is_punct(&p->tok, '}')) {
          return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                         "expected field declarator after ','");
        }
        continue;
      }
      if (bg_is_punct(&p->tok, ';')) {
        bg_advance(p);
        break;
      }
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                     "expected ',' or ';' after field declaration");
    }
  }
  if (p->failed || !bg_is_punct(&p->tok, '}')) {
    return bg_fail(p, open_start, p->tok.end, ANL_DIAG_FORMAT,
                   "unterminated %s definition", bg_kind_name(entry->kind));
  }
  bg_advance(p); /* consume '}' */
  if (member_count == 0u) {
    return bg_fail(p, open_start, p->tok.start, ANL_DIAG_UNSUPPORTED,
                   "empty %s types are not supported by bindgen",
                   bg_kind_name(entry->kind));
  }

  const bool is_union = entry->kind == BG_NAMED_UNION;
  size_t current = 0;
  size_t max_size = 0;
  size_t max_align = 1;
  for (size_t i = 0; i < member_count; ++i) {
    bg_member_decl *member = &members[i];
    size_t size = 0;
    size_t align = 0;
    if (member->anonymous) {
      if (member->anon == NULL || !member->anon->layout_ok ||
          member->anon->size == 0u || member->anon->align == 0u) {
        return bg_fail(p, open_start, p->tok.start, ANL_DIAG_E_FFI_ABI,
                       "aggregate layout overflow or incomplete field type");
      }
      size = member->anon->size;
      align = member->anon->align;
    } else if (!bg_type_layout(p, &member->field.type, &size, &align) ||
               size == 0u || align == 0u) {
      return bg_fail(p, open_start, p->tok.start, ANL_DIAG_E_FFI_ABI,
                     "aggregate layout overflow or incomplete field type");
    }
    if (align > max_align) {
      max_align = align;
    }
    if (is_union) {
      member->offset = 0u;
      if (size > max_size) {
        max_size = size;
      }
    } else {
      size_t aligned = 0;
      if (!bg_align_up(current, align, &aligned) ||
          size > SIZE_MAX - aligned) {
        return bg_fail(p, open_start, p->tok.start, ANL_DIAG_E_FFI_ABI,
                       "aggregate layout overflow");
      }
      member->offset = aligned;
      current = aligned + size;
    }
  }
  const size_t raw_size = is_union ? max_size : current;
  size_t total = 0;
  if (!bg_align_up(raw_size, max_align, &total) || total == 0u) {
    return bg_fail(p, open_start, p->tok.start, ANL_DIAG_E_FFI_ABI,
                   "aggregate layout overflow");
  }
  entry->size = total;
  entry->align = max_align;
  entry->layout_ok = true;

  for (size_t i = 0; i < member_count; ++i) {
    const bg_member_decl *member = &members[i];
    if (member->anonymous) {
      const bg_named *anon = member->anon;
      for (size_t j = 0; j < anon->field_count; ++j) {
        bg_field promoted = anon->fields[j];
        if (promoted.offset > SIZE_MAX - member->offset) {
          return bg_fail(p, open_start, p->tok.start, ANL_DIAG_E_FFI_ABI,
                         "aggregate layout overflow");
        }
        promoted.offset += member->offset;
        for (size_t k = 0; k < entry->field_count; ++k) {
          if (entry->fields[k].name_len == promoted.name_len &&
              memcmp(entry->fields[k].name, promoted.name,
                     promoted.name_len) == 0) {
            return bg_fail(p, promoted.name_start, promoted.name_end,
                           ANL_DIAG_E_FFI_ABI, "duplicate field '%.*s'",
                           (int)promoted.name_len, promoted.name);
          }
        }
        if (!bg_push_field(p, entry, promoted)) {
          return false;
        }
      }
    } else {
      bg_field field = member->field;
      field.offset = member->offset;
      for (size_t k = 0; k < entry->field_count; ++k) {
        if (entry->fields[k].name_len == field.name_len &&
            memcmp(entry->fields[k].name, field.name, field.name_len) == 0) {
          return bg_fail(p, field.name_start, field.name_end,
                         ANL_DIAG_E_FFI_ABI, "duplicate field '%.*s'",
                         (int)field.name_len, field.name);
        }
      }
      if (!bg_push_field(p, entry, field)) {
        return false;
      }
    }
  }
  entry->state = BG_NAMED_COMPLETE;
  return true;
}

static bool bg_enum_constant_exists(bg_parser *p, const char *name,
                                    size_t len) {
  for (size_t i = 0; i < p->named_count; ++i) {
    bg_named *entry = p->named[i];
    if (entry->kind != BG_NAMED_ENUM) {
      continue;
    }
    for (size_t j = 0; j < entry->value_count; ++j) {
      if (entry->values[j].name_len == len &&
          memcmp(entry->values[j].name, name, len) == 0) {
        return true;
      }
    }
  }
  return false;
}

static bool bg_push_enum_value(bg_parser *p, bg_named *entry,
                               bg_enum_value value) {
  if (entry->value_count == entry->value_cap) {
    const size_t new_cap = entry->value_cap == 0u ? 4u : entry->value_cap * 2u;
    bg_enum_value *grown =
        (bg_enum_value *)bg_alloc(p, new_cap, sizeof(bg_enum_value));
    if (grown == NULL) {
      return false;
    }
    if (entry->value_count > 0u) {
      memcpy(grown, entry->values, entry->value_count * sizeof(bg_enum_value));
    }
    entry->values = grown;
    entry->value_cap = new_cap;
  }
  entry->values[entry->value_count++] = value;
  return true;
}

/* ---- Bounded integer constant expressions ---------------------------- */

#define BG_CEXPR_MAX_DEPTH 64u
#define BG_CEXPR_MACRO_MAX_DEPTH 32u

typedef enum bg_cexpr_tok_kind {
  CE_TOK_EOF = 0,
  CE_TOK_NUMBER,
  CE_TOK_CHAR,
  CE_TOK_STRING,
  CE_TOK_IDENT,
  CE_TOK_PUNCT
} bg_cexpr_tok_kind;

typedef struct bg_cexpr_tok {
  bg_cexpr_tok_kind kind;
  const char *text;
  size_t len;
  size_t start;
  size_t end;
  uint64_t char_code;
} bg_cexpr_tok;

typedef struct bg_cexpr_ctx {
  bg_parser *p;
  const char *context; /* "enum value", "array length" or "conditional directive" */
  const char *src;
  size_t len;
  size_t pos;
  size_t expr_start;
  unsigned depth;
  unsigned macro_depth;
  size_t use_pos;
  bool anchored;
  size_t anchor_start;
  size_t anchor_end;
  bool pp_if;
  bool preproc;
  bool pre_top_level;
  const char *pre_path;
  size_t pre_line;
  size_t pre_col;
  size_t pre_span_start;
  size_t pre_span_end;
  bg_cexpr_tok tok;
} bg_cexpr_ctx;

typedef enum bg_cexpr_binop {
  CE_OP_MUL,
  CE_OP_DIV,
  CE_OP_MOD,
  CE_OP_ADD,
  CE_OP_SUB,
  CE_OP_SHL,
  CE_OP_SHR,
  CE_OP_LT,
  CE_OP_LE,
  CE_OP_GT,
  CE_OP_GE,
  CE_OP_EQ,
  CE_OP_NE,
  CE_OP_BAND,
  CE_OP_BXOR,
  CE_OP_BOR,
  CE_OP_LAND,
  CE_OP_LOR
} bg_cexpr_binop;

static bool bg_cexpr_fail(bg_cexpr_ctx *ctx, size_t start, size_t end,
                          anl_diag_code code, const char *fmt, ...) {
  va_list args;
  va_start(args, fmt);
  bool ok;
  if (ctx->preproc) {
    char body[512];
    int written = vsnprintf(body, sizeof body, fmt, args);
    if (written < 0) {
      written = 0;
    }
    if ((size_t)written >= sizeof body) {
      written = (int)sizeof body - 1;
    }
    ok = bg_pre_fail(ctx->p, ctx->pre_top_level, ctx->pre_path, ctx->pre_line,
                     ctx->pre_col, ctx->pre_span_start, ctx->pre_span_end,
                     code, "%s", body);
  } else {
    const size_t span_start = ctx->anchored ? ctx->anchor_start : start;
    const size_t span_end = ctx->anchored ? ctx->anchor_end : end;
    ok = bg_failv(ctx->p, span_start, span_end, code, fmt, args);
  }
  va_end(args);
  return ok;
}

static bool bg_cexpr_is_blank(char c) {
  return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\f' ||
         c == '\v';
}

static size_t bg_cexpr_scan_start(bg_parser *p, size_t from) {
  const char *s = p->src;
  const size_t n = p->len;
  size_t i = from;
  for (;;) {
    while (i < n && bg_cexpr_is_blank(s[i])) {
      i += 1u;
    }
    if (i + 1u < n && s[i] == '/' && s[i + 1u] == '/') {
      while (i < n && s[i] != '\n') {
        i += 1u;
      }
      continue;
    }
    if (i + 1u < n && s[i] == '/' && s[i + 1u] == '*') {
      i += 2u;
      bool closed = false;
      while (i + 1u < n) {
        if (s[i] == '*' && s[i + 1u] == '/') {
          i += 2u;
          closed = true;
          break;
        }
        i += 1u;
      }
      if (!closed) {
        return n;
      }
      continue;
    }
    return i;
  }
}

static bool bg_cexpr_tok_is_name(const bg_cexpr_tok *t, const char *name) {
  if (t->kind != CE_TOK_IDENT) {
    return false;
  }
  const size_t n = strlen(name);
  return t->len == n && memcmp(t->text, name, n) == 0;
}

/* Lexes one token of the constant-expression sub-language directly from the
 * header source. Keeps the main bindgen lexer untouched so all previously
 * accepted headers lex exactly as before. */
static bool bg_cexpr_lex(bg_cexpr_ctx *ctx) {
  const char *s = ctx->src;
  const size_t n = ctx->len;
  size_t i = ctx->pos;
  for (;;) {
    while (i < n && bg_cexpr_is_blank(s[i])) {
      i += 1u;
    }
    if (i + 1u < n && s[i] == '/' && s[i + 1u] == '/') {
      while (i < n && s[i] != '\n') {
        i += 1u;
      }
      continue;
    }
    if (i + 1u < n && s[i] == '/' && s[i + 1u] == '*') {
      i += 2u;
      bool closed = false;
      while (i + 1u < n) {
        if (s[i] == '*' && s[i + 1u] == '/') {
          i += 2u;
          closed = true;
          break;
        }
        i += 1u;
      }
      if (!closed) {
        i = n;
        break;
      }
      continue;
    }
    break;
  }
  if (i >= n) {
    ctx->pos = n;
    bg_cexpr_tok eof;
    memset(&eof, 0, sizeof eof);
    eof.kind = CE_TOK_EOF;
    eof.start = n;
    eof.end = n;
    ctx->tok = eof;
    return true;
  }
  const unsigned char c = (unsigned char)s[i];
  bg_cexpr_tok tok;
  memset(&tok, 0, sizeof tok);
  tok.text = s + i;
  tok.start = i;
  if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c == '_') {
    i += 1u;
    while (i < n) {
      const unsigned char d = (unsigned char)s[i];
      if ((d >= 'A' && d <= 'Z') || (d >= 'a' && d <= 'z') ||
          (d >= '0' && d <= '9') || d == '_') {
        i += 1u;
      } else {
        break;
      }
    }
    tok.kind = CE_TOK_IDENT;
  } else if (c >= '0' && c <= '9') {
    while (i < n) {
      const unsigned char d = (unsigned char)s[i];
      if ((d >= '0' && d <= '9') || (d >= 'a' && d <= 'z') ||
          (d >= 'A' && d <= 'Z') || d == '.' || d == '_') {
        i += 1u;
      } else {
        break;
      }
    }
    tok.kind = CE_TOK_NUMBER;
  } else if (c == '\'') {
    i += 1u;
    if (i >= n || s[i] == '\n') {
      return bg_cexpr_fail(ctx, tok.start, i < n ? i + 1u : n, ANL_DIAG_FORMAT,
                           "unterminated character literal in constant "
                           "expression");
    }
    uint64_t code = 0;
    if (s[i] == '\\') {
      i += 1u;
      if (i >= n) {
        return bg_cexpr_fail(ctx, tok.start, n, ANL_DIAG_FORMAT,
                             "unterminated character literal in constant "
                             "expression");
      }
      const char esc = s[i];
      i += 1u;
      bool escape_ok = true;
      switch (esc) {
        case 'n':
          code = 10;
          break;
        case 't':
          code = 9;
          break;
        case 'r':
          code = 13;
          break;
        case 'a':
          code = 7;
          break;
        case 'b':
          code = 8;
          break;
        case 'f':
          code = 12;
          break;
        case 'v':
          code = 11;
          break;
        case '\\':
          code = 0x5cu;
          break;
        case '\'':
          code = 0x27u;
          break;
        case '"':
          code = 0x22u;
          break;
        case '?':
          code = 0x3fu;
          break;
        case 'x': {
          size_t xd = 0;
          while (i < n) {
            const unsigned char h = (unsigned char)s[i];
            unsigned d;
            if (h >= '0' && h <= '9') {
              d = (unsigned)(h - '0');
            } else if (h >= 'a' && h <= 'f') {
              d = (unsigned)(h - 'a') + 10u;
            } else if (h >= 'A' && h <= 'F') {
              d = (unsigned)(h - 'A') + 10u;
            } else {
              break;
            }
            code = code * 16u + (uint64_t)d;
            xd += 1u;
            i += 1u;
          }
          if (xd == 0u) {
            escape_ok = false;
          }
          break;
        }
        default:
          if (esc >= '0' && esc <= '7') {
            code = (uint64_t)(unsigned char)(esc - '0');
            unsigned od = 1u;
            while (i < n && od < 3u && s[i] >= '0' && s[i] <= '7') {
              code = code * 8u + (uint64_t)(unsigned char)(s[i] - '0');
              i += 1u;
              od += 1u;
            }
          } else {
            escape_ok = false;
          }
          break;
      }
      if (!escape_ok) {
        return bg_cexpr_fail(ctx, tok.start, i, ANL_DIAG_FORMAT,
                             "invalid escape in character literal in constant "
                             "expression");
      }
      if (code > 255u) {
        return bg_cexpr_fail(ctx, tok.start, i, ANL_DIAG_TYPE_INVALID,
                             "character literal escape is out of range in "
                             "constant expression");
      }
    } else {
      code = (uint64_t)(unsigned char)s[i];
      i += 1u;
    }
    if (i >= n || s[i] == '\n') {
      return bg_cexpr_fail(ctx, tok.start, i < n ? i + 1u : n, ANL_DIAG_FORMAT,
                           "unterminated character literal in constant "
                           "expression");
    }
    if (s[i] != '\'') {
      /* Multiple characters before a terminator quote or end of line. */
      bool terminated = false;
      while (i < n && s[i] != '\n') {
        if (s[i] == '\'') {
          terminated = true;
          break;
        }
        i += 1u;
      }
      if (!terminated) {
        return bg_cexpr_fail(ctx, tok.start, i < n ? i + 1u : n,
                             ANL_DIAG_FORMAT,
                             "unterminated character literal in constant "
                             "expression");
      }
      return bg_cexpr_fail(ctx, tok.start, i + 1u, ANL_DIAG_UNSUPPORTED,
                           "multi-character character literals are not "
                           "supported in bindgen constant expressions");
    }
    i += 1u;
    tok.kind = CE_TOK_CHAR;
    tok.char_code = code;
  } else if (c == '"') {
    i += 1u;
    while (i < n && s[i] != '"' && s[i] != '\n') {
      if (s[i] == '\\' && i + 1u < n) {
        i += 1u;
      }
      i += 1u;
    }
    if (i >= n || s[i] != '"') {
      return bg_cexpr_fail(ctx, tok.start, i < n ? i + 1u : n, ANL_DIAG_FORMAT,
                           "unterminated string literal in constant "
                           "expression");
    }
    i += 1u;
    tok.kind = CE_TOK_STRING;
  } else {
    static const char *const two_char_ops[] = {
        "<<", ">>", "<=", ">=", "==", "!=", "&&", "||",
    };
    bool matched = false;
    if (i + 1u < n) {
      for (size_t k = 0; k < sizeof two_char_ops / sizeof two_char_ops[0];
           ++k) {
        if (s[i] == two_char_ops[k][0] && s[i + 1u] == two_char_ops[k][1]) {
          i += 2u;
          matched = true;
          break;
        }
      }
    }
    if (!matched) {
      switch (c) {
        case '+':
        case '-':
        case '*':
        case '/':
        case '%':
        case '&':
        case '|':
        case '^':
        case '~':
        case '!':
        case '?':
        case ':':
        case '<':
        case '>':
        case '=':
        case ',':
        case '(':
        case ')':
        case '[':
        case ']':
        case '{':
        case '}':
        case ';':
          i += 1u;
          matched = true;
          break;
        default:
          break;
      }
    }
    if (!matched) {
      return bg_cexpr_fail(ctx, tok.start, tok.start + 1u, ANL_DIAG_FORMAT,
                           "unexpected character in constant expression");
    }
    tok.kind = CE_TOK_PUNCT;
  }
  tok.len = i - tok.start;
  tok.end = i;
  ctx->pos = i;
  ctx->tok = tok;
  return true;
}

static bool bg_cexpr_nonzero(bg_cval v) {
  return v.unsig ? v.bits != 0u : (int64_t)v.bits != 0;
}

static bool bg_cexpr_cmp(bg_cexpr_binop op, bg_cval a, bg_cval b) {
  int c;
  if (a.unsig || b.unsig) {
    c = a.bits < b.bits ? -1 : (a.bits > b.bits ? 1 : 0);
  } else {
    const int64_t sa = (int64_t)a.bits;
    const int64_t sb = (int64_t)b.bits;
    c = sa < sb ? -1 : (sa > sb ? 1 : 0);
  }
  switch (op) {
    case CE_OP_LT:
      return c < 0;
    case CE_OP_LE:
      return c <= 0;
    case CE_OP_GT:
      return c > 0;
    case CE_OP_GE:
      return c >= 0;
    case CE_OP_EQ:
      return c == 0;
    case CE_OP_NE:
      return c != 0;
    default:
      return false;
  }
}

/* Evaluation model: every value is a 64-bit two's-complement bit pattern;
 * signed arithmetic wraps modulo 2^64 (defined wrap, consistent with the
 * existing single-literal magnitude handling) and the usual-arithmetic-
 * conversion rule is simplified to "unsigned wins". Runtime UB (division or
 * modulo by zero, INT64_MIN / -1, shift counts outside [0, 63], left shift of
 * a negative value) is a stable E_TYPE_INVALID rejection. */
static bool bg_cexpr_eval_binop(bg_cexpr_ctx *ctx, bg_cexpr_binop op,
                                bg_cval a, bg_cval b, bg_cval *out) {
  const size_t start = ctx->expr_start;
  const size_t end = ctx->tok.start;
  const bool unsig = a.unsig || b.unsig;
  bg_cval r;
  memset(&r, 0, sizeof r);
  r.unsig = unsig;
  switch (op) {
    case CE_OP_ADD:
      r.bits = a.bits + b.bits;
      break;
    case CE_OP_SUB:
      r.bits = a.bits - b.bits;
      break;
    case CE_OP_MUL:
      r.bits = a.bits * b.bits;
      break;
    case CE_OP_DIV:
    case CE_OP_MOD:
      if (unsig) {
        if (b.bits == 0u) {
          return bg_cexpr_fail(ctx, start, end, ANL_DIAG_TYPE_INVALID,
                               op == CE_OP_DIV
                                   ? "division by zero in constant expression"
                                   : "modulo by zero in constant expression");
        }
        r.bits = op == CE_OP_DIV ? a.bits / b.bits : a.bits % b.bits;
      } else {
        const int64_t sa = (int64_t)a.bits;
        const int64_t sb = (int64_t)b.bits;
        if (sb == 0) {
          return bg_cexpr_fail(ctx, start, end, ANL_DIAG_TYPE_INVALID,
                               op == CE_OP_DIV
                                   ? "division by zero in constant expression"
                                   : "modulo by zero in constant expression");
        }
        if (sa == INT64_MIN && sb == -1) {
          return bg_cexpr_fail(ctx, start, end, ANL_DIAG_TYPE_INVALID,
                               "integer division overflow in constant "
                               "expression");
        }
        r.bits = (uint64_t)(op == CE_OP_DIV ? sa / sb : sa % sb);
      }
      break;
    case CE_OP_SHL:
    case CE_OP_SHR: {
      const bool bad_count = b.unsig ? b.bits >= 64u
                                     : ((int64_t)b.bits < 0 ||
                                        (int64_t)b.bits >= 64);
      if (bad_count) {
        return bg_cexpr_fail(ctx, start, end, ANL_DIAG_TYPE_INVALID,
                             "shift count is out of range in constant "
                             "expression");
      }
      const unsigned count =
          (unsigned)(b.unsig ? b.bits : (uint64_t)(int64_t)b.bits);
      if (op == CE_OP_SHL && !a.unsig && (int64_t)a.bits < 0) {
        return bg_cexpr_fail(ctx, start, end, ANL_DIAG_TYPE_INVALID,
                             "left shift of a negative value in constant "
                             "expression");
      }
      if (op == CE_OP_SHL) {
        r.bits = a.bits << count;
      } else {
        r.bits = a.unsig ? a.bits >> count
                         : (uint64_t)((int64_t)a.bits >> count);
      }
      r.unsig = a.unsig;
      break;
    }
    case CE_OP_LT:
    case CE_OP_LE:
    case CE_OP_GT:
    case CE_OP_GE:
    case CE_OP_EQ:
    case CE_OP_NE:
      r.bits = bg_cexpr_cmp(op, a, b) ? 1u : 0u;
      r.unsig = false;
      break;
    case CE_OP_BAND:
      r.bits = a.bits & b.bits;
      break;
    case CE_OP_BXOR:
      r.bits = a.bits ^ b.bits;
      break;
    case CE_OP_BOR:
      r.bits = a.bits | b.bits;
      break;
    case CE_OP_LAND:
      r.bits = bg_cexpr_nonzero(a) && bg_cexpr_nonzero(b) ? 1u : 0u;
      r.unsig = false;
      break;
    case CE_OP_LOR:
      r.bits = bg_cexpr_nonzero(a) || bg_cexpr_nonzero(b) ? 1u : 0u;
      r.unsig = false;
      break;
  }
  *out = r;
  return true;
}

static bool bg_cexpr_decode_number(bg_cexpr_ctx *ctx, bg_cval *out) {
  const bg_cexpr_tok *tok = &ctx->tok;
  const char *s = tok->text;
  const size_t n = tok->len;
  bool looks_float = false;
  bool saw_dot = false;
  unsigned base = 10;
  size_t i = 0;
  if (s[0] == '0' && n > 1u && (s[1] == 'x' || s[1] == 'X')) {
    base = 16;
    i = 2;
  } else if (s[0] == '0' && n > 1u && s[1] >= '0' && s[1] <= '9') {
    base = 8;
    i = 1;
  }
  uint64_t mag = 0;
  size_t digits = 0;
  for (; i < n; ++i) {
    const unsigned char c = (unsigned char)s[i];
    unsigned d;
    if (c >= '0' && c <= '9') {
      d = (unsigned)(c - '0');
    } else if (base == 16u && c >= 'a' && c <= 'f') {
      d = (unsigned)(c - 'a') + 10u;
    } else if (base == 16u && c >= 'A' && c <= 'F') {
      d = (unsigned)(c - 'A') + 10u;
    } else {
      break;
    }
    if (d >= base) {
      break;
    }
    if (mag > (UINT64_MAX - (uint64_t)d) / (uint64_t)base) {
      return bg_cexpr_fail(ctx, tok->start, tok->end, ANL_DIAG_TYPE_INVALID,
                           "integer literal is out of range in constant "
                           "expression");
    }
    mag = mag * (uint64_t)base + (uint64_t)d;
    digits += 1u;
  }
  bool has_u = false;
  for (; i < n; ++i) {
    const char c = s[i];
    if (c == 'u' || c == 'U') {
      has_u = true;
    } else if (c == 'l' || c == 'L') {
      /* l/L/ll/LL ranks do not change the evaluation width; accepted and
       * ignored. */
    } else if (c == '.') {
      saw_dot = true;
    } else if (c == 'e' || c == 'E' || c == 'p' || c == 'P' || c == '+' ||
               c == '-') {
      looks_float = true;
    } else if ((c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') ||
               (c >= 'A' && c <= 'Z')) {
      if (!saw_dot && !looks_float) {
        return bg_cexpr_fail(ctx, tok->start, tok->end,
                             ANL_DIAG_TYPE_INVALID,
                             "invalid integer literal in constant expression");
      }
      /* fractional digits, a hexadecimal-float tail, or exponent digits */
    } else {
      return bg_cexpr_fail(ctx, tok->start, tok->end, ANL_DIAG_TYPE_INVALID,
                           "invalid integer literal in constant expression");
    }
  }
  if (saw_dot || looks_float) {
    return bg_cexpr_fail(ctx, tok->start, tok->end, ANL_DIAG_UNSUPPORTED,
                         "floating-point literals are not supported in "
                         "bindgen constant expressions");
  }
  if (digits == 0u) {
    return bg_cexpr_fail(ctx, tok->start, tok->end, ANL_DIAG_TYPE_INVALID,
                         "invalid integer literal in constant expression");
  }
  /* Literal signedness: u/U suffix forces unsigned; otherwise the magnitude
   * exceeding INT64_MAX is unsigned (matching the C promotion of large
   * literals and the existing magnitude-only handling of single literals). */
  out->bits = mag;
  out->unsig = has_u || mag > (uint64_t)INT64_MAX;
  return bg_cexpr_lex(ctx);
}

static bool bg_cexpr_find_enum_constant(bg_parser *p, const char *name,
                                        size_t len, bg_cval *out) {
  for (size_t i = 0; i < p->named_count; ++i) {
    const bg_named *entry = p->named[i];
    if (entry->kind != BG_NAMED_ENUM) {
      continue;
    }
    const bg_scalar_info *info = bg_scalar_lookup(entry->underlying.name);
    const bool is_signed = info != NULL && info->is_signed;
    for (size_t j = 0; j < entry->value_count; ++j) {
      const bg_enum_value *v = &entry->values[j];
      if (v->name_len == len && memcmp(v->name, name, len) == 0) {
        out->unsig = !is_signed;
        out->bits = is_signed ? (uint64_t)v->svalue : v->uvalue;
        return true;
      }
    }
  }
  return false;
}

static bool bg_cexpr_parse_ternary(bg_cexpr_ctx *ctx, bg_cval *out);
static bool bg_cexpr_parse_unary(bg_cexpr_ctx *ctx, bg_cval *out);

static bool bg_cexpr_punct_is(const bg_cexpr_tok *t, char c) {
  return t->kind == CE_TOK_PUNCT && t->len == 1u && t->text[0] == c;
}

static bool bg_cexpr_tok_is_type_start(const bg_cexpr_tok *t,
                                       bg_parser *p) {
  static const char *const keywords[] = {
      "void",   "_Bool",    "bool",   "char",     "short",   "int",
      "long",   "float",    "double", "signed",   "unsigned", "const",
      "volatile", "restrict", "_Atomic", "_Complex", "struct", "union",
      "enum",
  };
  if (t->kind != CE_TOK_IDENT) {
    return false;
  }
  for (size_t i = 0; i < sizeof keywords / sizeof keywords[0]; ++i) {
    if (bg_cexpr_tok_is_name(t, keywords[i])) {
      return true;
    }
  }
  if (bg_alias_scalar_name(t->text, t->len) != NULL) {
    return true;
  }
  return bg_find_typedef(p, t->text, t->len) != NULL;
}

static bool bg_cexpr_typeop_layout(bg_cexpr_ctx *ctx, const bg_type *type,
                                   size_t start, size_t end, const char *op,
                                   size_t *size, size_t *align) {
  switch (type->kind) {
    case BG_TYPE_SCALAR: {
      const bg_scalar_info *info = bg_scalar_lookup(type->name);
      if (info == NULL) {
        return bg_cexpr_fail(ctx, start, end, ANL_DIAG_TYPE_INVALID,
                             "invalid scalar type in %s", op);
      }
      *size = info->size;
      *align = info->align;
      return true;
    }
    case BG_TYPE_VOID:
      *size = 0u;
      *align = 0u;
      return true;
    case BG_TYPE_NAMED: {
      bg_named *entry = type->named;
      if (entry == NULL) {
        return bg_cexpr_fail(ctx, start, end, ANL_DIAG_TYPE_INVALID,
                             "unknown named type in %s", op);
      }
      if (entry->state != BG_NAMED_COMPLETE || !entry->layout_ok) {
        return bg_cexpr_fail(
            ctx, start, end, ANL_DIAG_UNSUPPORTED,
            "incomplete %s '%s' cannot be used with %s in bindgen",
            bg_kind_name(entry->kind), bg_named_label(entry), op);
      }
      *size = entry->size;
      *align = entry->align;
      return true;
    }
    case BG_TYPE_PTR:
      *size = 8u;
      *align = 8u;
      return true;
    case BG_TYPE_ARRAY: {
      if (type->inner == NULL || type->array_unspecified ||
          type->array_len == 0u) {
        return bg_cexpr_fail(ctx, start, end, ANL_DIAG_UNSUPPORTED,
                             "incomplete array type cannot be used with %s "
                             "in bindgen", op);
      }
      size_t elem_size = 0;
      size_t elem_align = 0;
      if (!bg_cexpr_typeop_layout(ctx, type->inner, start, end, op,
                                  &elem_size, &elem_align)) {
        return false;
      }
      if (elem_size == 0u || elem_align == 0u) {
        return bg_cexpr_fail(ctx, start, end, ANL_DIAG_TYPE_INVALID,
                             "invalid array element type in %s", op);
      }
      if (elem_size > SIZE_MAX / type->array_len) {
        return bg_cexpr_fail(ctx, start, end, ANL_DIAG_TYPE_INVALID,
                             "%s type size overflows in bindgen", op);
      }
      *size = elem_size * type->array_len;
      *align = elem_align;
      return true;
    }
    case BG_TYPE_FNPTR:
      break;
  }
  return bg_cexpr_fail(ctx, start, end, ANL_DIAG_UNSUPPORTED,
                       "unsupported %s type form in bindgen", op);
}

/* Parses `sizeof ( TYPE )`, `_Alignof ( TYPE )` or C23 `alignof ( TYPE )`
 * with a bounded C type-name subset. Only valid in integer constant
 * expressions outside conditional directives; the type grammar mirrors
 * bg_parse_type_spec_impl/bg_parse_declarator for scalars, typedefs, complete
 * named tags, pointers and fixed arrays while rejecting expressions, abstract
 * declarator forms, void, incomplete types and overflow. `op` is the source
 * spelling and is used in every diagnostic so C11 `_Alignof` and C23
 * `alignof` report the token that was written. sizeof yields the type size;
 * both alignment spellings yield the type alignment while validating the same
 * type and array sizes. */
static bool bg_cexpr_parse_typeop(bg_cexpr_ctx *ctx, bg_cval *out,
                                  const char *op, bool alignof_op) {
  bg_parser *p = ctx->p;
  const size_t op_start = ctx->tok.start;
  const size_t op_end = ctx->tok.end;
  if (!p->baseline_abi) {
    return bg_cexpr_fail(
        ctx, op_start, op_end, ANL_DIAG_UNSUPPORTED,
        "%s requires the baseline x86-64 SysV target", op);
  }
  if (ctx->depth >= BG_CEXPR_MAX_DEPTH) {
    return bg_cexpr_fail(
        ctx, op_start, op_end, ANL_DIAG_FORMAT,
        "constant expression nesting exceeds limit of %u in %s",
        (unsigned)BG_CEXPR_MAX_DEPTH, ctx->context);
  }
  ctx->depth += 1u;
  if (!bg_cexpr_lex(ctx)) {
    return false;
  }
  if (!bg_cexpr_punct_is(&ctx->tok, '(')) {
    return bg_cexpr_fail(
        ctx, op_start, op_end, ANL_DIAG_UNSUPPORTED,
        "%s requires a parenthesized type name in bindgen constant "
        "expressions", op);
  }
  const size_t open_start = ctx->tok.start;
  if (!bg_cexpr_lex(ctx)) {
    return false;
  }
  if (ctx->tok.kind == CE_TOK_EOF || bg_cexpr_punct_is(&ctx->tok, ')')) {
    return bg_cexpr_fail(ctx, open_start, ctx->tok.end, ANL_DIAG_FORMAT,
                         "expected type name inside %s", op);
  }
  if (!bg_cexpr_tok_is_type_start(&ctx->tok, p)) {
    return bg_cexpr_fail(
        ctx, ctx->tok.start, ctx->tok.end, ANL_DIAG_UNSUPPORTED,
        "%s of expressions is not supported in bindgen constant "
        "expressions", op);
  }
  const size_t type_start = ctx->tok.start;

  bool scalar_saw = false;
  int sign = 0; /* 0 none, 1 signed, 2 unsigned */
  bool has_char = false;
  bool has_short = false;
  bool has_int = false;
  bool has_float = false;
  bool has_double = false;
  bool has_void = false;
  bool has_bool = false;
  int long_count = 0;
  const char *alias = NULL;
  bool has_special = false;
  bg_type special;
  memset(&special, 0, sizeof special);
  bool qual_restrict = false;
  size_t restrict_start = 0;
  size_t restrict_end = 0;

  for (;;) {
    const bg_cexpr_tok *t = &ctx->tok;
    if (t->kind != CE_TOK_IDENT) {
      break;
    }
    if (bg_cexpr_tok_is_name(t, "const")) {
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "volatile")) {
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "restrict")) {
      if (!qual_restrict) {
        restrict_start = t->start;
        restrict_end = t->end;
      }
      qual_restrict = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "_Atomic")) {
      return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_UNSUPPORTED,
                           "_Atomic types are not supported by bindgen");
    }
    if (bg_cexpr_tok_is_name(t, "_Complex")) {
      return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_UNSUPPORTED,
                           "_Complex types are not supported by bindgen");
    }
    if (bg_cexpr_tok_is_name(t, "struct") ||
        bg_cexpr_tok_is_name(t, "union") || bg_cexpr_tok_is_name(t, "enum")) {
      if (scalar_saw || has_special) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      const bg_named_kind kind =
          bg_cexpr_tok_is_name(t, "struct")
              ? BG_NAMED_STRUCT
              : (bg_cexpr_tok_is_name(t, "union") ? BG_NAMED_UNION
                                                  : BG_NAMED_ENUM);
      const size_t kw_start = t->start;
      const size_t kw_end = t->end;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      if (bg_cexpr_punct_is(&ctx->tok, '{')) {
        return bg_cexpr_fail(ctx, kw_start, ctx->tok.end,
                             ANL_DIAG_UNSUPPORTED,
                             "unsupported %s type form in bindgen", op);
      }
      if (ctx->tok.kind != CE_TOK_IDENT) {
        return bg_cexpr_fail(ctx, kw_start, kw_end, ANL_DIAG_FORMAT,
                             "expected %s tag name in %s",
                             bg_kind_name(kind), op);
      }
      const bg_cexpr_tok tag_tok = ctx->tok;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      if (bg_cexpr_punct_is(&ctx->tok, '{')) {
        return bg_cexpr_fail(ctx, tag_tok.start, ctx->tok.end,
                             ANL_DIAG_UNSUPPORTED,
                             "unsupported %s type form in bindgen", op);
      }
      bg_named *entry = bg_find_tag(p, tag_tok.text, tag_tok.len);
      if (entry == NULL) {
        return bg_cexpr_fail(ctx, tag_tok.start, tag_tok.end,
                             ANL_DIAG_TYPE_INVALID,
                             "unknown %s '%.*s' in %s", bg_kind_name(kind),
                             (int)tag_tok.len, tag_tok.text, op);
      }
      if (entry->kind != kind) {
        return bg_cexpr_fail(ctx, tag_tok.start, tag_tok.end,
                             ANL_DIAG_TYPE_INVALID,
                             "tag '%.*s' is not a %s in %s",
                             (int)tag_tok.len, tag_tok.text,
                             bg_kind_name(kind), op);
      }
      memset(&special, 0, sizeof special);
      special.kind = BG_TYPE_NAMED;
      special.named = entry;
      has_special = true;
      continue;
    }
    if (!scalar_saw && !has_special) {
      const char *mapped = bg_alias_scalar_name(t->text, t->len);
      if (mapped != NULL) {
        if (alias != NULL) {
          return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                               "invalid C type specifier combination");
        }
        alias = mapped;
        scalar_saw = true;
        if (!bg_cexpr_lex(ctx)) {
          return false;
        }
        continue;
      }
    }
    if (bg_cexpr_tok_is_name(t, "signed")) {
      if (has_special || sign != 0) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      sign = 1;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "unsigned")) {
      if (has_special || sign != 0) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      sign = 2;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "char")) {
      if (has_special || has_char) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      has_char = true;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "short")) {
      if (has_special || has_short) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      has_short = true;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "int")) {
      if (has_special || has_int) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      has_int = true;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "long")) {
      if (has_special) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      long_count += 1;
      if (long_count > 2) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "float")) {
      if (has_special || has_float) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      has_float = true;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "double")) {
      if (has_special || has_double) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      has_double = true;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "void")) {
      if (has_special || has_void) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      has_void = true;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "_Bool") || bg_cexpr_tok_is_name(t, "bool")) {
      if (has_special || has_bool) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      has_bool = true;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (!scalar_saw && !has_special) {
      const bg_typedef *td = bg_find_typedef(p, t->text, t->len);
      if (td != NULL) {
        special = td->type;
        has_special = true;
        if (!bg_cexpr_lex(ctx)) {
          return false;
        }
        continue;
      }
    }
    break;
  }
  if (!scalar_saw && !has_special) {
    if (ctx->tok.kind == CE_TOK_IDENT) {
      return bg_cexpr_fail(
          ctx, ctx->tok.start, ctx->tok.end, ANL_DIAG_UNSUPPORTED,
          "unsupported or undeclared C type '%.*s' in %s",
          (int)ctx->tok.len, ctx->tok.text, op);
    }
    return bg_cexpr_fail(ctx, open_start, ctx->tok.end, ANL_DIAG_FORMAT,
                         "expected type name inside %s", op);
  }
  bg_type base;
  memset(&base, 0, sizeof base);
  bool resolved = false;
  if (has_special) {
    if (scalar_saw || alias != NULL || sign != 0 || has_char || has_short ||
        has_int || long_count > 0 || has_float || has_double || has_void ||
        has_bool) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.end,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base = special;
    resolved = true;
  }
  if (!resolved && alias != NULL) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_float || has_double || has_void || has_bool) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.end,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base.kind = BG_TYPE_SCALAR;
    base.name = alias;
    resolved = true;
  }
  if (!resolved && has_void) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_float || has_double || has_bool) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.end,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base.kind = BG_TYPE_VOID;
    resolved = true;
  }
  if (!resolved && has_bool) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_float || has_double) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.end,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base.kind = BG_TYPE_SCALAR;
    base.name = "c-bool";
    resolved = true;
  }
  if (!resolved && has_double && long_count > 0) {
    return bg_cexpr_fail(ctx, type_start, ctx->tok.end, ANL_DIAG_UNSUPPORTED,
                         "long double is not supported by bindgen");
  }
  if (!resolved && has_float) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_double) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.end,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base.kind = BG_TYPE_SCALAR;
    base.name = "c-float";
    resolved = true;
  }
  if (!resolved && has_double) {
    if (sign != 0 || has_char || has_short || has_int) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.end,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base.kind = BG_TYPE_SCALAR;
    base.name = "c-double";
    resolved = true;
  }
  if (!resolved && has_char) {
    if (has_short || has_int || long_count > 0) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.end,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base.kind = BG_TYPE_SCALAR;
    base.name = sign == 1 ? "c-schar" : (sign == 2 ? "c-uchar" : "c-char");
    resolved = true;
  }
  if (!resolved && has_short) {
    if (long_count > 0) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.end,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base.kind = BG_TYPE_SCALAR;
    base.name = sign == 2 ? "c-ushort" : "c-short";
    resolved = true;
  }
  if (!resolved && long_count > 0) {
    base.kind = BG_TYPE_SCALAR;
    if (long_count == 2) {
      base.name = sign == 2 ? "c-ullong" : "c-llong";
    } else {
      base.name = sign == 2 ? "c-ulong" : "c-long";
    }
    resolved = true;
  }
  if (!resolved && (has_int || sign != 0)) {
    base.kind = BG_TYPE_SCALAR;
    base.name = sign == 2 ? "c-uint" : "c-int";
    resolved = true;
  }
  if (!resolved) {
    return bg_cexpr_fail(ctx, type_start, ctx->tok.end,
                         ANL_DIAG_TYPE_INVALID,
                         "invalid C type specifier combination");
  }
  if (qual_restrict && base.kind != BG_TYPE_PTR) {
    return bg_cexpr_fail(
        ctx, restrict_start, restrict_end, ANL_DIAG_UNSUPPORTED,
        "restrict qualifier is only allowed on pointer types in bindgen");
  }

  size_t base_size = 0;
  size_t base_align = 0;
  if (!bg_cexpr_typeop_layout(ctx, &base, type_start, ctx->tok.start, op,
                              &base_size, &base_align)) {
    return false;
  }
  const bool base_is_void = base.kind == BG_TYPE_VOID;

  bool has_pointer = false;
  while (bg_cexpr_punct_is(&ctx->tok, '*')) {
    has_pointer = true;
    if (!bg_cexpr_lex(ctx)) {
      return false;
    }
    for (;;) {
      if (bg_cexpr_tok_is_name(&ctx->tok, "const") ||
          bg_cexpr_tok_is_name(&ctx->tok, "volatile") ||
          bg_cexpr_tok_is_name(&ctx->tok, "restrict")) {
        if (!bg_cexpr_lex(ctx)) {
          return false;
        }
        continue;
      }
      if (bg_cexpr_tok_is_name(&ctx->tok, "_Atomic")) {
        return bg_cexpr_fail(ctx, ctx->tok.start, ctx->tok.end,
                             ANL_DIAG_UNSUPPORTED,
                             "_Atomic types are not supported by bindgen");
      }
      break;
    }
  }
  if (bg_cexpr_punct_is(&ctx->tok, '(')) {
    return bg_cexpr_fail(ctx, ctx->tok.start, ctx->tok.end,
                         ANL_DIAG_UNSUPPORTED,
                         "unsupported %s type form in bindgen", op);
  }
  size_t cur_size = base_size;
  size_t cur_align = base_align;
  if (has_pointer) {
    cur_size = 8u;
    cur_align = 8u;
  } else if (base_is_void) {
    return bg_cexpr_fail(ctx, type_start, ctx->tok.start,
                         ANL_DIAG_TYPE_INVALID,
                         "invalid application of %s to void type", op);
  }
  while (bg_cexpr_punct_is(&ctx->tok, '[')) {
    const size_t open_bracket = ctx->tok.start;
    if (!bg_cexpr_lex(ctx)) {
      return false;
    }
    if (bg_cexpr_punct_is(&ctx->tok, ']')) {
      return bg_cexpr_fail(
          ctx, open_bracket, ctx->tok.end, ANL_DIAG_UNSUPPORTED,
          "incomplete array type cannot be used with %s in bindgen", op);
    }
    if (ctx->tok.kind == CE_TOK_EOF) {
      return bg_cexpr_fail(ctx, open_bracket, ctx->tok.end, ANL_DIAG_FORMAT,
                           "unterminated %s array type in bindgen", op);
    }
    if (bg_cexpr_tok_is_name(&ctx->tok, "restrict")) {
      return bg_cexpr_fail(
          ctx, ctx->tok.start, ctx->tok.end, ANL_DIAG_UNSUPPORTED,
          "array qualifier 'restrict' is not supported by bindgen");
    }
    if (ctx->depth >= BG_CEXPR_MAX_DEPTH) {
      return bg_cexpr_fail(
          ctx, open_bracket, open_bracket + 1u, ANL_DIAG_FORMAT,
          "constant expression nesting exceeds limit of %u in %s",
          (unsigned)BG_CEXPR_MAX_DEPTH, ctx->context);
    }
    ctx->depth += 1u;
    const size_t saved_expr_start = ctx->expr_start;
    ctx->expr_start = ctx->tok.start;
    bg_cval dim;
    if (!bg_cexpr_parse_ternary(ctx, &dim)) {
      return false;
    }
    ctx->expr_start = saved_expr_start;
    ctx->depth -= 1u;
    if (!bg_cexpr_punct_is(&ctx->tok, ']')) {
      return bg_cexpr_fail(ctx, open_bracket, ctx->tok.end, ANL_DIAG_FORMAT,
                           "expected ']' in %s array type in bindgen", op);
    }
    const size_t close_bracket = ctx->tok.end;
    if (!bg_cexpr_lex(ctx)) {
      return false;
    }
    if (!dim.unsig && (int64_t)dim.bits < 0) {
      return bg_cexpr_fail(ctx, open_bracket, close_bracket,
                           ANL_DIAG_UNSUPPORTED,
                           "array length must be a positive integer constant "
                           "in bindgen");
    }
    if (dim.bits == 0u) {
      return bg_cexpr_fail(
          ctx, open_bracket, close_bracket, ANL_DIAG_UNSUPPORTED,
          "zero-length array types are not supported by bindgen");
    }
    if (dim.bits > (uint64_t)SIZE_MAX) {
      return bg_cexpr_fail(ctx, open_bracket, close_bracket,
                           ANL_DIAG_TYPE_INVALID,
                           "array length out of range in bindgen");
    }
    const size_t len = (size_t)dim.bits;
    if (cur_size == 0u || cur_size > SIZE_MAX / len) {
      return bg_cexpr_fail(ctx, open_bracket, close_bracket,
                           ANL_DIAG_TYPE_INVALID,
                           "%s type size overflows in bindgen", op);
    }
    cur_size *= len;
  }
  if (!bg_cexpr_punct_is(&ctx->tok, ')')) {
    return bg_cexpr_fail(ctx, open_start, ctx->tok.end, ANL_DIAG_FORMAT,
                         "expected ')' after %s type name in bindgen", op);
  }
  if (!bg_cexpr_lex(ctx)) {
    return false;
  }
  ctx->depth -= 1u;
  out->bits = (uint64_t)(alignof_op ? cur_align : cur_size);
  out->unsig = true;
  return true;
}

/* ---- Cast target types in constant expressions ----------------------- */

static bool bg_cexpr_cast_non_integer(bg_cexpr_ctx *ctx, size_t start,
                                      size_t end) {
  return bg_cexpr_fail(ctx, start, end, ANL_DIAG_UNSUPPORTED,
                       "casts to non-integer types are not supported in "
                       "bindgen constant expressions");
}

static bool bg_cexpr_parse_cast_type(bg_cexpr_ctx *ctx, size_t open_start,
                                     const bg_scalar_info **out_info) {
  bg_parser *p = ctx->p;
  const size_t type_start = ctx->tok.start;
  bool scalar_saw = false;
  int sign = 0; /* 0 none, 1 signed, 2 unsigned */
  bool has_char = false;
  bool has_short = false;
  bool has_int = false;
  bool has_float = false;
  bool has_double = false;
  bool has_void = false;
  bool has_bool = false;
  int long_count = 0;
  const char *alias = NULL;
  bool has_special = false;
  bg_type special;
  memset(&special, 0, sizeof special);
  bool qual_restrict = false;
  size_t restrict_start = 0;
  size_t restrict_end = 0;

  for (;;) {
    const bg_cexpr_tok *t = &ctx->tok;
    if (t->kind != CE_TOK_IDENT) {
      break;
    }
    if (bg_cexpr_tok_is_name(t, "const")) {
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "volatile")) {
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "restrict")) {
      if (!qual_restrict) {
        restrict_start = t->start;
        restrict_end = t->end;
      }
      qual_restrict = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "_Atomic")) {
      return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_UNSUPPORTED,
                           "_Atomic types are not supported by bindgen");
    }
    if (bg_cexpr_tok_is_name(t, "_Complex")) {
      return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_UNSUPPORTED,
                           "_Complex types are not supported by bindgen");
    }
    if (bg_cexpr_tok_is_name(t, "struct") ||
        bg_cexpr_tok_is_name(t, "union") || bg_cexpr_tok_is_name(t, "enum")) {
      if (scalar_saw || has_special) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      const bg_named_kind kind =
          bg_cexpr_tok_is_name(t, "struct")
              ? BG_NAMED_STRUCT
              : (bg_cexpr_tok_is_name(t, "union") ? BG_NAMED_UNION
                                                  : BG_NAMED_ENUM);
      const size_t kw_start = t->start;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      if (bg_cexpr_punct_is(&ctx->tok, '{')) {
        return bg_cexpr_fail(ctx, kw_start, ctx->tok.end,
                             ANL_DIAG_UNSUPPORTED,
                             "unsupported cast type form in bindgen");
      }
      if (ctx->tok.kind != CE_TOK_IDENT) {
        return bg_cexpr_fail(ctx, kw_start, ctx->tok.end, ANL_DIAG_FORMAT,
                             "expected %s tag name in constant expression "
                             "cast",
                             bg_kind_name(kind));
      }
      const bg_cexpr_tok tag_tok = ctx->tok;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      if (bg_cexpr_punct_is(&ctx->tok, '{')) {
        return bg_cexpr_fail(ctx, tag_tok.start, ctx->tok.end,
                             ANL_DIAG_UNSUPPORTED,
                             "unsupported cast type form in bindgen");
      }
      bg_named *entry = bg_find_tag(p, tag_tok.text, tag_tok.len);
      if (entry == NULL) {
        return bg_cexpr_fail(ctx, tag_tok.start, tag_tok.end,
                             ANL_DIAG_TYPE_INVALID,
                             "unknown type '%.*s' in constant expression cast",
                             (int)tag_tok.len, tag_tok.text);
      }
      if (entry->kind != kind) {
        return bg_cexpr_fail(ctx, tag_tok.start, tag_tok.end,
                             ANL_DIAG_TYPE_INVALID,
                             "tag '%.*s' is not a %s in constant expression "
                             "cast",
                             (int)tag_tok.len, tag_tok.text,
                             bg_kind_name(kind));
      }
      memset(&special, 0, sizeof special);
      special.kind = BG_TYPE_NAMED;
      special.named = entry;
      has_special = true;
      continue;
    }
    if (!scalar_saw && !has_special) {
      const char *mapped = bg_alias_scalar_name(t->text, t->len);
      if (mapped != NULL) {
        if (alias != NULL) {
          return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                               "invalid C type specifier combination");
        }
        alias = mapped;
        scalar_saw = true;
        if (!bg_cexpr_lex(ctx)) {
          return false;
        }
        continue;
      }
    }
    if (bg_cexpr_tok_is_name(t, "signed")) {
      if (has_special || sign != 0) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      sign = 1;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "unsigned")) {
      if (has_special || sign != 0) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      sign = 2;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "char")) {
      if (has_special || has_char) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      has_char = true;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "short")) {
      if (has_special || has_short) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      has_short = true;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "int")) {
      if (has_special || has_int) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      has_int = true;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "long")) {
      if (has_special) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      long_count += 1;
      if (long_count > 2) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "float")) {
      if (has_special || has_float) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      has_float = true;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "double")) {
      if (has_special || has_double) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      has_double = true;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "void")) {
      if (has_special || has_void) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      has_void = true;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (bg_cexpr_tok_is_name(t, "_Bool") || bg_cexpr_tok_is_name(t, "bool")) {
      if (has_special || has_bool) {
        return bg_cexpr_fail(ctx, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                             "invalid C type specifier combination");
      }
      has_bool = true;
      scalar_saw = true;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      continue;
    }
    if (!scalar_saw && !has_special) {
      const bg_typedef *td = bg_find_typedef(p, t->text, t->len);
      if (td != NULL) {
        special = td->type;
        has_special = true;
        if (!bg_cexpr_lex(ctx)) {
          return false;
        }
        continue;
      }
    }
    break;
  }
  if (!scalar_saw && !has_special) {
    if (ctx->tok.kind == CE_TOK_IDENT) {
      return bg_cexpr_fail(ctx, ctx->tok.start, ctx->tok.end,
                           ANL_DIAG_TYPE_INVALID,
                           "unknown type '%.*s' in constant expression cast",
                           (int)ctx->tok.len, ctx->tok.text);
    }
    return bg_cexpr_fail(ctx, open_start, ctx->tok.end, ANL_DIAG_FORMAT,
                         "expected type name in constant expression cast");
  }
  bg_type base;
  memset(&base, 0, sizeof base);
  bool resolved = false;
  if (has_special) {
    if (scalar_saw || alias != NULL || sign != 0 || has_char || has_short ||
        has_int || long_count > 0 || has_float || has_double || has_void ||
        has_bool) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.start,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base = special;
    resolved = true;
  }
  if (!resolved && alias != NULL) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_float || has_double || has_void || has_bool) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.start,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base.kind = BG_TYPE_SCALAR;
    base.name = alias;
    resolved = true;
  }
  if (!resolved && has_void) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_float || has_double || has_bool) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.start,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base.kind = BG_TYPE_VOID;
    resolved = true;
  }
  if (!resolved && has_bool) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_float || has_double) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.start,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base.kind = BG_TYPE_SCALAR;
    base.name = "c-bool";
    resolved = true;
  }
  if (!resolved && has_double && long_count > 0) {
    return bg_cexpr_fail(ctx, type_start, ctx->tok.start, ANL_DIAG_UNSUPPORTED,
                         "long double is not supported by bindgen");
  }
  if (!resolved && has_float) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_double) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.start,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base.kind = BG_TYPE_SCALAR;
    base.name = "c-float";
    resolved = true;
  }
  if (!resolved && has_double) {
    if (sign != 0 || has_char || has_short || has_int) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.start,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base.kind = BG_TYPE_SCALAR;
    base.name = "c-double";
    resolved = true;
  }
  if (!resolved && has_char) {
    if (has_short || has_int || long_count > 0) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.start,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base.kind = BG_TYPE_SCALAR;
    base.name = sign == 1 ? "c-schar" : (sign == 2 ? "c-uchar" : "c-char");
    resolved = true;
  }
  if (!resolved && has_short) {
    if (long_count > 0) {
      return bg_cexpr_fail(ctx, type_start, ctx->tok.start,
                           ANL_DIAG_TYPE_INVALID,
                           "invalid C type specifier combination");
    }
    base.kind = BG_TYPE_SCALAR;
    base.name = sign == 2 ? "c-ushort" : "c-short";
    resolved = true;
  }
  if (!resolved && long_count > 0) {
    base.kind = BG_TYPE_SCALAR;
    if (long_count == 2) {
      base.name = sign == 2 ? "c-ullong" : "c-llong";
    } else {
      base.name = sign == 2 ? "c-ulong" : "c-long";
    }
    resolved = true;
  }
  if (!resolved && (has_int || sign != 0)) {
    base.kind = BG_TYPE_SCALAR;
    base.name = sign == 2 ? "c-uint" : "c-int";
    resolved = true;
  }
  if (!resolved) {
    return bg_cexpr_fail(ctx, type_start, ctx->tok.start,
                         ANL_DIAG_TYPE_INVALID,
                         "invalid C type specifier combination");
  }
  if (qual_restrict && base.kind != BG_TYPE_PTR) {
    return bg_cexpr_fail(
        ctx, restrict_start, restrict_end, ANL_DIAG_UNSUPPORTED,
        "restrict qualifier is only allowed on pointer types in bindgen");
  }

  if (bg_cexpr_punct_is(&ctx->tok, '*') ||
      bg_cexpr_punct_is(&ctx->tok, '[') ||
      bg_cexpr_punct_is(&ctx->tok, '(')) {
    return bg_cexpr_cast_non_integer(ctx, type_start, ctx->tok.end);
  }
  if (!bg_cexpr_punct_is(&ctx->tok, ')')) {
    return bg_cexpr_fail(ctx, open_start, ctx->tok.end, ANL_DIAG_FORMAT,
                         "expected ')' after cast type name in constant "
                         "expression");
  }

  const bg_scalar_info *info = NULL;
  switch (base.kind) {
    case BG_TYPE_SCALAR:
      info = bg_scalar_lookup(base.name);
      if (info == NULL) {
        return bg_cexpr_fail(ctx, type_start, ctx->tok.start,
                             ANL_DIAG_TYPE_INVALID,
                             "invalid scalar type in constant expression "
                             "cast");
      }
      if (strcmp(info->name, "c-bool") != 0 && !info->is_integer) {
        return bg_cexpr_cast_non_integer(ctx, type_start, ctx->tok.start);
      }
      break;
    case BG_TYPE_NAMED: {
      bg_named *entry = base.named;
      if (entry == NULL) {
        return bg_cexpr_fail(ctx, type_start, ctx->tok.start,
                             ANL_DIAG_TYPE_INVALID,
                             "unknown type in constant expression cast");
      }
      if (entry->kind != BG_NAMED_ENUM) {
        return bg_cexpr_cast_non_integer(ctx, type_start, ctx->tok.start);
      }
      if (entry->state != BG_NAMED_COMPLETE) {
        return bg_cexpr_fail(ctx, type_start, ctx->tok.start,
                             ANL_DIAG_UNSUPPORTED,
                             "incomplete enum '%s' cannot be used in a cast "
                             "in bindgen",
                             bg_named_label(entry));
      }
      info = bg_scalar_lookup(entry->underlying.name);
      if (info == NULL || !info->is_integer) {
        return bg_cexpr_fail(ctx, type_start, ctx->tok.start,
                             ANL_DIAG_TYPE_INVALID,
                             "invalid enum underlying type in constant "
                             "expression cast");
      }
      break;
    }
    default:
      return bg_cexpr_cast_non_integer(ctx, type_start, ctx->tok.start);
  }
  *out_info = info;
  return true;
}

/* Converts a 64-bit two's-complement value to the cast target width and
 * signedness. Signed targets sign-extend from the target width; unsigned
 * targets zero-extend and mark the result unsigned. `_Bool` maps zero to 0
 * and any non-zero value to 1 (unsigned, matching c-bool's table entry). */
static bg_cval bg_cexpr_cast_value(bg_cval v, const bg_scalar_info *info) {
  bg_cval r;
  memset(&r, 0, sizeof r);
  if (strcmp(info->name, "c-bool") == 0) {
    r.bits = bg_cexpr_nonzero(v) ? 1u : 0u;
    r.unsig = !info->is_signed;
    return r;
  }
  const unsigned bits = info->bits;
  const uint64_t mask =
      bits >= 64u ? UINT64_MAX : (((uint64_t)1u << bits) - 1u);
  uint64_t value = v.bits & mask;
  if (info->is_signed) {
    if (bits < 64u && bits > 0u &&
        (value & ((uint64_t)1u << (bits - 1u))) != 0u) {
      value |= ~mask;
    }
    r.bits = value;
    r.unsig = false;
  } else {
    r.bits = value;
    r.unsig = true;
  }
  return r;
}

/* Parses `( TYPE ) cast-expression` after the opening '(' and first type
 * token have been consumed by the caller. Only integer scalar targets
 * (including `_Bool`/`bool`, integer typedefs and complete enum types) are
 * accepted; non-integer targets and unknown tags are stable rejections. */
static bool bg_cexpr_parse_cast(bg_cexpr_ctx *ctx, size_t open_start,
                                bg_cval *out) {
  if (!ctx->p->baseline_abi) {
    return bg_cexpr_fail(ctx, open_start, ctx->tok.end, ANL_DIAG_UNSUPPORTED,
                         "casts require the baseline x86-64 SysV target");
  }
  const bg_scalar_info *info = NULL;
  if (!bg_cexpr_parse_cast_type(ctx, open_start, &info)) {
    return false;
  }
  if (!bg_cexpr_lex(ctx)) {
    return false;
  }
  bg_cval operand;
  if (!bg_cexpr_parse_unary(ctx, &operand)) {
    return false;
  }
  *out = bg_cexpr_cast_value(operand, info);
  return true;
}

/* Evaluates a macro replacement body as a full integer constant expression.
 * All diagnostics inside the body are anchored at the outermost use site. */
static bool bg_cexpr_eval_macro(bg_parser *p, const bg_cexpr_ctx *outer,
                                size_t use_pos, size_t anchor_start,
                                size_t anchor_end, const char *body,
                                size_t body_len, unsigned macro_depth,
                                bg_cval *out) {
  bg_cexpr_ctx mctx;
  memset(&mctx, 0, sizeof mctx);
  mctx.p = p;
  mctx.context = outer->context;
  mctx.src = body;
  mctx.len = body_len;
  mctx.pos = 0;
  mctx.expr_start = 0;
  mctx.depth = 0;
  mctx.macro_depth = macro_depth;
  mctx.use_pos = use_pos;
  mctx.anchored = true;
  mctx.anchor_start = anchor_start;
  mctx.anchor_end = anchor_end;
  mctx.pp_if = outer->pp_if;
  mctx.preproc = outer->preproc;
  mctx.pre_top_level = outer->pre_top_level;
  mctx.pre_path = outer->pre_path;
  mctx.pre_line = outer->pre_line;
  mctx.pre_col = outer->pre_col;
  mctx.pre_span_start = outer->pre_span_start;
  mctx.pre_span_end = outer->pre_span_end;
  if (!bg_cexpr_lex(&mctx)) {
    return false;
  }
  bg_cval value;
  if (!bg_cexpr_parse_ternary(&mctx, &value)) {
    return false;
  }
  if (mctx.tok.kind != CE_TOK_EOF) {
    return bg_cexpr_fail(&mctx, mctx.tok.start, mctx.tok.end, ANL_DIAG_FORMAT,
                         "unexpected token after macro expansion in constant "
                         "expression");
  }
  *out = value;
  return true;
}

static bool bg_cexpr_parse_primary(bg_cexpr_ctx *ctx, bg_cval *out) {
  const bg_cexpr_tok *tok = &ctx->tok;
  bg_parser *p = ctx->p;
  switch (tok->kind) {
    case CE_TOK_EOF:
      return bg_cexpr_fail(ctx, tok->start, tok->end, ANL_DIAG_FORMAT,
                           "expected integer constant expression in %s",
                           ctx->context);
    case CE_TOK_STRING:
      return bg_cexpr_fail(ctx, tok->start, tok->end, ANL_DIAG_UNSUPPORTED,
                           "string literals are not supported in bindgen "
                           "constant expressions");
    case CE_TOK_CHAR:
      out->bits = tok->char_code;
      out->unsig = false;
      return bg_cexpr_lex(ctx);
    case CE_TOK_IDENT:
      if (bg_cexpr_tok_is_name(tok, "sizeof")) {
        if (ctx->pp_if) {
          return bg_cexpr_fail(ctx, tok->start, tok->end, ANL_DIAG_UNSUPPORTED,
                               "sizeof is not supported in bindgen constant "
                               "expressions");
        }
        return bg_cexpr_parse_typeop(ctx, out, "sizeof", false);
      }
      if (bg_cexpr_tok_is_name(tok, "_Alignof") ||
          bg_cexpr_tok_is_name(tok, "alignof")) {
        const char *spelling =
            bg_cexpr_tok_is_name(tok, "alignof") ? "alignof" : "_Alignof";
        if (ctx->pp_if) {
          return bg_cexpr_fail(ctx, tok->start, tok->end, ANL_DIAG_UNSUPPORTED,
                               "%s is not supported in bindgen constant "
                               "expressions", spelling);
        }
        return bg_cexpr_parse_typeop(ctx, out, spelling, true);
      }
      if (ctx->pp_if && bg_cexpr_tok_is_name(tok, "defined")) {
        if (!bg_cexpr_lex(ctx)) {
          return false;
        }
        bool paren = false;
        if (ctx->tok.kind == CE_TOK_PUNCT && ctx->tok.len == 1u &&
            ctx->tok.text[0] == '(') {
          paren = true;
          if (!bg_cexpr_lex(ctx)) {
            return false;
          }
        }
        if (ctx->tok.kind != CE_TOK_IDENT) {
          return bg_cexpr_fail(
              ctx, ctx->tok.start, ctx->tok.end, ANL_DIAG_FORMAT,
              paren ? "expected identifier after 'defined(' in conditional "
                      "directive"
                    : "expected identifier after defined in conditional "
                      "directive");
        }
        const char *name = ctx->tok.text;
        const size_t name_len = ctx->tok.len;
        const bool is_defined =
            bg_macro_active_now(p, name, name_len) != NULL;
        if (!bg_cexpr_lex(ctx)) {
          return false;
        }
        if (paren) {
          if (!(ctx->tok.kind == CE_TOK_PUNCT && ctx->tok.len == 1u &&
                ctx->tok.text[0] == ')')) {
            return bg_cexpr_fail(ctx, ctx->tok.start, ctx->tok.end,
                                 ANL_DIAG_FORMAT,
                                 "expected ')' after defined in conditional "
                                 "directive");
          }
          if (!bg_cexpr_lex(ctx)) {
            return false;
          }
        }
        out->bits = is_defined ? 1u : 0u;
        out->unsig = false;
        return true;
      }
      {
        bg_cval v;
        if (!ctx->pp_if &&
            bg_cexpr_find_enum_constant(p, tok->text, tok->len, &v)) {
          *out = v;
          return bg_cexpr_lex(ctx);
        }
        const size_t use_pos =
            (ctx->anchored || ctx->pp_if) ? ctx->use_pos : tok->start;
        const bg_macro_event *active =
            bg_macro_lookup(p, use_pos, tok->text, tok->len);
        if (active == NULL) {
          if (ctx->pp_if) {
            /* Undefined identifiers evaluate to 0 in #if/#elif. */
            out->bits = 0u;
            out->unsig = false;
            return bg_cexpr_lex(ctx);
          }
          return bg_cexpr_fail(ctx, tok->start, tok->end,
                               ANL_DIAG_TYPE_INVALID,
                               "unknown enum constant '%.*s' in constant "
                               "expression",
                               (int)tok->len, tok->text);
        }
        if (active->function_like) {
          return bg_cexpr_fail(
              ctx, tok->start, tok->end, ANL_DIAG_UNSUPPORTED,
              "function-like macro '%.*s' is not supported in bindgen "
              "constant expressions",
              (int)tok->len, tok->text);
        }
        const char *body = active->body;
        const size_t body_len = active->body_len;
        if (body_len == 0u) {
          return bg_cexpr_fail(ctx, tok->start, tok->end,
                               ANL_DIAG_TYPE_INVALID,
                               "macro '%.*s' has no value in constant "
                               "expression",
                               (int)tok->len, tok->text);
        }
        if (ctx->macro_depth >= BG_CEXPR_MACRO_MAX_DEPTH) {
          return bg_cexpr_fail(ctx, tok->start, tok->end,
                               ANL_DIAG_TYPE_INVALID,
                               "macro expansion depth exceeds limit of %u in "
                               "%s",
                               (unsigned)BG_CEXPR_MACRO_MAX_DEPTH,
                               ctx->context);
        }
        const size_t anchor_start =
            ctx->anchored ? ctx->anchor_start : tok->start;
        const size_t anchor_end = ctx->anchored ? ctx->anchor_end : tok->end;
        bg_cval macro_value;
        if (!bg_cexpr_eval_macro(p, ctx, use_pos, anchor_start, anchor_end,
                                 body, body_len, ctx->macro_depth + 1u,
                                 &macro_value)) {
          return false;
        }
        *out = macro_value;
        return bg_cexpr_lex(ctx);
      }
    case CE_TOK_NUMBER:
      return bg_cexpr_decode_number(ctx, out);
    case CE_TOK_PUNCT:
      break;
  }
  if (tok->kind == CE_TOK_PUNCT && tok->len == 1u && tok->text[0] == '(') {
    if (ctx->depth >= BG_CEXPR_MAX_DEPTH) {
      return bg_cexpr_fail(ctx, tok->start, tok->end, ANL_DIAG_FORMAT,
                           "constant expression nesting exceeds limit of %u "
                           "in %s",
                           (unsigned)BG_CEXPR_MAX_DEPTH, ctx->context);
    }
    ctx->depth += 1u;
    const size_t open_start = tok->start;
    if (!bg_cexpr_lex(ctx)) {
      return false;
    }
    /* A cast starts with '(' followed by a type-start token (qualifier, type
     * keyword, struct/union/enum, built-in alias or known typedef). Other
     * parenthesized tokens such as `(3)` or `(A)` stay expressions. */
    if (ctx->tok.kind == CE_TOK_IDENT &&
        bg_cexpr_tok_is_type_start(&ctx->tok, p)) {
      if (ctx->pp_if) {
        ctx->depth -= 1u;
        return bg_cexpr_fail(ctx, open_start, ctx->tok.end,
                             ANL_DIAG_UNSUPPORTED,
                             "casts are not supported in bindgen constant "
                             "expressions");
      }
      bg_cval cast_value;
      if (!bg_cexpr_parse_cast(ctx, open_start, &cast_value)) {
        return false;
      }
      ctx->depth -= 1u;
      *out = cast_value;
      return true;
    }
    bg_cval inner;
    if (!bg_cexpr_parse_ternary(ctx, &inner)) {
      return false;
    }
    if (!(ctx->tok.kind == CE_TOK_PUNCT && ctx->tok.len == 1u &&
          ctx->tok.text[0] == ')')) {
      return bg_cexpr_fail(ctx, open_start, ctx->tok.end, ANL_DIAG_FORMAT,
                           "expected ')' in constant expression in %s",
                           ctx->context);
    }
    if (!bg_cexpr_lex(ctx)) {
      return false;
    }
    ctx->depth -= 1u;
    *out = inner;
    return true;
  }
  return bg_cexpr_fail(ctx, tok->start, tok->end, ANL_DIAG_FORMAT,
                       "expected integer constant expression in %s",
                       ctx->context);
}

static bool bg_cexpr_parse_unary(bg_cexpr_ctx *ctx, bg_cval *out) {
  const bg_cexpr_tok *tok = &ctx->tok;
  if (tok->kind == CE_TOK_PUNCT && tok->len == 1u) {
    const char c = tok->text[0];
    if (c == '+' || c == '-' || c == '~' || c == '!') {
      if (ctx->depth >= BG_CEXPR_MAX_DEPTH) {
        return bg_cexpr_fail(ctx, tok->start, tok->end, ANL_DIAG_FORMAT,
                             "constant expression nesting exceeds limit of "
                             "%u in %s",
                             (unsigned)BG_CEXPR_MAX_DEPTH, ctx->context);
      }
      ctx->depth += 1u;
      if (!bg_cexpr_lex(ctx)) {
        return false;
      }
      bg_cval v;
      if (!bg_cexpr_parse_unary(ctx, &v)) {
        return false;
      }
      ctx->depth -= 1u;
      switch (c) {
        case '+':
          *out = v;
          return true;
        case '-':
          out->bits = (~v.bits) + 1u;
          out->unsig = v.unsig;
          return true;
        case '~':
          out->bits = ~v.bits;
          out->unsig = v.unsig;
          return true;
        default:
          out->bits = bg_cexpr_nonzero(v) ? 0u : 1u;
          out->unsig = false;
          return true;
      }
    }
  }
  return bg_cexpr_parse_primary(ctx, out);
}

typedef struct bg_cexpr_opinfo {
  const char *text;
  size_t len;
  bg_cexpr_binop kind;
} bg_cexpr_opinfo;

static const bg_cexpr_opinfo bg_cexpr_level_ops[][4] = {
    {{"||", 2u, CE_OP_LOR}},
    {{"&&", 2u, CE_OP_LAND}},
    {{"|", 1u, CE_OP_BOR}},
    {{"^", 1u, CE_OP_BXOR}},
    {{"&", 1u, CE_OP_BAND}},
    {{"==", 2u, CE_OP_EQ}, {"!=", 2u, CE_OP_NE}},
    {{"<", 1u, CE_OP_LT},
     {"<=", 2u, CE_OP_LE},
     {">", 1u, CE_OP_GT},
     {">=", 2u, CE_OP_GE}},
    {{"<<", 2u, CE_OP_SHL}, {">>", 2u, CE_OP_SHR}},
    {{"+", 1u, CE_OP_ADD}, {"-", 1u, CE_OP_SUB}},
    {{"*", 1u, CE_OP_MUL}, {"/", 1u, CE_OP_DIV}, {"%", 1u, CE_OP_MOD}},
};

#define BG_CEXPR_LEVEL_COUNT \
  (sizeof bg_cexpr_level_ops / sizeof bg_cexpr_level_ops[0])

static const bg_cexpr_opinfo *bg_cexpr_match_op(const bg_cexpr_tok *tok,
                                                size_t level) {
  if (tok->kind != CE_TOK_PUNCT) {
    return NULL;
  }
  const bg_cexpr_opinfo *ops = bg_cexpr_level_ops[level];
  for (size_t i = 0; i < 4u; ++i) {
    if (ops[i].text == NULL) {
      break;
    }
    if (tok->len == ops[i].len && memcmp(tok->text, ops[i].text, ops[i].len) ==
                                      0) {
      return &ops[i];
    }
  }
  return NULL;
}

static bool bg_cexpr_parse_binary(bg_cexpr_ctx *ctx, size_t level,
                                  bg_cval *out) {
  if (level >= BG_CEXPR_LEVEL_COUNT) {
    return bg_cexpr_parse_unary(ctx, out);
  }
  bg_cval left;
  if (!bg_cexpr_parse_binary(ctx, level + 1u, &left)) {
    return false;
  }
  for (;;) {
    const bg_cexpr_opinfo *op = bg_cexpr_match_op(&ctx->tok, level);
    if (op == NULL) {
      break;
    }
    if (!bg_cexpr_lex(ctx)) {
      return false;
    }
    bg_cval right;
    if (!bg_cexpr_parse_binary(ctx, level + 1u, &right)) {
      return false;
    }
    if (op->kind == CE_OP_LAND || op->kind == CE_OP_LOR) {
      left.bits = (op->kind == CE_OP_LAND
                       ? bg_cexpr_nonzero(left) && bg_cexpr_nonzero(right)
                       : bg_cexpr_nonzero(left) || bg_cexpr_nonzero(right))
                      ? 1u
                      : 0u;
      left.unsig = false;
      continue;
    }
    if (!bg_cexpr_eval_binop(ctx, op->kind, left, right, &left)) {
      return false;
    }
  }
  *out = left;
  return true;
}

static bool bg_cexpr_parse_ternary(bg_cexpr_ctx *ctx, bg_cval *out) {
  bg_cval cond;
  if (!bg_cexpr_parse_binary(ctx, 0u, &cond)) {
    return false;
  }
  const bg_cexpr_tok *tok = &ctx->tok;
  if (!(tok->kind == CE_TOK_PUNCT && tok->len == 1u && tok->text[0] == '?')) {
    *out = cond;
    return true;
  }
  if (ctx->depth >= BG_CEXPR_MAX_DEPTH) {
    return bg_cexpr_fail(ctx, tok->start, tok->end, ANL_DIAG_FORMAT,
                         "constant expression nesting exceeds limit of %u "
                         "in %s",
                         (unsigned)BG_CEXPR_MAX_DEPTH, ctx->context);
  }
  ctx->depth += 1u;
  if (!bg_cexpr_lex(ctx)) {
    return false;
  }
  bg_cval if_true;
  if (!bg_cexpr_parse_ternary(ctx, &if_true)) {
    return false;
  }
  tok = &ctx->tok;
  if (!(tok->kind == CE_TOK_PUNCT && tok->len == 1u && tok->text[0] == ':')) {
    return bg_cexpr_fail(ctx, tok->start, tok->end, ANL_DIAG_FORMAT,
                         "expected ':' in conditional constant expression in "
                         "%s",
                         ctx->context);
  }
  if (!bg_cexpr_lex(ctx)) {
    return false;
  }
  bg_cval if_false;
  if (!bg_cexpr_parse_ternary(ctx, &if_false)) {
    return false;
  }
  ctx->depth -= 1u;
  *out = bg_cexpr_nonzero(cond) ? if_true : if_false;
  return true;
}

static bool bg_parse_const_expr(bg_parser *p, const char *context,
                                size_t start, bg_cval *out, size_t *end_pos) {
  if (p->failed) {
    return false;
  }
  bg_cexpr_ctx ctx;
  memset(&ctx, 0, sizeof ctx);
  ctx.p = p;
  ctx.context = context;
  ctx.src = p->src;
  ctx.len = p->len;
  ctx.expr_start = start;
  ctx.pos = start;
  if (!bg_cexpr_lex(&ctx)) {
    return false;
  }
  bg_cval v;
  if (!bg_cexpr_parse_ternary(&ctx, &v)) {
    return false;
  }
  *out = v;
  *end_pos = ctx.tok.start;
  /* ctx.tok is the lookahead token just past the expression; callers check
   * their own terminator (',' / '}' for enum values, ']' for array lengths)
   * and emit the stable syntax diagnostic otherwise. */
  p->pos = ctx.tok.start;
  p->has_peek = false;
  p->tok = bg_lex(p);
  return true;
}

static bool bg_parse_pp_expr(bg_parser *p, bg_include_state *st,
                             bool top_level, const char *file_path,
                             size_t line, size_t col, size_t span_start,
                             size_t span_end, const char *logical, size_t n,
                             size_t expr_start, bool *out) {
  if (p->failed) {
    return false;
  }
  bg_cexpr_ctx ctx;
  memset(&ctx, 0, sizeof ctx);
  ctx.p = p;
  ctx.context = "conditional directive";
  ctx.src = logical;
  ctx.len = n;
  ctx.pos = expr_start;
  ctx.expr_start = expr_start;
  ctx.use_pos = st->out.len;
  ctx.pp_if = true;
  ctx.preproc = true;
  ctx.pre_top_level = top_level;
  ctx.pre_path = file_path;
  ctx.pre_line = line;
  ctx.pre_col = col;
  ctx.pre_span_start = span_start;
  ctx.pre_span_end = span_end;
  if (!bg_cexpr_lex(&ctx)) {
    return false;
  }
  bg_cval v;
  if (!bg_cexpr_parse_ternary(&ctx, &v)) {
    return false;
  }
  if (ctx.tok.kind != CE_TOK_EOF) {
    return bg_cexpr_fail(&ctx, ctx.tok.start, ctx.tok.end, ANL_DIAG_FORMAT,
                         "unexpected token after conditional directive "
                         "expression");
  }
  *out = bg_cexpr_nonzero(v);
  return true;
}

/* Range-checks an evaluated constant against the enum underlying type and
 * formats the stored integer. Signed underlying types accept every signed
 * value in [-2^(bits-1), 2^(bits-1)-1]; unsigned values must fit the positive
 * range. Unsigned underlying types accept unsigned values up to 2^bits-1 and
 * non-negative signed values within that range. */
static bool bg_select_enum_value(bg_parser *p, const bg_scalar_info *info,
                                 bg_cval v, size_t start, size_t end,
                                 bg_enum_value *out) {
  char tmp[64];
  if (info->is_signed) {
    const uint64_t max_pos =
        info->bits >= 64u
            ? (uint64_t)INT64_MAX
            : (((uint64_t)1u << (info->bits - 1u)) - 1u);
    const uint64_t max_neg_mag = (uint64_t)1u << (info->bits - 1u);
    int64_t value = 0;
    if (v.unsig) {
      if (v.bits > max_pos) {
        return bg_fail(p, start, end, ANL_DIAG_TYPE_INVALID,
                       "enum value is out of range for underlying type '%s'",
                       info->name);
      }
      value = (int64_t)v.bits;
    } else {
      value = (int64_t)v.bits;
      const bool in_range =
          info->bits >= 64u ||
          (value >= -(int64_t)max_neg_mag && value <= (int64_t)max_pos);
      if (!in_range) {
        return bg_fail(p, start, end, ANL_DIAG_TYPE_INVALID,
                       "enum value is out of range for underlying type '%s'",
                       info->name);
      }
    }
    int written = snprintf(tmp, sizeof tmp, "%lld", (long long)value);
    if (written < 0 || (size_t)written >= sizeof tmp) {
      p->oom = true;
      return false;
    }
    out->svalue = value;
    out->uvalue = 0;
    out->text = bg_strndup(p, tmp, (size_t)written);
    return out->text != NULL;
  }
  const uint64_t max_u =
      info->bits >= 64u ? UINT64_MAX : (((uint64_t)1u << info->bits) - 1u);
  if (!v.unsig) {
    const int64_t sval = (int64_t)v.bits;
    if (sval < 0) {
      return bg_fail(p, start, end, ANL_DIAG_TYPE_INVALID,
                     "enum value is out of range for underlying type '%s'",
                     info->name);
    }
  }
  if (v.bits > max_u) {
    return bg_fail(p, start, end, ANL_DIAG_TYPE_INVALID,
                   "enum value is out of range for underlying type '%s'",
                   info->name);
  }
  int written = snprintf(tmp, sizeof tmp, "%llu", (unsigned long long)v.bits);
  if (written < 0 || (size_t)written >= sizeof tmp) {
    p->oom = true;
    return false;
  }
  out->svalue = 0;
  out->uvalue = v.bits;
  out->text = bg_strndup(p, tmp, (size_t)written);
  return out->text != NULL;
}

static bool bg_next_enum_value(bg_parser *p, const bg_scalar_info *info,
                               const bg_enum_value *prev, size_t start,
                               size_t end, bg_enum_value *out) {
  if (prev == NULL) {
    out->svalue = 0;
    out->uvalue = 0;
    out->text = bg_strndup(p, "0", 1u);
    return out->text != NULL;
  }
  char tmp[64];
  if (info->is_signed) {
    const int64_t max_pos =
        info->bits >= 64u
            ? INT64_MAX
            : (((int64_t)1u << (info->bits - 1u)) - 1);
    if (prev->svalue >= max_pos) {
      return bg_fail(p, start, end, ANL_DIAG_TYPE_INVALID,
                     "enum value is out of range for underlying type '%s'",
                     info->name);
    }
    const int64_t value = prev->svalue + 1;
    int written = snprintf(tmp, sizeof tmp, "%lld", (long long)value);
    if (written < 0 || (size_t)written >= sizeof tmp) {
      p->oom = true;
      return false;
    }
    out->svalue = value;
    out->uvalue = 0;
    out->text = bg_strndup(p, tmp, (size_t)written);
    return out->text != NULL;
  }
  const uint64_t max_u =
      info->bits >= 64u
          ? UINT64_MAX
          : (((uint64_t)1u << info->bits) - 1u);
  if (prev->uvalue >= max_u) {
    return bg_fail(p, start, end, ANL_DIAG_TYPE_INVALID,
                   "enum value is out of range for underlying type '%s'",
                   info->name);
  }
  const uint64_t value = prev->uvalue + 1u;
  int written = snprintf(tmp, sizeof tmp, "%llu", (unsigned long long)value);
  if (written < 0 || (size_t)written >= sizeof tmp) {
    p->oom = true;
    return false;
  }
  out->svalue = 0;
  out->uvalue = value;
  out->text = bg_strndup(p, tmp, (size_t)written);
  return out->text != NULL;
}

static bool bg_parse_enum_body(bg_parser *p, bg_named *entry,
                               bg_type underlying) {
  const bg_scalar_info *info = bg_scalar_lookup(underlying.name);
  if (info == NULL || !info->is_integer) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                   "enum underlying type must be an integer scalar");
  }
  entry->underlying = underlying;
  entry->underlying.is_const = false;
  const size_t open_start = p->tok.start;
  bg_advance(p); /* consume '{' */
  for (;;) {
    if (p->failed) {
      return false;
    }
    if (p->tok.kind == BG_TOK_EOF) {
      return bg_fail(p, open_start, p->tok.end, ANL_DIAG_FORMAT,
                     "unterminated enum definition");
    }
    if (bg_is_punct(&p->tok, '}')) {
      if (entry->value_count == 0u) {
        return bg_fail(p, open_start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                       "empty enum types are not supported by bindgen");
      }
      bg_advance(p);
      break;
    }
    if (bg_is_static_assert_tok(&p->tok)) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                     "static assertions are only supported at file scope or "
                     "inside struct/union member lists in bindgen");
    }
    if (p->tok.kind != BG_TOK_IDENT) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                     "expected enum constant name");
    }
    const bg_token name_tok = p->tok;
    if (!bg_check_lower_type_name(p, &name_tok, "enum constant")) {
      return false;
    }
    char *name = bg_strndup(p, name_tok.text, name_tok.len);
    if (name == NULL) {
      return false;
    }
    if (bg_enum_constant_exists(p, name, name_tok.len)) {
      return bg_fail(p, name_tok.start, name_tok.end, ANL_DIAG_E_FFI_ABI,
                     "duplicate enum constant '%.*s'", (int)name_tok.len,
                     name_tok.text);
    }
    bg_advance(p);
    bg_enum_value value;
    memset(&value, 0, sizeof value);
    value.name = name;
    value.name_len = name_tok.len;
    if (bg_is_punct(&p->tok, '=')) {
      /* Consume '=' without advancing the main lexer: the constant
       * expression sub-lexer takes over right after it. */
      const size_t expr_start = bg_cexpr_scan_start(p, p->tok.end);
      bg_cval cval;
      size_t expr_end = 0;
      if (!bg_parse_const_expr(p, "enum value", expr_start, &cval,
                               &expr_end)) {
        return false;
      }
      if (!bg_select_enum_value(p, info, cval, expr_start, expr_end,
                                &value)) {
        return false;
      }
    } else {
      const bg_enum_value *prev =
          entry->value_count > 0u
              ? &entry->values[entry->value_count - 1u]
              : NULL;
      if (!bg_next_enum_value(p, info, prev, name_tok.start, name_tok.end,
                              &value)) {
        return false;
      }
    }
    if (!bg_push_enum_value(p, entry, value)) {
      return false;
    }
    if (bg_is_punct(&p->tok, ',')) {
      bg_advance(p);
      if (bg_is_punct(&p->tok, '}')) {
        bg_advance(p);
        break;
      }
      continue;
    }
    if (bg_is_punct(&p->tok, '}')) {
      bg_advance(p);
      break;
    }
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected ',' or '}' in enum definition");
  }
  entry->size = info->size;
  entry->align = info->align;
  entry->layout_ok = true;
  entry->state = BG_NAMED_COMPLETE;
  return true;
}

static bool bg_push_param(bg_parser *p, bg_param **items, size_t *count,
                          size_t *cap, bg_param value) {
  if (*count == *cap) {
    const size_t new_cap = *cap == 0u ? 4u : *cap * 2u;
    bg_param *grown = (bg_param *)bg_alloc(p, new_cap, sizeof(bg_param));
    if (grown == NULL) {
      return false;
    }
    if (*count > 0u) {
      memcpy(grown, *items, *count * sizeof(bg_param));
    }
    *items = grown;
    *cap = new_cap;
  }
  (*items)[*count] = value;
  *count += 1u;
  return true;
}

static bool bg_assign_param_names(bg_parser *p, bg_param *params,
                                  size_t count) {
  for (size_t i = 0; i < count; ++i) {
    bg_param *pm = &params[i];
    if (!pm->has_raw || !bg_is_lower_name(pm->raw_name, pm->raw_len)) {
      continue;
    }
    bool taken = false;
    for (size_t j = 0; j < i; ++j) {
      if (params[j].name != NULL &&
          strlen(params[j].name) == pm->raw_len &&
          memcmp(params[j].name, pm->raw_name, pm->raw_len) == 0) {
        taken = true;
        break;
      }
    }
    if (taken) {
      continue;
    }
    char *copy = bg_strndup(p, pm->raw_name, pm->raw_len);
    if (copy == NULL) {
      return false;
    }
    pm->name = copy;
  }
  for (size_t i = 0; i < count; ++i) {
    bg_param *pm = &params[i];
    if (pm->name != NULL) {
      continue;
    }
    for (unsigned attempt = 0;; ++attempt) {
      char candidate[64];
      int written = attempt == 0u
                        ? snprintf(candidate, sizeof candidate, "arg%zu", i)
                        : snprintf(candidate, sizeof candidate, "arg%zu_%u", i,
                                   attempt);
      if (written < 0 || (size_t)written >= sizeof candidate) {
        p->oom = true;
        return false;
      }
      const size_t candidate_len = (size_t)written;
      bool taken = false;
      for (size_t j = 0; j < count; ++j) {
        if (j == i || params[j].name == NULL) {
          continue;
        }
        if (strlen(params[j].name) == candidate_len &&
            memcmp(params[j].name, candidate, candidate_len) == 0) {
          taken = true;
          break;
        }
      }
      if (taken) {
        continue;
      }
      pm->name = bg_strndup(p, candidate, candidate_len);
      if (pm->name == NULL) {
        return false;
      }
      break;
    }
  }
  return true;
}

static bool bg_parse_params(bg_parser *p, bg_fn *fn) {
  if (!bg_is_punct(&p->tok, '(')) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected '(' in function declaration");
  }
  bg_advance(p);
  if (bg_is_punct(&p->tok, ')')) {
    bg_advance(p);
    fn->params = NULL;
    fn->param_count = 0;
    return true;
  }
  if (bg_tok_is(&p->tok, "void") && bg_is_punct(bg_peek(p), ')')) {
    bg_advance(p);
    bg_advance(p);
    fn->params = NULL;
    fn->param_count = 0;
    return true;
  }
  bg_param *params = NULL;
  size_t count = 0;
  size_t cap = 0;
  for (;;) {
    if (p->failed) {
      return false;
    }
    if (p->tok.kind == BG_TOK_ELLIPSIS) {
      const size_t ellipsis_start = p->tok.start;
      const size_t ellipsis_end = p->tok.end;
      if (!p->baseline_abi) {
        return bg_fail(p, ellipsis_start, ellipsis_end,
                       ANL_DIAG_UNSUPPORTED,
                       "variadic C functions require the baseline x86-64 SysV target");
      }
      bg_advance(p);
      if (!bg_is_punct(&p->tok, ')')) {
        return bg_fail(p, ellipsis_start, ellipsis_end, ANL_DIAG_FORMAT,
                       "'...' must be the final parameter in a function "
                       "parameter list");
      }
      bg_advance(p);
      fn->variadic = true;
      break;
    }
    const size_t type_start = p->tok.start;
    bg_param param;
    memset(&param, 0, sizeof param);
    bg_type base;
    if (!bg_parse_type_spec(p, &base, false, false)) {
      return false;
    }
    bg_declarator_result decl;
    if (!bg_parse_declarator(p, base, BG_DECL_PARAM, &decl)) {
      return false;
    }
    if (bg_is_punct(&p->tok, '(')) {
      return bg_fail(
          p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
          "plain function-typed parameters are not supported by bindgen; use "
          "a function pointer callback");
    }
    param.type = decl.type;
    if (decl.has_name) {
      param.raw_name = decl.name.text;
      param.raw_len = decl.name.len;
      param.has_raw = true;
    }
    if (!bg_validate_value_type(p, &param.type, type_start, p->tok.start)) {
      return false;
    }
    if (!bg_push_param(p, &params, &count, &cap, param)) {
      return false;
    }
    if (bg_is_punct(&p->tok, ',')) {
      bg_advance(p);
      if (bg_is_punct(&p->tok, ')')) {
        return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                       "trailing comma in parameter list");
      }
      continue;
    }
    if (bg_is_punct(&p->tok, ')')) {
      bg_advance(p);
      break;
    }
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected ',' or ')' in parameter list");
  }
  if (!bg_assign_param_names(p, params, count)) {
    return false;
  }
  fn->params = count == 0u ? NULL : params;
  fn->param_count = count;
  return true;
}

static bool bg_push_fn(bg_parser *p, const bg_fn *fn) {
  if (p->fn_count == p->fn_cap) {
    const size_t new_cap = p->fn_cap == 0u ? 8u : p->fn_cap * 2u;
    bg_fn *grown = (bg_fn *)bg_alloc(p, new_cap, sizeof(bg_fn));
    if (grown == NULL) {
      return false;
    }
    if (p->fn_count > 0u) {
      memcpy(grown, p->fns, p->fn_count * sizeof(bg_fn));
    }
    p->fns = grown;
    p->fn_cap = new_cap;
  }
  p->fns[p->fn_count] = *fn;
  p->fn_count += 1u;
  return true;
}

static bool bg_push_global(bg_parser *p, const bg_global *global) {
  if (p->global_count == p->global_cap) {
    const size_t new_cap = p->global_cap == 0u ? 8u : p->global_cap * 2u;
    bg_global *grown =
        (bg_global *)bg_alloc(p, new_cap, sizeof(bg_global));
    if (grown == NULL) {
      return false;
    }
    if (p->global_count > 0u) {
      memcpy(grown, p->globals, p->global_count * sizeof(bg_global));
    }
    p->globals = grown;
    p->global_cap = new_cap;
  }
  p->globals[p->global_count++] = *global;
  return true;
}

static bool bg_push_typedef(bg_parser *p, const char *name, size_t name_len,
                            bg_type type) {
  if (p->typedef_count == p->typedef_cap) {
    const size_t new_cap = p->typedef_cap == 0u ? 8u : p->typedef_cap * 2u;
    bg_typedef *grown =
        (bg_typedef *)bg_alloc(p, new_cap, sizeof(bg_typedef));
    if (grown == NULL) {
      return false;
    }
    if (p->typedef_count > 0u) {
      memcpy(grown, p->typedefs, p->typedef_count * sizeof(bg_typedef));
    }
    p->typedefs = grown;
    p->typedef_cap = new_cap;
  }
  bg_typedef *slot = &p->typedefs[p->typedef_count++];
  slot->name = name;
  slot->name_len = name_len;
  slot->type = type;
  return true;
}

static bool bg_parse_typedef(bg_parser *p) {
  bg_advance(p); /* consume typedef */
  bg_type base;
  if (!bg_parse_type_spec(p, &base, true, true)) {
    return false;
  }
  if (bg_is_punct(&p->tok, ';')) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected typedef declarator");
  }
  for (;;) {
    if (p->failed) {
      return false;
    }
    bg_declarator_result decl;
    if (!bg_parse_declarator(p, base, BG_DECL_TYPEDEF, &decl)) {
      return false;
    }
    if (!decl.has_name) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                     "expected typedef name");
    }
    const bg_token name_tok = decl.name;
    if (!bg_is_identifier(name_tok.text, name_tok.len)) {
      return bg_fail(p, name_tok.start, name_tok.end, ANL_DIAG_FORMAT,
                     "expected typedef name");
    }
    if (bg_is_c_keyword(name_tok.text, name_tok.len)) {
      return bg_fail(p, name_tok.start, name_tok.end, ANL_DIAG_E_FFI_ABI,
                     "typedef name '%.*s' is a C keyword",
                     (int)name_tok.len, name_tok.text);
    }
    char *name = bg_strndup(p, name_tok.text, name_tok.len);
    if (name == NULL) {
      return false;
    }
    if (bg_find_typedef(p, name_tok.text, name_tok.len) != NULL) {
      return bg_fail(p, name_tok.start, name_tok.end, ANL_DIAG_E_FFI_ABI,
                     "duplicate typedef '%.*s'", (int)name_tok.len,
                     name_tok.text);
    }
    const bg_type type = decl.type;
    if (base.kind == BG_TYPE_NAMED && base.named != NULL &&
        base.named->tag == NULL && base.named->emit_name == NULL) {
      if (type.kind != BG_TYPE_NAMED || type.named != base.named) {
        return bg_fail(
            p, name_tok.start, name_tok.end, ANL_DIAG_UNSUPPORTED,
            "typedef of anonymous %s must name the type directly",
            bg_kind_name(base.named->kind));
      }
      if (!bg_is_lower_name(name_tok.text, name_tok.len)) {
        return bg_fail(
            p, name_tok.start, name_tok.end, ANL_DIAG_E_FFI_ABI,
            "anonymous %s typedef name '%.*s' is not a lowercase identifier "
            "required for an .anlbind binding ID",
            bg_kind_name(base.named->kind), (int)name_tok.len,
            name_tok.text);
      }
      if (bg_emitted_name_exists(p, name_tok.text, name_tok.len)) {
        return bg_fail(p, name_tok.start, name_tok.end, ANL_DIAG_E_FFI_ABI,
                       "duplicate type name '%.*s'", (int)name_tok.len,
                       name_tok.text);
      }
      base.named->emit_name = name;
    }
    if (type.kind == BG_TYPE_VOID) {
      return bg_fail(p, name_tok.start, name_tok.end, ANL_DIAG_UNSUPPORTED,
                     "typedef of void is not supported by bindgen");
    }
    if (type.kind == BG_TYPE_FNPTR &&
        !bg_is_lower_name(name_tok.text, name_tok.len)) {
      return bg_fail(
          p, name_tok.start, name_tok.end, ANL_DIAG_E_FFI_ABI,
          "callback typedef name '%.*s' is not a lowercase identifier "
          "required for an .anlbind binding ID",
          (int)name_tok.len, name_tok.text);
    }
    if (bg_is_punct(&p->tok, '(')) {
      return bg_fail(
          p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
          "function types are not supported by bindgen; use a function "
          "pointer typedef");
    }
    if (!bg_push_typedef(p, name, name_tok.len, type)) {
      return false;
    }
    if (bg_is_punct(&p->tok, ',')) {
      bg_advance(p);
      if (bg_is_punct(&p->tok, ';')) {
        return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                       "expected typedef name after ','");
      }
      continue;
    }
    if (bg_is_punct(&p->tok, ';')) {
      bg_advance(p);
      break;
    }
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected ',' or ';' after typedef declaration");
  }
  return true;
}

static bool bg_add_global(bg_parser *p, const bg_token *name_tok,
                          bg_type type) {
  if (type.kind == BG_TYPE_ARRAY) {
    return bg_fail(p, name_tok->start, name_tok->end, ANL_DIAG_UNSUPPORTED,
                   "array global variables are not supported by bindgen");
  }
  if (type.kind == BG_TYPE_FNPTR) {
    return bg_fail(p, name_tok->start, name_tok->end, ANL_DIAG_UNSUPPORTED,
                   "function pointer global variables are not supported by "
                   "bindgen");
  }
  if (!bg_validate_value_type(p, &type, name_tok->start, name_tok->end)) {
    return false;
  }
  if (!bg_check_lower_type_name(p, name_tok, "global variable")) {
    return false;
  }
  char *symbol = bg_strndup(p, name_tok->text, name_tok->len);
  if (symbol == NULL) {
    return false;
  }
  for (size_t i = 0; i < p->global_count; ++i) {
    if (p->globals[i].sym_len == name_tok->len &&
        memcmp(p->globals[i].symbol, symbol, name_tok->len) == 0) {
      return bg_fail(p, name_tok->start, name_tok->end, ANL_DIAG_E_FFI_ABI,
                     "duplicate global declaration '%.*s'",
                     (int)name_tok->len, name_tok->text);
    }
  }
  for (size_t i = 0; i < p->fn_count; ++i) {
    if (p->fns[i].sym_len == name_tok->len &&
        memcmp(p->fns[i].symbol, symbol, name_tok->len) == 0) {
      return bg_fail(p, name_tok->start, name_tok->end, ANL_DIAG_E_FFI_ABI,
                     "global symbol collides with function symbol '%.*s'",
                     (int)name_tok->len, name_tok->text);
    }
  }
  bg_global global;
  memset(&global, 0, sizeof global);
  global.symbol = symbol;
  global.sym_len = name_tok->len;
  global.type = type;
  global.mutable_value = !type.is_const;
  return bg_push_global(p, &global);
}

static bool bg_parse_global_declaration(bg_parser *p, bg_type base,
                                        const bg_declarator_result *first) {
  bg_declarator_result decl = *first;
  for (;;) {
    if (p->failed) {
      return false;
    }
    if (!decl.has_name) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                     "expected global variable name");
    }
    const bg_token name_tok = decl.name;
    if (bg_is_punct(&p->tok, '=')) {
      return bg_fail(
          p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
          "initialized global variable declarations are not supported by "
          "bindgen; declare external symbols without an initializer");
    }
    if (!bg_add_global(p, &name_tok, decl.type)) {
      return false;
    }
    if (bg_is_punct(&p->tok, ',')) {
      bg_advance(p);
      if (p->tok.kind == BG_TOK_EOF || bg_is_punct(&p->tok, ';')) {
        return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                       "expected global variable declarator after ','");
      }
      bg_declarator_result next;
      if (!bg_parse_declarator(p, base, BG_DECL_GLOBAL, &next)) {
        return false;
      }
      if (bg_is_punct(&p->tok, '(')) {
        return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                       "mixing function and variable declarators in one "
                       "declaration is not supported by bindgen");
      }
      decl = next;
      continue;
    }
    if (bg_is_punct(&p->tok, ';')) {
      bg_advance(p);
      return true;
    }
    if (p->tok.kind == BG_TOK_EOF) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                     "expected ';' after global variable declaration");
    }
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected ',' or ';' after global variable declaration");
  }
}

/* File-scope `_Static_assert(...)` / C23 `static_assert(...)` declarations
 * are parsed and evaluated with the same bounded integer constant-expression
 * evaluator used by enum values and array lengths. Accepted assertions emit
 * nothing into `.anlbind`; failed conditions are stable `E_TYPE_INVALID`
 * diagnostics anchored at the keyword span. The optional message must be a
 * plain `"..."` string literal (adjacent string literals are concatenated);
 * escapes are validated but not decoded, and the raw contents included in a
 * failure diagnostic are sanitized to printable ASCII and truncated. */

#define BG_STATIC_ASSERT_MSG_MAX 64u

static bool bg_is_static_assert_tok(const bg_token *t) {
  if (t->kind != BG_TOK_IDENT) {
    return false;
  }
  const size_t lit_n = strlen("_Static_assert");
  const size_t c23_n = strlen("static_assert");
  return (t->len == lit_n && memcmp(t->text, "_Static_assert", lit_n) == 0) ||
         (t->len == c23_n && memcmp(t->text, "static_assert", c23_n) == 0);
}

static bool bg_is_hex_digit_char(char c) {
  return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') ||
         (c >= 'A' && c <= 'F');
}

/* Validates a backslash escape starting at `*i_io` and advances past it. */
static bool bg_skip_static_assert_escape(const char *s, size_t n,
                                         size_t *i_io) {
  size_t i = *i_io;
  if (i + 1u >= n) {
    return false;
  }
  const char e = s[i + 1u];
  if (e == '\n' || e == '\r') {
    return false;
  }
  if (e == '\\' || e == '\'' || e == '"' || e == '?' || e == 'a' ||
      e == 'b' || e == 'f' || e == 'n' || e == 'r' || e == 't' ||
      e == 'v') {
    *i_io = i + 2u;
    return true;
  }
  if (e >= '0' && e <= '7') {
    size_t j = i + 1u;
    unsigned digits = 0u;
    while (j < n && digits < 3u && s[j] >= '0' && s[j] <= '7') {
      j += 1u;
      digits += 1u;
    }
    *i_io = j;
    return true;
  }
  if (e == 'x') {
    size_t j = i + 2u;
    const size_t start = j;
    while (j < n && bg_is_hex_digit_char(s[j])) {
      j += 1u;
    }
    if (j == start) {
      return false;
    }
    *i_io = j;
    return true;
  }
  if (e == 'u' || e == 'U') {
    const size_t need = e == 'u' ? 4u : 8u;
    size_t j = i + 2u;
    for (size_t k = 0u; k < need; ++k) {
      if (j >= n || !bg_is_hex_digit_char(s[j])) {
        return false;
      }
      j += 1u;
    }
    *i_io = j;
    return true;
  }
  return false;
}

static bool bg_skip_blanks_and_comments(bg_parser *p, size_t *pos_io) {
  const char *s = p->src;
  const size_t n = p->len;
  size_t i = *pos_io;
  for (;;) {
    while (i < n) {
      const char c = s[i];
      if (c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\f' ||
          c == '\v') {
        i += 1u;
      } else {
        break;
      }
    }
    if (i + 1u < n && s[i] == '/' && s[i + 1u] == '/') {
      i += 2u;
      while (i < n && s[i] != '\n') {
        i += 1u;
      }
      continue;
    }
    if (i + 1u < n && s[i] == '/' && s[i + 1u] == '*') {
      const size_t start = i;
      i += 2u;
      bool closed = false;
      while (i + 1u < n) {
        if (s[i] == '*' && s[i + 1u] == '/') {
          i += 2u;
          closed = true;
          break;
        }
        i += 1u;
      }
      if (!closed) {
        return bg_fail(p, start, n, ANL_DIAG_FORMAT,
                       "unterminated C comment");
      }
      continue;
    }
    break;
  }
  *pos_io = i;
  return true;
}

static bool bg_parse_static_assert_message(bg_parser *p, char *msg,
                                           size_t *msg_len_out) {
  if (p->tok.kind == BG_TOK_EOF || !bg_is_punct(&p->tok, '"')) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected string literal message in static assertion");
  }
  const char *s = p->src;
  const size_t n = p->len;
  size_t scan = p->tok.start;
  size_t msg_len = 0u;
  for (;;) {
    const size_t lit_start = scan;
    if (scan >= n || s[scan] != '"') {
      return bg_fail(p, scan, scan < n ? scan + 1u : n, ANL_DIAG_FORMAT,
                     "expected string literal message in static assertion");
    }
    scan += 1u;
    bool closed = false;
    while (scan < n) {
      const unsigned char c = (unsigned char)s[scan];
      if (c == '\n' || c == '\r') {
        break;
      }
      if (c == '\\') {
        size_t next = scan;
        if (!bg_skip_static_assert_escape(s, n, &next)) {
          const size_t end = scan + 2u <= n ? scan + 2u : n;
          return bg_fail(p, scan, end, ANL_DIAG_FORMAT,
                         "invalid escape in static assertion message string "
                         "literal");
        }
        for (size_t k = scan; k < next && msg_len < BG_STATIC_ASSERT_MSG_MAX;
             ++k) {
          const unsigned char bc = (unsigned char)s[k];
          msg[msg_len++] =
              (bc >= 0x20u && bc < 0x7fu) ? (char)bc : '?';
        }
        scan = next;
        continue;
      }
      if (c == '"') {
        closed = true;
        scan += 1u;
        break;
      }
      if (msg_len < BG_STATIC_ASSERT_MSG_MAX) {
        msg[msg_len++] =
            (c >= 0x20u && c < 0x7fu) ? (char)c : '?';
      }
      scan += 1u;
    }
    if (!closed) {
      return bg_fail(p, lit_start, scan < n ? scan + 1u : n,
                     ANL_DIAG_FORMAT,
                     "unterminated string literal in static assertion "
                     "message");
    }
    size_t after = scan;
    if (!bg_skip_blanks_and_comments(p, &after)) {
      return false;
    }
    if (after < n && s[after] == '"') {
      scan = after;
      continue;
    }
    scan = after;
    break;
  }
  p->pos = scan;
  p->has_peek = false;
  p->tok = bg_lex(p);
  if (p->failed) {
    return false;
  }
  *msg_len_out = msg_len;
  return true;
}

static bool bg_parse_static_assert(bg_parser *p) {
  const bg_token kw = p->tok;
  bg_advance(p);
  if (p->failed) {
    return false;
  }
  if (!bg_is_punct(&p->tok, '(')) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected '(' after static assertion");
  }
  bg_advance(p);
  if (p->failed) {
    return false;
  }
  const size_t expr_start = p->tok.start;
  bg_cval cond;
  size_t expr_end = 0;
  if (!bg_parse_const_expr(p, "static assertion", expr_start, &cond,
                           &expr_end)) {
    return false;
  }
  char msg[BG_STATIC_ASSERT_MSG_MAX];
  size_t msg_len = 0u;
  bool has_message = false;
  if (bg_is_punct(&p->tok, ',')) {
    bg_advance(p);
    if (p->failed) {
      return false;
    }
    if (!bg_parse_static_assert_message(p, msg, &msg_len)) {
      return false;
    }
    has_message = true;
  }
  if (!bg_is_punct(&p->tok, ')')) {
    if (has_message) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                     "expected ')' after static assertion message");
    }
    if (p->tok.kind == BG_TOK_EOF) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                     "expected ')' after static assertion condition");
    }
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected ')' or ',' after static assertion condition");
  }
  bg_advance(p);
  if (p->failed) {
    return false;
  }
  if (!bg_is_punct(&p->tok, ';')) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected ';' after static assertion");
  }
  bg_advance(p);
  if (p->failed) {
    return false;
  }
  if (!bg_cexpr_nonzero(cond)) {
    if (has_message && msg_len > 0u) {
      return bg_fail(p, kw.start, kw.end, ANL_DIAG_TYPE_INVALID,
                     "static assertion failed in bindgen constant expression: "
                     "%.*s",
                     (int)msg_len, msg);
    }
    return bg_fail(p, kw.start, kw.end, ANL_DIAG_TYPE_INVALID,
                   "static assertion failed in bindgen constant expression");
  }
  return true;
}

static bool bg_parse_declaration(bg_parser *p) {
  if (bg_is_static_assert_tok(&p->tok)) {
    return bg_parse_static_assert(p);
  }
  while (bg_tok_is(&p->tok, "extern")) {
    bg_advance(p);
  }
  if (bg_tok_is(&p->tok, "typedef")) {
    return bg_parse_typedef(p);
  }
  if (bg_tok_is(&p->tok, "static") || bg_tok_is(&p->tok, "inline")) {
    return bg_fail(
        p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
        "static/inline declarations are not supported by bindgen; provide "
        "plain external prototypes");
  }
  if (bg_is_punct(&p->tok, ';')) {
    bg_advance(p);
    return true;
  }
  const bool started_tag =
      bg_tok_is(&p->tok, "struct") || bg_tok_is(&p->tok, "union") ||
      bg_tok_is(&p->tok, "enum");
  bg_type base;
  if (!bg_parse_type_spec(p, &base, false, started_tag)) {
    return false;
  }
  if (started_tag && bg_is_punct(&p->tok, ';')) {
    bg_advance(p);
    return true;
  }
  if (base.kind == BG_TYPE_NAMED && base.named != NULL &&
      base.named->emit_name == NULL) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                   "anonymous %s types are not supported by bindgen",
                   bg_kind_name(base.named->kind));
  }
  const size_t type_start = p->tok.start;
  bg_declarator_result decl;
  if (!bg_parse_declarator(p, base, BG_DECL_GLOBAL, &decl)) {
    return false;
  }
  if (!bg_is_punct(&p->tok, '(')) {
    return bg_parse_global_declaration(p, base, &decl);
  }
  if (!decl.has_name) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected function name");
  }
  const bg_type ret = decl.type;
  if (ret.kind == BG_TYPE_FNPTR) {
    return bg_fail(
        p, type_start, p->tok.start, ANL_DIAG_UNSUPPORTED,
        "function returning a function pointer or pointer-to-array declarator "
        "is not supported by bindgen");
  }
  if (ret.kind == BG_TYPE_ARRAY) {
    return bg_fail(p, type_start, p->tok.start, ANL_DIAG_TYPE_INVALID,
                   "function cannot return an array type in bindgen");
  }
  if (ret.kind != BG_TYPE_VOID &&
      !bg_validate_value_type(p, &ret, type_start, p->tok.start)) {
    return false;
  }
  const bg_token name_tok = decl.name;
  const size_t sym_start = name_tok.start;
  const size_t sym_end = name_tok.end;
  const char *sym_text = name_tok.text;
  const size_t sym_len = name_tok.len;
  if (!bg_is_lower_name(sym_text, sym_len)) {
    return bg_fail(
        p, sym_start, sym_end, ANL_DIAG_E_FFI_ABI,
        "function '%.*s' is not a lowercase identifier required for an "
        ".anlbind binding ID",
        (int)sym_len, sym_text);
  }
  char *symbol = bg_strndup(p, sym_text, sym_len);
  if (symbol == NULL) {
    return false;
  }
  bg_fn fn;
  memset(&fn, 0, sizeof fn);
  fn.symbol = symbol;
  fn.sym_len = sym_len;
  fn.sym_start = sym_start;
  fn.sym_end = sym_end;
  fn.ret = ret;
  if (!bg_parse_params(p, &fn)) {
    return false;
  }
  if (bg_is_punct(&p->tok, '[')) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                   "function cannot return an array type in bindgen");
  }
  if (bg_is_punct(&p->tok, '{')) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                   "function definitions are not supported by bindgen; "
                   "provide declarations only");
  }
  if (!bg_is_punct(&p->tok, ';')) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected ';' after function declaration");
  }
  bg_advance(p);
  for (size_t i = 0; i < p->fn_count; ++i) {
    if (p->fns[i].sym_len == sym_len &&
        memcmp(p->fns[i].symbol, symbol, sym_len) == 0) {
      return bg_fail(p, sym_start, sym_end, ANL_DIAG_E_FFI_ABI,
                     "duplicate function declaration '%.*s'",
                     (int)sym_len, sym_text);
    }
  }
  for (size_t i = 0; i < p->global_count; ++i) {
    if (p->globals[i].sym_len == sym_len &&
        memcmp(p->globals[i].symbol, symbol, sym_len) == 0) {
      return bg_fail(p, sym_start, sym_end, ANL_DIAG_E_FFI_ABI,
                     "function symbol collides with global symbol '%.*s'",
                     (int)sym_len, sym_text);
    }
  }
  return bg_push_fn(p, &fn);
}

static bool bg_validate_options(bg_parser *p,
                                const anl_bindgen_options *options) {
  if (options == NULL || options->id == NULL || options->target == NULL ||
      options->c_abi == NULL || options->runtime_name == NULL) {
    return bg_fail(p, 0, 0, ANL_DIAG_INVALID_ARGUMENT,
                   "bindgen requires id, target, c-abi and runtime-name");
  }
  if (!bg_is_qname(options->id)) {
    return bg_fail(p, 0, 0, ANL_DIAG_E_FFI_ABI,
                   "invalid bindgen binding id '%s' (expected lowercase qname)",
                   options->id);
  }
  if (!bg_is_profile(options->c_abi)) {
    return bg_fail(p, 0, 0, ANL_DIAG_E_FFI_ABI,
                   "invalid bindgen c-abi '%s' (expected lowercase profile)",
                   options->c_abi);
  }
  if (!bg_is_safe_string(options->target)) {
    return bg_fail(p, 0, 0, ANL_DIAG_E_FFI_ABI,
                   "bindgen target must be a non-empty printable string");
  }
  if (!bg_is_safe_string(options->runtime_name)) {
    return bg_fail(p, 0, 0, ANL_DIAG_E_FFI_ABI,
                   "bindgen runtime-name must be a non-empty printable string");
  }
  if (options->link_name != NULL &&
      !bg_is_safe_string(options->link_name)) {
    return bg_fail(p, 0, 0, ANL_DIAG_E_FFI_ABI,
                   "bindgen link-name must be a non-empty printable string");
  }
  return true;
}

static bool bg_append_str(anl_buf *out, const char *text) {
  return anl_buf_append(out, text, strlen(text));
}

static bool bg_append_quoted(anl_buf *out, const char *text) {
  if (!anl_buf_append_byte(out, (unsigned char)'"')) {
    return false;
  }
  for (const char *q = text; *q != '\0'; ++q) {
    const unsigned char c = (unsigned char)*q;
    if (c == '"' || c == '\\') {
      if (!anl_buf_append_byte(out, (unsigned char)'\\') ||
          !anl_buf_append_byte(out, c)) {
        return false;
      }
    } else if (!anl_buf_append_byte(out, c)) {
      return false;
    }
  }
  return anl_buf_append_byte(out, (unsigned char)'"');
}

static bool bg_append_size(anl_buf *out, size_t value) {
  char tmp[32];
  int written = snprintf(tmp, sizeof tmp, "%zu", value);
  if (written < 0 || (size_t)written >= sizeof tmp) {
    return false;
  }
  return anl_buf_append(out, tmp, (size_t)written);
}

static bool bg_append_type(anl_buf *out, const bg_type *type) {
  switch (type->kind) {
    case BG_TYPE_SCALAR:
      return type->name != NULL && bg_append_str(out, type->name);
    case BG_TYPE_VOID:
      return bg_append_str(out, "c-void");
    case BG_TYPE_NAMED:
      return type->named != NULL && type->named->emit_name != NULL &&
             bg_append_str(out, type->named->emit_name);
    case BG_TYPE_PTR: {
      if (type->inner == NULL) {
        return false;
      }
      const char *head = type->inner->is_const ? "(ptr-const " : "(ptr ";
      return bg_append_str(out, head) &&
             bg_append_type(out, type->inner) &&
             anl_buf_append_byte(out, (unsigned char)')');
    }
    case BG_TYPE_ARRAY: {
      if (type->inner == NULL || type->array_unspecified ||
          type->array_len == 0u) {
        return false;
      }
      return bg_append_str(out, "(array ") &&
             bg_append_type(out, type->inner) &&
             anl_buf_append_byte(out, (unsigned char)' ') &&
             bg_append_size(out, type->array_len) &&
             anl_buf_append_byte(out, (unsigned char)')');
    }
    case BG_TYPE_FNPTR: {
      if (type->sig == NULL) {
        return false;
      }
      if (!bg_append_str(out, "(fnptr (params")) {
        return false;
      }
      for (size_t i = 0; i < type->sig->param_count; ++i) {
        if (!anl_buf_append_byte(out, (unsigned char)' ') ||
            !bg_append_type(out, &type->sig->params[i])) {
          return false;
        }
      }
      return bg_append_str(out, ") (ret ") &&
             bg_append_type(out, &type->sig->ret) &&
             bg_append_str(out, "))");
    }
  }
  return false;
}

static bool bg_emit_named_type(anl_buf *out, const bg_named *entry) {
  if (!bg_append_str(out, "    (type ")) {
    return false;
  }
  if (entry->state != BG_NAMED_COMPLETE) {
    return bg_append_str(out, "opaque ") &&
           bg_append_str(out, entry->emit_name) &&
           anl_buf_append_byte(out, (unsigned char)')');
  }
  if (!bg_append_str(out, bg_kind_name(entry->kind)) ||
      !anl_buf_append_byte(out, (unsigned char)' ') ||
      !bg_append_str(out, entry->emit_name)) {
    return false;
  }
  if (entry->kind == BG_NAMED_ENUM) {
    if (!bg_append_str(out, "\n      (underlying ") ||
        !bg_append_type(out, &entry->underlying) ||
        !bg_append_str(out, ")")) {
      return false;
    }
    for (size_t i = 0; i < entry->value_count; ++i) {
      const bg_enum_value *value = &entry->values[i];
      if (!bg_append_str(out, "\n      (value ") ||
          !bg_append_str(out, value->name) ||
          !anl_buf_append_byte(out, (unsigned char)' ') ||
          !bg_append_str(out, value->text) ||
          !bg_append_str(out, ")")) {
        return false;
      }
    }
    return bg_append_str(out, "\n      (layout-check (size ") &&
           bg_append_size(out, entry->size) &&
           bg_append_str(out, ") (align ") &&
           bg_append_size(out, entry->align) &&
           bg_append_str(out, ")))");
  }
  for (size_t i = 0; i < entry->field_count; ++i) {
    const bg_field *field = &entry->fields[i];
    if (!bg_append_str(out, "\n      (field ") ||
        !bg_append_str(out, field->name) ||
        !anl_buf_append_byte(out, (unsigned char)' ') ||
        !bg_append_type(out, &field->type) ||
        !bg_append_str(out, ")")) {
      return false;
    }
  }
  if (!bg_append_str(out, "\n      (layout-check (size ") ||
      !bg_append_size(out, entry->size) ||
      !bg_append_str(out, ") (align ") ||
      !bg_append_size(out, entry->align) ||
      !bg_append_str(out, ")")) {
    return false;
  }
  for (size_t i = 0; i < entry->field_count; ++i) {
    const bg_field *field = &entry->fields[i];
    if (!bg_append_str(out, " (offset ") ||
        !bg_append_str(out, field->name) ||
        !anl_buf_append_byte(out, (unsigned char)' ') ||
        !bg_append_size(out, field->offset) ||
        !bg_append_str(out, ")")) {
      return false;
    }
  }
  return bg_append_str(out, "))");
}

static bool bg_emit_fn(anl_buf *out, const bg_fn *fn) {
  if (!bg_append_str(out, "    (fn ") || !bg_append_str(out, fn->symbol) ||
      !bg_append_str(out, "\n      (symbol ") ||
      !bg_append_quoted(out, fn->symbol) ||
      !bg_append_str(out, ")\n      (params")) {
    return false;
  }
  for (size_t i = 0; i < fn->param_count; ++i) {
    const bg_param *param = &fn->params[i];
    if (!anl_buf_append_byte(out, (unsigned char)' ') ||
        !anl_buf_append_byte(out, (unsigned char)'(') ||
        !bg_append_str(out, param->name) ||
        !anl_buf_append_byte(out, (unsigned char)' ') ||
        !bg_append_type(out, &param->type) ||
        !anl_buf_append_byte(out, (unsigned char)')')) {
      return false;
    }
  }
  return anl_buf_append_byte(out, (unsigned char)')') &&
         bg_append_str(out, "\n      (ret ") &&
         bg_append_type(out, &fn->ret) &&
         bg_append_str(out, ")") &&
         (!fn->variadic ||
          bg_append_str(out, "\n      (variadic true)")) &&
         bg_append_str(
             out,
             "\n      (effects unknown)\n      (unwind none))\n");
}

static bool bg_emit_global(anl_buf *out, const bg_global *global) {
  return bg_append_str(out, "    (global ") &&
         bg_append_str(out, global->symbol) &&
         bg_append_str(out, "\n      (symbol ") &&
         bg_append_quoted(out, global->symbol) &&
         bg_append_str(out, ")\n      (type ") &&
         bg_append_type(out, &global->type) &&
         bg_append_str(out, ")\n      (mutable ") &&
         bg_append_str(out, global->mutable_value ? "true" : "false") &&
         bg_append_str(out, "))\n");
}

static int bg_fn_cmp(const void *a, const void *b) {
  const bg_fn *fa = (const bg_fn *)a;
  const bg_fn *fb = (const bg_fn *)b;
  return strcmp(fa->symbol, fb->symbol);
}

static int bg_global_cmp(const void *a, const void *b) {
  const bg_global *ga = (const bg_global *)a;
  const bg_global *gb = (const bg_global *)b;
  return strcmp(ga->symbol, gb->symbol);
}

static int bg_named_ptr_cmp(const void *a, const void *b) {
  const bg_named *na = *(const bg_named *const *)a;
  const bg_named *nb = *(const bg_named *const *)b;
  return strcmp(na->emit_name, nb->emit_name);
}

static bool bg_emit(bg_parser *p, const anl_bindgen_options *options,
                    anl_buf *out) {
  if (!bg_append_str(out, "(anlbind 1\n  (id ") ||
      !bg_append_str(out, options->id) ||
      !bg_append_str(out, ")\n  (target ") ||
      !bg_append_quoted(out, options->target) ||
      !bg_append_str(out, ")\n  (c-abi ") ||
      !bg_append_str(out, options->c_abi) ||
      !bg_append_str(out, ")\n  (library\n    (runtime-name ") ||
      !bg_append_quoted(out, options->runtime_name) ||
      !bg_append_str(out, ")")) {
    p->oom = true;
    return false;
  }
  if (options->link_name != NULL) {
    if (!bg_append_str(out, "\n    (link-name ") ||
        !bg_append_quoted(out, options->link_name) ||
        !bg_append_str(out, ")")) {
      p->oom = true;
      return false;
    }
  }
  if (!bg_append_str(out, ")")) {
    p->oom = true;
    return false;
  }
  size_t emitted_count = 0;
  for (size_t i = 0; i < p->named_count; ++i) {
    if (p->named[i]->emit_name != NULL) {
      emitted_count += 1u;
    }
  }
  if (emitted_count > 0u) {
    bg_named **ordered =
        (bg_named **)bg_alloc(p, emitted_count, sizeof(bg_named *));
    if (ordered == NULL) {
      return false;
    }
    size_t index = 0;
    for (size_t i = 0; i < p->named_count; ++i) {
      if (p->named[i]->emit_name != NULL) {
        ordered[index++] = p->named[i];
      }
    }
    qsort(ordered, emitted_count, sizeof(bg_named *), bg_named_ptr_cmp);
    if (!bg_append_str(out, "\n  (types\n")) {
      p->oom = true;
      return false;
    }
    for (size_t i = 0; i < emitted_count; ++i) {
      if (!bg_emit_named_type(out, ordered[i]) ||
          !anl_buf_append_byte(out, (unsigned char)'\n')) {
        p->oom = true;
        return false;
      }
    }
    if (!bg_append_str(out, "  )\n  (functions\n")) {
      p->oom = true;
      return false;
    }
  } else if (!bg_append_str(out, "\n  (functions\n")) {
    p->oom = true;
    return false;
  }
  if (p->fn_count > 1u) {
    qsort(p->fns, p->fn_count, sizeof(bg_fn), bg_fn_cmp);
  }
  for (size_t i = 0; i < p->fn_count; ++i) {
    if (!bg_emit_fn(out, &p->fns[i])) {
      p->oom = true;
      return false;
    }
  }
  if (!bg_append_str(out, "  )\n")) {
    p->oom = true;
    return false;
  }
  if (p->global_count > 0u) {
    if (p->global_count > 1u) {
      qsort(p->globals, p->global_count, sizeof(bg_global), bg_global_cmp);
    }
    if (!bg_append_str(out, "  (globals\n")) {
      p->oom = true;
      return false;
    }
    for (size_t i = 0; i < p->global_count; ++i) {
      if (!bg_emit_global(out, &p->globals[i])) {
        p->oom = true;
        return false;
      }
    }
    if (!bg_append_str(out, "  )\n")) {
      p->oom = true;
      return false;
    }
  }
  if (!bg_append_str(out, ")\n")) {
    p->oom = true;
    return false;
  }
  return true;
}

anl_status anl_bindgen_header(anl_arena *arena, const char *source,
                              size_t length,
                              const anl_bindgen_options *options,
                              anl_buf *out, anl_diag_list *diags) {
  if (arena == NULL || source == NULL || out == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  bg_parser p;
  memset(&p, 0, sizeof p);
  p.arena = arena;
  p.src = source;
  p.len = length;
  p.orig_src = source;
  p.orig_len = length;
  p.pos = 0;
  p.diags = diags;
  if (!bg_validate_options(&p, options)) {
    return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  anl_buf expanded;
  anl_buf_init(&expanded);
  if (!bg_preprocess(&p, options, &expanded)) {
    anl_buf_free(&expanded);
    return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  p.src = expanded.data != NULL ? (const char *)expanded.data : "";
  p.len = expanded.len;
  p.pos = 0;
  p.baseline_abi =
      strcmp(options->target, "x86_64-unknown-linux-gnu") == 0 &&
      strcmp(options->c_abi, "sysv-amd64-v1") == 0;
  p.tok = bg_lex(&p);
  while (!p.failed && p.tok.kind != BG_TOK_EOF) {
    if (!bg_parse_declaration(&p)) {
      anl_buf_free(&expanded);
      return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    }
  }
  if (p.failed) {
    anl_buf_free(&expanded);
    return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  if (p.fn_count == 0u && p.global_count == 0u) {
    bg_emit_diag_raw(
        &p, 0, p.orig_len, ANL_DIAG_E_FFI_ABI,
        "header declares no functions or globals; cannot generate a binding",
        strlen("header declares no functions or globals; cannot generate a "
               "binding"));
    anl_buf_free(&expanded);
    return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  if (!bg_emit(&p, options, out)) {
    anl_buf_free(&expanded);
    return ANL_ERR_OOM;
  }
  anl_buf_free(&expanded);
  return ANL_OK;
}
