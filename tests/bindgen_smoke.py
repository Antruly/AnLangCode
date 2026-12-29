#!/usr/bin/env python3
"""Smoke tests for offline C header -> `.anlbind` binding generation (bindgen).

Covers scalar/void/pointer/C-string declarations, deterministic sorted output,
header comment/preprocessor skipping, parameter-name fallbacks, end-to-end
consumption through `ffi-check`/`ffi-run`/`ffi-emit-llvm` + clang, and explicit
rejections for unsupported aggregates, callbacks, arrays, variadics, globals,
function definitions and malformed declarations."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ABI = ROOT / "tests" / "ffi" / "x86_64-linux.anlabi"
CLANG = shutil.which("clang")
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ABI.exists():
    raise SystemExit(f"ABI fixture missing: {ABI}")
if CLANG is None:
    raise SystemExit("clang missing; bindgen-test requires clang")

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
unsigned int ucount(unsigned char c, signed char s);
'''

LIB_C = '''#include <stdint.h>
#include <stddef.h>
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
unsigned int ucount(unsigned char c, signed char s) {
  return (unsigned int)c + (unsigned int)(s < 0 ? -s : s);
}
'''


def bindgen(header_path, out_path, link_name="gen", extra=()):
    args = [ANLANG, "bindgen", header_path, "--id", "example.gen",
            "--target", "x86_64-unknown-linux-gnu",
            "--c-abi", "sysv-amd64-v1",
            "--runtime-name", str(TMP / "libgen.so")]
    if link_name is not None:
        args += ["--link-name", link_name]
    if out_path is not None:
        args += ["-o", out_path]
    args += list(extra)
    return run(args)


def expect_generated():
    lib = TMP / "libgen.so"
    src = TMP / "gen.c"
    src.write_text(LIB_C)
    cc = run([CLANG, "-shared", "-fPIC", src, "-o", lib])
    if cc.returncode != 0:
        fail("compile generated test C library", cc)

    header = TMP / "gen.h"
    header.write_text(HEADER)
    binding = TMP / "gen.anlbind"
    p = bindgen(header, binding)
    if p.returncode != 0:
        fail("bindgen positive", p)
    text = binding.read_text()

    expected_order = [
        "add_i32", "add_i64", "cstr_len", "greeting", "is_even",
        "mix_sizes", "pass_ptr", "scale", "store_i32", "ucount",
    ]
    positions = [text.index(f"(fn {name}\n") for name in expected_order]
    if positions != sorted(positions):
        fail("bindgen function order is not sorted", extra=text)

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

    # Help advertises the command.
    ph = run([ANLANG, "--help"])
    if ph.returncode != 0 or b"bindgen <header.h>" not in ph.stdout:
        fail("anlangc --help missing bindgen", ph)
    return binding, lib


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
    (return (const i32 0))))
''')
    expected = b"42\n9000000123\n5\ntrue\nfalse\n5\ntrue\n"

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

    # Binding without link-name is still accepted by check/run (runtime load).
    nolink = TMP / "gen_nolink.anlbind"
    if nolink.exists():
        chk2 = run([ANLANG, "ffi-check", ABI, nolink, src])
        if chk2.returncode != 0:
            fail("ffi-check binding without link-name", chk2)
        CHECK_COUNT += 1


def expect_rejections():
    global NEG_COUNT
    cases = [
        ("struct_decl", "struct point { int x; int y; };",
         "E_UNSUPPORTED", "struct/union/enum"),
        ("struct_ptr", "struct point; int sum(const struct point *p);",
         "E_UNSUPPORTED", "struct/union/enum"),
        ("union_decl", "union value { int i; float f; };",
         "E_UNSUPPORTED", "struct/union/enum"),
        ("enum_decl", "enum color { red, blue };",
         "E_UNSUPPORTED", "struct/union/enum"),
        ("typedef_decl", "typedef int myint; int f(myint x);",
         "E_UNSUPPORTED", "typedef"),
        ("callback_param", "int apply(int (*cb)(int), int x);",
         "E_UNSUPPORTED", "callback"),
        ("callback_void", "int apply(void (*cb)(int), int x);",
         "E_UNSUPPORTED", "callback"),
        ("variadic_fn", "int logf(const char *fmt, ...);",
         "E_UNSUPPORTED", "variadic"),
        ("array_param", "int sum_arr(int a[4]);",
         "E_UNSUPPORTED", "array"),
        ("array_param_empty", "int sum_arr(int a[]);",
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
    expect_rejections()
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"bindgen smoke ok: {CHECK_COUNT} checks, {NEG_COUNT} rejections")
print("BINDGEN_OK")
