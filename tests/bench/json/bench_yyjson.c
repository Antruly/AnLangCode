#include <stdio.h>
#include <stdlib.h>
#include "yyjson.h"
int main(void) {
  FILE *f = fopen("build/json_bench.json", "rb");
  if (!f) return 2;
  fseek(f, 0, SEEK_END); long sz = ftell(f); fseek(f, 0, SEEK_SET);
  char *buf = (char *)malloc((size_t)sz); if (!buf) return 3;
  if (fread(buf, 1, (size_t)sz, f) != (size_t)sz) return 4;
  fclose(f);
  int ok = 0;
  for (int i = 0; i < 100; ++i) {
    yyjson_doc *doc = yyjson_read(buf, (size_t)sz, 0);
    if (doc) { ok++; yyjson_doc_free(doc); }
  }
  printf("%d\n%ld\n", ok, sz);
  free(buf);
  return 0;
}
