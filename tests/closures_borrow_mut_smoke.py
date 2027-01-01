#!/usr/bin/env python3
"""S3b-a mutable-borrow capture closure gate.

Covers:
- `(borrow-mut NAME)` captures of local variables and value parameters with
  `(ref-mut REGION TYPE)` lift bindings, environment pointer slots, direct
  calls, closure moves/drops, scalar and struct-field writes, repeated calls,
  mixed capture order, branch/loop construction, cross-function passing to
  top-level functions and `call.fn`/`call.closure` (S3b-b) and import
  rewriting;
- S3b-e local aggregate storage of `(borrow-mut NAME)` closures: struct
  fields, enum payloads and fixed arrays, explicit `drop`/auto-drop ending the
  transferred exclusive loan, `(get h f)`/enum `match`/array slice-index
  extraction and consumption, field-closure calls and passing to `call.fn` and
  top-level functions, plus nested outer closures stored in aggregates;
- first-slice and cross-function rejections with stable diagnostics: nested
  closure captures, non-Copy move-out/drop and reborrow loan/access conflicts
  in lifted bodies, aggregate source/survival conflicts (source access while
  aggregate alive, double drop/use-after-move, aggregate return escape,
  multi-closure extraction and match/slice result extraction rejection),
  capture-as-value misuse, source
  read/write/move/drop/shared-reborrow/loan conflicts while the exclusive
  capture loan is live, return/callee escape, caller use-after-pass and callee
  consume/drop misuse, `(borrow-mut h)` on `(shared T)` handles and handle
  consumption while a payload loan is live, public `.anh`/`anhi`, C
  ABI/`export c`, generic/trait/coroutine/FFI boundaries and malformed/
  duplicate Core forms; S3b-h adds `(borrow-mut h)` captures of `(own T)`
  payloads (lift `(ref-mut r0 T)` bindings, payload writes, exclusive source
  loan conflicts and release after drop/consume);
- direct `.anlir` positives and Core negatives (`capture.set` on borrow-mut,
  source conflicts, aggregate source/double-drop/use-after-move/return escape
  and multi-closure extraction, nested capture, return escape, use-after-pass,
  shared-handle type rejection), field write through a
  projected deref place, interpreter vs LLVM native line-by-line parity with
  ASan/LSan clean runs, deterministic emit-llvm SHA-256, and no-closure IR/`.anh`
  byte stability.
Prints CLOSURES_BORROW_MUT_OK and `closures borrow mut smoke ok` on success.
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

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-borrow-mut-", dir="/tmp"))
POS = 0
NEG = 0
CORE_NEG = 0
CMD_COUNT = 0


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
    POS += 1
    return p, ll1.stdout


def test_positive_borrow_mut():
    global POS
    p, ll = check_positive_dual("local_scalar_write", '''(anl 1
  (module smoke.bmut_local)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 3))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let a (call.fn f))
    (let b (call.fn f))
    (drop f)
    (set x (const u32 1))
    (return (add a (add b x)))))
''', expected_ret=19)
    for token in (b"region.open", b"region.close", b"borrow.shared",
                  b"borrow.mut", b"loan.end"):
        if token in ll:
            fail("local_scalar_write: lowered runtime region/loan op", token)

    check_positive_dual("param_move_binding", '''(anl 1
  (module smoke.bmut_param)
  (fn bump (params (x u32)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 2)))
              (return (deref x))))
    (let g f)
    (let a (call.fn g))
    (drop g)
    (let y x)
    (return (add a y)))
  (fn main (params) (ret u32) (effects alloc)
    (return (call bump (const u32 5)))))
''', expected_ret=14)

    check_positive_dual("struct_field_write", '''(anl 1
  (module smoke.bmut_struct)
  (type struct S (field x u32) (field y u32))
  (fn bump (params (s S)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut s))
              (write s (make S (field x (add (get s x) (const u32 5)))
                                (field y (get s y))))
              (return (add (get s x) (get s y)))))
    (let r (call.fn f))
    (drop f)
    (return (add r (get s x))))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1)) (field y (const u32 2))))
    (return (call bump s))))
''', expected_ret=14)

    check_positive_dual("mixed_capture_branch", '''(anl 1
  (module smoke.bmut_mixed)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let k (const u32 3))
    (let b (const bool true))
    (let x (const u32 4))
    (let s (make S (field x (const u32 5))))
    (let f (if b
             (closure (params) (ret u32) (effects)
               (captures k (borrow-mut x) (move s))
               (write x (add (deref x) k))
               (set s (make S (field x (add (get s x) k))))
               (return (add (deref x) (get s x))))
             (closure (params) (ret u32) (effects)
               (captures k (borrow-mut x) (move s))
               (write x (add (deref x) k))
               (set s (make S (field x (add (get s x) k))))
               (return (add (deref x) (get s x))))))
    (let r (call.fn f))
    (drop f)
    (let y x)
    (return (add r (add k y)))))
''', expected_ret=25)

    check_positive_dual("loop_local_closure", '''(anl 1
  (module smoke.bmut_loop)
  (fn main (params) (ret u32) (effects alloc)
    (let acc (const u32 0))
    (let i (const u32 0))
    (while (lt i (const u32 3))
      (do
        (let x i)
        (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
                  (write x (add (deref x) (const u32 1)))
                  (return (deref x))))
        (set acc (add acc (call.fn f)))
        (drop f)
        (set i (add i (const u32 1)))))
    (return acc)))
''', expected_ret=6)

    check_positive_dual("multiple_mut_sources", '''(anl 1
  (module smoke.bmut_multi)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 2))
    (let f (closure (params) (ret u32) (effects)
              (captures (borrow-mut x) (borrow-mut y))
              (write x (add (deref x) (deref y)))
              (write y (add (deref y) (const u32 10)))
              (return (add (deref x) (deref y)))))
    (let a (call.fn f))
    (drop f)
    (return (add a (add x y)))))
''', expected_ret=30)

    check_positive_dual("reborrow_shared", '''(anl 1
  (module smoke.bmut_reborrow_shared)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 7))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let a (with-borrow x b (add (deref b) (const u32 1))))
              (let c (with-borrow x d (deref d)))
              (return (add a c))))
    (let r (call.fn f))
    (drop f)
    (return (add r x))))
''', expected_ret=22)

    check_positive_dual("reborrow_mut", '''(anl 1
  (module smoke.bmut_reborrow_mut)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let a (with-borrow-mut x b
                        (do (write b (add (deref b) (const u32 4)))
                            (deref b))))
              (let c (with-borrow-mut x d
                        (do (write d (add (deref d) (const u32 10)))
                            (deref d))))
              (return (add a c))))
    (let r (call.fn f))
    (drop f)
    (set x (const u32 100))
    (return (add r x))))
''', expected_ret=120)

    # Cross-function passing of a borrow-mut closure to a top-level function
    # (S3b-b): callee calls and consumes the closure exactly once, the source
    # exclusive loan remains enforced while alive and ends at the consuming
    # call, and the caller may use the source again afterwards.
    check_positive_dual("cross_function_pass", '''(anl 1
  (module smoke.bm_pass)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let r (call apply f))
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=15)

    # Cross-function passing to a closure parameter via call.fn/call.closure.
    check_positive_dual("callfn_argument_pass", '''(anl 1
  (module smoke.bm_callfn_pass)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let g (closure (params (h (closure (regions r) (params) (ret u32) (effects)
                                          (captures (borrow-mut r u32)))))
              (ret u32) (effects alloc) (captures)
              (let v (call.fn h))
              (drop h)
              (return v)))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 5)))
              (return (deref x))))
    (let r (call.fn g f))
    (set x (const u32 2))
    (return (add r x))))
''', expected_ret=8)

    # Nested outer closure captures a borrow-mut closure by move (S3b-d):
    # repeated calls through the moved inner closure, drop releases the inner
    # closure and its exclusive loan on the source, and the source is reusable.
    check_positive_dual("nested_outer_move", '''(anl 1
  (module smoke.bmut_nested_outer)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let a (call.fn g))
    (let b (call.fn g))
    (drop g)
    (set x (const u32 100))
    (return (add a (add b x)))))
''', expected_ret=114)

    # Outer nested capture constructed inside a callee from a closure
    # parameter (S3b-b interaction).
    check_positive_dual("nested_outer_callee_capture", '''(anl 1
  (module smoke.bmut_nested_callee)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let v (call.fn g))
    (drop g)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 3)))
              (return (deref x))))
    (let r (call apply f))
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=14)

    # S3b-f: construct and call a nested inner (borrow-mut x) closure inside
    # the lift body of the outer (borrow-mut x) closure, drop it, reuse x.
    check_positive_dual("nested_inner_capture", '''(anl 1
  (module smoke.bmut_nested_inner)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects) (captures (borrow-mut x))
                        (write x (add (deref x) (const u32 4)))
                        (return (deref x))))
              (let a (call.fn g))
              (drop g)
              (write x (add (deref x) (const u32 1)))
              (return (deref x))))
    (let r (call.fn f))
    (drop f)
    (set x (const u32 100))
    (return (add r x))))
''', expected_ret=106)

    # S3b-e: local aggregates holding borrow-mut closures.  The exclusive
    # loan transfers to the aggregate and ends when it is dropped; the source
    # is reusable afterwards.
    check_positive_dual("aggregate_struct", '''(anl 1
  (module smoke.bmut_agg_struct)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let a (call.fn (get h f)))
    (let b (call.fn (get h f)))
    (drop h)
    (set x (const u32 100))
    (return (add a (add b x)))))
''', expected_ret=114)

    check_positive_dual("aggregate_enum", '''(anl 1
  (module smoke.bmut_agg_enum)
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
    (let r (match e
             (a f2) (do (let v (call.fn f2)) (drop f2) v)
             (b) (const u32 0)))
    (set x (const u32 100))
    (return (add r x))))
''', expected_ret=105)

    check_positive_dual("aggregate_array", '''(anl 1
  (module smoke.bmut_agg_array)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let a (array (closure (regions r) (params) (ret u32) (effects)
                            (captures (borrow-mut r u32))) f))
    (let v (with-slice-mut a 0 1 s
      (with-index-mut s (const u64 0) (r)
        (do
          (let g (deref r))
          (let z (call.fn g))
          (drop g)
          z)
        (const u32 0))))
    (drop a)
    (set x (const u32 100))
    (return (add v x))))
''', expected_ret=105)

    # Callee storing its direct closure parameter in a local aggregate, calling
    # through the field and dropping the aggregate; the caller source is
    # reusable after the consuming call.
    check_positive_dual("callee_aggregate_storage", '''(anl 1
  (module smoke.bmut_callee_agg)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let h (make Holder (field f f)))
    (let v (call.fn (get h f)))
    (drop h)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 3)))
              (return (deref x))))
    (let r (call apply f))
    (set x (const u32 50))
    (return (add r x))))
''', expected_ret=54)

    # Field extraction via `(get h f)` transfers the loan to the extracted
    # closure; dropping the extracted closure ends the loan even after `drop h`.
    check_positive_dual("aggregate_get_extract", '''(anl 1
  (module smoke.bmut_agg_get)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let g (get h f))
    (let a (call.fn g))
    (drop g)
    (drop h)
    (set x (const u32 100))
    (return (add a x))))
''', expected_ret=105)

    # Import rewrite: imported module constructs/calls a borrow-mut closure.
    d = TMP / "import_case"
    d.mkdir(parents=True, exist_ok=True)
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.bmut_lib)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn bump (params (a u32)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut a))
              (write a (add (deref a) (const u32 3)))
              (return (deref a))))
    (let h (make Holder (field f f)))
    (let r (call.fn (get h f)))
    (drop h)
    (return r)))
''', encoding="utf-8")
    main_dir = TMP / "import_main"
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "lib.anl").write_text((d / "lib.anl").read_text(),
                                      encoding="utf-8")
    main = main_dir / "main.anl"
    main.write_text('''(anl 1
  (module smoke.bmut_main)
  (import "lib.anl" (only bump))
  (fn main (params) (ret u32) (effects alloc)
    (return (call bump (const u32 4)))))
''', encoding="utf-8")
    ri = run([ANLANG, "run", main])
    if ri.returncode != 0 or ri.stdout != b"7\n" or ri.stderr:
        fail("import borrow-mut closure interpreter mismatch", ri.stdout,
             ri.stderr)
    exe = TMP / "import_main.bin"
    rb = run([ANLANG, "build", main, "-o", exe])
    if rb.returncode != 0 or not exe.exists():
        fail("import borrow-mut closure build failed", rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    if rn.returncode != 7 or rn.stdout != b"" or rn.stderr:
        fail("import borrow-mut closure native mismatch",
             f"rc={rn.returncode}", "stdout=" + repr(rn.stdout),
             "stderr=" + repr(rn.stderr))
    POS += 1

    # S3b-g: an outer closure move-captures a local aggregate holding a
    # borrow-mut closure; the transferred exclusive loan lives as long as the
    # outer closure and the source is reusable after it is dropped.
    check_positive_dual("agg_outer_move_capture", '''(anl 1
  (module smoke.bmut_agg_outer)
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

    low = run([ANLANG, "lower", p])
    ltext = low.stdout.decode("utf-8", "replace")
    if low.returncode != 0 or low.stderr:
        fail("local_scalar_write: lower failed", low.stderr)
    for needle in ("(regions r0)", "(capture.env (borrow-mut r0 $x))",
                   "(capture.get $closure_env 0)",
                   "(capture-env (borrow-mut r0 u32))"):
        if needle not in ltext:
            fail("local_scalar_write: lowered Core missing borrow-mut metadata",
                 needle, ltext)
    for needle in ("region.open", "region.close", "borrow.shared",
                   "borrow.mut", "loan.end"):
        if needle in ltext:
            fail("local_scalar_write: lowered Core used runtime region/loan op",
                 needle)

    check_positive_dual("agg_call_argument", r'''(anl 1
  (module smoke.bm_pos_agg_arg)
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
    global POS
    # Scalar write through capture.get ref-mut.
    src = '''(anlir 1
  (module smoke.bmut_core)
  (functions
    (fn main
      (params)
      (ret u32)
      (effects alloc)
      (locals
        (x u32)
        (f (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow-mut r u32))))
        (a u32))
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (store $x %0)
          (let %1 (capture.env (borrow-mut r $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2ebmut_core__0))
          (store $f %2)
          (let %3 (call.closure $f))
          (store $a %3)
          (closure.drop $f)
          (let %4 (copy $a))
          (drop $a)
          (drop $x)
          (return %4))))
    (fn anl_closure_smoke_2ebmut_core__0
      (regions r)
      (params (closure_env (capture-env (borrow-mut r u32))))
      (ret u32)
      (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (const u32 9))
          (store (deref %0) %1)
          (let %2 (copy (deref %0)))
          (return %2))))))
'''
    p = write_case("core_positive", "main.anlir", src)
    r = run([ANLANG, "check", p])
    if r.returncode != 0 or b"check ok" not in r.stdout or r.stderr:
        fail("core positive check failed", r.stdout, r.stderr)
    ri = run([ANLANG, "run", p])
    if ri.returncode != 0 or ri.stdout != b"9\n" or ri.stderr:
        fail("core positive interpreter mismatch", ri.stdout, ri.stderr)
    exe = TMP / "core_positive.bin"
    rb = run([ANLANG, "build", p, "-o", exe])
    if rb.returncode != 0 or not exe.exists():
        fail("core positive build failed", rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    if rn.returncode != 9 or rn.stdout != b"" or rn.stderr:
        fail("core positive native mismatch", f"rc={rn.returncode}",
             "stdout=" + repr(rn.stdout), "stderr=" + repr(rn.stderr))
    POS += 1

    # Field write through a projected deref place.
    fsrc = '''(anlir 1
  (module smoke.bmut_core_field)
  (types (type struct S (field x u32)))
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (s S) (r u32))
      (blocks (block @entry
        (let %0 (const u32 1))
        (let %1 (make.struct S (field x %0)))
        (store $s %1)
        (let %2 (capture.env (borrow-mut r $s)))
        (let %3 (closure.make %2 anl_closure_smoke_2ebmut_core_field__0))
        (let %4 (call.closure %3))
        (store $r %4)
        (drop %3)
        (let %5 (copy $r))
        (drop $r)
        (drop $s)
        (return %5))))
    (fn anl_closure_smoke_2ebmut_core_field__0
      (regions r)
      (params (e (capture-env (borrow-mut r S))))
      (ret u32)
      (effects)
      (blocks (block @entry
        (let %0 (capture.get $e 0))
        (let %1 (const u32 7))
        (store (field (deref %0) x) %1)
        (let %2 (copy (field (deref %0) x)))
        (return %2))))))
'''
    # NOTE: closure value stored in a temp is dropped with closure.drop.
    fsrc = fsrc.replace("        (drop %3)\n",
                        "        (closure.drop %3)\n")
    p = write_case("core_field", "main.anlir", fsrc)
    r = run([ANLANG, "check", p])
    if r.returncode != 0 or b"check ok" not in r.stdout or r.stderr:
        fail("core field check failed", r.stdout, r.stderr)
    ri = run([ANLANG, "run", p])
    if ri.returncode != 0 or ri.stdout != b"7\n" or ri.stderr:
        fail("core field interpreter mismatch", ri.stdout, ri.stderr)
    exe = TMP / "core_field.bin"
    rb = run([ANLANG, "build", p, "-o", exe])
    if rb.returncode != 0 or not exe.exists():
        fail("core field build failed", rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    if rn.returncode != 7 or rn.stdout != b"" or rn.stderr:
        fail("core field native mismatch", f"rc={rn.returncode}",
             "stdout=" + repr(rn.stdout), "stderr=" + repr(rn.stderr))
    POS += 1


    # Cross-function pass of a borrow-mut closure in hand-written Core: the
    # callee calls/drops the closure parameter and the caller may read the
    # source after the consuming call because the exclusive loan ended.
    src2 = '''(anlir 1
  (module smoke.bmut_core_pass)
  (functions
    (fn use
      (params (f (closure (regions r) (params) (ret u32) (effects)
                          (captures (borrow-mut r u32)))))
      (ret u32) (effects)
      (locals (v u32))
      (blocks
        (block @entry
          (let %0 (call.closure $f))
          (store $v %0)
          (closure.drop $f)
          (let %1 (copy $v))
          (drop $v)
          (return %1))))
    (fn main (params) (ret u32) (effects alloc)
      (locals
        (x u32)
        (f (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow-mut r u32))))
        (res u32))
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (store $x %0)
          (let %1 (capture.env (borrow-mut r $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2ebmut_core_pass__0))
          (store $f %2)
          (let %3 (move $f))
          (let %4 (call use %3))
          (store $res %4)
          (drop $res)
          (let %5 (copy $x))
          (return %5))))
    (fn anl_closure_smoke_2ebmut_core_pass__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $e 0))
          (let %1 (const u32 9))
          (store (deref %0) %1)
          (let %2 (copy (deref %0)))
          (return %2))))))
'''
    p2 = write_case("core_pass", "main.anlir", src2)
    r2 = run([ANLANG, "check", p2])
    if r2.returncode != 0 or b"check ok" not in r2.stdout or r2.stderr:
        fail("core cross-function check failed", r2.stdout, r2.stderr)
    ri2 = run([ANLANG, "run", p2])
    if ri2.returncode != 0 or ri2.stdout != b"9\n" or ri2.stderr:
        fail("core cross-function interpreter mismatch", ri2.stdout,
             ri2.stderr)
    exe2 = TMP / "core_pass.bin"
    rb2 = run([ANLANG, "build", p2, "-o", exe2])
    if rb2.returncode != 0 or not exe2.exists():
        fail("core cross-function build failed", rb2.stderr)
    rn2 = subprocess.run([str(exe2)], cwd=str(ROOT), env=asan_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=180)
    if rn2.returncode != 9 or rn2.stdout != b"" or rn2.stderr:
        fail("core cross-function native mismatch", f"rc={rn2.returncode}",
             "stdout=" + repr(rn2.stdout), "stderr=" + repr(rn2.stderr))
    POS += 1


    # Hand-written Core outer closure nesting a borrow-mut closure by move:
    # the inner loan stays active across calls; closure.drop ends it and the
    # source is reusable afterwards.
    ns = '''(anlir 1
  (module smoke.bmut_core_nested)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals
        (x u32)
        (f (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow-mut r u32))))
        (g (closure (params) (ret u32) (effects)
                    (captures (move (closure (regions r) (params) (ret u32)
                                            (effects)
                                            (captures (borrow-mut r u32)))))))
        (a u32) (b u32) (c u32))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (store $x %0)
          (let %1 (capture.env (borrow-mut r $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2ebmut_core_nested__0))
          (store $f %2)
          (let %3 (capture.env (move $f)))
          (let %4 (closure.make %3 anl_closure_smoke_2ebmut_core_nested__1))
          (store $g %4)
          (let %5 (call.closure $g))
          (store $a %5)
          (let %6 (call.closure $g))
          (store $b %6)
          (closure.drop $g)
          (let %7 (copy $x))
          (store $c %7)
          (let %8 (copy $a))
          (let %9 (copy $b))
          (let %10 (copy $c))
          (let %11 (arith wrap add u32 %8 %9))
          (let %12 (arith wrap add u32 %11 %10))
          (drop $c) (drop $b) (drop $a) (drop $x)
          (return %12))))
    (fn anl_closure_smoke_2ebmut_core_nested__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry
        (let %0 (capture.get $e 0))
        (let %1 (const u32 9))
        (store (deref %0) %1)
        (let %2 (copy (deref %0)))
        (return %2))))
    (fn anl_closure_smoke_2ebmut_core_nested__1
      (params (e (capture-env (move (closure (regions r) (params) (ret u32)
                                               (effects)
                                               (captures (borrow-mut r u32)))))))
      (ret u32) (effects)
      (locals
        (f (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow-mut r u32)))))
      (blocks (block @entry
        (let %0 (capture.get $e 0))
        (store $f %0)
        (let %1 (call.closure $f))
        (let %2 (move $f))
        (capture.set $e 0 %2)
        (return %1))))))
'''
    pn = write_case("core_nested_pos", "main.anlir", ns)
    rn0 = run([ANLANG, "check", pn])
    if rn0.returncode != 0 or b"check ok" not in rn0.stdout or rn0.stderr:
        fail("core nested outer positive check failed", rn0.stdout, rn0.stderr)
    rin = run([ANLANG, "run", pn])
    if rin.returncode != 0 or rin.stdout != b"27\n" or rin.stderr:
        fail("core nested outer positive interpreter mismatch", rin.stdout,
             rin.stderr)
    exen = TMP / "core_nested_pos.bin"
    rbn = run([ANLANG, "build", pn, "-o", exen])
    if rbn.returncode != 0 or not exen.exists():
        fail("core nested outer positive build failed", rbn.stderr)
    rnn = subprocess.run([str(exen)], cwd=str(ROOT), env=asan_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=180)
    if rnn.returncode != 27 or rnn.stdout != b"" or rnn.stderr:
        fail("core nested outer positive native mismatch",
             f"rc={rnn.returncode}", "stdout=" + repr(rnn.stdout),
             "stderr=" + repr(rnn.stderr))
    POS += 1


    # Hand-written Core aggregate storage of a borrow-mut closure with
    # field call, drop ending the source loan and source reuse afterwards.
    ca = '''(anlir 1
  (module smoke.bmut_core_agg)
  (types
    (type struct H
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))))
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32) (h H) (a u32))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (store $x %0)
          (let %1 (capture.env (borrow-mut r $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2ebmut_core_agg__0))
          (let %3 (make.struct H (field f %2)))
          (store $h %3)
          (let %4 (call.closure (field $h f)))
          (store $a %4)
          (drop $h)
          (let %5 (copy $x))
          (let %6 (copy $a))
          (let %7 (arith wrap add u32 %6 %5))
          (drop $a)
          (drop $x)
          (return %7))))
    (fn anl_closure_smoke_2ebmut_core_agg__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $e 0))
          (let %1 (const u32 9))
          (store (deref %0) %1)
          (let %2 (copy (deref %0)))
          (return %2))))))
'''
    pca = write_case("core_aggregate_pos", "main.anlir", ca)
    rca = run([ANLANG, "check", pca])
    if rca.returncode != 0 or b"check ok" not in rca.stdout or rca.stderr:
        fail("core aggregate positive check failed", rca.stdout, rca.stderr)
    rica = run([ANLANG, "run", pca])
    if rica.returncode != 0 or rica.stdout != b"18\n" or rica.stderr:
        fail("core aggregate positive interpreter mismatch", rica.stdout,
             rica.stderr)
    execa = TMP / "core_aggregate_pos.bin"
    rbca = run([ANLANG, "build", pca, "-o", execa])
    if rbca.returncode != 0 or not execa.exists():
        fail("core aggregate positive build failed", rbca.stderr)
    rnca = subprocess.run([str(execa)], cwd=str(ROOT), env=asan_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=180)
    if rnca.returncode != 18 or rnca.stdout != b"" or rnca.stderr:
        fail("core aggregate positive native mismatch",
             f"rc={rnca.returncode}", "stdout=" + repr(rnca.stdout),
             "stderr=" + repr(rnca.stderr))
    POS += 1


def test_positive_handle_borrow_mut():
    global POS
    # S3b-h: `.anl` `(borrow-mut h)` on an `(own T)` handle lowers to a
    # `(ref-mut r0 T)` payload binding with no runtime region/loan op.
    src_anl = '''(anl 1
  (module smoke.bmpos_handle_anl)
  (type struct S (field x u32) (field y u32))
  (fn use (params (h (own S))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (write h (make S (field x (add (get h x) (const u32 1)))
                               (field y (get h y))))
              (return (get h x))))
    (let r (call.fn f))
    (drop f)
    (return r))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
'''
    p = write_case("pos_handle_bm_anl", "main.anl", src_anl)
    rc = run([ANLANG, "check", p])
    if rc.returncode != 0 or b"check ok:" not in rc.stdout or rc.stderr:
        fail("handle_borrow_mut_anl: check failed", rc.stdout, rc.stderr)
    low = run([ANLANG, "lower", p])
    if low.returncode != 0 or low.stderr:
        fail("handle_borrow_mut_anl: lower failed", low.stderr)
    ltext = low.stdout.decode("utf-8", "replace")
    for needle in ("(capture.env (borrow-mut r0 $h))",
                   "(captures (borrow-mut r0 S))",
                   "(capture-env (borrow-mut r0 S))",
                   "(store (deref %0) %1)"):
        if needle not in ltext:
            fail("handle_borrow_mut_anl: lowered metadata missing", needle,
                 ltext)
    for token in ("region.open", "region.close", "borrow.shared",
                  "borrow.mut", "loan.end"):
        if token in ltext:
            fail("handle_borrow_mut_anl: runtime region/loan op", token)
    ll = run([ANLANG, "emit-llvm", p])
    if ll.returncode != 0 or ll.stderr or not ll.stdout:
        fail("handle_borrow_mut_anl: emit-llvm failed", ll.stderr)
    POS += 1

    # Core dual-backend positive: mutable payload writes, repeated calls,
    # own.take reuse after closure drop.
    check_positive_dual("handle_borrow_mut_core", '''(anlir 1
  (module smoke.bmpos_handle_core)
  (functions
    (fn use_own
      (params (h (own u32)))
      (ret u32) (effects alloc)
      (locals (f (closure (regions r0) (params) (ret u32) (effects) (captures (borrow-mut r0 u32)))) (r u32))
      (blocks
        (block @entry
          (let %0 (capture.env (borrow-mut r0 $h)))
          (let %1 (closure.make %0 anl_closure_smoke_2ebmpos_5fhandle_5fcore__0))
          (store $f %1)
          (let %2 (call.closure $f))
          (let %3 (call.closure $f))
          (store $r %3)
          (closure.drop $f)
          (let %4 (move $h))
          (let %5 (own.take %4))
          (let %6 (copy $r))
          (let %7 (arith wrap add u32 %5 %6))
          (return %7)
        )
      ))
    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 2))
          (let %1 (own.new %0))
          (let %2 (call use_own %1))
          (return %2)
        )
      ))
    (fn anl_closure_smoke_2ebmpos_5fhandle_5fcore__0
      (regions r0)
      (params (closure_env (capture-env (borrow-mut r0 u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (copy (deref %0)))
          (let %2 (const u32 5))
          (let %3 (arith wrap add u32 %1 %2))
          (store (deref %0) %3)
          (let %4 (copy (deref %0)))
          (return %4)
        )
      ))
  ))
''', expected_ret=24, filename="main.anlir")


def test_negative_borrow_mut():
    global NEG, CMD_COUNT
    common_ret = "E_UNSUPPORTED"
    # Cross-function boundaries that remain rejected with stable diagnostics.
    expect_reject("caller_use_after_pass", '''(anl 1
  (module smoke.bmneg_use_after)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let r (call apply f))
    (let v (call.fn f))
    (return (add r v))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("callee_unconsumed_param", '''(anl 1
  (module smoke.bmneg_unconsumed)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (return (call apply f))))
''', "E_UNCONSUMED_VALUE", "V4",
       "owned local is not consumed before return")

    expect_reject("callee_return_escape", '''(anl 1
  (module smoke.bmneg_callee_escape)
  (fn idf (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret (closure (regions q) (params) (ret u32) (effects)
                  (captures (borrow-mut q u32))))
    (effects alloc)
    (return f))
  (fn main (params) (ret u32) (effects alloc abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    expect_reject("callee_use_after_drop", '''(anl 1
  (module smoke.bmneg_callee_drop)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (drop f)
    (let v (call.fn f))
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (return (call apply f))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("source_read_before_pass", '''(anl 1
  (module smoke.bmneg_src_read_pass)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let y x)
    (let r (call apply f))
    (return (add r y))))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    expect_reject("nested_outer_use_after_move", '''(anl 1
  (module smoke.bmneg_nested_uam)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let v (call.fn f))
    (drop g)
    (return v)))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("nested_outer_source_while_live", '''(anl 1
  (module smoke.bmneg_nested_src)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let y x)
    (drop g)
    (return y)))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    expect_reject("nested_inner_return_escape", '''(anl 1
  (module smoke.bmneg_nested_inner_escape)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (return g)))
    (drop f)
    (return (const u32 0))))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r0")

    expect_reject("nested_inner_source_read_conflict", '''(anl 1
  (module smoke.bmneg_nested_inner_read)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (let y (deref x))
              (drop g)
              (return y)))
    (drop f)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "V5", "place conflicts with an active loan")

    expect_reject("nested_inner_capture_by_outer", '''(anl 1
  (module smoke.bmneg_nested_inner_outer)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (let h (closure (params) (ret u32) (effects alloc) (captures (move g))
                        (return (call.fn g))))
              (let v (call.fn h))
              (drop h)
              (return v)))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "nested closure captures of borrow-mut closures are not supported in this version")

    expect_reject("nested_inner_shared_borrow", '''(anl 1
  (module smoke.bmneg_nested_inner_shared)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow x))
                        (return (deref x))))
              (drop g)
              (return (deref x))))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "nested closure captures of borrow-mut closures are not supported in this version")

    expect_reject("noncopy_deref_moveout", '''(anl 1
  (module smoke.bmneg_deref_move)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1))))
    (let f (closure (params) (ret S) (effects) (captures (borrow-mut s))
              (return (deref s))))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "moving out of borrow-mut closure capture s is not supported in this "
       "version")

    expect_reject("noncopy_field_moveout", '''(anl 1
  (module smoke.bmneg_field_move)
  (type struct Inner (field v u32))
  (type struct S (field inner Inner))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field inner (make Inner (field v (const u32 1))))))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut s))
              (let t (get s inner))
              (drop t)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "moving out of borrow-mut closure capture s is not supported in this "
       "version")

    expect_reject("drop_capture", '''(anl 1
  (module smoke.bmneg_drop)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (drop x)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', common_ret, "TYPE",
       "dropping borrow-mut closure capture x is not supported in this "
       "version")

    expect_reject("reborrow_shared_capture_write_conflict", '''(anl 1
  (module smoke.bmneg_reborrow_sw)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let r (with-borrow x b
                        (do (write x (const u32 2)) (deref b))))
              (return r)))
    (drop f)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "V5", "place conflicts with an active loan")

    expect_reject("reborrow_mut_capture_read_conflict", '''(anl 1
  (module smoke.bmneg_reborrow_mr)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let r (with-borrow-mut x b
                        (do (write b (const u32 2)) (deref x))))
              (return r)))
    (drop f)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "V5", "place conflicts with an active loan")

    expect_reject("capture_as_value", '''(anl 1
  (module smoke.bmneg_value)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let y x)
              (return y)))
    (drop f)
    (return (const u32 0))))
''', common_ret, "TYPE",
       "borrow-mut closure capture x can only be used with deref, write or "
       "field projection in this version")

    expect_reject("set_capture", '''(anl 1
  (module smoke.bmneg_setcap)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (set x (const u32 2))
              (return (deref x))))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL",
       "cannot reassign borrow-mut closure capture x")

    for label, body, code, rule, msg in (
            ("source_read_while_live", "(let y x)\n    (drop f)\n    (return y)",
             "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan"),
            ("source_set_while_live",
             "(set x (const u32 2))\n    (drop f)\n    (return x)",
             "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan"),
            ("source_drop_while_live",
             "(drop x)\n    (drop f)\n    (return (const u32 0))",
             "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan"),
            ("source_shared_borrow_while_live",
             "(let y (with-borrow x b (deref b)))\n    (drop f)\n    (return y)",
             "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")):
        expect_reject(label, f'''(anl 1
  (module smoke.bmneg_{label})
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    {body}))
''', code, rule, msg)

    expect_reject("source_move_while_live", '''(anl 1
  (module smoke.bmneg_srcmove)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1))))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut s))
              (return (get s x))))
    (let t s)
    (drop t)
    (drop f)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "ANL",
       "place conflicts with an active loan")

    expect_reject("source_shared_capture_while_live", '''(anl 1
  (module smoke.bmneg_srcsharedcap)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x))))
    (drop g)
    (drop f)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "V5",
       "new loan conflicts with an active loan")

    expect_reject("source_second_mut_while_live", '''(anl 1
  (module smoke.bmneg_srcsecondmut)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (drop f)
    (drop g)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "V5",
       "new loan conflicts with an active loan")

    agg_header = '''(anl 1
  (module smoke.bmneg_AGG_MOD)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let h (make Holder (field f f)))
'''
    for label, body in (
            ("agg_source_read_while_live", "(let y x)\n    (drop h)\n    (return y)"),
            ("agg_source_move_while_live", "(let y x)\n    (drop h)\n    (return y)"),
            ("agg_source_drop_while_live",
             "(drop x)\n    (drop h)\n    (return (const u32 0))"),
            ("agg_source_set_while_live",
             "(set x (const u32 2))\n    (drop h)\n    (return x)"),
            ("agg_source_borrow_while_live",
             "(let y (with-borrow x b (deref b)))\n    (drop h)\n    (return y)")):
        expect_reject(label,
                      agg_header.replace("AGG_MOD", label) + body + "))\n",
                      "E_LOAN_CONFLICT", "ANL",
                      "place conflicts with an active loan")

    expect_reject("agg_source_second_closure_while_live",
                  agg_header.replace("AGG_MOD", "second") + '''(let g (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (drop g)
    (drop h)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "V5",
       "new loan conflicts with an active loan")

    expect_reject("agg_double_drop", agg_header.replace("AGG_MOD", "dd") + '''(drop h)
    (drop h)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("agg_use_after_move", agg_header.replace("AGG_MOD", "uam") + '''(let h2 h)
    (drop h)
    (drop h2)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("agg_return_escape", '''(anl 1
  (module smoke.bmneg_agg_escape)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn make (params) (ret Holder) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (return (make Holder (field f f))))
  (fn main (params) (ret u32) (effects abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    expect_reject("agg_enum_return_escape", '''(anl 1
  (module smoke.bmneg_agg_enum_escape)
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b))
  (fn make (params) (ret E) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (return (make E a (field f f))))
  (fn main (params) (ret u32) (effects abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    expect_reject("agg_multi_extract", '''(anl 1
  (module smoke.bmneg_agg_multi)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 2))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (borrow-mut y))
              (return (deref y))))
    (let a (array (closure (regions r) (params) (ret u32) (effects)
                            (captures (borrow-mut r u32))) f g))
    (let v (with-slice-mut a 0 2 s
      (with-index-mut s (const u64 0) (r)
        (do
          (let h (deref r))
          (let z (call.fn h))
          (drop h)
          z)
        (const u32 0))))
    (drop a)
    (return v)))
''', "E_UNSUPPORTED", "TYPE",
       "moving a borrow-mut closure out of an aggregate holding multiple "
       "borrow-mut closures is not supported in this version")

    expect_reject("agg_by_value_capture", agg_header.replace("AGG_MOD", "cap") + '''(let g (closure (params) (ret u32) (effects) (captures h)
              (return (const u32 0))))
    (drop g)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "nested closure captures of borrow-mut closures are not supported in this version")

    expect_reject("agg_shared_borrow_capture", agg_header.replace("AGG_MOD", "capb") + '''(let g (closure (params) (ret u32) (effects) (captures (borrow h))
              (return (const u32 0))))
    (drop g)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "nested closure captures of borrow-mut closures are not supported in this version")

    expect_reject("agg_call_argument_use_after_move", r'''(anl 1
  (module smoke.bm_neg_agg_arg_uam)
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

    expect_reject("agg_call_argument_callee_return_escape", r'''(anl 1
  (module smoke.bm_neg_agg_arg_esc)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder)) (ret Holder) (effects alloc)
    (return h))
  (fn main (params) (ret u32) (effects abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    # S3b-j: enum payload closure returned from a match expression (fixed
    # dual-backend positive) plus true source-conflict/double-drop negatives.
    check_positive_dual("agg_match_result_closure", '''(anl 1
  (module smoke.bmagg_match)
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32))))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 3)))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let h (match e
             (a f2) f2
             (b f3) f3))
    (let r (call.fn h))
    (drop h)
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=14)

    expect_reject("agg_match_result_closure_source_conflict", '''(anl 1
  (module smoke.bmneg_agg_match_conflict)
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32))))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let h (match e
             (a f2) f2
             (b f3) f3))
    (set x (const u32 2))
    (drop h)
    (return x)))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    expect_reject("agg_match_result_closure_double_drop", '''(anl 1
  (module smoke.bmneg_agg_match_dd)
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32))))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let h (match e
             (a f2) f2
             (b f3) f3))
    (drop h)
    (drop h)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("agg_slice_result_closure", '''(anl 1
  (module smoke.bmneg_agg_slice)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let a (array (closure (regions r) (params) (ret u32) (effects)
                            (captures (borrow-mut r u32))) f))
    (let v (with-slice-mut a 0 1 s
      (with-index-mut s (const u64 0) (r)
        (deref r)
        (const u32 0))))
    (drop v)
    (drop a)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "extracting borrow-mut closures from slice expressions is not supported in this version")

    expect_reject("return_escape", '''(anl 1
  (module smoke.bmneg_escape)
  (fn make (params)
    (ret (closure (regions r) (params) (ret u32) (effects)
                  (captures (borrow-mut r u32))))
    (effects alloc)
    (let x (const u32 1))
    (return (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x)))))
  (fn main (params) (ret u32) (effects) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r0")

    expect_reject("shared_capture_still_readonly", '''(anl 1
  (module smoke.bmneg_shared_ro)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (write x (const u32 2))
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL",
       "cannot mutate shared borrow capture x")

    expect_reject("own_handle_move_conflict", '''(anl 1
  (module smoke.bmneg_own_move)
  (fn use (params (h (own u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (return (const u32 0))))
    (let h2 h)
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_LOAN_CONFLICT", "ANL",
       "place conflicts with an active loan")

    expect_reject("own_handle_take_conflict", '''(anlir 1
  (module smoke.bmneg_own_take)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (own.new %0))
          (let %2 (capture.env (borrow-mut r0 (deref %1))))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmneg_5fown_5ftake__0))
          (let %4 (own.take %1))
          (closure.drop %3)
          (return %4)
        )
      ))
    (fn anl_closure_smoke_2ebmneg_5fown_5ftake__0
      (regions r0)
      (params (closure_env (capture-env (borrow-mut r0 u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (const u32 9))
          (store (deref %0) %1)
          (let %2 (copy (deref %0)))
          (return %2)
        )
      ))
  ))
''', "E_LOAN_CONFLICT", "V5",
       "handle cannot be consumed while its payload is borrowed",
       filename="main.anlir", core=True)

    expect_reject("shared_handle_capture", '''(anl 1
  (module smoke.bmneg_shared_handle)
  (fn use (params (h (shared u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (return (const u32 0))))
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE", "cannot mutably borrow shared handle")

    expect_reject("malformed_capture", '''(anl 1
  (module smoke.bmneg_malformed)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut))
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "malformed closure capture")

    expect_reject("duplicate_capture", '''(anl 1
  (module smoke.bmneg_dup)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects)
              (captures (borrow-mut x) (borrow x))
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_DUPLICATE_NAME", "NAME", "duplicate closure capture x")

    expect_reject("export_c_closure", '''(anl 1
  (module smoke.bmneg_export)
  (fn cb (params (f (closure (regions r) (params u32) (ret u32) (effects)
                                (captures (borrow-mut r u32)))))
    (ret u32) (effects) (export c)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
       "closure type is not allowed in C ABI signatures")

    expect_reject("generic_closure", '''(anl 1
  (module smoke.bmneg_generic)
  (fn use (type-params (T))
    (params (x T)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (const u32 0))))
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "generic closures are not supported in this version")

    expect_reject("trait_closure", '''(anl 1
  (module smoke.bmneg_trait)
  (trait T (fn m (params (f (closure (regions r)
                                    (params u32) (ret u32) (effects)
                                    (captures (borrow-mut r u32)))))
                       (ret u32) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "closure types are not allowed in trait signatures in this version")

    expect_reject("coro_body_closure", '''(anl 1
  (module smoke.bmneg_coro)
  (coro c (params) (ret i64) (yield i64) (effects) (alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (drop f)
    (yield (const i64 1))
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", "closure is not supported inside coro")

    # Public .anh/anhi interface must reject borrow-mut closure signatures.
    pub = write_case("neg_public", "main.anl", '''(anl 1
  (module smoke.bmneg_public)
  (fn make (params)
    (ret (closure (regions r) (params) (ret u32) (effects)
                  (captures (borrow-mut r u32))))
    (effects alloc abort)
    (abort))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
    for cmd in ("anh", "anhi"):
        r = run([ANLANG, cmd, pub])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if (r.returncode != 1 or "E_UNSUPPORTED [INTERFACE]" not in text or
                "closure types are not allowed in module interfaces in this "
                "version" not in text):
            fail(f"public interface {cmd} borrow-mut closure rejection failed",
                 text)
    NEG += 1

    # Core negatives.
    expect_reject("core_capture_set_borrow_mut", '''(anlir 1
  (module smoke.bmneg_core_set)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (capture.set %1 0 %0)
        (return %0))))))
''', "E_TYPE_INVALID", "TYPE", "cannot mutate borrow-mut capture",
       filename="main.anlir", core=True)

    expect_reject("core_source_read_conflict", '''(anlir 1
  (module smoke.bmneg_core_read)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (let %2 (copy $x))
        (return %0))))))
''', "E_LOAN_CONFLICT", "V5", "place conflicts with an active loan",
       filename="main.anlir", core=True)

    expect_reject("core_shared_then_mut_conflict", '''(anlir 1
  (module smoke.bmneg_core_conflict)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow r $x)))
        (let %2 (capture.env (borrow-mut r2 $x)))
        (return %0))))))
''', "E_LOAN_CONFLICT", "V5",
       "new loan conflicts with an active loan",
       filename="main.anlir", core=True)

    # Core callee returning its borrow-mut closure parameter still escapes.
    expect_reject("core_callee_return_escape", '''(anlir 1
  (module smoke.bmneg_core_callee_escape)
  (functions
    (fn idf (params (f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
      (ret (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow-mut r u32))))
      (effects)
      (blocks (block @entry
        (let %0 (move $f))
        (return %0))))
    (fn main (params) (ret u32) (effects alloc)
      (locals
        (x u32)
        (f (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow-mut r u32)))))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (let %2 (closure.make %1 anl_closure_smoke_2ebmneg_core_callee_escape__0))
        (store $f %2)
        (closure.drop $f)
        (let %3 (copy $x))
        (drop $x)
        (return %3))))
    (fn anl_closure_smoke_2ebmneg_core_callee_escape__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r", filename="main.anlir", core=True)

    # Core callee must consume its borrow-mut closure parameter.
    expect_reject("core_callee_unconsumed_param", '''(anlir 1
  (module smoke.bmneg_core_unconsumed)
  (functions
    (fn use (params (f (closure (regions r) (params) (ret u32) (effects)
                                (captures (borrow-mut r u32)))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn main (params) (ret u32) (effects alloc)
      (locals
        (x u32)
        (f (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow-mut r u32)))))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (let %2 (closure.make %1 anl_closure_smoke_2ebmneg_core_unconsumed__0))
        (store $f %2)
        (let %3 (move $f))
        (let %4 (call use %3))
        (drop %4)
        (drop $x)
        (return %0))))
    (fn anl_closure_smoke_2ebmneg_core_unconsumed__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNCONSUMED_VALUE", "V4",
       "owned local is not consumed before return",
       filename="main.anlir", core=True)

    expect_reject("core_nested_outer_source_conflict", '''(anlir 1
  (module smoke.bmneg_core_nested_conflict)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals
        (x u32)
        (f (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow-mut r u32))))
        (g (closure (params) (ret u32) (effects)
                    (captures (move (closure (regions r) (params) (ret u32)
                                            (effects)
                                            (captures (borrow-mut r u32))))))))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (let %2 (closure.make %1 anl_closure_smoke_2ebmneg_core_nested_conflict__0))
        (store $f %2)
        (let %3 (capture.env (move $f)))
        (let %4 (closure.make %3 anl_closure_smoke_2ebmneg_core_nested_conflict__1))
        (store $g %4)
        (let %5 (copy $x))
        (return %5))))
    (fn anl_closure_smoke_2ebmneg_core_nested_conflict__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn anl_closure_smoke_2ebmneg_core_nested_conflict__1
      (params (e (capture-env (move (closure (regions r) (params) (ret u32)
                                               (effects)
                                               (captures (borrow-mut r u32)))))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_LOAN_CONFLICT", "V5", "place conflicts with an active loan",
       filename="main.anlir", core=True)

    expect_reject("core_nested_outer_return_escape", '''(anlir 1
  (module smoke.bmneg_core_nested_escape)
  (functions
    (fn main (params)
      (ret (closure (params) (ret u32) (effects)
                    (captures (move (closure (regions r) (params) (ret u32)
                                            (effects)
                                            (captures (borrow-mut r u32)))))))
      (effects alloc)
      (locals
        (x u32)
        (f (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow-mut r u32))))
        (g (closure (params) (ret u32) (effects)
                    (captures (move (closure (regions r) (params) (ret u32)
                                            (effects)
                                            (captures (borrow-mut r u32))))))))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (let %2 (closure.make %1 anl_closure_smoke_2ebmneg_core_nested_escape__0))
        (store $f %2)
        (let %3 (capture.env (move $f)))
        (let %4 (closure.make %3 anl_closure_smoke_2ebmneg_core_nested_escape__1))
        (store $g %4)
        (let %5 (move $g))
        (return %5))))
    (fn anl_closure_smoke_2ebmneg_core_nested_escape__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn anl_closure_smoke_2ebmneg_core_nested_escape__1
      (params (e (capture-env (move (closure (regions r) (params) (ret u32)
                                               (effects)
                                               (captures (borrow-mut r u32)))))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r", filename="main.anlir", core=True)

    expect_reject("core_return_escape", '''(anlir 1
  (module smoke.bmneg_core_escape)
  (functions
    (fn main (params)
      (ret (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow-mut r u32))))
      (effects alloc)
      (locals (x u32))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (let %2 (closure.make %1 anl_closure_smoke_2ebmneg_core_escape__0))
        (return %2))))
    (fn anl_closure_smoke_2ebmneg_core_escape__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r", filename="main.anlir", core=True)

    expect_reject("core_shared_handle_type", '''(anlir 1
  (module smoke.bmneg_core_shared)
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn f (params (h (shared u32)))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn g (params (c (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r (shared u32))))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_TYPE_INVALID", "TYPE", "cannot mutably borrow shared handle",
       filename="main.anlir", core=True)

    # S3b-e Core negative cases for aggregate storage.
    core_agg_header = '''(anlir 1
  (module smoke.bmneg_core_agg_MOD)
  (types
    (type struct H
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))))
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32) (h H))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (let %2 (closure.make %1 anl_closure_smoke_2ebmneg_core_agg_MOD__0))
        (let %3 (make.struct H (field f %2)))
        (store $h %3)
'''
    core_agg_lift = '''
        (return %0))))
    (fn anl_closure_smoke_2ebmneg_core_agg_MOD__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
'''
    expect_reject("core_agg_source_conflict",
                  core_agg_header.replace("MOD", "read") +
                  "        (let %4 (copy $x))\n        (drop $h)\n" +
                  core_agg_lift.replace("MOD", "read"),
                  "E_LOAN_CONFLICT", "V5", "place conflicts with an active loan",
                  filename="main.anlir", core=True)

    expect_reject("core_agg_double_drop",
                  core_agg_header.replace("MOD", "dd") +
                  "        (drop $h)\n        (drop $h)\n" +
                  core_agg_lift.replace("MOD", "dd"),
                  "E_INIT_READ", "V1", "use of moved local",
                  filename="main.anlir", core=True)

    expect_reject("core_agg_use_after_move",
                  core_agg_header.replace("MOD", "uam") +
                  "        (let %4 (move $h))\n        (drop $h)\n" +
                  "        (drop %4)\n" +
                  core_agg_lift.replace("MOD", "uam"),
                  "E_INIT_READ", "V1", "use of moved local",
                  filename="main.anlir", core=True)

    expect_reject("core_agg_unconsumed",
                  core_agg_header.replace("MOD", "unc") +
                  core_agg_lift.replace("MOD", "unc"),
                  "E_UNCONSUMED_VALUE", "V4",
                  "owned local is not consumed before return",
                  filename="main.anlir", core=True)

    expect_reject("core_agg_return_escape", '''(anlir 1
  (module smoke.bmneg_core_agg_escape)
  (types
    (type struct H
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))))
  (functions
    (fn f (params) (ret H) (effects alloc)
      (locals (x u32) (h H))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (let %2 (closure.make %1 anl_closure_smoke_2ebmneg_core_agg_escape__0))
        (let %3 (make.struct H (field f %2)))
        (store $h %3)
        (let %4 (move $h))
        (return %4))))
    (fn anl_closure_smoke_2ebmneg_core_agg_escape__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r", filename="main.anlir", core=True)

    expect_reject("core_agg_multi_extract", '''(anlir 1
  (module smoke.bmneg_core_agg_multi)
  (types
    (type struct H2
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))
      (field g (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))))
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32) (y u32) (h H2))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (const u32 2))
        (store $y %1)
        (let %2 (capture.env (borrow-mut r $x)))
        (let %3 (closure.make %2 anl_closure_smoke_2ebmneg_core_agg_multi__0))
        (let %4 (capture.env (borrow-mut r $y)))
        (let %5 (closure.make %4 anl_closure_smoke_2ebmneg_core_agg_multi__1))
        (let %6 (make.struct H2 (field f %3) (field g %5)))
        (store $h %6)
        (let %7 (move (field $h f)))
        (drop %7)
        (drop $h)
        (return %0))))
    (fn anl_closure_smoke_2ebmneg_core_agg_multi__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn anl_closure_smoke_2ebmneg_core_agg_multi__1
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNSUPPORTED", "TYPE",
       "moving a borrow-mut closure out of an aggregate holding multiple "
       "borrow-mut closures is not supported in this version",
       filename="main.anlir", core=True)

    # Command matrix consistency for one borrow-mut rejection.
    p = write_case("neg_matrix", "main.anl", '''(anl 1
  (module smoke.bmneg_matrix)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (drop x)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''')
    expected_re = (r"^E_UNSUPPORTED \[TYPE\] at \d+:\d+: dropping borrow-mut "
                   r"closure capture x is not supported in this version$")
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
    src = '''(anl 1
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
    test_positive_borrow_mut()
    test_positive_core()
    test_positive_handle_borrow_mut()
    test_negative_borrow_mut()
    test_no_closure_stability()
    print(f"closures borrow mut smoke ok ({POS} positives, {NEG} negatives, "
          f"{CORE_NEG} core negatives, {CMD_COUNT} command checks)")
    print("CLOSURES_BORROW_MUT_OK")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
