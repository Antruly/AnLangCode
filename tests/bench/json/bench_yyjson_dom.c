/* In-process yyjson DOM benchmark matching std.json parse_result/free_handle
 * plus /count and /items length queries. Usage:
 *   bench_yyjson_dom <file> [iters] [warmup] [rounds]
 * Prints one monotonic ns line per round, then four checksum lines:
 *   ok, count_sum, items_sum, bytes.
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
  const char *path = argv[1];
  uint64_t iters = argc > 2 ? strtoull(argv[2], NULL, 10) : 1000;
  uint64_t warm = argc > 3 ? strtoull(argv[3], NULL, 10) : 50;
  uint64_t rounds = argc > 4 ? strtoull(argv[4], NULL, 10) : 5;
  FILE *f = fopen(path, "rb");
  if (!f) return 3;
  if (fseek(f, 0, SEEK_END) != 0) return 4;
  long sz = ftell(f);
  if (sz < 0) return 4;
  if (fseek(f, 0, SEEK_SET) != 0) return 4;
  char *buf = (char *)malloc((size_t)sz);
  if (!buf) return 5;
  if (fread(buf, 1, (size_t)sz, f) != (size_t)sz) return 6;
  fclose(f);

  uint64_t ok = 0, count_sum = 0, items_sum = 0;
  for (uint64_t i = 0; i < warm; ++i) {
    yyjson_doc *doc = yyjson_read(buf, (size_t)sz, 0);
    if (!doc) continue;
    yyjson_val *root = yyjson_doc_get_root(doc);
    yyjson_val *c = yyjson_obj_get(root, "count");
    yyjson_val *it = yyjson_obj_get(root, "items");
    if (c && yyjson_is_uint(c)) count_sum += yyjson_get_uint(c);
    if (it && yyjson_is_arr(it)) items_sum += yyjson_arr_size(it);
    ok++;
    yyjson_doc_free(doc);
  }
  for (uint64_t r = 0; r < rounds; ++r) {
    ok = 0;
    count_sum = 0;
    items_sum = 0;
    uint64_t t0 = now_ns();
    for (uint64_t i = 0; i < iters; ++i) {
      yyjson_doc *doc = yyjson_read(buf, (size_t)sz, 0);
      if (!doc) continue;
      yyjson_val *root = yyjson_doc_get_root(doc);
      yyjson_val *c = yyjson_obj_get(root, "count");
      yyjson_val *it = yyjson_obj_get(root, "items");
      if (c && yyjson_is_uint(c)) count_sum += yyjson_get_uint(c);
      if (it && yyjson_is_arr(it)) items_sum += yyjson_arr_size(it);
      ok++;
      yyjson_doc_free(doc);
    }
    uint64_t t1 = now_ns();
    printf("%llu\n", (unsigned long long)(t1 - t0));
  }
  printf("%llu\n%llu\n%llu\n%ld\n", (unsigned long long)ok,
         (unsigned long long)count_sum, (unsigned long long)items_sum, sz);
  free(buf);
  return 0;
}
