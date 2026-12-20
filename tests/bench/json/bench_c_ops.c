/* Hand-written equivalent C controls for std.json formatting/escaping ops.
 * Byte-for-byte mirrors std.json minify_or/pretty_or(indent=2)/escape/quote/
 * unescape_or (including the strict validator run by minify_or/pretty_or).
 * Usage:
 *   bench_c_ops <op> <file> [iters] [warmup] [rounds] [emit]
 * op = minify | pretty | escape | quote | unescape
 * Prints one monotonic ns line per round then a checksum line, or with
 * 'emit' prints the transformed result followed by a newline.
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <time.h>

typedef struct { unsigned char *p; size_t n, cap; } Buf;
static void binit(Buf *b, size_t cap) {
  b->p = (unsigned char *)malloc(cap ? cap : 1);
  b->n = 0; b->cap = cap ? cap : 1;
}
static void breserve(Buf *b, size_t need) {
  if (need <= b->cap) return;
  size_t cap = b->cap;
  while (cap < need) cap *= 2;
  b->p = (unsigned char *)realloc(b->p, cap);
  b->cap = cap;
}
static void bputc(Buf *b, unsigned char c) {
  breserve(b, b->n + 1);
  b->p[b->n++] = c;
}
static void bput(Buf *b, const unsigned char *s, size_t n) {
  breserve(b, b->n + n);
  memcpy(b->p + b->n, s, n);
  b->n += n;
}

/* Validator matching the strict subset used by minify_or/pretty_or. */
typedef struct { const char *s; size_t n, i; int depth; } P;
static void ws(P *p) {
  while (p->i < p->n && (p->s[p->i] == ' ' || p->s[p->i] == '\n' ||
                         p->s[p->i] == '\r' || p->s[p->i] == '\t')) p->i++;
}
static bool hexc(char c) { return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F'); }
static bool vstr(P *p) {
  if (p->i >= p->n || p->s[p->i++] != '"') return false;
  while (p->i < p->n) {
    unsigned char c = (unsigned char)p->s[p->i++];
    if (c == '"') return true;
    if (c < 0x20) return false;
    if (c == '\\') {
      if (p->i >= p->n) return false;
      char e = p->s[p->i++];
      if (e == 'u') {
        for (int k = 0; k < 4; k++) if (p->i >= p->n || !hexc(p->s[p->i++])) return false;
      } else if (!strchr("\"\\/bfnrt", e)) return false;
    }
  }
  return false;
}
static bool vval(P *p);
static bool varr(P *p) {
  p->i++; ws(p);
  if (p->i < p->n && p->s[p->i] == ']') { p->i++; return true; }
  for (;;) {
    if (!vval(p)) return false;
    ws(p);
    if (p->i >= p->n) return false;
    char c = p->s[p->i++];
    if (c == ']') return true;
    if (c != ',') return false;
    ws(p);
  }
}
static bool vobj(P *p) {
  p->i++; ws(p);
  if (p->i < p->n && p->s[p->i] == '}') { p->i++; return true; }
  for (;;) {
    if (p->i >= p->n || p->s[p->i] != '"' || !vstr(p)) return false;
    ws(p);
    if (p->i >= p->n || p->s[p->i++] != ':') return false;
    ws(p);
    if (!vval(p)) return false;
    ws(p);
    if (p->i >= p->n) return false;
    char c = p->s[p->i++];
    if (c == '}') return true;
    if (c != ',') return false;
    ws(p);
  }
}
static bool vnum(P *p) {
  if (p->i < p->n && p->s[p->i] == '-') p->i++;
  if (p->i >= p->n) return false;
  if (p->s[p->i] == '0') {
    p->i++;
    if (p->i < p->n && p->s[p->i] >= '0' && p->s[p->i] <= '9') return false;
  } else if (p->s[p->i] >= '1' && p->s[p->i] <= '9') {
    while (p->i < p->n && p->s[p->i] >= '0' && p->s[p->i] <= '9') p->i++;
  } else return false;
  if (p->i < p->n && p->s[p->i] == '.') {
    p->i++;
    if (p->i >= p->n || p->s[p->i] < '0' || p->s[p->i] > '9') return false;
    while (p->i < p->n && p->s[p->i] >= '0' && p->s[p->i] <= '9') p->i++;
  }
  if (p->i < p->n && (p->s[p->i] == 'e' || p->s[p->i] == 'E')) {
    p->i++;
    if (p->i < p->n && (p->s[p->i] == '+' || p->s[p->i] == '-')) p->i++;
    if (p->i >= p->n || p->s[p->i] < '0' || p->s[p->i] > '9') return false;
    while (p->i < p->n && p->s[p->i] >= '0' && p->s[p->i] <= '9') p->i++;
  }
  return true;
}
static bool vlit(P *p, const char *l) {
  size_t k = strlen(l);
  if (p->i + k > p->n || memcmp(p->s + p->i, l, k) != 0) return false;
  p->i += k;
  return true;
}
static bool vval(P *p) {
  if (p->depth++ > 256) return false;
  ws(p);
  if (p->i >= p->n) { p->depth--; return false; }
  char c = p->s[p->i];
  bool ok = false;
  if (c == '"') ok = vstr(p);
  else if (c == '{') ok = vobj(p);
  else if (c == '[') ok = varr(p);
  else if (c == '-' || (c >= '0' && c <= '9')) ok = vnum(p);
  else if (c == 't') ok = vlit(p, "true");
  else if (c == 'f') ok = vlit(p, "false");
  else if (c == 'n') ok = vlit(p, "null");
  p->depth--;
  return ok;
}
static bool validate(const unsigned char *s, size_t n) {
  P p = { (const char *)s, n, 0, 0 };
  ws(&p);
  if (!vval(&p)) return false;
  ws(&p);
  return p.i == p.n;
}

static bool is_ws(unsigned char b) { return b == 32 || b == 9 || b == 10 || b == 13; }

static void minify(const unsigned char *s, size_t n, Buf *out) {
  if (!validate(s, n)) { bput(out, (const unsigned char *)"FALLBACK", 8); return; }
  bool in_str = false, esc = false;
  for (size_t i = 0; i < n; ++i) {
    unsigned char b = s[i];
    if (in_str) {
      bputc(out, b);
      if (esc) esc = false;
      else if (b == '\\') esc = true;
      else if (b == '"') in_str = false;
    } else if (!is_ws(b)) {
      bputc(out, b);
      if (b == '"') in_str = true;
    }
  }
}

static void pretty(const unsigned char *s, size_t n, size_t width, Buf *out) {
  if (!validate(s, n)) { bput(out, (const unsigned char *)"FALLBACK", 8); return; }
  bool in_str = false, esc = false;
  size_t depth = 0;
  for (size_t i = 0; i < n;) {
    unsigned char b = s[i];
    if (in_str) {
      bputc(out, b);
      if (esc) esc = false;
      else if (b == '\\') esc = true;
      else if (b == '"') in_str = false;
      i++;
    } else if (b == '"') {
      in_str = true; bputc(out, '"'); i++;
    } else if (is_ws(b)) {
      i++;
    } else if (b == '{') {
      size_t j = i + 1;
      while (j < n && is_ws(s[j])) j++;
      if (j < n && s[j] == '}') { bputc(out, '{'); bputc(out, '}'); i = j + 1; }
      else {
        bputc(out, '{'); depth++;
        bputc(out, '\n');
        for (size_t k = 0; k < depth * width; ++k) bputc(out, ' ');
        i++;
      }
    } else if (b == '[') {
      size_t j = i + 1;
      while (j < n && is_ws(s[j])) j++;
      if (j < n && s[j] == ']') { bputc(out, '['); bputc(out, ']'); i = j + 1; }
      else {
        bputc(out, '['); depth++;
        bputc(out, '\n');
        for (size_t k = 0; k < depth * width; ++k) bputc(out, ' ');
        i++;
      }
    } else if (b == '}') {
      if (depth > 0) depth--;
      bputc(out, '\n');
      for (size_t k = 0; k < depth * width; ++k) bputc(out, ' ');
      bputc(out, '}'); i++;
    } else if (b == ']') {
      if (depth > 0) depth--;
      bputc(out, '\n');
      for (size_t k = 0; k < depth * width; ++k) bputc(out, ' ');
      bputc(out, ']'); i++;
    } else if (b == ',') {
      bputc(out, ',');
      bputc(out, '\n');
      for (size_t k = 0; k < depth * width; ++k) bputc(out, ' ');
      i++;
    } else if (b == ':') {
      bputc(out, ':'); bputc(out, ' '); i++;
    } else {
      bputc(out, b); i++;
    }
  }
}

static unsigned char hex_digit(unsigned n) {
  return (unsigned char)(n < 10 ? 48 + n : 87 + n);
}

static void escape_buf(const unsigned char *s, size_t n, Buf *out) {
  for (size_t i = 0; i < n; ++i) {
    unsigned char b = s[i];
    if (b == 34) { bputc(out, '\\'); bputc(out, '"'); }
    else if (b == 92) { bputc(out, '\\'); bputc(out, '\\'); }
    else if (b == 10) { bputc(out, '\\'); bputc(out, 'n'); }
    else if (b == 13) { bputc(out, '\\'); bputc(out, 'r'); }
    else if (b == 9) { bputc(out, '\\'); bputc(out, 't'); }
    else if (b == 8) { bputc(out, '\\'); bputc(out, 'b'); }
    else if (b == 12) { bputc(out, '\\'); bputc(out, 'f'); }
    else if (b < 32) {
      bputc(out, '\\'); bputc(out, 'u'); bputc(out, '0'); bputc(out, '0');
      bputc(out, hex_digit(b >> 4)); bputc(out, hex_digit(b & 15));
    } else if (b != 34 && b != 92) {
      bputc(out, b);
    }
  }
}

static void quote_buf(const unsigned char *s, size_t n, Buf *out) {
  bputc(out, '"');
  escape_buf(s, n, out);
  bputc(out, '"');
}

static int hex_value(unsigned char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;
}
static long read_hex4(const unsigned char *s, size_t n, size_t pos) {
  if (pos + 4 > n) return -1;
  unsigned long v = 0;
  for (size_t k = 0; k < 4; ++k) {
    int d = hex_value(s[pos + k]);
    if (d < 0) return -1;
    v = (v << 4) | (unsigned long)d;
  }
  return (long)v;
}
static void emit_utf8(Buf *out, unsigned cp) {
  if (cp < 128) bputc(out, (unsigned char)cp);
  else if (cp < 2048) {
    bputc(out, (unsigned char)(192 + (cp >> 6)));
    bputc(out, (unsigned char)(128 + (cp & 63)));
  } else if (cp < 65536) {
    bputc(out, (unsigned char)(224 + (cp >> 12)));
    bputc(out, (unsigned char)(128 + ((cp >> 6) & 63)));
    bputc(out, (unsigned char)(128 + (cp & 63)));
  } else {
    bputc(out, (unsigned char)(240 + (cp >> 18)));
    bputc(out, (unsigned char)(128 + ((cp >> 12) & 63)));
    bputc(out, (unsigned char)(128 + ((cp >> 6) & 63)));
    bputc(out, (unsigned char)(128 + (cp & 63)));
  }
}

static bool unescape(const unsigned char *s, size_t n, Buf *out) {
  if (n == 0) return true;
  size_t i = 0;
  while (i < n) {
    unsigned char b = s[i];
    if (b == 92) {
      if (i + 1 >= n) return false;
      unsigned char e = s[i + 1];
      if (e == 34) { bputc(out, 34); i += 2; }
      else if (e == 92) { bputc(out, 92); i += 2; }
      else if (e == 47) { bputc(out, 47); i += 2; }
      else if (e == 98) { bputc(out, 8); i += 2; }
      else if (e == 102) { bputc(out, 12); i += 2; }
      else if (e == 110) { bputc(out, 10); i += 2; }
      else if (e == 114) { bputc(out, 13); i += 2; }
      else if (e == 116) { bputc(out, 9); i += 2; }
      else if (e == 117) {
        long cu = read_hex4(s, n, i + 2);
        if (cu < 0) return false;
        if (cu >= 55296 && cu <= 56319) {
          if (i + 12 > n) return false;
          if (s[i + 6] != 92 || s[i + 7] != 117) return false;
          long lo = read_hex4(s, n, i + 8);
          if (lo < 56320 || lo > 57343) return false;
          unsigned cp = (unsigned)(65536 + (((unsigned long)(cu - 55296) << 10) |
                          (unsigned long)(lo - 56320)));
          emit_utf8(out, cp);
          i += 12;
        } else {
          if (cu >= 56320 && cu <= 57343) return false;
          emit_utf8(out, (unsigned)cu);
          i += 6;
        }
      } else return false;
    } else {
      if (b < 32) return false;
      bputc(out, b);
      i++;
    }
  }
  return true;
}

static void unescape_or(const unsigned char *s, size_t n, Buf *out) {
  if (!unescape(s, n, out)) {
    out->n = 0;
    bput(out, (const unsigned char *)"FALLBACK", 8);
  }
}

static void apply_op(const char *op, const unsigned char *s, size_t n, Buf *out) {
  if (strcmp(op, "minify") == 0) minify(s, n, out);
  else if (strcmp(op, "pretty") == 0) pretty(s, n, 2, out);
  else if (strcmp(op, "escape") == 0) escape_buf(s, n, out);
  else if (strcmp(op, "quote") == 0) quote_buf(s, n, out);
  else if (strcmp(op, "unescape") == 0) unescape_or(s, n, out);
  else bput(out, (const unsigned char *)"FALLBACK", 8);
}

static uint64_t now_ns(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

int main(int argc, char **argv) {
  if (argc < 3) return 2;
  const char *op = argv[1];
  const char *path = argv[2];
  uint64_t iters = argc > 3 ? strtoull(argv[3], NULL, 10) : 1000;
  uint64_t warm = argc > 4 ? strtoull(argv[4], NULL, 10) : 20;
  uint64_t rounds = argc > 5 ? strtoull(argv[5], NULL, 10) : 5;
  const char *emit = argc > 6 ? argv[6] : "";
  FILE *f = fopen(path, "rb");
  if (!f) return 3;
  if (fseek(f, 0, SEEK_END) != 0) return 4;
  long sz = ftell(f);
  if (sz < 0) return 4;
  if (fseek(f, 0, SEEK_SET) != 0) return 4;
  unsigned char *buf = (unsigned char *)malloc((size_t)sz);
  if (!buf) return 5;
  if (fread(buf, 1, (size_t)sz, f) != (size_t)sz) return 6;
  fclose(f);
  Buf out;
  binit(&out, (size_t)sz + 64);
  if (strcmp(emit, "emit") == 0) {
    apply_op(op, buf, (size_t)sz, &out);
    fwrite(out.p, 1, out.n, stdout);
    fputc('\n', stdout);
    free(out.p); free(buf);
    return 0;
  }
  uint64_t chk = 0;
  for (uint64_t i = 0; i < warm; ++i) {
    out.n = 0;
    apply_op(op, buf, (size_t)sz, &out);
    chk += out.n;
  }
  for (uint64_t r = 0; r < rounds; ++r) {
    chk = 0;
    uint64_t t0 = now_ns();
    for (uint64_t j = 0; j < iters; ++j) {
      out.n = 0;
      apply_op(op, buf, (size_t)sz, &out);
      chk += out.n;
    }
    uint64_t t1 = now_ns();
    printf("%llu\n", (unsigned long long)(t1 - t0));
  }
  printf("%llu\n", (unsigned long long)chk);
  free(out.p);
  free(buf);
  return 0;
}
