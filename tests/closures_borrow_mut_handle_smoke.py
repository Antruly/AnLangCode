#!/usr/bin/env python3
"""S3b-h `(own T)`/`(shared T)` handle payload borrow-capture closure gate.

Covers:
- `(own T)` with `(borrow h)` -> `(ref r0 T)` and `(borrow-mut h)` ->
  `(ref-mut r0 T)` payload captures (reading/writing via `deref`/`get`/`write`),
  `(shared T)` with `(borrow h)` -> `(ref r0 T)`, mixed captures, repeated
  calls, local variable and function parameter handle sources, drop/consume
  then reuse of the handle, cross-function synchronous closure consumption,
  and import rewriting;
- stable rejections for `own.take`/`own.drop`/`shared.drop`/handle move while
  the closure is alive (`E_LOAN_CONFLICT`), shared borrow capture mutation and
  `(borrow-mut h)` on `shared` (`E_TYPE_INVALID`), second conflicting capture,
  return/escape (`E_REGION_ESCAPE`), double drop/use-after-move (`E_INIT_READ`),
  unconsumed closure (`E_UNCONSUMED_VALUE`), missing `alloc`
  (`E_EFFECT_MISMATCH`), and public `.anh`/C ABI/trait/coro/generic closures;
- Core `.anlir` positives and negatives, interpreter vs LLVM native line-by-
  line parity with ASan/LSan clean runs, deterministic emit-llvm SHA-256,
  no runtime region/loan instructions, no unjustified alias attributes,
  no-closure IR/`.anh` byte stability, and gate wiring checks.

Prints CLOSURES_BORROW_MUT_HANDLE_OK and `closures borrow mut handle smoke ok`
on success.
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

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-borrow-mut-handle-", dir="/tmp"))
POS = 0
NEG = 0
CORE_NEG = 0
CMD_COUNT = 0
WIRING = 0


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


def check_positive_anl_lowered(label, source, needles, forbidden=()):
    """Check `.anl` frontend lowering metadata and deterministic LLVM IR."""
    global POS
    p = write_case("pos_anl_" + label, "main.anl", source)
    r = run([ANLANG, "check", p])
    if r.returncode != 0 or b"check ok:" not in r.stdout or r.stderr:
        fail(f"{label}: check failed", r.stdout, r.stderr)
    low = run([ANLANG, "lower", p])
    if low.returncode != 0 or low.stderr:
        fail(f"{label}: lower failed", low.stderr)
    ltext = low.stdout.decode("utf-8", "replace")
    for needle in needles:
        if needle not in ltext:
            fail(f"{label}: lowered metadata missing", needle, ltext)
    for token in forbidden:
        if token in ltext:
            fail(f"{label}: lowered runtime region/loan op", token)
    ll1 = run([ANLANG, "emit-llvm", p])
    ll2 = run([ANLANG, "emit-llvm", p])
    if (ll1.returncode != 0 or ll2.returncode != 0 or ll1.stderr or ll2.stderr or
            not ll1.stdout or ll1.stdout != ll2.stdout):
        fail(f"{label}: emit-llvm determinism failed", ll1.stderr, ll2.stderr)
    POS += 1
    return p, ll1.stdout


def check_positive_anl_harness(label, source, main_core, expected_ret,
                               needles=()):
    """Lower `.anl`, replace `main` with a Core handle-constructing harness,
    and run dual-backend parity on the resulting `.anlir`."""
    p = write_case("pos_anl_harness_" + label, "main.anl", source)
    r = run([ANLANG, "check", p])
    if r.returncode != 0 or b"check ok:" not in r.stdout or r.stderr:
        fail(f"{label}: anl check failed", r.stdout, r.stderr)
    low = run([ANLANG, "lower", p])
    if low.returncode != 0 or low.stderr:
        fail(f"{label}: anl lower failed", low.stderr)
    ltext = low.stdout.decode("utf-8", "replace")
    for needle in needles:
        if needle not in ltext:
            fail(f"{label}: lowered metadata missing", needle, ltext)
    core, n = re.subn(r'    \(fn main\n.*?\n      \)\)', main_core.strip("\n"),
                      ltext, count=1, flags=re.S)
    if n != 1:
        fail(f"{label}: cannot replace lowered main", ltext)
    core_p = write_case("pos_anl_harness_" + label, "main.anlir", core)
    return check_positive_dual(label + "_harness", core,
                               expected_ret=expected_ret,
                               filename="main.anlir")


def test_positive_core():
    global POS
    p, ll = check_positive_dual("core_own_borrow_mut_local", '''(anlir 1
  (module smoke.bmhandle_core_own_bm)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (locals (h (own u32))
              (f (closure (regions r0) (params) (ret u32) (effects)
                          (captures (borrow-mut r0 u32))))
              (r u32))
      (blocks
        (block @entry
          (let %0 (const u32 2))
          (let %1 (own.new %0))
          (store $h %1)
          (let %2 (capture.env (borrow-mut r0 $h)))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmhandle_5fcore_5fown_5fbm__0))
          (store $f %3)
          (let %4 (call.closure $f))
          (let %5 (call.closure $f))
          (store $r %5)
          (closure.drop $f)
          (let %6 (move $h))
          (let %7 (own.take %6))
          (let %8 (copy $r))
          (let %9 (arith wrap add u32 %7 %8))
          (return %9)
        )
      ))
    (fn anl_closure_smoke_2ebmhandle_5fcore_5fown_5fbm__0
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
    for token in (b"region.open", b"region.close", b"borrow.shared",
                  b"borrow.mut", b"loan.end"):
        if token in ll:
            fail("core_own_borrow_mut_local: runtime region/loan op", token)
    for token in (b"noalias", b"dereferenceable", b"nonnull"):
        if token in ll:
            fail("core_own_borrow_mut_local: unjustified alias attribute",
                 token)

    check_positive_dual("core_own_borrow_local", '''(anlir 1
  (module smoke.bmhandle_core_own_b)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (locals (h (own u32))
              (f (closure (regions r0) (params) (ret u32) (effects)
                          (captures (borrow r0 u32))))
              (r u32))
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (own.new %0))
          (store $h %1)
          (let %2 (capture.env (borrow r0 $h)))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmhandle_5fcore_5fown_5fb__0))
          (store $f %3)
          (let %4 (call.closure $f))
          (let %5 (call.closure $f))
          (store $r %5)
          (closure.drop $f)
          (let %6 (move $h))
          (let %7 (own.take %6))
          (let %8 (copy $r))
          (let %9 (arith wrap add u32 %7 %8))
          (return %9)
        )
      ))
    (fn anl_closure_smoke_2ebmhandle_5fcore_5fown_5fb__0
      (regions r0)
      (params (closure_env (capture-env (borrow r0 u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (copy (deref %0)))
          (return %1)
        )
      ))
  ))
''', expected_ret=14, filename="main.anlir")

    check_positive_dual("core_shared_borrow_local", '''(anlir 1
  (module smoke.bmhandle_core_shared_b)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (locals (s (shared u32))
              (f (closure (regions r0) (params) (ret u32) (effects)
                          (captures (borrow r0 u32))))
              (r u32))
      (blocks
        (block @entry
          (let %0 (const u32 3))
          (let %1 (shared.new %0))
          (store $s %1)
          (let %2 (capture.env (borrow r0 $s)))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmhandle_5fcore_5fshared_5fb__0))
          (store $f %3)
          (let %4 (call.closure $f))
          (let %5 (call.closure $f))
          (store $r %5)
          (closure.drop $f)
          (let %6 (move $s))
          (let %7 (shared.borrow !a frame %6))
          (let %8 (copy (deref %7)))
          (loan.end !a)
          (shared.drop %6)
          (let %9 (copy $r))
          (let %10 (arith wrap add u32 %8 %9))
          (return %10)
        )
      ))
    (fn anl_closure_smoke_2ebmhandle_5fcore_5fshared_5fb__0
      (regions r0)
      (params (closure_env (capture-env (borrow r0 u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (copy (deref %0)))
          (return %1)
        )
      ))
  ))
''', expected_ret=6, filename="main.anlir")

    check_positive_dual("core_mixed_handle_captures", '''(anlir 1
  (module smoke.bmhandle_core_mixed)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (locals (h (own u32))
              (s (shared u32))
              (k u32)
              (f (closure (regions r0 r1) (params) (ret u32) (effects)
                          (captures (borrow-mut r0 u32) (borrow r1 u32) (copy u32))))
              (r u32))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (let %1 (own.new %0))
          (store $h %1)
          (let %2 (const u32 10))
          (let %3 (shared.new %2))
          (store $s %3)
          (let %4 (const u32 4))
          (store $k %4)
          (let %5 (capture.env (borrow-mut r0 $h) (borrow r1 $s) (copy $k)))
          (let %6 (closure.make %5 anl_closure_smoke_2ebmhandle_5fcore_5fmixed__0))
          (store $f %6)
          (let %7 (call.closure $f))
          (store $r %7)
          (closure.drop $f)
          (let %8 (move $h))
          (let %9 (own.take %8))
          (let %10 (move $s))
          (let %11 (shared.borrow !a frame %10))
          (let %12 (copy (deref %11)))
          (loan.end !a)
          (shared.drop %10)
          (let %13 (copy $r))
          (let %14 (arith wrap add u32 %9 %12))
          (let %15 (arith wrap add u32 %14 %13))
          (return %15)
        )
      ))
    (fn anl_closure_smoke_2ebmhandle_5fcore_5fmixed__0
      (regions r0 r1)
      (params (closure_env (capture-env (borrow-mut r0 u32) (borrow r1 u32) (copy u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (capture.get $closure_env 1))
          (let %2 (capture.get $closure_env 2))
          (let %3 (copy (deref %0)))
          (let %4 (const u32 10))
          (let %5 (arith wrap add u32 %3 %4))
          (store (deref %0) %5)
          (let %6 (copy (deref %0)))
          (let %7 (copy (deref %1)))
          (let %8 (arith wrap add u32 %6 %7))
          (let %9 (arith wrap add u32 %8 %2))
          (return %9)
        )
      ))
  ))
''', expected_ret=46, filename="main.anlir")

    check_positive_dual("core_cross_function_consume", '''(anlir 1
  (module smoke.bmhandle_core_cross)
  (functions
    (fn consume
      (params (f (closure (regions r0) (params) (ret u32) (effects)
                          (captures (borrow-mut r0 u32)))))
      (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (call.closure $f))
          (closure.drop $f)
          (return %0)
        )
      ))
    (fn main
      (params) (ret u32) (effects alloc)
      (locals (h (own u32)))
      (blocks
        (block @entry
          (let %0 (const u32 5))
          (let %1 (own.new %0))
          (store $h %1)
          (let %2 (capture.env (borrow-mut r0 $h)))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmhandle_5fcore_5fcross__0))
          (let %4 (call consume %3))
          (let %5 (move $h))
          (let %6 (own.take %5))
          (let %7 (arith wrap add u32 %4 %6))
          (return %7)
        )
      ))
    (fn anl_closure_smoke_2ebmhandle_5fcore_5fcross__0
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
''', expected_ret=20, filename="main.anlir")

    check_positive_dual("core_handle_temp_borrow_mut", '''(anlir 1
  (module smoke.bmhandle_core_temp)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 4))
          (let %1 (own.new %0))
          (let %2 (capture.env (borrow-mut r0 (deref %1))))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmhandle_5fcore_5ftemp__0))
          (let %4 (call.closure %3))
          (closure.drop %3)
          (let %5 (own.take %1))
          (let %6 (arith wrap add u32 %4 %5))
          (return %6)
        )
      ))
    (fn anl_closure_smoke_2ebmhandle_5fcore_5ftemp__0
      (regions r0)
      (params (closure_env (capture-env (borrow-mut r0 u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (copy (deref %0)))
          (let %2 (const u32 3))
          (let %3 (arith wrap add u32 %1 %2))
          (store (deref %0) %3)
          (let %4 (copy (deref %0)))
          (return %4)
        )
      ))
  ))
''', expected_ret=14, filename="main.anlir")


def test_positive_anl():
    forbidden = ("region.open", "region.close", "borrow.shared",
                 "borrow.mut", "loan.end")
    alias = (b"noalias", b"dereferenceable", b"nonnull")

    anl_own_struct = '''(anl 1
  (module smoke.bmhandle_anl_struct)
  (type struct S (field x u32) (field y u32))
  (fn bump (params (h (own S))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (write h (make S (field x (add (get h x) (const u32 1)))
                               (field y (get h y))))
              (return (add (get h x) (get h y)))))
    (let a (call.fn f))
    (let b (call.fn f))
    (drop f)
    (return (add a b)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
'''
    p, ll = check_positive_anl_lowered(
        "anl_own_struct", anl_own_struct,
        ("(capture.env (borrow-mut r0 $h))",
         "(captures (borrow-mut r0 S))",
         "(capture-env (borrow-mut r0 S))",
         "(store (deref %0) %1)"), forbidden)
    for token in alias:
        if token in ll:
            fail("anl_own_struct: unjustified alias attribute", token)
    check_positive_anl_harness(
        "anl_own_struct", anl_own_struct,
        '''    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (let %1 (const u32 2))
          (let %2 (make.struct S (field x %0) (field y %1)))
          (let %3 (own.new %2))
          (let %4 (call bump %3))
          (return %4)
        )
      ))''', expected_ret=9)

    anl_mixed = '''(anl 1
  (module smoke.bmhandle_anl_mixed)
  (fn read_both (params (h (own u32)) (s (shared u32)) (k u32))
    (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects)
              (captures (borrow h) (borrow s) k)
              (return (add (add (deref h) (deref s)) k))))
    (let a (call.fn f))
    (let b (call.fn f))
    (drop f)
    (return (add a b)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
'''
    check_positive_anl_lowered(
        "anl_mixed", anl_mixed,
        ("(capture.env (borrow r0 $h) (borrow r1 $s) (copy $k))",
         "(captures (borrow r0 u32) (borrow r1 u32) (copy u32))",
         "(h (ref r0 u32))", "(s (ref r1 u32))"), forbidden)
    check_positive_anl_harness(
        "anl_mixed", anl_mixed,
        '''    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (let %1 (own.new %0))
          (let %2 (const u32 3))
          (let %3 (shared.new %2))
          (let %4 (const u32 4))
          (let %5 (call read_both %1 %3 %4))
          (return %5)
        )
      ))''', expected_ret=16)

    anl_local_source = '''(anl 1
  (module smoke.bmhandle_anl_local)
  (fn use_local (params (h (own u32))) (ret u32) (effects alloc)
    (let loc h)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut loc))
              (write loc (add (deref loc) (const u32 2)))
              (return (deref loc))))
    (let a (call.fn f))
    (drop f)
    (let g (closure (params) (ret u32) (effects) (captures (borrow loc))
              (return (deref loc))))
    (let b (call.fn g))
    (drop g)
    (drop loc)
    (return (add a b)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
'''
    check_positive_anl_lowered(
        "anl_local_source", anl_local_source,
        ("(capture.env (borrow-mut r0 $loc))",
         "(capture.env (borrow r0 $loc))",
         "(captures (borrow-mut r0 u32))",
         "(captures (borrow r0 u32))"), forbidden)
    check_positive_anl_harness(
        "anl_local_source", anl_local_source,
        '''    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (let %1 (own.new %0))
          (let %2 (call use_local %1))
          (return %2)
        )
      ))''', expected_ret=6)

    anl_cross = '''(anl 1
  (module smoke.bmhandle_anl_cross)
  (fn consume (params (f (closure (regions r) (params) (ret u32) (effects)
                              (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let a (call.fn f))
    (drop f)
    (return a))
  (fn make (params (h (own u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (write h (add (deref h) (const u32 4)))
              (return (deref h))))
    (return (call consume f)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
'''
    check_positive_anl_lowered(
        "anl_cross", anl_cross,
        ("(capture.env (borrow-mut r0 $h))",
         "(captures (borrow-mut r0 u32))"), forbidden)
    check_positive_anl_harness(
        "anl_cross", anl_cross,
        '''    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (let %1 (own.new %0))
          (let %2 (call make %1))
          (return %2)
        )
      ))''', expected_ret=5)

    d = TMP / "pos_anl_import"
    d.mkdir(parents=True, exist_ok=True)
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.bmhandle_lib)
  (fn bump (params (h (own u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (write h (add (deref h) (const u32 3)))
              (return (deref h))))
    (let r (call.fn f))
    (drop f)
    (return r))
)
''', encoding="utf-8")
    main_p = d / "main.anl"
    main_p.write_text('''(anl 1
  (module smoke.bmhandle_main)
  (import "lib.anl" (only bump))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''', encoding="utf-8")
    rc = run([ANLANG, "check", main_p])
    if rc.returncode != 0 or b"check ok:" not in rc.stdout or rc.stderr:
        fail("import_handle: check failed", rc.stdout, rc.stderr)
    low = run([ANLANG, "lower", main_p])
    if low.returncode != 0 or low.stderr:
        fail("import_handle: lower failed", low.stderr)
    ltext = low.stdout.decode("utf-8", "replace")
    for needle in ("(fn smoke__bmhandle_lib__bump",
                   "(capture.env (borrow-mut r0 $h))",
                   "(captures (borrow-mut r0 u32))"):
        if needle not in ltext:
            fail("import_handle: rewriting/lift metadata missing", needle,
                 ltext)
    core, n = re.subn(
        r'    \(fn main\n.*?\n      \)\)',
        '''    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 2))
          (let %1 (own.new %0))
          (let %2 (call smoke__bmhandle_lib__bump %1))
          (return %2)
        )
      ))''', ltext, count=1, flags=re.S)
    if n != 1:
        fail("import_handle: cannot replace lowered main", ltext)
    check_positive_dual("import_handle_harness", core, expected_ret=5,
                        filename="main.anlir")


def test_negative():
    global NEG, CMD_COUNT
    handle_conflict = "handle cannot be consumed while its payload is borrowed"
    loan_conflict = "place conflicts with an active loan"

    # Consuming/borrowing the handle while a payload loan is live.
    expect_reject("own_take_conflict", '''(anlir 1
  (module smoke.bmhandle_neg_own_take)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (own.new %0))
          (let %2 (capture.env (borrow-mut r0 (deref %1))))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmhandle_5fneg_5ftake__0))
          (let %4 (own.take %1))
          (closure.drop %3)
          (return %4)
        )
      ))
    (fn anl_closure_smoke_2ebmhandle_5fneg_5ftake__0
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
''', "E_LOAN_CONFLICT", "V5", handle_conflict, filename="main.anlir",
                  core=True)

    expect_reject("own_drop_conflict", '''(anlir 1
  (module smoke.bmhandle_neg_own_drop)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (own.new %0))
          (let %2 (capture.env (borrow r0 (deref %1))))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmhandle_5fneg_5fdrop__0))
          (own.drop %1)
          (closure.drop %3)
          (return %0)
        )
      ))
    (fn anl_closure_smoke_2ebmhandle_5fneg_5fdrop__0
      (regions r0)
      (params (closure_env (capture-env (borrow r0 u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (copy (deref %0)))
          (return %1)
        )
      ))
  ))
''', "E_LOAN_CONFLICT", "V5", handle_conflict, filename="main.anlir",
                  core=True)

    expect_reject("shared_drop_conflict", '''(anlir 1
  (module smoke.bmhandle_neg_shared_drop)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (shared.new %0))
          (let %2 (capture.env (borrow r0 (deref %1))))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmhandle_5fneg_5fsdrop__0))
          (shared.drop %1)
          (closure.drop %3)
          (return %0)
        )
      ))
    (fn anl_closure_smoke_2ebmhandle_5fneg_5fsdrop__0
      (regions r0)
      (params (closure_env (capture-env (borrow r0 u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (copy (deref %0)))
          (return %1)
        )
      ))
  ))
''', "E_LOAN_CONFLICT", "V5", handle_conflict, filename="main.anlir",
                  core=True)

    expect_reject("anl_handle_move_conflict", '''(anl 1
  (module smoke.bmhandle_neg_move)
  (fn use (params (h (own u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (return (deref h))))
    (let h2 h)
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "ANL", loan_conflict)

    expect_reject("core_handle_move_conflict", '''(anlir 1
  (module smoke.bmhandle_neg_cmove)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (locals (h (own u32)))
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (own.new %0))
          (store $h %1)
          (let %2 (capture.env (borrow r0 $h)))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmhandle_5fneg_5fcmove__0))
          (let %4 (move $h))
          (closure.drop %3)
          (return %0)
        )
      ))
    (fn anl_closure_smoke_2ebmhandle_5fneg_5fcmove__0
      (regions r0)
      (params (closure_env (capture-env (borrow r0 u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (copy (deref %0)))
          (return %1)
        )
      ))
  ))
''', "E_LOAN_CONFLICT", "V5", loan_conflict, filename="main.anlir",
                  core=True)

    expect_reject("shared_borrow_capture_write", '''(anl 1
  (module smoke.bmhandle_neg_write)
  (fn use (params (h (own u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow h))
              (write h (const u32 2))
              (return (deref h))))
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "cannot mutate shared borrow capture h")

    expect_reject("shared_borrow_capture_set", '''(anl 1
  (module smoke.bmhandle_neg_set)
  (fn use (params (h (shared u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow h))
              (set h (const u32 2))
              (return (const u32 0))))
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "cannot mutate shared borrow capture h")

    expect_reject("borrow_mut_shared_handle_anl", '''(anl 1
  (module smoke.bmhandle_neg_shared_bm)
  (fn use (params (h (shared u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (return (const u32 0))))
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE", "cannot mutably borrow shared handle")

    expect_reject("borrow_mut_shared_handle_core", '''(anlir 1
  (module smoke.bmhandle_neg_shared_bm_core)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (shared.new %0))
          (let %2 (capture.env (borrow-mut r0 (deref %1))))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmhandle_5fneg_5fsbm__0))
          (closure.drop %3)
          (return %0)
        )
      ))
    (fn anl_closure_smoke_2ebmhandle_5fneg_5fsbm__0
      (regions r0)
      (params (closure_env (capture-env (borrow-mut r0 u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (const u32 9))
          (store (deref %0) %1)
          (return %1)
        )
      ))
  ))
''', "E_TYPE_INVALID", "TYPE", "cannot mutably borrow shared handle",
                  filename="main.anlir", core=True)

    expect_reject("second_conflicting_capture", '''(anlir 1
  (module smoke.bmhandle_neg_second)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (locals (h (own u32)))
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (own.new %0))
          (store $h %1)
          (let %2 (capture.env (borrow-mut r0 $h) (borrow r1 $h)))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmhandle_5fneg_5fsecond__0))
          (closure.drop %3)
          (return %0)
        )
      ))
    (fn anl_closure_smoke_2ebmhandle_5fneg_5fsecond__0
      (regions r0 r1)
      (params (closure_env (capture-env (borrow-mut r0 u32) (borrow r1 u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (const u32 9))
          (store (deref %0) %1)
          (return %1)
        )
      ))
  ))
''', "E_LOAN_CONFLICT", "V5", "new loan conflicts with an active loan",
                  filename="main.anlir", core=True)

    expect_reject("return_escape_anl", '''(anl 1
  (module smoke.bmhandle_neg_escape)
  (fn make (params (h (own u32)))
    (ret (closure (regions r) (params) (ret u32) (effects)
                  (captures (borrow-mut r u32))))
    (effects alloc)
    (return (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (return (deref h)))))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''', "E_REGION_ESCAPE", "REGION", "closure escapes captured region r0")

    expect_reject("double_drop", '''(anl 1
  (module smoke.bmhandle_neg_ddrop)
  (fn use (params (h (own u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (return (deref h))))
    (drop f)
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("core_use_after_move", '''(anlir 1
  (module smoke.bmhandle_neg_uam)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (locals (h (own u32)))
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (own.new %0))
          (store $h %1)
          (let %2 (capture.env (borrow r0 $h)))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmhandle_5fneg_5fuam__0))
          (closure.drop %3)
          (let %4 (move $h))
          (let %5 (move $h))
          (return %0)
        )
      ))
    (fn anl_closure_smoke_2ebmhandle_5fneg_5fuam__0
      (regions r0)
      (params (closure_env (capture-env (borrow r0 u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (copy (deref %0)))
          (return %1)
        )
      ))
  ))
''', "E_INIT_READ", "V1", "use of moved local", filename="main.anlir",
                  core=True)

    expect_reject("callee_unconsumed_closure", '''(anl 1
  (module smoke.bmhandle_neg_unconsumed)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                              (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (return (const u32 0)))
  (fn make (params (h (own u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (return (deref h))))
    (return (call apply f)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''', "E_UNCONSUMED_VALUE", "V4",
       "owned local is not consumed before return")

    expect_reject("missing_alloc", '''(anl 1
  (module smoke.bmhandle_neg_alloc)
  (fn use (params (h (own u32))) (ret u32) (effects)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (return (deref h))))
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''', "E_EFFECT_MISMATCH", "V11", "closure construction requires alloc")

    expect_reject("public_anh_closure", '''(anl 1
  (module smoke.bmhandle_neg_anh)
  (fn cb (params (f (closure (regions r) (params u32) (ret u32) (effects)
                              (captures (borrow-mut r u32)))))
    (ret u32) (effects) (export c)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
       "closure type is not allowed in C ABI signatures")

    # Command-matrix consistency for the core handle-consumption rejection.
    p = write_case("neg_matrix", "main.anlir", '''(anlir 1
  (module smoke.bmhandle_neg_matrix)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (own.new %0))
          (let %2 (capture.env (borrow-mut r0 (deref %1))))
          (let %3 (closure.make %2 anl_closure_smoke_2ebmhandle_5fneg_5fmatrix__0))
          (let %4 (own.take %1))
          (closure.drop %3)
          (return %0)
        )
      ))
    (fn anl_closure_smoke_2ebmhandle_5fneg_5fmatrix__0
      (regions r0)
      (params (closure_env (capture-env (borrow-mut r0 u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (const u32 9))
          (store (deref %0) %1)
          (return %1)
        )
      ))
  ))
''')
    expected_re = (r"^E_LOAN_CONFLICT \[V5\] at \d+:\d+: " +
                   re.escape(handle_conflict) + r"$")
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


def test_wiring():
    global WIRING
    checks = [
        ("Makefile target", ROOT / "Makefile",
         ("closures-borrow-mut-handle-test:",
          "tests/closures_borrow_mut_handle_smoke.py")),
        ("CI workflow", ROOT / ".github" / "workflows" / "ci.yml",
         ("make closures-borrow-mut-handle-test",)),
        ("check_sync", ROOT / "scripts" / "check_sync.py",
         ("closures-borrow-mut-handle-test",
          "tests/closures_borrow_mut_handle_smoke.py",
          "CLOSURES_BORROW_MUT_HANDLE_OK")),
        ("docs_drift", ROOT / "tests" / "docs_drift_smoke.py",
         ("closures-borrow-mut-handle-test",
          "tests/closures_borrow_mut_handle_smoke.py",
          "CLOSURES_BORROW_MUT_HANDLE_OK")),
        ("AI_TOOLING", ROOT / "docs" / "AI_TOOLING.md",
         ("make closures-borrow-mut-handle-test",
          "tests/closures_borrow_mut_handle_smoke.py",
          "CLOSURES_BORROW_MUT_HANDLE_OK")),
        ("CLOSURES", ROOT / "docs" / "CLOSURES.md",
         ("make closures-borrow-mut-handle-test",
          "tests/closures_borrow_mut_handle_smoke.py",
          "CLOSURES_BORROW_MUT_HANDLE_OK", "S3b-h")),
        ("LANGUAGE_COMPLETION", ROOT / "docs" / "LANGUAGE_COMPLETION.md",
         ("make closures-borrow-mut-handle-test",
          "tests/closures_borrow_mut_handle_smoke.py",
          "CLOSURES_BORROW_MUT_HANDLE_OK", "S3b-h")),
        ("CHANGELOG", ROOT / "CHANGELOG.md",
         ("closures-borrow-mut-handle-test",)),
        ("anlang-dev skill", ROOT / ".claude" / "skills" / "anlang-dev" /
         "SKILL.md", ("closures-borrow-mut-handle-test",)),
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
    test_positive_core()
    test_positive_anl()
    test_negative()
    test_no_closure_stability()
    test_wiring()
    print(f"closures borrow mut handle smoke ok ({POS} positives, {NEG} "
          f"negatives, {CORE_NEG} core negatives, {CMD_COUNT} command checks, "
          f"{WIRING} wiring checks)")
    print("CLOSURES_BORROW_MUT_HANDLE_OK")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
