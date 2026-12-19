#include "anlangc/sexpr.h"
#include "anlangc/buf.h"
#include "anlangc/checked.h"

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define UV_SEXPR_MAX_DEPTH ((size_t)256)

typedef struct uv_sexpr_parser {
  uv_arena *arena;
  const char *source;
  size_t length;
  size_t pos;
  uv_diag_list *diags;
  bool failed;
  bool oom;
  bool comments;
} uv_sexpr_parser;

static bool parser_fail(uv_sexpr_parser *p, size_t start, size_t end,
                        const char *message) {
  if (!p->failed && p->diags != NULL) {
    uv_diag diag = {.code = UV_DIAG_FORMAT,
                    .rule = "FORMAT",
                    .node = (size_t)-1,
                    .span = {.start = start, .end = end},
                    .message = message};
    if (!uv_diag_list_push(p->diags, diag)) {
      p->oom = true;
    }
  }
  p->failed = true;
  return false;
}

static void parser_oom(uv_sexpr_parser *p) {
  p->oom = true;
  p->failed = true;
}

static bool is_space(unsigned char c) {
  return c == ' ' || c == '\t' || c == '\r' || c == '\n';
}

static bool is_atom_char(unsigned char c) {
  return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
         (c >= '0' && c <= '9') || c == '_' || c == '%' || c == '$' ||
         c == '@' || c == '!' || c == '.' || c == '+' || c == '-';
}

static bool skip_space(uv_sexpr_parser *p) {
  for (;;) {
    while (p->pos < p->length &&
           is_space((unsigned char)p->source[p->pos])) p->pos += 1;
    if (!p->comments || p->pos >= p->length) return true;
    if (p->source[p->pos] == ';') {
      while (p->pos < p->length && p->source[p->pos] != '\n') p->pos += 1;
      continue;
    }
    if (p->source[p->pos] == '#' && p->pos + 1u < p->length &&
        p->source[p->pos + 1u] == '|') {
      size_t start = p->pos;
      p->pos += 2u;
      int depth = 1;
      while (p->pos < p->length && depth > 0) {
        if (p->source[p->pos] == '#' && p->pos + 1u < p->length &&
            p->source[p->pos + 1u] == '|') { depth += 1; p->pos += 2u; }
        else if (p->source[p->pos] == '|' && p->pos + 1u < p->length &&
                 p->source[p->pos + 1u] == '#') { depth -= 1; p->pos += 2u; }
        else p->pos += 1;
      }
      if (depth != 0) { parser_fail(p, start, p->pos, "unterminated block comment"); return false; }
      continue;
    }
    return true;
  }
}

static uv_sexpr *new_node(uv_sexpr_parser *p, uv_sexpr_kind kind,
                          size_t start, size_t end) {
  uv_sexpr *node =
      (uv_sexpr *)uv_arena_alloc(p->arena, sizeof(uv_sexpr), _Alignof(uv_sexpr));
  if (node == NULL) {
    parser_oom(p);
    return NULL;
  }
  node->kind = kind;
  node->span.start = start;
  node->span.end = end;
  node->as.atom.data = NULL;
  node->as.atom.len = 0;
  return node;
}

static uv_sexpr *parse_expr(uv_sexpr_parser *p, size_t depth);

static uv_sexpr *parse_atom(uv_sexpr_parser *p) {
  const size_t start = p->pos;
  while (p->pos < p->length &&
         is_atom_char((unsigned char)p->source[p->pos])) {
    p->pos += 1;
  }
  uv_sexpr *node = new_node(p, UV_SEXPR_ATOM, start, p->pos);
  if (node == NULL) {
    return NULL;
  }
  node->as.atom.data = p->source + start;
  node->as.atom.len = p->pos - start;
  return node;
}

static int hex_value(unsigned char c) {
  if (c >= '0' && c <= '9') {
    return (int)(c - '0');
  }
  if (c >= 'a' && c <= 'f') {
    return (int)(c - 'a') + 10;
  }
  if (c >= 'A' && c <= 'F') {
    return (int)(c - 'A') + 10;
  }
  return -1;
}

static bool append_byte(uv_sexpr_parser *p, uv_buf *out, unsigned char byte) {
  if (!uv_buf_append_byte(out, byte)) {
    parser_oom(p);
    return false;
  }
  return true;
}

static bool parse_unicode_escape(uv_sexpr_parser *p, uv_buf *out,
                                 size_t escape_start) {
  if (p->pos >= p->length || p->source[p->pos] != '{') {
    return parser_fail(p, escape_start, p->pos, "expected '{' after \\u");
  }
  p->pos += 1;

  uint32_t code_point = 0;
  size_t digits = 0;
  while (p->pos < p->length && p->source[p->pos] != '}') {
    int digit = hex_value((unsigned char)p->source[p->pos]);
    if (digit < 0 || digits == 6) {
      return parser_fail(p, escape_start, p->pos + 1,
                         "invalid unicode escape");
    }
    code_point = (code_point << 4) | (uint32_t)digit;
    p->pos += 1;
    digits += 1;
  }
  if (p->pos >= p->length || digits == 0) {
    return parser_fail(p, escape_start, p->pos, "unterminated unicode escape");
  }
  p->pos += 1;

  if (code_point > 0x10FFFFu ||
      (code_point >= 0xD800u && code_point <= 0xDFFFu)) {
    return parser_fail(p, escape_start, p->pos, "invalid unicode scalar value");
  }

  if (code_point <= 0x7Fu) {
    return append_byte(p, out, (unsigned char)code_point);
  }
  if (code_point <= 0x7FFu) {
    unsigned char b0 = (unsigned char)(0xC0u | (code_point >> 6));
    unsigned char b1 = (unsigned char)(0x80u | (code_point & 0x3Fu));
    return append_byte(p, out, b0) && append_byte(p, out, b1);
  }
  if (code_point <= 0xFFFFu) {
    unsigned char b0 = (unsigned char)(0xE0u | (code_point >> 12));
    unsigned char b1 = (unsigned char)(0x80u | ((code_point >> 6) & 0x3Fu));
    unsigned char b2 = (unsigned char)(0x80u | (code_point & 0x3Fu));
    return append_byte(p, out, b0) && append_byte(p, out, b1) &&
           append_byte(p, out, b2);
  }

  unsigned char b0 = (unsigned char)(0xF0u | (code_point >> 18));
  unsigned char b1 = (unsigned char)(0x80u | ((code_point >> 12) & 0x3Fu));
  unsigned char b2 = (unsigned char)(0x80u | ((code_point >> 6) & 0x3Fu));
  unsigned char b3 = (unsigned char)(0x80u | (code_point & 0x3Fu));
  return append_byte(p, out, b0) && append_byte(p, out, b1) &&
         append_byte(p, out, b2) && append_byte(p, out, b3);
}

static uv_sexpr *parse_string(uv_sexpr_parser *p) {
  const size_t start = p->pos;
  p->pos += 1; /* opening quote */

  uv_buf decoded;
  uv_buf_init(&decoded);
  bool closed = false;

  while (p->pos < p->length) {
    unsigned char c = (unsigned char)p->source[p->pos];
    if (c == '"') {
      p->pos += 1;
      closed = true;
      break;
    }
    if (c < 0x20u) {
      uv_buf_free(&decoded);
      parser_fail(p, p->pos, p->pos + 1, "control character in string");
      return NULL;
    }
    if (c != '\\') {
      if (!append_byte(p, &decoded, c)) {
        uv_buf_free(&decoded);
        return NULL;
      }
      p->pos += 1;
      continue;
    }

    const size_t escape_start = p->pos;
    p->pos += 1;
    if (p->pos >= p->length) {
      uv_buf_free(&decoded);
      parser_fail(p, escape_start, p->length, "unterminated escape");
      return NULL;
    }
    unsigned char escaped = (unsigned char)p->source[p->pos];
    p->pos += 1;
    unsigned char value = 0;
    bool simple = true;
    switch (escaped) {
      case '"':
        value = '"';
        break;
      case '\\':
        value = '\\';
        break;
      case 'n':
        value = '\n';
        break;
      case 'r':
        value = '\r';
        break;
      case 't':
        value = '\t';
        break;
      case 'u':
        simple = false;
        if (!parse_unicode_escape(p, &decoded, escape_start)) {
          uv_buf_free(&decoded);
          return NULL;
        }
        break;
      default:
        uv_buf_free(&decoded);
        parser_fail(p, escape_start, p->pos, "unsupported string escape");
        return NULL;
    }
    if (simple && !append_byte(p, &decoded, value)) {
      uv_buf_free(&decoded);
      return NULL;
    }
  }

  if (!closed) {
    uv_buf_free(&decoded);
    parser_fail(p, start, p->length, "unterminated string");
    return NULL;
  }

  size_t bytes = 0;
  if (!uv_size_add(decoded.len, 1, &bytes)) {
    uv_buf_free(&decoded);
    parser_oom(p);
    return NULL;
  }
  char *text = (char *)uv_arena_alloc(p->arena, bytes, 1);
  if (text == NULL) {
    uv_buf_free(&decoded);
    parser_oom(p);
    return NULL;
  }
  if (decoded.len > 0) {
    memcpy(text, decoded.data, decoded.len);
  }
  text[decoded.len] = '\0';

  uv_sexpr *node = new_node(p, UV_SEXPR_STRING, start, p->pos);
  if (node == NULL) {
    uv_buf_free(&decoded);
    return NULL;
  }
  node->as.string.data = text;
  node->as.string.len = decoded.len;
  uv_buf_free(&decoded);
  return node;
}

static uv_sexpr *parse_list(uv_sexpr_parser *p, size_t depth) {
  const size_t start = p->pos;
  p->pos += 1; /* '(' */

  uv_buf children;
  uv_buf_init(&children);

  for (;;) {
    if (!skip_space(p)) { uv_buf_free(&children); return NULL; }
    if (p->pos >= p->length) {
      uv_buf_free(&children);
      parser_fail(p, start, p->length, "unterminated list");
      return NULL;
    }
    if (p->source[p->pos] == ')') {
      p->pos += 1;
      break;
    }
    uv_sexpr *child = parse_expr(p, depth + 1);
    if (child == NULL) {
      uv_buf_free(&children);
      return NULL;
    }
    if (!uv_buf_append(&children, &child, sizeof child)) {
      uv_buf_free(&children);
      parser_oom(p);
      return NULL;
    }
  }

  const size_t count = children.len / sizeof(uv_sexpr *);
  uv_sexpr **items = NULL;
  if (count > 0) {
    size_t bytes = 0;
    if (!uv_size_mul(count, sizeof(uv_sexpr *), &bytes)) {
      uv_buf_free(&children);
      parser_oom(p);
      return NULL;
    }
    items = (uv_sexpr **)uv_arena_alloc(p->arena, bytes,
                                        _Alignof(uv_sexpr *));
    if (items == NULL) {
      uv_buf_free(&children);
      parser_oom(p);
      return NULL;
    }
    memcpy(items, children.data, bytes);
  }
  uv_buf_free(&children);

  uv_sexpr *node = new_node(p, UV_SEXPR_LIST, start, p->pos);
  if (node == NULL) {
    return NULL;
  }
  node->as.list.items = items;
  node->as.list.len = count;
  return node;
}

static uv_sexpr *parse_expr(uv_sexpr_parser *p, size_t depth) {
  if (!skip_space(p)) return NULL;
  if (depth > UV_SEXPR_MAX_DEPTH) {
    parser_fail(p, p->pos, p->pos, "S-expression nesting is too deep");
    return NULL;
  }
  if (p->pos >= p->length) {
    parser_fail(p, p->pos, p->pos, "unexpected end of input");
    return NULL;
  }

  unsigned char c = (unsigned char)p->source[p->pos];
  if (c == '(') {
    return parse_list(p, depth);
  }
  if (c == ')') {
    parser_fail(p, p->pos, p->pos + 1, "unexpected ')'");
    return NULL;
  }
  if (c == '"') {
    return parse_string(p);
  }
  if (c == ';') {
    parser_fail(p, p->pos, p->pos + 1, "comments are not supported");
    return NULL;
  }
  if (!is_atom_char(c)) {
    parser_fail(p, p->pos, p->pos + 1, "invalid character");
    return NULL;
  }
  return parse_atom(p);
}

static uv_status sexpr_parse_impl(uv_arena *arena, const char *source,
                                  size_t length, bool comments,
                                  uv_sexpr **out, uv_diag_list *diags) {
  if (arena == NULL || source == NULL || out == NULL) {
    return UV_ERR_INVALID_ARGUMENT;
  }
  *out = NULL;
  uv_sexpr_parser parser;
  parser.arena = arena;
  parser.source = source;
  parser.length = length;
  parser.pos = 0;
  parser.diags = diags;
  parser.failed = false;
  parser.oom = false;
  parser.comments = comments;

  uv_sexpr *root = parse_expr(&parser, 0);
  if (root == NULL) {
    return parser.oom ? UV_ERR_OOM : UV_ERR_FORMAT;
  }

  if (!skip_space(&parser)) return parser.oom ? UV_ERR_OOM : UV_ERR_FORMAT;
  if (parser.pos != parser.length) {
    parser_fail(&parser, parser.pos, parser.pos + 1,
                "trailing data after top-level form");
    return parser.oom ? UV_ERR_OOM : UV_ERR_FORMAT;
  }

  *out = root;
  return UV_OK;
}

uv_status uv_sexpr_parse(uv_arena *arena, const char *source, size_t length,
                        uv_sexpr **out, uv_diag_list *diags) {
  return sexpr_parse_impl(arena, source, length, false, out, diags);
}

uv_status uv_sexpr_parse_comments(uv_arena *arena, const char *source,
                                  size_t length, uv_sexpr **out,
                                  uv_diag_list *diags) {
  return sexpr_parse_impl(arena, source, length, true, out, diags);
}
