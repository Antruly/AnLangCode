/* In-process yyjson query benchmark matching the AnLang mixed path queries:
 *   /items/123/id, /items/7/name, /items/11/active, /items/42/score,
 *   /items length, /meta/ok type
 * Usage: bench_yyjson_query <file> [iters] [warmup] [rounds]
 * Prints one monotonic ns line per round, then the checksum line.
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include "yyjson.h"

static uint64_t now_ns(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

int main(int argc, char **argv) {
  if (argc < 2) return 2;
  uint64_t iters = argc > 2 ? strtoull(argv[2], NULL, 10) : 100000;
  uint64_t warm = argc > 3 ? strtoull(argv[3], NULL, 10) : 100;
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
  yyjson_doc *doc = yyjson_read(buf, (size_t)sz, 0);
  if (!doc) { free(buf); return 7; }
  yyjson_val *root = yyjson_doc_get_root(doc);
  yyjson_val *items = yyjson_obj_get(root, "items");
  yyjson_val *meta = yyjson_obj_get(root, "meta");
  if (!items || !yyjson_is_arr(items) || !meta || !yyjson_is_obj(meta)) { free(buf); return 8; }
  yyjson_val *i123 = yyjson_arr_get(items, 123);
  yyjson_val *i7 = yyjson_arr_get(items, 7);
  yyjson_val *i11 = yyjson_arr_get(items, 11);
  yyjson_val *i42 = yyjson_arr_get(items, 42);
  yyjson_val *v_id = i123 ? yyjson_obj_get(i123, "id") : NULL;
  yyjson_val *v_name = i7 ? yyjson_obj_get(i7, "name") : NULL;
  yyjson_val *v_active = i11 ? yyjson_obj_get(i11, "active") : NULL;
  yyjson_val *v_score = i42 ? yyjson_obj_get(i42, "score") : NULL;
  yyjson_val *v_meta_ok = yyjson_obj_get(meta, "ok");

  uint64_t chk = 0;
  for (uint64_t w = 0; w < warm; ++w) {
    uint64_t q1 = v_id && yyjson_is_uint(v_id) ? yyjson_get_uint(v_id) : 0;
    const char *ns = v_name && yyjson_is_str(v_name) ? yyjson_get_str(v_name) : "x";
    uint64_t q2 = strlen(ns);
    uint64_t q3 = v_active && yyjson_is_bool(v_active) && yyjson_get_bool(v_active) ? 1 : 0;
    double q4 = v_score && yyjson_is_real(v_score) ? yyjson_get_real(v_score) : 0.0;
    uint64_t q5 = yyjson_arr_size(items);
    uint64_t q6 = v_meta_ok && yyjson_is_bool(v_meta_ok) ? 2 : 0;
    chk += q1 + q2 + q3 + (q4 > 52.0 ? 1 : 0) + q5 + q6;
  }
  for (uint64_t r = 0; r < rounds; ++r) {
    chk = 0;
    uint64_t t0 = now_ns();
    for (uint64_t j = 0; j < iters; ++j) {
      yyjson_val *it = yyjson_obj_get(root, "items");
      yyjson_val *md = yyjson_obj_get(root, "meta");
      yyjson_val *a = yyjson_arr_get(it, 123);
      yyjson_val *b = yyjson_arr_get(it, 7);
      yyjson_val *c = yyjson_arr_get(it, 11);
      yyjson_val *d = yyjson_arr_get(it, 42);
      yyjson_val *vi = yyjson_obj_get(a, "id");
      yyjson_val *vn = yyjson_obj_get(b, "name");
      yyjson_val *va = yyjson_obj_get(c, "active");
      yyjson_val *vs = yyjson_obj_get(d, "score");
      yyjson_val *mk = yyjson_obj_get(md, "ok");
      uint64_t q1 = vi && yyjson_is_uint(vi) ? yyjson_get_uint(vi) : 0;
      const char *ns = vn && yyjson_is_str(vn) ? yyjson_get_str(vn) : "x";
      uint64_t q2 = strlen(ns);
      uint64_t q3 = va && yyjson_is_bool(va) && yyjson_get_bool(va) ? 1 : 0;
      double q4 = vs && yyjson_is_real(vs) ? yyjson_get_real(vs) : 0.0;
      uint64_t q5 = yyjson_arr_size(it);
      uint64_t q6 = mk && yyjson_is_bool(mk) ? 2 : 0;
      chk += q1 + q2 + q3 + (q4 > 52.0 ? 1 : 0) + q5 + q6;
    }
    uint64_t t1 = now_ns();
    printf("%llu\n", (unsigned long long)(t1 - t0));
  }
  printf("%llu\n", (unsigned long long)chk);
  yyjson_doc_free(doc);
  free(buf);
  return 0;
}
