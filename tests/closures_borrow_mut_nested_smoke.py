#!/usr/bin/env python3
"""S3b-d nested borrow-mut closure capture gate.

Covers:
- an outer closure capturing an already-constructed `(borrow-mut NAME)`
  closure by `(move NAME)`, calling the moved inner closure via `call.fn`
  inside its body, dropping the inner closure when the outer closure is
  dropped/consumed, and keeping the source exclusive loan enforced while the
  moved closure lives inside the outer closure (source becomes reusable after
  drop or consuming call);
- mixed Copy/move/borrow-mut capture ordering, branch and loop construction/
  drop, triple move-chain nesting, unsafe outer closures, outer closure
  passing across synchronous function boundaries (S3b-b interaction) and
  import rewriting;
- S3b-e aggregate storage of the nested outer closure (struct field, enum
  payload, fixed array) with call/drop/field extraction ending the source loan;
- stable rejections for inner nested `(borrow-mut x)` construction inside a
  lift body, use-after-move/double drop of the outer or inner closure, source
  read/write/drop/move/shared-borrow/new-loan conflicts while the outer
  closure is alive, returning/parameter escape of the outer closure,
  aggregate survival conflicts (source access while aggregate alive, double
  drop, aggregate return escape), non-Copy move-out/drop/capture-as-
  value of the moved inner capture, missing alloc on outer construction,
  unsafe call context and capture-by-borrow/bare-copy of an outer closure;
- direct `.anlir` positives and Core negatives (outer flattening, source
  conflict, return escape, double drop, borrow capture rejection), interpreter
  vs LLVM native line-by-line parity with ASan/LSan clean runs, deterministic
  emit-llvm SHA-256, lower metadata checks without runtime region/loan ops,
  no unsupported alias attributes, and no-closure IR/`.anh` byte stability.
Prints CLOSURES_BORROW_MUT_NESTED_OK and
`closures borrow mut nested smoke ok` on success.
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

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-borrow-mut-nested-", dir="/tmp"))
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


def native_run(label, exe, expected_stdout, expected_ret):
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
    native_run(label, exe, expected_stdout, expected_ret)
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


def test_positive_nested():
    global POS
    p, ll = check_positive_dual("outer_move_repeat_drop_reuse", '''(anl 1
  (module smoke.bd_primary)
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
    for token in (b"region.open", b"region.close", b"borrow.shared",
                  b"borrow.mut", b"loan.end"):
        if token in ll:
            fail("outer_move_repeat_drop_reuse: lowered runtime region/loan op",
                 token)
    for token in (b"noalias", b"dereferenceable", b"nonnull"):
        if token in ll:
            fail("outer_move_repeat_drop_reuse: unsupported alias attribute",
                 token)
    low = run([ANLANG, "lower", p])
    ltext = low.stdout.decode("utf-8", "replace")
    if low.returncode != 0 or low.stderr:
        fail("outer_move_repeat_drop_reuse: lower failed", low.stderr)
    for needle in ("(capture.env (move $f))",
                   "(capture-env (move (closure (regions r0) (params) (ret u32) "
                   "(effects) (captures (borrow-mut r0 u32)))))",
                   "(closure.drop $g)",
                   "(call.closure $f)"):
        if needle not in ltext:
            fail("outer_move_repeat_drop_reuse: lowered Core missing metadata",
                 needle, ltext)
    for needle in ("region.open", "region.close", "borrow.shared",
                   "borrow.mut", "loan.end"):
        if needle in ltext:
            fail("outer_move_repeat_drop_reuse: lowered Core used runtime "
                 "region/loan op", needle)

    check_positive_dual("outer_mixed_captures_branch", '''(anl 1
  (module smoke.bd_mixed)
  (type struct S (field v u32))
  (fn main (params) (ret u32) (effects alloc)
    (let k (const u32 2))
    (let s (make S (field v (const u32 3))))
    (let x (const u32 5))
    (let b (const bool true))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 1)))
              (return (deref x))))
    (let g (if b
               (closure (params) (ret u32) (effects)
                 (captures k (move f) (move s))
                 (set s (make S (field v (add (get s v) k))))
                 (let r (call.fn f))
                 (return (add r (get s v))))
               (closure (params) (ret u32) (effects)
                 (captures k (move f) (move s))
                 (return (const u32 0)))))
    (let a (call.fn g))
    (let c (call.fn g))
    (drop g)
    (let y x)
    (return (add a (add c y)))))
''', expected_ret=32)

    check_positive_dual("outer_loop_construction_drop", '''(anl 1
  (module smoke.bd_loop)
  (fn main (params) (ret u32) (effects alloc)
    (let acc (const u32 0))
    (let i (const u32 0))
    (while (lt i (const u32 3))
      (do
        (let x i)
        (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
                  (write x (add (deref x) (const u32 1)))
                  (return (deref x))))
        (let g (closure (params) (ret u32) (effects) (captures (move f))
                  (let r (call.fn f))
                  (return r)))
        (set acc (add acc (call.fn g)))
        (drop g)
        (set i (add i (const u32 1)))))
    (return acc)))
''', expected_ret=6)

    check_positive_dual("outer_triple_move_chain", '''(anl 1
  (module smoke.bd_triple)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 1)))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let h (closure (params) (ret u32) (effects) (captures (move g))
              (let r (call.fn g))
              (return r)))
    (let a (call.fn h))
    (let b (call.fn h))
    (drop h)
    (set x (const u32 10))
    (return (add a (add b x)))))
''', expected_ret=15)

    check_positive_dual("outer_pass_top_level", '''(anl 1
  (module smoke.bd_pass)
  (fn apply (params (g (closure (params) (ret u32) (effects)
                               (captures (move (closure (regions r)
                                                        (params) (ret u32)
                                                        (effects)
                                                        (captures (borrow-mut r u32))))))))
    (ret u32) (effects alloc)
    (let v (call.fn g))
    (drop g)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let a (call apply g))
    (set x (const u32 10))
    (return (add a x))))
''', expected_ret=15)

    check_positive_dual("outer_pass_callfn_param", '''(anl 1
  (module smoke.bd_callfn)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let h (closure (params (q (closure (params) (ret u32) (effects)
                                   (captures (move (closure (regions r)
                                                           (params) (ret u32)
                                                           (effects)
                                                           (captures (borrow-mut r u32))))))))
              (ret u32) (effects alloc) (captures)
              (let v (call.fn q))
              (drop q)
              (return v)))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let a (call.fn h g))
    (set x (const u32 10))
    (return (add a x))))
''', expected_ret=15)

    check_positive_dual("outer_callee_constructs_from_param", '''(anl 1
  (module smoke.bd_callee)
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

    check_positive_dual("outer_unsafe_capture_call", '''(anl 1
  (module smoke.bd_unsafe)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 2)))
              (return (deref x))))
    (let g (closure (safety unsafe) (params) (ret u32) (effects)
              (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let v (unsafe (call.fn g)))
    (drop g)
    (return v)))
''', expected_ret=3)

    # S3b-e: nested outer closure stored in local aggregates (struct field,
    # enum payload, fixed array) pauses the source loan until the aggregate is
    # dropped/consumed, then the source is reusable.
    outer_type = ("(closure (params) (ret u32) (effects) (captures (move "
                  "(closure (regions r) (params) (ret u32) (effects) "
                  "(captures (borrow-mut r u32))))))")
    check_positive_dual("nested_outer_aggregate_struct", f'''(anl 1
  (module smoke.bd_pos_agg_struct)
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

    check_positive_dual("nested_outer_aggregate_enum", f'''(anl 1
  (module smoke.bd_pos_agg_enum)
  (type enum E (variant a (field g {outer_type})))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let e (make E a (field g g)))
    (let r (match e
             (a g2) (do (let v (call.fn g2)) (drop g2) v)))
    (set x (const u32 100))
    (return (add r x))))
''', expected_ret=105)

    check_positive_dual("nested_outer_aggregate_array", f'''(anl 1
  (module smoke.bd_pos_agg_array)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let a (array {outer_type} g))
    (let v (with-slice-mut a 0 1 s
      (with-index-mut s (const u64 0) (r)
        (do
          (let h (deref r))
          (let z (call.fn h))
          (drop h)
          z)
        (const u32 0))))
    (drop a)
    (set x (const u32 100))
    (return (add v x))))
''', expected_ret=105)

    # Import rewrite: imported module constructs/calls/drops a nested outer
    # closure capturing a borrow-mut closure.
    d = TMP / "import_case"
    d.mkdir(parents=True, exist_ok=True)
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.bd_lib)
  (fn bump (params (a u32)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut a))
              (write a (add (deref a) (const u32 3)))
              (return (deref a))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let r (call.fn g))
    (drop g)
    (return r)))
''', encoding="utf-8")
    main_dir = TMP / "import_main"
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "lib.anl").write_text((d / "lib.anl").read_text(),
                                      encoding="utf-8")
    main = main_dir / "main.anl"
    main.write_text('''(anl 1
  (module smoke.bd_main)
  (import "lib.anl" (only bump))
  (fn main (params) (ret u32) (effects alloc)
    (return (call bump (const u32 4)))))
''', encoding="utf-8")
    ri = run([ANLANG, "run", main])
    if ri.returncode != 0 or ri.stdout != b"7\n" or ri.stderr:
        fail("import nested outer closure interpreter mismatch", ri.stdout,
             ri.stderr)
    exe = TMP / "import_main.bin"
    rb = run([ANLANG, "build", main, "-o", exe])
    if rb.returncode != 0 or not exe.exists():
        fail("import nested outer closure build failed", rb.stderr)
    external_native = subprocess.run([str(exe)], cwd=str(ROOT),
                                     env=asan_env(),
                                     stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, timeout=180)
    if external_native.returncode != 7 or external_native.stdout != b"" or \
            external_native.stderr:
        fail("import nested outer closure native mismatch",
             f"rc={external_native.returncode}",
             "stdout=" + repr(external_native.stdout),
             "stderr=" + repr(external_native.stderr))
    POS += 1


    # S3b-f: inner (borrow-mut x) closure constructed and used inside the
    # outer lift body; dropping it releases the temporary exclusive loan.
    check_positive_dual("inner_lift_construct_call_drop", '''(anl 1
  (module smoke.bdn_inner_pos)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (write x (add (deref x) (const u32 4)))
                        (return (deref x))))
              (let a (call.fn g))
              (drop g)
              (write x (add (deref x) (const u32 2)))
              (return (deref x))))
    (let r (call.fn f))
    (drop f)
    (set x (const u32 100))
    (return (add r x))))
''', expected_ret=107)


def test_positive_core():
    global POS
    ns = '''(anlir 1
  (module smoke.bd_core_nested)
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
          (let %2 (closure.make %1 anl_closure_smoke_2ebd_core_nested__0))
          (store $f %2)
          (let %3 (capture.env (move $f)))
          (let %4 (closure.make %3 anl_closure_smoke_2ebd_core_nested__1))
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
    (fn anl_closure_smoke_2ebd_core_nested__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry
        (let %0 (capture.get $e 0))
        (let %1 (const u32 9))
        (store (deref %0) %1)
        (let %2 (copy (deref %0)))
        (return %2))))
    (fn anl_closure_smoke_2ebd_core_nested__1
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
    p = write_case("core_nested_pos", "main.anlir", ns)
    r = run([ANLANG, "check", p])
    if r.returncode != 0 or b"check ok" not in r.stdout or r.stderr:
        fail("core nested outer check failed", r.stdout, r.stderr)
    ri = run([ANLANG, "run", p])
    if ri.returncode != 0 or ri.stdout != b"27\n" or ri.stderr:
        fail("core nested outer interpreter mismatch", ri.stdout, ri.stderr)
    exe = TMP / "core_nested_pos.bin"
    rb = run([ANLANG, "build", p, "-o", exe])
    if rb.returncode != 0 or not exe.exists():
        fail("core nested outer build failed", rb.stderr)
    native_run("core_nested_pos", exe, b"", 27)
    ll1 = run([ANLANG, "emit-llvm", p])
    ll2 = run([ANLANG, "emit-llvm", p])
    if (ll1.returncode != 0 or ll2.returncode != 0 or ll1.stderr or
            ll2.stderr or not ll1.stdout or ll1.stdout != ll2.stdout):
        fail("core nested outer emit-llvm determinism failed",
             ll1.stderr, ll2.stderr)
    h1 = hashlib.sha256(ll1.stdout).hexdigest()
    h2 = hashlib.sha256(ll2.stdout).hexdigest()
    if len(h1) != 64 or h1 != h2:
        fail("core nested outer emit-llvm SHA-256 mismatch", h1, h2)
    for token in (b"noalias", b"dereferenceable", b"nonnull"):
        if token in ll1.stdout:
            fail("core nested outer: unsupported alias attribute", token)
    POS += 1


def test_negative_nested():
    global NEG, CMD_COUNT
    nested_msg = ("nested closure captures of borrow-mut closures are not "
                  "supported in this version")

    expect_reject("nested_inner_source_conflict", '''(anl 1
  (module smoke.bdn_neg_inner_conflict)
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

    expect_reject("nested_inner_return_escape", '''(anl 1
  (module smoke.bdn_neg_inner_escape)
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

    expect_reject("nested_inner_capture_by_outer_move", '''(anl 1
  (module smoke.bdn_neg_inner_outer)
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
''', "E_UNSUPPORTED", "TYPE", nested_msg)

    expect_reject("nested_outer_use_after_move", '''(anl 1
  (module smoke.bdn_neg_uam)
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

    expect_reject("nested_outer_double_drop", '''(anl 1
  (module smoke.bdn_neg_dd)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (drop g)
    (drop g)
    (return x)))
''', "E_INIT_READ", "V1", "use of moved local")

    for label, body, code, rule, msg in (
            ("nested_outer_source_read_live", "(let y x)\n    (drop g)\n    (return y)",
             "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan"),
            ("nested_outer_source_set_live",
             "(set x (const u32 2))\n    (drop g)\n    (return x)",
             "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan"),
            ("nested_outer_source_drop_live",
             "(drop x)\n    (drop g)\n    (return (const u32 0))",
             "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan"),
            ("nested_outer_source_shared_borrow_live",
             "(let y (with-borrow x b (deref b)))\n    (drop g)\n    (return y)",
             "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")):
        expect_reject(label, f'''(anl 1
  (module smoke.bdn_neg_{label})
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    {body}))
''', code, rule, msg)

    expect_reject("nested_outer_source_move_live", '''(anl 1
  (module smoke.bdn_neg_srcmove)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1))))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut s))
              (return (get s x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let t s)
    (drop t)
    (drop g)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    expect_reject("nested_outer_source_second_mut_live", '''(anl 1
  (module smoke.bdn_neg_second)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let h (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (drop h)
    (drop g)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "V5", "new loan conflicts with an active loan")

    expect_reject("nested_outer_return_escape", '''(anl 1
  (module smoke.bdn_neg_escape)
  (fn make (params)
    (ret (closure (params) (ret u32) (effects)
                  (captures (move (closure (regions r) (params) (ret u32)
                                          (effects)
                                          (captures (borrow-mut r u32)))))))
    (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (return (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r))))
  (fn main (params) (ret u32) (effects alloc abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r0")

    expect_reject("nested_outer_param_return_escape", '''(anl 1
  (module smoke.bdn_neg_param_escape)
  (fn idf (params (g (closure (params) (ret u32) (effects)
                              (captures (move (closure (regions r)
                                                       (params) (ret u32)
                                                       (effects)
                                                       (captures (borrow-mut r u32))))))))
    (ret (closure (params) (ret u32) (effects)
                  (captures (move (closure (regions r) (params) (ret u32)
                                          (effects)
                                          (captures (borrow-mut r u32)))))))
    (effects alloc)
    (return g))
  (fn main (params) (ret u32) (effects alloc abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    outer_type = ("(closure (params) (ret u32) (effects) (captures (move "
                  "(closure (regions r) (params) (ret u32) (effects) "
                  "(captures (borrow-mut r u32))))))")
    expect_reject("nested_outer_aggregate_source_conflict", f'''(anl 1
  (module smoke.bdn_neg_agg_src)
  (type struct Holder (field g {outer_type}))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let h (make Holder (field g g)))
    (let y x)
    (drop h)
    (return y)))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    expect_reject("nested_outer_aggregate_double_drop", f'''(anl 1
  (module smoke.bdn_neg_agg_dd)
  (type struct Holder (field g {outer_type}))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let h (make Holder (field g g)))
    (drop h)
    (drop h)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("nested_outer_aggregate_return_escape", f'''(anl 1
  (module smoke.bdn_neg_agg_escape)
  (type struct Holder (field g {outer_type}))
  (fn make (params) (ret Holder) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (return (make Holder (field g g))))
  (fn main (params) (ret u32) (effects abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    expect_reject("nested_outer_inner_capture_drop", '''(anl 1
  (module smoke.bdn_neg_drop_cap)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (drop f)
              (return (const u32 0))))
    (drop g)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL",
       "cannot move out of owned closure capture; use set or return a copied "
       "value")

    expect_reject("nested_outer_inner_capture_value", '''(anl 1
  (module smoke.bdn_neg_cap_value)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let h f)
              (drop h)
              (return (const u32 0))))
    (drop g)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL",
       "cannot move out of owned closure capture; use set or return a copied "
       "value")

    expect_reject("nested_outer_missing_alloc", '''(anl 1
  (module smoke.bdn_neg_alloc)
  (fn wrap (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects)
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let v (call.fn g))
    (drop g)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (return (call wrap f))))
''', "E_EFFECT_MISMATCH", "V11", "closure construction requires alloc")

    expect_reject("nested_outer_unsafe_call_safe_ctx", '''(anl 1
  (module smoke.bdn_neg_unsafe)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (safety unsafe) (params) (ret u32) (effects)
              (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let v (call.fn g))
    (drop g)
    (return v)))
''', "E_UNSAFE_CONTEXT", "UNSAFE",
       "call to unsafe closure requires unsafe context")

    expect_reject("nested_outer_capture_by_borrow", '''(anl 1
  (module smoke.bdn_neg_borrowcap)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (let h (closure (params) (ret u32) (effects) (captures (borrow g))
              (return (const u32 0))))
    (drop h)
    (drop g)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", nested_msg)

    # Core negatives.
    expect_reject("core_nested_outer_source_conflict", '''(anlir 1
  (module smoke.bdn_core_conflict)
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
        (let %2 (closure.make %1 anl_closure_smoke_2ebdn_core_conflict__0))
        (store $f %2)
        (let %3 (capture.env (move $f)))
        (let %4 (closure.make %3 anl_closure_smoke_2ebdn_core_conflict__1))
        (store $g %4)
        (let %5 (copy $x))
        (return %5))))
    (fn anl_closure_smoke_2ebdn_core_conflict__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn anl_closure_smoke_2ebdn_core_conflict__1
      (params (e (capture-env (move (closure (regions r) (params) (ret u32)
                                               (effects)
                                               (captures (borrow-mut r u32)))))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_LOAN_CONFLICT", "V5", "place conflicts with an active loan",
       filename="main.anlir", core=True)

    expect_reject("core_nested_outer_return_escape", '''(anlir 1
  (module smoke.bdn_core_escape)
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
        (let %2 (closure.make %1 anl_closure_smoke_2ebdn_core_escape__0))
        (store $f %2)
        (let %3 (capture.env (move $f)))
        (let %4 (closure.make %3 anl_closure_smoke_2ebdn_core_escape__1))
        (store $g %4)
        (let %5 (move $g))
        (return %5))))
    (fn anl_closure_smoke_2ebdn_core_escape__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn anl_closure_smoke_2ebdn_core_escape__1
      (params (e (capture-env (move (closure (regions r) (params) (ret u32)
                                               (effects)
                                               (captures (borrow-mut r u32)))))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r", filename="main.anlir", core=True)

    expect_reject("core_nested_outer_double_drop", '''(anlir 1
  (module smoke.bdn_core_dd)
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
        (let %2 (closure.make %1 anl_closure_smoke_2ebdn_core_dd__0))
        (store $f %2)
        (let %3 (capture.env (move $f)))
        (let %4 (closure.make %3 anl_closure_smoke_2ebdn_core_dd__1))
        (store $g %4)
        (closure.drop $g)
        (closure.drop $g)
        (return %0))))
    (fn anl_closure_smoke_2ebdn_core_dd__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn anl_closure_smoke_2ebdn_core_dd__1
      (params (e (capture-env (move (closure (regions r) (params) (ret u32)
                                               (effects)
                                               (captures (borrow-mut r u32)))))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_INIT_READ", "V1", "use of moved local",
       filename="main.anlir", core=True)

    expect_reject("core_nested_outer_borrow_capture", '''(anlir 1
  (module smoke.bdn_core_borrowcap)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals
        (x u32)
        (f (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow-mut r u32)))))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (let %2 (closure.make %1 anl_closure_smoke_2ebdn_core_borrowcap__0))
        (store $f %2)
        (let %3 (capture.env (borrow r $f)))
        (return %0))))
    (fn anl_closure_smoke_2ebdn_core_borrowcap__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNSUPPORTED", "TYPE", nested_msg, filename="main.anlir",
       core=True)

    # Command matrix consistency for the nested inner capture rejection.
    p = write_case("neg_matrix", "main.anl", '''(anl 1
  (module smoke.bdn_neg_matrix)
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
''')
    expected_re = (r"^E_UNSUPPORTED \[TYPE\] at \d+:\d+: nested closure "
                   r"captures of borrow-mut closures are not supported in this "
                   r"version$")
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
    test_positive_nested()
    test_positive_core()
    test_negative_nested()
    test_no_closure_stability()
    print(f"closures borrow mut nested smoke ok ({POS} positives, {NEG} "
          f"negatives, {CORE_NEG} core negatives, {CMD_COUNT} command checks)")
    print("CLOSURES_BORROW_MUT_NESTED_OK")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
