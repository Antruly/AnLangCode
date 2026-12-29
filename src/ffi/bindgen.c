#include "anlangc/bindgen.h"
#include "anlangc/arena.h"
#include "anlangc/checked.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef enum bg_tok_kind {
  BG_TOK_EOF = 0,
  BG_TOK_IDENT,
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

typedef enum bg_type_kind {
  BG_TYPE_SCALAR = 0,
  BG_TYPE_VOID,
  BG_TYPE_PTR,
  BG_TYPE_PTR_CONST
} bg_type_kind;

typedef struct bg_type {
  bg_type_kind kind;
  const char *scalar;
} bg_type;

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
} bg_fn;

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
  bg_fn *fns;
  size_t fn_count;
  size_t fn_cap;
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

static bool bg_fail(bg_parser *p, size_t start, size_t end,
                    anl_diag_code code, const char *fmt, ...) {
  if (!p->failed && p->diags != NULL) {
    char tmp[512];
    va_list args;
    va_start(args, fmt);
    int written = vsnprintf(tmp, sizeof tmp, fmt, args);
    va_end(args);
    if (written < 0) {
      written = 0;
    }
    if ((size_t)written >= sizeof tmp) {
      written = (int)sizeof tmp - 1;
    }
    char *message =
        (char *)anl_arena_alloc(p->arena, (size_t)written + 1u, 1u);
    if (message == NULL) {
      p->oom = true;
    } else {
      memcpy(message, tmp, (size_t)written);
      message[written] = '\0';
      anl_diag diag;
      memset(&diag, 0, sizeof diag);
      diag.code = code;
      diag.rule = code == ANL_DIAG_FORMAT ? "FORMAT" : "FFI";
      diag.node = (size_t)-1;
      diag.span.start = start;
      diag.span.end = end;
      diag.message = message;
      if (!anl_diag_list_push(p->diags, diag)) {
        p->oom = true;
      }
    }
  }
  p->failed = true;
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
  if (c == '.' && i + 2u < n && s[i + 1u] == '.' && s[i + 2u] == '.') {
    p->pos = i + 3u;
    bg_token tok = {.kind = BG_TOK_ELLIPSIS, .text = s + i, .len = 3u,
                    .start = i, .end = i + 3u};
    return tok;
  }
  if (c == '(' || c == ')' || c == ',' || c == ';' || c == '*' || c == '[' ||
      c == ']' || c == '{' || c == '}' || c == '"' || c == '.') {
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

static const char *bg_alias_scalar(const bg_token *t) {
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
  if (t->kind != BG_TOK_IDENT) {
    return NULL;
  }
  for (size_t i = 0; i < sizeof aliases / sizeof aliases[0]; ++i) {
    if (bg_tok_is(t, aliases[i].name)) {
      return aliases[i].scalar;
    }
  }
  return NULL;
}

static bool bg_parse_type_spec(bg_parser *p, bg_type *out,
                               bool *out_const) {
  bool saw_base = false;
  bool base_const = false;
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

  for (;;) {
    if (p->failed) {
      return false;
    }
    const bg_token *t = &p->tok;
    if (t->kind != BG_TOK_IDENT) {
      break;
    }
    if (bg_tok_is(t, "const")) {
      base_const = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "volatile") || bg_tok_is(t, "restrict")) {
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
      return bg_fail(
          p, t->start, t->end, ANL_DIAG_UNSUPPORTED,
          "struct/union/enum types are not supported by bindgen; use "
          "scalar, pointer, or C string signatures");
    }
    if (bg_tok_is(t, "typedef")) {
      return bg_fail(p, t->start, t->end, ANL_DIAG_UNSUPPORTED,
                     "typedef declarations are not supported by bindgen");
    }
    if (bg_tok_is(t, "static") || bg_tok_is(t, "inline") ||
        bg_tok_is(t, "register") || bg_tok_is(t, "auto") ||
        bg_tok_is(t, "extern")) {
      return bg_fail(
          p, t->start, t->end, ANL_DIAG_UNSUPPORTED,
          "storage or function specifier '%.*s' is not supported by bindgen",
          (int)t->len, t->text);
    }
    const char *mapped = bg_alias_scalar(t);
    if (mapped != NULL) {
      if (alias != NULL) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      alias = mapped;
      saw_base = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "signed")) {
      if (sign != 0) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      sign = 1;
      saw_base = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "unsigned")) {
      if (sign != 0) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      sign = 2;
      saw_base = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "char")) {
      if (has_char) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      has_char = true;
      saw_base = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "short")) {
      if (has_short) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      has_short = true;
      saw_base = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "int")) {
      if (has_int) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      has_int = true;
      saw_base = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "long")) {
      long_count += 1;
      if (long_count > 2) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      saw_base = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "float")) {
      if (has_float) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      has_float = true;
      saw_base = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "double")) {
      if (has_double) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      has_double = true;
      saw_base = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "void")) {
      if (has_void) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      has_void = true;
      saw_base = true;
      bg_advance(p);
      continue;
    }
    if (bg_tok_is(t, "_Bool") || bg_tok_is(t, "bool")) {
      if (has_bool) {
        return bg_fail(p, t->start, t->end, ANL_DIAG_TYPE_INVALID,
                       "invalid C type specifier combination");
      }
      has_bool = true;
      saw_base = true;
      bg_advance(p);
      continue;
    }
    break;
  }
  if (!saw_base) {
    if (p->tok.kind == BG_TOK_IDENT) {
      return bg_fail(
          p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
          "unsupported C type '%.*s'; bindgen supports only scalar types, "
          "void, and pointers to them",
          (int)p->tok.len, p->tok.text);
    }
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected a C type");
  }
  *out_const = base_const;
  if (alias != NULL) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_float || has_double || has_void || has_bool) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "invalid C type specifier combination");
    }
    out->kind = BG_TYPE_SCALAR;
    out->scalar = alias;
    return true;
  }
  if (has_void) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_float || has_double || has_bool) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "invalid C type specifier combination");
    }
    out->kind = BG_TYPE_VOID;
    out->scalar = "c-void";
    return true;
  }
  if (has_bool) {
    if (sign != 0 || has_char || has_short || has_int || long_count > 0 ||
        has_float || has_double) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "invalid C type specifier combination");
    }
    out->kind = BG_TYPE_SCALAR;
    out->scalar = "c-bool";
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
    out->scalar = "c-float";
    return true;
  }
  if (has_double) {
    if (sign != 0 || has_char || has_short || has_int) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "invalid C type specifier combination");
    }
    out->kind = BG_TYPE_SCALAR;
    out->scalar = "c-double";
    return true;
  }
  if (has_char) {
    if (has_short || has_int || long_count > 0) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "invalid C type specifier combination");
    }
    out->kind = BG_TYPE_SCALAR;
    out->scalar = sign == 1 ? "c-schar" : (sign == 2 ? "c-uchar" : "c-char");
    return true;
  }
  if (has_short) {
    if (long_count > 0) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                     "invalid C type specifier combination");
    }
    out->kind = BG_TYPE_SCALAR;
    out->scalar = sign == 2 ? "c-ushort" : "c-short";
    return true;
  }
  if (long_count > 0) {
    out->kind = BG_TYPE_SCALAR;
    if (long_count == 2) {
      out->scalar = sign == 2 ? "c-ullong" : "c-llong";
    } else {
      out->scalar = sign == 2 ? "c-ulong" : "c-long";
    }
    return true;
  }
  if (has_int || sign != 0) {
    out->kind = BG_TYPE_SCALAR;
    out->scalar = sign == 2 ? "c-uint" : "c-int";
    return true;
  }
  return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
                 "invalid C type specifier combination");
}

static bool bg_parse_full_type(bg_parser *p, bool allow_void, bg_type *out) {
  bg_type base;
  bool base_const = false;
  if (!bg_parse_type_spec(p, &base, &base_const)) {
    return false;
  }
  const size_t star_start = p->tok.start;
  size_t stars = 0;
  while (bg_is_punct(&p->tok, '*')) {
    stars += 1u;
    bg_advance(p);
    for (;;) {
      if (bg_tok_is(&p->tok, "const")) {
        bg_advance(p);
        continue;
      }
      if (bg_tok_is(&p->tok, "restrict") ||
          bg_tok_is(&p->tok, "volatile")) {
        return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                       "pointer qualifier '%.*s' is not supported by bindgen",
                       (int)p->tok.len, p->tok.text);
      }
      break;
    }
  }
  if (stars > 1u) {
    const size_t end = p->tok.end > star_start ? p->tok.end : star_start + 1u;
    return bg_fail(p, star_start, end, ANL_DIAG_UNSUPPORTED,
                   "pointer-to-pointer types are not supported by bindgen");
  }
  if (stars == 1u) {
    out->kind = base_const ? BG_TYPE_PTR_CONST : BG_TYPE_PTR;
    out->scalar = base.kind == BG_TYPE_VOID ? "c-void" : base.scalar;
    return true;
  }
  if (bg_is_punct(&p->tok, '(')) {
    return bg_fail(
        p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
        "function pointer and callback types are not supported by bindgen");
  }
  if (base.kind == BG_TYPE_VOID && !allow_void) {
    return bg_fail(
        p, p->tok.start, p->tok.end, ANL_DIAG_TYPE_INVALID,
        "void is only allowed as a function return type or pointer target");
  }
  *out = base;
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
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                     "variadic C functions are not supported by bindgen");
    }
    if (bg_is_punct(&p->tok, '(')) {
      return bg_fail(
          p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
          "function pointer and callback types are not supported by bindgen");
    }
    bg_param param;
    memset(&param, 0, sizeof param);
    if (!bg_parse_full_type(p, false, &param.type)) {
      return false;
    }
    if (bg_is_punct(&p->tok, '(')) {
      return bg_fail(
          p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
          "function pointer and callback types are not supported by bindgen");
    }
    if (bg_is_punct(&p->tok, '[')) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                     "array types are not supported by bindgen");
    }
    if (p->tok.kind == BG_TOK_IDENT) {
      param.raw_name = p->tok.text;
      param.raw_len = p->tok.len;
      param.has_raw = true;
      bg_advance(p);
    }
    if (bg_is_punct(&p->tok, '[')) {
      return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                     "array types are not supported by bindgen");
    }
    if (bg_is_punct(&p->tok, '(')) {
      return bg_fail(
          p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
          "function pointer and callback types are not supported by bindgen");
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
  fn->params = params;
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

static bool bg_parse_declaration(bg_parser *p) {
  while (bg_tok_is(&p->tok, "extern")) {
    bg_advance(p);
  }
  if (bg_tok_is(&p->tok, "typedef")) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                   "typedef declarations are not supported by bindgen");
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
  bg_type ret;
  if (!bg_parse_full_type(p, true, &ret)) {
    return false;
  }
  if (bg_is_punct(&p->tok, '(')) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_UNSUPPORTED,
                   "function pointer declarations are not supported by "
                   "bindgen");
  }
  if (p->tok.kind != BG_TOK_IDENT) {
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected function name");
  }
  const size_t sym_start = p->tok.start;
  const size_t sym_end = p->tok.end;
  const char *sym_text = p->tok.text;
  const size_t sym_len = p->tok.len;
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
  bg_advance(p);
  if (!bg_is_punct(&p->tok, '(')) {
    if (bg_is_punct(&p->tok, ';') || bg_is_punct(&p->tok, ',') ||
        bg_is_punct(&p->tok, '[')) {
      return bg_fail(p, sym_start, sym_end, ANL_DIAG_UNSUPPORTED,
                     "global variable declarations are not supported by "
                     "bindgen");
    }
    return bg_fail(p, p->tok.start, p->tok.end, ANL_DIAG_FORMAT,
                   "expected '(' after function name");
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

static bool bg_append_type(anl_buf *out, bg_type type) {
  const char *name = type.scalar != NULL ? type.scalar : "c-void";
  if (type.kind == BG_TYPE_SCALAR || type.kind == BG_TYPE_VOID) {
    return bg_append_str(out, name);
  }
  const char *head = type.kind == BG_TYPE_PTR_CONST ? "(ptr-const "
                                                     : "(ptr ";
  return bg_append_str(out, head) && bg_append_str(out, name) &&
         anl_buf_append_byte(out, (unsigned char)')');
}

static bool bg_emit_fn(anl_buf *out, const bg_fn *fn) {
  if (!bg_append_str(out, "    (fn ") || !bg_append_str(out, fn->symbol) ||
      !bg_append_str(out, "\n      (symbol ") ||
      !bg_append_quoted(out, fn->symbol) || !bg_append_str(out, ")\n      (params")) {
    return false;
  }
  for (size_t i = 0; i < fn->param_count; ++i) {
    const bg_param *param = &fn->params[i];
    if (!anl_buf_append_byte(out, (unsigned char)' ') ||
        !anl_buf_append_byte(out, (unsigned char)'(') ||
        !bg_append_str(out, param->name) ||
        !anl_buf_append_byte(out, (unsigned char)' ') ||
        !bg_append_type(out, param->type) ||
        !anl_buf_append_byte(out, (unsigned char)')')) {
      return false;
    }
  }
  return anl_buf_append_byte(out, (unsigned char)')') &&
         bg_append_str(out, "\n      (ret ") &&
         bg_append_type(out, fn->ret) &&
         bg_append_str(out, ")\n      (effects unknown)\n      (unwind none))\n");
}

static int bg_fn_cmp(const void *a, const void *b) {
  const bg_fn *fa = (const bg_fn *)a;
  const bg_fn *fb = (const bg_fn *)b;
  return strcmp(fa->symbol, fb->symbol);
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
  if (!bg_append_str(out, ")\n  (functions\n")) {
    p->oom = true;
    return false;
  }
  qsort(p->fns, p->fn_count, sizeof(bg_fn), bg_fn_cmp);
  for (size_t i = 0; i < p->fn_count; ++i) {
    if (!bg_emit_fn(out, &p->fns[i])) {
      p->oom = true;
      return false;
    }
  }
  if (!bg_append_str(out, "  )\n)\n")) {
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
  p.pos = 0;
  p.diags = diags;
  if (!bg_validate_options(&p, options)) {
    return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  p.tok = bg_lex(&p);
  while (!p.failed && p.tok.kind != BG_TOK_EOF) {
    if (!bg_parse_declaration(&p)) {
      return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    }
  }
  if (p.failed) {
    return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  if (p.fn_count == 0u) {
    bg_fail(&p, 0, length, ANL_DIAG_E_FFI_ABI,
            "header declares no functions; cannot generate a binding");
    return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  if (!bg_emit(&p, options, out)) {
    return ANL_ERR_OOM;
  }
  return ANL_OK;
}
