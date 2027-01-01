#!/usr/bin/env python3
"""S3b-b borrow-mut closure cross-function passing gate.

Covers:
- passing and consuming `(borrow-mut NAME)` closures across synchronous
  function boundaries: top-level function calls, `call.fn`/`call.closure`
  targets (including closure parameters), `fnref`/`call.indirect` static
  function values, parameter sources, move bindings in callees, mixed
  copy/borrow-mut captures with struct field projection writes, chains through
  top-level functions and closures, loop-local construction/passing, and
  import rewriting;
- safety invariants: the source exclusive loan stays enforced in the caller
  while the closure is alive (read/write/move/drop/shared-borrow conflicts
  remain `E_LOAN_CONFLICT`), the closure argument is consumed exactly once
  (caller use-after-pass/double drop and callee use-after-drop are
  `E_INIT_READ`, callee non-consumption is `E_UNCONSUMED_VALUE`), and
  callee/caller aggregate storage of the passed closure (S3b-e) works and
  transfers/ends the source loan; remaining S3b gaps stay rejected with stable
  diagnostics (return escape including aggregate returns, nested closure
  captures, lift-body non-Copy move-out/drop and reborrow loan/access
  conflicts, passed-aggregate use-after-move/return escape (S3b-i opens
  aggregate call arguments), own/shared handles, public interfaces);
- direct `.anlir` positives and Core negatives (cross-function pass,
  `call.closure` closure argument, callee return escape, callee unconsumed
  parameter, caller use-after-pass), interpreter vs LLVM native line-by-line
  parity with ASan/LSan clean runs, deterministic emit-llvm SHA-256, lower
  metadata checks without runtime region/loan ops, no unsupported alias
  attributes on closure environments, and no-closure IR/`.anh` byte stability.
Prints CLOSURES_BORROW_MUT_CALL_OK and `closures borrow mut call smoke ok` on
success.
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

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-borrow-mut-call-", dir="/tmp"))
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


def check_positive_core(label, source, expected_stdout=b"", expected_ret=0):
    global POS
    p = write_case("pos_" + label, "main.anlir", source)
    r = run([ANLANG, "check", p])
    if r.returncode != 0 or b"check ok" not in r.stdout or r.stderr:
        fail(f"{label}: core check failed", r.stdout, r.stderr)
    ri = run([ANLANG, "run", p])
    interp_expected = expected_stdout + f"{expected_ret}\n".encode()
    if ri.returncode != 0 or ri.stdout != interp_expected or ri.stderr:
        fail(f"{label}: core interpreter mismatch", f"rc={ri.returncode}",
             "stdout=" + repr(ri.stdout), "expected=" + repr(interp_expected),
             ri.stderr)
    exe = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".bin")
    rb = run([ANLANG, "build", p, "-o", exe])
    if rb.returncode != 0 or not exe.exists():
        fail(f"{label}: core build failed", rb.stdout, rb.stderr)
    native_run(label, exe, expected_stdout, expected_ret)
    ll1 = run([ANLANG, "emit-llvm", p])
    ll2 = run([ANLANG, "emit-llvm", p])
    if (ll1.returncode != 0 or ll2.returncode != 0 or ll1.stderr or ll2.stderr or
            not ll1.stdout or ll1.stdout != ll2.stdout):
        fail(f"{label}: core emit-llvm determinism failed",
             ll1.stderr, ll2.stderr)
    h1 = hashlib.sha256(ll1.stdout).hexdigest()
    h2 = hashlib.sha256(ll2.stdout).hexdigest()
    if len(h1) != 64 or h1 != h2:
        fail(f"{label}: core emit-llvm SHA-256 mismatch", h1, h2)
    POS += 1
    return p


def test_positive_calls():
    global POS
    p, ll = check_positive_dual("top_level_pass", '''(anl 1
  (module smoke.bmc_top)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let a (call.fn f))
    (let b (call.fn f))
    (drop f)
    (return (add a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 3))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 2)))
              (return (deref x))))
    (let r (call apply f))
    (set x (const u32 1))
    (return (add r x))))
''', expected_ret=13)
    for token in (b"region.open", b"region.close", b"borrow.shared",
                  b"borrow.mut", b"loan.end"):
        if token in ll:
            fail("top_level_pass: lowered runtime region/loan op", token)
    for token in (b"noalias", b"dereferenceable", b"nonnull"):
        if token in ll:
            fail("top_level_pass: unsupported alias attribute emitted", token)
    low = run([ANLANG, "lower", p])
    ltext = low.stdout.decode("utf-8", "replace")
    if low.returncode != 0 or low.stderr:
        fail("top_level_pass: lower failed", low.stderr)
    for needle in ("(regions r0)", "(capture.env (borrow-mut r0 $x))",
                   "(capture.get $closure_env 0)",
                   "(capture-env (borrow-mut r0 u32))",
                   "(closure.drop $f)"):
        if needle not in ltext:
            fail("top_level_pass: lowered Core missing metadata", needle, ltext)
    for needle in ("region.open", "region.close", "borrow.shared",
                   "borrow.mut", "loan.end"):
        if needle in ltext:
            fail("top_level_pass: lowered Core used runtime region/loan op",
                 needle)

    check_positive_dual("callee_nested_outer_capture", '''(anl 1
  (module smoke.bmc_nested_outer)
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
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let r (call apply f))
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=15)

    check_positive_dual("callfn_closure_pass", '''(anl 1
  (module smoke.bmc_callfn)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 2))
    (let g (closure (params (h (closure (regions r) (params) (ret u32) (effects)
                                          (captures (borrow-mut r u32)))))
              (ret u32) (effects alloc) (captures)
              (let a (call.fn h))
              (let b (call.fn h))
              (drop h)
              (return (add a b))))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 5)))
              (return (deref x))))
    (let r (call.fn g f))
    (set x (const u32 1))
    (return (add r x))))
''', expected_ret=20)

    check_positive_dual("callfn_fnref_pass", '''(anl 1
  (module smoke.bmc_fnref)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let a (call.fn f))
    (drop f)
    (return a))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 2)))
              (return (deref x))))
    (let h (fnref apply))
    (let r (call.fn h f))
    (set x (const u32 5))
    (return (add r x))))
''', expected_ret=8)

    check_positive_dual("param_source_pass", '''(anl 1
  (module smoke.bmc_param)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
  (fn run (params (x u32)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 6)))
              (return (deref x))))
    (let a (call apply f))
    (return (add a x)))
  (fn main (params) (ret u32) (effects alloc)
    (return (call run (const u32 4)))))
''', expected_ret=20)

    check_positive_dual("move_binding_callee", '''(anl 1
  (module smoke.bmc_movebind)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let g f)
    (let v (call.fn g))
    (drop g)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 7))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 8)))
              (return (deref x))))
    (let r (call apply f))
    (set x (const u32 1))
    (return (add r x))))
''', expected_ret=16)

    check_positive_dual("mixed_capture_struct_pass", '''(anl 1
  (module smoke.bmc_mixed)
  (type struct S (field x u32) (field y u32))
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (copy u32) (borrow-mut r S)))))
    (ret u32) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let k (const u32 4))
    (let s (make S (field x (const u32 1)) (field y (const u32 2))))
    (let f (closure (params) (ret u32) (effects) (captures k (borrow-mut s))
              (write s (make S (field x (add (get s x) k)) (field y (get s y))))
              (return (add (get s x) (get s y)))))
    (let r (call apply f))
    (set s (make S (field x r) (field y (const u32 3))))
    (return (add r (get s x)))))
''', expected_ret=14)

    check_positive_dual("chain_through_closure", '''(anl 1
  (module smoke.bmc_chain)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
  (fn run (params (x u32)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 6)))
              (return (deref x))))
    (let g (closure (params (h (closure (regions r) (params) (ret u32) (effects)
                                             (captures (borrow-mut r u32)))))
              (ret u32) (effects alloc) (captures)
              (let v (call apply h))
              (return v)))
    (let a (call.fn g f))
    (return (add a x)))
  (fn main (params) (ret u32) (effects alloc)
    (return (call run (const u32 4)))))
''', expected_ret=20)

    check_positive_dual("loop_pass_and_release", '''(anl 1
  (module smoke.bmc_loop)
  (fn bump (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let acc (const u32 0))
    (let i (const u32 0))
    (while (lt i (const u32 3))
      (do
        (let x i)
        (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
                  (write x (add (deref x) (const u32 10)))
                  (return (deref x))))
        (set acc (add acc (call bump f)))
        (set i (add i (const u32 1)))))
    (return acc)))
''', expected_ret=33)

    # Import rewrite: imported module defines the callee and also passes a
    # borrow-mut closure locally; the caller passes a borrow-mut closure to the
    # imported function.
    d = TMP / "import_case"
    d.mkdir(parents=True, exist_ok=True)
    lib_src = '''(anl 1
  (module smoke.bmc_lib)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
  (fn local (params (a u32)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut a))
              (write a (add (deref a) (const u32 2)))
              (return (deref a))))
    (let r (call apply f))
    (return (add r a))))
'''
    (d / "lib.anl").write_text(lib_src, encoding="utf-8")
    main_dir = TMP / "import_main"
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "lib.anl").write_text(lib_src, encoding="utf-8")
    main = main_dir / "main.anl"
    main.write_text('''(anl 1
  (module smoke.bmc_main)
  (import "lib.anl" (only apply local))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 3)))
              (return (deref x))))
    (let a (call apply f))
    (let b (call local (const u32 4)))
    (set x (const u32 1))
    (return (add a (add b x)))))
''', encoding="utf-8")
    ri = run([ANLANG, "run", main])
    if ri.returncode != 0 or ri.stdout != b"21\n" or ri.stderr:
        fail("import borrow-mut closure call interpreter mismatch", ri.stdout,
             ri.stderr)
    exe = TMP / "import_main.bin"
    rb = run([ANLANG, "build", main, "-o", exe])
    if rb.returncode != 0 or not exe.exists():
        fail("import borrow-mut closure call build failed", rb.stderr)
    native_run("import borrow-mut closure call", exe, b"", 21)
    POS += 1


    # S3b-e: callee stores its direct closure parameter in a local aggregate,
    # calls it through the field, drops the aggregate (ending the source loan)
    # and the caller can reuse the source after the consuming call.
    check_positive_dual("callee_aggregate_storage", '''(anl 1
  (module smoke.bmc_pos_callee_agg)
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
              (write x (add (deref x) (const u32 5)))
              (return (deref x))))
    (let r (call apply f))
    (set x (const u32 2))
    (return (add r x))))
''', expected_ret=8)

    check_positive_dual("caller_aggregate_storage", '''(anl 1
  (module smoke.bmc_pos_caller_agg)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 5)))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let r (call.fn (get h f)))
    (drop h)
    (set x (const u32 2))
    (return (add r x))))
''', expected_ret=8)

    check_positive_dual("aggregate_argument", r'''(anl 1
  (module smoke.bmc_pos_agg_arg)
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
    # Cross-function pass of a borrow-mut closure to a top-level Core function.
    check_positive_core("core_cross_function_pass", '''(anlir 1
  (module smoke.bmc_core_pass)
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
          (let %2 (closure.make %1 anl_closure_smoke_2ebmc_core_pass__0))
          (store $f %2)
          (let %3 (move $f))
          (let %4 (call use %3))
          (store $res %4)
          (drop $res)
          (let %5 (copy $x))
          (return %5))))
    (fn anl_closure_smoke_2ebmc_core_pass__0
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
''', expected_ret=9)

    # call.closure passing a borrow-mut closure argument to another closure.
    check_positive_core("core_call_closure_arg_pass", '''(anlir 1
  (module smoke.bmc_core_cc)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals
        (x u32)
        (k u32)
        (h (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow-mut r u32))))
        (g (closure (params (closure (regions r) (params) (ret u32) (effects)
                                     (captures (borrow-mut r u32))))
                    (ret u32) (effects) (captures (copy u32)))))
      (blocks
        (block @entry
          (let %0 (const u32 3))
          (store $x %0)
          (let %1 (const u32 100))
          (store $k %1)
          (let %2 (capture.env (borrow-mut r $x)))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmc_core_cc__0))
          (store $h %3)
          (let %4 (capture.env (copy $k)))
          (let %5 (closure.make %4 anl_closure_smoke_2ebmc_core_cc__1))
          (store $g %5)
          (let %6 (move $h))
          (let %7 (call.closure $g %6))
          (closure.drop $g)
          (let %8 (copy $x))
          (drop $x)
          (drop $k)
          (let %9 (arith wrap add u32 %7 %8))
          (return %9))))
    (fn anl_closure_smoke_2ebmc_core_cc__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $e 0))
          (let %1 (const u32 5))
          (store (deref %0) %1)
          (let %2 (copy (deref %0)))
          (return %2))))
    (fn anl_closure_smoke_2ebmc_core_cc__1
      (params (g (capture-env (copy u32)))
              (h (closure (regions r) (params) (ret u32) (effects)
                          (captures (borrow-mut r u32)))))
      (ret u32) (effects)
      (locals (v u32) (c u32))
      (blocks
        (block @entry
          (let %0 (call.closure $h))
          (store $v %0)
          (closure.drop $h)
          (let %1 (capture.get $g 0))
          (store $c %1)
          (let %2 (copy $c))
          (let %3 (copy $v))
          (drop $v)
          (drop $c)
          (let %4 (arith wrap add u32 %3 %2))
          (return %4))))))
''', expected_ret=110)


def test_negative_calls():
    global NEG, CMD_COUNT
    # Caller misuse: consumed closure cannot be used or dropped again.
    expect_reject("caller_use_after_pass", '''(anl 1
  (module smoke.bmc_neg_use)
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

    expect_reject("caller_double_drop_after_pass", '''(anl 1
  (module smoke.bmc_neg_drop)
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
    (drop f)
    (return r)))
''', "E_INIT_READ", "V1", "use of moved local")

    # Callee contract: exactly one consumption; return escape/aggregates/nested
    # captures remain rejected with the existing stable diagnostics.
    expect_reject("callee_unconsumed_param", '''(anl 1
  (module smoke.bmc_neg_unconsumed)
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

    expect_reject("callee_use_after_drop", '''(anl 1
  (module smoke.bmc_neg_cdrop)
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

    expect_reject("callee_return_escape", '''(anl 1
  (module smoke.bmc_neg_escape)
  (fn idf (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret (closure (regions q) (params) (ret u32) (effects)
                  (captures (borrow-mut q u32))))
    (effects alloc)
    (return f))
  (fn main (params) (ret u32) (effects alloc abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    expect_reject("callee_aggregate_return_escape", '''(anl 1
  (module smoke.bmc_neg_agg_escape)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn wrap (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret Holder) (effects alloc)
    (let h (make Holder (field f f)))
    (return h))
  (fn main (params) (ret u32) (effects abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    expect_reject("callee_nested_outer_unconsumed", '''(anl 1
  (module smoke.bmc_neg_nested_unconsumed)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let g (closure (params) (ret u32) (effects) (captures (move f))
              (let r (call.fn f))
              (return r)))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (return (call apply f))))
''', "E_UNCONSUMED_VALUE", "V4",
       "owned local is not consumed before return")

    expect_reject("callee_nested_outer_source_live", '''(anl 1
  (module smoke.bmc_neg_nested_src)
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
              (return (deref x))))
    (let y x)
    (let r (call apply f))
    (return (add r y))))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    # Aggregate source/survival and container-argument rules stay rejected.
    expect_reject("caller_aggregate_source_conflict", '''(anl 1
  (module smoke.bmc_neg_cagg_src)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let y x)
    (drop h)
    (return y)))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    expect_reject("aggregate_argument_use_after_move", r'''(anl 1
  (module smoke.bmc_neg_agg_arg_uam)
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

    expect_reject("aggregate_argument_callee_return_escape", r'''(anl 1
  (module smoke.bmc_neg_agg_arg_esc)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn take (params (h Holder)) (ret Holder) (effects alloc)
    (return h))
  (fn main (params) (ret u32) (effects abort) (abort)))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r")

    expect_reject("noncopy_deref_moveout", '''(anl 1
  (module smoke.bmc_neg_moveout)
  (type struct S (field x u32))
  (fn apply (params (f (closure (regions r) (params) (ret S) (effects)
                               (captures (borrow-mut r S)))))
    (ret S) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
  (fn main (params) (ret S) (effects alloc)
    (let s (make S (field x (const u32 1))))
    (let f (closure (params) (ret S) (effects) (captures (borrow-mut s))
              (return (deref s))))
    (let r (call apply f))
    (return r)))
''', "E_UNSUPPORTED", "TYPE",
       "moving out of borrow-mut closure capture s is not supported in this "
       "version")

    expect_reject("drop_capture", '''(anl 1
  (module smoke.bmc_neg_dropcap)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (drop x)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "dropping borrow-mut closure capture x is not supported in this "
       "version")

    expect_reject("reborrow_shared_capture_write_conflict", '''(anl 1
  (module smoke.bmc_neg_reborrow)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let r (with-borrow x b
                        (do (write x (const u32 2)) (deref b))))
              (return r)))
    (drop f)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "V5", "place conflicts with an active loan")

    # Exclusive source loan invariants stay enforced in the caller while the
    # closure is alive (before it is passed).
    common_apply = '''  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
'''
    for label, body, code, rule, msg in (
            ("caller_source_read_while_live",
             "(let y x)\n    (let r (call apply f))\n    (return (add r y))",
             "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan"),
            ("caller_source_set_while_live",
             "(set x (const u32 2))\n    (let r (call apply f))\n    (return r)",
             "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan"),
            ("caller_source_drop_while_live",
             "(drop x)\n    (let r (call apply f))\n    (return r)",
             "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan"),
            ("caller_source_shared_borrow_while_live",
             "(let y (with-borrow x b (deref b)))\n    (let r (call apply f))\n    (return (add r y))",
             "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")):
        expect_reject(label, f'''(anl 1
  (module smoke.bmc_neg_{label})
{common_apply}  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    {body}))
''', code, rule, msg)

    expect_reject("caller_source_move_while_live", '''(anl 1
  (module smoke.bmc_neg_srcmove)
  (type struct S (field x u32))
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r S)))))
    (ret u32) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1))))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut s))
              (return (get s x))))
    (let t s)
    (let r (call apply f))
    (drop t)
    (return r)))
''', "E_LOAN_CONFLICT", "ANL",
       "place conflicts with an active loan")

    # Core negatives for the newly accepted cross-function forms and the
    # remaining escape/consumption rules.
    expect_reject("core_callee_return_escape", '''(anlir 1
  (module smoke.bmc_neg_core_escape)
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
        (let %2 (closure.make %1 anl_closure_smoke_2ebmc_neg_core_escape__0))
        (store $f %2)
        (closure.drop $f)
        (let %3 (copy $x))
        (drop $x)
        (return %3))))
    (fn anl_closure_smoke_2ebmc_neg_core_escape__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_REGION_ESCAPE", "REGION",
       "closure escapes captured region r", filename="main.anlir", core=True)

    expect_reject("core_callee_unconsumed_param", '''(anlir 1
  (module smoke.bmc_neg_core_unconsumed)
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
        (let %2 (closure.make %1 anl_closure_smoke_2ebmc_neg_core_unconsumed__0))
        (store $f %2)
        (let %3 (move $f))
        (let %4 (call use %3))
        (drop %4)
        (drop $x)
        (return %0))))
    (fn anl_closure_smoke_2ebmc_neg_core_unconsumed__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNCONSUMED_VALUE", "V4",
       "owned local is not consumed before return",
       filename="main.anlir", core=True)

    expect_reject("core_caller_use_after_pass", '''(anlir 1
  (module smoke.bmc_neg_core_use)
  (functions
    (fn use (params (f (closure (regions r) (params) (ret u32) (effects)
                                (captures (borrow-mut r u32)))))
      (ret u32) (effects)
      (locals (v u32))
      (blocks (block @entry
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
                    (captures (borrow-mut r u32)))))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (let %2 (closure.make %1 anl_closure_smoke_2ebmc_neg_core_use__0))
        (store $f %2)
        (let %3 (move $f))
        (let %4 (call use %3))
        (let %5 (call.closure $f))
        (let %6 (arith wrap add u32 %4 %5))
        (drop $x)
        (return %6))))
    (fn anl_closure_smoke_2ebmc_neg_core_use__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_INIT_READ", "V1", "use of moved local",
       filename="main.anlir", core=True)

    # Command matrix consistency for one cross-function rejection.
    p = write_case("neg_matrix", "main.anl", '''(anl 1
  (module smoke.bmc_neg_matrix)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (return (call apply f))))
''')
    expected_re = (r"^E_UNCONSUMED_VALUE \[V4\] at \d+:\d+: owned local is not "
                   r"consumed before return$")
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
    test_positive_calls()
    test_positive_core()
    test_negative_calls()
    test_no_closure_stability()
    print(f"closures borrow mut call smoke ok ({POS} positives, {NEG} "
          f"negatives, {CORE_NEG} core negatives, {CMD_COUNT} command checks)")
    print("CLOSURES_BORROW_MUT_CALL_OK")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
