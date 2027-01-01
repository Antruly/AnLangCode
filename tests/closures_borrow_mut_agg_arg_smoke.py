#!/usr/bin/env python3
"""S3b-i borrow-mut closure aggregate argument gate.

Covers passing a direct local aggregate (struct field, enum payload, fixed
array element, including nested aggregates and aggregates holding multiple
closures) whose type contains `(borrow-mut NAME)` closures by value across a
synchronous function boundary through `call`, `call.fn`/`call.closure` and
static function values (`fnref`/`call.indirect`):

- callee consumes the parameter (explicit `(drop p)` or scope auto-drop),
  calls the contained closure via field `get`, enum/struct `match` or array
  slice+index extraction, or forwards the aggregate in a chain/synchronous
  call; mixed Copy captures, multiple closure calls before passing, caller
  source reuse after the call and cross-module import rewriting (imported
  aggregate type and consuming function) are covered;
- direct closure plus aggregate arguments in the same call;
- stable rejections: caller use-after-move of the passed aggregate
  (`E_INIT_READ`), callee return/escaping-aggregate escape
  (`E_REGION_ESCAPE`), callee unconsumed parameter (`E_UNCONSUMED_VALUE`),
  caller source read/write/move/drop/shared-borrow conflicts while the loan
  is active (`E_LOAN_CONFLICT`), single-closure extraction from a
  multi-closure aggregate parameter (`E_UNSUPPORTED`, including Core),
  `call.trait`/`call.dyn` aggregate arguments, by-value/shared-borrow capture
  of such aggregates, and public `.anh`/C ABI/trait/coro/generic closure
  rejections;
- Core `.anlir` positives and negatives (including use-after-move, source
  conflict, unconsumed parameter, return escape and multi-closure extraction);
- interpreter vs LLVM native line-by-line parity with ASan/LSan clean runs,
  deterministic emit-llvm SHA-256, no runtime region/loan instructions, no
  unsupported alias attributes, no-closure IR/`.anh` byte stability and gate
  wiring checks.

Prints CLOSURES_BORROW_MUT_AGG_ARG_OK and
`closures borrow mut agg arg smoke ok` on success.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-borrow-mut-agg-arg-",
                            dir="/tmp"))
POS = 0
NEG = 0
CORE_NEG = 0
CMD_COUNT = 0
WIRING = 0

UNSUPPORTED_CALL_MSG = ("passing borrow-mut closures across functions is "
                        "not supported in this version")
NESTED_MSG = ("nested closure captures of borrow-mut closures are not "
              "supported in this version")
MULTI_EXTRACT_MSG = ("moving a borrow-mut closure out of an aggregate holding "
                     "multiple borrow-mut closures is not supported in this "
                     "version")


def fail(label, *details):
    print("FAIL:", label)
    for d in details:
        if isinstance(d, bytes):
            d = d.decode("utf-8", "replace")
        print(d)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)


def clean_env():
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE", "ANLANG_CLANG",
                "ANLANG_MINGW_GCC", "ANLANG_RUNTIME_ARCHIVE", "LD_PRELOAD",
                "LD_LIBRARY_PATH", "ASAN_OPTIONS", "UBSAN_OPTIONS"):
        env.pop(key, None)
    env["LC_ALL"] = "C"
    env["TMPDIR"] = str(TMP / "tmp")
    env["XDG_CACHE_HOME"] = str(TMP / "xdg")
    (TMP / "tmp").mkdir(exist_ok=True)
    (TMP / "xdg").mkdir(exist_ok=True)
    return env


def asan_env():
    env = clean_env()
    if LIBASAN:
        env["LD_PRELOAD"] = LIBASAN
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
        env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    return env


def run(args, cwd=ROOT, timeout=180, env=None):
    return subprocess.run([str(a) for a in args], cwd=str(cwd),
                          env=env or clean_env(), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout)


def write_case(name, filename, source):
    d = TMP / name
    d.mkdir(parents=True, exist_ok=True)
    p = d / filename
    p.write_text(source, encoding="utf-8")
    return p


def expect_reject(label, source, code, rule, message, filename="main.anl",
                  core=False):
    global NEG, CORE_NEG
    p = write_case("neg_" + label, filename, source)
    r = run([ANLANG, "check", p])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1:
        fail(f"{label}: expected exit 1, got {r.returncode}", text)
    first = text.splitlines()[0] if text.splitlines() else ""
    if not re.match(
            r"^" + re.escape(code) + r" \[" + re.escape(rule) +
            r"\] at \d+:\d+: " + re.escape(message) + r"$", first):
        fail(f"{label}: diagnostic mismatch",
             f"expected {code} [{rule}] ... {message}", "got: " + repr(first),
             text)
    for needle in ("Segmentation fault", "AddressSanitizer", "LeakSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:", "clang"):
        if needle in text:
            fail(f"{label}: crash/leak artifact leaked: {needle}", text)
    rj = run([ANLANG, "--json", "check", p])
    jtext = (rj.stdout + rj.stderr).decode("utf-8", "replace")
    found = False
    for line in jtext.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (obj.get("code") == code and obj.get("rule") == rule and
                obj.get("message") == message):
            found = True
            break
    if rj.returncode != 1 or not found:
        fail(f"{label}: JSON diagnostic mismatch", jtext)
    ll = TMP / f"neg_{label}.ll"
    rb = run([ANLANG, "emit-llvm", p, ll])
    if rb.returncode != 1 or ll.exists():
        fail(f"{label}: emit-llvm rejection/artifact contract failed",
             rb.stdout, rb.stderr)
    exe = TMP / f"neg_{label}.bin"
    rn = run([ANLANG, "build", p, "-o", exe])
    if rn.returncode != 1 or exe.exists():
        fail(f"{label}: build rejection/artifact contract failed",
             rn.stdout, rn.stderr)
    if core:
        CORE_NEG += 1
    else:
        NEG += 1


def check_positive_dual(label, source, expected_stdout=b"", expected_ret=0,
                        filename="main.anl"):
    global POS
    p = write_case("pos_" + label, filename, source)
    r = run([ANLANG, "check", p])
    if r.returncode != 0 or b"check ok:" not in r.stdout or r.stderr:
        fail(f"{label}: check failed", r.stdout, r.stderr)
    ri = run([ANLANG, "run", p])
    interp_expected = expected_stdout + f"{expected_ret}\n".encode()
    if ri.returncode != 0 or ri.stdout != interp_expected or ri.stderr:
        fail(f"{label}: interpreter mismatch", f"rc={ri.returncode}",
             "stdout=" + repr(ri.stdout), "expected=" + repr(interp_expected),
             ri.stderr)
    exe = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".bin")
    rb = run([ANLANG, "build", p, "-o", exe])
    if rb.returncode != 0 or rb.stderr or not exe.exists():
        fail(f"{label}: native build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    nerr = rn.stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "UndefinedBehaviorSanitizer",
                   "runtime error:"):
        if needle in nerr:
            fail(f"{label}: sanitizer report: {needle}", nerr)
    if rn.returncode != expected_ret or rn.stdout != expected_stdout or rn.stderr:
        fail(f"{label}: native mismatch",
             f"rc={rn.returncode} expected={expected_ret}",
             "stdout=" + repr(rn.stdout), "stderr=" + repr(rn.stderr),
             "expected_stdout=" + repr(expected_stdout))
    ll1 = run([ANLANG, "emit-llvm", p])
    ll2 = run([ANLANG, "emit-llvm", p])
    if (ll1.returncode != 0 or ll2.returncode != 0 or ll1.stderr or ll2.stderr or
            not ll1.stdout or ll1.stdout != ll2.stdout):
        fail(f"{label}: emit-llvm determinism failed", ll1.stderr, ll2.stderr)
    h1 = hashlib.sha256(ll1.stdout).hexdigest()
    h2 = hashlib.sha256(ll2.stdout).hexdigest()
    if len(h1) != 64 or h1 != h2:
        fail(f"{label}: emit-llvm SHA-256 mismatch", h1, h2)
    for token in (b"region.open", b"region.close", b"borrow.shared",
                  b"borrow.mut", b"loan.end"):
        if token in ll1.stdout:
            fail(f"{label}: lowered runtime region/loan op", token)
    for token in (b"noalias", b"dereferenceable", b"nonnull"):
        if token in ll1.stdout:
            fail(f"{label}: unsupported alias attribute", token)
    POS += 1
    return p, ll1.stdout


def check_lower_metadata(label, p, needles, forbidden=()):
    low = run([ANLANG, "lower", p])
    if low.returncode != 0 or low.stderr:
        fail(f"{label}: lower failed", low.stderr)
    ltext = low.stdout.decode("utf-8", "replace")
    for needle in needles:
        if needle not in ltext:
            fail(f"{label}: lowered metadata missing", needle, ltext)
    for token in forbidden:
        if token in ltext:
            fail(f"{label}: lowered Core used forbidden op", token, ltext)


STRUCT_HEADER = r'''(anl 1
  (module smoke.s3bi_MOD)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
'''


def test_positive_anl():
    global POS
    p, ll = check_positive_dual("struct_callee_get", r'''(anl 1
  (module smoke.s3bi_pos_struct)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder)) (ret u32) (effects alloc)
    (let v (call.fn (get h f)))
    (drop h)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let r (call take h))
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=15)
    check_lower_metadata(
        "struct_callee_get", p,
        ("(capture.env (borrow-mut r0 $x))", "(make.struct Holder",
         "(move $h)", "(call take %", "(drop $h)"),
        ("region.open", "region.close", "borrow.shared", "borrow.mut",
         "loan.end"))

    check_positive_dual("enum_match_callee", r'''(anl 1
  (module smoke.s3bi_pos_enum)
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b))
  (fn take (params (h E)) (ret u32) (effects alloc)
    (let v (match h
             (a f2) (do (let r (call.fn f2)) (drop f2) r)
             (b) (const u32 0)))
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let r (call take e))
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=15)

    check_positive_dual("array_index_callee", r'''(anl 1
  (module smoke.s3bi_pos_array)
  (fn take (params (a (array (closure (regions r) (params) (ret u32) (effects)
                                       (captures (borrow-mut r u32))) 1)))
    (ret u32) (effects alloc)
    (let v (with-slice-mut a 0 1 s
      (with-index-mut s (const u64 0) (r)
        (do
          (let g (deref r))
          (let z (call.fn g))
          (drop g)
          z)
        (const u32 0))))
    (drop a)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let a (array (closure (regions r) (params) (ret u32) (effects)
                            (captures (borrow-mut r u32))) f))
    (let r (call take a))
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=15)

    check_positive_dual("nested_struct_mixed_copy", r'''(anl 1
  (module smoke.s3bi_pos_nested)
  (type struct Inner
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (copy u32) (borrow-mut r u32)))))
  (type struct Outer (field inner Inner))
  (fn take (params (o Outer)) (ret u32) (effects alloc)
    (let inner2 (get o inner))
    (let v (call.fn (get inner2 f)))
    (drop inner2)
    (drop o)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let k (const u32 2))
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures k (borrow-mut x))
              (write x (add (deref x) (add k (const u32 1))))
              (return (deref x))))
    (let iv (make Inner (field f f)))
    (let o (make Outer (field inner iv)))
    (let r (call take o))
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=14)

    check_positive_dual("struct_match_callee", r'''(anl 1
  (module smoke.s3bi_pos_smatch)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder)) (ret u32) (effects alloc)
    (let r (match h
             (Holder (field f f2)) (do (let v (call.fn f2)) (drop f2) v)))
    (return r))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let r (call take h))
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=15)

    check_positive_dual("chain_three_functions", r'''(anl 1
  (module smoke.s3bi_pos_chain)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder)) (ret u32) (effects alloc)
    (let v (call.fn (get h f)))
    (drop h)
    (return v))
  (fn mid (params (h Holder)) (ret u32) (effects alloc)
    (let v (call take h))
    (return v))
  (fn top (params (h Holder)) (ret u32) (effects alloc)
    (let v (call mid h))
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 9)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let r (call top h))
    (set x (const u32 20))
    (return (add r x))))
''', expected_ret=30)

    check_positive_dual("multiple_calls_before_passing", r'''(anl 1
  (module smoke.s3bi_pos_multicall)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder)) (ret u32) (effects alloc)
    (let v (call.fn (get h f)))
    (drop h)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 1)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let a (call.fn (get h f)))
    (let b (call.fn (get h f)))
    (let r (call take h))
    (set x (const u32 10))
    (return (add a (add b (add r x))))))
''', expected_ret=19)

    check_positive_dual("direct_closure_and_aggregate_args", r'''(anl 1
  (module smoke.s3bi_pos_mixed_args)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take2 (params (g (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32))))
                    (h Holder))
    (ret u32) (effects alloc)
    (let a (call.fn g))
    (let b (call.fn (get h f)))
    (drop g)
    (drop h)
    (return (add a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 10))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 2)))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (borrow-mut y))
              (write y (add (deref y) (const u32 3)))
              (return (deref y))))
    (let h (make Holder (field f f)))
    (let r (call take2 g h))
    (set x (const u32 20))
    (set y (const u32 30))
    (return (add r (add x y)))))
''', expected_ret=66)

    check_positive_dual("callee_scope_auto_drop", r'''(anl 1
  (module smoke.s3bi_pos_autodrop)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder)) (ret u32) (effects alloc)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let r (call take h))
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=10)

    check_positive_dual("multi_closure_array_drop", r'''(anl 1
  (module smoke.s3bi_pos_multi_array)
  (fn drop2 (params (a (array (closure (regions r) (params) (ret u32) (effects)
                                         (captures (borrow-mut r u32))) 2)))
    (ret u32) (effects alloc)
    (drop a)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 2))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (borrow-mut y))
              (return (deref y))))
    (let a (array (closure (regions r) (params) (ret u32) (effects)
                            (captures (borrow-mut r u32))) f g))
    (let r (call drop2 a))
    (set x (const u32 5))
    (set y (const u32 6))
    (return (add r (add x y)))))
''', expected_ret=11)

    check_positive_dual("multi_closure_struct_drop", r'''(anl 1
  (module smoke.s3bi_pos_multi_struct)
  (type struct Holder2
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32))))
    (field g (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn drop2 (params (h Holder2)) (ret u32) (effects alloc)
    (drop h)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 2))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (borrow-mut y))
              (return (deref y))))
    (let h (make Holder2 (field f f) (field g g)))
    (let r (call drop2 h))
    (set x (const u32 5))
    (set y (const u32 6))
    (return (add r (add x y)))))
''', expected_ret=11)

    check_positive_dual("closure_callee_param_aggregate", r'''(anl 1
  (module smoke.s3bi_pos_closure_caller)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let k (const u32 2))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let g (closure (params (h2 Holder)) (ret u32) (effects) (captures k)
              (let v (call.fn (get h2 f)))
              (drop h2)
              (return (add v k))))
    (let r (call.fn g h))
    (drop g)
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=17)

    check_positive_dual("fnref_call_indirect_aggregate", r'''(anl 1
  (module smoke.s3bi_pos_fnref)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder)) (ret u32) (effects alloc)
    (let v (call.fn (get h f)))
    (drop h)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 9)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let g (fnref take))
    (let r (call.fn g h))
    (set x (const u32 20))
    (return (add r x))))
''', expected_ret=30)

    check_positive_dual("noncopy_source_reuse", r'''(anl 1
  (module smoke.s3bi_pos_noncopy)
  (type struct S (field x u32))
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r S)))))
  (fn take (params (h Holder)) (ret u32) (effects alloc)
    (let v (call.fn (get h f)))
    (drop h)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1))))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut s))
              (return (get s x))))
    (let h (make Holder (field f f)))
    (let r (call take h))
    (set s (make S (field x (const u32 10))))
    (return (add r (get s x)))))
''', expected_ret=11)

    # Cross-module import rewriting: imported aggregate type and consuming
    # function; caller constructs, passes by value and reuses the source.
    d = TMP / "import_agg"
    d.mkdir(parents=True, exist_ok=True)
    (d / "lib.anl").write_text(r'''(anl 1
  (module smoke.s3bi_imp_lib)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder)) (ret u32) (effects alloc)
    (let v (call.fn (get h f)))
    (drop h)
    (return v)))
''', encoding="utf-8")
    main_p = d / "main.anl"
    main_p.write_text(r'''(anl 1
  (module smoke.s3bi_imp_main)
  (import "lib.anl" (only Holder take))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let r (call take h))
    (set x (const u32 10))
    (return (add r x))))
''', encoding="utf-8")
    rc = run([ANLANG, "check", main_p])
    if rc.returncode != 0 or b"check ok:" not in rc.stdout or rc.stderr:
        fail("import_agg: check failed", rc.stdout, rc.stderr)
    low = run([ANLANG, "lower", main_p])
    if low.returncode != 0 or low.stderr:
        fail("import_agg: lower failed", low.stderr)
    ltext = low.stdout.decode("utf-8", "replace")
    for needle in ("(type struct smoke__s3bi_imp_lib__Holder",
                   "(fn smoke__s3bi_imp_lib__take",
                   "(move $"):
        if needle not in ltext:
            fail("import_agg: rewrite metadata missing", needle, ltext)
    for token in ("region.open", "region.close", "borrow.shared",
                  "borrow.mut", "loan.end"):
        if token in ltext:
            fail("import_agg: lowered runtime region/loan op", token)
    ri = run([ANLANG, "run", main_p])
    if ri.returncode != 0 or ri.stdout != b"15\n" or ri.stderr:
        fail("import_agg: interpreter mismatch", ri.stdout, ri.stderr)
    exe = TMP / "import_agg.bin"
    rb = run([ANLANG, "build", main_p, "-o", exe])
    if rb.returncode != 0 or not exe.exists():
        fail("import_agg: build failed", rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    if rn.returncode != 15 or rn.stdout != b"" or rn.stderr:
        fail("import_agg: native mismatch", f"rc={rn.returncode}",
             "stdout=" + repr(rn.stdout), "stderr=" + repr(rn.stderr))
    ll1 = run([ANLANG, "emit-llvm", main_p])
    ll2 = run([ANLANG, "emit-llvm", main_p])
    if ll1.returncode != 0 or ll1.stdout != ll2.stdout or not ll1.stdout:
        fail("import_agg: emit-llvm determinism failed")
    POS += 1


def test_positive_core():
    p, ll = check_positive_dual("core_aggregate_call", r'''(anlir 1
  (module smoke.s3bi_core_pos)
  (types
    (type struct H
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))))
  (functions
    (fn use
      (params (h H)) (ret u32) (effects alloc)
      (locals (v u32))
      (blocks
        (block @entry
          (let %0 (call.closure (field $h f)))
          (store $v %0)
          (drop $h)
          (let %1 (copy $v))
          (drop $v)
          (return %1))))
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32) (h H) (res u32))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (store $x %0)
          (let %1 (capture.env (borrow-mut r $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2es3bi_core_pos__0))
          (let %3 (make.struct H (field f %2)))
          (store $h %3)
          (let %4 (move $h))
          (let %5 (call use %4))
          (store $res %5)
          (let %6 (const u32 9))
          (let %7 (move $x))
          (drop %7)
          (store $x %6)
          (let %8 (copy $res))
          (let %9 (copy $x))
          (let %10 (arith wrap add u32 %8 %9))
          (drop $res)
          (drop $x)
          (return %10))))
    (fn anl_closure_smoke_2es3bi_core_pos__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $e 0))
          (let %1 (const u32 4))
          (store (deref %0) %1)
          (let %2 (copy (deref %0)))
          (return %2))))))
''', expected_ret=13, filename="main.anlir")

    check_positive_dual("core_aggregate_drop_only", r'''(anlir 1
  (module smoke.s3bi_core_drop)
  (types
    (type struct H
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))))
  (functions
    (fn use
      (params (h H)) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (drop $h)
          (let %0 (const u32 7))
          (return %0))))
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32) (h H) (res u32))
      (blocks
        (block @entry
          (let %0 (const u32 2))
          (store $x %0)
          (let %1 (capture.env (borrow-mut r $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2es3bi_core_drop__0))
          (let %3 (make.struct H (field f %2)))
          (store $h %3)
          (let %4 (move $h))
          (let %5 (call use %4))
          (store $res %5)
          (let %6 (copy $x))
          (let %7 (arith wrap add u32 %6 %5))
          (drop $res)
          (drop $x)
          (return %7))))
    (fn anl_closure_smoke_2es3bi_core_drop__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $e 0))
          (let %1 (const u32 0))
          (return %1))))))
''', expected_ret=9, filename="main.anlir")


def test_negative():
    global NEG, CMD_COUNT
    header = STRUCT_HEADER.replace("MOD", "neg_src")
    take_prefix = r'''  (fn take (params (h Holder)) (ret u32) (effects alloc)
    (drop h)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let h (make Holder (field f f)))
'''

    # Caller use-after-move of the passed aggregate.
    expect_reject("caller_use_after_move_drop",
                  header + take_prefix.replace("neg_src", "uam_drop") +
                  "    (let r (call take h))\n"
                  "    (drop h)\n"
                  "    (return r)))\n",
                  "E_INIT_READ", "V1", "use of moved local")
    expect_reject("caller_use_after_move_read",
                  header + take_prefix.replace("neg_src", "uam_read") +
                  "    (let r (call take h))\n"
                  "    (let y h)\n"
                  "    (drop y)\n"
                  "    (return r)))\n",
                  "E_INIT_READ", "V1", "use of moved local")

    # Callee return escape and storing into an escaping aggregate.
    expect_reject("callee_return_escape", r'''(anl 1
  (module smoke.s3bi_neg_ret)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder)) (ret Holder) (effects alloc)
    (return h))
  (fn main (params) (ret u32) (effects abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    expect_reject("callee_escape_aggregate", r'''(anl 1
  (module smoke.s3bi_neg_esco)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (type struct Wrap (field inner Holder))
  (fn take (params (h Holder)) (ret Wrap) (effects alloc)
    (let w (make Wrap (field inner h)))
    (return w))
  (fn main (params) (ret u32) (effects abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    # Caller source read/write/drop/shared-borrow conflicts while the loan is
    # active, and a direct source argument conflict in the same call.
    for label, body in (
            ("source_read_while_live",
             "(let y x)\n    (drop h)\n    (return y)"),
            ("source_set_while_live",
             "(set x (const u32 2))\n    (drop h)\n    (return x)"),
            ("source_drop_while_live",
             "(drop x)\n    (drop h)\n    (return (const u32 0))"),
            ("source_shared_borrow_while_live",
             "(let y (with-borrow x b (deref b)))\n    (drop h)\n"
             "    (return y)")):
        expect_reject(label, STRUCT_HEADER.replace("MOD", label) +
                      "  (fn main (params) (ret u32) (effects alloc)\n"
                      "    (let x (const u32 1))\n"
                      "    (let f (closure (params) (ret u32) (effects) "
                      "(captures (borrow-mut x))\n"
                      "              (return (deref x))))\n"
                      "    (let h (make Holder (field f f)))\n    " +
                      body + "))\n",
                      "E_LOAN_CONFLICT", "ANL",
                      "place conflicts with an active loan")

    expect_reject("source_noncopy_move_while_live", r'''(anl 1
  (module smoke.s3bi_neg_srcmove)
  (type struct S (field x u32))
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r S)))))
  (fn take (params (h Holder)) (ret u32) (effects alloc)
    (drop h)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1))))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut s))
              (return (get s x))))
    (let h (make Holder (field f f)))
    (let s2 s)
    (let r (call take h))
    (drop s2)
    (return r)))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    expect_reject("source_conflict_in_call_args", r'''(anl 1
  (module smoke.s3bi_neg_argconf)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take2 (params (h Holder) (y u32)) (ret u32) (effects alloc)
    (drop h)
    (return y))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let r (call take2 h x))
    (return r)))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    # Single-closure extraction from a multi-closure aggregate parameter
    # stays rejected for get/match/index-style extraction.
    expect_reject("multi_extract_param_struct", r'''(anl 1
  (module smoke.s3bi_neg_multi_struct)
  (type struct Holder2
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32))))
    (field g (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder2)) (ret u32) (effects alloc)
    (let c (get h f))
    (let v (call.fn c))
    (drop c)
    (drop h)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 2))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (borrow-mut y))
              (return (deref y))))
    (let h (make Holder2 (field f f) (field g g)))
    (let r (call take h))
    (return r)))
''', "E_UNSUPPORTED", "TYPE", MULTI_EXTRACT_MSG)

    expect_reject("multi_extract_param_array", r'''(anl 1
  (module smoke.s3bi_neg_multi_array)
  (fn take (params (a (array (closure (regions r) (params) (ret u32) (effects)
                                       (captures (borrow-mut r u32))) 2)))
    (ret u32) (effects alloc)
    (let v (with-slice-mut a 0 2 s
      (with-index-mut s (const u64 0) (r)
        (do
          (let g (deref r))
          (let z (call.fn g))
          (drop g)
          z)
        (const u32 0))))
    (drop a)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 2))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (borrow-mut y))
              (return (deref y))))
    (let a (array (closure (regions r) (params) (ret u32) (effects)
                            (captures (borrow-mut r u32))) f g))
    (let r (call take a))
    (return r)))
''', "E_UNSUPPORTED", "TYPE", MULTI_EXTRACT_MSG)

    expect_reject("multi_extract_param_enum_match", r'''(anl 1
  (module smoke.s3bi_neg_multi_match)
  (type enum E
    (variant a
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))
      (field g (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32)))))
    (variant b))
  (fn take (params (h E)) (ret u32) (effects alloc)
    (let v (match h
             (a f2 g2) (do (let r (call.fn f2)) (drop f2) (drop g2) r)
             (b) (const u32 0)))
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 2))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (borrow-mut y))
              (return (deref y))))
    (let e (make E a (field f f) (field g g)))
    (let r (call take e))
    (return r)))
''', "E_UNSUPPORTED", "TYPE", MULTI_EXTRACT_MSG)

    # call.trait / call.dyn aggregate arguments remain rejected.
    expect_reject("call_trait_aggregate_rejected", r'''(anl 1
  (module smoke.s3bi_neg_trait)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (trait T
    (fn use (params (h Holder)) (ret u32) (effects alloc)))
  (impl T u32
    (fn use (params (h Holder)) (ret u32) (effects alloc)
      (drop h)
      (return (const u32 0))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (return (call.trait (T u32) use h))))
''', "E_UNSUPPORTED", "TYPE", UNSUPPORTED_CALL_MSG)

    expect_reject("call_dyn_aggregate_rejected", r'''(anl 1
  (module smoke.s3bi_neg_dyn)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (trait T
    (fn use (params (h Holder)) (ret u32) (effects alloc)))
  (impl T u32
    (fn use (params (h Holder)) (ret u32) (effects alloc)
      (drop h)
      (return (const u32 0))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let d (dyn.make T (const u32 0)))
    (return (call.dyn T use d h))))
''', "E_UNSUPPORTED", "TYPE", UNSUPPORTED_CALL_MSG)

    # By-value and shared-borrow aggregate capture rejections are unchanged.
    agg_header = STRUCT_HEADER.replace("MOD", "neg_cap") + r'''  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let h (make Holder (field f f)))
'''
    expect_reject("capture_aggregate_by_value",
                  agg_header + r'''    (let g (closure (params) (ret u32) (effects) (captures h)
              (return (const u32 0))))
    (drop g)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", NESTED_MSG)
    expect_reject("capture_aggregate_shared_borrow",
                  agg_header + r'''    (let g (closure (params) (ret u32) (effects) (captures (borrow h))
              (return (const u32 0))))
    (drop g)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", NESTED_MSG)

    # Public .anh/C ABI/trait/coro/generic closure rejections stay intact.
    expect_reject("export_c_closure", r'''(anl 1
  (module smoke.s3bi_neg_export)
  (fn cb (params (f (closure (regions r) (params u32) (ret u32) (effects)
                                (captures (borrow-mut r u32)))))
    (ret u32) (effects) (export c)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
       "closure type is not allowed in C ABI signatures")

    expect_reject("trait_closure", r'''(anl 1
  (module smoke.s3bi_neg_trait_sig)
  (trait T (fn m (params (f (closure (regions r)
                                    (params u32) (ret u32) (effects)
                                    (captures (borrow-mut r u32)))))
                       (ret u32) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "closure types are not allowed in trait signatures in this version")

    expect_reject("coro_body_closure", r'''(anl 1
  (module smoke.s3bi_neg_coro)
  (coro c (params) (ret i64) (yield i64) (effects) (alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (drop f)
    (yield (const i64 1))
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", "closure is not supported inside coro")

    expect_reject("generic_closure", r'''(anl 1
  (module smoke.s3bi_neg_generic)
  (fn use (type-params (T))
    (params (x T)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (const u32 0))))
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "generic closures are not supported in this version")

    pub = write_case("neg_public", "main.anl", r'''(anl 1
  (module smoke.s3bi_neg_public)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder)) (ret u32) (effects alloc)
    (drop h)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
    for cmd in ("anh", "anhi"):
        r = run([ANLANG, cmd, pub])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if (r.returncode != 1 or "E_UNSUPPORTED [INTERFACE]" not in text or
                "closure types are not allowed in module interfaces in this "
                "version" not in text):
            fail(f"public interface {cmd} aggregate closure rejection failed",
                 text)
    NEG += 1

    # Command-matrix consistency for a passed-aggregate use-after-move.
    p = write_case("neg_matrix", "main.anl",
                   header + take_prefix.replace("neg_src", "matrix") +
                   "    (let r (call take h))\n"
                   "    (drop h)\n"
                   "    (return r)))\n")
    expected_re = r"^E_INIT_READ \[V1\] at \d+:\d+: use of moved local$"
    for cmd in ("check", "run", "native-run"):
        r = run([ANLANG, cmd, p])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        first = text.splitlines()[0] if text.splitlines() else ""
        if r.returncode != 1 or not re.match(expected_re, first):
            fail(f"matrix/{cmd}: rejection mismatch", text)
        if cmd == "run" and r.stdout:
            fail(f"matrix/{cmd}: printed program stdout", r.stdout)
        CMD_COUNT += 1
    NEG += 1

    # Core `.anlir` negatives.
    core_pos = r'''(anlir 1
  (module smoke.s3bi_core_MOD)
  (types
    (type struct H
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))))
  (functions
    (fn use
      (params (h H)) (ret u32) (effects alloc)
      (locals (v u32))
      (blocks
        (block @entry
          (let %0 (call.closure (field $h f)))
          (store $v %0)
          (drop $h)
          (let %1 (copy $v))
          (drop $v)
          (return %1))))
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32) (h H) (res u32))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (store $x %0)
          (let %1 (capture.env (borrow-mut r $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2es3bi_core_MOD__0))
          (let %3 (make.struct H (field f %2)))
          (store $h %3)
          (let %4 (move $h))
          (let %5 (call use %4))
          (store $res %5)
          (let %6 (const u32 9))
          (let %7 (move $x))
          (drop %7)
          (store $x %6)
          (let %8 (copy $res))
          (let %9 (copy $x))
          (let %10 (arith wrap add u32 %8 %9))
          (drop $res)
          (drop $x)
          (return %10))))
    (fn anl_closure_smoke_2es3bi_core_MOD__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $e 0))
          (let %1 (const u32 4))
          (store (deref %0) %1)
          (let %2 (copy (deref %0)))
          (return %2))))))
'''
    expect_reject("core_callee_unconsumed",
                  core_pos.replace("MOD", "unc").replace(
                      "          (drop $h)\n", ""),
                  "E_UNCONSUMED_VALUE", "V4",
                  "owned local is not consumed before return",
                  filename="main.anlir", core=True)
    expect_reject("core_caller_use_after_move",
                  core_pos.replace("MOD", "uam").replace(
                      "          (let %5 (call use %4))\n",
                      "          (let %5 (call use %4))\n"
                      "          (drop $h)\n"),
                  "E_INIT_READ", "V1", "use of moved local",
                  filename="main.anlir", core=True)
    expect_reject("core_source_conflict_before_call",
                  core_pos.replace("MOD", "conf").replace(
                      "          (let %5 (call use %4))\n",
                      "          (let %20 (copy $x))\n"
                      "          (let %5 (call use %4))\n"),
                  "E_LOAN_CONFLICT", "V5",
                  "place conflicts with an active loan",
                  filename="main.anlir", core=True)
    expect_reject("core_return_param_escape", r'''(anlir 1
  (module smoke.s3bi_core_escape)
  (types
    (type struct H
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))))
  (functions
    (fn use
      (params (h H)) (ret H) (effects alloc)
      (blocks
        (block @entry
          (let %0 (move $h))
          (return %0))))
    (fn main (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 0))
          (return %0))))))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r", filename="main.anlir", core=True)
    expect_reject("core_multi_extract_parameter", r'''(anlir 1
  (module smoke.s3bi_core_multi)
  (types
    (type struct H2
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))
      (field g (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))))
  (functions
    (fn use
      (params (h H2)) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (move (field $h f)))
          (drop %0)
          (drop $h)
          (let %1 (const u32 0))
          (return %1))))
    (fn main (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 0))
          (return %0))))))
''', "E_UNSUPPORTED", "TYPE", MULTI_EXTRACT_MSG,
                  filename="main.anlir", core=True)


def test_no_closure_stability():
    global NEG
    src = r'''(anl 1
  (module baseline.clos)
  (fn add1 (params (x u32)) (ret u32) (effects)
    (return (add x (const u32 1))))
  (fn apply (params (f (fn (params u32) (ret u32) (effects))) (x u32)) (ret u32) (effects)
    (return (call.fn f x)))
  (fn main (params) (ret u32) (effects)
    (let a (call apply (fnref add1) (const u32 4)))
    (return (call.fn (fnref add1) a))))
'''
    p = write_case("no_closure_stable", "main.anl", src)
    ll = run([ANLANG, "emit-llvm", p])
    ah = run([ANLANG, "anh", p])
    if ll.returncode != 0 or ah.returncode != 0:
        fail("no-closure baseline failed", ll.stderr, ah.stderr)
    ll_hash = hashlib.sha256(ll.stdout).hexdigest()
    ah_hash = hashlib.sha256(ah.stdout).hexdigest()
    if ll_hash != "7b1d2a95e755e816fad35125f55b5f779abe789f4a133f8110499167f9d4dc71":
        fail("no-closure emit-llvm bytes changed", ll_hash)
    if ah_hash != "924a574af77b40fc5ef647b0d4bfc398633d07a5f7e38f670441300403d5fd0d":
        fail("no-closure .anh bytes changed", ah_hash)
    for token in (b"(closure", b"closure.make", b"call.closure",
                  b"closures_codegen"):
        if token in ll.stdout or token in ah.stdout:
            fail("no-closure output leaked closure token", token)
    NEG += 1


def test_wiring():
    global WIRING
    checks = [
        ("Makefile target", ROOT / "Makefile",
         ("closures-borrow-mut-agg-arg-test:",
          "tests/closures_borrow_mut_agg_arg_smoke.py")),
        ("CI workflow", ROOT / ".github" / "workflows" / "ci.yml",
         ("make closures-borrow-mut-agg-arg-test",)),
        ("check_sync", ROOT / "scripts" / "check_sync.py",
         ("closures-borrow-mut-agg-arg-test",
          "tests/closures_borrow_mut_agg_arg_smoke.py",
          "CLOSURES_BORROW_MUT_AGG_ARG_OK")),
        ("docs_drift", ROOT / "tests" / "docs_drift_smoke.py",
         ("closures-borrow-mut-agg-arg-test",
          "tests/closures_borrow_mut_agg_arg_smoke.py",
          "CLOSURES_BORROW_MUT_AGG_ARG_OK")),
        ("AI_TOOLING", ROOT / "docs" / "AI_TOOLING.md",
         ("make closures-borrow-mut-agg-arg-test",
          "tests/closures_borrow_mut_agg_arg_smoke.py",
          "CLOSURES_BORROW_MUT_AGG_ARG_OK")),
        ("CLOSURES", ROOT / "docs" / "CLOSURES.md",
         ("make closures-borrow-mut-agg-arg-test",
          "tests/closures_borrow_mut_agg_arg_smoke.py",
          "CLOSURES_BORROW_MUT_AGG_ARG_OK", "S3b-i")),
        ("LANGUAGE_COMPLETION", ROOT / "docs" / "LANGUAGE_COMPLETION.md",
         ("make closures-borrow-mut-agg-arg-test",
          "tests/closures_borrow_mut_agg_arg_smoke.py",
          "CLOSURES_BORROW_MUT_AGG_ARG_OK", "S3b-i")),
        ("CHANGELOG", ROOT / "CHANGELOG.md",
         ("closures-borrow-mut-agg-arg-test",)),
        ("anlang-dev skill", ROOT / ".claude" / "skills" / "anlang-dev" /
         "SKILL.md", ("closures-borrow-mut-agg-arg-test",)),
        ("anlang skill", ROOT / ".claude" / "skills" / "anlang" /
         "SKILL.md", ("closures-borrow-mut-agg-arg-test",)),
        ("ANL_FORMAT", ROOT / "docs" / "ANL_FORMAT.md",
         ("S3b-i", "closures-borrow-mut-agg-arg-test")),
        ("CORE_IR", ROOT / "docs" / "CORE_IR.md",
         ("S3b-i",)),
        ("VALIDATOR", ROOT / "docs" / "VALIDATOR.md",
         ("S3b-i",)),
        ("LLVM_BACKEND", ROOT / "docs" / "LLVM_BACKEND.md",
         ("S3b-i",)),
    ]
    for label, path, needles in checks:
        if not path.is_file():
            fail(f"wiring: missing {label}: {path}")
        text = path.read_text(encoding="utf-8")
        for needle in needles:
            if needle not in text:
                fail(f"wiring: {label} missing {needle!r}", str(path))
        WIRING += 1


def main():
    test_positive_anl()
    test_positive_core()
    test_negative()
    test_no_closure_stability()
    test_wiring()
    print(f"closures borrow mut agg arg smoke ok ({POS} positives, {NEG} "
          f"negatives, {CORE_NEG} core negatives, {CMD_COUNT} command checks, "
          f"{WIRING} wiring checks)")
    print("CLOSURES_BORROW_MUT_AGG_ARG_OK")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
