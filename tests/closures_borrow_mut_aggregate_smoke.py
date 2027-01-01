#!/usr/bin/env python3
"""S3b-e local aggregate storage of borrow-mut closures gate.

Covers:
- storing `(borrow-mut NAME)` closures in local struct fields, enum payloads
  and fixed arrays, calling through fields and extracted bindings, explicit
  and automatic aggregate drop, recursive closure environment release, ending
  transferred exclusive loans and reusing the source afterwards;
- field extraction via `(get h f)`, enum/struct `match` extraction and
  wildcards, fixed-array slice/index extraction and consumption, passing a
  field closure to `call.fn`/top-level functions, mixed Copy/move/borrow-mut
  captures, replacement via `set`, branch/loop local aggregates and nested
  outer closures stored in aggregates;
- stable rejections for source read/move/drop/set/shared-borrow/second
  exclusive capture while the aggregate is alive, double drop, use after
  move, struct/enum/array return escape, moving multiple captured closures,
  by-value/move capture of a closure-holding aggregate, aggregate call
  arguments (S3b-i now accepts direct local aggregate arguments), match/slice
  result extraction and nested inner lift-body capture;
- direct `.anlir` struct/array positives and Core negatives (aggregate source
  conflict, double drop, use after move, unconsumed aggregate, aggregate
  return escape, multi-closure extraction), interpreter vs LLVM native
  line-by-line parity with ASan/LSan clean runs, deterministic emit-llvm
  SHA-256, lower metadata checks without runtime region/loan instructions, no
  unsupported alias attributes and no-closure IR/`.anh` byte stability.
Prints CLOSURES_BORROW_MUT_AGGREGATE_OK and
`closures borrow mut aggregate smoke ok` on success.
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

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-borrow-mut-aggregate-", dir="/tmp"))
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




def test_positive_aggregate():
    p, ll = check_positive_dual("struct_roundtrip", r'''(anl 1
  (module smoke.bma_struct_roundtrip)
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
    for token in (b"region.open", b"region.close", b"borrow.shared",
                  b"borrow.mut", b"loan.end"):
        if token in ll:
            fail("struct_roundtrip: lowered runtime region/loan op", token)
    for token in (b"noalias", b"dereferenceable", b"nonnull"):
        if token in ll:
            fail("struct_roundtrip: unsupported alias attribute", token)
    low = run([ANLANG, "lower", p])
    ltext = low.stdout.decode("utf-8", "replace")
    if low.returncode != 0 or low.stderr:
        fail("struct_roundtrip: lower failed", low.stderr)
    for needle in ("(capture.env (borrow-mut r0 $x))",
                   "(closure.make", "(make.struct Holder", "(drop $h)"):
        if needle not in ltext:
            fail("struct_roundtrip: lowered Core missing metadata", needle,
                 ltext)
    for needle in ("region.open", "region.close", "borrow.shared",
                   "borrow.mut", "loan.end"):
        if needle in ltext:
            fail("struct_roundtrip: lowered Core used runtime region/loan op",
                 needle)

    check_positive_dual("struct_get_extract", r'''(anl 1
  (module smoke.bma_struct_get)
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

    # Extracted closure owns the loan; dropping the emptied aggregate before
    # consuming the closure must not end it or corrupt the closure value.
    check_positive_dual("struct_get_extract_drop_order", r'''(anl 1
  (module smoke.bma_struct_get_order)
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
    (drop h)
    (let a (call.fn g))
    (drop g)
    (set x (const u32 100))
    (return (add a x))))
''', expected_ret=105)

    check_positive_dual("struct_field_call_fn_args", r'''(anl 1
  (module smoke.bma_struct_args)
  (type struct Holder
    (field f (closure (regions r) (params u32) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params (y u32)) (ret u32) (effects)
              (captures (borrow-mut x))
              (write x (add (deref x) y))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let a (call.fn (get h f) (const u32 2)))
    (let b (call.fn (get h f) (const u32 3)))
    (drop h)
    (set x (const u32 100))
    (return (add a (add b x)))))
''', expected_ret=117)

    check_positive_dual("struct_pass_field_to_function", r'''(anl 1
  (module smoke.bma_struct_pass)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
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
    (let h (make Holder (field f f)))
    (let r (call apply (get h f)))
    (drop h)
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=15)

    check_positive_dual("struct_match_extract", r'''(anl 1
  (module smoke.bma_struct_match)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let r (match h
             (Holder (field f f2)) (do (let v (call.fn f2)) (drop f2) v)))
    (set x (const u32 100))
    (return (add r x))))
''', expected_ret=105)

    check_positive_dual("enum_drop", r'''(anl 1
  (module smoke.bma_enum_drop)
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let e (make E a (field f f)))
    (drop e)
    (set x (const u32 100))
    (return x)))
''', expected_ret=100)

    check_positive_dual("enum_match_extract", r'''(anl 1
  (module smoke.bma_enum_match)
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

    check_positive_dual("enum_wildcard_drop", r'''(anl 1
  (module smoke.bma_enum_wild)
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
             (a _) (const u32 7)
             (b) (const u32 0)))
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=17)

    check_positive_dual("array_drop", r'''(anl 1
  (module smoke.bma_array_drop)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let a (array (closure (regions r) (params) (ret u32) (effects)
                            (captures (borrow-mut r u32))) f))
    (drop a)
    (set x (const u32 100))
    (return x)))
''', expected_ret=100)

    check_positive_dual("array_index_extract", r'''(anl 1
  (module smoke.bma_array_idx)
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

    check_positive_dual("array_two_closures_drop", r'''(anl 1
  (module smoke.bma_array_two)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 2))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (borrow-mut y))
              (return (deref y))))
    (let a (array (closure (regions r) (params) (ret u32) (effects)
                            (captures (borrow-mut r u32))) f g))
    (drop a)
    (set x (const u32 5))
    (set y (const u32 6))
    (return (add x y))))
''', expected_ret=11)

    check_positive_dual("auto_drop_on_return", r'''(anl 1
  (module smoke.bma_auto_drop)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let h (make Holder (field f
      (closure (params) (ret u32) (effects) (captures (borrow-mut x))
        (write x (add (deref x) (const u32 4)))
        (return (deref x))))))
    (return (call.fn (get h f)))))
''', expected_ret=5)

    check_positive_dual("set_aggregate_replaces", r'''(anl 1
  (module smoke.bma_set_agg)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 10))
    (let h (make Holder (field f
      (closure (params) (ret u32) (effects) (captures (borrow-mut x))
        (write x (add (deref x) (const u32 2)))
        (return (deref x))))))
    (set h (make Holder (field f
      (closure (params) (ret u32) (effects) (captures (borrow-mut y))
        (write y (add (deref y) (const u32 3)))
        (return (deref y))))))
    (let r (call.fn (get h f)))
    (drop h)
    (set x (const u32 50))
    (return (add r (add x y)))))
''', expected_ret=76)

    check_positive_dual("if_branch_aggregate", r'''(anl 1
  (module smoke.bma_if_agg)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let b (const bool true))
    (let x (const u32 1))
    (let h (if b
             (make Holder (field f
               (closure (params) (ret u32) (effects) (captures (borrow-mut x))
                 (write x (add (deref x) (const u32 2)))
                 (return (deref x)))))
             (make Holder (field f
               (closure (params) (ret u32) (effects) (captures (borrow-mut x))
                 (write x (add (deref x) (const u32 3)))
                 (return (deref x)))))))
    (let r (call.fn (get h f)))
    (drop h)
    (set x (const u32 20))
    (return (add r x))))
''', expected_ret=23)

    check_positive_dual("loop_local_aggregate", r'''(anl 1
  (module smoke.bma_loop_agg)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let acc (const u32 0))
    (let i (const u32 0))
    (while (lt i (const u32 3))
      (do
        (let x i)
        (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
                  (write x (add (deref x) (const u32 1)))
                  (return (deref x))))
        (let h (make Holder (field f f)))
        (set acc (add acc (call.fn (get h f))))
        (drop h)
        (set i (add i (const u32 1)))))
    (return acc)))
''', expected_ret=6)

    check_positive_dual("mixed_captures_aggregate", r'''(anl 1
  (module smoke.bma_mixed)
  (type struct S (field v u32))
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (copy u32) (move S) (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let k (const u32 2))
    (let s (make S (field v (const u32 3))))
    (let x (const u32 5))
    (let f (closure (params) (ret u32) (effects)
              (captures k (move s) (borrow-mut x))
              (write x (add (deref x) k))
              (set s (make S (field v (add (get s v) k))))
              (return (add (deref x) (get s v)))))
    (let h (make Holder (field f f)))
    (let a (call.fn (get h f)))
    (drop h)
    (set x (const u32 10))
    (return (add a x))))
''', expected_ret=22)

    outer_type = ("(closure (params) (ret u32) (effects) (captures (move "
                  "(closure (regions r) (params) (ret u32) (effects) "
                  "(captures (borrow-mut r u32))))))")
    check_positive_dual("nested_outer_aggregate_struct", f'''(anl 1
  (module smoke.bma_nested)
  (type struct Holder (field g {outer_type}))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let h (make Holder (field g g)))
    (let a (call.fn (get h g)))
    (let b (call.fn (get h g)))
    (drop h)
    (set x (const u32 100))
    (return (add a (add b x)))))
''', expected_ret=114)

    # S3b-f: inner (borrow-mut x) closure constructed inside an outer lift
    # body, stored in a local struct, called, dropped with the aggregate, and
    # the outer source becomes reusable before the outer closure returns.
    check_positive_dual("nested_inner_aggregate", r'''(anl 1
  (module smoke.bma_nested_inner)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (write x (add (deref x) (const u32 5)))
                        (return (deref x))))
              (let h (make Holder (field f g)))
              (let v (call.fn (get h f)))
              (drop h)
              (write x (add (deref x) (const u32 1)))
              (return (deref x))))
    (let r (call.fn f))
    (drop f)
    (set x (const u32 100))
    (return (add r x))))
''', expected_ret=107)

    # S3b-g: an outer closure move-captures the local aggregate holding a
    # borrow-mut closure; the exclusive loan rides on the outer closure.
    check_positive_dual("outer_move_capture", r'''(anl 1
  (module smoke.bma_outer_move)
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
    (drop g)
    (set x (const u32 100))
    (return (add a x))))
''', expected_ret=105)

    # Import rewrite: imported module constructs/calls/drops aggregate-held
    # borrow-mut closures and extracts/configures sources.
    d = TMP / "import_case"
    d.mkdir(parents=True, exist_ok=True)
    lib_src = r'''(anl 1
  (module smoke.bma_lib)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn bump (params (x u32)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 3)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let r (call.fn (get h f)))
    (drop h)
    (let y x)
    (return (add r y)))
  (fn extract (params (x u32)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 5)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let g (get h f))
    (let r (call.fn g))
    (drop g)
    (drop h)
    (set x (const u32 20))
    (return (add r x))))
'''
    (d / "lib.anl").write_text(lib_src, encoding="utf-8")
    main_dir = TMP / "import_main"
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "lib.anl").write_text(lib_src, encoding="utf-8")
    main = main_dir / "main.anl"
    main.write_text(r'''(anl 1
  (module smoke.bma_main)
  (import "lib.anl" (only bump extract))
  (fn main (params) (ret u32) (effects alloc)
    (let a (call bump (const u32 4)))
    (let b (call extract (const u32 1)))
    (return (add a b))))
''', encoding="utf-8")
    ri = run([ANLANG, "run", main])
    if ri.returncode != 0 or ri.stdout != b"40\n" or ri.stderr:
        fail("import aggregate closure interpreter mismatch", ri.stdout,
             ri.stderr)
    exe = TMP / "import_main.bin"
    rb = run([ANLANG, "build", main, "-o", exe])
    if rb.returncode != 0 or not exe.exists():
        fail("import aggregate closure build failed", rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    if rn.returncode != 40 or rn.stdout != b"" or rn.stderr:
        fail("import aggregate closure native mismatch",
             f"rc={rn.returncode}", "stdout=" + repr(rn.stdout),
             "stderr=" + repr(rn.stderr))
    global POS
    POS += 1

    check_positive_dual("aggregate_call_argument", r'''(anl 1
  (module smoke.bma_pos_agg_arg)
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
    check_positive_dual("core_agg_struct", r'''(anlir 1
  (module smoke.bma_core_struct)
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
          (let %2 (closure.make %1 anl_closure_smoke_2ebma_core_struct__0))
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
    (fn anl_closure_smoke_2ebma_core_struct__0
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
''', expected_ret=18, filename="main.anlir")

    check_positive_dual("core_agg_array", r'''(anlir 1
  (module smoke.bma_core_array)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals
        (x u32)
        (a (array (closure (regions r) (params) (ret u32) (effects)
                           (captures (borrow-mut r u32))) 1)))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (store $x %0)
          (let %1 (capture.env (borrow-mut r $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2ebma_core_array__0))
          (let %3 (make.array (array (closure (regions r) (params) (ret u32)
                                              (effects)
                                              (captures (borrow-mut r u32)))
                                      1) %2))
          (store $a %3)
          (drop $a)
          (let %4 (copy $x))
          (drop $x)
          (return %4))))
    (fn anl_closure_smoke_2ebma_core_array__0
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
''', expected_ret=1, filename="main.anlir")


def test_negative_aggregate():
    global NEG, CMD_COUNT
    agg_header = r'''(anl 1
  (module smoke.bma_neg_MOD)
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
            ("source_read_while_live", "(let y x)\n    (drop h)\n    (return y)"),
            ("source_move_while_live", "(let y x)\n    (drop h)\n    (return y)"),
            ("source_drop_while_live",
             "(drop x)\n    (drop h)\n    (return (const u32 0))"),
            ("source_set_while_live",
             "(set x (const u32 2))\n    (drop h)\n    (return x)"),
            ("source_borrow_while_live",
             "(let y (with-borrow x b (deref b)))\n    (drop h)\n    (return y)")):
        expect_reject(label, agg_header.replace("MOD", label) + body + "))\n",
                      "E_LOAN_CONFLICT", "ANL",
                      "place conflicts with an active loan")

    expect_reject("second_closure_while_live",
                  agg_header.replace("MOD", "second") + r'''(let g (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (drop g)
    (drop h)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "V5",
       "new loan conflicts with an active loan")

    expect_reject("struct_double_drop",
                  agg_header.replace("MOD", "dd") + r'''(drop h)
    (drop h)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("struct_use_after_move",
                  agg_header.replace("MOD", "uam") + r'''(let h2 h)
    (drop h)
    (drop h2)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("struct_return_escape", r'''(anl 1
  (module smoke.bma_neg_escape)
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

    expect_reject("enum_return_escape", r'''(anl 1
  (module smoke.bma_neg_enum_escape)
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

    expect_reject("array_return_escape", r'''(anl 1
  (module smoke.bma_neg_array_escape)
  (fn make (params)
    (ret (array (closure (regions r) (params) (ret u32) (effects)
                         (captures (borrow-mut r u32))) 1))
    (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (return (array (closure (regions r) (params) (ret u32) (effects)
                            (captures (borrow-mut r u32))) f)))
  (fn main (params) (ret u32) (effects abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    expect_reject("array_multi_extract", r'''(anl 1
  (module smoke.bma_neg_multi_array)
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

    expect_reject("struct_multi_extract", r'''(anl 1
  (module smoke.bma_neg_multi_struct)
  (type struct Holder2
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32))))
    (field g (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 2))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (borrow-mut y))
              (return (deref y))))
    (let h (make Holder2 (field f f) (field g g)))
    (let f2 (get h f))
    (drop f2)
    (drop h)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "moving a borrow-mut closure out of an aggregate holding multiple "
       "borrow-mut closures is not supported in this version")

    expect_reject("capture_aggregate_by_value",
                  agg_header.replace("MOD", "capv") + r'''(let g (closure (params) (ret u32) (effects) (captures h)
              (return (const u32 0))))
    (drop g)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "nested closure captures of borrow-mut closures are not supported in this version")

    expect_reject("aggregate_call_argument_use_after_move", r'''(anl 1
  (module smoke.bma_neg_agg_arg_uam)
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
  (module smoke.bma_neg_agg_arg_esc)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder)) (ret Holder) (effects alloc)
    (return h))
  (fn main (params) (ret u32) (effects abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    # S3b-j: enum payload closure returned from a match expression (the
    # previous S3b-e unsupported negative is now a dual-backend positive).
    check_positive_dual("match_result_closure", r'''(anl 1
  (module smoke.bma_match_result)
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32))))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 2))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (borrow-mut y))
              (return (deref y))))
    (let e (make E a (field f f)))
    (let h (match e
             (a f2) f2
             (b f3) f3))
    (let r (call.fn h))
    (drop h)
    (drop g)
    (set x (const u32 100))
    (set y (const u32 50))
    (return (add r (add x y)))))
''', expected_ret=155)

    expect_reject("match_result_closure_source_conflict", r'''(anl 1
  (module smoke.bma_neg_match_conflict)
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
    (let y x)
    (drop h)
    (return y)))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    expect_reject("match_result_closure_return_escape", r'''(anl 1
  (module smoke.bma_neg_match_escape)
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32))))))
  (fn make (params)
    (ret (closure (regions r) (params) (ret u32) (effects)
                  (captures (borrow-mut r u32))))
    (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let e (make E a (field f f)))
    (return (match e
              (a f2) f2
              (b f3) f3)))
  (fn main (params) (ret u32) (effects abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    expect_reject("slice_result_closure", r'''(anl 1
  (module smoke.bma_neg_slice_result)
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

    expect_reject("nested_inner_source_conflict", r'''(anl 1
  (module smoke.bma_neg_nested_inner_src)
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

    expect_reject("nested_inner_return_escape", r'''(anl 1
  (module smoke.bma_neg_nested_inner_escape)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (return g)))
    (drop f)
    (return (const u32 0))))
''', "E_REGION_ESCAPE", "REGION", "closure escapes captured region r0")

    expect_reject("nested_inner_capture_by_outer_value", r'''(anl 1
  (module smoke.bma_neg_nested_inner_outer)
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

    # Core negatives.
    core_header = r'''(anlir 1
  (module smoke.bma_neg_core_MOD)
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
        (let %2 (closure.make %1 anl_closure_smoke_2ebma_MOD__0))
        (let %3 (make.struct H (field f %2)))
        (store $h %3)
'''
    core_lift = r'''
        (return %0))))
    (fn anl_closure_smoke_2ebma_MOD__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
'''
    expect_reject("core_agg_source_conflict",
                  core_header.replace("MOD", "read") +
                  "        (let %4 (copy $x))\n        (drop $h)\n" +
                  core_lift.replace("MOD", "read"),
                  "E_LOAN_CONFLICT", "V5", "place conflicts with an active loan",
                  filename="main.anlir", core=True)

    expect_reject("core_agg_double_drop",
                  core_header.replace("MOD", "dd") +
                  "        (drop $h)\n        (drop $h)\n" +
                  core_lift.replace("MOD", "dd"),
                  "E_INIT_READ", "V1", "use of moved local",
                  filename="main.anlir", core=True)

    expect_reject("core_agg_use_after_move",
                  core_header.replace("MOD", "uam") +
                  "        (let %4 (move $h))\n        (drop $h)\n"
                  "        (drop %4)\n" +
                  core_lift.replace("MOD", "uam"),
                  "E_INIT_READ", "V1", "use of moved local",
                  filename="main.anlir", core=True)

    expect_reject("core_agg_unconsumed",
                  core_header.replace("MOD", "unc") +
                  core_lift.replace("MOD", "unc"),
                  "E_UNCONSUMED_VALUE", "V4",
                  "owned local is not consumed before return",
                  filename="main.anlir", core=True)

    expect_reject("core_agg_return_escape", r'''(anlir 1
  (module smoke.bma_neg_core_escape)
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
        (let %2 (closure.make %1 anl_closure_smoke_2ebma_core_escape__0))
        (let %3 (make.struct H (field f %2)))
        (store $h %3)
        (let %4 (move $h))
        (return %4))))
    (fn anl_closure_smoke_2ebma_core_escape__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r", filename="main.anlir", core=True)

    expect_reject("core_agg_multi_extract", r'''(anlir 1
  (module smoke.bma_neg_core_multi)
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
        (let %3 (closure.make %2 anl_closure_smoke_2ebma_core_multi__0))
        (let %4 (capture.env (borrow-mut r $y)))
        (let %5 (closure.make %4 anl_closure_smoke_2ebma_core_multi__1))
        (let %6 (make.struct H2 (field f %3) (field g %5)))
        (store $h %6)
        (let %7 (move (field $h f)))
        (drop %7)
        (drop $h)
        (return %0))))
    (fn anl_closure_smoke_2ebma_core_multi__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn anl_closure_smoke_2ebma_core_multi__1
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNSUPPORTED", "TYPE",
       "moving a borrow-mut closure out of an aggregate holding multiple "
       "borrow-mut closures is not supported in this version",
       filename="main.anlir", core=True)

    # Command matrix consistency for one aggregate rejection.
    p = write_case("neg_matrix", "main.anl", agg_header.replace("MOD", "matrix") +
                   "(drop h)\n    (drop h)\n    (return (const u32 0))))\n")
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
    test_positive_aggregate()
    test_positive_core()
    test_negative_aggregate()
    test_no_closure_stability()
    print(f"closures borrow mut aggregate smoke ok ({POS} positives, {NEG} "
          f"negatives, {CORE_NEG} core negatives, {CMD_COUNT} command checks)")
    print("CLOSURES_BORROW_MUT_AGGREGATE_OK")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
