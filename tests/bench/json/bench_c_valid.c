/* In-process C hand-written JSON validator benchmark. Usage:
 *   bench_c_valid <file> [iters] [warmup] [rounds]
 * Prints one monotonic ns line per round, then ok and bytes.
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <time.h>

typedef struct { const char *s; size_t n; size_t i; int depth; } P;
static void ws(P *p) {
  while (p->i < p->n && (p->s[p->i] == ' ' || p->s[p->i] == '\n' ||
                         p->s[p->i] == '\r' || p->s[p->i] == '\t')) p->i++;
}
static bool hexc(char c) { return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F'); }
static bool str(P *p) {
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
static bool val(P *p);
static bool arr(P *p) {
  p->i++; ws(p);
  if (p->i < p->n && p->s[p->i] == ']') { p->i++; return true; }
  for (;;) {
    if (!val(p)) return false;
    ws(p);
    if (p->i >= p->n) return false;
    char c = p->s[p->i++];
    if (c == ']') return true;
    if (c != ',') return false;
    ws(p);
  }
}
static bool obj(P *p) {
  p->i++; ws(p);
  if (p->i < p->n && p->s[p->i] == '}') { p->i++; return true; }
  for (;;) {
    if (p->i >= p->n || p->s[p->i] != '"' || !str(p)) return false;
    ws(p);
    if (p->i >= p->n || p->s[p->i++] != ':') return false;
    ws(p);
    if (!val(p)) return false;
    ws(p);
    if (p->i >= p->n) return false;
    char c = p->s[p->i++];
    if (c == '}') return true;
    if (c != ',') return false;
    ws(p);
  }
}
static bool num(P *p) {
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
static bool lit(P *p, const char *l) {
  size_t k = strlen(l);
  if (p->i + k > p->n || memcmp(p->s + p->i, l, k) != 0) return false;
  p->i += k;
  return true;
}
static bool val(P *p) {
  if (p->depth++ > 256) return false;
  ws(p);
  if (p->i >= p->n) { p->depth--; return false; }
  char c = p->s[p->i];
  bool ok = false;
  if (c == '"') ok = str(p);
  else if (c == '{') ok = obj(p);
  else if (c == '[') ok = arr(p);
  else if (c == '-' || (c >= '0' && c <= '9')) ok = num(p);
  else if (c == 't') ok = lit(p, "true");
  else if (c == 'f') ok = lit(p, "false");
  else if (c == 'n') ok = lit(p, "null");
  p->depth--;
  return ok;
}
static bool json_valid(const char *s, size_t n) {
  P p = { s, n, 0, 0 };
  ws(&p);
  if (!val(&p)) return false;
  ws(&p);
  return p.i == p.n;
}

static uint64_t now_ns(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

int main(int argc, char **argv) {
  if (argc < 2) return 2;
  uint64_t iters = argc > 2 ? strtoull(argv[2], NULL, 10) : 1000;
  uint64_t warm = argc > 3 ? strtoull(argv[3], NULL, 10) : 50;
  uint64_t rounds = argc > 4 ? strtoull(argv[4], NULL, 10) : 5;
  FILE *f = fopen(argv[1], "rb");
  if (!f) return 3;
  if (fseek(f, 0, SEEK_END) != 0) return 4;
  long sz = ftell(f);
  if (sz < 0) return 4;
  if (fseek(f, 0, SEEK_SET) != 0) return 4;
  char *buf = (char *)malloc((size_t)sz);
  if (!buf) return 5;
  if (fread(buf, 1, (size_t)sz, f) != (size_t)sz) return 6;
  fclose(f);
  uint64_t ok = 0;
  for (uint64_t i = 0; i < warm; ++i) if (json_valid(buf, (size_t)sz)) ok++;
  for (uint64_t r = 0; r < rounds; ++r) {
    ok = 0;
    uint64_t t0 = now_ns();
    for (uint64_t i = 0; i < iters; ++i) {
      if (json_valid(buf, (size_t)sz)) ok++;
    }
    uint64_t t1 = now_ns();
    printf("%llu\n", (unsigned long long)(t1 - t0));
  }
  printf("%llu\n%ld\n", (unsigned long long)ok, sz);
  free(buf);
  return 0;
}
