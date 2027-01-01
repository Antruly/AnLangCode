#!/usr/bin/env python3
"""S3b-g outer closure move-capture of borrow-mut closure aggregates gate.

Covers:
- an outer closure `(captures (move h))` capturing a direct local aggregate
  (struct field, enum payload or fixed array element) that holds a
  `(borrow-mut x)` closure, with the transferred exclusive loan on `x` living
  exactly as long as the outer closure;
- calling the contained closure through the struct field inside the outer
  lift body (`(call.fn (get h f))`), repeated calls, mixed Copy captures,
  nested struct-in-struct aggregates, outer closures stored back into local
  aggregates and extracted;
- outer drop vs consumption: `(drop g)` and cross-function consumption via
  `call` of an outer closure whose parameter type carries `(captures (move
  Holder))`, with source reuse (`set`/read/second capture) only after the
  outer closure is dropped or consumed;
- stable rejections for source read/write/drop/shared-borrow and second
  exclusive capture while the outer closure is alive, double drop, use after
  move, by-value and shared-borrow capture of such aggregates, aggregate
  call arguments (S3b-i now accepts direct local aggregate arguments), outer closure return escape, lift-body aggregate move
  capture, storing borrow-mut closures into owned capture slots via `set`,
  and move-out extraction (`get`/`match`/slice deref) from move captures;
- direct `.anlir` positives (drop-only and field-call lift bodies) and Core
  negatives (source conflict, double drop, use after move, unconsumed outer
  closure, outer closure return escape), import rewrite, interpreter vs LLVM
  native line-by-line parity with ASan/LSan clean runs, deterministic
  emit-llvm SHA-256, lower metadata checks without runtime region/loan
  instructions, no unsupported alias attributes and no-closure IR/`.anh`
  byte stability.
Prints CLOSURES_BORROW_MUT_OUTER_AGG_OK and
`closures borrow mut outer agg smoke ok` on success.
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

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-borrow-mut-outer-agg-",
                            dir="/tmp"))
POS = 0
NEG = 0
CORE_NEG = 0
CMD_COUNT = 0

NESTED_MSG = ("nested closure captures of borrow-mut closures are not "
              "supported in this version")
MOVE_OUT_MSG = ("cannot move out of owned closure capture; use set or "
                "return a copied value")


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
    h2 = hashlib.sha256(ll1.stdout).hexdigest()
    if len(h1) != 64 or h1 != h2:
        fail(f"{label}: emit-llvm SHA-256 mismatch", h1, h2)
    POS += 1
    return p, ll1.stdout


def test_positive_outer_agg():
    p, ll = check_positive_dual("struct_move_capture", r'''(anl 1
  (module smoke.boa_struct)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let g (closure (params) (ret u32) (effects) (captures (move h))
              (let r (call.fn (get h f)))
              (return r)))
    (let a (call.fn g))
    (let b (call.fn g))
    (drop g)
    (set x (const u32 100))
    (return (add a (add b x)))))
''', expected_ret=114)
    for token in (b"region.open", b"region.close", b"borrow.shared",
                  b"borrow.mut", b"loan.end"):
        if token in ll:
            fail("struct_move_capture: lowered runtime region/loan op", token)
    for token in (b"noalias", b"dereferenceable", b"nonnull"):
        if token in ll:
            fail("struct_move_capture: unsupported alias attribute", token)
    low = run([ANLANG, "lower", p])
    ltext = low.stdout.decode("utf-8", "replace")
    if low.returncode != 0 or low.stderr:
        fail("struct_move_capture: lower failed", low.stderr)
    for needle in ("(capture.env (borrow-mut r0 $x))",
                   "(capture.env (move $h))", "(closure.make",
                   "(make.struct Holder", "(closure.drop"):
        if needle not in ltext:
            fail("struct_move_capture: lowered Core missing metadata", needle,
                 ltext)
    for needle in ("region.open", "region.close", "borrow.shared",
                   "borrow.mut", "loan.end"):
        if needle in ltext:
            fail("struct_move_capture: lowered Core used runtime region/loan "
                 "op", needle)

    check_positive_dual("struct_consume_via_call", r'''(anl 1
  (module smoke.boa_consume)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (g (closure (params) (ret u32) (effects)
                               (captures (move Holder))))) (ret u32)
    (effects alloc)
    (let v (call.fn g))
    (drop g)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let g (closure (params) (ret u32) (effects) (captures (move h))
              (let r (call.fn (get h f)))
              (return r)))
    (let v (call take g))
    (set x (const u32 100))
    (return (add v x))))
''', expected_ret=105)

    check_positive_dual("enum_move_capture", r'''(anl 1
  (module smoke.boa_enum)
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let g (closure (params) (ret u32) (effects) (captures (move e))
              (return (const u32 0))))
    (let a (call.fn g))
    (drop g)
    (set x (const u32 100))
    (return (add a x))))
''', expected_ret=100)

    check_positive_dual("enum_consume_via_call", r'''(anl 1
  (module smoke.boa_enum_consume)
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b))
  (fn take (params (g (closure (params) (ret u32) (effects)
                               (captures (move E))))) (ret u32)
    (effects alloc)
    (drop g)
    (return (const u32 7)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let g (closure (params) (ret u32) (effects) (captures (move e))
              (return (const u32 0))))
    (let v (call take g))
    (set x (const u32 100))
    (return (add v x))))
''', expected_ret=107)

    check_positive_dual("array_move_capture", r'''(anl 1
  (module smoke.boa_array)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let arr (array (closure (regions r) (params) (ret u32) (effects)
                             (captures (borrow-mut r u32))) f))
    (let g (closure (params) (ret u32) (effects) (captures (move arr))
              (return (const u32 0))))
    (let a (call.fn g))
    (drop g)
    (set x (const u32 100))
    (return (add a x))))
''', expected_ret=100)

    check_positive_dual("mixed_captures_outer", r'''(anl 1
  (module smoke.boa_mixed)
  (type struct Holder
    (field f (closure (regions r) (params u32) (ret u32) (effects)
                      (captures (copy u32) (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let k (const u32 10))
    (let x (const u32 1))
    (let f (closure (params (y u32)) (ret u32) (effects)
              (captures k (borrow-mut x))
              (write x (add (deref x) (add y k)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let g (closure (params) (ret u32) (effects) (captures (move h) k)
              (let r (call.fn (get h f) k))
              (return r)))
    (let a (call.fn g))
    (drop g)
    (set x (const u32 100))
    (return (add a (add x k)))))
''', expected_ret=131)

    check_positive_dual("nested_aggregate_capture", r'''(anl 1
  (module smoke.boa_nested)
  (type struct Inner
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (type struct Outer (field inner Inner))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let inner (make Inner (field f f)))
    (let h (make Outer (field inner inner)))
    (let g (closure (params) (ret u32) (effects) (captures (move h))
              (return (const u32 0))))
    (drop g)
    (set x (const u32 100))
    (return x)))
''', expected_ret=100)

    # Outer closure stored back into a local aggregate and extracted again.
    check_positive_dual("outer_closure_in_aggregate", r'''(anl 1
  (module smoke.boa_in_agg)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (type struct Wrap
    (field g (closure (params) (ret u32) (effects) (captures (move Holder)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let g (closure (params) (ret u32) (effects) (captures (move h))
              (let r (call.fn (get h f)))
              (return r)))
    (let w (make Wrap (field g g)))
    (let g2 (get w g))
    (let a (call.fn g2))
    (let b (call.fn g2))
    (drop g2)
    (drop w)
    (set x (const u32 100))
    (return (add a (add b x)))))
''', expected_ret=114)

    # Import rewrite: imported module builds the aggregate, move-captures it
    # into an outer closure, calls through the field, drops and reuses.
    d = TMP / "import_case"
    d.mkdir(parents=True, exist_ok=True)
    lib_src = r'''(anl 1
  (module smoke.boa_lib)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn bump (params (x u32)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 3)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let g (closure (params) (ret u32) (effects) (captures (move h))
              (let r (call.fn (get h f)))
              (return r)))
    (let r (call.fn g))
    (drop g)
    (let y x)
    (return (add r y))))
'''
    (d / "lib.anl").write_text(lib_src, encoding="utf-8")
    main_dir = TMP / "import_main"
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "lib.anl").write_text(lib_src, encoding="utf-8")
    main = main_dir / "main.anl"
    main.write_text(r'''(anl 1
  (module smoke.boa_main)
  (import "lib.anl" (only bump))
  (fn main (params) (ret u32) (effects alloc)
    (return (call bump (const u32 4)))))
''', encoding="utf-8")
    ri = run([ANLANG, "run", main])
    if ri.returncode != 0 or ri.stdout != b"14\n" or ri.stderr:
        fail("import outer aggregate closure interpreter mismatch", ri.stdout,
             ri.stderr)
    exe = TMP / "import_main.bin"
    rb = run([ANLANG, "build", main, "-o", exe])
    if rb.returncode != 0 or not exe.exists():
        fail("import outer aggregate closure build failed", rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    if rn.returncode != 14 or rn.stdout != b"" or rn.stderr:
        fail("import outer aggregate closure native mismatch",
             f"rc={rn.returncode}", "stdout=" + repr(rn.stdout),
             "stderr=" + repr(rn.stderr))
    global POS
    POS += 1

    check_positive_dual("aggregate_call_argument", r'''(anl 1
  (module smoke.boa_pos_agg_arg)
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


def test_positive_core():
    check_positive_dual("core_outer_drop_only", r'''(anlir 1
  (module smoke.boa_core_drop)
  (types
    (type struct H
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))))
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32) (h H)
              (g (closure (params) (ret u32) (effects) (captures (move H))))
              (a u32))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (store $x %0)
          (let %1 (capture.env (borrow-mut r $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2eboa_core_drop__0))
          (let %3 (make.struct H (field f %2)))
          (store $h %3)
          (let %4 (capture.env (move $h)))
          (let %5 (closure.make %4 anl_closure_smoke_2eboa_core_drop__1))
          (store $g %5)
          (let %6 (call.closure $g))
          (store $a %6)
          (closure.drop $g)
          (let %7 (copy $x))
          (let %8 (copy $a))
          (let %9 (arith wrap add u32 %8 %7))
          (drop $a)
          (drop $x)
          (return %9))))
    (fn anl_closure_smoke_2eboa_core_drop__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $e 0))
          (let %1 (const u32 9))
          (store (deref %0) %1)
          (let %2 (copy (deref %0)))
          (return %2))))
    (fn anl_closure_smoke_2eboa_core_drop__1
      (params (e (capture-env (move H))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $e 0))
          (drop %0)
          (let %1 (const u32 0))
          (return %1))))))
''', expected_ret=1, filename="main.anlir")

    check_positive_dual("core_outer_field_call", r'''(anlir 1
  (module smoke.boa_core_call)
  (types
    (type struct H
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))))
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32) (h H)
              (g (closure (params) (ret u32) (effects) (captures (move H))))
              (a u32))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (store $x %0)
          (let %1 (capture.env (borrow-mut r $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2eboa_core_call__0))
          (let %3 (make.struct H (field f %2)))
          (store $h %3)
          (let %4 (capture.env (move $h)))
          (let %5 (closure.make %4 anl_closure_smoke_2eboa_core_call__1))
          (store $g %5)
          (let %6 (call.closure $g))
          (store $a %6)
          (closure.drop $g)
          (let %7 (copy $x))
          (let %8 (copy $a))
          (let %9 (arith wrap add u32 %8 %7))
          (drop $a)
          (drop $x)
          (return %9))))
    (fn anl_closure_smoke_2eboa_core_call__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $e 0))
          (let %1 (const u32 9))
          (store (deref %0) %1)
          (let %2 (copy (deref %0)))
          (return %2))))
    (fn anl_closure_smoke_2eboa_core_call__1
      (params (e (capture-env (move H))))
      (ret u32) (effects)
      (locals (h2 H))
      (blocks
        (block @entry
          (let %0 (capture.get $e 0))
          (store $h2 %0)
          (let %1 (call.closure (field $h2 f)))
          (drop $h2)
          (return %1))))))
''', expected_ret=18, filename="main.anlir")


def test_negative_outer_agg():
    global NEG, CMD_COUNT
    header = r'''(anl 1
  (module smoke.boa_neg_MOD)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let g (closure (params) (ret u32) (effects) (captures (move h))
              (let r (call.fn (get h f)))
              (return r)))
'''
    for label, body in (
            ("source_read_while_live", "(let y x)\n    (drop g)"),
            ("source_set_while_live", "(set x (const u32 2))\n    (drop g)"),
            ("source_drop_while_live", "(drop x)\n    (drop g)"),
            ("source_borrow_while_live",
             "(let y (with-borrow x b (deref b)))\n    (drop g)")):
        expect_reject(label, header.replace("MOD", label) + body +
                      "\n    (return (const u32 0))))\n",
                      "E_LOAN_CONFLICT", "ANL",
                      "place conflicts with an active loan")

    expect_reject("second_capture_while_live",
                  header.replace("MOD", "second") + r'''(let g2 (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (drop g2)
    (drop g)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "V5",
       "new loan conflicts with an active loan")

    expect_reject("outer_double_drop",
                  header.replace("MOD", "dd") +
                  "\n    (drop g)\n    (drop g)\n    (return (const u32 0))))\n",
                  "E_INIT_READ", "V1", "use of moved local")

    expect_reject("outer_use_after_move",
                  header.replace("MOD", "uam") +
                  "\n    (let g2 g)\n    (drop g)\n    (drop g2)\n"
                  "    (return (const u32 0))))\n",
                  "E_INIT_READ", "V1", "use of moved local")

    expect_reject("outer_unconsumed",
                  header.replace("MOD", "unc") +
                  "\n    (return (const u32 0))))\n",
                  "E_LOAN_CONFLICT", "V5",
                  "place conflicts with an active loan")

    expect_reject("capture_aggregate_by_value",
                  header.replace("MOD", "capv").replace(
                      "(captures (move h))", "(captures h)") +
                  "\n    (drop g)\n    (return (const u32 0))))\n",
                  "E_UNSUPPORTED", "TYPE", NESTED_MSG)

    expect_reject("capture_aggregate_shared_borrow",
                  header.replace("MOD", "capb").replace(
                      "(captures (move h))", "(captures (borrow h))") +
                  "\n    (drop g)\n    (return (const u32 0))))\n",
                  "E_UNSUPPORTED", "TYPE", NESTED_MSG)

    expect_reject("aggregate_call_argument_use_after_move", r'''(anl 1
  (module smoke.boa_neg_agg_arg_uam)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder)) (ret u32) (effects alloc)
    (drop h)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let r (call take h))
    (drop h)
    (return r)))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("aggregate_call_argument_callee_return_escape", r'''(anl 1
  (module smoke.boa_neg_agg_arg_esc)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder)) (ret Holder) (effects alloc)
    (return h))
  (fn main (params) (ret u32) (effects abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    expect_reject("outer_return_escape", r'''(anl 1
  (module smoke.boa_neg_escape)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn make (params)
    (ret (closure (params) (ret u32) (effects) (captures (move Holder))))
    (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (return (closure (params) (ret u32) (effects) (captures (move h))
              (return (const u32 0)))))
  (fn main (params) (ret u32) (effects abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    expect_reject("lift_body_aggregate_move_capture", r'''(anl 1
  (module smoke.boa_neg_lift)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (let h (make Holder (field f g)))
              (let gg (closure (params) (ret u32) (effects) (captures (move h))
                        (return (const u32 0))))
              (drop gg)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", NESTED_MSG)

    expect_reject("lift_body_set_capture_slot", r'''(anl 1
  (module smoke.boa_neg_set)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let h (make Holder (field f (closure (params) (ret u32) (effects)
                          (captures (borrow-mut x))
                          (return (deref x))))))
              (let g (closure (params) (ret u32) (effects) (captures (move h))
                        (return (const u32 0))))
              (set h (make Holder (field f (closure (params) (ret u32) (effects)
                          (captures (borrow-mut x))
                          (return (deref x))))))
              (drop g)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", NESTED_MSG)

    expect_reject("lift_body_get_extraction",
                  header.replace("MOD", "get").replace(
                      "(let r (call.fn (get h f)))",
                      "(let g2 (get h f))\n              (drop g2)") +
                  "\n    (drop g)\n    (return (const u32 0))))\n",
                  "E_TYPE_INVALID", "ANL", MOVE_OUT_MSG)

    expect_reject("lift_body_match_extraction", r'''(anl 1
  (module smoke.boa_neg_match)
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let g (closure (params) (ret u32) (effects) (captures (move e))
              (let r (match e
                       (a f2) (do (let v (call.fn f2)) (drop f2) v)
                       (b) (const u32 0)))
              (return r)))
    (drop g)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", MOVE_OUT_MSG)

    expect_reject("lift_body_slice_extraction", r'''(anl 1
  (module smoke.boa_neg_slice)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let arr (array (closure (regions r) (params) (ret u32) (effects)
                             (captures (borrow-mut r u32))) f))
    (let g (closure (params) (ret u32) (effects) (captures (move arr))
          (let r (with-slice-mut arr 0 1 s
                    (with-index-mut s (const u64 0) (rr)
                      (do
                        (let g2 (deref rr))
                        (drop g2)
                        (const u32 0))
                      (const u32 0))))
          (return r)))
    (drop g)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", MOVE_OUT_MSG)

    # Core negatives.
    core_header = r'''(anlir 1
  (module smoke.boa_neg_core_MOD)
  (types
    (type struct H
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))))
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32) (h H)
              (g (closure (params) (ret u32) (effects) (captures (move H)))))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (let %2 (closure.make %1 anl_closure_smoke_2eboa_neg_core_MOD__0))
        (let %3 (make.struct H (field f %2)))
        (store $h %3)
        (let %4 (capture.env (move $h)))
        (let %5 (closure.make %4 anl_closure_smoke_2eboa_neg_core_MOD__1))
        (store $g %5)
'''
    core_lift = r'''
    (fn anl_closure_smoke_2eboa_neg_core_MOD__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn anl_closure_smoke_2eboa_neg_core_MOD__1
      (params (e (capture-env (move H))))
      (ret u32) (effects)
      (blocks (block @entry
        (let %0 (capture.get $e 0))
        (drop %0)
        (let %1 (const u32 0))
        (return %1))))))
'''
    expect_reject("core_source_conflict",
                  core_header.replace("MOD", "read") +
                  "        (let %6 (copy $x))\n        (closure.drop $g)\n"
                  "        (return %0))))\n" +
                  core_lift.replace("MOD", "read"),
                  "E_LOAN_CONFLICT", "V5",
                  "place conflicts with an active loan",
                  filename="main.anlir", core=True)

    expect_reject("core_double_drop",
                  core_header.replace("MOD", "dd") +
                  "        (closure.drop $g)\n        (closure.drop $g)\n"
                  "        (return %0))))\n" +
                  core_lift.replace("MOD", "dd"),
                  "E_INIT_READ", "V1", "use of moved local",
                  filename="main.anlir", core=True)

    expect_reject("core_use_after_move",
                  core_header.replace("MOD", "uam") +
                  "        (let %6 (move $g))\n        (closure.drop $g)\n"
                  "        (closure.drop %6)\n        (return %0))))\n" +
                  core_lift.replace("MOD", "uam"),
                  "E_INIT_READ", "V1", "use of moved local",
                  filename="main.anlir", core=True)

    expect_reject("core_unconsumed",
                  core_header.replace("MOD", "unc") +
                  "        (return %0))))\n" +
                  core_lift.replace("MOD", "unc"),
                  "E_UNCONSUMED_VALUE", "V4",
                  "owned local is not consumed before return",
                  filename="main.anlir", core=True)

    expect_reject("core_return_escape", r'''(anlir 1
  (module smoke.boa_neg_core_escape)
  (types
    (type struct H
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))))
  (functions
    (fn make (params) (ret (closure (params) (ret u32) (effects) (captures (move H)))) (effects alloc)
      (locals (x u32) (h H))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (let %2 (closure.make %1 anl_closure_smoke_2eboa_neg_core_escape__0))
        (let %3 (make.struct H (field f %2)))
        (store $h %3)
        (let %4 (capture.env (move $h)))
        (let %5 (closure.make %4 anl_closure_smoke_2eboa_neg_core_escape__1))
        (return %5))))
    (fn anl_closure_smoke_2eboa_neg_core_escape__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn anl_closure_smoke_2eboa_neg_core_escape__1
      (params (e (capture-env (move H))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r", filename="main.anlir", core=True)

    # Command matrix consistency for one outer aggregate rejection.
    p = write_case("neg_matrix", "main.anl",
                   header.replace("MOD", "matrix") +
                   "\n    (drop g)\n    (drop g)\n"
                   "    (return (const u32 0))))\n")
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


def main():
    test_positive_outer_agg()
    test_positive_core()
    test_negative_outer_agg()
    test_no_closure_stability()
    print(f"closures borrow mut outer agg smoke ok ({POS} positives, {NEG} "
          f"negatives, {CORE_NEG} core negatives, {CMD_COUNT} command checks)")
    print("CLOSURES_BORROW_MUT_OUTER_AGG_OK")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
