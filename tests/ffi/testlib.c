#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdarg.h>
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

/* Union / nested aggregate / variadic helpers (ffi-union-varargs-test). */
typedef union anl_test_fonly {
  float a;
  float b;
} anl_test_fonly;

typedef union anl_test_dvalue {
  double d;
  int64_t i;
} anl_test_dvalue;

typedef union anl_test_dvec {
  anl_test_dpair pair;
  double d[2];
} anl_test_dvec;

typedef union anl_test_ularge {
  anl_test_large s;
  int64_t arr[4];
} anl_test_ularge;

typedef struct anl_test_with_u {
  anl_test_uvalue u;
  int32_t k;
} anl_test_with_u;

typedef struct anl_test_nest_f {
  anl_test_inner inner;
  double d;
} anl_test_nest_f;

typedef struct anl_test_nest_big {
  anl_test_inner inner;
  int64_t a;
  int64_t b;
} anl_test_nest_big;

typedef struct anl_test_nest_deep {
  anl_test_with_u wu;
  anl_test_inner in;
} anl_test_nest_deep;

anl_test_uvalue anl_test_make_uvalue_i(int32_t i) {
  anl_test_uvalue r;
  r.i = i;
  return r;
}

anl_test_uvalue anl_test_add_uvalue(anl_test_uvalue a, anl_test_uvalue b) {
  anl_test_uvalue r;
  r.i = a.i + b.i;
  return r;
}

int32_t anl_test_uvalue_i(anl_test_uvalue v) { return v.i; }
float anl_test_uvalue_f(anl_test_uvalue v) { return v.f; }

anl_test_fonly anl_test_make_fonly(float x) {
  anl_test_fonly r;
  r.a = x;
  return r;
}

float anl_test_fonly_plus_f(anl_test_fonly v, float k) { return v.a + k; }
double anl_test_fonly_plus_d(anl_test_fonly v, double d) {
  return (double)v.a + d;
}

anl_test_dvalue anl_test_make_dvalue_d(double d) {
  anl_test_dvalue r;
  r.d = d;
  return r;
}

anl_test_dvalue anl_test_make_dvalue_i(int64_t i) {
  anl_test_dvalue r;
  r.i = i;
  return r;
}

int64_t anl_test_dvalue_bits(anl_test_dvalue v) { return v.i; }
double anl_test_dvalue_mix(anl_test_dvalue v, double d) { return v.d + d; }

anl_test_dvec anl_test_make_dvec(double a, double b) {
  anl_test_dvec r;
  r.pair.x = a;
  r.pair.y = b;
  return r;
}

double anl_test_dvec_plus(anl_test_dvec v, double d) {
  return v.pair.x * 2.0 + v.pair.y + d;
}

anl_test_ularge anl_test_make_ularge(int64_t base) {
  anl_test_ularge r;
  memset(&r, 0, sizeof(r));
  r.s.a = base;
  r.s.b = base + 1;
  r.s.c = base + 2;
  return r;
}

int64_t anl_test_ularge_sum(anl_test_ularge v) {
  return v.arr[0] + v.arr[1] + v.arr[2] + v.arr[3];
}

int32_t anl_test_with_u_sum(anl_test_with_u v) { return v.u.i + v.k; }

typedef struct anl_test_with_dv {
  int32_t k;
  anl_test_dvalue u;
} anl_test_with_dv;

anl_test_with_dv anl_test_make_with_dv(int32_t k, double d) {
  anl_test_with_dv r;
  r.k = k;
  r.u.d = d;
  return r;
}

double anl_test_with_dv_sum(anl_test_with_dv v) {
  return (double)v.k + v.u.d;
}

anl_test_with_u anl_test_make_with_u(int32_t i, int32_t k) {
  anl_test_with_u r;
  r.u.i = i;
  r.k = k;
  return r;
}

anl_test_inner anl_test_make_inner(int32_t x, int32_t y) {
  anl_test_inner r = {x, y};
  return r;
}

anl_test_outer anl_test_make_outer(int32_t x, int32_t y, int32_t z) {
  anl_test_outer r = {{x, y}, z};
  return r;
}

anl_test_nest_f anl_test_make_nest_f(int32_t x, int32_t y, double d) {
  anl_test_nest_f r = {{x, y}, d};
  return r;
}

double anl_test_nest_f_sum(anl_test_nest_f v) {
  return (double)v.inner.x + (double)v.inner.y + v.d;
}

anl_test_nest_big anl_test_make_nest_big(int32_t x, int32_t y, int64_t a,
                                         int64_t b) {
  anl_test_nest_big r = {{x, y}, a, b};
  return r;
}

int64_t anl_test_nest_big_sum(anl_test_nest_big v) {
  return (int64_t)v.inner.x + (int64_t)v.inner.y + v.a + v.b;
}

anl_test_nest_deep anl_test_make_nest_deep(int32_t i, int32_t k, int32_t x,
                                           int32_t y) {
  anl_test_with_u wu;
  wu.u.i = i;
  wu.k = k;
  anl_test_inner in = {x, y};
  anl_test_nest_deep r = {wu, in};
  return r;
}

int32_t anl_test_nest_deep_sum(anl_test_nest_deep v) {
  return v.wu.u.i + v.wu.k + v.in.x + v.in.y;
}

int32_t anl_test_variadic_sum(int32_t n, ...) {
  va_list ap;
  va_start(ap, n);
  int32_t s = 0;
  for (int32_t i = 0; i < n; ++i) s += va_arg(ap, int32_t);
  va_end(ap);
  return s;
}

double anl_test_variadic_dsum(int32_t n, ...) {
  va_list ap;
  va_start(ap, n);
  double s = 0.0;
  for (int32_t i = 0; i < n; ++i) s += va_arg(ap, double);
  va_end(ap);
  return s;
}

double anl_test_variadic_mixed(int32_t n, ...) {
  va_list ap;
  va_start(ap, n);
  double s = 0.0;
  for (int32_t i = 0; i < n; ++i) {
    int32_t iv = va_arg(ap, int32_t);
    double dv = va_arg(ap, double);
    s += (double)iv * 10.0 + dv;
  }
  va_end(ap);
  return s;
}

int32_t anl_test_variadic_point(int32_t n, ...) {
  va_list ap;
  va_start(ap, n);
  int32_t s = 0;
  for (int32_t i = 0; i < n; ++i) {
    anl_test_point p = va_arg(ap, anl_test_point);
    s += p.x * 10 + p.y;
  }
  va_end(ap);
  return s;
}

anl_test_point anl_test_variadic_make_point(int32_t x, ...) {
  va_list ap;
  va_start(ap, x);
  int32_t y = va_arg(ap, int32_t);
  va_end(ap);
  anl_test_point r = {x, y};
  return r;
}

anl_test_large anl_test_variadic_make_large(int32_t a, ...) {
  va_list ap;
  va_start(ap, a);
  int32_t b = va_arg(ap, int32_t);
  int32_t c = va_arg(ap, int32_t);
  va_end(ap);
  anl_test_large r = {(int64_t)a, (int64_t)b, (int64_t)c};
  return r;
}

double anl_test_variadic_fixed_mix(double base, int32_t n, ...) {
  va_list ap;
  va_start(ap, n);
  double s = base;
  for (int32_t i = 0; i < n; ++i) s += va_arg(ap, double);
  va_end(ap);
  return s;
}

int64_t anl_test_variadic_large_sum(int32_t n, ...) {
  va_list ap;
  va_start(ap, n);
  int64_t s = 0;
  for (int32_t i = 0; i < n; ++i) {
    anl_test_large v = va_arg(ap, anl_test_large);
    s += v.a + v.b + v.c;
  }
  va_end(ap);
  return s;
}

int32_t anl_test_variadic_cstrlen(int32_t n, ...) {
  va_list ap;
  va_start(ap, n);
  int32_t s = 0;
  for (int32_t i = 0; i < n; ++i) {
    const char *p = va_arg(ap, const char *);
    s += (int32_t)strlen(p);
  }
  va_end(ap);
  return s;
}

double anl_test_variadic_fonly(int32_t n, ...) {
  va_list ap;
  va_start(ap, n);
  double s = 0.0;
  for (int32_t i = 0; i < n; ++i) {
    anl_test_fonly v = va_arg(ap, anl_test_fonly);
    s += (double)v.a;
  }
  va_end(ap);
  return s;
}

int32_t anl_test_spill_nested(int32_t a, int32_t b, int32_t c, int32_t d,
                              int32_t e, int32_t f, anl_test_nest_f v,
                              double x) {
  double dsum = (double)(a + b + c + d + e + f) + (double)v.inner.x * 10.0 +
                (double)v.inner.y * 100.0 + v.d * 10.0 + x;
  return (int32_t)dsum;
}

double anl_test_spill_dvec(double a, double b, double c, double d, double e,
                           double f, double g, anl_test_dvec v, double x) {
  return a + b + c + d + e + f + g + v.pair.x * 2.0 + v.pair.y * 3.0 + x;
}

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

/* Variadic callback helpers (variadic-callbacks-test). */
int32_t anl_test_variadic_apply_cb(int32_t n, ...) {
  va_list ap;
  va_start(ap, n);
  int32_t (*cb)(int32_t) = va_arg(ap, int32_t (*)(int32_t));
  int32_t s = 0;
  for (int32_t i = 0; i < n; ++i) {
    int32_t x = va_arg(ap, int32_t);
    s += cb(x);
  }
  va_end(ap);
  return s;
}

int32_t anl_test_variadic_two_cb(int32_t x, ...) {
  va_list ap;
  va_start(ap, x);
  int32_t (*cb1)(int32_t) = va_arg(ap, int32_t (*)(int32_t));
  int32_t (*cb2)(int32_t) = va_arg(ap, int32_t (*)(int32_t));
  va_end(ap);
  return cb1(x) * 10 + cb2(x);
}

double anl_test_variadic_cb_double(int32_t n, ...) {
  va_list ap;
  va_start(ap, n);
  double (*cb)(double) = va_arg(ap, double (*)(double));
  double s = 0.0;
  for (int32_t i = 0; i < n; ++i) {
    double d = va_arg(ap, double);
    s += cb(d);
  }
  va_end(ap);
  return s;
}

int32_t anl_test_variadic_cb_stack(int32_t a, int32_t b, int32_t c, int32_t d,
                                   int32_t e, int32_t f, ...) {
  va_list ap;
  va_start(ap, f);
  int32_t (*cb)(int32_t) = va_arg(ap, int32_t (*)(int32_t));
  int32_t x = va_arg(ap, int32_t);
  va_end(ap);
  return a + b + c + d + e + f + cb(x);
}

int32_t anl_test_variadic_mixed_cb(int32_t n, ...) {
  va_list ap;
  va_start(ap, n);
  int32_t (*ci)(int32_t) = va_arg(ap, int32_t (*)(int32_t));
  double (*cd)(double) = va_arg(ap, double (*)(double));
  int32_t a = va_arg(ap, int32_t);
  double b = va_arg(ap, double);
  va_end(ap);
  return ci(a) * 100 + (int32_t)(cd(b) * 10.0);
}

int32_t anl_test_variadic_cb_after_d(int32_t n, ...) {
  va_list ap;
  va_start(ap, n);
  double d = va_arg(ap, double);
  int32_t (*cb)(int32_t) = va_arg(ap, int32_t (*)(int32_t));
  int32_t x = va_arg(ap, int32_t);
  va_end(ap);
  return (int32_t)(d * 10.0) + cb(x);
}

void anl_test_variadic_cb_void(int32_t n, ...) {
  va_list ap;
  va_start(ap, n);
  void (*cb)(int32_t) = va_arg(ap, void (*)(int32_t));
  for (int32_t i = 0; i < n; ++i) cb(va_arg(ap, int32_t));
  va_end(ap);
}
