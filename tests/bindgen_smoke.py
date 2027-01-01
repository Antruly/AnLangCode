#!/usr/bin/env python3
"""Smoke tests for offline C header -> `.anlbind` binding generation (bindgen).

Covers scalar/void/pointer/C-string/void-pointer declarations, deterministic
sorted output, header comment/preprocessor skipping, parameter-name fallbacks,
typedef chains, struct/union/enum declarations with computed x86-64 SysV
layout checks, aggregate/typedef headers compiled by clang and consumed through
`ffi-check`/`ffi-run`/`ffi-emit-llvm` (dynamic and static archive links,
interpreter/native parity), tampered `.anlbind` contract/ABI/layout/symbol/
enum/field rejections, and explicit rejections for unsupported aggregate,
callback, array, variadic, bitfield, global and malformed declarations."""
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
        ("struct_array_field",
         "struct arr { int data[4]; }; int f(struct arr a);",
         "E_UNSUPPORTED", "array types"),
        ("struct_flexible_array",
         "struct flex { int n; int data[]; };",
         "E_UNSUPPORTED", "array types"),
        ("struct_anonymous_nested",
         "struct outer { struct { int x; } in; };",
         "E_UNSUPPORTED", "anonymous struct"),
        ("struct_anonymous_union",
         "struct outer { union { int i; float f; }; };",
         "E_UNSUPPORTED", "anonymous union"),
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
        ("typedef_array",
         "typedef int arr4[4];",
         "E_UNSUPPORTED", "array types"),
        ("typedef_callback",
         "typedef int (*cb)(int);",
         "E_UNSUPPORTED", "callback"),
        ("typedef_pointer_to_pointer",
         "typedef int **pp;",
         "E_UNSUPPORTED", "pointer-to-pointer"),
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
         "FORMAT", "expected integer literal"),
        ("enum_missing_comma",
         "enum e { a b };",
         "FORMAT", "expected ',' or '}'"),
        ("enum_upper_constant",
         "enum e { RED };",
         "E_FFI_ABI", "lowercase identifier"),
        ("enum_expression_value",
         "enum e { a = (1 << 2) };",
         "FORMAT", "expected integer literal"),
        ("enum_unterminated",
         "enum e { a,",
         "FORMAT", "unterminated enum definition"),
        ("callback_param", "int apply(int (*cb)(int), int x);",
         "E_UNSUPPORTED", "callback"),
        ("callback_void", "int apply(void (*cb)(int), int x);",
         "E_UNSUPPORTED", "callback"),
        ("callback_plain", "int apply(int cb(int), int x);",
         "E_UNSUPPORTED", "callback"),
        ("fnptr_return", "int (*get_cb(void))(int);",
         "E_UNSUPPORTED", "function pointer"),
        ("variadic_fn", "int logf(const char *fmt, ...);",
         "E_UNSUPPORTED", "variadic"),
        ("variadic_only", "int f(...);",
         "E_UNSUPPORTED", "variadic"),
        ("array_param", "int sum_arr(int a[4]);",
         "E_UNSUPPORTED", "array"),
        ("array_param_empty", "int sum_arr(int a[]);",
         "E_UNSUPPORTED", "array"),
        ("array_param_static", "int sum_arr(int a[static 4]);",
         "E_UNSUPPORTED", "array"),
        ("global_var", "extern int g;",
         "E_UNSUPPORTED", "global variable"),
        ("pointer_to_pointer", "int count(char **argv);",
         "E_UNSUPPORTED", "pointer-to-pointer"),
        ("function_definition", "int add(int a, int b) { return a + b; }",
         "E_UNSUPPORTED", "function definitions"),
        ("long_double", "long double f(long double x);",
         "E_UNSUPPORTED", "long double"),
        ("static_inline", "static inline int f(int x);",
         "E_UNSUPPORTED", "static/inline"),
        ("volatile_type", "int f(volatile int x);",
         "E_UNSUPPORTED", "volatile"),
        ("atomic_type", "int f(_Atomic int x);",
         "E_UNSUPPORTED", "_Atomic"),
        ("uppercase_symbol", "int Add(int a);",
         "E_FFI_ABI", "lowercase identifier"),
        ("duplicate_symbol", "int add(int a); int add(int b);",
         "E_FFI_ABI", "duplicate function"),
        ("empty_header", "/* nothing here */",
         "E_FFI_ABI", "no functions"),
        ("unterminated_comment", "/* broken",
         "FORMAT", "unterminated C comment"),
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
    expect_rejections()
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"bindgen smoke ok: {CHECK_COUNT} checks, {NEG_COUNT} rejections")
print("BINDGEN_OK")
