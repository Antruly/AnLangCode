#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>

int anl_test_apply_cb(int (*cb)(int, int), int a, int b) { return cb(a, b); }

int anl_test_apply_cb3(int (*cb)(int, int, int), int a, int b, int c) {
  return cb(a, b, c);
}

double anl_test_apply_cb_double(double (*cb)(double), double x) {
  return cb(x);
}

void anl_test_call_cb_void(void (*cb)(int), int x) { cb(x); }

int anl_test_apply_cb_strlen(int (*cb)(const char *), const char *s) {
  return cb(s);
}

int32_t anl_test_add_i32(int32_t a, int32_t b) { return a + b; }
int64_t anl_test_add_i64(int64_t a, int64_t b) { return a + b; }
double anl_test_scale(double x, double k) { return x * k; }
double anl_test_double_from_int(int32_t x) { return (double)x + 0.5; }
double anl_test_sum3_d(int32_t a, double b, int32_t c) {
  return (double)a + b + (double)c;
}
float anl_test_float_from_int(int32_t x) { return (float)x * 0.5f; }
float anl_test_fscale(float x, float k) { return x * k; }
bool anl_test_is_even(int32_t x) { return (x % 2) == 0; }
int32_t anl_test_bool_arg(bool b) { return b ? 7 : 3; }

const char *anl_test_greeting(void) { return "hello"; }
int32_t anl_test_cstr_len(const char *s) { return (int32_t)strlen(s); }

typedef struct anl_test_point {
  int32_t x;
  int32_t y;
} anl_test_point;

typedef struct anl_test_pair64 {
  int64_t a;
  int64_t b;
} anl_test_pair64;

typedef struct anl_test_dpair {
  double x;
  double y;
} anl_test_dpair;

typedef struct anl_test_mixed {
  int64_t a;
  double b;
} anl_test_mixed;

typedef struct anl_test_mixed2 {
  double x;
  int64_t a;
} anl_test_mixed2;

typedef struct anl_test_single_d {
  double x;
} anl_test_single_d;

anl_test_point anl_test_make_point(int32_t x, int32_t y) {
  anl_test_point r = {x, y};
  return r;
}

anl_test_pair64 anl_test_make_pair64(int64_t a, int64_t b) {
  anl_test_pair64 r = {a, b};
  return r;
}

anl_test_dpair anl_test_make_dpair(int32_t xi, int32_t yi) {
  anl_test_dpair r = {xi * 0.5, yi * 0.25};
  return r;
}

anl_test_mixed anl_test_make_mixed(int32_t a, int32_t b) {
  anl_test_mixed r = {(int64_t)a * 10000000000LL + (int64_t)b,
                      (double)b + 0.5};
  return r;
}

anl_test_mixed2 anl_test_make_mixed2(int32_t a, int32_t b) {
  anl_test_mixed2 r = {(double)a + 0.25, (int64_t)b * 1000000LL + 7};
  return r;
}

anl_test_single_d anl_test_make_single_d(int32_t a) {
  anl_test_single_d r = {(double)a + 0.5};
  return r;
}

int32_t anl_test_global_i32 = 11;
const int32_t anl_test_global_const_i32 = 77;
int64_t anl_test_global_i64 = 1234567890123LL;
double anl_test_global_f64 = 2.5;
uint8_t anl_test_global_bool = 1;
const char *anl_test_global_cstr = "hello";
anl_test_point anl_test_global_point = {5, 6};
int32_t anl_test_cb_last = 0;

void anl_test_record(int32_t v) { anl_test_cb_last = v; }

int32_t anl_test_point_sum(anl_test_point p) { return p.x + p.y; }

typedef struct anl_test_large {
  int64_t a;
  int64_t b;
  int64_t c;
} anl_test_large;

anl_test_large anl_test_make_large(int32_t a) {
  anl_test_large r = {a, (int64_t)a + 1, (int64_t)a + 2};
  return r;
}

anl_test_dpair anl_test_make_dpair_d(double x, double y) {
  anl_test_dpair r = {x, y};
  return r;
}

int32_t anl_test_sum4_i(int32_t a, int32_t b, int32_t c, int32_t d) {
  return a + b + c + d;
}

int32_t anl_test_sum7_i(int32_t a, int32_t b, int32_t c, int32_t d,
                        int32_t e, int32_t f, int32_t g) {
  return a + b + c + d + e + f + g;
}

int anl_test_apply_two_cb(int (*cb1)(int), int (*cb2)(int), int x) {
  return cb1(x) + cb2(x);
}

double anl_test_apply_cb4d(double (*cb)(double, double, double, double),
                           double a, double b, double c, double d) {
  return cb(a, b, c, d);
}

double anl_test_sum4_d(double a, double b, double c, double d) {
  return a + b + c + d;
}

bool anl_test_apply_cb_bool(bool (*cb)(bool), bool b) { return cb(b); }
