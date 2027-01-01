#!/usr/bin/env python3
"""Smoke tests for offline C header -> `.anlbind` binding generation (bindgen).

Covers scalar/void/pointer/C-string/void-pointer declarations, deterministic
sorted output, header comment/preprocessor skipping, parameter-name fallbacks,
typedef chains, struct/union/enum declarations with computed x86-64 SysV
layout checks, multi-level pointers with per-level const preservation,
fixed-size array fields/typedefs and array-parameter decay (including nested
arrays), function-pointer/callback typedefs, direct callback parameters,
callback struct fields and real C callback link/run coverage, file-scope C
global variable declarations (mutable/immutable scalars, pointers, enums,
structs and unions, typedef-const and pointer-const mutability, multiple
declarators, tentative declarations and opaque-pointer globals), quoted local
`#include "..."` resolution (nested/subdirectory/relative and system includes,
include-once cycles, depth/size limits, malformed/absolute/missing include
diagnostics, included-file locations), explicit `--include-dir`/`-I`
angle-bracket `#include <...>` search (ordered dirs/shadowing/fallback,
nested angle and quoted-in-angle resolution, shared include-once, conditional
gating, depth/size/absolute/unreadable diagnostics, real clang library
dynamic/static parity), aggregate/typedef/global headers
compiled by clang and consumed through
`ffi-check`/`ffi-run`/`ffi-emit-llvm` (dynamic and static archive links,
interpreter/native parity), tampered `.anlbind` contract/ABI/layout/symbol/
enum/field/callback/global-metadata rejections, bounded integer constant
expressions for enum member values and fixed array lengths (literals,
character literals, parentheses, unary/binary/ternary operators,
previously declared enum constants, bounded sizeof(TYPE), bounded
`_Alignof(TYPE)` and its C23 `alignof(TYPE)` alias (scalars/aliases/typedefs,
pointers, complete named aggregates/enums, fixed/multidimensional arrays;
baseline target only, not in `#if`/`#elif`, diagnostics use the source
spelling, `alignof` remains an ordinary identifier in declarations) and bounded
integer casts `(TYPE) expr` with truncating sign/zero extension and `_Bool`
normalization, with stable rejections for division by
zero, out-of-range shifts, unknown/forward/self references, unsupported
sizeof/_Alignof forms, casts to non-integer/pointer/aggregate/array/void/function/
incomplete-enum/unknown/anonymous or non-baseline targets, casts in
`#if`/`#elif`, assignment/comma/float/string forms and over-deep nesting), object-like
integer `#define`/`#undef` macros resolved only inside those constant
expressions (nested/recursive expansion with bounded depth, quoted includes,
redefinition/undef/ordering rules and malformed/body/type-name
rejections), function-like macro defined-ness visible to conditionals and
`#undef` (never expanded/evaluated; clear function-like rejection in constant
expressions), file-scope and struct/union member-list `_Static_assert`/C23 `static_assert`
evaluation (constant-expression checks, sizeof/layout, macros, casts, enum
constants, conditional gating, real clang library dynamic/static parity,
byte-stable no-assertion output and stable malformed/failed/invalid-position
rejections),
and explicit
rejections for
unsupported aggregate, callback boundary, flexible/zero/unspecified arrays,
pointer-to-array, variadic, bitfield, static/initialized/array/void/opaque/
function-pointer/duplicate/uppercase globals and malformed declarations."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ABI = ROOT / "tests" / "ffi" / "x86_64-linux.anlabi"
CLANG = shutil.which("clang")
AR = shutil.which("ar")
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ABI.exists():
    raise SystemExit(f"ABI fixture missing: {ABI}")
if CLANG is None:
    raise SystemExit("clang missing; bindgen-test requires clang")
if AR is None:
    raise SystemExit("ar missing; bindgen-test requires ar")

TMP = Path(tempfile.mkdtemp(prefix="anl-bindgen-smoke-"))
CHECK_COUNT = 0
NEG_COUNT = 0


def fail(label, proc=None, extra=""):
    print("FAIL:", label)
    if proc is not None:
        print("rc:", proc.returncode)
        print("stdout:", proc.stdout.decode("utf-8", "replace"))
        print("stderr:", proc.stderr.decode("utf-8", "replace"))
    if extra:
        print(extra)
    sys.exit(1)


def clean_env():
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env.pop("LD_LIBRARY_PATH", None)
    env.pop("ANLANG_TARGET", None)
    return env


def run(args, cwd=None):
    return subprocess.run([str(a) for a in args], cwd=str(cwd or ROOT),
                          env=clean_env(), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=120)


HEADER = '''#include <stdint.h>
#include <stddef.h>

#define GEN_TAG(x) \\
  ((x) + 1)

/* Simple C ABI surface supported by the offline bindgen slice. */
int32_t add_i32(int32_t a, int32_t b);
int64_t add_i64(int64_t left, int64_t right);
double scale(double x, double k);
const char *greeting(void);
int32_t cstr_len(const char *s);
_Bool is_even(int value);
uint64_t mix_sizes(size_t a, unsigned long b, short c);
void store_i32(int32_t *out, int32_t v);
const int32_t *pass_ptr(const int32_t *p);
void *pass_void(void *p);
unsigned int ucount(unsigned char c, signed char s);
'''

LIB_C = '''#include "gen.h"
#include <string.h>
int32_t add_i32(int32_t a, int32_t b) { return a + b; }
int64_t add_i64(int64_t left, int64_t right) { return left + right; }
double scale(double x, double k) { return x * k; }
const char *greeting(void) { return "hello"; }
int32_t cstr_len(const char *s) { return (int32_t)strlen(s); }
_Bool is_even(int value) { return (value % 2) == 0; }
uint64_t mix_sizes(size_t a, unsigned long b, short c) {
  return (uint64_t)a + (uint64_t)b + (uint64_t)c;
}
void store_i32(int32_t *out, int32_t v) { if (out) *out = v; }
const int32_t *pass_ptr(const int32_t *p) { return p; }
void *pass_void(void *p) { return p; }
unsigned int ucount(unsigned char c, signed char s) {
  return (unsigned int)c + (unsigned int)(s < 0 ? -s : s);
}
'''

AGG_HEADER = '''#include <stdint.h>
#include <stddef.h>

typedef int32_t coord_t;
typedef coord_t coord_alias_t;
typedef coord_alias_t coord2_t;
typedef uint32_t flags_t;
typedef const coord_t ccoord_t;
typedef coord_t *coord_ptr;
typedef struct point point;
typedef const point *point_cref;
typedef struct node node;
typedef struct opaque_handle opaque_handle;

struct point {
  coord_t x;
  coord_t y;
};

typedef struct {
  flags_t flags;
  point pos;
} body;

struct node {
  int32_t value;
  struct node *next;
};

struct opaque_handle;

struct later;
struct later *later_null(void);

struct later {
  int32_t value;
};

typedef union value {
  int32_t i;
  float f;
} value;

typedef enum color {
  red = -1,
  green = 0,
  blue = 7,
} color;

typedef color color_alias;

enum status : unsigned short {
  status_ok = 0,
  status_warn = 2,
  status_err = 65535,
};

typedef enum {
  mode_a,
  mode_b = 5,
  mode_c,
} mode;

point make_point(coord_t x, coord_t y);
int32_t point_sum(point p);
int32_t point_sum_ptr(const point *p);
point point_add(point a, point b);
int32_t point_cref_sum(point_cref p);
int32_t coord_ptr_sum(coord_ptr p);
int32_t coord_chain(coord2_t v);
int32_t ccoord_read(ccoord_t *p);
body body_make(flags_t flags, point pos);
int32_t body_sum(body b);
int32_t body_sum_ptr(const body *b);
int32_t node_value(const node *n);
int32_t node_sum(const node *head);
node *node_null(void);
int32_t later_value(const struct later *p);
value value_make_i(int32_t x);
value value_make_f(float x);
int32_t value_get_i(value v);
float value_get_f(value v);
color_alias color_next(color_alias c);
int32_t color_value(color_alias c);
color_alias color_from_code(int32_t code);
enum status status_get(int32_t which);
mode mode_next(mode m);
void touch_opaque(opaque_handle *h);
int32_t opaque_is_null(const opaque_handle *h);
'''

AGG_LIB_C = '''#include "agg.h"
#include <stddef.h>
int32_t point_sum(point p) { return p.x + p.y; }
int32_t point_sum_ptr(const point *p) { return p ? p->x + p->y : -1; }
point make_point(coord_t x, coord_t y) { point p; p.x = x; p.y = y; return p; }
point point_add(point a, point b) {
  point r;
  r.x = a.x + b.x;
  r.y = a.y + b.y;
  return r;
}
int32_t point_cref_sum(point_cref p) { return p ? p->x + p->y : -2; }
int32_t coord_ptr_sum(coord_ptr p) { return (p && *p) ? *p : -3; }
int32_t coord_chain(coord2_t v) { return v; }
int32_t ccoord_read(ccoord_t *p) { return p ? *p : -4; }
body body_make(flags_t flags, point pos) {
  body b;
  b.flags = flags;
  b.pos = pos;
  return b;
}
int32_t body_sum(body b) {
  return (int32_t)(b.flags & 0xFFu) + b.pos.x + b.pos.y;
}
int32_t body_sum_ptr(const body *b) {
  return b ? (int32_t)(b->flags & 0xFFu) + b->pos.x + b->pos.y : -1;
}
int32_t node_value(const node *n) { return n ? n->value : -1; }
int32_t node_sum(const node *head) {
  int32_t sum = 0;
  const node *n = head;
  while (n) {
    sum += n->value;
    n = n->next;
  }
  return sum;
}
node *node_null(void) { return NULL; }
struct later *later_null(void) { return NULL; }
int32_t later_value(const struct later *p) { return p ? p->value : -5; }
value value_make_i(int32_t x) { value v; v.i = x; return v; }
value value_make_f(float x) { value v; v.f = x; return v; }
int32_t value_get_i(value v) { return v.i; }
float value_get_f(value v) { return v.f; }
color color_next(color c) {
  switch (c) {
    case red: return green;
    case green: return blue;
    default: return red;
  }
}
int32_t color_value(color c) { return (int32_t)c; }
color color_from_code(int32_t code) { return (color)code; }
enum status status_get(int32_t which) {
  if (which == 0) return status_ok;
  if (which == 1) return status_warn;
  return status_err;
}
mode mode_next(mode m) {
  if (m == mode_a) return mode_b;
  if (m == mode_b) return mode_c;
  return mode_a;
}
void touch_opaque(opaque_handle *h) { (void)h; }
int32_t opaque_is_null(const opaque_handle *h) { return h == NULL ? 1 : 0; }
'''


CALLBACK_HEADER = '''#include <stdint.h>
#include <stddef.h>

typedef int32_t (*int_cb_t)(int32_t);
typedef void (*notify_cb_t)(int32_t);
typedef const char *(*name_cb_t)(const char *);
typedef int32_t (*pair_cb_t)(int32_t, int32_t);
typedef enum cb_mode {
  cb_mode_add = 0,
  cb_mode_sub = 1,
} cb_mode;
typedef cb_mode (*mode_cb_t)(cb_mode);

struct handler {
  int32_t tag;
  int32_t (*run)(int32_t);
  int32_t count;
};

int32_t apply_cb(int32_t (*cb)(int32_t), int32_t x);
int32_t apply_cb2(int32_t (*cb)(int32_t, int32_t), int32_t a, int32_t b);
double apply_cb_double(double (*cb)(double), double x);
int32_t apply_typedef(int_cb_t cb, int32_t x);
int32_t apply_pair(pair_cb_t cb, int32_t a, int32_t b);
int32_t apply_mode(mode_cb_t cb, int32_t code);
void call_notify(notify_cb_t cb, int32_t x);
void record_value(int32_t v);
int32_t record_get(void);
const char *transform_str(name_cb_t cb, const char *s);
const struct handler *handler_default(void);
int32_t handler_invoke(const struct handler *h, int32_t x);
'''

CALLBACK_LIB_C = '''#include "cbgen.h"
#include <stddef.h>

static int32_t recorded = 0;

static int32_t internal_run(int32_t x) { return x * 3; }

int32_t apply_cb(int32_t (*cb)(int32_t), int32_t x) { return cb(x); }
int32_t apply_cb2(int32_t (*cb)(int32_t, int32_t), int32_t a, int32_t b) {
  return cb(a, b);
}
double apply_cb_double(double (*cb)(double), double x) { return cb(x); }
int32_t apply_typedef(int_cb_t cb, int32_t x) { return cb(x); }
int32_t apply_pair(pair_cb_t cb, int32_t a, int32_t b) { return cb(a, b); }
int32_t apply_mode(mode_cb_t cb, int32_t code) {
  return (int32_t)cb((cb_mode)code);
}
void call_notify(notify_cb_t cb, int32_t x) {
  if (cb) cb(x);
}
void record_value(int32_t v) { recorded = v; }
int32_t record_get(void) { return recorded; }
const char *transform_str(name_cb_t cb, const char *s) { return cb(s); }
const struct handler *handler_default(void) {
  static const struct handler h = { 7, internal_run, 5 };
  return &h;
}
int32_t handler_invoke(const struct handler *h, int32_t x) {
  return h ? h->tag + h->run(x) + h->count : -1;
}
'''


GLOBALS_HEADER = '''#include <stdint.h>

typedef const int32_t c_gint;
typedef int32_t *g_intptr;

typedef struct gpoint {
  int32_t x;
  int32_t y;
} gpoint;

typedef union guint {
  int32_t a;
  int32_t b;
} guint;

typedef enum gcolor {
  gcolor_red = 0,
  gcolor_blue = 2,
} gcolor;

struct gopaque;

extern int32_t g_counter;
extern const int32_t g_limit;
extern int32_t const g_limit_after;
extern c_gint g_typedef_const;
extern int32_t g_extern_decl;
int32_t g_tentative;
extern int32_t g_a, g_b;
extern const int32_t g_ro_a, *g_ro_b;
extern const char *g_name;
extern int32_t *g_slot;
extern g_intptr g_slot_alias;
extern int32_t *const g_pinned;
extern const int32_t *g_readonly_ptr;
extern gpoint g_origin;
extern const gpoint g_const_point;
extern guint g_union;
extern gcolor g_color;
extern const gcolor g_const_color;
extern struct gopaque *g_handle;

int32_t globals_slot_value(void);
int32_t *globals_alt_slot(void);
int32_t globals_name_len(void);
const char *globals_name_default(void);
int32_t globals_origin_sum(void);
int32_t globals_color_value(void);
'''

GLOBALS_LIB_C = '''#include "globals.h"
#include <string.h>

int32_t g_other = 99;
int32_t globals_other = 21;
int32_t g_counter = 11;
int32_t g_extern_decl = 5;
int32_t g_tentative = 6;
const int32_t g_limit = 42;
const int32_t g_limit_after = 43;
const int32_t g_typedef_const = 44;
int32_t g_a = 1;
int32_t g_b = 2;
const int32_t g_ro_a = 12;
const int32_t g_ro_b_val = 13;
const int32_t *g_ro_b = &g_ro_b_val;
const char *g_name = "initial";
int32_t *g_slot = &g_other;
g_intptr g_slot_alias = &g_other;
int32_t *const g_pinned = &g_other;
const int32_t *g_readonly_ptr = &g_limit;
gpoint g_origin = {3, 4};
const gpoint g_const_point = {8, 9};
guint g_union = { .a = 17 };
gcolor g_color = gcolor_blue;
const gcolor g_const_color = gcolor_red;
struct gopaque *g_handle = 0;

int32_t globals_slot_value(void) { return *g_slot; }
int32_t *globals_alt_slot(void) { return &globals_other; }
int32_t globals_name_len(void) { return (int32_t)strlen(g_name); }
const char *globals_name_default(void) { return "changed-name"; }
int32_t globals_origin_sum(void) { return g_origin.x + g_origin.y; }
int32_t globals_color_value(void) { return (int32_t)g_color; }
'''


def bindgen(header_path, out_path, link_name="gen", extra=(), runtime_name=None,
            target="x86_64-unknown-linux-gnu", c_abi="sysv-amd64-v1",
            binding_id="example.gen"):
    args = [ANLANG, "bindgen", header_path, "--id", binding_id,
            "--target", target,
            "--c-abi", c_abi,
            "--runtime-name", runtime_name or str(TMP / "libgen.so")]
    if link_name is not None:
        args += ["--link-name", link_name]
    if out_path is not None:
        args += ["-o", out_path]
    args += list(extra)
    return run(args)


def expect_generated():
    global CHECK_COUNT
    lib = TMP / "libgen.so"
    header = TMP / "gen.h"
    header.write_text(HEADER)
    src = TMP / "gen.c"
    src.write_text(LIB_C)
    cc = run([CLANG, "-shared", "-fPIC", "-I", TMP, src, "-o", lib])
    if cc.returncode != 0:
        fail("compile generated test C library", cc)
    obj = TMP / "gen.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-I", TMP, src, "-o", obj])
    if cc_obj.returncode != 0:
        fail("compile static test C object", cc_obj)
    static_lib = TMP / "libgen.a"
    ar = run([AR, "rcs", static_lib, obj])
    if ar.returncode != 0:
        fail("archive static test C library", ar)

    binding = TMP / "gen.anlbind"
    p = bindgen(header, binding)
    if p.returncode != 0:
        fail("bindgen positive", p)
    text = binding.read_text()
    if "(variadic" in text:
        fail("non-variadic header unexpectedly emitted variadic field",
             extra=text)

    expected_order = [
        "add_i32", "add_i64", "cstr_len", "greeting", "is_even",
        "mix_sizes", "pass_ptr", "pass_void", "scale", "store_i32", "ucount",
    ]
    positions = [text.index(f"(fn {name}\n") for name in expected_order]
    if positions != sorted(positions):
        fail("bindgen function order is not sorted", extra=text)
    if "(types" in text:
        fail("scalar-only header unexpectedly emitted types section", extra=text)

    required = [
        "(anlbind 1\n  (id example.gen)\n",
        '(target "x86_64-unknown-linux-gnu")',
        "(c-abi sysv-amd64-v1)",
        f'(runtime-name "{lib}")',
        '(link-name "gen")',
        "(params (a c-int32) (b c-int32))",
        "(ret c-int32)",
        "(params (s (ptr-const c-char)))",
        "(ret (ptr-const c-char))",
        "(params (value c-int))",
        "(ret c-bool)",
        "(params (a c-size) (b c-ulong) (c c-short))",
        "(ret c-uint64)",
        "(params (out (ptr c-int32)) (v c-int32))",
        "(ret c-void)",
        "(params (p (ptr-const c-int32)))",
        "(ret (ptr-const c-int32))",
        "(params (p (ptr c-void)))",
        "(ret (ptr c-void))",
        "(params (c c-uchar) (s c-schar))",
        "(ret c-uint)",
        "(effects unknown)",
        "(unwind none)",
    ]
    for needle in required:
        if needle not in text:
            fail(f"bindgen output missing {needle!r}", extra=text)

    # Reordered/whitespace-different header produces identical binding bytes.
    header2 = TMP / "gen_reordered.h"
    lines = [ln for ln in HEADER.splitlines()
             if ln.endswith(";") and not ln.startswith("#")]
    header2.write_text("/* reordered */\n" + "\n".join(reversed(lines)) + "\n")
    binding2 = TMP / "gen2.anlbind"
    p2 = bindgen(header2, binding2)
    if p2.returncode != 0:
        fail("bindgen reordered header", p2)
    if binding2.read_bytes() != binding.read_bytes():
        fail("bindgen output is not deterministic under declaration reordering",
             extra=binding2.read_text())

    # Default output is stdout and matches the -o file.
    p3 = bindgen(header, None)
    if p3.returncode != 0 or p3.stdout != binding.read_bytes():
        fail("bindgen stdout output mismatch", p3)

    # link-name is optional; --target=... form is accepted as well.
    binding_no_link = TMP / "gen_nolink.anlbind"
    p4 = bindgen(header, binding_no_link, link_name=None)
    if p4.returncode != 0:
        fail("bindgen without link-name", p4)
    if "link-name" in binding_no_link.read_text():
        fail("bindgen emitted link-name when omitted")
    p5 = run([ANLANG, "bindgen", header, "--id=example.gen",
              "--target=x86_64-unknown-linux-gnu", "--c-abi=sysv-amd64-v1",
              "--runtime-name", str(lib)])
    if p5.returncode != 0 or p5.stdout != binding_no_link.read_bytes():
        fail("bindgen --opt=value form mismatch", p5)

    # Anonymous/mixed-case parameter names and void pointer parameters.
    anon = TMP / "anon.h"
    anon.write_text("int combine(int, const char *Name, void *);\n")
    p6 = bindgen(anon, None)
    if p6.returncode != 0:
        fail("bindgen anonymous parameters", p6)
    anon_text = p6.stdout.decode()
    if "(params (arg0 c-int) (arg1 (ptr-const c-char)) (arg2 (ptr c-void)))" not in anon_text:
        fail("bindgen fallback parameter names mismatch", extra=anon_text)

    # Scalar/pointer/const typedef chains resolve to canonical scalar types and
    # do not emit a types section.
    simple = TMP / "simple_typedef.h"
    simple.write_text(
        "typedef int myint;\n"
        "typedef myint myint2;\n"
        "typedef const myint cmyint;\n"
        "typedef int *intp;\n"
        "typedef const myint *cintp;\n"
        "myint2 echo_int(myint2 v);\n"
        "cintp echo_cref(cmyint *p);\n"
        "intp echo_ptr(intp p);\n")
    p7 = bindgen(simple, None)
    if p7.returncode != 0:
        fail("bindgen scalar typedef chains", p7)
    simple_text = p7.stdout.decode()
    for needle in ("(params (v c-int))", "(ret c-int)",
                   "(params (p (ptr-const c-int)))",
                   "(ret (ptr-const c-int))",
                   "(params (p (ptr c-int)))", "(ret (ptr c-int))"):
        if needle not in simple_text:
            fail(f"bindgen scalar typedef output missing {needle!r}",
                 extra=simple_text)
    if "(types" in simple_text:
        fail("scalar typedefs should resolve, not emit types", extra=simple_text)
    CHECK_COUNT += 1

    # Help advertises the command.
    ph = run([ANLANG, "--help"])
    if ph.returncode != 0 or b"bindgen <header.h>" not in ph.stdout:
        fail("anlangc --help missing bindgen", ph)
    return binding, lib


def ffi_reject(label, args, code, needle):
    global NEG_COUNT
    p = run(args)
    if p.returncode != 1:
        fail(f"ffi negative {label}: expected exit 1", p)
    err = p.stderr.decode("utf-8", "replace")
    if code not in err or needle not in err:
        fail(f"ffi negative {label}: missing {code}/{needle}", p)
    NEG_COUNT += 1


def expect_consumption(binding, lib):
    global CHECK_COUNT
    src = TMP / "app.anl"
    src.write_text('''(anl 1 (module gen.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (let a (unsafe (call.extern example.gen add_i32 (const i32 20) (const i32 22))))
    (println a)
    (let b (unsafe (call.extern example.gen add_i64 (const i64 9000000000) (const i64 123))))
    (println b)
    (let s (unsafe (call.extern example.gen scale (const f64 2.5) (const f64 2.0))))
    (println s)
    (let e1 (unsafe (call.extern example.gen is_even (const i32 4))))
    (println e1)
    (let e2 (unsafe (call.extern example.gen is_even (const i32 5))))
    (println e2)
    (let p (unsafe (call.extern example.gen greeting)))
    (let n (unsafe (call.extern example.gen cstr_len p)))
    (println n)
    (let np (unsafe (call.extern example.gen pass_ptr (ptr.null i32))))
    (let isn (unsafe (ptr.is_null np)))
    (println isn)
    (let vn (unsafe (call.extern example.gen pass_void (ptr.null i32))))
    (let vnull (unsafe (ptr.is_null vn)))
    (println vnull)
    (let vp (unsafe (call.extern example.gen pass_void p)))
    (let vpnull (unsafe (ptr.is_null vp)))
    (println vpnull)
    (return (const i32 0))))
''')
    expected = b"42\n9000000123\n5\ntrue\nfalse\n5\ntrue\ntrue\nfalse\n"

    chk = run([ANLANG, "ffi-check", ABI, binding, src])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated binding", chk)
    CHECK_COUNT += 1

    ir = run([ANLANG, "ffi-run", ABI, binding, src])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected + b"0\n":
        fail("ffi-run generated binding mismatch", ir)

    ll = TMP / "app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, src, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated binding", em)
    exe = TMP / "app.bin"
    cc = run([CLANG, "-O2", ll, "-o", exe, f"-L{TMP}", "-lgen",
              f"-Wl,-rpath,{TMP}", "-lm", "-ldl"])
    if cc.returncode != 0 or cc.stderr:
        fail("clang link generated binding IR", cc)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected:
        fail("native generated binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected!r}")

    # Static archive link: same IR + libgen.a, no -L/-l/rpath dependency.
    static_exe = TMP / "app_static.bin"
    cc_s = run([CLANG, "-O2", ll, TMP / "libgen.a", "-o", static_exe,
                "-lm", "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected:
        fail("native static generated binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected!r}")
    readelf = shutil.which("readelf")
    if readelf is not None:
        de = run([readelf, "-d", static_exe])
        if de.returncode != 0 or b"libgen" in de.stdout:
            fail("static binary has dynamic libgen dependency",
                 de, extra=de.stdout.decode("utf-8", "replace"))

    expect_binding_tamper_rejections(binding, src)

    # Binding without link-name is still accepted by check/run (runtime load).
    nolink = TMP / "gen_nolink.anlbind"
    if nolink.exists():
        chk2 = run([ANLANG, "ffi-check", ABI, nolink, src])
        if chk2.returncode != 0:
            fail("ffi-check binding without link-name", chk2)
        CHECK_COUNT += 1


def expect_binding_tamper_rejections(binding, src):
    original = binding.read_text()

    def tamper(name, text):
        if text == original:
            fail(f"tamper {name}: substitution did not change binding")
        path = TMP / f"tamper_{name}.anlbind"
        path.write_text(text)
        return path

    target = tamper("target", original.replace(
        "x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu", 1))
    ffi_reject("binding target tamper",
               [ANLANG, "ffi-check", ABI, target, src],
               "E_FFI_ABI", "binding target does not match loaded target ABI")

    cabi = tamper("cabi", original.replace(
        "sysv-amd64-v1", "other-abi-v1", 1))
    ffi_reject("binding c-abi tamper",
               [ANLANG, "ffi-check", ABI, cabi, src],
               "E_FFI_ABI", "binding target does not match loaded target ABI")

    trunc = TMP / "tamper_truncated.anlbind"
    trunc.write_bytes(original.encode()[:200])
    ffi_reject("binding truncated",
               [ANLANG, "ffi-check", ABI, trunc, src],
               "FORMAT", "unterminated")

    garbage = TMP / "tamper_garbage.anlbind"
    garbage.write_text("not a binding\n")
    ffi_reject("binding garbage",
               [ANLANG, "ffi-check", ABI, garbage, src],
               "FORMAT", "trailing data after top-level form")

    injected = original.replace(
        "  (functions\n",
        "  (types (type struct pair (field a c-int) (field b c-int) "
        "(layout-check (size 12))))\n  (functions\n", 1)
    layout = tamper("layout", injected)
    ffi_reject("binding layout-check tamper",
               [ANLANG, "ffi-check", ABI, layout, src],
               "E_FFI_ABI", "layout-check size mismatch")

    start = original.index("    (fn cstr_len\n")
    end = original.index("    (fn greeting\n")
    missing = tamper("missing_fn", original[:start] + original[end:])
    ffi_reject("binding missing function",
               [ANLANG, "ffi-check", ABI, missing, src],
               "E_TYPE_INVALID", "unknown FFI function")

    arity = tamper("arity", original.replace(
        "(params (a c-int32) (b c-int32))", "(params (a c-int32))", 1))
    ffi_reject("binding arity tamper",
               [ANLANG, "ffi-check", ABI, arity, src],
               "E_TYPE_INVALID", "FFI argument count mismatch")

    sig = tamper("signature", original.replace(
        "(params (a c-int32) (b c-int32))",
        "(params (a c-double) (b c-int32))", 1))
    ffi_reject("binding signature tamper",
               [ANLANG, "ffi-check", ABI, sig, src],
               "E_TYPE_MISMATCH", "operand type does not match")

    effect_src = TMP / "effect_app.anl"
    effect_src.write_text('''(anl 1 (module gen.effect)
  (fn main (params) (ret i32) (effects)
    (let a (unsafe (call.extern example.gen add_i32 (const i32 20) (const i32 22))))
    (return a)))
''')
    ffi_reject("binding effects contract",
               [ANLANG, "ffi-check", ABI, binding, effect_src],
               "E_FFI_EFFECT",
               "foreign call effect is not allowed by function declaration")

    bad_lib_text = re.sub(r'\(runtime-name "[^"]*"\)',
                          '(runtime-name "/nonexistent/libgen.so")',
                          original, count=1)
    bad_lib = tamper("runtime_name", bad_lib_text)
    ffi_reject("binding missing runtime library",
               [ANLANG, "ffi-run", ABI, bad_lib, src],
               "E_FFI_ABI", "cannot load FFI library")

    bad_sym = tamper("symbol", original.replace(
        '(symbol "add_i32")', '(symbol "add_missing")', 1))
    ffi_reject("binding missing symbol",
               [ANLANG, "ffi-run", ABI, bad_sym, src],
               "E_FFI_ABI", "FFI symbol not found")


def expect_aggregates():
    global CHECK_COUNT, NEG_COUNT
    agg_header = TMP / "agg.h"
    agg_header.write_text(AGG_HEADER)
    agg_src = TMP / "agg.c"
    agg_src.write_text(AGG_LIB_C)
    agg_lib = TMP / "libagg.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23", "-I", TMP, agg_src,
              "-o", agg_lib])
    if cc.returncode != 0:
        fail("compile aggregate test C library", cc)
    obj = TMP / "agg.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23", "-I", TMP,
                  agg_src, "-o", obj])
    if cc_obj.returncode != 0:
        fail("compile static aggregate test C object", cc_obj)
    agg_static = TMP / "libagg.a"
    ar = run([AR, "rcs", agg_static, obj])
    if ar.returncode != 0:
        fail("archive aggregate test C library", ar)

    binding = TMP / "agg.anlbind"
    p = bindgen(agg_header, binding, link_name="agg",
                runtime_name=str(agg_lib), binding_id="example.agg")
    if p.returncode != 0:
        fail("bindgen aggregate positive", p)
    text = binding.read_text()

    type_names = re.findall(
        r"^    \(type (?:struct|union|enum|opaque) ([a-z0-9_]+)", text, re.M)
    if type_names != sorted(type_names):
        fail("bindgen type declarations are not sorted", extra=text)
    if type_names != ["body", "color", "later", "mode", "node",
                      "opaque_handle", "point", "status", "value"]:
        fail(f"unexpected aggregate type set/order: {type_names!r}", extra=text)
    fn_names = re.findall(r"^    \(fn ([a-z0-9_]+)\n", text, re.M)
    if fn_names != sorted(fn_names):
        fail("bindgen aggregate function order is not sorted", extra=text)

    required = [
        "(types\n",
        "(type struct body\n"
        "      (field flags c-uint32)\n"
        "      (field pos point)\n"
        "      (layout-check (size 12) (align 4) "
        "(offset flags 0) (offset pos 4)))",
        "(type enum color\n"
        "      (underlying c-int)\n"
        "      (value red -1)\n"
        "      (value green 0)\n"
        "      (value blue 7)\n"
        "      (layout-check (size 4) (align 4)))",
        "(type struct later\n"
        "      (field value c-int32)\n"
        "      (layout-check (size 4) (align 4) (offset value 0)))",
        "(type enum mode\n"
        "      (underlying c-int)\n"
        "      (value mode_a 0)\n"
        "      (value mode_b 5)\n"
        "      (value mode_c 6)\n"
        "      (layout-check (size 4) (align 4)))",
        "(type struct node\n"
        "      (field value c-int32)\n"
        "      (field next (ptr node))\n"
        "      (layout-check (size 16) (align 8) "
        "(offset value 0) (offset next 8)))",
        "(type opaque opaque_handle)",
        "(type struct point\n"
        "      (field x c-int32)\n"
        "      (field y c-int32)\n"
        "      (layout-check (size 8) (align 4) "
        "(offset x 0) (offset y 4)))",
        "(type enum status\n"
        "      (underlying c-ushort)\n"
        "      (value status_ok 0)\n"
        "      (value status_warn 2)\n"
        "      (value status_err 65535)\n"
        "      (layout-check (size 2) (align 2)))",
        "(type union value\n"
        "      (field i c-int32)\n"
        "      (field f c-float)\n"
        "      (layout-check (size 4) (align 4) "
        "(offset i 0) (offset f 0)))",
        "(params (x c-int32) (y c-int32))\n      (ret point)",
        "(params (p point))\n      (ret c-int32)",
        "(params (p (ptr-const point)))",
        "(params (p (ptr-const point)))",
        "(params (p (ptr c-int32)))",
        "(params (v c-int32))\n      (ret c-int32)",
        "(params (p (ptr-const c-int32)))",
        "(params (flags c-uint32) (pos point))\n      (ret body)",
        "(params (b body))",
        "(params (n (ptr-const node)))",
        "(params (head (ptr-const node)))",
        "(ret (ptr node))",
        "(params (p (ptr-const later)))",
        "(params (v value))",
        "(params (c color))",
        "(params (which c-int32))\n      (ret status)",
        "(params (m mode))\n      (ret mode)",
        "(params (h (ptr opaque_handle)))",
        "(params (h (ptr-const opaque_handle)))",
    ]
    for needle in required:
        if needle not in text:
            fail(f"bindgen aggregate output missing {needle!r}", extra=text)
    for leaked in ("coord_t", "coord_alias_t", "coord2_t", "flags_t",
                   "ccoord_t", "coord_ptr", "point_cref", "color_alias"):
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(leaked)}(?![A-Za-z0-9_])",
                     text):
            fail(f"bindgen aggregate output leaks typedef name {leaked!r}",
                 extra=text)

    # Reordering function declarations keeps aggregate bindings byte-identical.
    header_lines = AGG_HEADER.splitlines()
    # Function prototypes are the trailing one-line declarations; reorder only
    # lines that start a function declaration after the last type definition.
    fn_block_start = next(
        i for i, ln in enumerate(header_lines)
        if ln.startswith("point make_point("))
    fn_lines = [ln for ln in header_lines[fn_block_start:] if ln.strip()]
    reordered = "\n".join(header_lines[:fn_block_start] +
                          list(reversed(fn_lines))) + "\n"
    agg_header2 = TMP / "agg_reordered.h"
    agg_header2.write_text(reordered)
    binding2 = TMP / "agg2.anlbind"
    p2 = bindgen(agg_header2, binding2, link_name="agg",
                 runtime_name=str(agg_lib), binding_id="example.agg")
    if p2.returncode != 0:
        fail("bindgen aggregate reordered header", p2)
    if binding2.read_bytes() != binding.read_bytes():
        fail("bindgen aggregate output is not deterministic under reordering",
             extra=binding2.read_text())

    # Scalar-only headers still work for non-baseline targets; aggregate
    # headers require the baseline target/ABI and reject cleanly otherwise.
    nonbase = bindgen(
        agg_header, TMP / "agg_nonbase.anlbind", link_name="agg",
        runtime_name=str(agg_lib), binding_id="example.agg",
        target="aarch64-unknown-linux-gnu")
    if nonbase.returncode != 1 or b"E_UNSUPPORTED" not in nonbase.stderr or \
            b"require --target x86_64-unknown-linux-gnu" not in nonbase.stderr:
        fail("bindgen aggregate non-baseline target rejection", nonbase)
    NEG_COUNT += 1
    scalar_nonbase = bindgen(
        TMP / "gen.h", None, link_name="gen",
        target="aarch64-unknown-linux-gnu")
    if scalar_nonbase.returncode != 0 or \
            b'(target "aarch64-unknown-linux-gnu")' not in scalar_nonbase.stdout:
        fail("bindgen scalar non-baseline target compatibility",
             scalar_nonbase)
    CHECK_COUNT += 1
    return binding, agg_lib, agg_static


def expect_aggregate_consumption(binding, agg_lib, agg_static):
    global CHECK_COUNT
    src = TMP / "agg_app.anl"
    src.write_text('''(anl 1 (module agg.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (let p1 (unsafe (call.extern example.agg make_point (const i32 3) (const i32 4))))
    (println (ffi.get p1 x))
    (let p2 (unsafe (call.extern example.agg make_point (const i32 3) (const i32 4))))
    (println (ffi.get p2 y))
    (println (unsafe (call.extern example.agg point_sum
      (ffi.make example.agg point (field x (const i32 5)) (field y (const i32 6))))))
    (let pa (unsafe (call.extern example.agg point_add
      (ffi.make example.agg point (field x (const i32 1)) (field y (const i32 2)))
      (ffi.make example.agg point (field x (const i32 10)) (field y (const i32 20))))))
    (println (ffi.get pa x))
    (let pb (unsafe (call.extern example.agg point_add
      (ffi.make example.agg point (field x (const i32 1)) (field y (const i32 2)))
      (ffi.make example.agg point (field x (const i32 10)) (field y (const i32 20))))))
    (println (ffi.get pb y))
    (println (unsafe (call.extern example.agg point_cref_sum (ptr.null i32))))
    (println (unsafe (call.extern example.agg coord_ptr_sum (ptr.null i32))))
    (println (unsafe (call.extern example.agg coord_chain (const i32 77))))
    (println (unsafe (call.extern example.agg ccoord_read (ptr.null i32))))
    (let b (unsafe (call.extern example.agg body_make
      (const u32 9)
      (ffi.make example.agg point (field x (const i32 7)) (field y (const i32 8))))))
    (println (ffi.get b flags))
    (let b2 (unsafe (call.extern example.agg body_make
      (const u32 9)
      (ffi.make example.agg point (field x (const i32 7)) (field y (const i32 8))))))
    (println (ffi.get (ffi.get b2 pos) x))
    (println (unsafe (call.extern example.agg point_sum_ptr (ptr.null i32))))
    (println (unsafe (call.extern example.agg body_sum
      (ffi.make example.agg body (field flags (const u32 5))
        (field pos (ffi.make example.agg point (field x (const i32 1)) (field y (const i32 2))))))))
    (println (unsafe (call.extern example.agg body_sum_ptr (ptr.null i32))))
    (let nn (unsafe (call.extern example.agg node_null)))
    (println (unsafe (call.extern example.agg node_sum nn)))
    (println (unsafe (call.extern example.agg node_value (ptr.null i32))))
    (let ln (unsafe (call.extern example.agg later_null)))
    (println (unsafe (call.extern example.agg later_value ln)))
    (let vi (unsafe (call.extern example.agg value_make_i (const i32 123))))
    (println (unsafe (call.extern example.agg value_get_i vi)))
    (println (unsafe (call.extern example.agg value_get_f
      (ffi.make example.agg value (field f (const f32 1.5))))))
    (println (unsafe (call.extern example.agg value_get_i
      (ffi.make example.agg value (field f (const f32 1.5))))))
    (println (unsafe (call.extern example.agg color_next (const i32 -1))))
    (println (unsafe (call.extern example.agg color_next (const i32 0))))
    (let cc (unsafe (call.extern example.agg color_from_code (const i32 -1))))
    (println (unsafe (call.extern example.agg color_value cc)))
    (let st (unsafe (call.extern example.agg status_get (const i32 2))))
    (println st)
    (println (unsafe (call.extern example.agg mode_next (const i32 0))))
    (println (unsafe (call.extern example.agg mode_next (const i32 5))))
    (println (unsafe (call.extern example.agg opaque_is_null (ptr.null i32))))
    (unsafe (call.extern example.agg touch_opaque (ptr.null i32)))
    (return (const i32 0))))
''')
    expected = (b"3\n4\n11\n11\n22\n-2\n-3\n77\n-4\n9\n7\n-1\n8\n-1\n"
                b"0\n-1\n-5\n123\n1.5\n1069547520\n0\n7\n-1\n65535\n"
                b"5\n6\n1\n")

    chk = run([ANLANG, "ffi-check", ABI, binding, src])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated aggregate binding", chk)
    CHECK_COUNT += 1

    ir = run([ANLANG, "ffi-run", ABI, binding, src])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected + b"0\n":
        fail("ffi-run generated aggregate binding mismatch", ir)

    ll = TMP / "agg_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, src, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated aggregate binding", em)
    exe = TMP / "agg_app.bin"
    cc = run([CLANG, "-O2", ll, "-o", exe, f"-L{TMP}", "-lagg",
              f"-Wl,-rpath,{TMP}", "-lm", "-ldl"])
    if cc.returncode != 0 or cc.stderr:
        fail("clang link generated aggregate binding IR", cc)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected:
        fail("native generated aggregate binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected!r}")

    static_exe = TMP / "agg_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, agg_static, "-o", static_exe,
                "-lm", "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated aggregate binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected:
        fail("native static generated aggregate binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected!r}")
    readelf = shutil.which("readelf")
    if readelf is not None:
        de = run([readelf, "-d", static_exe])
        if de.returncode != 0 or b"libagg" in de.stdout:
            fail("static aggregate binary has dynamic libagg dependency",
                 de, extra=de.stdout.decode("utf-8", "replace"))

    expect_aggregate_tamper_rejections(binding, src)


def expect_aggregate_tamper_rejections(binding, src):
    original = binding.read_text()

    def tamper(name, text):
        if text == original:
            fail(f"aggregate tamper {name}: substitution did not change binding")
        path = TMP / f"tamper_agg_{name}.anlbind"
        path.write_text(text)
        return path

    size = tamper("layout_size", original.replace(
        "(layout-check (size 8) (align 4) (offset x 0) (offset y 4))",
        "(layout-check (size 12) (align 4) (offset x 0) (offset y 4))", 1))
    ffi_reject("aggregate layout size tamper",
               [ANLANG, "ffi-check", ABI, size, src],
               "E_FFI_ABI", "layout-check size mismatch")

    offset = tamper("layout_offset", original.replace(
        "(offset y 4)", "(offset y 0)", 1))
    ffi_reject("aggregate layout offset tamper",
               [ANLANG, "ffi-check", ABI, offset, src],
               "E_FFI_ABI", "layout-check field offset mismatch")

    underlying = tamper("enum_underlying", original.replace(
        "(underlying c-ushort)", "(underlying c-int)", 1))
    ffi_reject("aggregate enum underlying size tamper",
               [ANLANG, "ffi-check", ABI, underlying, src],
               "E_FFI_ABI", "layout-check size mismatch")

    enum_range = tamper("enum_range", original.replace(
        "(value status_err 65535)", "(value status_err 65536)", 1))
    ffi_reject("aggregate enum value range tamper",
               [ANLANG, "ffi-check", ABI, enum_range, src],
               "E_FFI_ABI", "enum value out of range for underlying type")

    enum_dup = tamper("enum_dup", original.replace(
        "(value blue 7)", "(value green 7)", 1))
    ffi_reject("aggregate duplicate enum value tamper",
               [ANLANG, "ffi-check", ABI, enum_dup, src],
               "E_FFI_ABI", "duplicate enum value name")

    field_dup = tamper("field_dup", original.replace(
        "(field y c-int32)", "(field x c-int32)", 1))
    ffi_reject("aggregate duplicate field tamper",
               [ANLANG, "ffi-check", ABI, field_dup, src],
               "E_FFI_ABI", "duplicate field name")

    missing_type = tamper("missing_type", original.replace(
        "(type struct point", "(type struct missing_point", 1))
    ffi_reject("aggregate missing named type tamper",
               [ANLANG, "ffi-check", ABI, missing_type, src],
               "E_FFI_ABI", "unknown FFI type name")


def expect_callbacks():
    global CHECK_COUNT
    cb_header = TMP / "cbgen.h"
    cb_header.write_text(CALLBACK_HEADER)
    cb_src = TMP / "cbgen.c"
    cb_src.write_text(CALLBACK_LIB_C)
    cb_lib = TMP / "libcbgen.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23", "-I", TMP, cb_src,
              "-o", cb_lib])
    if cc.returncode != 0:
        fail("compile callback test C library", cc)
    cb_obj = TMP / "cbgen.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23", "-I", TMP,
                  cb_src, "-o", cb_obj])
    if cc_obj.returncode != 0:
        fail("compile static callback test C object", cc_obj)
    cb_static = TMP / "libcbgen.a"
    ar = run([AR, "rcs", cb_static, cb_obj])
    if ar.returncode != 0:
        fail("archive static callback test C library", ar)

    binding = TMP / "cbgen.anlbind"
    p = bindgen(cb_header, binding, link_name="cbgen",
                runtime_name=str(cb_lib), binding_id="example.cbgen")
    if p.returncode != 0:
        fail("bindgen callback positive", p)
    text = binding.read_text()

    type_names = re.findall(
        r"^    \(type (?:struct|union|enum|opaque) ([a-z0-9_]+)", text, re.M)
    if type_names != ["cb_mode", "handler"]:
        fail(f"unexpected callback type set/order: {type_names!r}", extra=text)
    fn_names = re.findall(r"^    \(fn ([a-z0-9_]+)\n", text, re.M)
    if fn_names != sorted(fn_names):
        fail("bindgen callback function order is not sorted", extra=text)

    required = [
        "(type enum cb_mode\n"
        "      (underlying c-int)\n"
        "      (value cb_mode_add 0)\n"
        "      (value cb_mode_sub 1)\n"
        "      (layout-check (size 4) (align 4)))",
        "(type struct handler\n"
        "      (field tag c-int32)\n"
        "      (field run (fnptr (params c-int32) (ret c-int32)))\n"
        "      (field count c-int32)\n"
        "      (layout-check (size 24) (align 8) "
        "(offset tag 0) (offset run 8) (offset count 16)))",
        "(params (cb (fnptr (params c-int32) (ret c-int32))) (x c-int32))",
        "(params (cb (fnptr (params c-int32 c-int32) (ret c-int32))) "
        "(a c-int32) (b c-int32))",
        "(params (cb (fnptr (params c-double) (ret c-double))) (x c-double))",
        "(params (cb (fnptr (params cb_mode) (ret cb_mode))) (code c-int32))",
        "(params (cb (fnptr (params c-int32) (ret c-void))) (x c-int32))",
        "(params (cb (fnptr (params (ptr-const c-char)) "
        "(ret (ptr-const c-char)))) (s (ptr-const c-char)))",
        "(params (h (ptr-const handler)) (x c-int32))",
        "(ret (ptr-const handler))",
        "(ret (ptr-const c-char))",
    ]
    for needle in required:
        if needle not in text:
            fail(f"bindgen callback output missing {needle!r}", extra=text)
    for leaked in ("int_cb_t", "notify_cb_t", "name_cb_t", "pair_cb_t",
                   "mode_cb_t", "cb_mode_t"):
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(leaked)}(?![A-Za-z0-9_])",
                     text):
            fail(f"bindgen callback output leaks typedef name {leaked!r}",
                 extra=text)

    header_lines = CALLBACK_HEADER.splitlines()
    first_proto = next(
        i for i, ln in enumerate(header_lines)
        if ln.startswith("int32_t apply_cb("))
    proto_lines = [ln for ln in header_lines[first_proto:] if ln.strip()]
    reordered = "\n".join(header_lines[:first_proto] +
                          list(reversed(proto_lines))) + "\n"
    cb_header2 = TMP / "cbgen_reordered.h"
    cb_header2.write_text(reordered)
    binding2 = TMP / "cbgen2.anlbind"
    p2 = bindgen(cb_header2, binding2, link_name="cbgen",
                 runtime_name=str(cb_lib), binding_id="example.cbgen")
    if p2.returncode != 0:
        fail("bindgen callback reordered header", p2)
    if binding2.read_bytes() != binding.read_bytes():
        fail("bindgen callback output is not deterministic under reordering",
             extra=binding2.read_text())

    # Direct declarator forms (typedef, direct parameter, direct struct field,
    # typedef alias chain, zero-parameter forms, pointer return) all emit an
    # inline normalized `(fnptr ...)`.
    forms = [
        ("typedef_only",
         "typedef int (*cb)(int);\n"
         "int apply(cb f, int x);\n",
         ["(params (f (fnptr (params c-int) (ret c-int))) (x c-int))"],
         ["cb"]),
        ("direct_param",
         "int apply(int (*cb)(int, double), int x);\n",
         ["(params (cb (fnptr (params c-int c-double) (ret c-int))) "
          "(x c-int))"],
         []),
        ("direct_field",
         "struct ops {\n"
         "  void (*cb)(int);\n"
         "  int tag;\n"
         "};\n"
         "int use_ops(const struct ops *p);\n",
         ["(field cb (fnptr (params c-int) (ret c-void)))",
          "(layout-check (size 16) (align 8) "
          "(offset cb 0) (offset tag 8))"],
         []),
        ("typedef_alias",
         "typedef int (*cb)(int);\n"
         "typedef cb cb_alias;\n"
         "int apply(cb_alias f, int x);\n",
         ["(params (f (fnptr (params c-int) (ret c-int))) (x c-int))"],
         ["cb", "cb_alias"]),
        ("zero_params",
         "typedef void (*on_event_t)(void);\n"
         "void on_event(on_event_t cb);\n"
         "int on_empty(int (*cb)());\n",
         ["(params (cb (fnptr (params) (ret c-void))))",
          "(params (cb (fnptr (params) (ret c-int))))"],
         ["on_event_t"]),
        ("pointer_return",
         "typedef int *(*retptr_t)(int);\n"
         "int call_ret(retptr_t cb, int x);\n",
         ["(params (cb (fnptr (params c-int) (ret (ptr c-int)))) "
          "(x c-int))"],
         ["retptr_t"]),
    ]
    for label, header_text, needles, leaked_names in forms:
        path = TMP / f"cbform_{label}.h"
        path.write_text(header_text)
        fp = bindgen(path, None, link_name="form",
                     runtime_name=str(cb_lib), binding_id="example.form")
        if fp.returncode != 0:
            fail(f"bindgen callback form {label}", fp)
        out_text = fp.stdout.decode()
        for needle in needles:
            if needle not in out_text:
                fail(f"bindgen callback form {label} missing {needle!r}",
                     extra=out_text)
        for leaked in leaked_names:
            if re.search(
                    rf"(?<![A-Za-z0-9_]){re.escape(leaked)}(?![A-Za-z0-9_])",
                    out_text):
                fail(f"bindgen callback form {label} leaks {leaked!r}",
                     extra=out_text)
        CHECK_COUNT += 1

    CHECK_COUNT += 1
    return binding, cb_lib, cb_static


def expect_callback_consumption(binding, cb_lib, cb_static):
    global CHECK_COUNT
    src = TMP / "cb_app.anl"
    src.write_text('''(anl 1 (module cbgen.app)
  (fn cb_inc (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 1))))
  (fn cb_add (params (a i32) (b i32)) (ret i32) (effects) (export c)
    (return (add a b)))
  (fn cb_scale (params (x f64)) (ret f64) (effects) (export c)
    (return (fmul x (const f64 2.5))))
  (fn cb_mode (params (m i32)) (ret i32) (effects) (export c)
    (return (add m (const i32 1))))
  (fn cb_notify (params (x i32)) (ret unit)
    (effects io alloc abort task) (export c)
    (unsafe (call.extern example.cbgen record_value x))
    (return))
  (fn main (params) (ret i32) (effects io alloc abort task)
    (let f (unsafe (export.fnptr cb_inc)))
    (let f2 (unsafe (export.fnptr cb_add)))
    (let fd (unsafe (export.fnptr cb_scale)))
    (let fm (unsafe (export.fnptr cb_mode)))
    (let fnc (unsafe (export.fnptr cb_notify)))
    (println (unsafe (call.extern example.cbgen apply_cb
      f (const i32 41))))
    (println (unsafe (call.extern example.cbgen apply_cb2
      f2 (const i32 3) (const i32 5))))
    (println (unsafe (call.extern example.cbgen apply_cb_double
      fd (const f64 2.0))))
    (println (unsafe (call.extern example.cbgen apply_typedef
      f (const i32 9))))
    (println (unsafe (call.extern example.cbgen apply_pair
      f2 (const i32 10) (const i32 20))))
    (println (unsafe (call.extern example.cbgen apply_mode
      fm (const i32 1))))
    (unsafe (call.extern example.cbgen call_notify
      fnc (const i32 77)))
    (println (unsafe (call.extern example.cbgen record_get)))
    (let hp (unsafe (call.extern example.cbgen handler_default)))
    (println (unsafe (call.extern example.cbgen handler_invoke
      hp (const i32 4))))
    (return (const i32 0))))
''')
    expected = b"42\n8\n5\n10\n30\n2\n77\n24\n"

    chk = run([ANLANG, "ffi-check", ABI, binding, src])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated callback binding", chk)
    CHECK_COUNT += 1

    ir = run([ANLANG, "ffi-run", ABI, binding, src])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected + b"0\n":
        fail("ffi-run generated callback binding mismatch", ir)

    ll = TMP / "cb_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, src, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated callback binding", em)
    exe = TMP / "cb_app.bin"
    cc = run([CLANG, "-O2", ll, "-o", exe, f"-L{TMP}", "-lcbgen",
              f"-Wl,-rpath,{TMP}", "-lm", "-ldl"])
    if cc.returncode != 0 or cc.stderr:
        fail("clang link generated callback binding IR", cc)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected:
        fail("native generated callback binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected!r}")

    static_exe = TMP / "cb_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, cb_static, "-o", static_exe,
                "-lm", "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated callback binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected:
        fail("native static generated callback binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected!r}")
    readelf = shutil.which("readelf")
    if readelf is not None:
        de = run([readelf, "-d", static_exe])
        if de.returncode != 0 or b"libcbgen" in de.stdout:
            fail("static callback binary has dynamic libcbgen dependency",
                 de, extra=de.stdout.decode("utf-8", "replace"))

    original = binding.read_text()

    def tamper(name, text):
        if text == original:
            fail(f"callback tamper {name}: substitution did not change binding")
        path = TMP / f"tamper_cb_{name}.anlbind"
        path.write_text(text)
        return path

    sig = tamper("signature", original.replace(
        "(params (cb (fnptr (params c-int32) (ret c-int32))) (x c-int32))",
        "(params (cb (fnptr (params c-int32 c-int32) (ret c-int32))) "
        "(x c-int32))", 1))
    ffi_reject("callback binding signature tamper",
               [ANLANG, "ffi-check", ABI, sig, src],
               "E_TYPE_MISMATCH", "callback signature does not match binding")

    offset = tamper("layout_offset", original.replace(
        "(offset run 8)", "(offset run 4)", 1))
    ffi_reject("callback binding field offset tamper",
               [ANLANG, "ffi-check", ABI, offset, src],
               "E_FFI_ABI", "layout-check field offset mismatch")


ARR_HEADER = '''#include <stdint.h>
#include <stddef.h>

typedef int arr4[4];
typedef int *arrp[4];
typedef const int carr[4];
typedef int **ipp;
typedef const int **cpp;
typedef int * const cpi;
typedef const int *pci;
typedef cpi *pcpi;
typedef pci *ppci;
typedef arr4 arr4_alias;
typedef int arr2d_t[2][3];

struct point {
  int32_t x;
  int32_t y;
};

struct matrix {
  int m[2][3];
  int32_t magic;
};
typedef struct matrix matrix_t;

struct board {
  arr2d_t cells;
};

struct line {
  struct point ends[2];
  int32_t count;
};

enum color {
  color_red = 1,
  color_blue = 4,
};

struct palette {
  enum color colors[3];
  int32_t n;
};

struct node {
  int32_t value;
  struct node *next;
};

union payload {
  int32_t words[2];
  double d;
};

struct with_ptrs {
  int **pp;
  const int **cpptr;
  int *arr[2];
  arr4 nums;
};

int *arr_data(void);
int **ptr_arr_data(void);
int32_t arr_sum(arr4 values);
int32_t carr_sum(carr values);
int32_t ptr_arr_sum(arrp values);
int32_t arr_param_decay(int values[4], const int cvalues[], arr4_alias values2, int *ptrs[2]);
matrix_t matrix_make(int32_t base);
int32_t matrix_sum(matrix_t m);
int32_t board_sum(struct board b);
struct line line_make(int32_t a, int32_t b);
int32_t line_sum(struct line l);
struct palette palette_make(int32_t a);
int32_t palette_sum(struct palette p);
struct with_ptrs with_ptrs_make(void);
int32_t with_ptrs_sum(struct with_ptrs w);
int **pp_global(void);
int pp_value(const int **pp);
int32_t nested_ptr_value(int **pp);
int ***ppp_null(void);
const char *const *strvec_null(void);
int32_t apply_cb_arr(int32_t (*cb)(int32_t[4]), int32_t base);
int32_t apply_cb_pp(int32_t (*cb)(const int **), int32_t value);
'''

ARR_LIB_C = '''#include "arrgen.h"
#include <stddef.h>

static int g_arr[4] = {1, 2, 3, 4};
static int *g_ptrs[2] = {&g_arr[0], &g_arr[3]};
static int g_pp_val = 42;
static int *g_pp_slot = &g_pp_val;
static const int g_cval = 7;
static const int *g_cp_slot = &g_cval;

int *arr_data(void) { return g_arr; }
int **ptr_arr_data(void) { return g_ptrs; }
int32_t arr_sum(arr4 values) {
  return values[0] + values[1] + values[2] + values[3];
}
int32_t carr_sum(carr values) {
  return values[0] + values[1] + values[2] + values[3];
}
int32_t ptr_arr_sum(arrp values) {
  return (values[0] ? *values[0] : 0) + (values[1] ? *values[1] : 0);
}
int32_t arr_param_decay(int values[4], const int cvalues[],
                        arr4_alias values2, int *ptrs[2]) {
  return values[0] + values[1] + values[2] + values[3] +
         cvalues[0] + cvalues[1] + cvalues[2] + cvalues[3] +
         values2[0] + values2[3] +
         (ptrs[0] ? *ptrs[0] : 0) + (ptrs[1] ? *ptrs[1] : 0);
}
matrix_t matrix_make(int32_t base) {
  matrix_t r;
  for (int i = 0; i < 2; ++i) {
    for (int j = 0; j < 3; ++j) r.m[i][j] = base + i * 3 + j;
  }
  r.magic = base * 10;
  return r;
}
int32_t matrix_sum(matrix_t m) {
  int32_t sum = m.magic;
  for (int i = 0; i < 2; ++i) {
    for (int j = 0; j < 3; ++j) sum += m.m[i][j];
  }
  return sum;
}
int32_t board_sum(struct board b) {
  int32_t sum = 0;
  for (int i = 0; i < 2; ++i) {
    for (int j = 0; j < 3; ++j) sum += b.cells[i][j];
  }
  return sum;
}
struct line line_make(int32_t a, int32_t b) {
  struct line l;
  l.ends[0].x = a;
  l.ends[0].y = b;
  l.ends[1].x = a + 1;
  l.ends[1].y = b + 1;
  l.count = a + b;
  return l;
}
int32_t line_sum(struct line l) {
  return l.ends[0].x + l.ends[0].y + l.ends[1].x + l.ends[1].y + l.count;
}
struct palette palette_make(int32_t a) {
  struct palette p;
  p.colors[0] = color_red;
  p.colors[1] = color_blue;
  p.colors[2] = color_red;
  p.n = a;
  return p;
}
int32_t palette_sum(struct palette p) {
  return (int32_t)p.colors[0] + (int32_t)p.colors[1] * 10 +
         (int32_t)p.colors[2] * 100 + p.n;
}
struct with_ptrs with_ptrs_make(void) {
  struct with_ptrs w;
  w.pp = &g_pp_slot;
  w.cpptr = &g_cp_slot;
  w.arr[0] = &g_arr[0];
  w.arr[1] = NULL;
  w.nums[0] = 1;
  w.nums[1] = 2;
  w.nums[2] = 3;
  w.nums[3] = 4;
  return w;
}
int32_t with_ptrs_sum(struct with_ptrs w) {
  int32_t sum = 0;
  if (w.pp && *w.pp) sum += **w.pp;
  if (w.cpptr && *w.cpptr) sum += **w.cpptr;
  if (w.arr[0]) sum += *w.arr[0];
  if (w.arr[1]) sum += *w.arr[1];
  sum += w.nums[0] + w.nums[1] + w.nums[2] + w.nums[3];
  return sum;
}
int **pp_global(void) { return &g_pp_slot; }
int pp_value(const int **pp) { return (pp && *pp) ? **pp : -1; }
int32_t nested_ptr_value(int **pp) { return (pp && *pp) ? **pp : -2; }
int ***ppp_null(void) { return NULL; }
const char *const *strvec_null(void) { return NULL; }
int32_t apply_cb_arr(int32_t (*cb)(int32_t[4]), int32_t base) {
  int32_t v[4] = {base, base + 1, base + 2, base + 3};
  return cb(v);
}
int32_t apply_cb_pp(int32_t (*cb)(const int **), int32_t value) {
  const int *inner = &value;
  const int **pp = &inner;
  return cb(pp);
}
'''


def expect_arrays_and_pointers():
    global CHECK_COUNT, NEG_COUNT
    arr_header = TMP / "arrgen.h"
    arr_header.write_text(ARR_HEADER)
    arr_src = TMP / "arrgen.c"
    arr_src.write_text(ARR_LIB_C)
    arr_lib = TMP / "libarrgen.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23", "-I", TMP, arr_src,
              "-o", arr_lib])
    if cc.returncode != 0:
        fail("compile array/pointer test C library", cc)
    obj = TMP / "arrgen.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23", "-I", TMP,
                  arr_src, "-o", obj])
    if cc_obj.returncode != 0:
        fail("compile static array/pointer test C object", cc_obj)
    arr_static = TMP / "libarrgen.a"
    ar = run([AR, "rcs", arr_static, obj])
    if ar.returncode != 0:
        fail("archive array/pointer test C library", ar)

    binding = TMP / "arrgen.anlbind"
    p = bindgen(arr_header, binding, link_name="arrgen",
                runtime_name=str(arr_lib), binding_id="example.arr")
    if p.returncode != 0:
        fail("bindgen array/pointer positive", p)
    text = binding.read_text()

    type_names = re.findall(
        r"^    \(type (?:struct|union|enum|opaque) ([a-z0-9_]+)", text, re.M)
    if type_names != ["board", "color", "line", "matrix", "node", "palette",
                      "payload", "point", "with_ptrs"]:
        fail(f"unexpected array/pointer type set/order: {type_names!r}",
             extra=text)
    fn_names = re.findall(r"^    \(fn ([a-z0-9_]+)\n", text, re.M)
    if fn_names != sorted(fn_names):
        fail("bindgen array/pointer function order is not sorted", extra=text)

    required = [
        "(type struct board\n"
        "      (field cells (array (array c-int 3) 2))\n"
        "      (layout-check (size 24) (align 4) (offset cells 0)))",
        "(type struct line\n"
        "      (field ends (array point 2))\n"
        "      (field count c-int32)\n"
        "      (layout-check (size 20) (align 4) "
        "(offset ends 0) (offset count 16)))",
        "(type struct matrix\n"
        "      (field m (array (array c-int 3) 2))\n"
        "      (field magic c-int32)\n"
        "      (layout-check (size 28) (align 4) "
        "(offset m 0) (offset magic 24)))",
        "(type struct palette\n"
        "      (field colors (array color 3))\n"
        "      (field n c-int32)\n"
        "      (layout-check (size 16) (align 4) "
        "(offset colors 0) (offset n 12)))",
        "(type union payload\n"
        "      (field words (array c-int32 2))\n"
        "      (field d c-double)\n"
        "      (layout-check (size 8) (align 8) "
        "(offset words 0) (offset d 0)))",
        "(type struct with_ptrs\n"
        "      (field pp (ptr (ptr c-int)))\n"
        "      (field cpptr (ptr (ptr-const c-int)))\n"
        "      (field arr (array (ptr c-int) 2))\n"
        "      (field nums (array c-int 4))\n"
        "      (layout-check (size 48) (align 8) "
        "(offset pp 0) (offset cpptr 8) (offset arr 16) "
        "(offset nums 32)))",
        "(params (values (ptr c-int)))\n      (ret c-int32)",
        "(params (values (ptr-const c-int)))\n      (ret c-int32)",
        "(params (values (ptr (ptr c-int))))\n      (ret c-int32)",
        "(params (values (ptr c-int)) (cvalues (ptr-const c-int)) "
        "(values2 (ptr c-int)) (ptrs (ptr (ptr c-int))))",
        "(params (m matrix))\n      (ret c-int32)",
        "(params (base c-int32))\n      (ret matrix)",
        "(params (b board))\n      (ret c-int32)",
        "(params (l line))\n      (ret c-int32)",
        "(params (p palette))\n      (ret c-int32)",
        "(params (w with_ptrs))\n      (ret c-int32)",
        "(ret with_ptrs)",
        "(ret (ptr (ptr c-int)))",
        "(params (pp (ptr (ptr-const c-int))))\n      (ret c-int)",
        "(params (pp (ptr (ptr c-int))))\n      (ret c-int32)",
        "(ret (ptr (ptr (ptr c-int))))",
        "(ret (ptr-const (ptr-const c-char)))",
        "(params (cb (fnptr (params (ptr c-int32)) (ret c-int32))) "
        "(base c-int32))",
        "(params (cb (fnptr (params (ptr (ptr-const c-int))) "
        "(ret c-int32))) (value c-int32))",
    ]
    for needle in required:
        if needle not in text:
            fail(f"bindgen array/pointer output missing {needle!r}",
                 extra=text)
    for leaked in ("arr4", "arrp", "carr", "ipp", "cpp", "cpi", "pci",
                   "pcpi", "ppci", "arr4_alias", "arr2d_t", "matrix_t"):
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(leaked)}(?![A-Za-z0-9_])",
                     text):
            fail(f"bindgen array/pointer output leaks typedef name {leaked!r}",
                 extra=text)

    header_lines = ARR_HEADER.splitlines()
    first_proto = next(
        i for i, ln in enumerate(header_lines)
        if ln.startswith("int *arr_data("))
    proto_lines = [ln for ln in header_lines[first_proto:] if ln.strip()]
    reordered = "\n".join(header_lines[:first_proto] +
                          list(reversed(proto_lines))) + "\n"
    arr_header2 = TMP / "arrgen_reordered.h"
    arr_header2.write_text(reordered)
    binding2 = TMP / "arrgen2.anlbind"
    p2 = bindgen(arr_header2, binding2, link_name="arrgen",
                 runtime_name=str(arr_lib), binding_id="example.arr")
    if p2.returncode != 0:
        fail("bindgen array/pointer reordered header", p2)
    if binding2.read_bytes() != binding.read_bytes():
        fail("bindgen array/pointer output is not deterministic under "
             "reordering", extra=binding2.read_text())

    const_header = TMP / "arrconst.h"
    const_header.write_text(
        "typedef int **ipp;\n"
        "typedef const int **cpp;\n"
        "typedef int * const cpi;\n"
        "typedef const int *pci;\n"
        "typedef cpi *pcpi;\n"
        "typedef pci *ppci;\n"
        "typedef int arr4[4];\n"
        "typedef const int carr[4];\n"
        "void f1(ipp p, cpp q, pcpi r, ppci s);\n"
        "void f2(int * const *a, const int * const *b, "
        "int ** const c, const int ** const d);\n"
        "void f3(int * const e, const int * const f);\n"
        "void f4(const arr4 g, arr4 const h);\n"
        "void f5(const carr i);\n")
    pc = bindgen(const_header, None, link_name="const",
                 runtime_name=str(arr_lib), binding_id="example.const")
    if pc.returncode != 0:
        fail("bindgen const pointer/array forms", pc)
    const_text = pc.stdout.decode()
    const_needles = [
        "(params (p (ptr (ptr c-int))) (q (ptr (ptr-const c-int))) "
        "(r (ptr-const (ptr c-int))) (s (ptr (ptr-const c-int))))",
        "(params (a (ptr-const (ptr c-int))) "
        "(b (ptr-const (ptr-const c-int))) "
        "(c (ptr (ptr c-int))) (d (ptr (ptr-const c-int))))",
        "(params (e (ptr c-int)) (f (ptr-const c-int)))",
        "(params (g (ptr-const c-int)) (h (ptr-const c-int)))",
        "(params (i (ptr-const c-int)))",
    ]
    for needle in const_needles:
        if needle not in const_text:
            fail(f"bindgen const form missing {needle!r}", extra=const_text)
    for leaked in ("ipp", "cpp", "cpi", "pci", "pcpi", "ppci", "arr4",
                   "carr"):
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(leaked)}(?![A-Za-z0-9_])",
                     const_text):
            fail(f"bindgen const form leaks {leaked!r}", extra=const_text)
    CHECK_COUNT += 1

    src = TMP / "arr_app.anl"
    src.write_text('''(anl 1 (module arrgen.app)
  (fn cb_arr (params (p (rawptr u8))) (ret i32) (effects) (safety unsafe)
    (export c)
    (return (const i32 33)))
  (fn cb_pp (params (p (rawptr u8))) (ret i32) (effects) (safety unsafe)
    (export c)
    (return (const i32 44)))
  (fn main (params) (ret i32) (effects io alloc abort task)
    (let data (unsafe (call.extern example.arr arr_data)))
    (println (unsafe (call.extern example.arr arr_sum data)))
    (println (unsafe (call.extern example.arr carr_sum data)))
    (let ptrs (unsafe (call.extern example.arr ptr_arr_data)))
    (println (unsafe (call.extern example.arr ptr_arr_sum ptrs)))
    (println (unsafe (call.extern example.arr arr_param_decay
      data data data ptrs)))
    (let m (unsafe (call.extern example.arr matrix_make (const i32 10))))
    (println (unsafe (call.extern example.arr matrix_sum m)))
    (println (unsafe (call.extern example.arr matrix_sum
      (ffi.make example.arr matrix
        (field m (array (array i32 3)
          (array i32 (const i32 1) (const i32 2) (const i32 3))
          (array i32 (const i32 4) (const i32 5) (const i32 6))))
        (field magic (const i32 100))))))
    (println (unsafe (call.extern example.arr board_sum
      (ffi.make example.arr board
        (field cells (array (array i32 3)
          (array i32 (const i32 1) (const i32 2) (const i32 3))
          (array i32 (const i32 4) (const i32 5) (const i32 6))))))))
    (let l (unsafe (call.extern example.arr line_make
      (const i32 3) (const i32 4))))
    (println (unsafe (call.extern example.arr line_sum l)))
    (let pal (unsafe (call.extern example.arr palette_make (const i32 5))))
    (println (unsafe (call.extern example.arr palette_sum pal)))
    (let pp (unsafe (call.extern example.arr pp_global)))
    (println (unsafe (ptr.is_null pp)))
    (let wp (unsafe (call.extern example.arr with_ptrs_make)))
    (let wpp (ffi.get wp pp))
    (println (unsafe (ptr.is_null wpp)))
    (let wm (unsafe (call.extern example.arr with_ptrs_make)))
    (println (unsafe (call.extern example.arr with_ptrs_sum wm)))
    (println (unsafe (call.extern example.arr pp_value pp)))
    (println (unsafe (call.extern example.arr nested_ptr_value pp)))
    (let ppp (unsafe (call.extern example.arr ppp_null)))
    (println (unsafe (ptr.is_null ppp)))
    (let sv (unsafe (call.extern example.arr strvec_null)))
    (println (unsafe (ptr.is_null sv)))
    (let cb1 (unsafe (export.fnptr cb_arr)))
    (println (unsafe (call.extern example.arr apply_cb_arr cb1
      (const i32 5))))
    (let cb2 (unsafe (export.fnptr cb_pp)))
    (println (unsafe (call.extern example.arr apply_cb_pp cb2
      (const i32 9))))
    (return (const i32 0))))
''')
    expected = (b"10\n10\n5\n30\n175\n121\n21\n23\n146\nfalse\nfalse\n60\n"
                b"42\n42\ntrue\ntrue\n33\n44\n")

    chk = run([ANLANG, "ffi-check", ABI, binding, src])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated array/pointer binding", chk)
    CHECK_COUNT += 1

    ir = run([ANLANG, "ffi-run", ABI, binding, src])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected + b"0\n":
        fail("ffi-run generated array/pointer binding mismatch", ir)

    ll = TMP / "arr_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, src, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated array/pointer binding", em)
    exe = TMP / "arr_app.bin"
    cc = run([CLANG, "-O2", ll, "-o", exe, f"-L{TMP}", "-larrgen",
              f"-Wl,-rpath,{TMP}", "-lm", "-ldl"])
    if cc.returncode != 0 or cc.stderr:
        fail("clang link generated array/pointer binding IR", cc)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected:
        fail("native generated array/pointer binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected!r}")

    static_exe = TMP / "arr_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, arr_static, "-o", static_exe,
                "-lm", "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated array/pointer IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected:
        fail("native static generated array/pointer mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected!r}")
    readelf = shutil.which("readelf")
    if readelf is not None:
        de = run([readelf, "-d", static_exe])
        if de.returncode != 0 or b"libarrgen" in de.stdout:
            fail("static array/pointer binary has dynamic libarrgen dependency",
                 de, extra=de.stdout.decode("utf-8", "replace"))

    original = binding.read_text()

    def tamper(name, text_value):
        if text_value == original:
            fail(f"array/pointer tamper {name}: substitution did not change "
                 "binding")
        path = TMP / f"tamper_arr_{name}.anlbind"
        path.write_text(text_value)
        return path

    size = tamper("layout_size", original.replace(
        "(size 28)", "(size 32)", 1))
    ffi_reject("array/pointer layout size tamper",
               [ANLANG, "ffi-check", ABI, size, src],
               "E_FFI_ABI", "layout-check size mismatch")

    offset = tamper("layout_offset", original.replace(
        "(offset cpptr 8)", "(offset cpptr 4)", 1))
    ffi_reject("array/pointer layout offset tamper",
               [ANLANG, "ffi-check", ABI, offset, src],
               "E_FFI_ABI", "layout-check field offset mismatch")

    arrlen = tamper("array_len", original.replace(
        "(field nums (array c-int 4))",
        "(field nums (array c-int 2))", 1))
    ffi_reject("array/pointer array length tamper",
               [ANLANG, "ffi-check", ABI, arrlen, src],
               "E_FFI_ABI", "layout-check size mismatch")

    zero = tamper("array_zero", original.replace(
        "(field nums (array c-int 4))",
        "(field nums (array c-int 0))", 1))
    ffi_reject("array/pointer zero length binding tamper",
               [ANLANG, "ffi-check", ABI, zero, src],
               "FORMAT", "invalid array type")

    badptr = tamper("const_pointer_arity", original.replace(
        "(field cpptr (ptr (ptr-const c-int)))",
        "(field cpptr (ptr-const))", 1))
    ffi_reject("array/pointer const pointer tamper",
               [ANLANG, "ffi-check", ABI, badptr, src],
               "FORMAT", "pointer type takes one argument")


def global_block(name, symbol, type_text, mutable):
    return (f'    (global {name}\n'
            f'      (symbol "{symbol}")\n'
            f'      (type {type_text})\n'
            f'      (mutable {mutable}))')


def expect_global_block(text, name, type_text, mutable, symbol=None):
    block = global_block(name, symbol or name, type_text, mutable)
    if block not in text:
        fail(f"bindgen global output missing {block!r}", extra=text)


def expect_globals():
    global CHECK_COUNT, NEG_COUNT
    header = TMP / "globals.h"
    header.write_text(GLOBALS_HEADER)
    src = TMP / "globals.c"
    src.write_text(GLOBALS_LIB_C)
    lib = TMP / "libglobals.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23", "-I", TMP, src,
              "-o", lib])
    if cc.returncode != 0:
        fail("compile globals test C library", cc)
    obj = TMP / "globals.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23", "-I", TMP, src,
                  "-o", obj])
    if cc_obj.returncode != 0:
        fail("compile static globals test C object", cc_obj)
    static_lib = TMP / "libglobals.a"
    ar = run([AR, "rcs", static_lib, obj])
    if ar.returncode != 0:
        fail("archive static globals test C library", ar)

    binding = TMP / "globals.anlbind"
    p = bindgen(header, binding, link_name="globals",
                runtime_name=str(lib), binding_id="example.globals")
    if p.returncode != 0:
        fail("bindgen globals positive", p)
    text = binding.read_text()

    type_names = re.findall(
        r"^    \(type (?:struct|union|enum|opaque) ([a-z0-9_]+)", text, re.M)
    if type_names != ["gcolor", "gopaque", "gpoint", "guint"]:
        fail(f"unexpected globals type set/order: {type_names!r}", extra=text)
    fn_names = re.findall(r"^    \(fn ([a-z0-9_]+)\n", text, re.M)
    expected_fns = ["globals_alt_slot", "globals_color_value",
                    "globals_name_default", "globals_name_len",
                    "globals_origin_sum", "globals_slot_value"]
    if fn_names != expected_fns:
        fail(f"unexpected globals function set/order: {fn_names!r}",
             extra=text)
    global_names = re.findall(r"^    \(global ([a-z0-9_]+)\n", text, re.M)
    expected_globals = sorted([
        "g_a", "g_b", "g_color", "g_const_color", "g_const_point",
        "g_counter", "g_extern_decl", "g_handle", "g_limit",
        "g_limit_after", "g_name", "g_origin", "g_pinned", "g_readonly_ptr",
        "g_ro_a", "g_ro_b", "g_slot", "g_slot_alias", "g_tentative",
        "g_typedef_const", "g_union",
    ])
    if global_names != expected_globals:
        fail(f"unexpected globals set/order: {global_names!r}", extra=text)
    if text.index("  (functions\n") > text.index("  (globals\n"):
        fail("bindgen globals section is emitted before functions", extra=text)
    if "(type opaque gopaque)" not in text:
        fail("bindgen globals header missing opaque pointer target type",
             extra=text)

    expected_blocks = [
        ("g_a", "c-int32", "true"),
        ("g_b", "c-int32", "true"),
        ("g_color", "gcolor", "true"),
        ("g_const_color", "gcolor", "false"),
        ("g_const_point", "gpoint", "false"),
        ("g_counter", "c-int32", "true"),
        ("g_extern_decl", "c-int32", "true"),
        ("g_handle", "(ptr gopaque)", "true"),
        ("g_limit", "c-int32", "false"),
        ("g_limit_after", "c-int32", "false"),
        ("g_name", "(ptr-const c-char)", "true"),
        ("g_origin", "gpoint", "true"),
        ("g_pinned", "(ptr c-int32)", "false"),
        ("g_readonly_ptr", "(ptr-const c-int32)", "true"),
        ("g_ro_a", "c-int32", "false"),
        ("g_ro_b", "(ptr-const c-int32)", "true"),
        ("g_slot", "(ptr c-int32)", "true"),
        ("g_slot_alias", "(ptr c-int32)", "true"),
        ("g_tentative", "c-int32", "true"),
        ("g_typedef_const", "c-int32", "false"),
        ("g_union", "guint", "true"),
    ]
    for name, type_text, mutable in expected_blocks:
        expect_global_block(text, name, type_text, mutable)

    # The old negative `extern int g;` is now a globals-only positive binding.
    single = TMP / "single_global.h"
    single.write_text("extern int g;\n")
    ps = bindgen(single, None, link_name="single", runtime_name="libsingle.so",
                 binding_id="example.single")
    if ps.returncode != 0:
        fail("bindgen single global positive", ps)
    single_text = ps.stdout.decode()
    if "(functions\n  )\n  (globals\n" not in single_text:
        fail("globals-only bindgen output missing empty functions section",
             extra=single_text)
    expect_global_block(single_text, "g", "c-int", "true")

    # Const/typedef/pointer mutability matrix (globals-only header).
    const_header = TMP / "globals_const.h"
    const_header.write_text(
        "typedef const int cint;\n"
        "typedef int *intp;\n"
        "typedef const int *cintp;\n"
        "extern const int gc1;\n"
        "extern int const gc2;\n"
        "extern cint gc3;\n"
        "extern int *const gc4;\n"
        "extern const int *gc5;\n"
        "extern intp gc6;\n"
        "extern const intp gc7;\n"
        "extern cintp gc8;\n"
        "extern int **const gc9;\n"
        "extern const int *const *gc10;\n"
        "extern int gc11, gc12;\n"
        "extern const int gc13, *gc14;\n")
    const_binding = TMP / "globals_const.anlbind"
    pc = bindgen(const_header, const_binding, link_name="gc",
                 runtime_name="libgc.so", binding_id="example.gc")
    if pc.returncode != 0:
        fail("bindgen const globals matrix", pc)
    const_text = const_binding.read_text()
    const_expected = [
        ("gc1", "c-int", "false"),
        ("gc2", "c-int", "false"),
        ("gc3", "c-int", "false"),
        ("gc4", "(ptr c-int)", "false"),
        ("gc5", "(ptr-const c-int)", "true"),
        ("gc6", "(ptr c-int)", "true"),
        ("gc7", "(ptr c-int)", "false"),
        ("gc8", "(ptr-const c-int)", "true"),
        ("gc9", "(ptr (ptr c-int))", "false"),
        ("gc10", "(ptr-const (ptr-const c-int))", "true"),
        ("gc11", "c-int", "true"),
        ("gc12", "c-int", "true"),
        ("gc13", "c-int", "false"),
        ("gc14", "(ptr-const c-int)", "true"),
    ]
    for name, type_text, mutable in const_expected:
        expect_global_block(const_text, name, type_text, mutable)

    # Declaration order must not affect generated bytes.
    order_a = TMP / "globals_order_a.h"
    order_a.write_text(
        "extern int g_first, g_second;\n"
        "extern const int g_fixed;\n"
        "extern int *g_ptr;\n")
    order_b = TMP / "globals_order_b.h"
    order_b.write_text(
        "extern int *g_ptr;\n"
        "extern const int g_fixed;\n"
        "extern int g_first, g_second;\n")
    pa = bindgen(order_a, None, link_name="go", runtime_name="libgo.so",
                 binding_id="example.go")
    pb = bindgen(order_b, None, link_name="go", runtime_name="libgo.so",
                 binding_id="example.go")
    if pa.returncode != 0 or pb.returncode != 0:
        fail("bindgen globals reorder positives", pa, pb)
    if pa.stdout != pb.stdout:
        fail("bindgen global output is not deterministic under declaration "
             "reordering", extra=pb.stdout.decode())

    app = TMP / "globals_app.anl"
    app.write_text('''(anl 1 (module globals.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (let c0 (unsafe (extern.global.get example.globals g_counter)))
    (println c0)
    (unsafe (extern.global.set example.globals g_counter (const i32 15)))
    (let c1 (unsafe (extern.global.get example.globals g_counter)))
    (println c1)
    (let e0 (unsafe (extern.global.get example.globals g_extern_decl)))
    (println e0)
    (unsafe (extern.global.set example.globals g_extern_decl (const i32 8)))
    (let e1 (unsafe (extern.global.get example.globals g_extern_decl)))
    (println e1)
    (let t0 (unsafe (extern.global.get example.globals g_tentative)))
    (println t0)
    (unsafe (extern.global.set example.globals g_tentative (const i32 7)))
    (let t1 (unsafe (extern.global.get example.globals g_tentative)))
    (println t1)
    (let l0 (unsafe (extern.global.get example.globals g_limit)))
    (println l0)
    (let l1 (unsafe (extern.global.get example.globals g_limit_after)))
    (println l1)
    (let l2 (unsafe (extern.global.get example.globals g_typedef_const)))
    (println l2)
    (let l3 (unsafe (extern.global.get example.globals g_ro_a)))
    (println l3)
    (let a0 (unsafe (extern.global.get example.globals g_a)))
    (println a0)
    (let b0 (unsafe (extern.global.get example.globals g_b)))
    (println b0)
    (unsafe (extern.global.set example.globals g_a (const i32 101)))
    (unsafe (extern.global.set example.globals g_b (const i32 202)))
    (let a1 (unsafe (extern.global.get example.globals g_a)))
    (println a1)
    (let b1 (unsafe (extern.global.get example.globals g_b)))
    (println b1)
    (let rop (unsafe (extern.global.get example.globals g_ro_b)))
    (println (unsafe (ptr.is_null rop)))
    (println (unsafe (call.extern example.globals globals_name_len)))
    (let np (unsafe (call.extern example.globals globals_name_default)))
    (unsafe (extern.global.set example.globals g_name np))
    (println (unsafe (call.extern example.globals globals_name_len)))
    (let nptr (unsafe (extern.global.get example.globals g_name)))
    (println (unsafe (ptr.is_null nptr)))
    (println (unsafe (call.extern example.globals globals_slot_value)))
    (let ap (unsafe (call.extern example.globals globals_alt_slot)))
    (unsafe (extern.global.set example.globals g_slot ap))
    (println (unsafe (call.extern example.globals globals_slot_value)))
    (let sp (unsafe (extern.global.get example.globals g_slot)))
    (println (unsafe (ptr.is_null sp)))
    (let sap (unsafe (extern.global.get example.globals g_slot_alias)))
    (println (unsafe (ptr.is_null sap)))
    (let pp (unsafe (extern.global.get example.globals g_pinned)))
    (println (unsafe (ptr.is_null pp)))
    (let rp (unsafe (extern.global.get example.globals g_readonly_ptr)))
    (println (unsafe (ptr.is_null rp)))
    (let hp (unsafe (extern.global.get example.globals g_handle)))
    (println (unsafe (ptr.is_null hp)))
    (let ox (unsafe (extern.global.get example.globals g_origin)))
    (println (ffi.get ox x))
    (let oy (unsafe (extern.global.get example.globals g_origin)))
    (println (ffi.get oy y))
    (println (unsafe (call.extern example.globals globals_origin_sum)))
    (unsafe (extern.global.set example.globals g_origin
      (ffi.make example.globals gpoint
        (field x (const i32 10)) (field y (const i32 20)))))
    (let ox2 (unsafe (extern.global.get example.globals g_origin)))
    (println (ffi.get ox2 x))
    (let oy2 (unsafe (extern.global.get example.globals g_origin)))
    (println (ffi.get oy2 y))
    (println (unsafe (call.extern example.globals globals_origin_sum)))
    (let cx (unsafe (extern.global.get example.globals g_const_point)))
    (println (ffi.get cx x))
    (let cy (unsafe (extern.global.get example.globals g_const_point)))
    (println (ffi.get cy y))
    (let u0 (unsafe (extern.global.get example.globals g_union)))
    (println (ffi.get u0 a))
    (unsafe (extern.global.set example.globals g_union
      (ffi.make example.globals guint (field a (const i32 23)))))
    (let u1 (unsafe (extern.global.get example.globals g_union)))
    (println (ffi.get u1 b))
    (println (unsafe (call.extern example.globals globals_color_value)))
    (let gcol (unsafe (extern.global.get example.globals g_color)))
    (println gcol)
    (unsafe (extern.global.set example.globals g_color (const i32 0)))
    (let gcol2 (unsafe (extern.global.get example.globals g_color)))
    (println gcol2)
    (println (unsafe (call.extern example.globals globals_color_value)))
    (let fc (unsafe (extern.global.get example.globals g_const_color)))
    (println fc)
    (return (const i32 0))))
''')
    lines = [
        "11", "15", "5", "8", "6", "7", "42", "43", "44", "12",
        "1", "2", "101", "202", "false",
        "7", "12", "false",
        "99", "21", "false", "false", "false", "false", "true",
        "3", "4", "7", "10", "20", "30", "8", "9",
        "17", "23",
        "2", "2", "0", "0", "0",
    ]
    expected = ("\n".join(lines) + "\n").encode()

    chk = run([ANLANG, "ffi-check", ABI, binding, app])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated globals binding", chk)
    CHECK_COUNT += 1

    ir = run([ANLANG, "ffi-run", ABI, binding, app])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected + b"0\n":
        fail("ffi-run generated globals binding mismatch",
             extra=f"stdout={ir.stdout!r} expected={expected + b'0' + bytes([10])!r}",
             proc=ir)
    ll = TMP / "globals_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, app, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated globals binding", em)
    exe = TMP / "globals_app.bin"
    cc = run([CLANG, "-O2", ll, "-o", exe, f"-L{TMP}", "-lglobals",
              f"-Wl,-rpath,{TMP}", "-lm", "-ldl"])
    if cc.returncode != 0 or cc.stderr:
        fail("clang link generated globals binding IR", cc)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected:
        fail("native generated globals binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected!r}")
    static_exe = TMP / "globals_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, static_lib, "-o", static_exe,
                "-lm", "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated globals binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected:
        fail("native static generated globals binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected!r}")
    readelf = shutil.which("readelf")
    if readelf is not None:
        de = run([readelf, "-d", static_exe])
        if de.returncode != 0 or b"libglobals" in de.stdout:
            fail("static globals binary has dynamic libglobals dependency",
                 de, extra=de.stdout.decode("utf-8", "replace"))

    # Immutable const globals reject extern.global.set at check time.
    for name in ("g_limit", "g_limit_after", "g_typedef_const", "g_ro_a",
                 "g_const_point", "g_pinned", "g_const_color"):
        imm = TMP / f"globals_imm_{name}.anl"
        imm.write_text(f'''(anl 1 (module globals.imm)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (unsafe (extern.global.set example.globals {name} (const i32 1)))
    (return (const i32 0))))
''')
        ffi_reject(f"generated immutable global write {name}",
                   [ANLANG, "ffi-check", ABI, binding, imm],
                   "E_TYPE_INVALID",
                   "cannot write an immutable FFI global")
    CHECK_COUNT += 1

    original = binding.read_text()

    def tamper(name, text_value):
        if text_value == original:
            fail(f"global tamper {name}: substitution did not change binding")
        path = TMP / f"tamper_global_{name}.anlbind"
        path.write_text(text_value)
        return path

    g_limit_block = global_block("g_limit", "g_limit", "c-int32", "false")
    g_counter_block = global_block("g_counter", "g_counter", "c-int32", "true")
    g_origin_block = global_block("g_origin", "g_origin", "gpoint", "true")

    dup = tamper("duplicate", original.replace(
        g_limit_block,
        global_block("g_counter", "g_counter", "c-int32", "true") + "\n" +
        g_limit_block, 1))
    ffi_reject("global duplicate metadata tamper",
               [ANLANG, "ffi-check", ABI, dup, app],
               "E_FFI_ABI", "duplicate global name or symbol")

    collide = tamper("function_collision", original.replace(
        g_limit_block,
        global_block("globals_origin_sum", "globals_origin_sum", "c-int32",
                     "true") + "\n" + g_limit_block, 1))
    ffi_reject("global function collision tamper",
               [ANLANG, "ffi-check", ABI, collide, app],
               "E_FFI_ABI", "function symbol collides with global symbol")

    bad_mut = tamper("mutable_invalid", original.replace(
        g_counter_block,
        global_block("g_counter", "g_counter", "c-int32", "maybe"), 1))
    ffi_reject("global mutable metadata tamper",
               [ANLANG, "ffi-check", ABI, bad_mut, app],
               "E_FFI_ABI", "global binding is missing or has an invalid type")

    void_t = tamper("type_void", original.replace(
        g_counter_block,
        global_block("g_counter", "g_counter", "c-void", "true"), 1))
    ffi_reject("global void type tamper",
               [ANLANG, "ffi-check", ABI, void_t, app],
               "E_FFI_ABI", "global binding is missing or has an invalid type")

    array_t = tamper("type_array", original.replace(
        g_counter_block,
        global_block("g_counter", "g_counter", "(array c-int32 4)", "true"), 1))
    ffi_reject("global array type tamper",
               [ANLANG, "ffi-check", ABI, array_t, app],
               "E_FFI_ABI", "global binding is missing or has an invalid type")

    fnptr_t = tamper("type_fnptr", original.replace(
        g_counter_block,
        global_block("g_counter", "g_counter",
                     "(fnptr (params c-int32) (ret c-int32))", "true"), 1))
    ffi_reject("global function pointer type tamper",
               [ANLANG, "ffi-check", ABI, fnptr_t, app],
               "E_FFI_ABI", "global binding is missing or has an invalid type")

    opaque_t = tamper("type_opaque", original.replace(
        g_origin_block,
        global_block("g_origin", "g_origin", "gopaque", "true"), 1))
    ffi_reject("global opaque type tamper",
               [ANLANG, "ffi-check", ABI, opaque_t, app],
               "E_FFI_ABI", "global binding is missing or has an invalid type")

    unknown_t = tamper("type_unknown", original.replace(
        g_origin_block,
        global_block("g_origin", "g_origin", "missing_type", "true"), 1))
    ffi_reject("global unknown type tamper",
               [ANLANG, "ffi-check", ABI, unknown_t, app],
               "E_FFI_ABI", "unknown FFI type name")

    no_sym = tamper("missing_symbol_field", original.replace(
        '      (symbol "g_counter")\n', '', 1))
    ffi_reject("global missing symbol metadata tamper",
               [ANLANG, "ffi-check", ABI, no_sym, app],
               "E_FFI_ABI", "global binding is missing or has an invalid type")

    sym = tamper("symbol", original.replace(
        g_counter_block,
        global_block("g_counter", "g_missing_counter", "c-int32", "true"), 1))
    ffi_reject("global missing symbol runtime tamper",
               [ANLANG, "ffi-run", ABI, sym, app],
               "E_FFI_ABI", "FFI symbol not found")

    type_mismatch = tamper("type_mismatch", original.replace(
        g_counter_block,
        global_block("g_counter", "g_counter", "c-double", "true"), 1))
    ffi_reject("global type mismatch tamper",
               [ANLANG, "ffi-check", ABI, type_mismatch, app],
               "E_TYPE_MISMATCH", "operand type does not match")


def expect_local_includes():
    global CHECK_COUNT, NEG_COUNT
    incdir = TMP / "includes"
    (incdir / "sub").mkdir(parents=True)
    (incdir / "defs.h").write_text(
        "#ifndef INC_DEFS_H\n"
        "#define INC_DEFS_H\n"
        "#include <stdint.h>\n"
        "/* #include \"missing_in_comment.h\" */\n"
        "typedef struct inc_pair {\n"
        "  int32_t a;\n"
        "  int32_t b;\n"
        "} inc_pair;\n"
        "typedef enum inc_mode {\n"
        "  inc_fast = 1,\n"
        "  inc_slow = 2\n"
        "} inc_mode;\n"
        "extern int32_t inc_counter;\n"
        "int32_t inc_pair_sum(inc_pair p);\n"
        "int32_t inc_mode_value(inc_mode m);\n"
        "#endif\n")
    (incdir / "sub" / "ops.h").write_text(
        '#include "../defs.h"\n'
        "int32_t inc_bump(int32_t delta);\n"
        "int32_t inc_read_counter(void);\n")
    header = incdir / "inc_api.h"
    header.write_text(
        "#include <stdio.h>\n"
        "// #include \"missing_in_line_comment.h\"\n"
        "# include \"sub/ops.h\"\n"
        "#  include \"defs.h\"\n"
        "int32_t inc_pair_sum2(inc_pair p);\n")
    src = TMP / "inc.c"
    src.write_text(
        '#include "inc_api.h"\n'
        "int32_t inc_counter = 5;\n"
        "int32_t inc_pair_sum(inc_pair p) { return p.a + p.b; }\n"
        "int32_t inc_mode_value(inc_mode m) { return (int32_t)m; }\n"
        "int32_t inc_bump(int32_t delta) {\n"
        "  inc_counter += delta;\n"
        "  return inc_counter;\n"
        "}\n"
        "int32_t inc_read_counter(void) { return inc_counter; }\n"
        "int32_t inc_pair_sum2(inc_pair p) { return p.a * 10 + p.b; }\n")
    lib = TMP / "libinc.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23", "-I", incdir, src,
              "-o", lib])
    if cc.returncode != 0:
        fail("compile local include C library", cc)
    obj = TMP / "inc.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23", "-I", incdir, src,
                  "-o", obj])
    if cc_obj.returncode != 0:
        fail("compile local include static C object", cc_obj)
    static_lib = TMP / "libinc.a"
    ar = run([AR, "rcs", static_lib, obj])
    if ar.returncode != 0:
        fail("archive local include C library", ar)

    binding = TMP / "inc.anlbind"
    p = bindgen(header, binding, link_name="inc", runtime_name=str(lib),
                binding_id="example.inc")
    if p.returncode != 0:
        fail("bindgen local includes positive", p)
    text = binding.read_text()
    type_names = re.findall(
        r"^    \(type (?:struct|union|enum|opaque) ([a-z0-9_]+)", text, re.M)
    if type_names != ["inc_mode", "inc_pair"]:
        fail(f"unexpected included type set/order: {type_names!r}",
             extra=text)
    fn_names = re.findall(r"^    \(fn ([a-z0-9_]+)\n", text, re.M)
    expected_fns = ["inc_bump", "inc_mode_value", "inc_pair_sum",
                    "inc_pair_sum2", "inc_read_counter"]
    if fn_names != expected_fns:
        fail(f"unexpected included function set/order: {fn_names!r}",
             extra=text)
    global_names = re.findall(r"^    \(global ([a-z0-9_]+)\n", text, re.M)
    if global_names != ["inc_counter"]:
        fail(f"unexpected included global set/order: {global_names!r}",
             extra=text)
    expect_global_block(text, "inc_counter", "c-int32", "true")
    if "(type enum inc_mode\n" not in text or "inc_slow 2" not in text:
        fail("included enum declaration missing", extra=text)
    if "(field a c-int32)" not in text or "(field b c-int32)" not in text:
        fail("included struct fields missing", extra=text)
    CHECK_COUNT += 1

    # Flattening the same declarations manually produces identical bytes.
    flat = TMP / "inc_flat.h"
    flat.write_text(
        "typedef struct inc_pair {\n"
        "  int32_t a;\n"
        "  int32_t b;\n"
        "} inc_pair;\n"
        "typedef enum inc_mode {\n"
        "  inc_fast = 1,\n"
        "  inc_slow = 2\n"
        "} inc_mode;\n"
        "extern int32_t inc_counter;\n"
        "int32_t inc_pair_sum(inc_pair p);\n"
        "int32_t inc_mode_value(inc_mode m);\n"
        "int32_t inc_bump(int32_t delta);\n"
        "int32_t inc_read_counter(void);\n"
        "int32_t inc_pair_sum2(inc_pair p);\n")
    flat_binding = TMP / "inc_flat.anlbind"
    pf = bindgen(flat, flat_binding, link_name="inc",
                 runtime_name=str(lib), binding_id="example.inc")
    if pf.returncode != 0:
        fail("bindgen flattened local include header", pf)
    if flat_binding.read_bytes() != binding.read_bytes():
        fail("local include expansion differs from flattened header",
             extra=flat_binding.read_text())

    app = TMP / "inc_app.anl"
    app.write_text('''(anl 1 (module inc.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (println (unsafe (call.extern example.inc inc_pair_sum
      (ffi.make example.inc inc_pair
        (field a (const i32 3)) (field b (const i32 4))))))
    (println (unsafe (call.extern example.inc inc_mode_value
      (const i32 2))))
    (println (unsafe (extern.global.get example.inc inc_counter)))
    (println (unsafe (call.extern example.inc inc_bump (const i32 7))))
    (println (unsafe (call.extern example.inc inc_read_counter)))
    (unsafe (extern.global.set example.inc inc_counter (const i32 11)))
    (println (unsafe (call.extern example.inc inc_pair_sum2
      (ffi.make example.inc inc_pair
        (field a (const i32 2)) (field b (const i32 5))))))
    (return (const i32 0))))
''')
    expected = b"7\n2\n5\n12\n12\n25\n"
    chk = run([ANLANG, "ffi-check", ABI, binding, app])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated local include binding", chk)
    ir = run([ANLANG, "ffi-run", ABI, binding, app])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected + b"0\n":
        fail("ffi-run generated local include binding mismatch",
             extra=f"stdout={ir.stdout!r} expected={expected + b'0' + bytes([10])!r}",
             proc=ir)
    ll = TMP / "inc_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, app, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated local include binding", em)
    exe = TMP / "inc_app.bin"
    cc = run([CLANG, "-O2", ll, "-o", exe, f"-L{TMP}", "-linc",
              f"-Wl,-rpath,{TMP}", "-lm", "-ldl"])
    if cc.returncode != 0 or cc.stderr:
        fail("clang link generated local include binding IR", cc)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected:
        fail("native generated local include binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected!r}")
    static_exe = TMP / "inc_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, static_lib, "-o", static_exe, "-lm",
                "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated local include binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected:
        fail("native static generated local include binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected!r}")
    CHECK_COUNT += 1

    # Mutual include cycles and self-includes skip already-seen files once.
    cyc = TMP / "inc_cycle"
    cyc.mkdir()
    (cyc / "cycle_a.h").write_text(
        '#include "cycle_b.h"\n'
        "int cycle_a_fn(void);\n")
    (cyc / "cycle_b.h").write_text(
        '#include "cycle_a.h"\n'
        "int cycle_b_fn(void);\n")
    cyc_binding = TMP / "cycle.anlbind"
    pc = bindgen(cyc / "cycle_a.h", cyc_binding, binding_id="example.cycle")
    if pc.returncode != 0:
        fail("bindgen mutual include cycle", pc)
    cyc_text = cyc_binding.read_text()
    cyc_fns = re.findall(r"^    \(fn ([a-z0-9_]+)\n", cyc_text, re.M)
    if cyc_fns != ["cycle_a_fn", "cycle_b_fn"]:
        fail(f"unexpected cycle include functions: {cyc_fns!r}",
             extra=cyc_text)
    if cyc_text.count("cycle_a_fn") != 2 or cyc_text.count("cycle_b_fn") != 2:
        fail("cycle include emitted duplicate declarations", extra=cyc_text)
    self_h = cyc / "self.h"
    self_h.write_text('#include "self.h"\nint self_fn(void);\n')
    pself = bindgen(self_h, None, binding_id="example.self")
    if pself.returncode != 0:
        fail("bindgen self include", pself)
    self_text = pself.stdout.decode()
    if re.findall(r"^    \(fn ([a-z0-9_]+)\n", self_text, re.M) != ["self_fn"]:
        fail("self include emitted duplicate function", extra=self_text)
    CHECK_COUNT += 1

    # System includes stay skipped and do not resolve local same-name files.
    sysdir = TMP / "inc_sys"
    sysdir.mkdir()
    (sysdir / "stdio.h").write_text("int local_stdio_fn(void);\n")
    sysh = sysdir / "sys_main.h"
    sysh.write_text("#include <stdio.h>\nint real_sys_fn(void);\n")
    psys = bindgen(sysh, None, binding_id="example.sys")
    if psys.returncode != 0:
        fail("bindgen system include skipped", psys)
    sys_text = psys.stdout.decode()
    sys_fns = re.findall(r"^    \(fn ([a-z0-9_]+)\n", sys_text, re.M)
    if sys_fns != ["real_sys_fn"]:
        fail(f"system include unexpectedly resolved local file: {sys_fns!r}",
             extra=sys_text)
    CHECK_COUNT += 1

    # Conditionals gate quoted includes: `#if 0` skips the include entirely
    # (missing headers in dead branches cause no I/O diagnosis and no
    # declarations leak in), while `#if 1` still inlines it.
    if0 = TMP / "inc_if0.h"
    if0.write_text(
        '#if 0\n#include "includes/defs.h"\n'
        '#include "missing_in_if0.h"\n'
        "int32_t skipped_use(inc_pair p);\n#endif\n"
        "int32_t if0_use(void);\n")
    pif0 = bindgen(if0, None, binding_id="example.if0")
    if pif0.returncode != 0:
        fail("bindgen quoted include inside #if 0", pif0)
    if0_text = pif0.stdout.decode()
    if "(fn if0_use" not in if0_text:
        fail("include guarded by #if 0 lost active declaration",
             proc=pif0)
    for skipped in ("skipped_use", "inc_pair_sum", "inc_mode_value"):
        if skipped in if0_text:
            fail(f"include inside #if 0 was not skipped: {skipped}",
                 proc=pif0)
    CHECK_COUNT += 1
    if1 = TMP / "inc_if1.h"
    if1.write_text(
        '#if 1\n#include "includes/defs.h"\n#endif\n'
        "int32_t if1_use(inc_pair p);\n")
    pif1 = bindgen(if1, None, binding_id="example.if1")
    if pif1.returncode != 0:
        fail("bindgen quoted include inside #if 1", pif1)
    if1_text = pif1.stdout.decode()
    for expected in ("(fn if1_use", "(fn inc_pair_sum", "(fn inc_mode_value",
                     "(type struct inc_pair"):
        if expected not in if1_text:
            fail(f"quoted include inside #if 1 missing {expected!r}",
                 proc=pif1)
    CHECK_COUNT += 1

    negdir = TMP / "inc_negative"
    negdir.mkdir()
    (negdir / "ok.h").write_text("int ok_fn(void);\n")
    (negdir / "dup_fn_a.h").write_text("int dup_fn(void);\n")
    (negdir / "dup_fn_b.h").write_text("int dup_fn(void);\n")
    (negdir / "dup_td_a.h").write_text("typedef int dup_alias;\n")
    (negdir / "dup_td_b.h").write_text("typedef int dup_alias;\n")
    (negdir / "dup_g_a.h").write_text("extern int dup_global;\n")
    (negdir / "dup_g_b.h").write_text("extern int dup_global;\n")
    (negdir / "badname.h").write_text("int BadIncluded(void);\n")

    def inc_reject(label, header_text, code, needle):
        hpath = negdir / f"{label}.h"
        hpath.write_text(header_text)
        out = TMP / f"inc_neg_{label}.anlbind"
        r = bindgen(hpath, out)
        if r.returncode != 1:
            fail(f"bindgen include negative {label}: expected exit 1", r)
        err = r.stderr.decode("utf-8", "replace")
        if code not in err or needle not in err:
            fail(f"bindgen include negative {label}: missing {code}/{needle}",
                 r)
        if out.exists():
            fail(f"bindgen include negative {label}: wrote output on rejection")
        return err

    err = inc_reject("missing", '#include "nope_missing.h"\nint f(void);\n',
                     "IO [FFI]", "cannot read quoted include 'nope_missing.h'")
    NEG_COUNT += 1
    abs_path = str((incdir / "defs.h").resolve())
    inc_reject("absolute", f'#include "{abs_path}"\nint f(void);\n',
               "E_UNSUPPORTED", "absolute quoted include path")
    NEG_COUNT += 1
    for label, text in [
        ("malformed_bare", "#include\nint f(void);\n"),
        ("malformed_unterminated_quote",
         '#include "unterminated.h\nint f(void);\n'),
        ("malformed_trailing",
         '#include "ok.h" trailing\nint f(void);\n'),
        ("malformed_unterminated_angle",
         "#include <stdio.h\nint f(void);\n"),
        ("malformed_empty", '#include ""\nint f(void);\n'),
        ("malformed_control",
         '#include "bad\x01name.h"\nint f(void);\n'),
    ]:
        needles = {
            "malformed_bare": "malformed #include directive",
            "malformed_unterminated_quote": "unterminated quoted include path",
            "malformed_trailing": "unexpected tokens after #include",
            "malformed_unterminated_angle":
                "unterminated angle-bracket include",
            "malformed_empty": "empty quoted include path",
            "malformed_control": "invalid character in quoted include path",
        }
        inc_reject(label, text, "FORMAT", needles[label])
        NEG_COUNT += 1

    # Include once prevents duplicate declarations from repeated includes, but
    # distinct headers declaring the same names still fail stably.
    for label, text, code, needle in [
        ("dup_function",
         '#include "dup_fn_a.h"\n#include "dup_fn_b.h"\n',
         "E_FFI_ABI", "duplicate function declaration 'dup_fn'"),
        ("dup_typedef",
         '#include "dup_td_a.h"\n#include "dup_td_b.h"\n',
         "E_FFI_ABI", "duplicate typedef 'dup_alias'"),
        ("dup_global",
         '#include "dup_g_a.h"\n#include "dup_g_b.h"\n',
         "E_FFI_ABI", "duplicate global declaration 'dup_global'"),
    ]:
        inc_reject(label, text, code, needle)
        NEG_COUNT += 1

    # Included-file diagnostics mention the file/line/column while top-level
    # diagnostics after an include still map to the original header location.
    err = inc_reject("upper_included",
                     '#include "badname.h"\nint f(void);\n',
                     "E_FFI_ABI", "lowercase identifier")
    if "badname.h:1:5:" not in err:
        fail("included diagnostic missing file:line:column", extra=err)
    NEG_COUNT += 1
    err = inc_reject("top_after_include",
                     '#include "ok.h"\nint BadAfter(void);\n',
                     "E_FFI_ABI", "lowercase identifier")
    if "at 2:5:" not in err:
        fail("top-level diagnostic after include lost line mapping",
             extra=err)
    NEG_COUNT += 1

    # Nesting limit: depth 32 is accepted, depth 33 is rejected.
    def write_chain(dir_path, count, final_decl):
        dir_path.mkdir(parents=True, exist_ok=True)
        for idx in range(count):
            if idx + 1 < count:
                body = f'#include "d{idx + 1}.h"\n'
            else:
                body = final_decl + "\n"
            (dir_path / f"d{idx}.h").write_text(body)
        mainh = dir_path / "main.h"
        mainh.write_text('#include "d0.h"\n')
        return mainh

    deep_ok_dir = TMP / "inc_deep_ok"
    deep_ok_main = write_chain(deep_ok_dir, 32,
                               "int deep_ok_fn(void);")
    pdeep = bindgen(deep_ok_main, None, binding_id="example.deep")
    if pdeep.returncode != 0:
        fail("bindgen include depth 32", pdeep)
    if "(fn deep_ok_fn" not in pdeep.stdout.decode():
        fail("bindgen include depth 32 missing leaf declaration", proc=pdeep)
    CHECK_COUNT += 1
    deep_bad_dir = TMP / "inc_deep_bad"
    deep_bad_main = write_chain(deep_bad_dir, 33,
                                "int deep_bad_fn(void);")
    bad_out = TMP / "inc_deep_bad.anlbind"
    pb = bindgen(deep_bad_main, bad_out)
    if pb.returncode != 1:
        fail("bindgen include depth 33: expected exit 1", pb)
    err = pb.stderr.decode("utf-8", "replace")
    if "E_UNSUPPORTED" not in err or "nesting exceeds limit" not in err:
        fail("bindgen include depth 33: missing depth diagnostic", pb)
    if bad_out.exists():
        fail("bindgen include depth 33: wrote output on rejection")
    NEG_COUNT += 1

    # Total input size limit rejects oversized include inputs without output.
    big_dir = TMP / "inc_big"
    big_dir.mkdir()
    big_file = big_dir / "over.h"
    big_file.write_text("/*" + ("x" * (16 * 1024 * 1024 + 64)) + "*/\n")
    big_main = big_dir / "big.h"
    big_main.write_text('#include "over.h"\nint big_fn(void);\n')
    big_out = TMP / "inc_big.anlbind"
    pbig = bindgen(big_main, big_out)
    if pbig.returncode != 1:
        fail("bindgen include total size limit: expected exit 1", pbig)
    err = pbig.stderr.decode("utf-8", "replace")
    if "E_UNSUPPORTED" not in err or "input size exceeds limit" not in err:
        fail("bindgen include total size limit: missing diagnostic", pbig)
    if big_out.exists():
        fail("bindgen include total size limit: wrote output on rejection")
    NEG_COUNT += 1


def expect_angle_includes():
    global CHECK_COUNT, NEG_COUNT
    root = TMP / "angle"
    inc_a = root / "inc_a"
    inc_b = root / "inc_b"
    inc_c = root / "inc_c"
    for d in (inc_a, inc_b, inc_c):
        d.mkdir(parents=True, exist_ok=True)
    (inc_a / "sub").mkdir()

    # 1. Angle-bracket include resolved from an explicit include directory via
    # all four CLI spellings, matching the flattened header byte-for-byte.
    (inc_a / "dep.h").write_text(
        "typedef struct angle_pair {\n"
        "  int a;\n"
        "  int b;\n"
        "} angle_pair;\n"
        "int angle_dep(angle_pair p);\n"
        "extern int angle_counter;\n")
    spell_h = root / "spell.h"
    spell_h.write_text(
        "#include <dep.h>\n"
        "int angle_top(void);\n")
    flat_h = root / "spell_flat.h"
    flat_h.write_text(
        "typedef struct angle_pair {\n"
        "  int a;\n"
        "  int b;\n"
        "} angle_pair;\n"
        "int angle_dep(angle_pair p);\n"
        "extern int angle_counter;\n"
        "int angle_top(void);\n")
    flat_p = bindgen(flat_h, None, binding_id="example.angle")
    if flat_p.returncode != 0:
        fail("bindgen angle flattened reference", flat_p)
    spell_variants = [
        ("--include-dir sep", ["--include-dir", str(inc_a)]),
        ("--include-dir=", [f"--include-dir={inc_a}"]),
        ("-I sep", ["-I", str(inc_a)]),
        ("-I attached", [f"-I{inc_a}"]),
    ]
    for label, extra in spell_variants:
        p = bindgen(spell_h, None, binding_id="example.angle", extra=extra)
        if p.returncode != 0:
            fail(f"bindgen angle include {label}", p)
        if p.stdout != flat_p.stdout:
            fail(f"angle include {label} differs from flattened header",
                 extra=p.stdout.decode("utf-8", "replace"))
        text = p.stdout.decode()
        for needle in ("(fn angle_dep", "(type struct angle_pair",
                       "(fn angle_top", "(global angle_counter"):
            if needle not in text:
                fail(f"angle include {label} missing {needle!r}", extra=text)
    CHECK_COUNT += 1

    # 2. First include directory shadows later directories; ordering controls
    # which same-named header wins.
    (inc_a / "shadow.h").write_text("int shadow_from_a(void);\n")
    (inc_b / "shadow.h").write_text("int shadow_from_b(void);\n")
    shadow_h = root / "shadow_main.h"
    shadow_h.write_text("#include <shadow.h>\nint shadow_top(void);\n")
    ps1 = bindgen(shadow_h, None, binding_id="example.shadow",
                  extra=["--include-dir", str(inc_a),
                         "--include-dir", str(inc_b)])
    if ps1.returncode != 0:
        fail("bindgen angle include first-dir shadowing", ps1)
    s1 = ps1.stdout.decode()
    if "(fn shadow_from_a" not in s1 or "shadow_from_b" in s1:
        fail("first include dir did not shadow second include dir", extra=s1)
    ps2 = bindgen(shadow_h, None, binding_id="example.shadow",
                  extra=["-I", str(inc_b), "-I", str(inc_a)])
    if ps2.returncode != 0:
        fail("bindgen angle include reversed dir order", ps2)
    s2 = ps2.stdout.decode()
    if "(fn shadow_from_b" not in s2 or "shadow_from_a" in s2:
        fail("reversed include dir order did not pick second header",
             extra=s2)
    CHECK_COUNT += 1

    # 3. Multiple include directories are searched in order for different
    # headers, including subdirectories and `..` components.
    (inc_b / "only_b.h").write_text("int only_b_fn(void);\n")
    (inc_a / "up_dep.h").write_text("int up_dep_fn(void);\n")
    multi_h = root / "multi.h"
    multi_h.write_text(
        "#include <dep.h>\n"
        "#include <only_b.h>\n"
        "#include <up_dep.h>\n"
        "#include <sub/../up_dep.h>\n"
        "#include <missing_angle_header.h>\n"
        "int multi_top(angle_pair p);\n")
    pm = bindgen(multi_h, None, binding_id="example.multi",
                 extra=["--include-dir", str(inc_a),
                        "--include-dir", str(inc_b)])
    if pm.returncode != 0:
        fail("bindgen angle include multi-dir fallback", pm)
    if pm.stderr:
        fail("missing angle include emitted diagnostic with dirs", pm)
    mt = pm.stdout.decode()
    for needle in ("(fn angle_dep", "(fn only_b_fn", "(fn up_dep_fn",
                   "(fn multi_top", "(type struct angle_pair"):
        if needle not in mt:
            fail(f"multi-dir angle include missing {needle!r}", extra=mt)
    if mt.count("(fn up_dep_fn") != 1:
        fail("angle include with .. duplicated declaration", extra=mt)
    CHECK_COUNT += 1

    # 4. Nested angle-bracket includes search the same include directories.
    (inc_a / "nest_a.h").write_text(
        "#include <nest_b.h>\n"
        "int nest_a_fn(void);\n")
    (inc_b / "nest_b.h").write_text(
        "#include <nest_c.h>\n"
        "int nest_b_fn(void);\n")
    (inc_c / "nest_c.h").write_text("int nest_c_fn(void);\n")
    nest_h = root / "nest_main.h"
    nest_h.write_text("#include <nest_a.h>\nint nest_top(void);\n")
    pn = bindgen(nest_h, None, binding_id="example.nest",
                 extra=["--include-dir", str(inc_a),
                        "--include-dir", str(inc_b),
                        "--include-dir", str(inc_c)])
    if pn.returncode != 0:
        fail("bindgen nested angle includes across dirs", pn)
    nt = pn.stdout.decode()
    for needle in ("(fn nest_a_fn", "(fn nest_b_fn", "(fn nest_c_fn",
                   "(fn nest_top"):
        if needle not in nt:
            fail(f"nested angle include missing {needle!r}", extra=nt)
    CHECK_COUNT += 1

    # 5. A quoted include inside an angle-included file resolves relative to
    # the included file's own directory.
    (inc_a / "sub" / "q_local.h").write_text("int q_local_fn(void);\n")
    (inc_a / "sub" / "angle_q.h").write_text(
        '#include "q_local.h"\n'
        "int angle_q_fn(void);\n")
    q_h = root / "q_main.h"
    q_h.write_text("#include <sub/angle_q.h>\nint q_top(void);\n")
    pq = bindgen(q_h, None, binding_id="example.qangle",
                 extra=["--include-dir", str(inc_a)])
    if pq.returncode != 0:
        fail("bindgen quoted include inside angle include", pq)
    qt = pq.stdout.decode()
    for needle in ("(fn q_local_fn", "(fn angle_q_fn", "(fn q_top"):
        if needle not in qt:
            fail(f"quoted-in-angle include missing {needle!r}", extra=qt)
    CHECK_COUNT += 1

    # 6. Include-once is shared between quoted and angle includes by canonical
    # realpath, in either order.
    once_home = root / "once_home"
    once_home.mkdir()
    (once_home / "once_shared.h").write_text("int once_fn(void);\n")
    qa_h = once_home / "quoted_then_angle.h"
    qa_h.write_text(
        '#include "once_shared.h"\n'
        "#include <once_shared.h>\n"
        "int once_qa_fn(void);\n")
    pqa = bindgen(qa_h, None, binding_id="example.onceqa",
                  extra=["--include-dir", str(once_home)])
    if pqa.returncode != 0:
        fail("bindgen include-once quoted then angle", pqa)
    qa_text = pqa.stdout.decode()
    if qa_text.count("(fn once_fn") != 1:
        fail("quoted+angle include-once duplicated declaration",
             extra=qa_text)
    aq_h = once_home / "angle_then_quoted.h"
    aq_h.write_text(
        "#include <once_shared.h>\n"
        '#include "once_shared.h"\n'
        "int once_aq_fn(void);\n")
    paq = bindgen(aq_h, None, binding_id="example.onceaq",
                  extra=["--include-dir", str(once_home)])
    if paq.returncode != 0:
        fail("bindgen include-once angle then quoted", paq)
    aq_text = paq.stdout.decode()
    if aq_text.count("(fn once_fn") != 1:
        fail("angle+quoted include-once duplicated declaration",
             extra=aq_text)
    CHECK_COUNT += 1

    # 7. Conditionals gate angle includes with include dirs: `#if 0` skips the
    # include entirely (missing header produces no IO diagnostic and does not
    # consume include-once), while `#if 1` expands it.
    cond_h = root / "cond_main.h"
    cond_h.write_text(
        "#if 0\n"
        "#include <missing_in_if0.h>\n"
        "#include <dep.h>\n"
        "int angle_if0_use(angle_pair p);\n"
        "#endif\n"
        "#if 1\n"
        "#include <dep.h>\n"
        "#endif\n"
        "int angle_if1_use(angle_pair p);\n")
    pcond = bindgen(cond_h, None, binding_id="example.anglecond",
                    extra=["--include-dir", str(inc_a)])
    if pcond.returncode != 0:
        fail("bindgen angle include conditional gating", pcond)
    if pcond.stderr:
        fail("angle include conditional emitted diagnostic", pcond)
    ct = pcond.stdout.decode()
    for expected in ("(fn angle_dep", "(fn angle_if1_use",
                     "(type struct angle_pair"):
        if expected not in ct:
            fail(f"angle include conditional missing {expected!r}",
                 extra=ct)
    if "angle_if0_use" in ct:
        fail("angle include in #if 0 was expanded", extra=ct)
    CHECK_COUNT += 1

    # 8. Missing angle includes stay silently skipped with include dirs, and
    # headers without angle includes or without --include-dir stay
    # byte-identical.
    miss_h = root / "missing_main.h"
    miss_h.write_text(
        "#include <no_such_angle_header.h>\n"
        "int missing_top(void);\n")
    pmiss = bindgen(miss_h, None, binding_id="example.anglemiss",
                    extra=["--include-dir", str(inc_a),
                           "--include-dir", str(inc_b)])
    if pmiss.returncode != 0 or pmiss.stderr:
        fail("bindgen missing angle include with dirs", pmiss)
    miss_text = pmiss.stdout.decode()
    if "(fn missing_top" not in miss_text or "angle_dep" in miss_text:
        fail("missing angle include resolution mismatch", extra=miss_text)
    CHECK_COUNT += 1

    noangle_h = root / "noangle.h"
    noangle_h.write_text(
        '#include "noangle_local.h"\n'
        "typedef int noangle_t;\n"
        "noangle_t noangle_fn(void);\n")
    (root / "noangle_local.h").write_text("int noangle_local_fn(void);\n")
    pna0 = bindgen(noangle_h, None, binding_id="example.noangle")
    pna1 = bindgen(noangle_h, None, binding_id="example.noangle",
                   extra=["--include-dir", str(inc_a)])
    if pna0.returncode != 0 or pna1.returncode != 0:
        fail("bindgen no-angle header stability", pna0)
    if pna0.stdout != pna1.stdout:
        fail("--include-dir changed output for header without angle includes",
             extra=pna1.stdout.decode("utf-8", "replace"))
    CHECK_COUNT += 1

    # Without --include-dir, angle includes stay skipped even when a matching
    # header exists on disk in the include directory.
    ps0 = bindgen(spell_h, None, binding_id="example.angle")
    if ps0.returncode != 0:
        fail("bindgen angle include without dirs", ps0)
    s0 = ps0.stdout.decode()
    if "(fn angle_top" not in s0 or "angle_dep" in s0:
        fail("angle include resolved without --include-dir", extra=s0)
    CHECK_COUNT += 1

    # 9. Real clang-compiled C library whose header uses angle-bracket
    # includes with clang `-I dir` vs bindgen `--include-dir dir`, dynamic and
    # static two-backend parity and runtime values.
    lib_inc1 = root / "lib_inc1"
    lib_inc2 = root / "lib_inc2"
    lib_root = root / "lib_root"
    (lib_inc1 / "sub").mkdir(parents=True)
    lib_inc2.mkdir()
    lib_root.mkdir()
    (lib_inc1 / "alib_dep.h").write_text(
        "typedef struct angle_lib_pair {\n"
        "  int x;\n"
        "  int y;\n"
        "} angle_lib_pair;\n"
        "int angle_lib_sum(angle_lib_pair p);\n"
        "extern int angle_lib_counter;\n")
    (lib_inc2 / "alib_extra.h").write_text(
        "int angle_lib_bump(int delta);\n")
    (lib_inc1 / "sub" / "alib_local.h").write_text(
        "int angle_lib_local_impl(int v);\n")
    (lib_inc1 / "sub" / "alib_nested.h").write_text(
        '#include "alib_local.h"\n'
        "int angle_lib_nested(int v);\n")
    api_h = lib_root / "alib_api.h"
    api_h.write_text(
        "#include <alib_dep.h>\n"
        "#include <alib_extra.h>\n"
        "#include <sub/alib_nested.h>\n"
        "int angle_lib_api_version(void);\n")
    lib_src = root / "alib.c"
    lib_src.write_text(
        '#include "alib_api.h"\n'
        "int angle_lib_counter = 10;\n"
        "int angle_lib_sum(angle_lib_pair p) { return p.x + p.y; }\n"
        "int angle_lib_bump(int delta) {\n"
        "  angle_lib_counter += delta;\n"
        "  return angle_lib_counter;\n"
        "}\n"
        "int angle_lib_local_impl(int v) { return v + 1; }\n"
        "int angle_lib_nested(int v) {\n"
        "  return angle_lib_local_impl(v) * 2;\n"
        "}\n"
        "int angle_lib_api_version(void) { return 3; }\n")
    lib = TMP / "libanglelib.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23",
              "-I", lib_root, "-I", lib_inc1, "-I", lib_inc2,
              lib_src, "-o", lib])
    if cc.returncode != 0:
        fail("compile angle include C library", cc)
    obj = root / "alib.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23",
                  "-I", lib_root, "-I", lib_inc1, "-I", lib_inc2,
                  lib_src, "-o", obj])
    if cc_obj.returncode != 0:
        fail("compile angle include static C object", cc_obj)
    static_lib = TMP / "libanglelib.a"
    ar = run([AR, "rcs", static_lib, obj])
    if ar.returncode != 0:
        fail("archive angle include C library", ar)

    binding = TMP / "anglelib.anlbind"
    pa = bindgen(api_h, binding, link_name="anglelib",
                 runtime_name=str(lib), binding_id="example.anglelib",
                 extra=["--include-dir", str(lib_inc1),
                        "--include-dir", str(lib_inc2)])
    if pa.returncode != 0:
        fail("bindgen angle include real header", pa)
    atext = binding.read_text()
    for needle in ("(type struct angle_lib_pair",
                   "(fn angle_lib_sum", "(fn angle_lib_bump",
                   "(fn angle_lib_nested", "(fn angle_lib_local_impl",
                   "(fn angle_lib_api_version", "(global angle_lib_counter"):
        if needle not in atext:
            fail(f"angle include binding missing {needle!r}", extra=atext)

    app = root / "angle_app.anl"
    app.write_text('''(anl 1 (module angle.lib.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (println (unsafe (call.extern example.anglelib angle_lib_sum
      (ffi.make example.anglelib angle_lib_pair
        (field x (const i32 3)) (field y (const i32 4))))))
    (println (unsafe (call.extern example.anglelib angle_lib_nested
      (const i32 5))))
    (println (unsafe (extern.global.get example.anglelib angle_lib_counter)))
    (println (unsafe (call.extern example.anglelib angle_lib_bump
      (const i32 6))))
    (println (unsafe (call.extern example.anglelib angle_lib_bump
      (const i32 2))))
    (println (unsafe (call.extern example.anglelib angle_lib_api_version)))
    (return (const i32 0))))
''')
    expected = b"7\n12\n10\n16\n18\n3\n"
    chk = run([ANLANG, "ffi-check", ABI, binding, app])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check angle include binding", chk)
    ir = run([ANLANG, "ffi-run", ABI, binding, app])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected + b"0\n":
        fail("ffi-run angle include binding mismatch", proc=ir,
             extra=f"stdout={ir.stdout!r} expected={expected + b'0' + bytes([10])!r}")
    ll = root / "angle_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, app, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm angle include binding", em)
    exe = root / "angle_app.bin"
    cc = run([CLANG, "-O2", ll, "-o", exe, f"-L{TMP}", "-langlelib",
              f"-Wl,-rpath,{TMP}", "-lm", "-ldl"])
    if cc.returncode != 0 or cc.stderr:
        fail("clang link angle include binding IR", cc)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected:
        fail("native angle include binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected!r}")
    static_exe = root / "angle_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, static_lib, "-o", static_exe, "-lm",
                "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link angle include binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected:
        fail("native static angle include binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected!r}")
    CHECK_COUNT += 2

    # Negatives.
    negdir = root / "neg"
    negdir.mkdir()

    def angle_reject(label, header_text, code, needle, extra=()):
        hpath = negdir / f"{label}.h"
        hpath.write_text(header_text)
        out = negdir / f"{label}.anlbind"
        r = bindgen(hpath, out, binding_id="example.angleneg",
                    extra=extra)
        if r.returncode != 1:
            fail(f"bindgen angle include negative {label}: expected exit 1",
                 r)
        err = r.stderr.decode("utf-8", "replace")
        if code not in err or needle not in err:
            fail(f"bindgen angle include negative {label}: missing "
                 f"{code}/{needle}", extra=err, proc=r)
        if out.exists():
            fail(f"bindgen angle include negative {label}: wrote output")
        return err

    for label, name in [
        ("abs_slash", "/etc/passwd"),
        ("abs_backslash", "\\etc\\passwd"),
        ("abs_drive", "C:/windows/win.h"),
    ]:
        angle_reject(label, f"#include <{name}>\nint f(void);\n",
                     "E_UNSUPPORTED",
                     f"absolute angle-bracket include path '{name}'",
                     extra=["--include-dir", str(inc_a)])
        NEG_COUNT += 1

    for label, text, needle in [
        ("empty_angle", "#include <>\nint f(void);\n",
         "empty angle-bracket include path"),
        ("unterminated_angle_dir", "#include <dep.h\nint f(void);\n",
         "unterminated angle-bracket include"),
        ("trailing_angle_dir", "#include <dep.h> trailing\nint f(void);\n",
         "unexpected tokens after #include"),
        ("control_angle_dir", "#include <bad\x01name.h>\nint f(void);\n",
         "invalid character in angle-bracket include path"),
    ]:
        angle_reject(label, text, "FORMAT", needle,
                     extra=["--include-dir", str(inc_a)])
        NEG_COUNT += 1

    # Diagnostics inside an angle-included file keep the found file path
    # prefix and the top-level include line anchor.
    (inc_a / "angle_bad.h").write_text("int BadAngle(void);\n")
    err = angle_reject("bad_in_angle",
                       "int before_bad(void);\n"
                       "#include <angle_bad.h>\n"
                       "int after_bad(void);\n",
                       "E_FFI_ABI", "lowercase identifier",
                       extra=["--include-dir", str(inc_a)])
    if "angle_bad.h:1:5:" not in err or "at 2:1:" not in err:
        fail("angle include diagnostic missing file:line:column/anchor",
             extra=err)
    NEG_COUNT += 1

    # Nesting limit through angle includes: depth 32 accepted, 33 rejected.
    def write_angle_chain(dir_path, count, final_decl):
        dir_path.mkdir(parents=True, exist_ok=True)
        for idx in range(count):
            if idx + 1 < count:
                body = f"#include <ad{idx + 1}.h>\n"
            else:
                body = final_decl + "\n"
            (dir_path / f"ad{idx}.h").write_text(body)

    deep_ok_inc = root / "angle_deep_ok_inc"
    write_angle_chain(deep_ok_inc, 32, "int angle_deep_ok_fn(void);")
    deep_ok_main = root / "angle_deep_ok_main.h"
    deep_ok_main.write_text("#include <ad0.h>\n")
    pdeep = bindgen(deep_ok_main, None, binding_id="example.angledeep",
                    extra=["--include-dir", str(deep_ok_inc)])
    if pdeep.returncode != 0:
        fail("bindgen angle include depth 32", pdeep)
    if "(fn angle_deep_ok_fn" not in pdeep.stdout.decode():
        fail("angle include depth 32 missing leaf declaration",
             proc=pdeep)
    CHECK_COUNT += 1

    deep_bad_inc = root / "angle_deep_bad_inc"
    write_angle_chain(deep_bad_inc, 33, "int angle_deep_bad_fn(void);")
    deep_bad_main = root / "angle_deep_bad_main.h"
    deep_bad_main.write_text("#include <ad0.h>\n")
    deep_bad_out = root / "angle_deep_bad.anlbind"
    pbad = bindgen(deep_bad_main, deep_bad_out,
                   binding_id="example.angledeepbad",
                   extra=["--include-dir", str(deep_bad_inc)])
    if pbad.returncode != 1:
        fail("bindgen angle include depth 33: expected exit 1", pbad)
    err = pbad.stderr.decode("utf-8", "replace")
    if ("E_UNSUPPORTED" not in err or
            "angle-bracket include nesting exceeds limit of 32" not in err):
        fail("bindgen angle include depth 33: missing diagnostic", pbad)
    if deep_bad_out.exists():
        fail("bindgen angle include depth 33: wrote output on rejection")
    NEG_COUNT += 1

    # Total input size limit through angle includes.
    big_inc = root / "angle_big_inc"
    big_inc.mkdir()
    (big_inc / "over_angle.h").write_text(
        "/*" + ("x" * (16 * 1024 * 1024 + 64)) + "*/\n")
    big_main = root / "angle_big_main.h"
    big_main.write_text("#include <over_angle.h>\nint big_angle_fn(void);\n")
    big_out = root / "angle_big.anlbind"
    pbig = bindgen(big_main, big_out, binding_id="example.anglebig",
                   extra=["--include-dir", str(big_inc)])
    if pbig.returncode != 1:
        fail("bindgen angle include total size limit: expected exit 1",
             pbig)
    err = pbig.stderr.decode("utf-8", "replace")
    if "E_UNSUPPORTED" not in err or "input size exceeds limit" not in err:
        fail("bindgen angle include total size limit: missing diagnostic",
             pbig)
    if big_out.exists():
        fail("bindgen angle include total size limit: wrote output")
    NEG_COUNT += 1

    # Unreadable candidate path: a directory named like the header stops the
    # search with a stable IO diagnostic (no silent skip or fallback).
    io_inc = root / "angle_io_inc"
    (io_inc / "bad_entry.h").mkdir(parents=True)
    io_fallback = root / "angle_io_fallback"
    io_fallback.mkdir()
    (io_fallback / "bad_entry.h").write_text("int should_not_load(void);\n")
    io_main = root / "angle_io_main.h"
    io_main.write_text("#include <bad_entry.h>\nint io_top(void);\n")
    io_out = root / "angle_io.anlbind"
    pio = bindgen(io_main, io_out, binding_id="example.angleio",
                  extra=["--include-dir", str(io_inc),
                         "--include-dir", str(io_fallback)])
    if pio.returncode != 1:
        fail("bindgen angle include unreadable candidate: expected exit 1",
             pio)
    err = pio.stderr.decode("utf-8", "replace")
    if ("IO [FFI]" not in err or
            "cannot read angle-bracket include 'bad_entry.h'" not in err):
        fail("bindgen angle include unreadable candidate: missing IO diag",
             pio)
    if io_out.exists():
        fail("bindgen angle include unreadable candidate: wrote output")
    NEG_COUNT += 1

    # CLI usage errors for missing/empty include directory values.
    cli_good = root / "cli_good.h"
    cli_good.write_text("int cli_fn(void);\n")
    base_args = [ANLANG, "bindgen", cli_good, "--id", "example.cli",
                 "--target", "x86_64-unknown-linux-gnu",
                 "--c-abi", "sysv-amd64-v1", "--runtime-name", "libcli.so"]
    for label, extra, needle in [
        ("include-dir missing", ["--include-dir"], "requires a value"),
        ("include-dir empty eq", ["--include-dir="],
         "requires a non-empty value"),
        ("include-dir empty sep", ["--include-dir", ""],
         "requires a non-empty value"),
        ("-I missing", ["-I"], "requires a value"),
        ("-I empty sep", ["-I", ""], "requires a non-empty value"),
        ("unknown option", ["--bogus", "x"], "unknown bindgen option"),
    ]:
        p = run(base_args + extra)
        if p.returncode != 2 or not p.stderr:
            fail(f"bindgen angle CLI usage negative {label}", p)
        if needle.encode() not in p.stderr:
            fail(f"bindgen angle CLI usage negative {label}: missing "
                 f"{needle!r}", p)
        NEG_COUNT += 1


def expect_constant_expressions():
    global CHECK_COUNT
    header = TMP / "cexpr.h"
    header.write_text('''#include <stdint.h>

enum base { base_low = 1 << 2, base_mid = base_low * 3, base_high };
enum charvals { c_a = 'A', c_nl = '\\n', c_hex = '\\x41', c_oct = '\\101' };
enum ops { o_and = 12 & 10, o_or = 12 | 10, o_xor = 12 ^ 10,
           o_not = ~0, o_neg = -(6 / 4), o_mod = 10 % 3 };
enum shifts { s_left = 1 << 10, s_right = -8 >> 1,
              s_signed = -16 / 4 };
enum cmp { c_lt = 1 < 2, c_ge = 2 >= 3, c_eq = 7 == 7, c_ne = 7 != 7,
           c_land = 1 && 0, c_lor = 0 || 1 };
enum ternary { t_pos = 1 ? 10 : 20, t_neg = 0 ? 10 : 2 + 3,
               t_nested = 1 == 1 && 2 > 1 ? 7 : 8 };
enum literals { l_dec = 42, l_hex = 0x2A, l_oct = 052, l_u = 42u,
               l_big = 0xFFFFFF00u >> 8, l_neg = -0x10 };
enum cross { x_ref = base_mid + base_low };
enum wide : long { w_min = -2147483648, w_small = -8 >> 1 };
enum uns : unsigned int { u_max = 1u << 31 };
enum parens { p_expr = (3 + 4) * 2 };

typedef int expr_arr[(1 << 2) + 1];
struct wrapped { expr_arr values; };
int take_arr(expr_arr values);
struct sized { int data[base_low - 1]; char tail[c_a - 60]; };
int take_sized(struct sized v);
''')
    p = bindgen(header, None, link_name="cexpr", runtime_name="libcexpr.so",
                binding_id="example.cexpr")
    if p.returncode != 0:
        fail("bindgen constant expression positive", p)
    text = p.stdout.decode()
    expected = [
        "(value base_low 4)",
        "(value base_mid 12)",
        "(value base_high 13)",
        "(value c_a 65)",
        "(value c_nl 10)",
        "(value c_hex 65)",
        "(value c_oct 65)",
        "(value o_and 8)",
        "(value o_or 14)",
        "(value o_xor 6)",
        "(value o_not -1)",
        "(value o_neg -1)",
        "(value o_mod 1)",
        "(value s_left 1024)",
        "(value s_right -4)",
        "(value s_signed -4)",
        "(value c_lt 1)",
        "(value c_ge 0)",
        "(value c_eq 1)",
        "(value c_ne 0)",
        "(value c_land 0)",
        "(value c_lor 1)",
        "(value t_pos 10)",
        "(value t_neg 5)",
        "(value t_nested 7)",
        "(value l_dec 42)",
        "(value l_hex 42)",
        "(value l_oct 42)",
        "(value l_u 42)",
        "(value l_big 16777215)",
        "(value l_neg -16)",
        "(value x_ref 16)",
        "(value w_min -2147483648)",
        "(value w_small -4)",
        "(value u_max 2147483648)",
        "(value p_expr 14)",
        "(array c-int 5)",
        "(field values (array c-int 5))",
        "(field data (array c-int 3))",
        "(field tail (array c-char 5))",
    ]
    for needle in expected:
        if needle not in text:
            fail(f"bindgen constant expression output missing {needle!r}",
                 extra=text)
    if ("(layout-check (size 20) (align 4) (offset data 0) "
            "(offset tail 12))") not in text:
        fail("bindgen constant expression array layout mismatch", extra=text)
    if re.search(r"\(value [a-z0-9_]+ (?!-?\d+\))", text):
        fail("bindgen emitted non-integer enum value", extra=text)
    CHECK_COUNT += 1


def expect_integer_macros():
    global CHECK_COUNT, NEG_COUNT
    macdir = TMP / "macro_pos"
    (macdir / "inc").mkdir(parents=True)
    (macdir / "inc" / "macro_defs.h").write_text(
        "#define MAC_FROM_INCLUDE 14\n"
        "#define MAC_INC_REF (MAC_FROM_INCLUDE + MAC_CONST)\n")
    header = macdir / "macros.h"
    header.write_text('''#include <stdint.h>

#define MAC_CONST 4
#define MAC_SHIFT (1u << 3)
#define MAC_ALIAS (MAC_SHIFT + MAC_CONST)
#define MAC_NEST MAC_ALIAS + (MAC_CONST * 2)
#define MAC_REDEF 7
#undef MAC_REDEF
#define MAC_REDEF 9
#define MAC_SAME 11
#define MAC_SAME 11
#define MAC_COMMENT 6 // trailing line comment
#define MAC_BLOCK_COMMENT 5 /* trailing block comment */
#define MAC_EXPR ((MAC_CONST + 1) * 2 - 1)
#define MAC_MULTILINE (1 + \
  2)
#undef NEVER_DEFINED_MACRO
#define MAC_EMPTY
#define MAC_EMPTY_COMMENT /* include-guard style */

enum mac_base { mac_low = 3, mac_high = 9 };
#define MAC_ENUM_REF (mac_high - mac_low)
#include "inc/macro_defs.h"

enum mac_values {
  mv_const = MAC_CONST,
  mv_shift = MAC_SHIFT,
  mv_alias = MAC_ALIAS,
  mv_nest = MAC_NEST,
  mv_redef = MAC_REDEF,
  mv_same = MAC_SAME,
  mv_comment = MAC_COMMENT,
  mv_block = MAC_BLOCK_COMMENT,
  mv_expr = MAC_EXPR,
  mv_multiline = MAC_MULTILINE,
  mv_enum_ref = MAC_ENUM_REF,
  mv_inc = MAC_FROM_INCLUDE,
  mv_inc_ref = MAC_INC_REF
};

typedef int mac_arr[MAC_CONST];
typedef int mac_expr_arr[MAC_EXPR];
struct mac_sized {
  int data[MAC_ALIAS];
  char tail[MAC_CONST + 1];
};
struct mac_arrays {
  mac_arr a;
  mac_expr_arr b;
};

int take_mac_arrays(struct mac_arrays v);
int32_t mac_values_sum(void);
int32_t mac_struct_size(void);
int32_t mac_shift_value(void);
''')
    src = TMP / "macros.c"
    src.write_text('''#include "macros.h"
int32_t mac_values_sum(void) {
  return (int32_t)(mv_const + mv_shift + mv_alias + mv_nest +
                   mv_redef + mv_same + mv_comment + mv_block +
                   mv_expr + mv_multiline + mv_enum_ref +
                   mv_inc + mv_inc_ref);
}
int32_t mac_struct_size(void) { return (int32_t)sizeof(struct mac_sized); }
int32_t mac_shift_value(void) { return (int32_t)MAC_SHIFT; }
''')
    lib = TMP / "libmacros.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23", "-I", macdir, src,
              "-o", lib])
    if cc.returncode != 0:
        fail("compile integer macro C library", cc)
    obj = TMP / "macros.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23", "-I", macdir,
                  src, "-o", obj])
    if cc_obj.returncode != 0:
        fail("compile integer macro static C object", cc_obj)
    static_lib = TMP / "libmacros.a"
    ar = run([AR, "rcs", static_lib, obj])
    if ar.returncode != 0:
        fail("archive integer macro C library", ar)

    binding = TMP / "macros.anlbind"
    p = bindgen(header, binding, link_name="macros", runtime_name=str(lib),
                binding_id="example.macros")
    if p.returncode != 0:
        fail("bindgen integer macros positive", p)
    text = binding.read_text()
    expected = [
        "(value mac_low 3)",
        "(value mac_high 9)",
        "(value mv_const 4)",
        "(value mv_shift 8)",
        "(value mv_alias 12)",
        "(value mv_nest 20)",
        "(value mv_redef 9)",
        "(value mv_same 11)",
        "(value mv_comment 6)",
        "(value mv_block 5)",
        "(value mv_expr 9)",
        "(value mv_multiline 3)",
        "(value mv_enum_ref 6)",
        "(value mv_inc 14)",
        "(value mv_inc_ref 18)",
        "(array c-int 4)",
        "(array c-int 9)",
        "(field a (array c-int 4))",
        "(field b (array c-int 9))",
        "(layout-check (size 52) (align 4) (offset a 0) (offset b 16))",
    ]
    for needle in expected:
        if needle not in text:
            fail(f"bindgen integer macro output missing {needle!r}",
                 extra=text)
    if ("(layout-check (size 56) (align 4) (offset data 0) "
            "(offset tail 48))") not in text:
        fail("bindgen integer macro layout mismatch", extra=text)

    # API/two-backend parity with a clang-compiled C library that uses the
    # same macros for enum values and array sizes.
    app = TMP / "macros_app.anl"
    app.write_text('''(anl 1 (module macros.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (println (unsafe (call.extern example.macros mac_values_sum)))
    (println (unsafe (call.extern example.macros mac_struct_size)))
    (println (unsafe (call.extern example.macros mac_shift_value)))
    (return (const i32 0))))
''')
    expected_out = b"125\n56\n8\n"
    chk = run([ANLANG, "ffi-check", ABI, binding, app])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated integer macro binding", chk)
    ir = run([ANLANG, "ffi-run", ABI, binding, app])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected_out + b"0\n":
        fail("ffi-run generated integer macro binding mismatch",
             extra=f"stdout={ir.stdout!r}", proc=ir)
    ll = TMP / "macros_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, app, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated integer macro binding", em)
    exe = TMP / "macros_app.bin"
    cc = run([CLANG, "-O2", ll, "-o", exe, f"-L{TMP}", "-lmacros",
              f"-Wl,-rpath,{TMP}", "-lm", "-ldl"])
    if cc.returncode != 0 or cc.stderr:
        fail("clang link generated integer macro binding IR", cc)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected_out:
        fail("native generated integer macro binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected_out!r}")
    static_exe = TMP / "macros_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, static_lib, "-o", static_exe, "-lm",
                "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated integer macro binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected_out:
        fail("native static generated integer macro binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected_out!r}")
    CHECK_COUNT += 1

    # #define/#undef follow conditional evaluation: directives inside #if 0
    # are skipped (no redefinition diagnostics, no macro events), while
    # directives inside a taken branch take effect.
    cond_header = TMP / "macro_if0.h"
    cond_header.write_text(
        "#if 0\n#define COND_MACRO 8\n#undef COND_MACRO\n"
        "#define COND_MACRO 13\n#endif\n"
        "#if 1\n#define COND_MACRO 5\n#endif\n"
        "enum e { a = COND_MACRO };\nint f(void);\n")
    pcond = bindgen(cond_header, None, binding_id="example.maccond")
    if pcond.returncode != 0:
        fail("bindgen macro inside #if 0", pcond)
    if "(value a 5)" not in pcond.stdout.decode():
        fail("bindgen macro inside conditionals wrong value", proc=pcond)
    CHECK_COUNT += 1
    # A skipped conditional macro really is absent: using it outside rejects.
    cond_absent = TMP / "macro_if0_absent.h"
    cond_absent.write_text(
        "#if 0\n#define ONLY_DEAD 8\n#endif\n"
        "enum e { a = ONLY_DEAD };\nint f(void);\n")
    pabsent = bindgen(cond_absent, TMP / "macro_if0_absent.anlbind")
    if pabsent.returncode != 1:
        fail("bindgen macro from #if 0 unexpected declaration", pabsent)
    absent_err = pabsent.stderr.decode("utf-8", "replace")
    if ("E_TYPE_INVALID" not in absent_err or
            "unknown enum constant 'ONLY_DEAD'" not in absent_err):
        fail("bindgen macro from #if 0 missing diagnostic", pabsent)
    NEG_COUNT += 1

    # 32 nested macro expansions are accepted (depth limit boundary).
    chain_lines = [f"#define M{i} M{i + 1}\n" for i in range(31)]
    chain_lines.append("#define M31 7\n")
    chain_header = TMP / "macro_depth_ok.h"
    chain_header.write_text("".join(chain_lines) +
                            "enum e { a = M0 };\nint f(void);\n")
    pchain = bindgen(chain_header, None, binding_id="example.depthok")
    if pchain.returncode != 0:
        fail("bindgen macro depth 32 positive", pchain)
    if "(value a 7)" not in pchain.stdout.decode():
        fail("bindgen macro depth 32 wrong value", proc=pchain)
    CHECK_COUNT += 1

    # Function-like macros remain skipped and do not alter prior output:
    # the HEADER fixture with GEN_TAG(x) must match a header without it
    # byte-for-byte.
    stripped_lines = []
    skip_cont = False
    for ln in HEADER.splitlines():
        if ln.startswith("#define GEN_TAG"):
            skip_cont = ln.endswith("\\")
            continue
        if skip_cont:
            skip_cont = ln.endswith("\\")
            continue
        stripped_lines.append(ln)
    plain_header = TMP / "gen_no_fn_macro.h"
    plain_header.write_text("\n".join(stripped_lines) + "\n")
    full_out = TMP / "gen_full_macro.anlbind"
    plain_out = TMP / "gen_plain_macro.anlbind"
    pf = bindgen(TMP / "gen.h", full_out)
    pp = bindgen(plain_header, plain_out)
    if pf.returncode != 0 or pp.returncode != 0:
        fail("bindgen function-like macro stability", pf if pf.returncode else pp)
    if full_out.read_bytes() != plain_out.read_bytes():
        fail("function-like macro changed prior header output",
             extra=full_out.read_text())
    CHECK_COUNT += 1


def expect_conditionals():
    global CHECK_COUNT, NEG_COUNT
    # Core #if/#ifdef/#ifndef/#elif/#elifdef/#elifndef/#else/#endif semantics.
    header = TMP / "cond_core.h"
    header.write_text(
        "#define VAL 3\n"
        "#define FLAG 1\n"
        "#if VAL + 2 == 5 && defined(FLAG)\n"
        "int if_arith(int x);\n"
        "#endif\n"
        "#if defined MISSING\n"
        "int bad_defined(void);\n"
        "#elif defined(FLAG) && !defined(OTHER)\n"
        "int elif_defined(void);\n"
        "#else\n"
        "int bad_else(void);\n"
        "#endif\n"
        "#ifdef FLAG\n"
        "int ifdef_fn(void);\n"
        "#endif\n"
        "#ifndef FLAG\n"
        "int bad_ifndef(void);\n"
        "#else\n"
        "int ifndef_else_fn(void);\n"
        "#endif\n"
        "#if UNKNOWN_IDENTIFIER\n"
        "int bad_unknown(void);\n"
        "#elif !UNKNOWN_IDENTIFIER && 1\n"
        "int unknown_is_zero(void);\n"
        "#endif\n"
        "#if 0\n"
        "int skipped_a(void);\n"
        "#if 1\n"
        "int skipped_nested(void);\n"
        "#endif\n"
        "#else\n"
        "int else_after_zero(void);\n"
        "#endif\n"
        "#if 0\n"
        "int e0(void);\n"
        "#elif 0\n"
        "int e1(void);\n"
        "#elif VAL == 3\n"
        "int e2(void);\n"
        "#elif 1\n"
        "int e3(void);\n"
        "#else\n"
        "int e4(void);\n"
        "#endif\n"
        "#if 'A' == 65\n"
        "int char_ok(void);\n"
        "#endif\n"
        "#ifdef FLAG\n"
        "#undef FLAG\n"
        "#endif\n"
        "#ifdef FLAG\n"
        "int bad_after_undef(void);\n"
        "#else\n"
        "int after_undef_else(void);\n"
        "#endif\n"
        "#ifndef FLAG\n"
        "# define FLAG 2\n"
        "#endif\n"
        "#if FLAG == 2\n"
        "int redefined_ok(void);\n"
        "#endif\n"
        "#ifdef MISSING2\n"
        "int bad_ed0(void);\n"
        "#elifdef FLAG\n"
        "int elifdef_ok(void);\n"
        "#endif\n"
        "#ifdef FLAG\n"
        "int first_taken(void);\n"
        "#elifdef VAL\n"
        "int bad_elifdef_taken(void);\n"
        "#endif\n"
        "#ifdef MISSING3\n"
        "int bad_ed1(void);\n"
        "#elifndef MISSING3\n"
        "int elifndef_ok(void);\n"
        "#endif\n"
        "#if 1\n"
        "int trailing_branch(void);\n"
        "#else\n"
        "int bad_else_taken(void);\n"
        "#endif\n")
    p = bindgen(header, None, binding_id="example.condcore")
    if p.returncode != 0:
        fail("bindgen conditional core positive", p)
    text = p.stdout.decode()
    fn_names = re.findall(r"^    \(fn ([a-z0-9_]+)\n", text, re.M)
    expected_fns = sorted([
        "after_undef_else", "char_ok", "e2", "elif_defined", "elifdef_ok",
        "elifndef_ok", "else_after_zero", "first_taken", "if_arith",
        "ifdef_fn", "ifndef_else_fn", "redefined_ok", "trailing_branch",
        "unknown_is_zero",
    ])
    if fn_names != expected_fns:
        fail(f"unexpected conditional function set/order: {fn_names!r}",
             extra=text)
    CHECK_COUNT += 1

    # Skipped regions may contain comments, strings, chars and continuations
    # with directive-like text without confusing nesting or line tracking.
    skip_h = TMP / "cond_skip.h"
    skip_h.write_text(
        "#if 0\n"
        "/* #endif */\n"
        "// #else\n"
        "/* multi\n"
        "#elif 1\n"
        "*/\n"
        "\"#endif #else \\\" #if 0\"\n"
        "'#'\n"
        "#if 0\n"
        "#endif\n"
        "#include <unterminated\n"
        "#define SKIPPED_MACRO 1\n"
        "#endif\n"
        "#if 1\n"
        "int live_after_comments(void);\n"
        "#elif 1 / 0\n"
        "#else\n"
        "#endif\n"
        "int live_after_elif(void);\n")
    pskip = bindgen(skip_h, None, binding_id="example.condskip")
    if pskip.returncode != 0:
        fail("bindgen conditional skip lexical handling", pskip)
    skip_text = pskip.stdout.decode()
    skip_fns = re.findall(r"^    \(fn ([a-z0-9_]+)\n", skip_text, re.M)
    if skip_fns != ["live_after_comments", "live_after_elif"]:
        fail(f"unexpected conditional skip functions: {skip_fns!r}",
             extra=skip_text)
    CHECK_COUNT += 1

    # Conditionals around quoted includes inside included files, macro state
    # shared across include boundaries, include guards and line mapping.
    conddir = TMP / "cond_inc"
    conddir.mkdir()
    (conddir / "guard.h").write_text(
        "#ifndef COND_GUARD_H\n"
        "#define COND_GUARD_H\n"
        "#if GUARD_LEVEL >= 2\n"
        "int guard_high(void);\n"
        "#elif GUARD_LEVEL == 1\n"
        "int guard_low(void);\n"
        "#else\n"
        "int guard_none(void);\n"
        "#endif\n"
        "#endif\n")
    (conddir / "active_inc.h").write_text(
        "#ifndef ACTIVE_INC_H\n"
        "#define ACTIVE_INC_H\n"
        "#if defined(COND_API_H)\n"
        "int active_from_inc(void);\n"
        "#else\n"
        "int wrong_inc_branch(void);\n"
        "#endif\n"
        "#endif\n")
    (conddir / "cond_api.h").write_text(
        "#ifndef COND_API_H\n"
        "#define COND_API_H\n"
        "#define GUARD_LEVEL 2\n"
        '#include "guard.h"\n'
        '#include "guard.h"\n'
        "#if 0\n"
        '#include "missing_cond_include.h"\n'
        "int dead_decl_in_include(void);\n"
        "#endif\n"
        "#if 1\n"
        '#include "active_inc.h"\n'
        "#endif\n"
        "#endif\n")
    pinc = bindgen(conddir / "cond_api.h", None,
                   binding_id="example.condinc")
    if pinc.returncode != 0:
        fail("bindgen conditional include positive", pinc)
    inc_text = pinc.stdout.decode()
    inc_fns = re.findall(r"^    \(fn ([a-z0-9_]+)\n", inc_text, re.M)
    if inc_fns != ["active_from_inc", "guard_high"]:
        fail(f"unexpected conditional include functions: {inc_fns!r}",
             extra=inc_text)
    CHECK_COUNT += 1

    # Included-file diagnostics after skipped regions keep file:line:col, and
    # top-level diagnostics after conditionals keep original line numbers.
    cond_bad_dir = TMP / "cond_neg"
    cond_bad_dir.mkdir()
    (cond_bad_dir / "bad_inc.h").write_text(
        "#if 0\n"
        "int skipped_inc_fn(void);\n"
        "#endif\n"
        "int BadConditionalInc(void);\n")
    cond_bad = cond_bad_dir / "bad_main.h"
    cond_bad.write_text(
        '#include "bad_inc.h"\n'
        "#if 1\n"
        "int ok_fn(void);\n"
        "#endif\n"
        "int BadConditionalTop(void);\n")
    out_bad = TMP / "cond_bad.anlbind"
    pbad = bindgen(cond_bad, out_bad)
    if pbad.returncode != 1:
        fail("bindgen conditional diagnostic mapping: expected exit 1", pbad)
    bad_err = pbad.stderr.decode("utf-8", "replace")
    if "bad_inc.h:4:5:" not in bad_err:
        fail("conditional included diagnostic lost file:line:col",
             extra=bad_err)
    if out_bad.exists():
        fail("conditional negative wrote output on rejection")
    NEG_COUNT += 1
    cond_top_bad = cond_bad_dir / "bad_top.h"
    cond_top_bad.write_text(
        "#if 1\n"
        "int ok_fn(void);\n"
        "#endif\n"
        "#if 0\n"
        "int skipped_top_fn(void);\n"
        "#endif\n"
        "int BadConditionalTop(void);\n")
    ptop = bindgen(cond_top_bad, None)
    if ptop.returncode != 1:
        fail("bindgen conditional top diagnostic: expected exit 1", ptop)
    top_err = ptop.stderr.decode("utf-8", "replace")
    if "at 7:5:" not in top_err:
        fail("conditional top diagnostic lost line mapping", extra=top_err)
    NEG_COUNT += 1

    # Headers without conditional directives still emit byte-identical output
    # when conditionals wrap the same declarations with dead-branch noise.
    for label, fixture, binding_id in [
        ("HEADER", HEADER, "example.gen"),
        ("AGG", AGG_HEADER, "example.agg"),
        ("CALLBACK", CALLBACK_HEADER, "example.cbgen"),
        ("GLOBALS", GLOBALS_HEADER, "example.globals"),
        ("ARR", ARR_HEADER, "example.arr"),
    ]:
        plain_h = TMP / f"cond_stable_{label}.h"
        plain_h.write_text(fixture)
        plain_b = TMP / f"cond_stable_{label}.anlbind"
        p1 = bindgen(plain_h, plain_b, link_name="stable",
                     runtime_name=f"lib{label.lower()}.so",
                     binding_id=binding_id)
        if p1.returncode != 0:
            fail(f"bindgen conditional stability {label} plain", p1)
        wrapped_h = TMP / f"cond_wrapped_{label}.h"
        wrapped_h.write_text(
            "#if 0\n"
            "int cond_stable_dead(void);\n"
            "#endif\n"
            f"#if 1\n{fixture}#endif\n")
        wrapped_b = TMP / f"cond_wrapped_{label}.anlbind"
        p2 = bindgen(wrapped_h, wrapped_b, link_name="stable",
                     runtime_name=f"lib{label.lower()}.so",
                     binding_id=binding_id)
        if p2.returncode != 0:
            fail(f"bindgen conditional stability {label} wrapped", p2)
        if plain_b.read_bytes() != wrapped_b.read_bytes():
            fail(f"bindgen conditional wrapping changed {label} output",
                 extra=wrapped_b.read_text())
        CHECK_COUNT += 1

    # Real clang-compiled C header/library with conditional declarations:
    # dynamic and static two-backend parity.
    cdir = TMP / "cond_lib"
    cdir.mkdir()
    cheader = cdir / "condlib.h"
    cheader.write_text(
        "#include <stdint.h>\n"
        "#ifndef CONDLIB_H\n"
        "#define CONDLIB_H\n"
        "#define COND_FEATURE_A 1\n"
        "#define COND_LEVEL 3\n"
        "#if defined(COND_FEATURE_A) && COND_LEVEL >= 2\n"
        "int32_t cond_enabled(int32_t x);\n"
        "#else\n"
        "int32_t cond_disabled(int32_t x);\n"
        "#endif\n"
        "#ifdef COND_FEATURE_B\n"
        "int32_t cond_b(int32_t x);\n"
        "#elifdef COND_FEATURE_A\n"
        "int32_t cond_from_a(int32_t x);\n"
        "#endif\n"
        "#if 0\n"
        "int32_t cond_dead(int32_t x);\n"
        "#if 1\n"
        "int32_t cond_dead_nested(int32_t x);\n"
        "#endif\n"
        "#else\n"
        "int32_t cond_live(int32_t x);\n"
        "#endif\n"
        "#if 'Z' - 'A' == 25\n"
        "int32_t cond_char(int32_t x);\n"
        "#endif\n"
        "#endif\n")
    csrc = cdir / "condlib.c"
    csrc.write_text(
        '#include "condlib.h"\n'
        "int32_t cond_enabled(int32_t x) { return x + 1; }\n"
        "int32_t cond_from_a(int32_t x) { return x * 2; }\n"
        "int32_t cond_live(int32_t x) { return x + 3; }\n"
        "int32_t cond_char(int32_t x) { return x + 42; }\n")
    clib = cdir / "libcondlib.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23", "-I", cdir, csrc,
              "-o", clib])
    if cc.returncode != 0:
        fail("compile conditional C library", cc)
    cobj = cdir / "condlib.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23", "-I", cdir, csrc,
                  "-o", cobj])
    if cc_obj.returncode != 0:
        fail("compile conditional static C object", cc_obj)
    cstatic = cdir / "libcondlib.a"
    ar = run([AR, "rcs", cstatic, cobj])
    if ar.returncode != 0:
        fail("archive conditional C library", ar)
    cbinding = TMP / "condlib.anlbind"
    pb = bindgen(cheader, cbinding, link_name="condlib",
                 runtime_name=str(clib), binding_id="example.condlib")
    if pb.returncode != 0:
        fail("bindgen conditional library positive", pb)
    ctext = cbinding.read_text()
    cfns = re.findall(r"^    \(fn ([a-z0-9_]+)\n", ctext, re.M)
    if cfns != ["cond_char", "cond_enabled", "cond_from_a", "cond_live"]:
        fail(f"unexpected conditional library functions: {cfns!r}",
             extra=ctext)

    capp = TMP / "condlib_app.anl"
    capp.write_text('''(anl 1 (module condlib.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (println (unsafe (call.extern example.condlib cond_enabled
      (const i32 4))))
    (println (unsafe (call.extern example.condlib cond_from_a
      (const i32 4))))
    (println (unsafe (call.extern example.condlib cond_live
      (const i32 4))))
    (println (unsafe (call.extern example.condlib cond_char
      (const i32 4))))
    (return (const i32 0))))
''')
    expected_out = b"5\n8\n7\n46\n"
    chk = run([ANLANG, "ffi-check", ABI, cbinding, capp])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated conditional binding", chk)
    ir = run([ANLANG, "ffi-run", ABI, cbinding, capp])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected_out + b"0\n":
        fail("ffi-run generated conditional binding mismatch",
             extra=f"stdout={ir.stdout!r}", proc=ir)
    ll = TMP / "condlib_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, cbinding, capp, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated conditional binding", em)
    exe = TMP / "condlib_app.bin"
    cc2 = run([CLANG, "-O2", ll, "-o", exe, f"-L{cdir}", "-lcondlib",
               f"-Wl,-rpath,{cdir}", "-lm", "-ldl"])
    if cc2.returncode != 0 or cc2.stderr:
        fail("clang link generated conditional binding IR", cc2)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected_out:
        fail("native generated conditional binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected_out!r}")

    static_exe = TMP / "condlib_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, cstatic, "-o", static_exe, "-lm",
                "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated conditional binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected_out:
        fail("native static generated conditional binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected_out!r}")
    CHECK_COUNT += 1


def expect_error_warning_directives():
    global CHECK_COUNT, NEG_COUNT
    # Active and inactive #warning directives are accepted with no diagnostic
    # and no effect on declarations; whitespace, empty message, comments and
    # line continuations are all accepted.
    warn_h = TMP / "warn_ok.h"
    warn_h.write_text(
        "#warning plain warning\n"
        "#  warning spaced /* block */ // line\n"
        "#warning\n"
        "#warning multi \\\n"
        "  line warning\n"
        "#if 1\n"
        "#warning active branch\n"
        "int warn_active(void);\n"
        "#else\n"
        "#warning inactive else branch\n"
        "int warn_bad_else(void);\n"
        "#endif\n"
        "#if 0\n"
        "#warning inactive branch\n"
        "int warn_bad_dead(void);\n"
        "#endif\n"
        "#warningfoo unknown directive remains skipped\n"
        "#errors unknown directive remains skipped\n"
        "int warn_tail(void);\n")
    pw = bindgen(warn_h, None, binding_id="example.warnok")
    if pw.returncode != 0 or pw.stderr:
        fail("bindgen #warning positive had diagnostic or error", pw)
    wtext = pw.stdout.decode()
    wfns = re.findall(r"^    \(fn ([a-z0-9_]+)\n", wtext, re.M)
    if wfns != ["warn_active", "warn_tail"]:
        fail(f"unexpected #warning function set: {wfns!r}", extra=wtext)
    CHECK_COUNT += 1

    # #warning mixed with real declarations is byte-identical to the same
    # header without warnings.
    clean_h = TMP / "warn_clean.h"
    clean_h.write_text(
        "#include <stdint.h>\n"
        "int32_t warn_a(int32_t x);\n"
        "int32_t warn_b(int32_t y);\n")
    warned_h = TMP / "warn_mixed.h"
    warned_h.write_text(
        "#warning top\n"
        "#include <stdint.h>\n"
        "#if 1\n"
        "#warning mid\n"
        "int32_t warn_a(int32_t x);\n"
        "#endif\n"
        "#warning tail\n"
        "int32_t warn_b(int32_t y);\n"
        "#warning end\n")
    clean_b = TMP / "warn_clean.anlbind"
    warned_b = TMP / "warn_mixed.anlbind"
    pc = bindgen(clean_h, clean_b, binding_id="example.warnstable")
    if pc.returncode != 0:
        fail("bindgen #warning stability clean", pc)
    pwm = bindgen(warned_h, warned_b, binding_id="example.warnstable")
    if pwm.returncode != 0 or pwm.stderr:
        fail("bindgen #warning stability warned", pwm)
    if clean_b.read_bytes() != warned_b.read_bytes():
        fail("bindgen #warning changed output bytes",
             extra=warned_b.read_text())
    CHECK_COUNT += 1

    # Inactive #error is skipped in #if 0, nested conditionals, #else of a
    # taken branch and include-guard style dead branches.
    dead_h = TMP / "error_dead.h"
    dead_h.write_text(
        "#ifndef ERROR_DEAD_H\n"
        "#define ERROR_DEAD_H\n"
        "#if 0\n"
        "#error dead top-level branch\n"
        "#if 1\n"
        "#error dead nested branch\n"
        "#endif\n"
        "#else\n"
        "int dead_else_ok(void);\n"
        "#endif\n"
        "#if 1\n"
        "int taken_first(void);\n"
        "#elif 1\n"
        "#error skipped elif branch\n"
        "#else\n"
        "#error skipped else branch\n"
        "#endif\n"
        "#ifdef MISSING_GUARD_FEATURE\n"
        "#error unsupported configuration\n"
        "#endif\n"
        "#endif\n")
    pd = bindgen(dead_h, None, binding_id="example.errdead")
    if pd.returncode != 0 or pd.stderr:
        fail("bindgen inactive #error positive", pd)
    dfns = re.findall(r"^    \(fn ([a-z0-9_]+)\n", pd.stdout.decode(), re.M)
    if dfns != ["dead_else_ok", "taken_first"]:
        fail(f"unexpected inactive #error functions: {dfns!r}",
             extra=pd.stdout.decode())
    CHECK_COUNT += 1

    # #error inside an included file is skipped when the include is in an
    # inactive branch (quoted and angle-bracket), and when the error sits in an
    # inactive branch of an actively included file.
    ew_dir = TMP / "errwarn_inc"
    ew_dir.mkdir()
    (ew_dir / "dead_error.h").write_text("#error included dead error\n"
                                         "int dead_inc_fn(void);\n")
    (ew_dir / "angle_dead.h").write_text("#error angle dead error\n"
                                         "int angle_dead_fn(void);\n")
    (ew_dir / "guarded_error.h").write_text(
        "#ifndef GUARDED_ERROR_H\n"
        "#define GUARDED_ERROR_H\n"
        "#if 0\n"
        "#error guarded dead error\n"
        "#endif\n"
        "int guarded_ok(void);\n"
        "#endif\n")
    inc_main = ew_dir / "main.h"
    inc_main.write_text(
        "#if 0\n"
        '#include "dead_error.h"\n'
        "#include <angle_dead.h>\n"
        "#endif\n"
        '#include "guarded_error.h"\n'
        "int main_ok(void);\n")
    pi = bindgen(inc_main, None, binding_id="example.errinc",
                 extra=["--include-dir", ew_dir])
    if pi.returncode != 0 or pi.stderr:
        fail("bindgen inactive included #error positive", pi)
    ifns = re.findall(r"^    \(fn ([a-z0-9_]+)\n", pi.stdout.decode(), re.M)
    if ifns != ["guarded_ok", "main_ok"]:
        fail(f"unexpected inactive include #error functions: {ifns!r}",
             extra=pi.stdout.decode())
    CHECK_COUNT += 1

    # Active #error fails with E_UNSUPPORTED, a stable message containing the
    # trimmed/comment-stripped directive text, no output file, and fail-fast
    # behavior (later invalid tokens are never parsed).
    neg_cases = [
        ("message", "#error unsupported API\nint f(void);\n",
         ["E_UNSUPPORTED", "#error directive in bindgen: unsupported API"],
         "at 1:1:"),
        ("empty", "#error\nint f(void);\n",
         ["E_UNSUPPORTED", "#error directive in bindgen"], "at 1:1:"),
        ("comment-only", "#error /* nothing here */ // tail\nint f(void);\n",
         ["E_UNSUPPORTED", "#error directive in bindgen"], "at 1:1:"),
        ("strip-comments",
         "#  error   keep me /* drop */ // drop too\nint f(void);\n",
         ["#error directive in bindgen: keep me"], "at 1:1:"),
        ("continuation",
         "#error first \\\n"
         "  second\nint f(void);\n",
         ["#error directive in bindgen: first", "second"], "at 1:1:"),
        ("active-if",
         "#if 1\n"
         "#error active branch\n"
         "#endif\nint f(void);\n",
         ["E_UNSUPPORTED", "#error directive in bindgen: active branch"],
         "at 2:1:"),
        ("active-elif",
         "#if 0\n"
         "int skipped(void);\n"
         "#elif 1\n"
         "#error taken elif\n"
         "#else\n"
         "int skipped_else(void);\n"
         "#endif\n",
         ["E_UNSUPPORTED", "#error directive in bindgen: taken elif"],
         "at 4:1:"),
        ("active-nested",
         "#if 1\n"
         "#if 1\n"
         "#error nested active\n"
         "#endif\n"
         "#endif\n",
         ["#error directive in bindgen: nested active"], "at 3:1:"),
        ("fail-fast",
         "#error stop now\n"
         "int BadUppercase(void);\n"
         "@@@\n",
         ["#error directive in bindgen: stop now"], "at 1:1:"),
        ("active-after-decl",
         "int ok_fn(void);\n"
         "#error later failure\n"
         "int never_parsed(void);\n",
         ["#error directive in bindgen: later failure"], "at 2:1:"),
    ]
    for name, content, needles, anchor in neg_cases:
        h = TMP / f"errwarn_neg_{name}.h"
        h.write_text(content)
        out = TMP / f"errwarn_neg_{name}.anlbind"
        if out.exists():
            out.unlink()
        p = bindgen(h, out)
        if p.returncode != 1:
            fail(f"bindgen active #error {name}: expected exit 1", p)
        err = p.stderr.decode("utf-8", "replace")
        if anchor not in err:
            fail(f"bindgen active #error {name}: missing anchor {anchor!r}",
                 extra=err)
        for needle in needles:
            if needle not in err:
                fail(f"bindgen active #error {name}: missing {needle!r}",
                     extra=err)
        if name == "strip-comments" and ("drop" in err or "/*" in err):
            fail("bindgen active #error retained stripped comment", extra=err)
        if name == "comment-only" and "#error directive in bindgen:" in err:
            fail("bindgen active #error empty text emitted colon suffix",
                 extra=err)
        if "BadUppercase" in err or "unexpected character" in err:
            fail("bindgen active #error did not fail fast", extra=err)
        if out.exists():
            fail(f"bindgen active #error {name}: wrote output on rejection")
        NEG_COUNT += 1

    # Active #error inside an included quoted/angle file carries the
    # file:line:col prefix and anchors to the top-level include line.
    (ew_dir / "active_error.h").write_text(
        "#if 0\n"
        "int dead(void);\n"
        "#endif\n"
        "#error include rejected\n")
    (ew_dir / "angle_error.h").write_text("#error angle rejected\n")
    inc_quoted = ew_dir / "active_main.h"
    inc_quoted.write_text(
        "int before_ok(void);\n"
        '#include "active_error.h"\n'
        "int after_never(void);\n")
    out_inc = TMP / "errwarn_inc_quoted.anlbind"
    pq = bindgen(inc_quoted, out_inc)
    if pq.returncode != 1:
        fail("bindgen included active #error: expected exit 1", pq)
    qerr = pq.stderr.decode("utf-8", "replace")
    for needle in ("E_UNSUPPORTED",
                   "active_error.h:4:1:",
                   "#error directive in bindgen: include rejected"):
        if needle not in qerr:
            fail(f"included active #error missing {needle!r}", extra=qerr)
    if out_inc.exists():
        fail("included active #error wrote output on rejection")
    NEG_COUNT += 1

    inc_angle = ew_dir / "angle_main.h"
    inc_angle.write_text(
        "#if 1\n"
        "#include <angle_error.h>\n"
        "#endif\n")
    out_angle = TMP / "errwarn_inc_angle.anlbind"
    pa = bindgen(inc_angle, out_angle, extra=["--include-dir", ew_dir])
    if pa.returncode != 1:
        fail("bindgen angle included active #error: expected exit 1", pa)
    aerr = pa.stderr.decode("utf-8", "replace")
    for needle in ("E_UNSUPPORTED",
                   "angle_error.h:1:1:",
                   "#error directive in bindgen: angle rejected"):
        if needle not in aerr:
            fail(f"angle included active #error missing {needle!r}",
                 extra=aerr)
    if out_angle.exists():
        fail("angle included active #error wrote output on rejection")
    NEG_COUNT += 1

    # Macro/include combinations: #error guarded by a macro definition is
    # rejected once the branch becomes active, and #errors is not #error.
    macro_err = TMP / "errwarn_macro_active.h"
    macro_err.write_text(
        "#define ENABLE_BAD_PATH 1\n"
        "#ifdef ENABLE_BAD_PATH\n"
        "#error macro enabled unsupported path\n"
        "#endif\n")
    pm = bindgen(macro_err, TMP / "errwarn_macro_active.anlbind")
    if pm.returncode != 1:
        fail("bindgen macro-gated active #error: expected exit 1", pm)
    merr = pm.stderr.decode("utf-8", "replace")
    if ("#error directive in bindgen: macro enabled unsupported path"
            not in merr):
        fail("bindgen macro-gated active #error diagnostic mismatch",
             extra=merr)
    NEG_COUNT += 1

    prefix_h = TMP / "errwarn_prefix.h"
    prefix_h.write_text(
        "#errors mock_error_directive_identifier\n"
        "#error_value_macro 3\n"
        "int prefix_ok(void);\n")
    pp = bindgen(prefix_h, None)
    if pp.returncode != 0 or pp.stderr:
        fail("bindgen #errors was mistaken for #error", pp)
    pfns = re.findall(r"^    \(fn ([a-z0-9_]+)\n", pp.stdout.decode(), re.M)
    if pfns != ["prefix_ok"]:
        fail(f"unexpected #errors prefix functions: {pfns!r}",
             extra=pp.stdout.decode())
    CHECK_COUNT += 1


def expect_function_like_macros():
    global CHECK_COUNT, NEG_COUNT
    fndir = TMP / "fn_macro_pos"
    (fndir / "inc").mkdir(parents=True)
    (fndir / "inc" / "fn_cond_inc.h").write_text(
        "#ifndef FN_COND_INC_H\n"
        "#define FN_COND_INC_H\n"
        "#define FN_INC_MACRO(x) ((x) * 3)\n"
        "#ifdef FN_INC_MACRO\n"
        "int32_t fn_from_include(void);\n"
        "#endif\n"
        "#endif\n")
    header = fndir / "fn_macro_cond.h"
    header.write_text('''#include <stdint.h>
#define FN_DEF(x) ((x) + 1)
#define FN_MULTI(a, b) \
  ((a) * (b))
#define FN_UNDEF(x) (x)
#define FN_REDEF(x) ((x) + 1)
#define FN_REDEF(y) ((y) + 2)
#define FN_WEIRD(1) bogus
#define FN_UNCLOSED(
#define FN_MIX_FWD 1
#define FN_MIX_FWD(x) ((x) + 1)
#define FN_MIX_REV(x) ((x) + 1)
#define FN_MIX_REV 7
#ifdef FN_DEF
int32_t fn_def_ifdef(void);
#else
int32_t fn_bad_ifdef(void);
#endif
#ifndef FN_DEF
int32_t fn_bad_ifndef(void);
#else
int32_t fn_def_ifndef_else(void);
#endif
#if defined(FN_DEF)
int32_t fn_def_defined_paren(void);
#endif
#if defined FN_DEF
int32_t fn_def_defined_bare(void);
#endif
#ifndef FN_MISSING
int32_t fn_missing_ifndef(void);
#else
int32_t fn_bad_missing_ifndef(void);
#endif
#if defined(FN_MISSING)
int32_t fn_bad_missing_defined(void);
#else
int32_t fn_missing_defined_else(void);
#endif
#ifdef FN_MISSING
int32_t fn_bad_missing_ifdef(void);
#elifdef FN_DEF
int32_t fn_elifdef_fn(void);
#endif
#ifndef FN_DEF
int32_t fn_bad_elifndef_prior(void);
#elifndef FN_MISSING
int32_t fn_elifndef_fn(void);
#endif
#undef FN_UNDEF
#ifdef FN_UNDEF
int32_t fn_bad_after_undef(void);
#else
int32_t fn_after_undef(void);
#endif
#ifdef FN_UNDEF
int32_t fn_bad_after_undef2(void);
#elifndef FN_UNDEF
int32_t fn_after_undef_elifndef(void);
#endif
#ifdef FN_REDEF
int32_t fn_redef_still_defined(void);
#endif
#ifdef FN_WEIRD
int32_t fn_weird_defined(void);
#endif
#ifdef FN_UNCLOSED
int32_t fn_unclosed_defined(void);
#endif
#ifdef FN_MIX_FWD
int32_t fn_mix_fwd_defined(void);
#endif
enum fn_mix_e { fn_mix_rev_value = FN_MIX_REV };
#if FN_MIX_REV == 7
int32_t fn_mix_rev_object(void);
#endif
#define FN_RELIFE(x) x
#undef FN_RELIFE
#define FN_RELIFE(y) y
#ifdef FN_RELIFE
int32_t fn_relife_defined(void);
#endif
#define FN_SWITCH(x) x
#undef FN_SWITCH
#define FN_SWITCH 9
enum fn_switch_e { fn_switch_value = FN_SWITCH };
#ifdef FN_SWITCH
int32_t fn_switch_defined(void);
#endif
#ifdef FN_DEF
#include "inc/fn_cond_inc.h"
#endif
#ifdef FN_INC_MACRO
int32_t fn_include_macro_visible(void);
#endif
#ifdef FN_MISSING_INC
#include "inc/does_not_exist_fn.h"
int32_t fn_bad_missing_include(void);
#endif
''')
    p = bindgen(header, None, binding_id="example.fnmacro")
    if p.returncode != 0:
        fail("bindgen function-like macro defined-ness positive", p)
    text = p.stdout.decode()
    fn_names = re.findall(r"^    \(fn ([a-z0-9_]+)\n", text, re.M)
    expected_fns = sorted([
        "fn_after_undef", "fn_after_undef_elifndef", "fn_def_defined_bare",
        "fn_def_defined_paren", "fn_def_ifdef", "fn_def_ifndef_else",
        "fn_elifdef_fn", "fn_elifndef_fn", "fn_from_include",
        "fn_include_macro_visible", "fn_missing_defined_else",
        "fn_missing_ifndef", "fn_mix_fwd_defined", "fn_mix_rev_object",
        "fn_redef_still_defined", "fn_relife_defined",
        "fn_switch_defined", "fn_unclosed_defined", "fn_weird_defined",
    ])
    if fn_names != expected_fns:
        fail(f"unexpected function-like macro function set/order: "
             f"{fn_names!r}", extra=text)
    if "(value fn_mix_rev_value 7)" not in text:
        fail("function-like -> object-like replacement value mismatch",
             extra=text)
    if "(value fn_switch_value 9)" not in text:
        fail("undef function-like then object-like value mismatch",
             extra=text)
    if "fn_bad_" in text:
        fail("function-like macro condition emitted dead branch", extra=text)
    CHECK_COUNT += 1

    # HEADER's multiline GEN_TAG(x) function-like macro is visible to #ifdef:
    # the guarded branch is taken while its prior output stays byte-identical
    # (checked in expect_integer_macros).
    guarded = TMP / "gen_fn_macro_guard.h"
    guarded.write_text(
        HEADER +
        "#ifdef GEN_TAG\n"
        "int32_t gen_tag_defined(int32_t x);\n"
        "#else\n"
        "int32_t gen_tag_branch_wrong(int32_t x);\n"
        "#endif\n")
    pguard = bindgen(guarded, None, binding_id="example.genguard")
    if pguard.returncode != 0:
        fail("bindgen HEADER GEN_TAG #ifdef positive", pguard)
    gtext = pguard.stdout.decode()
    if ("gen_tag_defined" not in gtext or
            "gen_tag_branch_wrong" in gtext):
        fail("HEADER GEN_TAG #ifdef wrong branch", extra=gtext)
    CHECK_COUNT += 1

    # Real clang-compiled C library gated by function-like macro defined-ness:
    # dynamic and static two-backend parity.
    cdir = TMP / "fn_macro_lib"
    cdir.mkdir()
    cheader = cdir / "fnlib.h"
    cheader.write_text(
        "#include <stdint.h>\n"
        "#ifndef FNLIB_H\n"
        "#define FNLIB_H\n"
        "#define FNLIB_ADD(a, b) ((a) + (b))\n"
        "#define FNLIB_MUL(a, b) ((a) * (b))\n"
        "#ifdef FNLIB_ADD\n"
        "int32_t fnlib_add_enabled(int32_t x);\n"
        "#else\n"
        "int32_t fnlib_add_disabled(int32_t x);\n"
        "#endif\n"
        "#if defined(FNLIB_MUL) && !defined(FNLIB_MISSING)\n"
        "int32_t fnlib_mul_enabled(int32_t x);\n"
        "#else\n"
        "int32_t fnlib_mul_disabled(int32_t x);\n"
        "#endif\n"
        "#undef FNLIB_ADD\n"
        "#ifdef FNLIB_ADD\n"
        "int32_t fnlib_add_still_defined(int32_t x);\n"
        "#else\n"
        "int32_t fnlib_add_removed(int32_t x);\n"
        "#endif\n"
        "#ifndef FNLIB_MUL\n"
        "int32_t fnlib_mul_missing(int32_t x);\n"
        "#else\n"
        "int32_t fnlib_mul_present(int32_t x);\n"
        "#endif\n"
        "#endif\n")
    csrc = cdir / "fnlib.c"
    csrc.write_text(
        '#include "fnlib.h"\n'
        "int32_t fnlib_add_enabled(int32_t x) { return x + 1; }\n"
        "int32_t fnlib_mul_enabled(int32_t x) { return x * 2; }\n"
        "int32_t fnlib_add_removed(int32_t x) { return x + 3; }\n"
        "int32_t fnlib_mul_present(int32_t x) { return x + 5; }\n")
    clib = cdir / "libfnlib.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23", "-I", cdir, csrc,
              "-o", clib])
    if cc.returncode != 0:
        fail("compile function-like macro C library", cc)
    cobj = cdir / "fnlib.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23", "-I", cdir,
                  csrc, "-o", cobj])
    if cc_obj.returncode != 0:
        fail("compile function-like macro static C object", cc_obj)
    cstatic = cdir / "libfnlib.a"
    ar = run([AR, "rcs", cstatic, cobj])
    if ar.returncode != 0:
        fail("archive function-like macro C library", ar)
    cbinding = TMP / "fnlib.anlbind"
    pb = bindgen(cheader, cbinding, link_name="fnlib",
                 runtime_name=str(clib), binding_id="example.fnlib")
    if pb.returncode != 0:
        fail("bindgen function-like macro library positive", pb)
    ctext = cbinding.read_text()
    cfns = re.findall(r"^    \(fn ([a-z0-9_]+)\n", ctext, re.M)
    expected_cfns = ["fnlib_add_enabled", "fnlib_add_removed",
                     "fnlib_mul_enabled", "fnlib_mul_present"]
    if cfns != expected_cfns:
        fail(f"unexpected function-like macro library functions: {cfns!r}",
             extra=ctext)
    capp = TMP / "fnlib_app.anl"
    capp.write_text('''(anl 1 (module fnlib.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (println (unsafe (call.extern example.fnlib fnlib_add_enabled
      (const i32 4))))
    (println (unsafe (call.extern example.fnlib fnlib_mul_enabled
      (const i32 4))))
    (println (unsafe (call.extern example.fnlib fnlib_add_removed
      (const i32 4))))
    (println (unsafe (call.extern example.fnlib fnlib_mul_present
      (const i32 4))))
    (return (const i32 0))))
''')
    expected_out = b"5\n8\n7\n9\n"
    chk = run([ANLANG, "ffi-check", ABI, cbinding, capp])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated function-like macro binding", chk)
    ir = run([ANLANG, "ffi-run", ABI, cbinding, capp])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected_out + b"0\n":
        fail("ffi-run generated function-like macro binding mismatch",
             extra=f"stdout={ir.stdout!r}", proc=ir)
    ll = TMP / "fnlib_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, cbinding, capp, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated function-like macro binding", em)
    exe = TMP / "fnlib_app.bin"
    cc2 = run([CLANG, "-O2", ll, "-o", exe, f"-L{cdir}", "-lfnlib",
               f"-Wl,-rpath,{cdir}", "-lm", "-ldl"])
    if cc2.returncode != 0 or cc2.stderr:
        fail("clang link generated function-like macro binding IR", cc2)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected_out:
        fail("native generated function-like macro binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected_out!r}")
    static_exe = TMP / "fnlib_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, cstatic, "-o", static_exe, "-lm", "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated function-like macro binding IR",
             cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected_out:
        fail("native static generated function-like macro binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected_out!r}")
    CHECK_COUNT += 1


def expect_sizeof():
    global CHECK_COUNT, NEG_COUNT
    # Direct enumeration/macro-body positives replacing the former negatives.
    simple = TMP / "sizeof_simple.h"
    simple.write_text(
        "#define M sizeof(int)\n"
        "enum e { a = sizeof(int), b = M, c = sizeof(long) * 2 };\n"
        "typedef int arr[sizeof(int) * 2 + 1];\n"
        "struct s { arr data; };\n"
        "int take(struct s v);\n")
    ps = bindgen(simple, None, binding_id="example.sizsimple")
    if ps.returncode != 0:
        fail("bindgen sizeof enum/macro positive", ps)
    stext = ps.stdout.decode()
    for needle in ("(value a 4)", "(value b 4)", "(value c 16)",
                   "(array c-int 9)",
                   "(layout-check (size 36) (align 4) (offset data 0))"):
        if needle not in stext:
            fail(f"bindgen sizeof simple output missing {needle!r}",
                 extra=stext)
    CHECK_COUNT += 1

    # Positive matrix: scalar categories, typedefs, pointers, arrays,
    # complete aggregates/enums, expressions and layout consistency.
    szdir = TMP / "sizeof_lib"
    szdir.mkdir()
    header = szdir / "szlib.h"
    header.write_text('''#include <stdint.h>
#include <stddef.h>
#include <sys/types.h>

typedef int32_t sz_i32;
typedef int64_t sz_arr3[3];
typedef struct sz_pair sz_pair_t;
struct sz_pair { char tag; int32_t value; };
union sz_union { char c; double d; };
enum sz_enum { sz_enum_a = 1, sz_enum_b = 2 };
enum sz_enum16 : unsigned short { sz_enum16_a = 1 };

#define SZ_INT sizeof(int)
#define SZ_STRUCT (sizeof(struct sz_pair) * 2 + sizeof(char))
#define SZ_NESTED (SZ_STRUCT + sizeof(long))

enum sz_values {
  sv_bool = sizeof(_Bool),
  sv_char = sizeof(char),
  sv_schar = sizeof(signed char),
  sv_uchar = sizeof(unsigned char),
  sv_short = sizeof(short),
  sv_ushort = sizeof(unsigned short),
  sv_int = sizeof(int),
  sv_signed = sizeof(signed),
  sv_signed_int = sizeof(signed int),
  sv_uint = sizeof(unsigned),
  sv_uint_int = sizeof(unsigned int),
  sv_long = sizeof(long),
  sv_long_int = sizeof(long int),
  sv_signed_long = sizeof(signed long),
  sv_signed_long_int = sizeof(signed long int),
  sv_ulong = sizeof(unsigned long),
  sv_ulong_int = sizeof(unsigned long int),
  sv_llong = sizeof(long long),
  sv_llong_int = sizeof(long long int),
  sv_signed_llong = sizeof(signed long long),
  sv_signed_llong_int = sizeof(signed long long int),
  sv_ullong = sizeof(unsigned long long),
  sv_ullong_int = sizeof(unsigned long long int),
  sv_float = sizeof(float),
  sv_double = sizeof(double),
  sv_i32 = sizeof(int32_t),
  sv_u64 = sizeof(uint64_t),
  sv_size = sizeof(size_t),
  sv_ssize = sizeof(ssize_t),
  sv_ptrdiff = sizeof(ptrdiff_t),
  sv_user_td = sizeof(sz_i32),
  sv_arr_td = sizeof(sz_arr3),
  sv_ptr = sizeof(int *),
  sv_const_ptr = sizeof(const int *),
  sv_ptr_const = sizeof(int * const),
  sv_pp = sizeof(int **),
  sv_voidptr = sizeof(void *),
  sv_struct = sizeof(struct sz_pair),
  sv_struct_td = sizeof(sz_pair_t),
  sv_union = sizeof(union sz_union),
  sv_enum = sizeof(enum sz_enum),
  sv_enum16 = sizeof(enum sz_enum16),
  sv_arr = sizeof(int[3]),
  sv_md = sizeof(int[2][3]),
  sv_ptr_arr = sizeof(int *[3]),
  sv_sz_pair_arr = sizeof(struct sz_pair[2]),
  sv_expr = sizeof(int) * 2 + 1,
  sv_sub = sizeof(struct sz_pair) - sizeof(char),
  sv_tern = sizeof(char) < sizeof(double) ? sizeof(long) : 0,
  sv_macro = SZ_INT,
  sv_macro_expr = SZ_STRUCT,
  sv_macro_nested = SZ_NESTED,
  sv_nested = sizeof(int[sizeof(long)]),
  sv_qual = sizeof(const volatile int)
};

typedef int sz_pair_arr[sizeof(struct sz_pair)];
typedef int sz_bounds[sizeof(int) * 2 + 1];
struct sz_nested {
  sz_pair_t pair;
  int grid[2][sizeof(long) / sizeof(int)];
  char tail[sizeof(struct sz_pair) - sizeof(int)];
};
struct sz_tail_probe {
  int data[sizeof(int) * 2 + 1];
  char tail[sizeof(double)];
};
struct sz_arrays { sz_pair_arr pairs; sz_bounds bounds; };

int32_t sz_layout_probe(void);
int32_t sz_enum_checks(void);
int32_t sz_nested_layout(void);
int32_t sz_macro_value(void);
int32_t sz_bounds_size(void);
''')
    src = szdir / "szlib.c"
    src.write_text('''#include "szlib.h"
#include <stddef.h>
int32_t sz_layout_probe(void) {
  if (sizeof(_Bool) != 1) return 101;
  if (sizeof(char) != 1) return 102;
  if (sizeof(short) != 2) return 103;
  if (sizeof(int) != 4) return 104;
  if (sizeof(long) != 8) return 105;
  if (sizeof(long long) != 8) return 106;
  if (sizeof(float) != 4) return 107;
  if (sizeof(double) != 8) return 108;
  if (sizeof(void *) != 8) return 109;
  if (sizeof(struct sz_pair) != 8) return 110;
  if (sizeof(union sz_union) != 8) return 111;
  if (sizeof(enum sz_enum) != 4) return 112;
  if (sizeof(enum sz_enum16) != 2) return 113;
  if (sizeof(int[2][3]) != 24) return 114;
  if (sizeof(int *[3]) != 24) return 115;
  if (sizeof(sz_arr3) != 24) return 116;
  if (sizeof(sz_i32) != 4) return 117;
  if (sizeof(sz_pair_arr) != 32) return 118;
  if (sizeof(sz_bounds) != 36) return 119;
  return 0;
}
int32_t sz_enum_checks(void) {
  if (sv_bool != sizeof(_Bool)) return 201;
  if (sv_char != sizeof(char)) return 202;
  if (sv_schar != sizeof(signed char)) return 203;
  if (sv_uchar != sizeof(unsigned char)) return 204;
  if (sv_short != sizeof(short)) return 205;
  if (sv_ushort != sizeof(unsigned short)) return 206;
  if (sv_int != sizeof(int)) return 207;
  if (sv_signed != sizeof(signed)) return 208;
  if (sv_signed_int != sizeof(signed int)) return 209;
  if (sv_uint != sizeof(unsigned)) return 210;
  if (sv_uint_int != sizeof(unsigned int)) return 211;
  if (sv_long != sizeof(long)) return 212;
  if (sv_long_int != sizeof(long int)) return 213;
  if (sv_signed_long != sizeof(signed long)) return 214;
  if (sv_signed_long_int != sizeof(signed long int)) return 215;
  if (sv_ulong != sizeof(unsigned long)) return 216;
  if (sv_ulong_int != sizeof(unsigned long int)) return 217;
  if (sv_llong != sizeof(long long)) return 218;
  if (sv_llong_int != sizeof(long long int)) return 219;
  if (sv_signed_llong != sizeof(signed long long)) return 220;
  if (sv_signed_llong_int != sizeof(signed long long int)) return 221;
  if (sv_ullong != sizeof(unsigned long long)) return 222;
  if (sv_ullong_int != sizeof(unsigned long long int)) return 223;
  if (sv_float != sizeof(float)) return 224;
  if (sv_double != sizeof(double)) return 225;
  if (sv_i32 != sizeof(int32_t)) return 226;
  if (sv_u64 != sizeof(uint64_t)) return 227;
  if (sv_size != sizeof(size_t)) return 228;
  if (sv_ssize != sizeof(ssize_t)) return 229;
  if (sv_ptrdiff != sizeof(ptrdiff_t)) return 230;
  if (sv_user_td != sizeof(sz_i32)) return 231;
  if (sv_arr_td != sizeof(sz_arr3)) return 232;
  if (sv_ptr != sizeof(int *)) return 233;
  if (sv_const_ptr != sizeof(const int *)) return 234;
  if (sv_ptr_const != sizeof(int * const)) return 235;
  if (sv_pp != sizeof(int **)) return 236;
  if (sv_voidptr != sizeof(void *)) return 237;
  if (sv_struct != sizeof(struct sz_pair)) return 238;
  if (sv_struct_td != sizeof(sz_pair_t)) return 239;
  if (sv_union != sizeof(union sz_union)) return 240;
  if (sv_enum != sizeof(enum sz_enum)) return 241;
  if (sv_enum16 != sizeof(enum sz_enum16)) return 242;
  if (sv_arr != sizeof(int[3])) return 243;
  if (sv_md != sizeof(int[2][3])) return 244;
  if (sv_ptr_arr != sizeof(int *[3])) return 245;
  if (sv_sz_pair_arr != sizeof(struct sz_pair[2])) return 246;
  if (sv_expr != sizeof(int) * 2 + 1) return 247;
  if (sv_sub != sizeof(struct sz_pair) - sizeof(char)) return 248;
  if (sv_tern != (sizeof(char) < sizeof(double) ? sizeof(long) : 0))
    return 249;
  if (sv_macro != SZ_INT) return 250;
  if (sv_macro_expr != SZ_STRUCT) return 251;
  if (sv_macro_nested != SZ_NESTED) return 252;
  if (sv_nested != sizeof(int[sizeof(long)])) return 253;
  if (sv_qual != sizeof(const volatile int)) return 254;
  return 0;
}
int32_t sz_nested_layout(void) {
  if (sizeof(struct sz_nested) != 28) return 301;
  if (offsetof(struct sz_nested, pair) != 0) return 302;
  if (offsetof(struct sz_nested, grid) != 8) return 303;
  if (offsetof(struct sz_nested, tail) != 24) return 304;
  if (sizeof(struct sz_tail_probe) != 44) return 305;
  if (offsetof(struct sz_tail_probe, data) != 0) return 306;
  if (offsetof(struct sz_tail_probe, tail) != 36) return 307;
  if (sizeof(struct sz_arrays) != 68) return 308;
  if (offsetof(struct sz_arrays, bounds) != 32) return 309;
  return 0;
}
int32_t sz_macro_value(void) { return (int32_t)SZ_NESTED; }
int32_t sz_bounds_size(void) { return (int32_t)sizeof(sz_bounds); }
''')
    lib = szdir / "libszlib.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23", "-I", szdir, src,
              "-o", lib])
    if cc.returncode != 0:
        fail("compile sizeof C library", cc)
    obj = szdir / "szlib.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23", "-I", szdir,
                  src, "-o", obj])
    if cc_obj.returncode != 0:
        fail("compile sizeof static C object", cc_obj)
    static_lib = szdir / "libszlib.a"
    ar = run([AR, "rcs", static_lib, obj])
    if ar.returncode != 0:
        fail("archive sizeof C library", ar)
    binding = TMP / "szlib.anlbind"
    pb = bindgen(header, binding, link_name="szlib", runtime_name=str(lib),
                 binding_id="example.szlib")
    if pb.returncode != 0:
        fail("bindgen sizeof positive", pb)
    text = binding.read_text()
    expected = [
        "(value sv_bool 1)", "(value sv_char 1)", "(value sv_schar 1)",
        "(value sv_uchar 1)", "(value sv_short 2)",
        "(value sv_ushort 2)", "(value sv_int 4)", "(value sv_signed 4)",
        "(value sv_signed_int 4)", "(value sv_uint 4)",
        "(value sv_uint_int 4)", "(value sv_long 8)",
        "(value sv_long_int 8)", "(value sv_signed_long 8)",
        "(value sv_signed_long_int 8)", "(value sv_ulong 8)",
        "(value sv_ulong_int 8)", "(value sv_llong 8)",
        "(value sv_llong_int 8)", "(value sv_signed_llong 8)",
        "(value sv_signed_llong_int 8)", "(value sv_ullong 8)",
        "(value sv_ullong_int 8)", "(value sv_float 4)",
        "(value sv_double 8)", "(value sv_i32 4)", "(value sv_u64 8)",
        "(value sv_size 8)", "(value sv_ssize 8)",
        "(value sv_ptrdiff 8)", "(value sv_user_td 4)",
        "(value sv_arr_td 24)", "(value sv_ptr 8)",
        "(value sv_const_ptr 8)", "(value sv_ptr_const 8)",
        "(value sv_pp 8)", "(value sv_voidptr 8)",
        "(value sv_struct 8)", "(value sv_struct_td 8)",
        "(value sv_union 8)", "(value sv_enum 4)",
        "(value sv_enum16 2)", "(value sv_arr 12)", "(value sv_md 24)",
        "(value sv_ptr_arr 24)", "(value sv_sz_pair_arr 16)",
        "(value sv_expr 9)", "(value sv_sub 7)", "(value sv_tern 8)",
        "(value sv_macro 4)", "(value sv_macro_expr 17)",
        "(value sv_macro_nested 25)", "(value sv_nested 32)",
        "(value sv_qual 4)",
        "(field grid (array (array c-int 2) 2))",
        "(field tail (array c-char 4))",
        "(field pairs (array c-int 8))",
        "(field bounds (array c-int 9))",
        "(layout-check (size 8) (align 4) (offset tag 0) "
        "(offset value 4))",
        "(layout-check (size 28) (align 4) (offset pair 0) "
        "(offset grid 8) (offset tail 24))",
        "(layout-check (size 44) (align 4) (offset data 0) "
        "(offset tail 36))",
        "(layout-check (size 68) (align 4) (offset pairs 0) "
        "(offset bounds 32))",
    ]
    for needle in expected:
        if needle not in text:
            fail(f"bindgen sizeof output missing {needle!r}", extra=text)
    if ("(layout-check (size 8) (align 8) (offset c 0) "
            "(offset d 0))") not in text:
        fail("bindgen sizeof union layout missing", extra=text)
    CHECK_COUNT += 1

    app = TMP / "szlib_app.anl"
    app.write_text('''(anl 1 (module szlib.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (println (unsafe (call.extern example.szlib sz_layout_probe)))
    (println (unsafe (call.extern example.szlib sz_enum_checks)))
    (println (unsafe (call.extern example.szlib sz_nested_layout)))
    (println (unsafe (call.extern example.szlib sz_macro_value)))
    (println (unsafe (call.extern example.szlib sz_bounds_size)))
    (return (const i32 0))))
''')
    expected_out = b"0\n0\n0\n25\n36\n"
    chk = run([ANLANG, "ffi-check", ABI, binding, app])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated sizeof binding", chk)
    ir = run([ANLANG, "ffi-run", ABI, binding, app])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected_out + b"0\n":
        fail("ffi-run generated sizeof binding mismatch",
             extra=f"stdout={ir.stdout!r}", proc=ir)
    ll = TMP / "szlib_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, app, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated sizeof binding", em)
    exe = TMP / "szlib_app.bin"
    cc2 = run([CLANG, "-O2", ll, "-o", exe, f"-L{szdir}", "-lszlib",
               f"-Wl,-rpath,{szdir}", "-lm", "-ldl"])
    if cc2.returncode != 0 or cc2.stderr:
        fail("clang link generated sizeof binding IR", cc2)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected_out:
        fail("native generated sizeof binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected_out!r}")
    static_exe = TMP / "szlib_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, static_lib, "-o", static_exe, "-lm",
                "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated sizeof binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected_out:
        fail("native static generated sizeof binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected_out!r}")
    CHECK_COUNT += 1

    # Headers without sizeof stay byte-identical to their literal-evaluated
    # form (the main lexer and emitter are untouched).
    plain_h = TMP / "sizeof_free_plain.h"
    plain_h.write_text(
        "#define FREE_ARR 4\n"
        "enum free_vals { free_a = 1 << 2, free_b = free_a + 1 };\n"
        "typedef int free_arr[free_b - 1];\n"
        "struct free_s { int data[free_b]; char tail[free_a]; };\n"
        "int take_free(struct free_s s, free_arr a);\n")
    literal_h = TMP / "sizeof_free_literal.h"
    literal_h.write_text(
        "enum free_vals { free_a = 4, free_b = 5 };\n"
        "typedef int free_arr[4];\n"
        "struct free_s { int data[5]; char tail[4]; };\n"
        "int take_free(struct free_s s, free_arr a);\n")
    pb1 = bindgen(plain_h, None, binding_id="example.free")
    pb2 = bindgen(literal_h, None, binding_id="example.free")
    if pb1.returncode != 0 or pb2.returncode != 0:
        fail("bindgen sizeof-free stability positive",
             pb1 if pb1.returncode else pb2)
    if pb1.stdout != pb2.stdout:
        fail("sizeof-free header output changed vs literal header",
             extra=pb1.stdout.decode())
    CHECK_COUNT += 1

    # Non-baseline targets reject sizeof with a stable diagnostic.
    nonbase_h = TMP / "sizeof_nonbase.h"
    nonbase_h.write_text("typedef int arr[sizeof(long)];\nint f(int x);\n")
    nonbase_out = TMP / "sizeof_nonbase.anlbind"
    pnb = bindgen(nonbase_h, nonbase_out, target="aarch64-unknown-linux-gnu")
    if pnb.returncode != 1:
        fail("bindgen sizeof non-baseline: expected exit 1", pnb)
    err = pnb.stderr.decode("utf-8", "replace")
    if ("E_UNSUPPORTED" not in err or
            "sizeof requires the baseline x86-64 SysV target" not in err):
        fail("bindgen sizeof non-baseline: missing diagnostic", pnb)
    if nonbase_out.exists():
        fail("bindgen sizeof non-baseline: wrote output on rejection")
    NEG_COUNT += 1


def expect_alignof():
    global CHECK_COUNT, NEG_COUNT
    # Direct enum/macro/array/_Static_assert positives.
    simple = TMP / "alignof_simple.h"
    simple.write_text(
        "#define AL_INT _Alignof(int)\n"
        "struct al_box { char c; double d; };\n"
        "enum e { a = _Alignof(int), b = AL_INT, c = _Alignof(long) * 2, "
        "d = _Alignof(int) + 1 };\n"
        "typedef int arr[_Alignof(double)];\n"
        "struct s { arr data; };\n"
        "_Static_assert(_Alignof(int) == 4);\n"
        "_Static_assert(_Alignof(struct al_box) == 8, \"box align\");\n"
        "_Static_assert(_Alignof(struct s) == 4);\n"
        "int take(struct s v);\n")
    ps = bindgen(simple, None, binding_id="example.alsimple")
    if ps.returncode != 0:
        fail("bindgen alignof enum/macro/static_assert positive", ps)
    stext = ps.stdout.decode()
    for needle in ("(value a 4)", "(value b 4)", "(value c 16)",
                   "(value d 5)", "(array c-int 8)",
                   "(layout-check (size 16) (align 8) (offset c 0) "
                   "(offset d 8))",
                   "(layout-check (size 32) (align 4) (offset data 0))"):
        if needle not in stext:
            fail(f"bindgen alignof simple output missing {needle!r}",
                 extra=stext)
    CHECK_COUNT += 1

    # Positive matrix: scalar categories, typedefs, pointers, arrays,
    # complete aggregates/enums, expressions and layout consistency.
    aldir = TMP / "alignof_lib"
    aldir.mkdir()
    header = aldir / "allib.h"
    header.write_text('''#include <stdint.h>
#include <stddef.h>
#include <sys/types.h>

typedef int32_t al_i32;
typedef int64_t al_arr3[3];
typedef struct al_pair al_pair_t;
struct al_pair { char tag; int32_t value; };
struct al_wide { char c; double d; };
union al_union { char c; double d; };
struct al_nested { char c; struct al_wide w; };
struct al_arrfield { char c; int a[3]; };
typedef struct al_wide al_wide_arr[2];
enum al_enum { al_enum_a = 1, al_enum_b = 2 };
enum al_enum16 : unsigned short { al_enum16_a = 1 };
typedef enum al_enum16 al_enum16_t;

#define AL_INT _Alignof(int)
#define AL_STRUCT (_Alignof(struct al_wide) * 2 + _Alignof(char))
#define AL_NESTED (AL_STRUCT + _Alignof(long))

enum al_values {
  av_bool = _Alignof(_Bool),
  av_char = _Alignof(char),
  av_schar = _Alignof(signed char),
  av_uchar = _Alignof(unsigned char),
  av_short = _Alignof(short),
  av_ushort = _Alignof(unsigned short),
  av_int = _Alignof(int),
  av_signed = _Alignof(signed),
  av_signed_int = _Alignof(signed int),
  av_uint = _Alignof(unsigned),
  av_uint_int = _Alignof(unsigned int),
  av_long = _Alignof(long),
  av_long_int = _Alignof(long int),
  av_signed_long = _Alignof(signed long),
  av_signed_long_int = _Alignof(signed long int),
  av_ulong = _Alignof(unsigned long),
  av_ulong_int = _Alignof(unsigned long int),
  av_llong = _Alignof(long long),
  av_llong_int = _Alignof(long long int),
  av_signed_llong = _Alignof(signed long long),
  av_signed_llong_int = _Alignof(signed long long int),
  av_ullong = _Alignof(unsigned long long),
  av_ullong_int = _Alignof(unsigned long long int),
  av_float = _Alignof(float),
  av_double = _Alignof(double),
  av_i32 = _Alignof(int32_t),
  av_u64 = _Alignof(uint64_t),
  av_size = _Alignof(size_t),
  av_ssize = _Alignof(ssize_t),
  av_ptrdiff = _Alignof(ptrdiff_t),
  av_user_td = _Alignof(al_i32),
  av_arr_td = _Alignof(al_arr3),
  av_wide_arr_td = _Alignof(al_wide_arr),
  av_ptr = _Alignof(int *),
  av_const_ptr = _Alignof(const int *),
  av_ptr_const = _Alignof(int * const),
  av_pp = _Alignof(int **),
  av_voidptr = _Alignof(void *),
  av_pair = _Alignof(struct al_pair),
  av_pair_td = _Alignof(al_pair_t),
  av_wide = _Alignof(struct al_wide),
  av_union = _Alignof(union al_union),
  av_nested = _Alignof(struct al_nested),
  av_arrfield = _Alignof(struct al_arrfield),
  av_enum = _Alignof(enum al_enum),
  av_enum16 = _Alignof(enum al_enum16),
  av_enum16_td = _Alignof(al_enum16_t),
  av_arr = _Alignof(int[3]),
  av_md = _Alignof(int[2][3]),
  av_ptr_arr = _Alignof(int *[3]),
  av_wide_arr = _Alignof(struct al_wide[2]),
  av_expr = _Alignof(int) * 2 + 1,
  av_sub = _Alignof(struct al_wide) - _Alignof(char),
  av_tern = _Alignof(char) < _Alignof(double) ? _Alignof(long) : 0,
  av_macro = AL_INT,
  av_macro_expr = AL_STRUCT,
  av_macro_nested = AL_NESTED,
  av_nested_expr = _Alignof(int[_Alignof(long)]),
  av_nested_ptr_arr = _Alignof(int *[_Alignof(int)]),
  av_qual = _Alignof(const volatile int),
  av_const_ptr_qual = _Alignof(int *const volatile)
};

typedef int al_bounds[_Alignof(struct al_wide) * 2 + 1];
typedef int al_qualdim[(_Alignof(int) + _Alignof(char))];
typedef int al_pair_arr[_Alignof(struct al_pair) / _Alignof(char)];
struct al_shapes {
  al_pair_t pair;
  int grid[2][_Alignof(struct al_wide) / _Alignof(int)];
  char tail[_Alignof(double) - _Alignof(int)];
};
struct al_array_shapes {
  al_bounds bounds;
  al_qualdim qualdim;
  al_pair_arr pairs;
};
_Static_assert(_Alignof(struct al_wide) == 8, "wide align");
_Static_assert(_Alignof(int[2][3]) == 4);
_Static_assert(_Alignof(enum al_enum16) == 2);
_Static_assert(AL_INT * 2 == 8, "macro align");

int32_t al_layout_probe(void);
int32_t al_enum_checks(void);
int32_t al_shape_checks(void);
int32_t al_macro_value(void);
int32_t al_bounds_size(void);
''')
    src = aldir / "allib.c"
    src.write_text('''#include "allib.h"
#include <stddef.h>
int32_t al_layout_probe(void) {
  if (_Alignof(_Bool) != 1) return 101;
  if (_Alignof(char) != 1) return 102;
  if (_Alignof(short) != 2) return 103;
  if (_Alignof(int) != 4) return 104;
  if (_Alignof(long) != 8) return 105;
  if (_Alignof(long long) != 8) return 106;
  if (_Alignof(float) != 4) return 107;
  if (_Alignof(double) != 8) return 108;
  if (_Alignof(void *) != 8) return 109;
  if (_Alignof(int **) != 8) return 110;
  if (_Alignof(struct al_pair) != 4) return 111;
  if (_Alignof(struct al_wide) != 8) return 112;
  if (_Alignof(union al_union) != 8) return 113;
  if (_Alignof(enum al_enum) != 4) return 114;
  if (_Alignof(enum al_enum16) != 2) return 115;
  if (_Alignof(int[2][3]) != 4) return 116;
  if (_Alignof(int *[3]) != 8) return 117;
  if (_Alignof(al_arr3) != 8) return 118;
  if (_Alignof(al_wide_arr) != 8) return 119;
  if (_Alignof(struct al_nested) != 8) return 120;
  if (_Alignof(struct al_arrfield) != 4) return 121;
  if (_Alignof(al_bounds) != 4) return 122;
  if (_Alignof(al_enum16_t) != 2) return 123;
  return 0;
}
int32_t al_enum_checks(void) {
  if (av_bool != _Alignof(_Bool)) return 201;
  if (av_char != _Alignof(char)) return 202;
  if (av_schar != _Alignof(signed char)) return 203;
  if (av_uchar != _Alignof(unsigned char)) return 204;
  if (av_short != _Alignof(short)) return 205;
  if (av_ushort != _Alignof(unsigned short)) return 206;
  if (av_int != _Alignof(int)) return 207;
  if (av_signed != _Alignof(signed)) return 208;
  if (av_signed_int != _Alignof(signed int)) return 209;
  if (av_uint != _Alignof(unsigned)) return 210;
  if (av_uint_int != _Alignof(unsigned int)) return 211;
  if (av_long != _Alignof(long)) return 212;
  if (av_long_int != _Alignof(long int)) return 213;
  if (av_signed_long != _Alignof(signed long)) return 214;
  if (av_signed_long_int != _Alignof(signed long int)) return 215;
  if (av_ulong != _Alignof(unsigned long)) return 216;
  if (av_ulong_int != _Alignof(unsigned long int)) return 217;
  if (av_llong != _Alignof(long long)) return 218;
  if (av_llong_int != _Alignof(long long int)) return 219;
  if (av_signed_llong != _Alignof(signed long long)) return 220;
  if (av_signed_llong_int != _Alignof(signed long long int)) return 221;
  if (av_ullong != _Alignof(unsigned long long)) return 222;
  if (av_ullong_int != _Alignof(unsigned long long int)) return 223;
  if (av_float != _Alignof(float)) return 224;
  if (av_double != _Alignof(double)) return 225;
  if (av_i32 != _Alignof(int32_t)) return 226;
  if (av_u64 != _Alignof(uint64_t)) return 227;
  if (av_size != _Alignof(size_t)) return 228;
  if (av_ssize != _Alignof(ssize_t)) return 229;
  if (av_ptrdiff != _Alignof(ptrdiff_t)) return 230;
  if (av_user_td != _Alignof(al_i32)) return 231;
  if (av_arr_td != _Alignof(al_arr3)) return 232;
  if (av_wide_arr_td != _Alignof(al_wide_arr)) return 233;
  if (av_ptr != _Alignof(int *)) return 234;
  if (av_const_ptr != _Alignof(const int *)) return 235;
  if (av_ptr_const != _Alignof(int * const)) return 236;
  if (av_pp != _Alignof(int **)) return 237;
  if (av_voidptr != _Alignof(void *)) return 238;
  if (av_pair != _Alignof(struct al_pair)) return 239;
  if (av_pair_td != _Alignof(al_pair_t)) return 240;
  if (av_wide != _Alignof(struct al_wide)) return 241;
  if (av_union != _Alignof(union al_union)) return 242;
  if (av_nested != _Alignof(struct al_nested)) return 243;
  if (av_arrfield != _Alignof(struct al_arrfield)) return 244;
  if (av_enum != _Alignof(enum al_enum)) return 245;
  if (av_enum16 != _Alignof(enum al_enum16)) return 246;
  if (av_enum16_td != _Alignof(al_enum16_t)) return 247;
  if (av_arr != _Alignof(int[3])) return 248;
  if (av_md != _Alignof(int[2][3])) return 249;
  if (av_ptr_arr != _Alignof(int *[3])) return 250;
  if (av_wide_arr != _Alignof(struct al_wide[2])) return 251;
  if (av_expr != _Alignof(int) * 2 + 1) return 252;
  if (av_sub != _Alignof(struct al_wide) - _Alignof(char)) return 253;
  if (av_tern != (_Alignof(char) < _Alignof(double) ? _Alignof(long) : 0))
    return 254;
  if (av_macro != AL_INT) return 255;
  if (av_macro_expr != AL_STRUCT) return 256;
  if (av_macro_nested != AL_NESTED) return 257;
  if (av_nested_expr != _Alignof(int[_Alignof(long)])) return 258;
  if (av_nested_ptr_arr != _Alignof(int *[_Alignof(int)])) return 259;
  if (av_qual != _Alignof(const volatile int)) return 260;
  if (av_const_ptr_qual != _Alignof(int *const volatile)) return 261;
  return 0;
}
int32_t al_shape_checks(void) {
  if (sizeof(struct al_shapes) != 28) return 301;
  if (offsetof(struct al_shapes, pair) != 0) return 302;
  if (offsetof(struct al_shapes, grid) != 8) return 303;
  if (offsetof(struct al_shapes, tail) != 24) return 304;
  if (sizeof(struct al_array_shapes) != 104) return 305;
  if (offsetof(struct al_array_shapes, bounds) != 0) return 306;
  if (offsetof(struct al_array_shapes, qualdim) != 68) return 307;
  if (offsetof(struct al_array_shapes, pairs) != 88) return 308;
  if (sizeof(al_bounds) != 68) return 309;
  if (sizeof(al_qualdim) != 20) return 310;
  if (sizeof(al_pair_arr) != 16) return 311;
  if (_Alignof(struct al_shapes) != 4) return 312;
  if (_Alignof(struct al_array_shapes) != 4) return 313;
  return 0;
}
int32_t al_macro_value(void) { return (int32_t)AL_NESTED; }
int32_t al_bounds_size(void) { return (int32_t)sizeof(al_bounds); }
''')
    lib = aldir / "liballib.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23", "-I", aldir, src,
              "-o", lib])
    if cc.returncode != 0:
        fail("compile alignof C library", cc)
    obj = aldir / "allib.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23", "-I", aldir,
                  src, "-o", obj])
    if cc_obj.returncode != 0:
        fail("compile alignof static C object", cc_obj)
    static_lib = aldir / "liballib.a"
    ar = run([AR, "rcs", static_lib, obj])
    if ar.returncode != 0:
        fail("archive alignof C library", ar)
    binding = TMP / "allib.anlbind"
    pb = bindgen(header, binding, link_name="allib",
                 runtime_name=str(lib), binding_id="example.allib")
    if pb.returncode != 0:
        fail("bindgen alignof positive", pb)
    text = binding.read_text()
    expected = [
        "(value av_bool 1)", "(value av_char 1)", "(value av_schar 1)",
        "(value av_uchar 1)", "(value av_short 2)",
        "(value av_ushort 2)", "(value av_int 4)", "(value av_signed 4)",
        "(value av_signed_int 4)", "(value av_uint 4)",
        "(value av_uint_int 4)", "(value av_long 8)",
        "(value av_long_int 8)", "(value av_signed_long 8)",
        "(value av_signed_long_int 8)", "(value av_ulong 8)",
        "(value av_ulong_int 8)", "(value av_llong 8)",
        "(value av_llong_int 8)", "(value av_signed_llong 8)",
        "(value av_signed_llong_int 8)", "(value av_ullong 8)",
        "(value av_ullong_int 8)", "(value av_float 4)",
        "(value av_double 8)", "(value av_i32 4)", "(value av_u64 8)",
        "(value av_size 8)", "(value av_ssize 8)",
        "(value av_ptrdiff 8)", "(value av_user_td 4)",
        "(value av_arr_td 8)", "(value av_wide_arr_td 8)",
        "(value av_ptr 8)", "(value av_const_ptr 8)",
        "(value av_ptr_const 8)", "(value av_pp 8)",
        "(value av_voidptr 8)", "(value av_pair 4)",
        "(value av_pair_td 4)", "(value av_wide 8)",
        "(value av_union 8)", "(value av_nested 8)",
        "(value av_arrfield 4)", "(value av_enum 4)",
        "(value av_enum16 2)", "(value av_enum16_td 2)",
        "(value av_arr 4)", "(value av_md 4)",
        "(value av_ptr_arr 8)", "(value av_wide_arr 8)",
        "(value av_expr 9)", "(value av_sub 7)", "(value av_tern 8)",
        "(value av_macro 4)", "(value av_macro_expr 17)",
        "(value av_macro_nested 25)", "(value av_nested_expr 4)",
        "(value av_nested_ptr_arr 8)", "(value av_qual 4)",
        "(value av_const_ptr_qual 8)",
        "(field grid (array (array c-int 2) 2))",
        "(field tail (array c-char 4))",
        "(field bounds (array c-int 17))",
        "(field qualdim (array c-int 5))",
        "(field pairs (array c-int 4))",
        "(layout-check (size 8) (align 4) (offset tag 0) "
        "(offset value 4))",
        "(layout-check (size 16) (align 8) (offset c 0) "
        "(offset d 8))",
        "(layout-check (size 24) (align 8) (offset c 0) "
        "(offset w 8))",
        "(layout-check (size 16) (align 4) (offset c 0) "
        "(offset a 4))",
        "(layout-check (size 28) (align 4) (offset pair 0) "
        "(offset grid 8) (offset tail 24))",
        "(layout-check (size 104) (align 4) (offset bounds 0) "
        "(offset qualdim 68) (offset pairs 88))",
    ]
    for needle in expected:
        if needle not in text:
            fail(f"bindgen alignof output missing {needle!r}", extra=text)
    if ("(layout-check (size 8) (align 8) (offset c 0) "
            "(offset d 0))") not in text:
        fail("bindgen alignof union layout missing", extra=text)
    CHECK_COUNT += 1

    app = TMP / "allib_app.anl"
    app.write_text('''(anl 1 (module allib.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (println (unsafe (call.extern example.allib al_layout_probe)))
    (println (unsafe (call.extern example.allib al_enum_checks)))
    (println (unsafe (call.extern example.allib al_shape_checks)))
    (println (unsafe (call.extern example.allib al_macro_value)))
    (println (unsafe (call.extern example.allib al_bounds_size)))
    (return (const i32 0))))
''')
    expected_out = b"0\n0\n0\n25\n68\n"
    chk = run([ANLANG, "ffi-check", ABI, binding, app])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated alignof binding", chk)
    ir = run([ANLANG, "ffi-run", ABI, binding, app])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected_out + b"0\n":
        fail("ffi-run generated alignof binding mismatch",
             extra=f"stdout={ir.stdout!r}", proc=ir)
    ll = TMP / "allib_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, app, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated alignof binding", em)
    exe = TMP / "allib_app.bin"
    cc2 = run([CLANG, "-O2", ll, "-o", exe, f"-L{aldir}", "-lallib",
               f"-Wl,-rpath,{aldir}", "-lm", "-ldl"])
    if cc2.returncode != 0 or cc2.stderr:
        fail("clang link generated alignof binding IR", cc2)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected_out:
        fail("native generated alignof binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected_out!r}")
    static_exe = TMP / "allib_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, static_lib, "-o", static_exe, "-lm",
                "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated alignof binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected_out:
        fail("native static generated alignof binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected_out!r}")
    CHECK_COUNT += 1

    # Headers without _Alignof stay byte-identical to their literal-evaluated
    # form (the main lexer and emitter are untouched).
    plain_h = TMP / "alignof_free_plain.h"
    plain_h.write_text(
        "#define ALFREE_ARR 4\n"
        "enum alfree_vals { alfree_a = 1 << 2, alfree_b = alfree_a + 1 };\n"
        "typedef int alfree_arr[alfree_b - 1];\n"
        "struct alfree_s { int data[alfree_b]; char tail[alfree_a]; };\n"
        "int take_alfree(struct alfree_s s, alfree_arr a);\n")
    literal_h = TMP / "alignof_free_literal.h"
    literal_h.write_text(
        "enum alfree_vals { alfree_a = 4, alfree_b = 5 };\n"
        "typedef int alfree_arr[4];\n"
        "struct alfree_s { int data[5]; char tail[4]; };\n"
        "int take_alfree(struct alfree_s s, alfree_arr a);\n")
    pb1 = bindgen(plain_h, None, binding_id="example.alfree")
    pb2 = bindgen(literal_h, None, binding_id="example.alfree")
    if pb1.returncode != 0 or pb2.returncode != 0:
        fail("bindgen alignof-free stability positive",
             pb1 if pb1.returncode else pb2)
    if pb1.stdout != pb2.stdout:
        fail("alignof-free header output changed vs literal header",
             extra=pb1.stdout.decode())
    CHECK_COUNT += 1

    # Non-baseline targets reject _Alignof with a stable diagnostic.
    nonbase_h = TMP / "alignof_nonbase.h"
    nonbase_h.write_text("typedef int arr[_Alignof(long)];\nint f(int x);\n")
    nonbase_out = TMP / "alignof_nonbase.anlbind"
    pnb = bindgen(nonbase_h, nonbase_out, target="aarch64-unknown-linux-gnu")
    if pnb.returncode != 1:
        fail("bindgen alignof non-baseline: expected exit 1", pnb)
    err = pnb.stderr.decode("utf-8", "replace")
    if ("E_UNSUPPORTED" not in err or
            "_Alignof requires the baseline x86-64 SysV target" not in err):
        fail("bindgen alignof non-baseline: missing diagnostic", pnb)
    if nonbase_out.exists():
        fail("bindgen alignof non-baseline: wrote output on rejection")
    NEG_COUNT += 1



def expect_alignof_c23():
    global CHECK_COUNT, NEG_COUNT
    # C23 alignof spelling in enum values, array lengths, macro bodies and
    # file-scope / struct member-list assertions, mixed with _Alignof.
    simple = TMP / "alignof_c23_simple.h"
    simple.write_text(
        "#define AL23_INT alignof(int)\n"
        "#define AL23_EXPR (alignof(struct c23_box) * 2 + alignof(char))\n"
        "struct c23_box { char c; double d; };\n"
        "union c23_un { char c; long l; };\n"
        "enum c23_kind { c23_kind_a = 1 };\n"
        "typedef int c23_i32;\n"
        "typedef struct c23_box c23_box_t;\n"
        "enum e {\n"
        "  a = alignof(int),\n"
        "  b = AL23_INT,\n"
        "  c = alignof(long) * 2,\n"
        "  d = alignof(struct c23_box) + _Alignof(char),\n"
        "  e = alignof(int *) + alignof(c23_box_t),\n"
        "  f = alignof(union c23_un) + alignof(enum c23_kind),\n"
        "  g = alignof(int[3]) + alignof(const volatile long),\n"
        "  h = alignof(c23_i32) + alignof(double[2][3]),\n"
        "  i = AL23_EXPR + alignof(int[alignof(long)]),\n"
        "  j = alignof(c23_box_t[2]) + alignof(int *[3])\n"
        "};\n"
        "typedef int arr[alignof(double)];\n"
        "struct s {\n"
        "  arr data;\n"
        "  _Static_assert(alignof(struct c23_box) == 8, \"member box\");\n"
        "  static_assert(alignof(int) == 4);\n"
        "};\n"
        "_Static_assert(alignof(int) == 4);\n"
        "_Static_assert(alignof(struct c23_box) == 8, \"box align\");\n"
        "_Static_assert(alignof(struct s) == 4);\n"
        "static_assert(_Alignof(int[2][3]) == alignof(int[2]), \"mixed\");\n"
        "int take(struct s v);\n")
    ps = bindgen(simple, None, binding_id="example.al23simple")
    if ps.returncode != 0:
        fail("bindgen C23 alignof simple positive", ps)
    stext = ps.stdout.decode()
    for needle in (
            "(value a 4)", "(value b 4)", "(value c 16)",
            "(value d 9)", "(value e 16)", "(value f 12)",
            "(value g 12)", "(value h 12)", "(value i 21)",
            "(value j 16)", "(array c-int 8)",
            "(layout-check (size 16) (align 8) (offset c 0) "
            "(offset d 8))",
            "(layout-check (size 8) (align 8) (offset c 0) "
            "(offset l 0))",
            "(layout-check (size 32) (align 4) (offset data 0))"):
        if needle not in stext:
            fail(f"bindgen C23 alignof simple output missing {needle!r}",
                 extra=stext)
    CHECK_COUNT += 1

    # _Alignof and alignof are exact aliases: identical headers using either
    # spelling emit byte-identical output.
    legacy = TMP / "alignof_c23_legacy.h"
    c23 = TMP / "alignof_c23_alias.h"
    template = (
        "#define AL_PARITY %s(int)\n"
        "struct p_box { char c; double d; };\n"
        "enum p_e { pa = %s(int), pb = AL_PARITY, "
        "pc = %s(double) };\n"
        "typedef int p_arr[%s(struct p_box)];\n"
        "struct p_s { p_arr data; };\n"
        "_Static_assert(%s(struct p_box) == 8);\n"
        "int take_p(struct p_s s);\n")
    legacy.write_text(template % (("_Alignof",) * 5))
    c23.write_text(template % (("alignof",) * 5))
    pb1 = bindgen(legacy, None, binding_id="example.al23alias")
    pb2 = bindgen(c23, None, binding_id="example.al23alias")
    if pb1.returncode != 0 or pb2.returncode != 0:
        fail("bindgen C23 alignof spelling parity positive",
             pb1 if pb1.returncode else pb2)
    if pb1.stdout != pb2.stdout:
        fail("C23 alignof and _Alignof outputs differ",
             extra=pb1.stdout.decode())
    CHECK_COUNT += 1

    # Declarations keep alignof/alignof_foo as ordinary identifiers.
    decl_fn = TMP / "alignof_c23_decl_fn.h"
    decl_fn.write_text(
        "int alignof(void);\n"
        "int alignof_foo(int x);\n"
        "struct alignof_holder { int alignof; };\n")
    pd = bindgen(decl_fn, None, binding_id="example.al23decl")
    if pd.returncode != 0:
        fail("bindgen C23 alignof declaration identifiers positive", pd)
    dtext = pd.stdout.decode()
    for needle in ('(fn alignof\n      (symbol "alignof")',
                   '(fn alignof_foo\n      (symbol "alignof_foo")',
                   "(field alignof c-int)"):
        if needle not in dtext:
            fail(f"bindgen C23 alignof declaration output missing "
                 f"{needle!r}", extra=dtext)
    CHECK_COUNT += 1

    decl_var = TMP / "alignof_c23_decl_var.h"
    decl_var.write_text(
        "extern int alignof;\n"
        "int alignof_foo(void);\n")
    pv = bindgen(decl_var, None, binding_id="example.al23declvar")
    if pv.returncode != 0:
        fail("bindgen C23 alignof global identifier positive", pv)
    vtext = pv.stdout.decode()
    for needle in ('(global alignof\n      (symbol "alignof")\n'
                   "      (type c-int)\n      (mutable true))",
                   '(fn alignof_foo\n      (symbol "alignof_foo")'):
        if needle not in vtext:
            fail(f"bindgen C23 alignof global output missing {needle!r}",
                 extra=vtext)
    CHECK_COUNT += 1

    # Headers without alignof stay byte-identical to their literal-evaluated
    # form (the main lexer and emitter are untouched).
    plain_h = TMP / "alignof_c23_free_plain.h"
    plain_h.write_text(
        "#define F23_ARR 4\n"
        "enum f23_vals { f23_a = 1 << 2, f23_b = f23_a + 1 };\n"
        "typedef int f23_arr[f23_b - 1];\n"
        "struct f23_s { int data[f23_b]; char tail[f23_a]; };\n"
        "int take_f23(struct f23_s s, f23_arr a);\n")
    literal_h = TMP / "alignof_c23_free_literal.h"
    literal_h.write_text(
        "enum f23_vals { f23_a = 4, f23_b = 5 };\n"
        "typedef int f23_arr[4];\n"
        "struct f23_s { int data[5]; char tail[4]; };\n"
        "int take_f23(struct f23_s s, f23_arr a);\n")
    pb1 = bindgen(plain_h, None, binding_id="example.f23")
    pb2 = bindgen(literal_h, None, binding_id="example.f23")
    if pb1.returncode != 0 or pb2.returncode != 0:
        fail("bindgen C23 alignof-free stability positive",
             pb1 if pb1.returncode else pb2)
    if pb1.stdout != pb2.stdout:
        fail("C23 alignof-free header output changed vs literal header",
             extra=pb1.stdout.decode())
    CHECK_COUNT += 1

    # Real clang C23 library using alignof in enum values, array bounds and
    # file-scope/member static assertions with dynamic/static parity.
    aldir = TMP / "alignof_c23_lib"
    aldir.mkdir()
    header = aldir / "alignof_c23lib.h"
    header.write_text("""#include <stdint.h>
#include <stddef.h>

typedef int32_t al23_i32;
struct al23_wide { char c; double d; };
enum al23_kind { al23_kind_a = 1 };

#define AL23_INT alignof(int)
#define AL23_STRUCT (alignof(struct al23_wide) * 2 + alignof(char))
#define AL23_NESTED (AL23_STRUCT + alignof(long))

enum al23_vals {
  av_int = alignof(int),
  av_wide = alignof(struct al23_wide),
  av_ptr = alignof(void *),
  av_arr = alignof(int[2][3]),
  av_qual = alignof(const volatile long),
  av_enum = alignof(enum al23_kind),
  av_td = alignof(al23_i32),
  av_mixed = _Alignof(short) + alignof(long),
  av_expr = alignof(struct al23_wide) * 2 + alignof(char),
  av_macro = AL23_INT,
  av_macro_nested = AL23_NESTED
};

typedef int al23_bounds[alignof(struct al23_wide) * 3];
struct al23_shapes {
  int grid[2][alignof(double)];
  char tail[alignof(long) - alignof(int)];
  _Static_assert(alignof(struct al23_wide) == 8, "member wide");
  _Static_assert(alignof(int) == _Alignof(int));
};
struct al23_bounds_box { al23_bounds bounds; };
_Static_assert(alignof(al23_bounds) == 4, "bounds align");
static_assert(alignof(int[2][3]) == 4, "array align");
_Static_assert(AL23_NESTED == 25);

int32_t al23_layout_probe(void);
int32_t al23_enum_checks(void);
int32_t al23_shape_checks(void);
int32_t al23_macro_value(void);
int32_t al23_bounds_size(void);
""")
    src = aldir / "alignof_c23lib.c"
    src.write_text("""#include "alignof_c23lib.h"
#include <stddef.h>
int32_t al23_layout_probe(void) {
  if (alignof(int) != 4) return 101;
  if (alignof(struct al23_wide) != 8) return 102;
  if (alignof(void *) != 8) return 103;
  if (alignof(int[2][3]) != 4) return 104;
  if (alignof(const volatile long) != 8) return 105;
  if (alignof(enum al23_kind) != 4) return 106;
  if (alignof(al23_i32) != 4) return 107;
  if (alignof(al23_bounds) != 4) return 108;
  return 0;
}
int32_t al23_enum_checks(void) {
  if (av_int != alignof(int)) return 201;
  if (av_wide != alignof(struct al23_wide)) return 202;
  if (av_ptr != alignof(void *)) return 203;
  if (av_arr != alignof(int[2][3])) return 204;
  if (av_qual != alignof(const volatile long)) return 205;
  if (av_enum != alignof(enum al23_kind)) return 206;
  if (av_td != alignof(al23_i32)) return 207;
  if (av_mixed != (_Alignof(short) + alignof(long))) return 208;
  if (av_expr != (alignof(struct al23_wide) * 2 + alignof(char)))
    return 209;
  if (av_macro != AL23_INT) return 210;
  if (av_macro_nested != AL23_NESTED) return 211;
  return 0;
}
int32_t al23_shape_checks(void) {
  if (sizeof(struct al23_shapes) != 68) return 301;
  if (offsetof(struct al23_shapes, grid) != 0) return 302;
  if (offsetof(struct al23_shapes, tail) != 64) return 303;
  if (sizeof(struct al23_bounds_box) != 96) return 304;
  if (sizeof(al23_bounds) != 96) return 305;
  if (alignof(struct al23_shapes) != 4) return 306;
  return 0;
}
int32_t al23_macro_value(void) { return (int32_t)AL23_NESTED; }
int32_t al23_bounds_size(void) { return (int32_t)sizeof(al23_bounds); }
""")
    lib = aldir / "libalignof_c23lib.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23", "-I", aldir, src,
              "-o", lib])
    if cc.returncode != 0:
        fail("compile C23 alignof C library", cc)
    obj = aldir / "alignof_c23lib.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23", "-I", aldir,
                  src, "-o", obj])
    if cc_obj.returncode != 0:
        fail("compile C23 alignof static C object", cc_obj)
    static_lib = aldir / "libalignof_c23lib.a"
    ar = run([AR, "rcs", static_lib, obj])
    if ar.returncode != 0:
        fail("archive C23 alignof C library", ar)
    binding = TMP / "alignof_c23lib.anlbind"
    pb = bindgen(header, binding, link_name="alignof_c23lib",
                 runtime_name=str(lib), binding_id="example.al23lib")
    if pb.returncode != 0:
        fail("bindgen C23 alignof library positive", pb)
    text = binding.read_text()
    expected = [
        "(value av_int 4)", "(value av_wide 8)", "(value av_ptr 8)",
        "(value av_arr 4)", "(value av_qual 8)", "(value av_enum 4)",
        "(value av_td 4)", "(value av_mixed 10)", "(value av_expr 17)",
        "(value av_macro 4)", "(value av_macro_nested 25)",
        "(field grid (array (array c-int 8) 2))",
        "(field tail (array c-char 4))",
        "(field bounds (array c-int 24))",
        "(layout-check (size 16) (align 8) (offset c 0) "
        "(offset d 8))",
        "(layout-check (size 68) (align 4) (offset grid 0) "
        "(offset tail 64))",
        "(layout-check (size 96) (align 4) (offset bounds 0))",
    ]
    for needle in expected:
        if needle not in text:
            fail(f"bindgen C23 alignof library output missing {needle!r}",
                 extra=text)
    CHECK_COUNT += 1

    app = TMP / "alignof_c23_app.anl"
    app.write_text("""(anl 1 (module al23lib.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (println (unsafe (call.extern example.al23lib al23_layout_probe)))
    (println (unsafe (call.extern example.al23lib al23_enum_checks)))
    (println (unsafe (call.extern example.al23lib al23_shape_checks)))
    (println (unsafe (call.extern example.al23lib al23_macro_value)))
    (println (unsafe (call.extern example.al23lib al23_bounds_size)))
    (return (const i32 0))))
""")
    expected_out = b"0\n0\n0\n25\n96\n"
    chk = run([ANLANG, "ffi-check", ABI, binding, app])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated C23 alignof binding", chk)
    ir = run([ANLANG, "ffi-run", ABI, binding, app])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected_out + b"0\n":
        fail("ffi-run generated C23 alignof binding mismatch",
             extra=f"stdout={ir.stdout!r}", proc=ir)
    ll = TMP / "alignof_c23_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, app, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated C23 alignof binding", em)
    exe = TMP / "alignof_c23_app.bin"
    cc2 = run([CLANG, "-O2", ll, "-o", exe, f"-L{aldir}",
               "-lalignof_c23lib", f"-Wl,-rpath,{aldir}", "-lm", "-ldl"])
    if cc2.returncode != 0 or cc2.stderr:
        fail("clang link generated C23 alignof binding IR", cc2)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected_out:
        fail("native generated C23 alignof binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected_out!r}")
    static_exe = TMP / "alignof_c23_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, static_lib, "-o", static_exe, "-lm",
                "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated C23 alignof binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected_out:
        fail("native static generated C23 alignof binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected_out!r}")
    CHECK_COUNT += 1

    # Non-baseline targets reject alignof with the spelling-specific message.
    nonbase_h = TMP / "alignof_c23_nonbase.h"
    nonbase_h.write_text("typedef int arr[alignof(long)];\nint f(int x);\n")
    nonbase_out = TMP / "alignof_c23_nonbase.anlbind"
    pnb = bindgen(nonbase_h, nonbase_out, target="aarch64-unknown-linux-gnu")
    if pnb.returncode != 1:
        fail("bindgen C23 alignof non-baseline: expected exit 1", pnb)
    err = pnb.stderr.decode("utf-8", "replace")
    if ("E_UNSUPPORTED" not in err or
            "alignof requires the baseline x86-64 SysV target" not in err):
        fail("bindgen C23 alignof non-baseline: missing diagnostic", pnb)
    if nonbase_out.exists():
        fail("bindgen C23 alignof non-baseline: wrote output on rejection")
    NEG_COUNT += 1


def expect_casts():
    global CHECK_COUNT, NEG_COUNT
    # Direct positive matrix: integer casts in enum values, macro bodies and
    # fixed array lengths, covering widths/signedness, typedefs, enum types,
    # qualifiers, nesting, precedence, binaries, ternaries and parenthesized
    # expressions that must stay expressions.
    simple = TMP / "cast_simple.h"
    simple.write_text('''#include <stdint.h>
#include <stddef.h>
#define CAST_M (int)12
#define CAST_NESTED ((signed char)200)
#define CAST_ARR_M (int)5
typedef int cast_t;
typedef unsigned int cast_ut;
typedef _Bool cast_b;
typedef unsigned short cast_u16;
enum cast_u8_enum : unsigned char { cast_u8_a = 1 };
typedef enum cast_u8_enum cast_u8_enum_t;
enum cast_s8_enum : signed char { cast_s8_a = 1 };
typedef enum cast_s8_enum cast_s8_enum_t;
enum cast_parens { cast_paren_a = 1, cast_paren_b = (cast_paren_a) };
enum cast_values {
  cv_int = (int)3,
  cv_schar = (signed char)200,
  cv_uchar = (unsigned char)300,
  cv_char = (char)200,
  cv_short = (short)65535,
  cv_short_int = (short int)65535,
  cv_signed_short = (signed short)65535,
  cv_signed_short_int = (signed short int)65535,
  cv_ushort = (unsigned short)-1,
  cv_ushort_int = (unsigned short int)-1,
  cv_uint_neg = (int)-1,
  cv_signed = (signed)-1,
  cv_signed_int = (signed int)-1,
  cv_long = (long)-1,
  cv_long_int = (long int)-1,
  cv_signed_long = (signed long)-1,
  cv_signed_long_int = (signed long int)-1,
  cv_llong = (long long)-1,
  cv_llong_int = (long long int)-1,
  cv_signed_llong = (signed long long)-1,
  cv_signed_llong_int = (signed long long int)-1,
  cv_bool = (bool)7,
  cv_bool_zero = (_Bool)0,
  cv_bool_nonzero = (_Bool)256,
  cv_td = (cast_t)5,
  cv_tdb = (cast_b)9,
  cv_tdu16 = (cast_u16)70000,
  cv_const_vol = (const volatile int)7,
  cv_const_after = (int const)8,
  cv_nested_signed = (int)(signed char)200,
  cv_nested_unsigned = (unsigned char)(int)300,
  cv_prec = (int)3 + 1,
  cv_prec_mul = (int)3 * 2,
  cv_bin = (int)3 + (unsigned char)300,
  cv_tern_t = 1 ? (unsigned char)300 : 0,
  cv_tern_f = 0 ? 0 : (signed char)200,
  cv_shift = (unsigned char)1 << 3,
  cv_div = (signed char)200 / 2,
  cv_sizeof = (int)sizeof(int),
  cv_macro = CAST_M,
  cv_macro_nested = CAST_NESTED,
  cv_macro_paren = (CAST_M),
  cv_enum_signed = (enum cast_s8_enum)200,
  cv_enum_unsigned = (enum cast_u8_enum)300,
  cv_enum_td = (cast_u8_enum_t)300,
  cv_zero = (unsigned char)0,
  cv_bool_neg = (_Bool)-7,
  cv_big_trunc = (int)0x1ffffffff,
  cv_uint32_cmp = (uint32_t)-1 == 4294967295u,
  cv_size_cmp = (size_t)-1 == 18446744073709551615u,
  cv_uchar_cmp = (unsigned char)-1 == 255,
  cv_uns_cmp = (unsigned)-1 > 0,
  cv_schar_cmp = (signed char)200 == -56,
  cv_llong_cmp = (long long)-1 < 0,
  cv_paren = (3),
  cv_enum_paren = (cast_paren_a)
};
enum cast_u32 : unsigned int {
  cast_u32_max = (unsigned)-1,
  cast_u32_uint = (unsigned int)-1,
  cast_u32_alias = (uint32_t)-1,
  cast_u32_td = (cast_ut)-1
};
enum cast_u64 : unsigned long {
  cast_u64_uint64 = (uint64_t)-1,
  cast_u64_size = (size_t)-1,
  cast_u64_ulong = (unsigned long)-1,
  cast_u64_ulong_int = (unsigned long int)-1,
  cast_u64_ullong = (unsigned long long)-1,
  cast_u64_ullong_int = (unsigned long long int)-1,
  cast_u64_llong_is_ull = (unsigned long long)-1
};
typedef int cast_arr[(int)4];
typedef int cast_macro_arr[CAST_ARR_M];
struct cast_shapes {
  cast_arr a;
  int b[(unsigned char)300];
  char c[(short)65535 + 4];
};
struct cast_macro_shape { cast_macro_arr values; };
int cast_take(struct cast_shapes s);
''')
    ps = bindgen(simple, None, binding_id="example.castsimple")
    if ps.returncode != 0:
        fail("bindgen cast positive", ps)
    stext = ps.stdout.decode()
    expected = [
        "(value cast_paren_a 1)", "(value cast_paren_b 1)",
        "(value cv_int 3)", "(value cv_schar -56)",
        "(value cv_uchar 44)", "(value cv_char -56)",
        "(value cv_short -1)", "(value cv_short_int -1)",
        "(value cv_signed_short -1)", "(value cv_signed_short_int -1)",
        "(value cv_ushort 65535)", "(value cv_ushort_int 65535)",
        "(value cv_uint_neg -1)", "(value cv_signed -1)",
        "(value cv_signed_int -1)", "(value cv_long -1)",
        "(value cv_long_int -1)", "(value cv_signed_long -1)",
        "(value cv_signed_long_int -1)", "(value cv_llong -1)",
        "(value cv_llong_int -1)", "(value cv_signed_llong -1)",
        "(value cv_signed_llong_int -1)", "(value cv_bool 1)",
        "(value cv_bool_zero 0)", "(value cv_bool_nonzero 1)",
        "(value cv_td 5)", "(value cv_tdb 1)",
        "(value cv_tdu16 4464)", "(value cv_const_vol 7)",
        "(value cv_const_after 8)", "(value cv_nested_signed -56)",
        "(value cv_nested_unsigned 44)", "(value cv_prec 4)",
        "(value cv_prec_mul 6)", "(value cv_bin 47)",
        "(value cv_tern_t 44)", "(value cv_tern_f -56)",
        "(value cv_shift 8)", "(value cv_div -28)",
        "(value cv_sizeof 4)", "(value cv_macro 12)",
        "(value cv_macro_nested -56)", "(value cv_macro_paren 12)",
        "(value cv_enum_signed -56)", "(value cv_enum_unsigned 44)",
        "(value cv_enum_td 44)", "(value cv_zero 0)",
        "(value cv_bool_neg 1)", "(value cv_big_trunc -1)",
        "(value cv_uint32_cmp 1)", "(value cv_size_cmp 1)",
        "(value cv_uchar_cmp 1)", "(value cv_uns_cmp 1)",
        "(value cv_schar_cmp 1)", "(value cv_llong_cmp 1)",
        "(value cv_paren 3)", "(value cv_enum_paren 1)",
        "(value cast_u32_max 4294967295)",
        "(value cast_u32_uint 4294967295)",
        "(value cast_u32_alias 4294967295)",
        "(value cast_u32_td 4294967295)",
        "(value cast_u64_uint64 18446744073709551615)",
        "(value cast_u64_size 18446744073709551615)",
        "(value cast_u64_ulong 18446744073709551615)",
        "(value cast_u64_ulong_int 18446744073709551615)",
        "(value cast_u64_ullong 18446744073709551615)",
        "(value cast_u64_ullong_int 18446744073709551615)",
        "(value cast_u64_llong_is_ull 18446744073709551615)",
        "(field a (array c-int 4))",
        "(field b (array c-int 44))",
        "(field c (array c-char 3))",
        "(field values (array c-int 5))",
        "(layout-check (size 196) (align 4) (offset a 0) "
        "(offset b 16) (offset c 192))",
        "(layout-check (size 20) (align 4) (offset values 0))",
    ]
    for needle in expected:
        if needle not in stext:
            fail(f"bindgen cast output missing {needle!r}", extra=stext)
    CHECK_COUNT += 1

    # Real clang-compiled C library using casts in enum values, macro bodies
    # and fixed array lengths, with dynamic/static two-backend parity and
    # runtime checks matching the emitted constants/layout.
    castdir = TMP / "cast_lib"
    castdir.mkdir()
    header = castdir / "castlib.h"
    header.write_text('''#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>

typedef int cast_i32;
typedef unsigned short cast_u16;
typedef unsigned char cast_u8;
typedef signed char cast_s8;
typedef _Bool cast_bool;

#define CAST_N (int)16
#define CAST_SIGNED ((signed char)200)
#define CAST_ARRAY_LEN ((unsigned char)300)

enum cast_mode : unsigned char {
  cast_mode_a = (cast_u8)300,
  cast_mode_b = (int)(100 + 50),
  cast_mode_c = (unsigned char)(cast_mode_a + 10),
  cast_mode_d = (signed char)200 + 60
};
typedef enum cast_mode cast_mode_t;

enum cast_wide : unsigned long {
  cast_wide_max = (size_t)-1,
  cast_wide_mask = (uint32_t)-1
};

typedef int cast_arr[CAST_N];
typedef int cast_array_expr[CAST_ARRAY_LEN];

struct cast_layout {
  cast_arr values;
  cast_array_expr data;
  char tail[(short)65535 + 3];
};

int32_t cast_checks(void);
int32_t cast_compute(void);
int32_t cast_macro_sum(void);
int32_t cast_enum_value(void);
int32_t cast_layout_size(void);
''')
    src = castdir / "castlib.c"
    src.write_text('''#include "castlib.h"
#include <stddef.h>
int32_t cast_checks(void) {
  if (cast_mode_a != 44) return 101;
  if (cast_mode_b != 150) return 102;
  if (cast_mode_c != 54) return 103;
  if (cast_mode_d != 4) return 104;
  if (cast_wide_mask != 4294967295u) return 105;
  if ((size_t)-1 != cast_wide_max) return 106;
  if (sizeof(cast_arr) != 64) return 107;
  if (sizeof(cast_array_expr) != 176) return 108;
  if (sizeof(struct cast_layout) != 244) return 109;
  if (offsetof(struct cast_layout, values) != 0) return 110;
  if (offsetof(struct cast_layout, data) != 64) return 111;
  if (offsetof(struct cast_layout, tail) != 240) return 112;
  if ((signed char)200 != -56) return 113;
  if ((unsigned char)300 != 44) return 114;
  if ((_Bool)7 != 1) return 115;
  if ((int)0x1ffffffff != -1) return 116;
  if ((uint32_t)-1 != 4294967295u) return 117;
  if ((cast_mode_t)300 != 44) return 118;
  if ((cast_u16)70000 != 4464) return 119;
  if (CAST_SIGNED != -56) return 120;
  if (CAST_N != 16) return 121;
  return 0;
}
int32_t cast_compute(void) {
  return (int32_t)((unsigned char)300 + (signed char)200);
}
int32_t cast_macro_sum(void) {
  return (int32_t)(CAST_N + CAST_SIGNED);
}
int32_t cast_enum_value(void) { return (int32_t)cast_mode_c; }
int32_t cast_layout_size(void) { return (int32_t)sizeof(struct cast_layout); }
''')
    lib = castdir / "libcastlib.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23", "-I", castdir, src,
              "-o", lib])
    if cc.returncode != 0:
        fail("compile cast C library", cc)
    obj = castdir / "castlib.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23", "-I", castdir,
                  src, "-o", obj])
    if cc_obj.returncode != 0:
        fail("compile cast static C object", cc_obj)
    static_lib = castdir / "libcastlib.a"
    ar = run([AR, "rcs", static_lib, obj])
    if ar.returncode != 0:
        fail("archive cast C library", ar)
    binding = TMP / "castlib.anlbind"
    pb = bindgen(header, binding, link_name="castlib", runtime_name=str(lib),
                 binding_id="example.castlib")
    if pb.returncode != 0:
        fail("bindgen cast positive", pb)
    text = binding.read_text()
    expected_binding = [
        "(value cast_mode_a 44)", "(value cast_mode_b 150)",
        "(value cast_mode_c 54)", "(value cast_mode_d 4)",
        "(value cast_wide_max 18446744073709551615)",
        "(value cast_wide_mask 4294967295)",
        "(field values (array c-int 16))",
        "(field data (array c-int 44))",
        "(field tail (array c-char 2))",
        "(layout-check (size 244) (align 4) (offset values 0) "
        "(offset data 64) (offset tail 240))",
    ]
    for needle in expected_binding:
        if needle not in text:
            fail(f"bindgen cast library output missing {needle!r}", extra=text)
    CHECK_COUNT += 1

    app = TMP / "castlib_app.anl"
    app.write_text('''(anl 1 (module castlib.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (println (unsafe (call.extern example.castlib cast_checks)))
    (println (unsafe (call.extern example.castlib cast_compute)))
    (println (unsafe (call.extern example.castlib cast_macro_sum)))
    (println (unsafe (call.extern example.castlib cast_enum_value)))
    (println (unsafe (call.extern example.castlib cast_layout_size)))
    (return (const i32 0))))
''')
    expected_out = b"0\n-12\n-40\n54\n244\n"
    chk = run([ANLANG, "ffi-check", ABI, binding, app])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated cast binding", chk)
    ir = run([ANLANG, "ffi-run", ABI, binding, app])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected_out + b"0\n":
        fail("ffi-run generated cast binding mismatch",
             extra=f"stdout={ir.stdout!r}", proc=ir)
    ll = TMP / "castlib_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, app, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated cast binding", em)
    exe = TMP / "castlib_app.bin"
    cc2 = run([CLANG, "-O2", ll, "-o", exe, f"-L{castdir}", "-lcastlib",
               f"-Wl,-rpath,{castdir}", "-lm", "-ldl"])
    if cc2.returncode != 0 or cc2.stderr:
        fail("clang link generated cast binding IR", cc2)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected_out:
        fail("native generated cast binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected_out!r}")
    static_exe = TMP / "castlib_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, static_lib, "-o", static_exe, "-lm",
                "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated cast binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected_out:
        fail("native static generated cast binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected_out!r}")
    CHECK_COUNT += 1

    # Headers without casts stay byte-identical to their literal-evaluated
    # form (the main lexer and emitter are untouched).
    cast_h = TMP / "cast_free_plain.h"
    cast_h.write_text(
        "#define STABLE_N (int)4\n"
        "enum cast_stable { cast_sa = (int)4, "
        "cast_sb = (unsigned char)300, cast_sc = (signed char)200 };\n"
        "typedef int cast_stable_arr[STABLE_N];\n"
        "struct cast_stable_s { int data[(short)65535 + 5]; "
        "cast_stable_arr vals; };\n"
        "int take_cast_stable(struct cast_stable_s s);\n")
    literal_h = TMP / "cast_free_literal.h"
    literal_h.write_text(
        "enum cast_stable { cast_sa = 4, cast_sb = 44, cast_sc = -56 };\n"
        "typedef int cast_stable_arr[4];\n"
        "struct cast_stable_s { int data[4]; cast_stable_arr vals; };\n"
        "int take_cast_stable(struct cast_stable_s s);\n")
    pb1 = bindgen(cast_h, None, binding_id="example.caststable")
    pb2 = bindgen(literal_h, None, binding_id="example.caststable")
    if pb1.returncode != 0 or pb2.returncode != 0:
        fail("bindgen cast stability positive",
             pb1 if pb1.returncode else pb2)
    if pb1.stdout != pb2.stdout:
        fail("cast header output changed vs literal header",
             extra=pb1.stdout.decode())
    CHECK_COUNT += 1

    # Non-baseline targets reject casts with a stable diagnostic.
    nonbase_h = TMP / "cast_nonbase.h"
    nonbase_h.write_text("typedef int arr[(int)4];\nint f(int x);\n")
    nonbase_out = TMP / "cast_nonbase.anlbind"
    pnb = bindgen(nonbase_h, nonbase_out, target="aarch64-unknown-linux-gnu")
    if pnb.returncode != 1:
        fail("bindgen cast non-baseline: expected exit 1", pnb)
    err = pnb.stderr.decode("utf-8", "replace")
    if ("E_UNSUPPORTED" not in err or
            "casts require the baseline x86-64 SysV target" not in err):
        fail("bindgen cast non-baseline: missing diagnostic", pnb)
    if nonbase_out.exists():
        fail("bindgen cast non-baseline: wrote output on rejection")
    NEG_COUNT += 1



def expect_static_asserts():
    global CHECK_COUNT, NEG_COUNT
    # File-scope _Static_assert / C23 static_assert: positive matrix with
    # constant-expression contexts, layout sizeof, macros, casts, enum
    # constants, multiple assertions, conditional gating and C23 spelling.
    sa_header = TMP / "static_assert_simple.h"
    sa_header.write_text(
        "#include <stdint.h>\n"
        "#define SA_N 4\n"
        "#define SA_M (SA_N * 2)\n"
        "typedef int32_t sa_i32;\n"
        "struct sa_pair { char tag; int32_t value; };\n"
        "enum sa_vals { sa_a = 1, sa_b = sa_a + 2 };\n"
        "_Static_assert(1);\n"
        "_Static_assert(2 + 2 == 4, \"arithmetic\");\n"
        "_Static_assert(sizeof(int) == 4, \"int width\");\n"
        "_Static_assert(sizeof(struct sa_pair) == 8, \"pair layout\");\n"
        "_Static_assert(SA_M == 8, \"macro condition\");\n"
        "_Static_assert((signed char)200 == -56, \"cast condition\");\n"
        "_Static_assert(sa_b == 3, \"enum condition\");\n"
        "_Static_assert(1, \"adjacent \" \"string \" \"literals\");\n"
        "_Static_assert(1, \"escapes \\n\\t\\\"\\\\\");\n"
        "_Static_assert(sizeof(sa_i32) == 4, \"typedef sizeof\");\n"
        "_Static_assert(sizeof(struct sa_pair[2]) == 16, \"array sizeof\");\n"
        "_Static_assert((unsigned char)300 == 44);\n"
        "_Static_assert(0 == 0 && (unsigned)-1 > 0);\n"
        "static_assert(SA_N == 4, \"c23 spelling\");\n"
        "#ifdef SA_N\n"
        "_Static_assert(SA_N == 4, \"active ifdef\");\n"
        "#elif 0\n"
        "_Static_assert(0, \"inactive elif\");\n"
        "#endif\n"
        "#if 1\n"
        "_Static_assert(sizeof(long) == 8, \"active if 1\");\n"
        "#endif\n"
        "#if 0\n"
        "_Static_assert(0, \"inactive if 0\");\n"
        "_Static_assert(sa_missing_name, \"unknown in inactive\");\n"
        "#include \"sa_missing_in_inactive.h\"\n"
        "#endif\n"
        "_Static_assert(\n"
        "    1\n"
        ");\n"
        "int32_t sa_probe(const struct sa_pair *p, enum sa_vals v);\n")
    psa = bindgen(sa_header, None, binding_id="example.sa")
    if psa.returncode != 0:
        fail("bindgen static_assert positive", psa)
    sa_text = psa.stdout.decode()
    for needle in (
            "(layout-check (size 8) (align 4) (offset tag 0) "
            "(offset value 4))",
            "(value sa_a 1)", "(value sa_b 3)", "(fn sa_probe\n"):
        if needle not in sa_text:
            fail(f"bindgen static_assert output missing {needle!r}",
                 extra=sa_text)
    if "_Static_assert" in sa_text or "static_assert" in sa_text:
        fail("static assertion leaked into .anlbind output", extra=sa_text)
    CHECK_COUNT += 1

    # Assertions emit nothing: a header with assertions produces bytes identical
    # to the same declarations without assertions.
    plain_h = TMP / "static_assert_plain.h"
    plain_h.write_text(
        "#include <stdint.h>\n"
        "#define BASE_K 2\n"
        "struct base_s { int a; char b; };\n"
        "enum base_e { base_a = 1, base_b = base_a + 2 };\n"
        "int base_fn(struct base_s s, enum base_e e);\n")
    checked_h = TMP / "static_assert_checked.h"
    checked_h.write_text(
        "#include <stdint.h>\n"
        "#define BASE_K 2\n"
        "_Static_assert(BASE_K == 2, \"before declarations\");\n"
        "_Static_assert(sizeof(int) == 4);\n"
        "struct base_s { int a; char b; };\n"
        "_Static_assert(sizeof(struct base_s) == 8, \"layout\");\n"
        "enum base_e { base_a = 1, base_b = base_a + 2 };\n"
        "_Static_assert(base_b == 3, \"enum\");\n"
        "int base_fn(struct base_s s, enum base_e e);\n"
        "_Static_assert(BASE_K + 2 == 4);\n")
    pb = bindgen(plain_h, None, link_name=None, binding_id="example.base")
    pc = bindgen(checked_h, None, link_name=None, binding_id="example.base")
    if pb.returncode != 0 or pc.returncode != 0:
        fail("bindgen static_assert byte stability positive",
             pb if pb.returncode else pc)
    if pb.stdout != pc.stdout:
        fail("bindgen static_assert changed .anlbind output",
             extra=pb.stdout.decode() + "\n---\n" + pc.stdout.decode())
    CHECK_COUNT += 1

    # Struct/union member-list _Static_assert / C23 static_assert: evaluated
    # at the declaration position with the same bounded constant-expression
    # evaluator, emit no field and leave layout output unchanged, including
    # inside anonymous aggregate members and inactive conditional branches.
    mem_header = TMP / "static_assert_member.h"
    mem_header.write_text(
        "#include <stdint.h>\n"
        "#define MEM_K 4\n"
        "struct mem_pre { char c; };\n"
        "enum mem_e { mem_a = 2 };\n"
        "struct mem_s {\n"
        "  int32_t a;\n"
        "  _Static_assert(1, \"ok\");\n"
        "  _Static_assert(sizeof(int) == 4, \"int\");\n"
        "  _Static_assert(_Alignof(struct mem_pre) == 1, \"align pre\");\n"
        "  _Static_assert(MEM_K == 4 && (unsigned char)300 == 44, \"macro cast\");\n"
        "  _Static_assert(mem_a == 2, \"enum\");\n"
        "  static_assert(1, \"c23 member\");\n"
        "  int32_t b;\n"
        "  _Static_assert(sizeof(struct mem_pre) == 1, \"pre struct\");\n"
        "#if 0\n"
        "  _Static_assert(0, \"inactive member\");\n"
        "#endif\n"
        "};\n"
        "union mem_u {\n"
        "  _Static_assert(1);\n"
        "  int32_t i;\n"
        "  _Static_assert(sizeof(int32_t) == 4);\n"
        "  char c;\n"
        "  static_assert(1);\n"
        "};\n"
        "struct mem_anon {\n"
        "  int32_t head;\n"
        "  struct {\n"
        "    _Static_assert(1, \"anon struct\");\n"
        "    int16_t lo;\n"
        "    _Static_assert(sizeof(int16_t) == 2);\n"
        "    int16_t hi;\n"
        "  };\n"
        "  union {\n"
        "    _Static_assert(1, \"anon union\");\n"
        "    int32_t whole;\n"
        "    struct {\n"
        "      _Static_assert(1, \"nested anon\");\n"
        "      int16_t l;\n"
        "      int16_t r;\n"
        "    };\n"
        "  };\n"
        "  int32_t tail;\n"
        "};\n"
        "int32_t mem_probe(struct mem_s *s, union mem_u u, struct mem_anon an);\n")
    pm = bindgen(mem_header, None, link_name=None, binding_id="example.mem")
    if pm.returncode != 0:
        fail("bindgen static_assert member positive", pm)
    mem_text = pm.stdout.decode()
    for needle in (
            "(type struct mem_s\n      (field a c-int32)\n"
            "      (field b c-int32)\n"
            "      (layout-check (size 8) (align 4) (offset a 0) "
            "(offset b 4)))",
            "(type union mem_u\n      (field i c-int32)\n"
            "      (field c c-char)\n"
            "      (layout-check (size 4) (align 4) (offset i 0) "
            "(offset c 0)))",
            "(offset head 0) (offset lo 4) (offset hi 6) "
            "(offset whole 8) (offset l 8) (offset r 10) "
            "(offset tail 12)", "(size 16) (align 4)",
            "(fn mem_probe\n"):
        if needle not in mem_text:
            fail(f"bindgen static_assert member output missing {needle!r}",
                 extra=mem_text)
    if "_Static_assert" in mem_text or "static_assert" in mem_text:
        fail("member static assertion leaked into .anlbind output",
             extra=mem_text)
    CHECK_COUNT += 1

    # Member assertions emit nothing: struct/union/anon layout output is
    # byte-identical with and without assertions.
    mem_plain_h = TMP / "static_assert_member_plain.h"
    mem_plain_h.write_text(
        "#include <stdint.h>\n"
        "struct mem_stable { int32_t a; int16_t b; };\n"
        "union mem_ustable { int32_t x; char c; };\n"
        "struct mem_nest { int32_t h; struct { int16_t lo; int16_t hi; }; "
        "int32_t t; };\n"
        "int mem_stable_fn(struct mem_stable *s, union mem_ustable u, "
        "struct mem_nest n);\n")
    mem_checked_h = TMP / "static_assert_member_checked.h"
    mem_checked_h.write_text(
        "#include <stdint.h>\n"
        "struct mem_stable {\n"
        "  _Static_assert(1);\n"
        "  int32_t a;\n"
        "  static_assert(sizeof(int32_t) == 4);\n"
        "  int16_t b;\n"
        "  _Static_assert(_Alignof(int32_t) == 4);\n"
        "};\n"
        "union mem_ustable {\n"
        "  _Static_assert(1, \"before\");\n"
        "  int32_t x;\n"
        "  _Static_assert(1, \"between\");\n"
        "  char c;\n"
        "};\n"
        "struct mem_nest {\n"
        "  int32_t h;\n"
        "  struct {\n"
        "    _Static_assert(sizeof(int16_t) == 2);\n"
        "    int16_t lo;\n"
        "    int16_t hi;\n"
        "  };\n"
        "  _Static_assert(1, \"after anon\");\n"
        "  int32_t t;\n"
        "};\n"
        "int mem_stable_fn(struct mem_stable *s, union mem_ustable u, "
        "struct mem_nest n);\n")
    pmp = bindgen(mem_plain_h, None, link_name=None, binding_id="example.mem")
    pmc = bindgen(mem_checked_h, None, link_name=None, binding_id="example.mem")
    if pmp.returncode != 0 or pmc.returncode != 0:
        fail("bindgen static_assert member byte stability positive",
             pmp if pmp.returncode else pmc)
    if pmp.stdout != pmc.stdout:
        fail("member static_assert changed .anlbind output",
             extra=pmp.stdout.decode() + "\n---\n" + pmc.stdout.decode())
    CHECK_COUNT += 1

    # Real clang-compiled C library whose header contains _Static_assert /
    # static_assert checks; dynamic/static two-backend parity.
    sadir = TMP / "sa_lib"
    sadir.mkdir()
    header = sadir / "salib.h"
    header.write_text('''#ifndef SALIB_H
#define SALIB_H
#include <stdint.h>
#define SALIB_SCALE 3
struct salib_item {
  _Static_assert(sizeof(int32_t) == 4, "member int32");
  int32_t id;
  _Static_assert(1, "member ok");
  uint16_t flags;
  static_assert(sizeof(char) == 1, "member c23");
  char tag;
};
enum salib_mode { salib_mode_off = 0, salib_mode_on = 2 };
_Static_assert(sizeof(int32_t) == 4, "int32 width");
_Static_assert(sizeof(struct salib_item) == 8, "item layout");
_Static_assert(SALIB_SCALE == 3, "scale macro");
_Static_assert((unsigned char)300 == 44, "cast");
_Static_assert(salib_mode_on == 2, "enum");
#if 1
_Static_assert(sizeof(long) == 8, "lp64");
#endif
#if 0
_Static_assert(0, "disabled branch");
#endif
static_assert(SALIB_SCALE * 2 == 6, "c23 spelling");
int32_t salib_scale(int32_t x);
int32_t salib_flip(int32_t mode);
int32_t salib_item_sum(const struct salib_item *item);
#endif
''')
    src = sadir / "salib.c"
    src.write_text('''#include "salib.h"
int32_t salib_scale(int32_t x) { return x * SALIB_SCALE; }
int32_t salib_flip(int32_t mode) {
  return mode == salib_mode_on ? salib_mode_off : salib_mode_on;
}
int32_t salib_item_sum(const struct salib_item *item) {
  return item ? item->id + (int32_t)item->flags + (int32_t)item->tag : -1;
}
''')
    lib = sadir / "libsalib.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23", "-I", sadir, src,
              "-o", lib])
    if cc.returncode != 0:
        fail("compile static_assert C library", cc)
    obj = sadir / "salib.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23", "-I", sadir,
                  src, "-o", obj])
    if cc_obj.returncode != 0:
        fail("compile static_assert static C object", cc_obj)
    static_lib = sadir / "libsalib.a"
    ar = run([AR, "rcs", static_lib, obj])
    if ar.returncode != 0:
        fail("archive static_assert C library", ar)
    binding = TMP / "salib.anlbind"
    pb = bindgen(header, binding, link_name="salib", runtime_name=str(lib),
                 binding_id="example.salib")
    if pb.returncode != 0:
        fail("bindgen static_assert real header positive", pb)
    text = binding.read_text()
    for needle in (
            "(layout-check (size 8) (align 4) (offset id 0) "
            "(offset flags 4) (offset tag 6))",
            "(value salib_mode_off 0)", "(value salib_mode_on 2)",
            "(fn salib_scale\n", "(fn salib_flip\n",
            "(fn salib_item_sum\n"):
        if needle not in text:
            fail(f"bindgen static_assert real output missing {needle!r}",
                 extra=text)
    if "_Static_assert" in text or "static_assert" in text:
        fail("static assertion leaked into real .anlbind output", extra=text)

    app = TMP / "salib_app.anl"
    app.write_text('''(anl 1 (module salib.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (println (unsafe (call.extern example.salib salib_scale (const i32 7))))
    (println (unsafe (call.extern example.salib salib_flip (const i32 2))))
    (println (unsafe (call.extern example.salib salib_item_sum
      (ptr.null i32))))
    (return (const i32 0))))
''')
    expected_out = b"21\n0\n-1\n"
    chk = run([ANLANG, "ffi-check", ABI, binding, app])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated static_assert binding", chk)
    ir = run([ANLANG, "ffi-run", ABI, binding, app])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected_out + b"0\n":
        fail("ffi-run generated static_assert binding mismatch",
             extra=f"stdout={ir.stdout!r}", proc=ir)
    ll = TMP / "salib_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, app, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated static_assert binding", em)
    exe = TMP / "salib_app.bin"
    cc2 = run([CLANG, "-O2", ll, "-o", exe, f"-L{sadir}", "-lsalib",
               f"-Wl,-rpath,{sadir}", "-lm", "-ldl"])
    if cc2.returncode != 0 or cc2.stderr:
        fail("clang link generated static_assert binding IR", cc2)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected_out:
        fail("native generated static_assert binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected_out!r}")
    static_exe = TMP / "salib_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, static_lib, "-o", static_exe, "-lm",
                "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated static_assert binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected_out:
        fail("native static generated static_assert binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected_out!r}")
    CHECK_COUNT += 1

    # Failed assertions are anchored at the _Static_assert keyword span and
    # include the optional message text.
    anchor_h = TMP / "static_assert_anchor.h"
    anchor_h.write_text(
        "int anchor_fn(void);\n"
        "_Static_assert(0, \"anchored failure\");\n")
    anchor_out = TMP / "static_assert_anchor.anlbind"
    panch = bindgen(anchor_h, anchor_out)
    if panch.returncode != 1:
        fail("bindgen static_assert anchored failure: expected exit 1",
             panch)
    err = panch.stderr.decode("utf-8", "replace")
    if ("E_TYPE_INVALID" not in err or "at 2:1:" not in err or
            "static assertion failed in bindgen constant expression: "
            "anchored failure" not in err):
        fail("bindgen static_assert anchored failure diagnostic", panch)
    if anchor_out.exists():
        fail("bindgen static_assert anchored failure wrote output")
    NEG_COUNT += 1

    # Failed assertions inside struct/union bodies are anchored at the
    # keyword span and write no output.
    manchor_h = TMP / "static_assert_member_anchor.h"
    manchor_h.write_text(
        "struct manchor_s {\n"
        "  int a;\n"
        "  _Static_assert(0, \"member anchored\");\n"
        "  int b;\n"
        "};\n"
        "int manchor_fn(void);\n")
    manchor_out = TMP / "static_assert_member_anchor.anlbind"
    pmanch = bindgen(manchor_h, manchor_out)
    if pmanch.returncode != 1:
        fail("bindgen member static_assert anchored failure: expected exit 1",
             pmanch)
    merr = pmanch.stderr.decode("utf-8", "replace")
    if ("E_TYPE_INVALID" not in merr or "at 3:3:" not in merr or
            "static assertion failed in bindgen constant expression: "
            "member anchored" not in merr):
        fail("bindgen member static_assert anchored failure diagnostic",
             pmanch)
    if manchor_out.exists():
        fail("bindgen member static_assert anchored failure wrote output")
    NEG_COUNT += 1

    # Deterministic 64-byte truncation of a long failure message.
    long_msg = "m" * 80
    long_h = TMP / "static_assert_long_msg.h"
    long_h.write_text(
        f"_Static_assert(0, \"{long_msg}\");\nint f(void);\n")
    plong = bindgen(long_h, None)
    if plong.returncode != 1:
        fail("bindgen static_assert long message: expected exit 1", plong)
    lerr = plong.stderr.decode("utf-8", "replace")
    if ("m" * 64) not in lerr or ("m" * 65) in lerr:
        fail("bindgen static_assert long message not truncated to 64 bytes",
             plong)
    NEG_COUNT += 1

    # Negative matrix: failing conditions, UB, unknown/forward references,
    # unsupported sizeof/cast forms, malformed syntax and rejected positions.
    cases = [
        ("assert_false", "_Static_assert(0);\nint f(void);",
         "E_TYPE_INVALID",
         "static assertion failed in bindgen constant expression"),
        ("assert_false_message",
         "_Static_assert(0, \"must be positive\");\nint f(void);",
         "E_TYPE_INVALID", "must be positive"),
        ("assert_sizeof_mismatch", "_Static_assert(sizeof(long) == 4);\n"
         "int f(void);", "E_TYPE_INVALID",
         "static assertion failed in bindgen constant expression"),
        ("assert_div_zero", "_Static_assert(1 / 0);\nint f(void);",
         "E_TYPE_INVALID", "division by zero in constant expression"),
        ("assert_mod_zero", "_Static_assert(1 % 0);\nint f(void);",
         "E_TYPE_INVALID", "modulo by zero in constant expression"),
        ("assert_shift_ub", "_Static_assert(1 << 64);\nint f(void);",
         "E_TYPE_INVALID",
         "shift count is out of range in constant expression"),
        ("assert_unknown_id", "_Static_assert(unknown_name);\nint f(void);",
         "E_TYPE_INVALID",
         "unknown enum constant 'unknown_name' in constant expression"),
        ("assert_forward_enum",
         "_Static_assert(fwd_a == 1);\nenum fwd_e { fwd_a = 1 };\n"
         "int f(void);", "E_TYPE_INVALID",
         "unknown enum constant 'fwd_a' in constant expression"),
        ("assert_undefined_macro_for_if",
         "_Static_assert(UNDEFINED_COND);\nint f(void);", "E_TYPE_INVALID",
         "unknown enum constant 'UNDEFINED_COND' in constant expression"),
        ("assert_defined_operator",
         "_Static_assert(defined(FOO));\nint f(void);", "E_TYPE_INVALID",
         "unknown enum constant 'defined' in constant expression"),
        ("assert_sizeof_expr", "_Static_assert(sizeof(1) == 4);\n"
         "int f(void);", "E_UNSUPPORTED", "sizeof of expressions"),
        ("assert_cast_nonint", "_Static_assert((float)1);\nint f(void);",
         "E_UNSUPPORTED", "casts to non-integer types"),
        ("assert_missing_lparen", "_Static_assert 1;\nint f(void);",
         "FORMAT", "expected '(' after static assertion"),
        ("assert_missing_rparen", "_Static_assert(1;\nint f(void);",
         "FORMAT", "expected ')' or ',' after static assertion condition"),
        ("assert_missing_semicolon", "_Static_assert(1)\nint f(void);",
         "FORMAT", "expected ';' after static assertion"),
        ("assert_empty_parens", "_Static_assert();\nint f(void);",
         "FORMAT",
         "expected integer constant expression in static assertion"),
        ("assert_comma_no_message", "_Static_assert(1,);\nint f(void);",
         "FORMAT", "expected string literal message in static assertion"),
        ("assert_nonstring_message", "_Static_assert(1, 5);\nint f(void);",
         "FORMAT", "expected string literal message in static assertion"),
        ("assert_trailing_condition", "_Static_assert(1 2);\nint f(void);",
         "FORMAT",
         "expected ')' or ',' after static assertion condition"),
        ("assert_trailing_message",
         "_Static_assert(1, \"msg\" 5);\nint f(void);", "FORMAT",
         "expected ')' after static assertion message"),
        ("assert_unterminated_message",
         "_Static_assert(1, \"unterminated);\nint f(void);", "FORMAT",
         "unterminated string literal in static assertion message"),
        ("assert_bad_escape_message",
         "_Static_assert(1, \"bad\\q\");\nint f(void);", "FORMAT",
         "invalid escape in static assertion message string literal"),
        ("assert_struct_body_false",
         "struct s { int a; _Static_assert(0, \"member fail\"); "
         "int b; };\nint f(void);",
         "E_TYPE_INVALID",
         "static assertion failed in bindgen constant expression: "
         "member fail"),
        ("assert_union_body_false",
         "union u { int a; static_assert(0); int b; };\nint f(void);",
         "E_TYPE_INVALID",
         "static assertion failed in bindgen constant expression"),
        ("assert_struct_body_sizeof_mismatch",
         "struct s { int a; _Static_assert(sizeof(long) == 4); "
         "int b; };\nint f(void);",
         "E_TYPE_INVALID",
         "static assertion failed in bindgen constant expression"),
        ("assert_struct_body_self_sizeof",
         "struct s { int a; _Static_assert(sizeof(struct s) == 8); "
         "int b; };\nint f(void);",
         "E_UNSUPPORTED",
         "incomplete struct 's' cannot be used with sizeof in bindgen"),
        ("assert_struct_body_self_alignof",
         "struct s { int a; _Static_assert(_Alignof(struct s) == 4); "
         "int b; };\nint f(void);",
         "E_UNSUPPORTED",
         "incomplete struct 's' cannot be used with _Alignof in bindgen"),
        ("assert_struct_body_div_zero",
         "struct s { int a; _Static_assert(1 / 0); int b; };\nint f(void);",
         "E_TYPE_INVALID", "division by zero in constant expression"),
        ("assert_struct_body_shift_ub",
         "struct s { int a; _Static_assert(1 << 64); int b; };\n"
         "int f(void);",
         "E_TYPE_INVALID",
         "shift count is out of range in constant expression"),
        ("assert_struct_body_unknown_id",
         "struct s { int a; _Static_assert(unknown_member_name); "
         "int b; };\nint f(void);",
         "E_TYPE_INVALID",
         "unknown enum constant 'unknown_member_name' in constant "
         "expression"),
        ("assert_member_missing_lparen",
         "struct s { int a; _Static_assert 1; int b; };\nint f(void);",
         "FORMAT", "expected '(' after static assertion"),
        ("assert_member_missing_rparen",
         "struct s { int a; _Static_assert(1; int b; };\nint f(void);",
         "FORMAT",
         "expected ')' or ',' after static assertion condition"),
        ("assert_member_missing_semicolon",
         "struct s { int a; _Static_assert(1) int b; };\nint f(void);",
         "FORMAT", "expected ';' after static assertion"),
        ("assert_member_nonstring_message",
         "struct s { int a; _Static_assert(1, 5); int b; };\nint f(void);",
         "FORMAT", "expected string literal message in static assertion"),
        ("assert_param_list", "int f(_Static_assert(1));\nint g(void);",
         "E_UNSUPPORTED",
         "static assertions are only supported at file scope or inside "
         "struct/union member lists in bindgen"),
        ("assert_enum_body",
         "enum e { _Static_assert(1), a };\nint f(void);",
         "E_UNSUPPORTED",
         "static assertions are only supported at file scope or inside "
         "struct/union member lists in bindgen"),
        ("assert_array_length",
         "int a[_Static_assert(1)];\nint f(void);",
         "E_TYPE_INVALID",
         "unknown enum constant '_Static_assert' in constant expression"),
    ]
    for name, header_text, code, needle in cases:
        header = TMP / f"neg_{name}.h"
        header.write_text(header_text)
        out = TMP / f"neg_{name}.anlbind"
        p = bindgen(header, out)
        if p.returncode != 1:
            fail(f"bindgen static_assert negative {name}: expected exit 1",
                 p)
        err = p.stderr.decode("utf-8", "replace")
        if code not in err or needle not in err:
            fail(f"bindgen static_assert negative {name}: missing "
                 f"{code}/{needle}", p)
        if out.exists():
            fail(f"bindgen static_assert negative {name}: wrote output on "
                 "rejection")
        NEG_COUNT += 1


VARIADIC_HEADER = '''#include <stdint.h>
#include <stddef.h>

struct vpair {
  int32_t a;
  int32_t b;
};

int vsum(int n, ...);
double vmix(const char *tag, int n, ...);
int vfmt(char *buf, size_t cap, const char *fmt, ...);
int vpair_sum(struct vpair base, int n, ...);
double vscale(float base, int n, ...);
void vlog(int a, ...);
int vbare(...);
const char *vtag(void);
const char *vfmt_fmt(void);
int fixed_only(int a, int b);
extern int vcount;
'''

VARIADIC_LIB_C = '''#include "vgen.h"
#include <stdarg.h>
#include <stdio.h>

int vcount = 3;

int vsum(int n, ...) {
  va_list ap;
  va_start(ap, n);
  int total = 0;
  for (int i = 0; i < n; ++i) total += va_arg(ap, int);
  va_end(ap);
  return total;
}
double vmix(const char *tag, int n, ...) {
  va_list ap;
  va_start(ap, n);
  double total = 0.0;
  for (int i = 0; i < n; ++i) total += va_arg(ap, double);
  va_end(ap);
  return (double)((tag && tag[0]) ? tag[0] - 'a' : 0) + total;
}
int vfmt(char *buf, size_t cap, const char *fmt, ...) {
  va_list ap;
  va_start(ap, fmt);
  int n = vsnprintf(buf, cap, fmt, ap);
  va_end(ap);
  return n;
}
int vpair_sum(struct vpair base, int n, ...) {
  va_list ap;
  va_start(ap, n);
  int total = base.a + base.b;
  for (int i = 0; i < n; ++i) total += va_arg(ap, int);
  va_end(ap);
  return total;
}
double vscale(float base, int n, ...) {
  va_list ap;
  va_start(ap, n);
  double total = (double)base;
  for (int i = 0; i < n; ++i) total += va_arg(ap, double);
  va_end(ap);
  return total;
}
void vlog(int a, ...) {
  va_list ap;
  va_start(ap, a);
  int v = va_arg(ap, int);
  va_end(ap);
  vcount = a + v;
}
int vbare(...) { return 7; }
const char *vtag(void) { return "b"; }
const char *vfmt_fmt(void) { return "n=%d,%.1f"; }
int fixed_only(int a, int b) { return a * 10 + b; }
'''


def expect_variadic():
    global CHECK_COUNT, NEG_COUNT
    header = TMP / "vgen.h"
    header.write_text(VARIADIC_HEADER)
    src_c = TMP / "vgen.c"
    src_c.write_text(VARIADIC_LIB_C)
    lib = TMP / "libvgen.so"
    cc = run([CLANG, "-std=c2x", "-shared", "-fPIC", "-I", TMP, src_c,
              "-o", lib])
    if cc.returncode != 0:
        fail("compile generated variadic C library", cc)
    obj = TMP / "vgen.o"
    cc_obj = run([CLANG, "-std=c2x", "-c", "-O2", "-fPIC", "-I", TMP,
                  src_c, "-o", obj])
    if cc_obj.returncode != 0:
        fail("compile static variadic C object", cc_obj)
    static_lib = TMP / "libvgen.a"
    ar = run([AR, "rcs", static_lib, obj])
    if ar.returncode != 0:
        fail("archive static variadic C library", ar)

    binding = TMP / "vgen.anlbind"
    p = bindgen(header, binding, link_name="vgen",
                runtime_name=str(lib), binding_id="example.vgen")
    if p.returncode != 0:
        fail("bindgen variadic positive", p)
    text = binding.read_text()
    for needle in (
        "(fn vsum\n      (symbol \"vsum\")\n"
        "      (params (n c-int))\n      (ret c-int)\n"
        "      (variadic true)\n      (effects unknown)\n      (unwind none))",
        "(fn vmix\n      (symbol \"vmix\")\n"
        "      (params (tag (ptr-const c-char)) (n c-int))\n"
        "      (ret c-double)\n      (variadic true)\n"
        "      (effects unknown)\n      (unwind none))",
        "(fn vfmt\n      (symbol \"vfmt\")\n"
        "      (params (buf (ptr c-char)) (cap c-size) "
        "(fmt (ptr-const c-char)))\n      (ret c-int)\n"
        "      (variadic true)\n      (effects unknown)\n      (unwind none))",
        "(fn vpair_sum\n      (symbol \"vpair_sum\")\n"
        "      (params (base vpair) (n c-int))\n      (ret c-int)\n"
        "      (variadic true)\n      (effects unknown)\n      (unwind none))",
        "(fn vscale\n      (symbol \"vscale\")\n"
        "      (params (base c-float) (n c-int))\n      (ret c-double)\n"
        "      (variadic true)\n      (effects unknown)\n      (unwind none))",
        "(fn vlog\n      (symbol \"vlog\")\n"
        "      (params (a c-int))\n      (ret c-void)\n"
        "      (variadic true)\n      (effects unknown)\n      (unwind none))",
        "(fn vbare\n      (symbol \"vbare\")\n"
        "      (params)\n      (ret c-int)\n"
        "      (variadic true)\n      (effects unknown)\n      (unwind none))",
    ):
        if needle not in text:
            fail(f"bindgen variadic output missing {needle!r}", extra=text)
    for nonvar in ("vtag", "vfmt_fmt", "fixed_only"):
        idx = text.index(f"(fn {nonvar}\n")
        end = text.index("(unwind none))", idx)
        block = text[idx:end]
        if "(variadic" in block:
            fail(f"bindgen non-variadic function {nonvar} has variadic field",
                 extra=block)
    if text.count("(variadic true)") != 7:
        fail("bindgen variadic field count mismatch", extra=text)
    if "(global vcount" not in text or "(type struct vpair" not in text:
        fail("bindgen variadic header missing mixed global/type output",
             extra=text)
    # Reordered header produces byte-identical output.
    reordered = TMP / "vgen_reordered.h"
    reordered.write_text(
        "#include <stdint.h>\n#include <stddef.h>\n"
        "struct vpair {\n  int32_t a;\n  int32_t b;\n};\n"
        "extern int vcount;\n"
        "int fixed_only(int a, int b);\n"
        "const char *vfmt_fmt(void);\n"
        "const char *vtag(void);\n"
        "int vbare(...);\n"
        "void vlog(int a, ...);\n"
        "double vscale(float base, int n, ...);\n"
        "int vpair_sum(struct vpair base, int n, ...);\n"
        "int vfmt(char *buf, size_t cap, const char *fmt, ...);\n"
        "double vmix(const char *tag, int n, ...);\n"
        "int vsum(int n, ...);\n")
    binding_re = TMP / "vgen_reordered.anlbind"
    pr = bindgen(reordered, binding_re, link_name="vgen",
                 runtime_name=str(lib), binding_id="example.vgen")
    if pr.returncode != 0:
        fail("bindgen variadic reordered header", pr)
    if binding_re.read_bytes() != binding.read_bytes():
        fail("bindgen variadic output is not deterministic under reordering",
             extra=binding_re.read_text())
    # A header without variadics is byte-stable and contains no variadic field.
    plain_h = TMP / "vgen_plain.h"
    plain_h.write_text("int fixed_only(int a, int b);\n")
    plain_out = TMP / "vgen_plain.anlbind"
    pp = bindgen(plain_h, plain_out)
    if pp.returncode != 0:
        fail("bindgen plain stability header", pp)
    plain_text = plain_out.read_text()
    if ("(variadic" in plain_text or
            "(params (a c-int) (b c-int))" not in plain_text):
        fail("bindgen plain stability output mismatch", extra=plain_text)
    CHECK_COUNT += 1

    app = TMP / "vgen_app.anl"
    app.write_text('''(anl 1 (module vgen.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (println (unsafe (call.extern example.vgen vsum
      (const i32 4) (const i32 1) (const i32 2) (const i32 3) (const i32 4))))
    (println (unsafe (call.extern example.vgen vsum
      (const i32 3) (const i8 -3) (const u16 60000) (const bool true))))
    (println (unsafe (call.extern example.vgen vsum (const i32 9)
      (const i32 1) (const i32 2) (const i32 3) (const i32 4)
      (const i32 5) (const i32 6) (const i32 7) (const i32 8) (const i32 9))))
    (let tag (unsafe (call.extern example.vgen vtag)))
    (println (unsafe (call.extern example.vgen vmix tag (const i32 2)
      (const f32 1.5) (const f64 2.25))))
    (let fmt (unsafe (call.extern example.vgen vfmt_fmt)))
    (println (unsafe (call.extern example.vgen vfmt
      (ptr.null i8) (const u64 0) fmt (const i32 7) (const f32 2.5))))
    (println (unsafe (call.extern example.vgen vpair_sum
      (ffi.make example.vgen vpair (field a (const i32 2)) (field b (const i32 5)))
      (const i32 2) (const i32 3) (const i32 4))))
    (println (unsafe (call.extern example.vgen vscale
      (const f32 1.5) (const i32 2) (const f32 2.0) (const f64 0.25))))
    (unsafe (call.extern example.vgen vlog (const i32 2) (const i32 40)))
    (println (unsafe (extern.global.get example.vgen vcount)))
    (println (unsafe (call.extern example.vgen vbare)))
    (println (unsafe (call.extern example.vgen fixed_only (const i32 3) (const i32 4))))
    (return (const i32 0))))
''')
    expected = b"10\n59998\n45\n4.75\n7\n14\n3.75\n42\n7\n34\n"
    chk = run([ANLANG, "ffi-check", ABI, binding, app])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check generated variadic binding", chk)
    CHECK_COUNT += 1
    ir = run([ANLANG, "ffi-run", ABI, binding, app])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected + b"0\n":
        fail("ffi-run generated variadic binding mismatch", ir)
    ll = TMP / "vgen_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, app, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm generated variadic binding", em)
    exe = TMP / "vgen_app.bin"
    cc = run([CLANG, "-O2", ll, "-o", exe, f"-L{TMP}", "-lvgen",
              f"-Wl,-rpath,{TMP}", "-lm", "-ldl"])
    if cc.returncode != 0 or cc.stderr:
        fail("clang link generated variadic binding IR", cc)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected:
        fail("native generated variadic binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected!r}")
    static_exe = TMP / "vgen_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, static_lib, "-o", static_exe,
                "-lm", "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link generated variadic binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected:
        fail("native static generated variadic binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected!r}")
    readelf = shutil.which("readelf")
    if readelf is not None:
        de = run([readelf, "-d", static_exe])
        if de.returncode != 0 or b"libvgen" in de.stdout:
            fail("static variadic binary has dynamic libvgen dependency",
                 de, extra=de.stdout.decode("utf-8", "replace"))

    # Non-baseline targets reject variadic functions with a stable diagnostic.
    nonbase_h = TMP / "neg_vgen_nonbase.h"
    nonbase_h.write_text(
        "int fixed_only(int a, int b);\n"
        "int vsum(int n, ...);\n")
    nonbase_out = TMP / "neg_vgen_nonbase.anlbind"
    pnb = bindgen(nonbase_h, nonbase_out, target="aarch64-unknown-linux-gnu")
    if pnb.returncode != 1:
        fail("bindgen variadic non-baseline: expected exit 1", pnb)
    err = pnb.stderr.decode("utf-8", "replace")
    if ("E_UNSUPPORTED" not in err or
            "variadic C functions require the baseline x86-64 SysV target"
            not in err):
        fail("bindgen variadic non-baseline: missing diagnostic", pnb)
    if nonbase_out.exists():
        fail("bindgen variadic non-baseline: wrote output on rejection")
    NEG_COUNT += 1


ANON_HEADER = """#include <stdint.h>
#include <stddef.h>

typedef struct {
  int32_t x;
  int32_t y;
} apoint;

typedef int32_t aint_t;
typedef apoint *apoint_ptr;

struct outer {
  int32_t a;
  union {
    int32_t i;
    float f;
  };
};

typedef struct {
  union {
    int32_t i;
    float f;
  };
  int32_t n;
} rec;

struct nested {
  int8_t c;
  struct {
    int32_t x;
    union {
      int16_t s;
      double d;
    };
  };
  int8_t e;
};

struct padded {
  int8_t tag;
  struct {
    int32_t x;
    int8_t y;
  };
  int8_t tail;
};

struct rich {
  int32_t head;
  struct {
    aint_t nums[3];
    apoint pt;
    apoint *ptr;
    int16_t small;
  };
  int32_t foot;
};

union u2 {
  int32_t a;
  struct {
    int8_t c;
    double d;
  };
};

union u3 {
  struct {
    int32_t lo;
    int32_t hi;
  };
  double d;
};

enum anon_metrics {
  outer_size = sizeof(struct outer),
  outer_align = _Alignof(struct outer),
  nested_size = sizeof(struct nested),
  nested_align = _Alignof(struct nested),
  rec_size = sizeof(rec),
  u2_size = sizeof(union u2),
  u3_align = _Alignof(union u3),
};

_Static_assert(_Alignof(struct outer) == 4, "outer align");
_Static_assert(_Alignof(struct nested) == 8, "nested align");
_Static_assert(sizeof(union u2) == 16, "u2 size");
_Static_assert(sizeof(union u3) == 8, "u3 size");

struct outer make_outer(int32_t a, int32_t i);
int32_t outer_sum(struct outer o);
int32_t outer_sum_ptr(const struct outer *p);
rec make_rec(int32_t i, int32_t n);
int32_t rec_sum(rec r);
struct nested make_nested(void);
double nested_sum(struct nested n);
double nested_sum_ptr(const struct nested *p);
struct padded make_padded(void);
int32_t padded_sum(struct padded p);
struct rich make_rich(void);
int32_t rich_sum(struct rich r);
union u2 make_u2(void);
double u2_d(union u2 u);
union u3 make_u3(void);
int32_t u3_lo(union u3 u);
"""

ANON_LIB_C = """#include "anon.h"
#include <stddef.h>

struct outer make_outer(int32_t a, int32_t i) {
  struct outer o;
  o.a = a;
  o.i = i;
  return o;
}
int32_t outer_sum(struct outer o) { return o.a + o.i; }
int32_t outer_sum_ptr(const struct outer *p) {
  return p ? p->a + p->i : -1;
}
rec make_rec(int32_t i, int32_t n) {
  rec r;
  r.i = i;
  r.n = n;
  return r;
}
int32_t rec_sum(rec r) { return r.i + r.n; }
struct nested make_nested(void) {
  struct nested n;
  n.c = 1;
  n.x = 2;
  n.s = 3;
  n.d = 4.5;
  n.e = 5;
  return n;
}
double nested_sum(struct nested n) {
  return (double)n.c + (double)n.x + (double)n.s + n.d + (double)n.e;
}
double nested_sum_ptr(const struct nested *p) {
  return p ? nested_sum(*p) : -1.0;
}
struct padded make_padded(void) {
  struct padded p;
  p.tag = 1;
  p.x = 2;
  p.y = 3;
  p.tail = 4;
  return p;
}
int32_t padded_sum(struct padded p) {
  return (int32_t)p.tag + p.x + (int32_t)p.y + (int32_t)p.tail;
}
struct rich make_rich(void) {
  static apoint target = {7, 8};
  struct rich r;
  r.head = 1;
  r.nums[0] = 2;
  r.nums[1] = 3;
  r.nums[2] = 4;
  r.pt.x = 5;
  r.pt.y = 6;
  r.ptr = &target;
  r.small = 9;
  r.foot = 10;
  return r;
}
int32_t rich_sum(struct rich r) {
  return r.head + r.nums[0] + r.nums[1] + r.nums[2] + r.pt.x + r.pt.y +
         (r.ptr ? r.ptr->x : 0) + (int32_t)r.small + r.foot;
}
union u2 make_u2(void) {
  union u2 u = {0};
  u.c = 3;
  u.d = 4.5;
  return u;
}
double u2_d(union u2 u) { return (double)u.a + (double)u.c + u.d; }
union u3 make_u3(void) {
  union u3 u = {0};
  u.lo = 11;
  u.hi = 22;
  return u;
}
int32_t u3_lo(union u3 u) { return u.lo; }
"""


def expect_anonymous_members():
    global CHECK_COUNT, NEG_COUNT
    anon_header = TMP / "anon.h"
    anon_header.write_text(ANON_HEADER)
    anon_src = TMP / "anon.c"
    anon_src.write_text(ANON_LIB_C)
    anon_lib = TMP / "libanon.so"
    cc = run([CLANG, "-shared", "-fPIC", "-std=c23", "-I", TMP, anon_src,
              "-o", anon_lib])
    if cc.returncode != 0:
        fail("compile anonymous member test C library", cc)
    obj = TMP / "anon.o"
    cc_obj = run([CLANG, "-c", "-O2", "-fPIC", "-std=c23", "-I", TMP,
                  anon_src, "-o", obj])
    if cc_obj.returncode != 0:
        fail("compile static anonymous member test C object", cc_obj)
    anon_static = TMP / "libanon.a"
    ar = run([AR, "rcs", anon_static, obj])
    if ar.returncode != 0:
        fail("archive anonymous member test C library", ar)

    binding = TMP / "anon.anlbind"
    p = bindgen(anon_header, binding, link_name="anon",
                runtime_name=str(anon_lib), binding_id="example.anon")
    if p.returncode != 0:
        fail("bindgen anonymous members positive", p)
    text = binding.read_text()

    type_names = re.findall(
        r"^    \(type (?:struct|union|enum|opaque) ([a-z0-9_]+)", text, re.M)
    if type_names != sorted(type_names):
        fail("bindgen anonymous type declarations are not sorted", extra=text)
    if type_names != ["anon_metrics", "apoint", "nested", "outer", "padded",
                      "rec", "rich", "u2", "u3"]:
        fail(f"unexpected anonymous type set/order: {type_names!r}",
             extra=text)
    if "type struct <anonymous>" in text or "type union <anonymous>" in text:
        fail("anonymous member container types must not be emitted", extra=text)

    required = [
        "(value outer_size 8)",
        "(value outer_align 4)",
        "(value nested_size 32)",
        "(value nested_align 8)",
        "(value rec_size 8)",
        "(value u2_size 16)",
        "(value u3_align 8)",
        "(type struct nested\n"
        "      (field c c-int8)\n"
        "      (field x c-int32)\n"
        "      (field s c-int16)\n"
        "      (field d c-double)\n"
        "      (field e c-int8)\n"
        "      (layout-check (size 32) (align 8) (offset c 0) "
        "(offset x 8) (offset s 16) (offset d 16) (offset e 24)))",
        "(type struct outer\n"
        "      (field a c-int32)\n"
        "      (field i c-int32)\n"
        "      (field f c-float)\n"
        "      (layout-check (size 8) (align 4) (offset a 0) "
        "(offset i 4) (offset f 4)))",
        "(type struct padded\n"
        "      (field tag c-int8)\n"
        "      (field x c-int32)\n"
        "      (field y c-int8)\n"
        "      (field tail c-int8)\n"
        "      (layout-check (size 16) (align 4) (offset tag 0) "
        "(offset x 4) (offset y 8) (offset tail 12)))",
        "(type struct rec\n"
        "      (field i c-int32)\n"
        "      (field f c-float)\n"
        "      (field n c-int32)\n"
        "      (layout-check (size 8) (align 4) (offset i 0) "
        "(offset f 0) (offset n 4)))",
        "(type struct rich\n"
        "      (field head c-int32)\n"
        "      (field nums (array c-int32 3))\n"
        "      (field pt apoint)\n"
        "      (field ptr (ptr apoint))\n"
        "      (field small c-int16)\n"
        "      (field foot c-int32)\n"
        "      (layout-check (size 56) (align 8) (offset head 0) "
        "(offset nums 8) (offset pt 20) (offset ptr 32) "
        "(offset small 40) (offset foot 48)))",
        "(type union u2\n"
        "      (field a c-int32)\n"
        "      (field c c-int8)\n"
        "      (field d c-double)\n"
        "      (layout-check (size 16) (align 8) (offset a 0) "
        "(offset c 0) (offset d 8)))",
        "(type union u3\n"
        "      (field lo c-int32)\n"
        "      (field hi c-int32)\n"
        "      (field d c-double)\n"
        "      (layout-check (size 8) (align 8) (offset lo 0) "
        "(offset hi 4) (offset d 0)))",
    ]
    for needle in required:
        if needle not in text:
            fail(f"bindgen anonymous output missing {needle!r}", extra=text)
    CHECK_COUNT += 1

    # Former simple negative (`struct_anonymous_union`) is now positive.
    simple_header = TMP / "anon_simple.h"
    simple_header.write_text(
        "struct outer { union { int i; float f; }; };\n"
        "int outer_read(struct outer o);\n")
    simple_binding = TMP / "anon_simple.anlbind"
    ps = bindgen(simple_header, simple_binding, link_name="anon",
                 runtime_name=str(anon_lib), binding_id="example.anon")
    if ps.returncode != 0:
        fail("bindgen former struct_anonymous_union negative", ps)
    stext = simple_binding.read_text()
    simple_needle = ("(type struct outer\n"
                     "      (field i c-int)\n"
                     "      (field f c-float)\n"
                     "      (layout-check (size 4) (align 4) "
                     "(offset i 0) (offset f 0)))")
    if simple_needle not in stext:
        fail("bindgen simple anonymous union layout mismatch", extra=stext)
    CHECK_COUNT += 1

    # Every emitted layout-check must match clang sizeof/_Alignof/offsetof.
    pat = re.compile(
        r"\(type (struct|union) ([a-z0-9_]+)\n(.*?)"
        r"\(layout-check \(size (\d+)\) \(align (\d+)\)(.*?)\)\)", re.S)
    typedef_names = {"apoint", "rec"}
    layout_lines = ['#include <stddef.h>', '#include "anon.h"']
    layout_types = 0
    for m in pat.finditer(text):
        kind, name, _body, size, align, rest = m.groups()
        ctype = name if name in typedef_names else f"{kind} {name}"
        layout_lines.append(
            f'_Static_assert(sizeof({ctype}) == {size}, "size {name}");')
        layout_lines.append(
            f'_Static_assert(_Alignof({ctype}) == {align}, "align {name}");')
        for fname, off in re.findall(
                r"\(offset ([a-z0-9_]+) (\d+)\)", rest):
            layout_lines.append(
                f'_Static_assert(offsetof({ctype}, {fname}) == {off}, '
                f'"offset {name}.{fname}");')
        layout_types += 1
    if layout_types != 8:
        fail(f"unexpected clang layout-check type count: {layout_types}")
    layout_src = TMP / "anon_layout_check.c"
    layout_src.write_text("\n".join(layout_lines) +
                          "\nint main(void) { return 0; }\n")
    layout_bin = TMP / "anon_layout_check.bin"
    lc = run([CLANG, "-std=c23", "-I", TMP, layout_src, "-o", layout_bin])
    if lc.returncode != 0:
        fail("clang compile anonymous layout-check static assertions", lc)
    lr = subprocess.run([str(layout_bin)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if lr.returncode != 0 or lr.stderr:
        fail("clang anonymous layout-check program failed", extra=lr.stderr)
    CHECK_COUNT += 1

    # Deterministic output under declaration reordering.
    header_lines = ANON_HEADER.splitlines()
    first_proto = next(
        i for i, ln in enumerate(header_lines)
        if ln.startswith("struct outer make_outer("))
    proto_lines = [ln for ln in header_lines[first_proto:] if ln.strip()]
    reordered = "\n".join(header_lines[:first_proto] +
                          list(reversed(proto_lines))) + "\n"
    anon_header2 = TMP / "anon_reordered.h"
    anon_header2.write_text(reordered)
    binding2 = TMP / "anon2.anlbind"
    p2 = bindgen(anon_header2, binding2, link_name="anon",
                 runtime_name=str(anon_lib), binding_id="example.anon")
    if p2.returncode != 0:
        fail("bindgen anonymous reordered header", p2)
    if binding2.read_bytes() != binding.read_bytes():
        fail("bindgen anonymous output is not deterministic under reordering",
             extra=binding2.read_text())
    CHECK_COUNT += 1

    # Runtime consumption through interpreter (ffi-run) and LLVM native
    # (ffi-emit-llvm) against both dynamic .so and static .a libraries.
    app = TMP / "anon_app.anl"
    app.write_text("""(anl 1 (module anon.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (let m1 (unsafe (call.extern example.anon make_outer (const i32 3) (const i32 4))))
    (println (unsafe (call.extern example.anon outer_sum m1)))
    (let o1 (unsafe (call.extern example.anon make_outer (const i32 3) (const i32 4))))
    (println (ffi.get o1 i))
    (let o2 (unsafe (call.extern example.anon make_outer (const i32 3) (const i32 4))))
    (println (ffi.get o2 a))
    (let o3 (ffi.make example.anon outer (field a (const i32 10))
      (field i (const i32 0)) (field f (const f32 2.5))))
    (println (ffi.get o3 f))
    (println (unsafe (call.extern example.anon outer_sum_ptr (ptr.null i32))))
    (let rm (unsafe (call.extern example.anon make_rec (const i32 5) (const i32 6))))
    (println (unsafe (call.extern example.anon rec_sum rm)))
    (let r1 (unsafe (call.extern example.anon make_rec (const i32 5) (const i32 6))))
    (println (ffi.get r1 n))
    (let r2 (ffi.make example.anon rec (field i (const i32 0))
      (field f (const f32 0.0)) (field n (const i32 9))))
    (println (ffi.get r2 n))
    (let nm (unsafe (call.extern example.anon make_nested)))
    (println (unsafe (call.extern example.anon nested_sum nm)))
    (let n1 (unsafe (call.extern example.anon make_nested)))
    (println (ffi.get n1 x))
    (let n2 (unsafe (call.extern example.anon make_nested)))
    (println (ffi.get n2 d))
    (println (unsafe (call.extern example.anon nested_sum_ptr (ptr.null i32))))
    (let pm (unsafe (call.extern example.anon make_padded)))
    (println (unsafe (call.extern example.anon padded_sum pm)))
    (let rm2 (unsafe (call.extern example.anon make_rich)))
    (println (unsafe (call.extern example.anon rich_sum rm2)))
    (let q1 (unsafe (call.extern example.anon make_rich)))
    (println (ffi.get q1 head))
    (let q2 (unsafe (call.extern example.anon make_rich)))
    (println (ffi.get (ffi.get q2 pt) y))
    (let q3 (unsafe (call.extern example.anon make_rich)))
    (println (ffi.get q3 small))
    (let um (unsafe (call.extern example.anon make_u2)))
    (println (unsafe (call.extern example.anon u2_d um)))
    (let u1 (unsafe (call.extern example.anon make_u2)))
    (println (ffi.get u1 c))
    (println (unsafe (call.extern example.anon u2_d
      (ffi.make example.anon u2 (field a (const i32 0))
        (field c (const i8 0)) (field d (const f64 2.5))))))
    (let u3m (unsafe (call.extern example.anon make_u3)))
    (println (unsafe (call.extern example.anon u3_lo u3m)))
    (let u2 (unsafe (call.extern example.anon make_u3)))
    (println (ffi.get u2 hi))
    (return (const i32 0))))
""")
    expected = (b"7\n4\n3\n2.5\n-1\n11\n6\n9\n12.5\n2\n4.5\n-1\n10\n47\n"
                b"1\n6\n9\n10.5\n3\n2.5\n11\n22\n")

    chk = run([ANLANG, "ffi-check", ABI, binding, app])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check anonymous member binding", chk)
    CHECK_COUNT += 1

    ir = run([ANLANG, "ffi-run", ABI, binding, app])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected + b"0\n":
        fail("ffi-run anonymous member binding mismatch", ir,
             extra=f"got={ir.stdout!r} expected={expected!r}")
    ll = TMP / "anon_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding, app, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm anonymous member binding", em)
    exe = TMP / "anon_app.bin"
    cc = run([CLANG, "-O2", ll, "-o", exe, f"-L{TMP}", "-lanon",
              f"-Wl,-rpath,{TMP}", "-lm", "-ldl"])
    if cc.returncode != 0 or cc.stderr:
        fail("clang link anonymous member binding IR", cc)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected:
        fail("native anonymous member binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected!r}")

    static_exe = TMP / "anon_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, anon_static, "-o", static_exe,
                "-lm", "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link anonymous member binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected:
        fail("native static anonymous member binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected!r}")
    readelf = shutil.which("readelf")
    if readelf is not None:
        de = run([readelf, "-d", static_exe])
        if de.returncode != 0 or b"libanon" in de.stdout:
            fail("static anonymous member binary has dynamic libanon dependency",
                 de, extra=de.stdout.decode("utf-8", "replace"))

    # FFI consumer rejects tampered layout-check offsets/sizes on flattened
    # anonymous aggregates.
    original = binding.read_text()

    def tamper(name, text_value):
        if text_value == original:
            fail(f"anonymous tamper {name}: substitution did not change binding")
        path = TMP / f"tamper_anon_{name}.anlbind"
        path.write_text(text_value)
        return path

    off_tamper = tamper("offset", original.replace(
        "(offset f 4)", "(offset f 12)", 1))
    ffi_reject("anonymous layout offset tamper",
               [ANLANG, "ffi-check", ABI, off_tamper, app],
               "E_FFI_ABI", "layout-check field offset mismatch")
    size_tamper = tamper("size", original.replace("(size 8) (align 4)",
                                                  "(size 12) (align 4)", 1))
    ffi_reject("anonymous layout size tamper",
               [ANLANG, "ffi-check", ABI, size_tamper, app],
               "E_FFI_ABI", "layout-check size mismatch")
    NEG_COUNT += 2



def expect_restrict_pointers():
    global CHECK_COUNT, NEG_COUNT
    # Positive declaration matrix: `restrict` on pointer declarators is
    # accepted and ignored (only `const` drives the emitted pointer types and
    # mutability); output must be byte-identical to the same header without
    # `restrict`.
    decl_pairs = [
        ("typedef int *r_intp;",
         "typedef int *restrict r_intp;"),
        ("typedef int (*r_cb)(int *p, const char *s);",
         "typedef int (*r_cb)(int *restrict p, const char *restrict s);"),
        ("typedef int *(*r_ret_cb)(int *p);",
         "typedef int *restrict (*r_ret_cb)(int *restrict p);"),
        ("struct rbuf { int *data; const char *name; int *const end; };",
         "struct rbuf { int *restrict data; const char *restrict name; "
         "int *restrict const end; };"),
        ("union runion { int *data; const char *name; };",
         "union runion { int *restrict data; "
         "const char *restrict name; };"),
        ("int *r_ret(const int *in);",
         "int *restrict r_ret(const int *restrict in);"),
        ("void *r_copy(void *dst, const void *src, size_t n);",
         "void *restrict r_copy(void *restrict dst, "
         "const void *restrict src, size_t n);"),
        ("int r_apply(int (*cb)(int *p, const char *s));",
         "int r_apply(int (*cb)(int *restrict p, "
         "const char *restrict s));"),
        ("int r_apply_ret(r_ret_cb cb);", "int r_apply_ret(r_ret_cb cb);"),
        ("void r_td(r_intp p);", "void r_td(r_intp p);"),
        ("extern int *r_global;", "extern int *restrict r_global;"),
        ("extern int *const r_cglobal;",
         "extern int *restrict const r_cglobal;"),
        ("void r_arrp(int *a[4]);", "void r_arrp(int *restrict a[4]);"),
        ("void r_mix1(int *const p);", "void r_mix1(int *const restrict p);"),
        ("void r_mix2(int *const p);", "void r_mix2(int *restrict const p);"),
        ("void r_mix3(const int *const *p);",
         "void r_mix3(const int *restrict const *restrict p);"),
        ("void r_m1(int **p);", "void r_m1(int *restrict *restrict p);"),
        # Base-position `restrict` on pointer typedefs: accepted and ignored
        # (only `const` drives constness/mutability).
        ("typedef int *r_pbase;", "typedef int *r_pbase;"),
        ("typedef const char *r_pbase_cs;",
         "typedef const char *r_pbase_cs;"),
        ("typedef r_pbase r_pbase2;", "typedef restrict r_pbase r_pbase2;"),
        ("typedef const r_pbase r_pbase_c;",
         "typedef const restrict r_pbase r_pbase_c;"),
        ("typedef const r_pbase r_pbase_c2;",
         "typedef restrict const r_pbase r_pbase_c2;"),
        ("struct rbasebuf { r_pbase p; const r_pbase q; r_pbase_cs s; };",
         "struct rbasebuf { restrict r_pbase p; const restrict r_pbase q; "
         "restrict r_pbase_cs s; };"),
        ("void r_base_fn(r_pbase p, const r_pbase q, r_pbase_cs s, "
         "const r_pbase_cs t);",
         "void r_base_fn(restrict r_pbase p, const restrict r_pbase q, "
         "restrict r_pbase_cs s, restrict const r_pbase_cs t);"),
        ("extern r_pbase r_base_global;",
         "extern restrict r_pbase r_base_global;"),
        ("extern const r_pbase r_base_cglobal;",
         "extern const restrict r_pbase r_base_cglobal;"),
        ("typedef int (*r_base_cb)(r_pbase p, const r_pbase q);",
         "typedef int (*r_base_cb)(restrict r_pbase p, "
         "const restrict r_pbase q);"),
        ("int r_base_apply(r_base_cb cb);", "int r_base_apply(r_base_cb cb);"),
        ("int r_base_direct(int (*cb)(r_pbase p, const r_pbase q));",
         "int r_base_direct(int (*cb)(restrict r_pbase p, "
         "const restrict r_pbase q));"),
        # Parameter array declarators: `restrict` qualifies the adjusted
        # pointer parameter and is ignored; `const` alone remains rejected.
        ("void r_parr1(int a[4]);", "void r_parr1(int a[restrict 4]);"),
        ("void r_parr2(int a[]);", "void r_parr2(int a[restrict]);"),
        ("void r_parr3(int a[4]);", "void r_parr3(int a[const restrict 4]);"),
        ("void r_parr4(const char *argv[]);",
         "void r_parr4(const char *restrict argv[restrict]);"),
        ("void r_parr5(int *a[4]);",
         "void r_parr5(int *restrict a[restrict 4]);"),
        ("typedef int (*r_parr_cb)(int a[4]);",
         "typedef int (*r_parr_cb)(int a[restrict 4]);"),
    ]
    prelude = "#include <stddef.h>\n"
    plain_h = prelude + "\n".join(p for p, _ in decl_pairs) + "\n"
    restr_h = prelude + "\n".join(r for _, r in decl_pairs) + "\n"
    plain = TMP / "restrict_plain.h"
    restr = TMP / "restrict_restr.h"
    plain.write_text(plain_h)
    restr.write_text(restr_h)
    # The restrict header must be valid C99 according to clang.
    cc_syntax = run([CLANG, "-std=c99", "-fsyntax-only", "-x", "c", restr])
    if cc_syntax.returncode != 0:
        fail("clang syntax check restrict header", cc_syntax)
    pp = bindgen(plain, None, binding_id="example.rstr")
    pr = bindgen(restr, None, binding_id="example.rstr")
    if pp.returncode != 0:
        fail("bindgen plain restrict baseline", pp)
    if pr.returncode != 0:
        fail("bindgen restrict pointer declarations", pr)
    if pp.stdout != pr.stdout:
        fail("bindgen restrict pointer output differs from plain header",
             extra=pr.stdout.decode())
    text = pr.stdout.decode()
    for needle in (
        "(params (dst (ptr c-void)) (src (ptr-const c-void)) (n c-size))",
        "(ret (ptr c-void))",
        "(params (in (ptr-const c-int)))",
        "(ret (ptr c-int))",
        "(field data (ptr c-int))",
        "(field name (ptr-const c-char))",
        "(field end (ptr c-int))",
        "(params (p (ptr (ptr c-int))))",
        "(params (cb (fnptr (params (ptr c-int) "
        "(ptr-const c-char)) (ret c-int))))",
        "(params (cb (fnptr (params (ptr c-int)) (ret (ptr c-int)))))",
        "(params (p (ptr c-int)))",
        "(fn r_base_fn",
        "(params (p (ptr c-int)) (q (ptr c-int)) "
        "(s (ptr-const c-char)) (t (ptr-const c-char)))",
        "(field p (ptr c-int))",
        "(field q (ptr c-int))",
        "(field s (ptr-const c-char))",
        "(params (cb (fnptr (params (ptr c-int) (ptr c-int)) "
        "(ret c-int))))",
        "(fn r_parr1",
        "(params (a (ptr c-int)))",
        "(fn r_parr2",
        "(fn r_parr3",
        "(fn r_parr4",
        "(params (argv (ptr (ptr-const c-char))))",
        "(fn r_parr5",
        "(params (a (ptr (ptr c-int))))",
    ):
        if needle not in text:
            fail(f"bindgen restrict output missing {needle!r}", extra=text)
    # `restrict` alone never implies pointer/pointee constness or mutability.
    for name, mutable in (("r_global", "true"), ("r_cglobal", "false"),
                          ("r_base_global", "true"),
                          ("r_base_cglobal", "false")):
        block = re.search(
            rf"\(global {name}\n\s+\(symbol \"{name}\"\)\n\s+"
            rf"\(type \(ptr c-int\)\)\n\s+\(mutable {mutable}\)\)", text)
        if block is None:
            fail(f"bindgen restrict global {name} type/mutability mismatch",
                 extra=text)
    CHECK_COUNT += 1

    # sizeof/_Alignof/C23 alignof accept pointer `restrict` with the same
    # size/alignment and byte-identical output as the unqualified type.
    size_h = '''typedef int *rs_ip;
typedef const char *rs_cstr;
enum r_sizes {
  rs_sizeof_ptr = sizeof(int *restrict),
  rs_sizeof_cptr = sizeof(const char *restrict),
  rs_sizeof_multi = sizeof(int *restrict *restrict),
  rs_sizeof_mix = sizeof(int *restrict const),
  rs_alignof_ptr = _Alignof(int *restrict),
  rs_alignof_cptr = _Alignof(const char *restrict),
  rs_alignof_c23 = alignof(int *restrict),
  rs_alignof_c23_cptr = alignof(const char *restrict),
  rs_cast_size = (int)(sizeof(int *restrict) == 8),
  rs_size_eq = sizeof(int *restrict) == sizeof(int *),
  rs_align_eq = alignof(const char *restrict) == alignof(const char *),
  rs_sizeof_base_ip = sizeof(restrict rs_ip),
  rs_sizeof_base_cptr = sizeof(restrict rs_cstr),
  rs_sizeof_base_const = sizeof(const restrict rs_ip),
  rs_alignof_base_ip = _Alignof(restrict rs_ip),
  rs_alignof_c23_base_ip = alignof(restrict rs_ip),
  rs_cast_size_base = (int)(sizeof(restrict rs_ip) == 8),
  rs_size_base_eq = sizeof(restrict rs_ip) == sizeof(rs_ip),
  rs_align_base_eq = alignof(const restrict rs_ip) == alignof(const rs_ip)
};
_Static_assert(sizeof(int *restrict) == sizeof(int *));
_Static_assert(_Alignof(const char *restrict) == _Alignof(const char *));
_Static_assert(alignof(int *restrict) == alignof(int *));
_Static_assert(sizeof(restrict rs_ip) == sizeof(rs_ip));
_Static_assert(_Alignof(const restrict rs_ip) == _Alignof(const rs_ip));
_Static_assert(alignof(restrict rs_cstr) == alignof(rs_cstr));
int r_sizes_probe(void);
'''
    size_plain_h = size_h.replace(" restrict", "")
    size_h_path = TMP / "restrict_sizes.h"
    size_plain_path = TMP / "restrict_sizes_plain.h"
    size_h_path.write_text(size_h)
    size_plain_path.write_text(size_plain_h)
    ps = bindgen(size_h_path, None, binding_id="example.rsize")
    psp = bindgen(size_plain_path, None, binding_id="example.rsize")
    if ps.returncode != 0 or psp.returncode != 0:
        fail("bindgen restrict sizeof/alignof positive", ps, psp)
    if ps.stdout != psp.stdout:
        fail("bindgen restrict sizeof/alignof output differs from plain",
             extra=ps.stdout.decode())
    stext = ps.stdout.decode()
    for name in ("rs_sizeof_ptr", "rs_sizeof_cptr", "rs_sizeof_multi",
                 "rs_sizeof_mix", "rs_alignof_ptr", "rs_alignof_cptr",
                 "rs_alignof_c23", "rs_alignof_c23_cptr",
                 "rs_sizeof_base_ip", "rs_sizeof_base_cptr",
                 "rs_sizeof_base_const", "rs_alignof_base_ip",
                 "rs_alignof_c23_base_ip"):
        if f"(value {name} 8)" not in stext:
            fail(f"bindgen restrict size/align value {name} mismatch",
                 extra=stext)
    for name in ("rs_cast_size", "rs_size_eq", "rs_align_eq",
                 "rs_cast_size_base", "rs_size_base_eq", "rs_align_base_eq"):
        if f"(value {name} 1)" not in stext:
            fail(f"bindgen restrict size/align relation {name} mismatch",
                 extra=stext)
    CHECK_COUNT += 1

    # Real clang-compiled C library using restrict in prototypes and struct
    # fields: dynamic `.so` and static `.a` parity on interpreter and native.
    rdir = TMP / "restrict_lib"
    rdir.mkdir()
    rheader = rdir / "rlib.h"
    rheader.write_text('''#include <stddef.h>
typedef int *r_ip;
typedef const char *r_cstr;
struct r_pair { int x; int y; };
struct r_holder { int *restrict data; int count; };
struct r_base_holder { restrict r_ip data; int count; };
int r_pair_sum(struct r_pair p);
int r_pointer_null(int *restrict p);
int r_holder_count(const struct r_holder *restrict holder);
int r_base_ptr_null(restrict r_ip p);
int r_base_cstr_null(restrict r_cstr s);
int r_base_holder_count(const struct r_base_holder *restrict holder);
int r_restrict_arr_null(int a[restrict 4]);
int r_restrict_const_arr_null(int a[const restrict 4]);
int r_restrict_argv_null(const char *restrict argv[restrict]);
''')
    rsrc = rdir / "rlib.c"
    rsrc.write_text('''#include "rlib.h"
int r_pair_sum(struct r_pair p) { return p.x + p.y; }
int r_pointer_null(int *restrict p) { return p == 0; }
int r_holder_count(const struct r_holder *restrict holder) {
  return holder == 0 ? -1 : holder->count + (holder->data == 0);
}
int r_base_ptr_null(restrict r_ip p) { return p == 0 ? 1 : 0; }
int r_base_cstr_null(restrict r_cstr s) { return s == 0 ? 2 : 0; }
int r_base_holder_count(const struct r_base_holder *restrict holder) {
  return holder == 0 ? -1 : holder->count + (holder->data == 0);
}
int r_restrict_arr_null(int a[restrict 4]) { return a == 0 ? 7 : 0; }
int r_restrict_const_arr_null(int a[const restrict 4]) {
  return a == 0 ? 8 : 0;
}
int r_restrict_argv_null(const char *restrict argv[restrict]) {
  return argv == 0 ? 9 : 0;
}
''')
    # The same forms are valid C99 and C23.
    for std in ("c99", "c23"):
        scc = run([CLANG, f"-std={std}", "-fsyntax-only", "-I", rdir, rsrc])
        if scc.returncode != 0:
            fail(f"clang syntax check restrict library -std={std}", scc)
    rlib_so = rdir / "librlib.so"
    rlib_o = rdir / "rlib.o"
    rlib_a = rdir / "librlib.a"
    cc = run([CLANG, "-std=c99", "-shared", "-fPIC", "-I", rdir, rsrc,
              "-o", rlib_so])
    if cc.returncode != 0:
        fail("compile clang restrict library", cc)
    cc_obj = run([CLANG, "-std=c23", "-c", "-O2", "-fPIC", "-I", rdir,
                  rsrc, "-o", rlib_o])
    if cc_obj.returncode != 0:
        fail("compile clang restrict static object (c23)", cc_obj)
    ar = run([AR, "rcs", rlib_a, rlib_o])
    if ar.returncode != 0:
        fail("archive clang restrict static library", ar)
    rbinding = TMP / "rlib.anlbind"
    pr = bindgen(rheader, rbinding, link_name="rlib",
                 runtime_name=str(rlib_so), binding_id="example.rlib")
    if pr.returncode != 0:
        fail("bindgen clang restrict library header", pr)
    app = TMP / "restrict_app.anl"
    app.write_text('''(anl 1 (module restrict.app)
  (fn main (params) (ret i32) (effects io alloc abort task)
    (println (unsafe (call.extern example.rlib r_pair_sum
      (ffi.make example.rlib r_pair (field x (const i32 20))
        (field y (const i32 22))))))
    (println (unsafe (call.extern example.rlib r_pointer_null
      (ptr.null i32))))
    (println (unsafe (call.extern example.rlib r_holder_count
      (ptr.null i32))))
    (println (unsafe (call.extern example.rlib r_base_ptr_null
      (ptr.null i32))))
    (println (unsafe (call.extern example.rlib r_base_cstr_null
      (ptr.null i32))))
    (println (unsafe (call.extern example.rlib r_base_holder_count
      (ptr.null i32))))
    (println (unsafe (call.extern example.rlib r_restrict_arr_null
      (ptr.null i32))))
    (println (unsafe (call.extern example.rlib r_restrict_const_arr_null
      (ptr.null i32))))
    (println (unsafe (call.extern example.rlib r_restrict_argv_null
      (ptr.null i32))))
    (return (const i32 0))))
''')
    expected = b"42\n1\n-1\n1\n2\n-1\n7\n8\n9\n"
    chk = run([ANLANG, "ffi-check", ABI, rbinding, app])
    if chk.returncode != 0 or b"ffi check ok:" not in chk.stdout:
        fail("ffi-check clang restrict binding", chk)
    ir = run([ANLANG, "ffi-run", ABI, rbinding, app])
    if ir.returncode != 0 or ir.stderr or ir.stdout != expected + b"0\n":
        fail("ffi-run clang restrict binding mismatch", ir,
             extra=f"stdout={ir.stdout!r}")
    ll = TMP / "restrict_app.ll"
    em = run([ANLANG, "ffi-emit-llvm", ABI, rbinding, app, ll])
    if em.returncode != 0 or em.stderr or not ll.exists():
        fail("ffi-emit-llvm clang restrict binding", em)
    exe = TMP / "restrict_app.bin"
    cc = run([CLANG, "-O2", ll, "-o", exe, f"-L{rdir}", "-lrlib",
              f"-Wl,-rpath,{rdir}", "-lm", "-ldl"])
    if cc.returncode != 0 or cc.stderr:
        fail("clang link restrict binding IR", cc)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != 0 or rn.stderr or rn.stdout != expected:
        fail("native restrict binding mismatch",
             extra=f"stdout={rn.stdout!r} expected={expected!r}")
    static_exe = TMP / "restrict_app_static.bin"
    cc_s = run([CLANG, "-O2", ll, rlib_a, "-o", static_exe,
                "-lm", "-ldl"])
    if cc_s.returncode != 0 or cc_s.stderr:
        fail("clang static link restrict binding IR", cc_s)
    rns = subprocess.run([str(static_exe)], cwd=str(ROOT), env=clean_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=60)
    if rns.returncode != 0 or rns.stderr or rns.stdout != expected:
        fail("native static restrict binding mismatch",
             extra=f"stdout={rns.stdout!r} expected={expected!r}")
    CHECK_COUNT += 1


def expect_rejections():
    global NEG_COUNT
    cases = [
        ("struct_incomplete_value",
         "struct missing; void take(struct missing value);",
         "E_UNSUPPORTED", "incomplete struct"),
        ("struct_recursive_value",
         "struct node { struct node next; }; int f(struct node n);",
         "E_UNSUPPORTED", "recursive by-value struct"),
        ("union_recursive_value",
         "union u { union u self; }; int f(union u value);",
         "E_UNSUPPORTED", "recursive by-value union"),
        ("struct_bitfield",
         "struct bits { unsigned a : 3; }; int f(struct bits b);",
         "E_UNSUPPORTED", "bit-fields"),
        ("struct_anonymous_bitfield",
         "struct bits { unsigned : 3; }; int f(struct bits b);",
         "E_UNSUPPORTED", "bit-fields"),
        ("struct_flexible_array",
         "struct flex { int n; int data[]; };",
         "E_UNSUPPORTED", "array types"),
        ("struct_anonymous_nested",
         "struct outer { struct { int x; } in; };",
         "E_UNSUPPORTED", "anonymous struct"),
        ("struct_anonymous_nested_union",
         "struct outer { union { int i; } u; };",
         "E_UNSUPPORTED", "anonymous union"),
        ("struct_anonymous_duplicate_direct",
         "struct outer { int x; union { int x; float f; }; };",
         "E_FFI_ABI", "duplicate field 'x'"),
        ("struct_anonymous_duplicate_nested",
         "struct outer { union { struct { int x; }; int x; }; };",
         "E_FFI_ABI", "duplicate field 'x'"),
        ("struct_anonymous_duplicate_named_after",
         "struct outer { union { int i; float f; }; int i; };",
         "E_FFI_ABI", "duplicate field 'i'"),
        ("struct_anonymous_empty_struct",
         "struct outer { struct { }; };",
         "E_UNSUPPORTED", "empty struct"),
        ("struct_anonymous_empty_union",
         "struct outer { union { }; };",
         "E_UNSUPPORTED", "empty union"),
        ("struct_anonymous_bitfield_member",
         "struct outer { union { unsigned a : 3; }; };",
         "E_UNSUPPORTED", "bit-fields"),
        ("struct_anonymous_unnamed_bitfield",
         "struct outer { struct { unsigned : 3; }; };",
         "E_UNSUPPORTED", "bit-fields"),
        ("struct_anonymous_flexible_array",
         "struct outer { struct { int n; int data[]; }; };",
         "E_UNSUPPORTED", "array types"),
        ("struct_anonymous_void_field",
         "struct outer { struct { void x; }; };",
         "E_TYPE_INVALID", "void is only allowed"),
        ("struct_anonymous_function_field",
         "struct outer { struct { int run(int); }; };",
         "E_UNSUPPORTED", "function-type fields"),
        ("struct_anonymous_storage",
         "struct outer { static struct { int x; }; };",
         "E_UNSUPPORTED", "storage or function specifier"),
        ("struct_anonymous_qualifier",
         "struct outer { volatile struct { int x; }; };",
         "E_UNSUPPORTED", "qualifier 'volatile'"),
        ("struct_anonymous_tagged_bare_struct",
         "struct s { struct inner { int x; }; }; int f(struct s v);",
         "FORMAT", "expected field name"),
        ("struct_anonymous_tagged_bare_union",
         "struct s { union inner { int x; }; }; int f(struct s v);",
         "FORMAT", "expected field name"),
        ("struct_empty",
         "struct empty { }; int f(struct empty e);",
         "E_UNSUPPORTED", "empty struct"),
        ("union_empty",
         "union empty { };",
         "E_UNSUPPORTED", "empty union"),
        ("struct_duplicate_field",
         "struct dup { int x; int x; };",
         "E_FFI_ABI", "duplicate field"),
        ("struct_upper_tag",
         "struct Point { int x; };",
         "E_FFI_ABI", "lowercase identifier"),
        ("struct_upper_field",
         "struct point { int X; };",
         "E_FFI_ABI", "lowercase identifier"),
        ("struct_unterminated",
         "struct s { int x;",
         "FORMAT", "unterminated struct definition"),
        ("struct_missing_field_semicolon",
         "struct s { int x };",
         "FORMAT", "expected ',' or ';' after field declaration"),
        ("typedef_void",
         "typedef void V;",
         "E_UNSUPPORTED", "typedef of void"),
        ("typedef_unknown",
         "typedef missing_t my_t;",
         "E_UNSUPPORTED", "unsupported or undeclared C type"),
        ("typedef_duplicate",
         "typedef int my_t; typedef int my_t; int f(my_t x);",
         "E_FFI_ABI", "duplicate typedef"),
        ("typedef_anonymous_pointer",
         "typedef struct { int x; } *sp;",
         "E_UNSUPPORTED", "must name the type directly"),
        ("enum_duplicate",
         "enum e { a, a };",
         "E_FFI_ABI", "duplicate enum constant"),
        ("enum_duplicate_across",
         "enum e { a }; enum f { a };",
         "E_FFI_ABI", "duplicate enum constant"),
        ("enum_out_of_range",
         "enum e { a = 2147483648 };",
         "E_TYPE_INVALID", "out of range"),
        ("enum_next_out_of_range",
         "enum e { a = 2147483647, b };",
         "E_TYPE_INVALID", "out of range"),
        ("enum_unsigned_negative",
         "enum e : unsigned int { a = -1 };",
         "E_TYPE_INVALID", "out of range"),
        ("enum_narrow_out_of_range",
         "enum e : unsigned char { a = 256 };",
         "E_TYPE_INVALID", "out of range"),
        ("enum_non_integer_underlying",
         "enum e : float { a };",
         "E_UNSUPPORTED", "integer scalar"),
        ("enum_bool_underlying",
         "enum e : _Bool { a };",
         "E_UNSUPPORTED", "integer scalar"),
        ("enum_empty",
         "enum e { };",
         "E_UNSUPPORTED", "empty enum"),
        ("enum_missing_value",
         "enum e { a = };",
         "FORMAT", "expected integer constant expression"),
        ("enum_missing_comma",
         "enum e { a b };",
         "FORMAT", "expected ',' or '}'"),
        ("enum_upper_constant",
         "enum e { RED };",
         "E_FFI_ABI", "lowercase identifier"),
        ("enum_div_by_zero",
         "enum e { a = 1 / 0 };",
         "E_TYPE_INVALID", "division by zero"),
        ("enum_mod_by_zero",
         "enum e { a = 1 % 0 };",
         "E_TYPE_INVALID", "modulo by zero"),
        ("enum_signed_div_overflow",
         "enum e { a = (-9223372036854775807 - 1) / -1 };",
         "E_TYPE_INVALID", "integer division overflow"),
        ("enum_shift_out_of_range",
         "enum e { a = 1 << 64 };",
         "E_TYPE_INVALID", "shift count is out of range"),
        ("enum_shift_negative_count",
         "enum e { a = 1 << -1 };",
         "E_TYPE_INVALID", "shift count is out of range"),
        ("enum_left_shift_negative",
         "enum e { a = (-1) << 1 };",
         "E_TYPE_INVALID", "left shift of a negative value"),
        ("enum_unknown_constant",
         "enum e { a = missing + 1 };",
         "E_TYPE_INVALID", "unknown enum constant"),
        ("enum_forward_reference",
         "enum e { a = b, b = 1 };",
         "E_TYPE_INVALID", "unknown enum constant"),
        ("enum_self_reference",
         "enum e { a = a + 1 };",
         "E_TYPE_INVALID", "unknown enum constant"),
        ("sizeof_void",
         "enum e { a = sizeof(void) };",
         "E_TYPE_INVALID", "invalid application of sizeof to void type"),
        ("sizeof_incomplete_struct",
         "struct missing; enum e { a = sizeof(struct missing) };",
         "E_UNSUPPORTED", "incomplete struct 'missing' cannot be used with sizeof"),
        ("sizeof_typedef_incomplete",
         "struct missing; typedef struct missing missing_t; "
         "enum e { a = sizeof(missing_t) };",
         "E_UNSUPPORTED", "incomplete struct 'missing' cannot be used with sizeof"),
        ("sizeof_unknown_struct",
         "enum e { a = sizeof(struct ghost) };",
         "E_TYPE_INVALID", "unknown struct 'ghost' in sizeof"),
        ("sizeof_unknown_union",
         "enum e { a = sizeof(union ghost) };",
         "E_TYPE_INVALID", "unknown union 'ghost' in sizeof"),
        ("sizeof_unknown_enum",
         "enum e { a = sizeof(enum ghost) };",
         "E_TYPE_INVALID", "unknown enum 'ghost' in sizeof"),
        ("sizeof_unknown_type",
         "enum e { a = sizeof(unknown_t) };",
         "E_UNSUPPORTED", "sizeof of expressions is not supported"),
        ("sizeof_expr_ident",
         "enum e { x = 1, a = sizeof(x) };",
         "E_UNSUPPORTED", "sizeof of expressions is not supported"),
        ("sizeof_expr_number",
         "enum e { a = sizeof(1) };",
         "E_UNSUPPORTED", "sizeof of expressions is not supported"),
        ("sizeof_expr_arith",
         "enum e { a = sizeof(1 + 2) };",
         "E_UNSUPPORTED", "sizeof of expressions is not supported"),
        ("sizeof_expr_enum_constant",
         "enum f { x = 1 }; enum e { a = sizeof(x) };",
         "E_UNSUPPORTED", "sizeof of expressions is not supported"),
        ("sizeof_function_type",
         "enum e { a = sizeof(int(void)) };",
         "E_UNSUPPORTED", "unsupported sizeof type form"),
        ("sizeof_function_pointer",
         "enum e { a = sizeof(int (*)(void)) };",
         "E_UNSUPPORTED", "unsupported sizeof type form"),
        ("sizeof_pointer_to_array",
         "enum e { a = sizeof(int (*)[3]) };",
         "E_UNSUPPORTED", "unsupported sizeof type form"),
        ("sizeof_typedef_function_pointer",
         "typedef int (*cb_t)(int); enum e { a = sizeof(cb_t) };",
         "E_UNSUPPORTED", "unsupported sizeof type form"),
        ("sizeof_zero_array",
         "enum e { a = sizeof(int[0]) };",
         "E_UNSUPPORTED", "zero-length array types"),
        ("sizeof_negative_array",
         "enum e { a = sizeof(int[-1]) };",
         "E_UNSUPPORTED", "positive integer constant"),
        ("sizeof_incomplete_array",
         "enum e { a = sizeof(int[]) };",
         "E_UNSUPPORTED", "incomplete array type"),
        ("sizeof_size_overflow",
         "enum e { a = sizeof(int[4611686018427387904]"
         "[4611686018427387904]) };",
         "E_TYPE_INVALID", "sizeof type size overflows"),
        ("sizeof_empty",
         "enum e { a = sizeof() };",
         "FORMAT", "expected type name inside sizeof"),
        ("sizeof_missing_close_paren",
         "enum e { a = sizeof(int };",
         "FORMAT", "expected ')' after sizeof type name"),
        ("sizeof_no_parens",
         "enum e { a = sizeof int };",
         "E_UNSUPPORTED", "requires a parenthesized type name"),
        ("sizeof_no_parens_ident",
         "enum e { x = 1, a = sizeof x };",
         "E_UNSUPPORTED", "requires a parenthesized type name"),
        ("sizeof_trailing_operator",
         "enum e { a = sizeof(int) + };",
         "FORMAT", "expected integer constant expression"),
        ("sizeof_restrict_qualifier",
         "enum e { a = sizeof(restrict int) };",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("sizeof_restrict_int_pointer",
         "enum e { a = sizeof(restrict int *) };",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("sizeof_array_restrict_qualifier",
         "enum e { a = sizeof(int[restrict 4]) };",
         "E_UNSUPPORTED",
         "array qualifier 'restrict' is not supported by bindgen"),
        ("sizeof_long_double",
         "enum e { a = sizeof(long double) };",
         "E_UNSUPPORTED", "long double is not supported"),
        ("sizeof_invalid_scalar_combo",
         "enum e { a = sizeof(int char) };",
         "E_TYPE_INVALID", "invalid C type specifier combination"),
        ("alignof_expr_ident",
         "enum e { x = 1, a = _Alignof(x) };",
         "E_UNSUPPORTED", "_Alignof of expressions is not supported"),
        ("alignof_expr_number",
         "enum e { a = _Alignof(1) };",
         "E_UNSUPPORTED", "_Alignof of expressions is not supported"),
        ("alignof_expr_arith",
         "enum e { a = _Alignof(1 + 2) };",
         "E_UNSUPPORTED", "_Alignof of expressions is not supported"),
        ("alignof_expr_enum_constant",
         "enum f { x = 1 }; enum e { a = _Alignof(x) };",
         "E_UNSUPPORTED", "_Alignof of expressions is not supported"),
        ("alignof_no_parens",
         "enum e { a = _Alignof int };",
         "E_UNSUPPORTED", "requires a parenthesized type name"),
        ("alignof_no_parens_ident",
         "enum e { x = 1, a = _Alignof x };",
         "E_UNSUPPORTED", "requires a parenthesized type name"),
        ("alignof_empty",
         "enum e { a = _Alignof() };",
         "FORMAT", "expected type name inside _Alignof"),
        ("alignof_missing_close_paren",
         "enum e { a = _Alignof(int };",
         "FORMAT", "expected ')' after _Alignof type name"),
        ("alignof_trailing_operator",
         "enum e { a = _Alignof(int) + };",
         "FORMAT", "expected integer constant expression"),
        ("alignof_trailing_tokens",
         "enum e { a = _Alignof(int) 3 };",
         "FORMAT", "expected ',' or '}'"),
        ("alignof_void",
         "enum e { a = _Alignof(void) };",
         "E_TYPE_INVALID", "invalid application of _Alignof to void type"),
        ("alignof_incomplete_struct",
         "struct missing; enum e { a = _Alignof(struct missing) };",
         "E_UNSUPPORTED",
         "incomplete struct 'missing' cannot be used with _Alignof"),
        ("alignof_typedef_incomplete",
         "struct missing; typedef struct missing missing_t; "
         "enum e { a = _Alignof(missing_t) };",
         "E_UNSUPPORTED",
         "incomplete struct 'missing' cannot be used with _Alignof"),
        ("alignof_unknown_struct",
         "enum e { a = _Alignof(struct ghost) };",
         "E_TYPE_INVALID", "unknown struct 'ghost' in _Alignof"),
        ("alignof_unknown_union",
         "enum e { a = _Alignof(union ghost) };",
         "E_TYPE_INVALID", "unknown union 'ghost' in _Alignof"),
        ("alignof_unknown_enum",
         "enum e { a = _Alignof(enum ghost) };",
         "E_TYPE_INVALID", "unknown enum 'ghost' in _Alignof"),
        ("alignof_unknown_type",
         "enum e { a = _Alignof(unknown_t) };",
         "E_UNSUPPORTED", "_Alignof of expressions is not supported"),
        ("alignof_tag_kind_mismatch",
         "struct s { int x; }; enum e { a = _Alignof(union s) };",
         "E_TYPE_INVALID", "tag 's' is not a union in _Alignof"),
        ("alignof_function_type",
         "enum e { a = _Alignof(int(void)) };",
         "E_UNSUPPORTED", "unsupported _Alignof type form"),
        ("alignof_function_pointer",
         "enum e { a = _Alignof(int (*)(void)) };",
         "E_UNSUPPORTED", "unsupported _Alignof type form"),
        ("alignof_pointer_to_array",
         "enum e { a = _Alignof(int (*)[3]) };",
         "E_UNSUPPORTED", "unsupported _Alignof type form"),
        ("alignof_typedef_function_pointer",
         "typedef int (*cb_t)(int); enum e { a = _Alignof(cb_t) };",
         "E_UNSUPPORTED", "unsupported _Alignof type form"),
        ("alignof_restrict_qualifier",
         "enum e { a = _Alignof(restrict int) };",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("alignof_restrict_int_pointer",
         "enum e { a = _Alignof(restrict int *) };",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("alignof_array_restrict_qualifier",
         "enum e { a = _Alignof(int[restrict 4]) };",
         "E_UNSUPPORTED",
         "array qualifier 'restrict' is not supported by bindgen"),
        ("alignof_long_double",
         "enum e { a = _Alignof(long double) };",
         "E_UNSUPPORTED", "long double is not supported"),
        ("alignof_invalid_scalar_combo",
         "enum e { a = _Alignof(int char) };",
         "E_TYPE_INVALID", "invalid C type specifier combination"),
        ("alignof_zero_array",
         "enum e { a = _Alignof(int[0]) };",
         "E_UNSUPPORTED", "zero-length array types are not supported"),
        ("alignof_negative_array",
         "enum e { a = _Alignof(int[-1]) };",
         "E_UNSUPPORTED",
         "array length must be a positive integer constant in bindgen"),
        ("alignof_incomplete_array",
         "enum e { a = _Alignof(int[]) };",
         "E_UNSUPPORTED",
         "incomplete array type cannot be used with _Alignof"),
        ("alignof_overflow_array",
         "enum e { a = _Alignof(int[4611686018427387904]) };",
         "E_TYPE_INVALID", "_Alignof type size overflows"),
        ("alignof_c23_expr_ident",
         "enum e { x = 1, a = alignof(x) };",
         "E_UNSUPPORTED", "alignof of expressions is not supported"),
        ("alignof_c23_expr_number",
         "enum e { a = alignof(1) };",
         "E_UNSUPPORTED", "alignof of expressions is not supported"),
        ("alignof_c23_expr_arith",
         "enum e { a = alignof(1 + 2) };",
         "E_UNSUPPORTED", "alignof of expressions is not supported"),
        ("alignof_c23_expr_enum_constant",
         "enum f { x = 1 }; enum e { a = alignof(x) };",
         "E_UNSUPPORTED", "alignof of expressions is not supported"),
        ("alignof_c23_no_parens",
         "enum e { a = alignof int };",
         "E_UNSUPPORTED", "alignof requires a parenthesized type name"),
        ("alignof_c23_no_parens_ident",
         "enum e { x = 1, a = alignof x };",
         "E_UNSUPPORTED", "alignof requires a parenthesized type name"),
        ("alignof_c23_empty",
         "enum e { a = alignof() };",
         "FORMAT", "expected type name inside alignof"),
        ("alignof_c23_missing_close_paren",
         "enum e { a = alignof(int };",
         "FORMAT", "expected ')' after alignof type name"),
        ("alignof_c23_trailing_operator",
         "enum e { a = alignof(int) + };",
         "FORMAT", "expected integer constant expression"),
        ("alignof_c23_trailing_tokens",
         "enum e { a = alignof(int) 3 };",
         "FORMAT", "expected ',' or '}'"),
        ("alignof_c23_void",
         "enum e { a = alignof(void) };",
         "E_TYPE_INVALID", "invalid application of alignof to void type"),
        ("alignof_c23_incomplete_struct",
         "struct missing; enum e { a = alignof(struct missing) };",
         "E_UNSUPPORTED",
         "incomplete struct 'missing' cannot be used with alignof"),
        ("alignof_c23_typedef_incomplete",
         "struct missing; typedef struct missing missing_t; "
         "enum e { a = alignof(missing_t) };",
         "E_UNSUPPORTED",
         "incomplete struct 'missing' cannot be used with alignof"),
        ("alignof_c23_opaque_struct",
         "struct opaque; enum e { a = alignof(struct opaque) };",
         "E_UNSUPPORTED",
         "incomplete struct 'opaque' cannot be used with alignof"),
        ("alignof_c23_unknown_struct",
         "enum e { a = alignof(struct ghost) };",
         "E_TYPE_INVALID", "unknown struct 'ghost' in alignof"),
        ("alignof_c23_unknown_union",
         "enum e { a = alignof(union ghost) };",
         "E_TYPE_INVALID", "unknown union 'ghost' in alignof"),
        ("alignof_c23_unknown_enum",
         "enum e { a = alignof(enum ghost) };",
         "E_TYPE_INVALID", "unknown enum 'ghost' in alignof"),
        ("alignof_c23_unknown_type",
         "enum e { a = alignof(unknown_t) };",
         "E_UNSUPPORTED", "alignof of expressions is not supported"),
        ("alignof_c23_tag_kind_mismatch",
         "struct s { int x; }; enum e { a = alignof(union s) };",
         "E_TYPE_INVALID", "tag 's' is not a union in alignof"),
        ("alignof_c23_function_type",
         "enum e { a = alignof(int(void)) };",
         "E_UNSUPPORTED", "unsupported alignof type form"),
        ("alignof_c23_function_pointer",
         "enum e { a = alignof(int (*)(void)) };",
         "E_UNSUPPORTED", "unsupported alignof type form"),
        ("alignof_c23_pointer_to_array",
         "enum e { a = alignof(int (*)[3]) };",
         "E_UNSUPPORTED", "unsupported alignof type form"),
        ("alignof_c23_typedef_function_pointer",
         "typedef int (*cb_t)(int); enum e { a = alignof(cb_t) };",
         "E_UNSUPPORTED", "unsupported alignof type form"),
        ("alignof_c23_restrict_qualifier",
         "enum e { a = alignof(restrict int) };",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("alignof_c23_restrict_int_pointer",
         "enum e { a = alignof(restrict int *) };",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("alignof_c23_array_restrict_qualifier",
         "enum e { a = alignof(int[restrict 4]) };",
         "E_UNSUPPORTED",
         "array qualifier 'restrict' is not supported by bindgen"),
        ("alignof_c23_long_double",
         "enum e { a = alignof(long double) };",
         "E_UNSUPPORTED", "long double is not supported"),
        ("alignof_c23_invalid_scalar_combo",
         "enum e { a = alignof(int char) };",
         "E_TYPE_INVALID", "invalid C type specifier combination"),
        ("alignof_c23_zero_array",
         "enum e { a = alignof(int[0]) };",
         "E_UNSUPPORTED", "zero-length array types are not supported"),
        ("alignof_c23_negative_array",
         "enum e { a = alignof(int[-1]) };",
         "E_UNSUPPORTED",
         "array length must be a positive integer constant in bindgen"),
        ("alignof_c23_incomplete_array",
         "enum e { a = alignof(int[]) };",
         "E_UNSUPPORTED",
         "incomplete array type cannot be used with alignof"),
        ("alignof_c23_overflow_array",
         "enum e { a = alignof(int[4611686018427387904]) };",
         "E_TYPE_INVALID", "alignof type size overflows"),
        ("alignof_c23_unknown_ident_prefix",
         "enum e { a = alignof_foo };",
         "E_TYPE_INVALID",
         "unknown enum constant 'alignof_foo' in constant expression"),
        ("static_assert_alignof_c23_mismatch",
         "_Static_assert(alignof(int) == 8, \"bad align\");",
         "E_TYPE_INVALID",
         "static assertion failed in bindgen constant expression: "
         "bad align"),
        ("cond_elif_sizeof",
         "#if 0\n#elif sizeof(int) == 4\n#endif\nint f(void);",
         "E_UNSUPPORTED", "sizeof is not supported"),
        ("enum_assignment_expr",
         "enum e { a = 1 }; enum f { b = a = 2 };",
         "FORMAT", "expected ',' or '}'"),
        ("enum_comma_expr",
         "enum e { a = (1, 2) };",
         "FORMAT", "expected ')' in constant expression"),
        ("enum_float_expr",
         "enum e { a = 1.5 };",
         "E_UNSUPPORTED", "floating-point literals are not supported"),
        ("enum_float_exponent_expr",
         "enum e { a = 1e5 };",
         "E_UNSUPPORTED", "floating-point literals are not supported"),
        ("enum_string_expr",
         "enum e { a = \"x\" };",
         "E_UNSUPPORTED", "string literals are not supported"),
        ("enum_multichar_literal",
         "enum e { a = 'ab' };",
         "E_UNSUPPORTED", "multi-character character literal"),
        ("enum_deep_nesting",
         "enum e { a = " + "(" * 80 + "1" + ")" * 80 + " };",
         "FORMAT", "nesting exceeds limit"),
        ("enum_missing_ternary_colon",
         "enum e { a = 1 ? 2 };",
         "FORMAT", "expected ':' in conditional constant expression"),
        ("enum_expr_missing_operand",
         "enum e { a = 1 + };",
         "FORMAT", "expected integer constant expression"),
        ("enum_expr_double_operator",
         "enum e { a = 1 + * 2 };",
         "FORMAT", "expected integer constant expression"),
        ("enum_expr_invalid_literal",
         "enum e { a = 1abc };",
         "E_TYPE_INVALID", "invalid integer literal"),
        ("enum_unterminated",
         "enum e { a,",
         "FORMAT", "unterminated enum definition"),
        ("callback_plain", "int apply(int cb(int), int x);",
         "E_UNSUPPORTED", "callback"),
        ("callback_variadic_typedef",
         "typedef int (*cb)(int, ...);",
         "E_UNSUPPORTED", "variadic callbacks"),
        ("callback_variadic_param",
         "int apply(int (*cb)(int, ...), int x);",
         "E_UNSUPPORTED", "variadic callbacks"),
        ("callback_nested_param",
         "int apply(int (*cb)(int (*inner)(int)), int x);",
         "E_UNSUPPORTED", "nested function pointer"),
        ("callback_nested_return",
         "typedef int (*inner)(int);\ntypedef inner (*outer)(int);\n"
         "int apply(outer cb);",
         "E_UNSUPPORTED", "nested function pointer"),
        ("callback_pointer_to_function_pointer",
         "typedef int (**cb)(int);",
         "E_UNSUPPORTED", "pointer-to-pointer function pointer"),
        ("callback_typedef_pointer",
         "typedef int (*cb)(int);\nint apply(cb *p, int x);",
         "E_UNSUPPORTED", "pointer-to-pointer function pointer"),
        ("callback_aggregate_param",
         "struct point { int x; };\ntypedef int (*cb)(struct point);\n"
         "int apply(cb c);",
         "E_UNSUPPORTED", "aggregate parameters"),
        ("callback_aggregate_return",
         "struct point { int x; };\n"
         "typedef struct point (*cb)(int);\nint apply(cb c);",
         "E_UNSUPPORTED", "aggregate return"),
        ("callback_bitfield_struct",
         "struct bits { unsigned a : 3; };\n"
         "int apply(int (*cb)(struct bits), int x);",
         "E_UNSUPPORTED", "bit-fields"),
        ("callback_too_many_params",
         "int apply(int (*cb)(int, int, int, int, int, int, int), int x);",
         "E_UNSUPPORTED", "more than 6 parameters"),
        ("callback_float_too_many",
         "double apply(double (*cb)(double, double, double, double), "
         "double x);",
         "E_UNSUPPORTED", "more than 3 parameters"),
        ("callback_long_double",
         "int apply(int (*cb)(long double), int x);",
         "E_UNSUPPORTED", "long double"),
        ("callback_void_param",
         "int apply(int (*cb)(void x), int x);",
         "E_TYPE_INVALID", "void is only allowed"),
        ("callback_duplicate_typedef",
         "typedef int (*cb)(int); typedef double (*cb)(double);\n"
         "int apply(cb c);",
         "E_FFI_ABI", "duplicate typedef"),
        ("callback_uppercase_name",
         "typedef int (*CB)(int); int apply(CB c);",
         "E_FFI_ABI", "lowercase identifier"),
        ("callback_typedef_return",
         "typedef int (*cb)(int); cb get_cb(void);",
         "E_UNSUPPORTED", "function pointer"),
        ("fnptr_return", "int (*get_cb(void))(int);",
         "E_UNSUPPORTED", "function pointer"),
        ("fnptr_variadic_return", "int (*get_cb(void))(int, ...);",
         "E_UNSUPPORTED", "function pointer"),
        ("callback_syntax_missing_params",
         "typedef int (*cb);",
         "FORMAT", "expected '(' after function pointer declarator"),
        ("callback_syntax_missing_close",
         "typedef int (*cb)(int, int x;",
         "FORMAT", "expected ',' or ')' in callback parameter list"),
        ("variadic_not_last", "int f(int a, ..., int b);",
         "FORMAT", "'...' must be the final parameter"),
        ("variadic_repeated", "int f(int a, ..., ...);",
         "FORMAT", "'...' must be the final parameter"),
        ("variadic_leading_comma", "int f(..., int a);",
         "FORMAT", "'...' must be the final parameter"),
        ("variadic_trailing_comma", "int f(...,);",
         "FORMAT", "'...' must be the final parameter"),
        ("variadic_missing_comma", "int f(int a ...);",
         "FORMAT", "expected ',' or ')' in parameter list"),
        ("variadic_void_param", "int f(void, ...);",
         "E_TYPE_INVALID", "void is only allowed"),
        ("variadic_definition",
         "int f(int n, ...) { return n; }",
         "E_UNSUPPORTED", "function definitions"),
        ("variadic_struct_field", "struct s { int x; ...; };",
         "FORMAT", "expected a C type"),
        ("variadic_typedef", "typedef int ...;",
         "FORMAT", "expected typedef name"),
        ("variadic_global", "extern int ...;",
         "FORMAT", "expected global variable name"),
        ("array_param_static", "int sum_arr(int a[static 4]);",
         "E_UNSUPPORTED", "array"),
        ("function_definition", "int add(int a, int b) { return a + b; }",
         "E_UNSUPPORTED", "function definitions"),
        ("long_double", "long double f(long double x);",
         "E_UNSUPPORTED", "long double"),
        ("static_inline", "static inline int f(int x);",
         "E_UNSUPPORTED", "static/inline"),
        ("static_global", "static int hidden_g;",
         "E_UNSUPPORTED", "static/inline"),
        ("initialized_global", "int g = 1;",
         "E_UNSUPPORTED", "initialized global variable"),
        ("initialized_extern_global", "extern int g = 1;",
         "E_UNSUPPORTED", "initialized global variable"),
        ("initialized_global_brace", "int g = { 1 };",
         "E_UNSUPPORTED", "initialized global variable"),
        ("array_global", "extern int arr[4];",
         "E_UNSUPPORTED", "array global variables"),
        ("array_typedef_global",
         "typedef int arr4[4]; extern arr4 arr;",
         "E_UNSUPPORTED", "array global variables"),
        ("unspecified_array_global", "extern int data[];",
         "E_UNSUPPORTED", "unspecified-length array types"),
        ("void_global", "extern void g;",
         "E_TYPE_INVALID", "void is only allowed"),
        ("opaque_global",
         "struct hidden; extern struct hidden g;",
         "E_UNSUPPORTED", "incomplete struct"),
        ("opaque_enum_global",
         "enum hidden_state; extern enum hidden_state g;",
         "E_UNSUPPORTED", "incomplete enum"),
        ("function_pointer_global", "extern int (*cb)(int);",
         "E_UNSUPPORTED", "function pointer global variables"),
        ("typedef_function_pointer_global",
         "typedef int (*cb)(int); extern cb cb_global;",
         "E_UNSUPPORTED", "function pointer global variables"),
        ("duplicate_global",
         "extern int g; extern int g;",
         "E_FFI_ABI", "duplicate global declaration"),
        ("duplicate_global_multiple_declarator",
         "extern int g, g;",
         "E_FFI_ABI", "duplicate global declaration"),
        ("global_then_function_collision",
         "extern int clash; int clash(void);",
         "E_FFI_ABI", "function symbol collides with global symbol"),
        ("function_then_global_collision",
         "int clash(void); extern int clash;",
         "E_FFI_ABI", "global symbol collides with function symbol"),
        ("uppercase_global", "extern int GlobalValue;",
         "E_FFI_ABI", "lowercase identifier"),
        ("global_missing_name", "extern int ;",
         "FORMAT", "expected global variable name"),
        ("global_trailing_comma", "extern int a, ;",
         "FORMAT", "expected global variable declarator after ','"),
        ("global_missing_semicolon", "extern int g",
         "FORMAT", "expected ';' after global variable declaration"),
        ("global_trailing_junk", "extern int g int",
         "FORMAT", "expected ',' or ';' after global variable declaration"),
        ("global_mixed_function",
         "extern int a, f(void);",
         "E_UNSUPPORTED", "mixing function and variable declarators"),
        ("global_volatile", "extern volatile int g;",
         "E_UNSUPPORTED", "volatile"),
        ("global_atomic", "extern _Atomic int g;",
         "E_UNSUPPORTED", "_Atomic"),
        ("volatile_type", "int f(volatile int x);",
         "E_UNSUPPORTED", "volatile"),
        ("volatile_pointer_qualifier", "int f(int *volatile p);",
         "E_UNSUPPORTED", "pointer qualifier 'volatile' is not supported"),
        ("restrict_plus_volatile_pointer_qualifier",
         "int f(int *restrict volatile p);",
         "E_UNSUPPORTED", "pointer qualifier 'volatile' is not supported"),
        ("atomic_type", "int f(_Atomic int x);",
         "E_UNSUPPORTED", "_Atomic"),
        ("restrict_variable", "restrict int x;",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("restrict_struct_field",
         "struct r { restrict int x; }; int f(struct r v);",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("restrict_param", "int f(restrict int x);",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("restrict_typedef", "typedef restrict int rint;",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("restrict_struct_tag",
         "struct r { int x; }; restrict struct r g;",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("restrict_variable_after_type", "int restrict *p;",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("restrict_leading_int_pointer", "restrict int *p;",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("restrict_leading_struct_pointer",
         "struct r { int x; }; restrict struct r *p;",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("restrict_nonpointer_typedef",
         "typedef int myint; restrict myint x;",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("restrict_function_pointer_typedef",
         "typedef int (*fpcb)(int); restrict fpcb f;",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("restrict_array_field_qualifier",
         "struct r { int a[restrict 4]; }; int f(struct r v);",
         "E_UNSUPPORTED",
         "array qualifier 'restrict' is not supported by bindgen"),
        ("restrict_array_typedef_qualifier",
         "typedef int a[restrict 4];",
         "E_UNSUPPORTED",
         "array qualifier 'restrict' is not supported by bindgen"),
        ("restrict_array_global_qualifier",
         "extern int a[restrict 4];",
         "E_UNSUPPORTED",
         "array qualifier 'restrict' is not supported by bindgen"),
        ("restrict_array_field_const_qualifier",
         "struct r { int a[const restrict 4]; }; int f(struct r v);",
         "E_UNSUPPORTED",
         "array qualifier 'const' is not supported by bindgen"),
        ("restrict_array_param_static_mixed",
         "void f(int a[restrict static 4]);",
         "E_UNSUPPORTED",
         "array types with 'static' are not supported by bindgen"),
        ("uppercase_symbol", "int Add(int a);",
         "E_FFI_ABI", "lowercase identifier"),
        ("duplicate_symbol", "int add(int a); int add(int b);",
         "E_FFI_ABI", "duplicate function"),
        ("empty_header", "/* nothing here */",
         "E_FFI_ABI", "no functions"),
        ("unterminated_comment", "/* broken",
         "FORMAT", "unterminated C comment"),
        ("struct_zero_length_array",
         "struct zero { int data[0]; }; int f(struct zero z);",
         "E_UNSUPPORTED", "zero-length array"),
        ("struct_negative_array",
         "struct neg { int data[-1]; }; int f(struct neg n);",
         "E_UNSUPPORTED", "positive integer constant"),
        ("struct_nonliteral_array",
         "struct many { int data[N]; }; int f(struct many m);",
         "E_TYPE_INVALID", "unknown enum constant"),
        ("array_expr_div_by_zero",
         "struct expr { int data[1 / 0]; }; int f(struct expr e);",
         "E_TYPE_INVALID", "division by zero"),
        ("array_expr_syntax_error",
         "struct expr { int data[1 + ]; }; int f(struct expr e);",
         "FORMAT", "expected integer constant expression"),
        ("array_expr_zero_length",
         "struct expr { int data[2 - 2]; }; int f(struct expr e);",
         "E_UNSUPPORTED", "zero-length array"),
        ("array_expr_negative_length",
         "struct expr { int data[1 - 2]; }; int f(struct expr e);",
         "E_UNSUPPORTED", "positive integer constant"),
        ("macro_function_like_const_expr",
         "#define FN(x) ((x) + 1)\nenum e { a = FN(2) };",
         "E_UNSUPPORTED",
         "function-like macro 'FN' is not supported in bindgen constant "
         "expressions"),
        ("macro_function_like_array_length",
         "#define FN(x) ((x) + 1)\nstruct s { int data[FN(2)]; }; "
         "int f(struct s x);",
         "E_UNSUPPORTED",
         "function-like macro 'FN' is not supported in bindgen constant "
         "expressions"),
        ("macro_function_like_macro_body",
         "#define FN(x) ((x) + 1)\n#define M (FN + 1)\n"
         "enum e { a = M };",
         "E_UNSUPPORTED",
         "function-like macro 'FN' is not supported in bindgen constant "
         "expressions"),
        ("macro_object_then_function_like_const_expr",
         "#define X 1\n#define X(a) ((a) + 1)\nenum e { a = X };",
         "E_UNSUPPORTED",
         "function-like macro 'X' is not supported in bindgen constant "
         "expressions"),
        ("macro_empty_name",
         "#define\nenum e { a = 1 };",
         "FORMAT", "malformed #define directive: expected macro name"),
        ("macro_invalid_name",
         "#define 1X 2\nenum e { a = 1 };",
         "FORMAT", "malformed #define directive: invalid macro name"),
        ("macro_empty_body_used",
         "#define EMPTY\nenum e { a = EMPTY };",
         "E_TYPE_INVALID", "macro 'EMPTY' has no value in constant expression"),
        ("macro_comment_only_body_used",
         "#define EMPTY /* nothing */\nenum e { a = EMPTY };",
         "E_TYPE_INVALID", "macro 'EMPTY' has no value in constant expression"),
        ("macro_missing_body_whitespace",
         "#define X+1 2\nenum e { a = 1 };",
         "FORMAT", "malformed #define directive: expected macro body"),
        ("macro_differing_redefinition",
         "#define X 1\n#define X 2\nenum e { a = X };",
         "FORMAT", "differing redefinition of macro 'X'"),
        ("macro_self_reference",
         "#define SELF (SELF + 1)\nenum e { a = SELF };",
         "E_TYPE_INVALID", "macro expansion depth exceeds limit of 32"),
        ("macro_mutual_cycle",
         "#define A B\n#define B A\nenum e { a = A };",
         "E_TYPE_INVALID", "macro expansion depth exceeds limit of 32"),
        ("macro_forward_reference",
         "enum e { a = LATE };\n#define LATE 3\nint f(void);",
         "E_TYPE_INVALID", "unknown enum constant 'LATE'"),
        ("macro_after_undef",
         "#define GONE 3\n#undef GONE\nenum e { a = GONE };",
         "E_TYPE_INVALID", "unknown enum constant 'GONE'"),
        ("macro_undef_missing_name",
         "#define X 1\n#undef\nenum e { a = X };",
         "FORMAT", "malformed #undef directive: expected macro name"),
        ("macro_undef_trailing_tokens",
         "#define X 1\n#undef X extra\nenum e { a = X };",
         "FORMAT", "malformed #undef directive: unexpected tokens"),
        ("macro_body_float",
         "#define M 1.5\nenum e { a = M };",
         "E_UNSUPPORTED", "floating-point literals are not supported"),
        ("macro_body_string",
         "#define M \"a//b\"\nenum e { a = M };",
         "E_UNSUPPORTED", "string literals are not supported"),
        ("macro_body_assignment",
         "#define M (1 = 2)\nenum e { a = M };",
         "FORMAT", "expected ')' in constant expression"),
        ("macro_body_comma",
         "#define M (1, 2)\nenum e { a = M };",
         "FORMAT", "expected ')' in constant expression"),
        ("macro_type_name",
         "#define MYTYPE int\nMYTYPE f(void);",
         "E_UNSUPPORTED", "unsupported or undeclared C type"),
        ("macro_body_div_zero",
         "#define M (1 / 0)\nenum e { a = M };",
         "E_TYPE_INVALID", "division by zero in constant expression"),
        ("macro_body_mod_zero_array",
         "#define M (1 % 0)\nstruct s { int data[M]; }; int f(struct s x);",
         "E_TYPE_INVALID", "modulo by zero in constant expression"),
        ("macro_body_shift_out_of_range",
         "#define M (1 << 64)\nenum e { a = M };",
         "E_TYPE_INVALID", "shift count is out of range"),
        ("macro_trailing_tokens",
         "#define M 1 2\nenum e { a = M };",
         "FORMAT", "unexpected token after macro expansion"),
        ("cond_unterminated_if", "#if 1\nint f(void);",
         "FORMAT", "unterminated conditional directive"),
        ("cond_unterminated_ifdef", "#ifdef X\nint f(void);",
         "FORMAT", "unterminated conditional directive"),
        ("cond_unterminated_ifndef", "#ifndef X\nint f(void);",
         "FORMAT", "unterminated conditional directive"),
        ("cond_stray_endif", "#endif\nint f(void);",
         "FORMAT", "unexpected #endif without matching #if"),
        ("cond_stray_else", "#else\nint f(void);",
         "FORMAT", "unexpected #else without matching #if"),
        ("cond_stray_elif", "#elif 1\nint f(void);",
         "FORMAT", "unexpected #elif without matching #if"),
        ("cond_elif_after_else",
         "#if 0\n#else\n#elif 1\n#endif\nint f(void);",
         "FORMAT", "#elif after #else"),
        ("cond_else_after_else",
         "#if 0\n#else\n#else\n#endif\nint f(void);",
         "FORMAT", "#else after #else"),
        ("cond_if_missing_expr", "#if\n#endif\nint f(void);",
         "FORMAT", "expected integer constant expression in conditional "
                   "directive"),
        ("cond_if_trailing_expr", "#if 1 2\n#endif\nint f(void);",
         "FORMAT", "unexpected token after conditional directive expression"),
        ("cond_if_bad_token", "#if 1 @\n#endif\nint f(void);",
         "FORMAT", "unexpected character in constant expression"),
        ("cond_if_missing_operand", "#if 1 +\n#endif\nint f(void);",
         "FORMAT", "expected integer constant expression in conditional "
                   "directive"),
        ("cond_if_defined_missing", "#if defined\n#endif\nint f(void);",
         "FORMAT", "expected identifier after defined in conditional "
                   "directive"),
        ("cond_if_defined_paren_missing",
         "#if defined(1)\n#endif\nint f(void);",
         "FORMAT", "expected identifier after 'defined(' in conditional "
                   "directive"),
        ("cond_if_defined_paren_unclosed",
         "#if defined(X\n#endif\nint f(void);",
         "FORMAT", "expected ')' after defined in conditional directive"),
        ("cond_if_div_zero", "#if 1 / 0\n#endif\nint f(void);",
         "E_TYPE_INVALID", "division by zero in constant expression"),
        ("cond_if_mod_zero", "#if 1 % 0\n#endif\nint f(void);",
         "E_TYPE_INVALID", "modulo by zero in constant expression"),
        ("cond_if_bad_shift", "#if (1 << 64)\n#endif\nint f(void);",
         "E_TYPE_INVALID", "shift count is out of range in constant "
                           "expression"),
        ("cond_if_neg_shift", "#if (1 << -1)\n#endif\nint f(void);",
         "E_TYPE_INVALID", "shift count is out of range in constant "
                           "expression"),
        ("cond_if_div_overflow",
         "#if (-9223372036854775807 - 1) / -1\n#endif\nint f(void);",
         "E_TYPE_INVALID", "integer division overflow in constant expression"),
        ("cond_if_sizeof", "#if sizeof(int) == 4\n#endif\nint f(void);",
         "E_UNSUPPORTED", "sizeof is not supported"),
        ("cond_if_alignof",
         "#if _Alignof(int) == 4\n#endif\nint f(void);",
         "E_UNSUPPORTED", "_Alignof is not supported"),
        ("cond_elif_alignof",
         "#if 0\n#elif _Alignof(int) == 4\n#endif\nint f(void);",
         "E_UNSUPPORTED", "_Alignof is not supported"),
        ("cond_if_macro_body_alignof",
         "#define ALIGN_M _Alignof(int)\n#if ALIGN_M\n#endif\n"
         "int f(void);",
         "E_UNSUPPORTED", "_Alignof is not supported"),
        ("cond_if_alignof_c23",
         "#if alignof(int) == 4\n#endif\nint f(void);",
         "E_UNSUPPORTED", "alignof is not supported"),
        ("cond_elif_alignof_c23",
         "#if 0\n#elif alignof(int) == 4\n#endif\nint f(void);",
         "E_UNSUPPORTED", "alignof is not supported"),
        ("cond_if_macro_body_alignof_c23",
         "#define ALIGN_M alignof(int)\n#if ALIGN_M\n#endif\n"
         "int f(void);",
         "E_UNSUPPORTED", "alignof is not supported"),
        ("cond_if_cast", "#if (int)3\n#endif\nint f(void);",
         "E_UNSUPPORTED", "casts are not supported"),
        ("cond_if_cast_alias", "#if (uint32_t)3\n#endif\nint f(void);",
         "E_UNSUPPORTED", "casts are not supported"),
        ("cond_elif_cast", "#if 0\n#elif (unsigned char)3\n#endif\n"
         "int f(void);", "E_UNSUPPORTED", "casts are not supported"),
        ("cond_if_macro_body_cast",
         "#define CAST_M (int)3\n#if CAST_M\n#endif\nint f(void);",
         "E_UNSUPPORTED", "casts are not supported"),
        ("enum_cast_pointer", "enum e { a = (int *)3 };",
         "E_UNSUPPORTED", "casts to non-integer types are not supported"),
        ("enum_cast_void_pointer", "enum e { a = (void *)3 };",
         "E_UNSUPPORTED", "casts to non-integer types are not supported"),
        ("enum_cast_float", "enum e { a = (float)1 };",
         "E_UNSUPPORTED", "casts to non-integer types are not supported"),
        ("enum_cast_double", "enum e { a = (double)1 };",
         "E_UNSUPPORTED", "casts to non-integer types are not supported"),
        ("enum_cast_long_double", "enum e { a = (long double)1 };",
         "E_UNSUPPORTED", "long double is not supported"),
        ("enum_cast_struct",
         "struct cast_s { int x; }; enum e { a = (struct cast_s)1 };",
         "E_UNSUPPORTED", "casts to non-integer types are not supported"),
        ("enum_cast_union",
         "union cast_u { int x; }; enum e { a = (union cast_u)1 };",
         "E_UNSUPPORTED", "casts to non-integer types are not supported"),
        ("enum_cast_array", "enum e { a = (int[3])1 };",
         "E_UNSUPPORTED", "casts to non-integer types are not supported"),
        ("enum_cast_void", "enum e { a = (void)1 };",
         "E_UNSUPPORTED", "casts to non-integer types are not supported"),
        ("enum_cast_function", "enum e { a = (int(void))1 };",
         "E_UNSUPPORTED", "casts to non-integer types are not supported"),
        ("enum_cast_unknown_enum_tag", "enum e { a = (enum ghost)1 };",
         "E_TYPE_INVALID", "unknown type 'ghost' in constant expression cast"),
        ("enum_cast_unknown_struct_tag", "enum e { a = (struct ghost)1 };",
         "E_TYPE_INVALID", "unknown type 'ghost' in constant expression cast"),
        ("enum_cast_tag_kind_mismatch",
         "struct cast_s { int x; }; enum e { a = (enum cast_s)1 };",
         "E_TYPE_INVALID", "is not a enum in constant expression cast"),
        ("enum_cast_incomplete_enum",
         "enum cast_missing; enum e { a = (enum cast_missing)1 };",
         "E_UNSUPPORTED", "incomplete enum 'cast_missing' cannot be used "
                          "in a cast"),
        ("enum_cast_self_enum", "enum e { a = (enum e)1 };",
         "E_UNSUPPORTED", "incomplete enum 'e' cannot be used in a cast"),
        ("enum_cast_typedef_float",
         "typedef double cast_fd; enum e { a = (cast_fd)1 };",
         "E_UNSUPPORTED", "casts to non-integer types are not supported"),
        ("enum_cast_typedef_pointer",
         "typedef int *cast_ip; enum e { a = (cast_ip)1 };",
         "E_UNSUPPORTED", "casts to non-integer types are not supported"),
        ("enum_cast_typedef_struct",
         "struct cast_s { int x; }; typedef struct cast_s cast_st; "
         "enum e { a = (cast_st)1 };",
         "E_UNSUPPORTED", "casts to non-integer types are not supported"),
        ("enum_cast_typedef_array",
         "typedef int cast_ia[3]; enum e { a = (cast_ia)1 };",
         "E_UNSUPPORTED", "casts to non-integer types are not supported"),
        ("enum_cast_anonymous_struct",
         "enum e { a = (struct { int x; })1 };",
         "E_UNSUPPORTED", "unsupported cast type form in bindgen"),
        ("enum_cast_anonymous_enum",
         "enum e { a = (enum { cast_q })1 };",
         "E_UNSUPPORTED", "unsupported cast type form in bindgen"),
        ("enum_cast_missing_operand", "enum e { a = (int) };",
         "FORMAT", "expected integer constant expression"),
        ("enum_cast_missing_close_paren", "enum e { a = (int };",
         "FORMAT", "expected ')' after cast type name"),
        ("enum_cast_empty_parens", "enum e { a = () };",
         "FORMAT", "expected integer constant expression"),
        ("enum_cast_missing_type_after_const", "enum e { a = (const)1 };",
         "FORMAT", "expected type name in constant expression cast"),
        ("enum_cast_missing_tag_name", "enum e { a = (enum)1 };",
         "FORMAT", "expected enum tag name in constant expression cast"),
        ("enum_cast_unknown_type_after_const",
         "enum e { a = (const cast_unknown)1 };",
         "E_TYPE_INVALID",
         "unknown type 'cast_unknown' in constant expression cast"),
        ("enum_cast_div_zero_inside", "enum e { a = (int)(1 / 0) };",
         "E_TYPE_INVALID", "division by zero in constant expression"),
        ("enum_cast_mod_zero_inside", "enum e { a = (long)(5 % 0) };",
         "E_TYPE_INVALID", "modulo by zero in constant expression"),
        ("enum_cast_bad_shift_inside", "enum e { a = (int)(1 << 64) };",
         "E_TYPE_INVALID", "shift count is out of range"),
        ("enum_cast_negative_left_shift_inside",
         "enum e { a = (int)(-1 << 1) };",
         "E_TYPE_INVALID", "left shift of a negative value"),
        ("enum_cast_restrict_qualifier", "enum e { a = (restrict int)1 };",
         "E_UNSUPPORTED",
         "restrict qualifier is only allowed on pointer types in bindgen"),
        ("enum_cast_pointer_restrict", "enum e { a = (int *restrict)1 };",
         "E_UNSUPPORTED", "casts to non-integer types are not supported"),
        ("enum_cast_restrict_typedef_pointer",
         "typedef int *rip; enum e { a = (restrict rip)1 };",
         "E_UNSUPPORTED",
         "casts to non-integer types are not supported"),
        ("enum_cast_atomic_type", "enum e { a = (_Atomic int)1 };",
         "E_UNSUPPORTED", "_Atomic types are not supported"),
        ("enum_cast_complex_type", "enum e { a = (_Complex int)1 };",
         "E_UNSUPPORTED", "_Complex types are not supported"),
        ("enum_cast_invalid_combo", "enum e { a = (int char)1 };",
         "E_TYPE_INVALID", "invalid C type specifier combination"),
        ("cond_if_float", "#if 1.5\n#endif\nint f(void);",
         "E_UNSUPPORTED", "floating-point literals are not supported"),
        ("cond_if_string", "#if \"x\"\n#endif\nint f(void);",
         "E_UNSUPPORTED", "string literals are not supported"),
        ("cond_if_function_like_macro",
         "#define FN(x) ((x) + 1)\n#if FN(1)\n#endif\nint f(void);",
         "E_UNSUPPORTED",
         "function-like macro 'FN' is not supported in bindgen constant "
         "expressions"),
        ("cond_if_function_like_bare",
         "#define FN(x) ((x) + 1)\n#if FN\n#endif\nint f(void);",
         "E_UNSUPPORTED",
         "function-like macro 'FN' is not supported in bindgen constant "
         "expressions"),
        ("cond_if_function_like_in_macro_body",
         "#define FN(x) ((x) + 1)\n#define M FN\n#if M\n#endif\n"
         "int f(void);",
         "E_UNSUPPORTED",
         "function-like macro 'FN' is not supported in bindgen constant "
         "expressions"),
        ("cond_ifdef_missing_after_fn_macro",
         "#define FN(x) ((x) + 1)\n#ifdef\n#endif\nint f(void);",
         "FORMAT", "malformed #ifdef directive: expected macro name"),
        ("cond_if_too_deep",
         "".join("#if 1\n" for _ in range(65)) +
         "int f(void);\n" + "".join("#endif\n" for _ in range(65)),
         "E_UNSUPPORTED", "conditional directive nesting exceeds limit of 64"),
        ("cond_ifdef_missing_name", "#ifdef\n#endif\nint f(void);",
         "FORMAT", "malformed #ifdef directive: expected macro name"),
        ("cond_ifdef_invalid_name", "#ifdef 1X\n#endif\nint f(void);",
         "FORMAT", "malformed #ifdef directive: invalid macro name"),
        ("cond_ifdef_trailing", "#ifdef X extra\n#endif\nint f(void);",
         "FORMAT", "malformed #ifdef directive: unexpected tokens after "
                   "macro name"),
        ("cond_ifndef_missing_name", "#ifndef\n#endif\nint f(void);",
         "FORMAT", "malformed #ifndef directive: expected macro name"),
        ("cond_elifdef_bad_name",
         "#if 0\n#elifdef 1X\n#endif\nint f(void);",
         "FORMAT", "malformed #elifdef directive: invalid macro name"),
        ("cond_elifndef_trailing",
         "#if 0\n#elifndef X extra\n#endif\nint f(void);",
         "FORMAT", "malformed #elifndef directive: unexpected tokens after "
                   "macro name"),
        ("struct_array_literal_overflow",
         "struct huge { int data[999999999999999999999999]; }; "
         "int f(struct huge h);",
         "E_TYPE_INVALID", "out of range"),
        ("struct_array_layout_overflow",
         "struct huge { int data[18446744073709551615]; }; "
         "int f(struct huge h);",
         "E_FFI_ABI", "layout overflow"),
        ("typedef_unspecified_array",
         "typedef int arr[];",
         "E_UNSUPPORTED", "unspecified-length array types"),
        ("typedef_zero_length_array",
         "typedef int arr0[0];",
         "E_UNSUPPORTED", "zero-length array"),
        ("typedef_void_array",
         "typedef void arr[4];",
         "E_TYPE_INVALID", "array of void"),
        ("typedef_array_of_anonymous",
         "typedef struct { int x; } arr[4];",
         "E_UNSUPPORTED", "must name the type directly"),
        ("struct_array_of_void",
         "struct s { void data[4]; }; int f(struct s x);",
         "E_TYPE_INVALID", "array of void"),
        ("struct_array_of_incomplete",
         "struct item; struct s { struct item items[2]; }; "
         "int f(struct s x);",
         "E_UNSUPPORTED", "array element"),
        ("struct_array_of_recursive",
         "struct node { struct node next[2]; }; int f(struct node n);",
         "E_UNSUPPORTED", "recursive by-value struct"),
        ("struct_array_of_function_pointers",
         "typedef int (*cb)(int); struct s { cb cbs[2]; }; "
         "int f(struct s x);",
         "E_UNSUPPORTED", "array of function pointer"),
        ("typedef_array_of_function_pointers",
         "typedef int (*cbs[2])(int);",
         "E_UNSUPPORTED", "array of function pointer"),
        ("typedef_pointer_to_array",
         "typedef int (*pa)[4];",
         "E_UNSUPPORTED", "pointer-to-array"),
        ("typedef_array_pointer_to_array",
         "typedef int arr4[4]; typedef arr4 *pa;",
         "E_UNSUPPORTED", "pointer-to-array"),
        ("struct_field_pointer_to_array",
         "typedef int arr4[4]; struct s { arr4 *p; }; int f(struct s x);",
         "E_UNSUPPORTED", "pointer-to-array"),
        ("param_pointer_to_array",
         "void f(int (*p)[4]);",
         "E_UNSUPPORTED", "pointer-to-array"),
        ("array_return_typedef",
         "typedef int arr4[4]; arr4 get_arr(void);",
         "E_TYPE_INVALID", "cannot return an array type"),
        ("array_return_direct",
         "int get_arr(void)[4];",
         "E_TYPE_INVALID", "cannot return an array type"),
        ("callback_array_return_typedef",
         "typedef int arr4[4]; typedef arr4 (*cb)(int); int apply(cb c);",
         "E_TYPE_INVALID", "cannot return an array type"),
        ("callback_array_return_direct",
         "int apply(int (*cb)(int)[4]);",
         "E_TYPE_INVALID", "cannot return an array type"),
        ("multidim_array_param",
         "void f(int a[2][3]);",
         "E_UNSUPPORTED", "multidimensional array parameters"),
        ("multidim_typedef_array_param",
         "typedef int arr2d[2][3]; void f(arr2d a);",
         "E_UNSUPPORTED", "multidimensional array parameters"),
        ("callback_multidim_array_param",
         "int apply(int (*cb)(int[2][3]));",
         "E_UNSUPPORTED", "multidimensional array parameters"),
        ("array_param_inner_unspecified",
         "void f(int a[4][]);",
         "E_UNSUPPORTED", "unspecified inner dimension"),
        ("array_param_qualifier",
         "void f(int a[const 4]);",
         "E_UNSUPPORTED", "array qualifier"),
        ("callback_array_static",
         "int apply(int (*cb)(int[static 4]));",
         "E_UNSUPPORTED", "array types with 'static'"),
        ("callback_typedef_pointer_to_fnptr",
         "typedef int (*cb)(int); typedef cb *pcb; int apply(pcb p);",
         "E_UNSUPPORTED", "pointer-to-pointer function pointer"),
    ]
    for name, header_text, code, needle in cases:
        header = TMP / f"neg_{name}.h"
        header.write_text(header_text + "\n")
        out = TMP / f"neg_{name}.anlbind"
        p = bindgen(header, out)
        if p.returncode != 1:
            fail(f"bindgen negative {name}: expected exit 1", p)
        err = p.stderr.decode("utf-8", "replace")
        if code not in err or needle not in err:
            fail(f"bindgen negative {name}: missing {code}/{needle}", p)
        if out.exists():
            fail(f"bindgen negative {name}: wrote output on rejection")
        NEG_COUNT += 1

    # 33 nested macro expansions exceed the documented expansion depth bound.
    deep_lines = [f"#define D{i} D{i + 1}\n" for i in range(32)]
    deep_lines.append("#define D32 7\n")
    deep_h = TMP / "neg_macro_depth_bound.h"
    deep_h.write_text("".join(deep_lines) +
                      "enum e { a = D0 };\nint f(void);\n")
    deep_out = TMP / "neg_macro_depth_bound.anlbind"
    pd = bindgen(deep_h, deep_out)
    if pd.returncode != 1:
        fail("bindgen macro depth 33: expected exit 1", pd)
    err = pd.stderr.decode("utf-8", "replace")
    if ("E_TYPE_INVALID" not in err or
            "macro expansion depth exceeds limit of 32" not in err):
        fail("bindgen macro depth 33: missing diagnostic", pd)
    if deep_out.exists():
        fail("bindgen macro depth 33: wrote output on rejection")
    NEG_COUNT += 1

    # Invalid CLI option values are binding errors, not silently accepted.
    good_header = TMP / "good.h"
    good_header.write_text("int add(int a, int b);\n")
    for label, args in [
        ("bad id",
         [ANLANG, "bindgen", good_header, "--id", "Bad.Id", "--target",
          "x86_64-unknown-linux-gnu", "--c-abi", "sysv-amd64-v1",
          "--runtime-name", "libx.so"]),
        ("bad c-abi",
         [ANLANG, "bindgen", good_header, "--id", "example.ok", "--target",
          "x86_64-unknown-linux-gnu", "--c-abi", "Bad_ABI",
          "--runtime-name", "libx.so"]),
        ("empty runtime",
         [ANLANG, "bindgen", good_header, "--id", "example.ok", "--target",
          "x86_64-unknown-linux-gnu", "--c-abi", "sysv-amd64-v1",
          "--runtime-name", ""]),
    ]:
        p = run(args)
        if p.returncode != 1 or b"E_FFI_ABI" not in p.stderr:
            fail(f"bindgen option negative {label}", p)
        NEG_COUNT += 1

    # Usage errors exit 2.
    for label, args in [
        ("missing input", [ANLANG, "bindgen"]),
        ("missing required flags",
         [ANLANG, "bindgen", good_header]),
        ("unknown option",
         [ANLANG, "bindgen", good_header, "--bogus", "x"]),
    ]:
        p = run(args)
        if p.returncode != 2 or not p.stderr:
            fail(f"bindgen usage negative {label}", p)
        NEG_COUNT += 1


try:
    binding, lib = expect_generated()
    expect_consumption(binding, lib)
    agg_binding, agg_lib, agg_static = expect_aggregates()
    expect_aggregate_consumption(agg_binding, agg_lib, agg_static)
    expect_anonymous_members()
    cb_binding, cb_lib, cb_static = expect_callbacks()
    expect_callback_consumption(cb_binding, cb_lib, cb_static)
    expect_arrays_and_pointers()
    expect_globals()
    expect_local_includes()
    expect_angle_includes()
    expect_constant_expressions()
    expect_integer_macros()
    expect_function_like_macros()
    expect_sizeof()
    expect_alignof()
    expect_alignof_c23()
    expect_casts()
    expect_conditionals()
    expect_error_warning_directives()
    expect_static_asserts()
    expect_variadic()
    expect_restrict_pointers()
    expect_rejections()
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"bindgen smoke ok: {CHECK_COUNT} checks, {NEG_COUNT} rejections")
print("BINDGEN_OK")
