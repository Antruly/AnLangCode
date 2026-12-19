#include "yyjson.h"
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <limits.h>

typedef struct anl_json_handle {
  yyjson_doc *doc;
  yyjson_val *root;
} anl_json_handle;

long anl_json_is_valid(const char *data, long len) {
  yyjson_doc *d = yyjson_read(data, (size_t)len, 0);
  if (!d) return 0;
  yyjson_doc_free(d);
  return 1;
}

void *anl_json_parse(const char *data, long len) {
  yyjson_doc *d = yyjson_read(data, (size_t)len, 0);
  if (!d) return NULL;
  anl_json_handle *h = (anl_json_handle *)malloc(sizeof(*h));
  if (!h) { yyjson_doc_free(d); return NULL; }
  h->doc = d;
  h->root = yyjson_doc_get_root(d);
  return h;
}

void anl_json_free(void *handle) {
  anl_json_handle *h = (anl_json_handle *)handle;
  if (!h) return;
  if (h->doc) yyjson_doc_free(h->doc);
  free(h);
}

static long type_of(yyjson_val *v) {
  if (!v) return 0;
  if (yyjson_is_null(v)) return 1;
  if (yyjson_is_bool(v)) return 2;
  if (yyjson_is_int(v)) return 3;
  if (yyjson_is_real(v)) return 4;
  if (yyjson_is_str(v)) return 5;
  if (yyjson_is_arr(v)) return 6;
  if (yyjson_is_obj(v)) return 7;
  return 0;
}

long anl_json_type(void *handle) {
  anl_json_handle *h = (anl_json_handle *)handle;
  return h ? type_of(h->root) : 0;
}

static yyjson_val *path_get(void *handle, const char *path, long plen) {
  anl_json_handle *h = (anl_json_handle *)handle;
  if (!h) return NULL;
  yyjson_val *v = h->root;
  if (!path || plen <= 0) return v;
  long i = 0;
  while (i < plen) {
    while (i < plen && path[i] == '/') i++;
    if (i >= plen) break;
    long j = i;
    while (j < plen && path[j] != '/') j++;
    if (yyjson_is_obj(v)) {
      v = yyjson_obj_getn(v, path + i, (size_t)(j - i));
    } else if (yyjson_is_arr(v)) {
      unsigned long long idx = 0;
      if (j == i) return NULL;
      for (long k = i; k < j; ++k) {
        if (path[k] < '0' || path[k] > '9') return NULL;
        idx = idx * 10ull + (unsigned long long)(path[k] - '0');
      }
      v = yyjson_arr_get(v, (size_t)idx);
    } else {
      return NULL;
    }
    if (!v) return NULL;
    i = j;
  }
  return v;
}

long anl_json_path_type(void *handle, const char *path, long plen) {
  return type_of(path_get(handle, path, plen));
}

long anl_json_path_u64(void *handle, const char *path, long plen, long fallback) {
  yyjson_val *v = path_get(handle, path, plen);
  if (v && yyjson_is_uint(v)) return (long)yyjson_get_uint(v);
  if (v && yyjson_is_sint(v)) {
    long long x = (long long)yyjson_get_sint(v);
    if (x >= 0) return (long)x;
  }
  return fallback;
}

long anl_json_path_i64(void *handle, const char *path, long plen, long fallback) {
  yyjson_val *v = path_get(handle, path, plen);
  if (v && yyjson_is_sint(v)) return (long)yyjson_get_sint(v);
  if (v && yyjson_is_uint(v)) {
    unsigned long long x = yyjson_get_uint(v);
    if (x <= (unsigned long long)LLONG_MAX) return (long)x;
  }
  return fallback;
}

double anl_json_path_f64(void *handle, const char *path, long plen, double fallback) {
  yyjson_val *v = path_get(handle, path, plen);
  if (v && yyjson_is_real(v)) return yyjson_get_real(v);
  if (v && yyjson_is_sint(v)) return (double)yyjson_get_sint(v);
  if (v && yyjson_is_uint(v)) return (double)yyjson_get_uint(v);
  return fallback;
}

long anl_json_path_bool(void *handle, const char *path, long plen, long fallback) {
  yyjson_val *v = path_get(handle, path, plen);
  if (v && yyjson_is_bool(v)) return yyjson_get_bool(v) ? 1 : 0;
  return fallback;
}

const char *anl_json_path_cstr(void *handle, const char *path, long plen, long *outlen) {
  yyjson_val *v = path_get(handle, path, plen);
  if (!v || !yyjson_is_str(v)) { if (outlen) *outlen = -1; return NULL; }
  size_t l = yyjson_get_len(v);
  if (outlen) *outlen = (long)l;
  return yyjson_get_str(v);
}

long anl_json_path_len(void *handle, const char *path, long plen) {
  yyjson_val *v = path_get(handle, path, plen);
  if (!v) return -1;
  if (yyjson_is_arr(v)) return (long)yyjson_arr_size(v);
  if (yyjson_is_obj(v)) return (long)yyjson_obj_size(v);
  return -1;
}
