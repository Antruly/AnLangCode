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

/* Aggregate / float ABI parity helpers (ffi-aggregate-test). */
typedef struct anl_test_fpair {
  float x;
  float y;
} anl_test_fpair;

typedef struct anl_test_dfpair {
  double x;
  float y;
} anl_test_dfpair;

typedef struct anl_test_float_int {
  float f;
  int32_t i;
} anl_test_float_int;

typedef struct anl_test_small_mix {
  int8_t a;
  int16_t b;
  int32_t c;
} anl_test_small_mix;

typedef struct anl_test_three_i32 {
  int32_t a;
  int32_t b;
  int32_t c;
} anl_test_three_i32;

typedef struct anl_test_int_array {
  int32_t data[4];
} anl_test_int_array;

typedef struct anl_test_float_array {
  float data[4];
} anl_test_float_array;

typedef struct anl_test_big_array {
  int32_t data[8];
} anl_test_big_array;

typedef struct anl_test_inner {
  int32_t x;
  int32_t y;
} anl_test_inner;

typedef struct anl_test_outer {
  anl_test_inner inner;
  int32_t z;
} anl_test_outer;

typedef union anl_test_uvalue {
  int32_t i;
  float f;
} anl_test_uvalue;

anl_test_fpair anl_test_make_fpair(float x, float y) {
  anl_test_fpair r = {x, y};
  return r;
}

anl_test_dfpair anl_test_make_dfpair(double x, float y) {
  anl_test_dfpair r = {x, y};
  return r;
}

anl_test_float_int anl_test_make_float_int(float f, int32_t i) {
  anl_test_float_int r = {f, i};
  return r;
}

anl_test_small_mix anl_test_make_small_mix(int32_t a) {
  anl_test_small_mix r = {(int8_t)a, (int16_t)(a * 2), a * 3};
  return r;
}

anl_test_three_i32 anl_test_make_three_i32(int32_t a) {
  anl_test_three_i32 r = {a, a + 1, a + 2};
  return r;
}

int32_t anl_test_point_scaled(anl_test_point p, int32_t k) {
  return (p.x + p.y) * k;
}

double anl_test_dpair_dot(anl_test_dpair a, anl_test_dpair b) {
  return a.x * b.x + a.y * b.y;
}

anl_test_mixed anl_test_add_mixed(anl_test_mixed a, anl_test_mixed b) {
  anl_test_mixed r = {a.a + b.a, a.b + b.b};
  return r;
}

int32_t anl_test_float_int_sum(anl_test_float_int v) {
  return (int32_t)v.f + v.i;
}

int32_t anl_test_small_mix_sum(anl_test_small_mix v) {
  return (int32_t)v.a + (int32_t)v.b + v.c;
}

int32_t anl_test_three_i32_sum(anl_test_three_i32 v) {
  return v.a * 100 + v.b * 10 + v.c;
}

anl_test_large anl_test_scale_large(anl_test_large a, int32_t k) {
  anl_test_large r = {a.a * k, a.b + k, a.c - k};
  return r;
}

int32_t anl_test_many_mixed(int32_t a, double b, int32_t c, double d,
                            int32_t e, double f, int32_t g, double h,
                            int32_t i, double j, int32_t k, double l,
                            int32_t m, double n, int32_t o, double p,
                            int32_t q, double r) {
  double total = (double)a * 1.0 + b * 2.0 + (double)c * 3.0 + d * 4.0 +
                 (double)e * 5.0 + f * 6.0 + (double)g * 7.0 + h * 8.0 +
                 (double)i * 9.0 + j * 10.0 + (double)k * 11.0 + l * 12.0 +
                 (double)m * 13.0 + n * 14.0 + (double)o * 15.0 + p * 16.0 +
                 (double)q * 17.0 + r * 18.0;
  return (int32_t)total;
}

int32_t anl_test_sum9_i(int32_t a, int32_t b, int32_t c, int32_t d,
                        int32_t e, int32_t f, int32_t g, int32_t h,
                        int32_t i) {
  return a + b + c + d + e + f + g + h + i;
}

double anl_test_sum10_d(double a, double b, double c, double d, double e,
                        double f, double g, double h, double i, double j) {
  return a + b + c + d + e + f + g + h + i + j;
}

anl_test_int_array anl_test_make_int_array(int32_t base) {
  anl_test_int_array r = {{base, base + 1, base + 2, base + 3}};
  return r;
}

int32_t anl_test_sum_int_array(anl_test_int_array a) {
  return a.data[0] + a.data[1] + a.data[2] + a.data[3];
}

anl_test_float_array anl_test_make_float_array(float base) {
  anl_test_float_array r = {{base, base + 0.5f, base + 1.0f, base + 1.5f}};
  return r;
}

float anl_test_sum_float_array(anl_test_float_array a) {
  return a.data[0] + a.data[1] + a.data[2] + a.data[3];
}

anl_test_big_array anl_test_make_big_array(int32_t base) {
  anl_test_big_array r = {{base + 0, base + 1, base + 2, base + 3,
                           base + 4, base + 5, base + 6, base + 7}};
  return r;
}

int64_t anl_test_sum_big_array(anl_test_big_array a) {
  int64_t s = 0;
  for (int i = 0; i < 8; ++i) s += a.data[i];
  return s;
}

int32_t anl_test_outer_sum(anl_test_outer v) {
  return v.inner.x + v.inner.y + v.z;
}

int32_t anl_test_union_sum(anl_test_uvalue v) { return v.i; }

int32_t anl_test_variadic_sum(int32_t n, ...) { return n; }

int32_t anl_test_abort_aggregate(int32_t unused) {
  (void)unused;
  volatile int *p = (volatile int *)0;
  return *p;
}

int32_t anl_test_spill_point(int32_t a, int32_t b, int32_t c, int32_t d,
                             int32_t e, int32_t f, anl_test_point p,
                             double x, double y, double z, double w,
                             double u, double v, double t, double s) {
  double dsum = x + y + z + w + u + v + t + s;
  return a + b + c + d + e + f + p.x * 10 + p.y * 100 + (int32_t)dsum;
}

double anl_test_spill_dpair(double a, double b, double c, double d, double e,
                            double f, double g, double h, anl_test_dpair p,
                            int32_t k) {
  return a + b + c + d + e + f + g + h + p.x * 2.0 + p.y * 3.0 + (double)k;
}

int32_t anl_test_spill_mixed(int32_t a, int32_t b, int32_t c, int32_t d,
                             int32_t e, int32_t f, anl_test_mixed m) {
  return a + b + c + d + e + f + (int32_t)m.a + (int32_t)m.b;
}

/* Multi-callback helpers (ffi-multi-callback-test). */
int anl_test_apply_three_cb(int (*cb1)(int), int (*cb2)(int),
                            int (*cb3)(int), int x) {
  return cb1(x) + cb2(x) * 10 + cb3(x) * 100;
}

int anl_test_apply_four_cb(int (*cb1)(int), int (*cb2)(int),
                           int (*cb3)(int), int (*cb4)(int), int x) {
  return cb1(x) + cb2(x + 1) * 10 + cb3(x + 2) * 100 + cb4(x + 3) * 1000;
}

int anl_test_apply_two_cb_twice(int (*cb1)(int), int (*cb2)(int), int x) {
  return cb1(x) + cb2(x) * 10 + cb1(x + 1) * 100 + cb2(x + 2) * 1000;
}

double anl_test_apply_mixed_cb(int (*ci)(int), double (*cd)(double),
                               int32_t a, double b) {
  return (double)ci(a) + cd(b);
}

int32_t anl_test_apply_cb_stack(int32_t a, int32_t b, int32_t c, int32_t d,
                                int32_t e, int32_t f, int (*cb1)(int),
                                int (*cb2)(int), int x) {
  return a + b + c + d + e + f + cb1(x) * 10 + cb2(x) * 100;
}

typedef int (*anl_test_int_cb)(int);

int64_t anl_test_apply_16_cb(anl_test_int_cb cb0, anl_test_int_cb cb1,
                             anl_test_int_cb cb2, anl_test_int_cb cb3,
                             anl_test_int_cb cb4, anl_test_int_cb cb5,
                             anl_test_int_cb cb6, anl_test_int_cb cb7,
                             anl_test_int_cb cb8, anl_test_int_cb cb9,
                             anl_test_int_cb cb10, anl_test_int_cb cb11,
                             anl_test_int_cb cb12, anl_test_int_cb cb13,
                             anl_test_int_cb cb14, anl_test_int_cb cb15,
                             int x) {
  anl_test_int_cb cbs[16] = {cb0, cb1, cb2, cb3, cb4, cb5, cb6, cb7,
                             cb8, cb9, cb10, cb11, cb12, cb13, cb14, cb15};
  uint32_t h = 0u;
  for (int i = 0; i < 16; ++i) {
    h = h * 131u + (uint32_t)cbs[i](x);
  }
  return (int64_t)(uint64_t)h;
}
