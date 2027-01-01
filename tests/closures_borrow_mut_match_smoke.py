#!/usr/bin/env python3
"""S3b-j borrow-mut closure match-result gate.

Covers returning a `(borrow-mut NAME)` closure value from `.anl` `match`
expressions (enum/struct/result payload bindings, arm field/projection
extraction, temporary closure expressions and branch/loop construction),
merging the closure's exclusive loans through the match branch result into
the hidden result slot and joined result temporary/local:

- positives: two-variant enum payload closure result, struct and result match
  arms, projection extraction inside an arm, temporary closure expressions,
  repeated construction/drop in loops, if-branch match results, mixed Copy
  captures, direct temporary-closure invocation, match result passed as a
  cross-function argument, enum parameters matched inside a callee, storing
  match results in local structs/arrays and cross-module import rewriting;
- negatives: returning match-result closures from functions
  (`E_REGION_ESCAPE`), source read/write/move/drop/shared-borrow conflicts
  while the result is alive (`E_LOAN_CONFLICT`), second exclusive capture,
  use-after-move/double-drop of the result (`E_INIT_READ`), unconsumed result
  (`E_UNCONSUMED_VALUE`), missing `alloc`, match branch type mismatch,
  multi-closure single extraction (`E_UNSUPPORTED`), by-value/shared-borrow
  capture rejections, lift-body inner capture restrictions, public
  `.anh`/C ABI/trait/coro/generic closure rejections;
- Core `.anlir` positives and negatives (source conflict, double drop,
  use after move, unconsumed result, return escape);
- interpreter vs LLVM native line-by-line parity with ASan/LSan clean runs,
  deterministic emit-llvm SHA-256, no runtime region/loan instructions, no
  unsupported alias attributes, no-closure IR/`.anh` byte stability and gate
  wiring checks.

Prints CLOSURES_BORROW_MUT_MATCH_OK and
`closures borrow mut match smoke ok` on success.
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

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-borrow-mut-match-", dir="/tmp"))
POS = 0
NEG = 0
CORE_NEG = 0
CMD_COUNT = 0
WIRING = 0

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
    # Line-by-line parity: interpreter's emitted output lines (stdout plus
    # returned code line) match native stdout plus process exit status.
    interp_lines = ri.stdout.decode("utf-8", "replace").splitlines()
    native_lines = rn.stdout.decode("utf-8", "replace").splitlines()
    if interp_lines[:-1] != native_lines or interp_lines[-1:] != [str(rn.returncode)]:
        fail(f"{label}: interpreter/native line-by-line parity mismatch",
             interp_lines, native_lines, rn.returncode)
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


ENUM_E = r'''(type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32))))))'''


def test_positive_anl():
    check_positive_dual("enum_match_result_closure", f'''(anl 1
  (module smoke.s3bjm_pos_enum)
  {ENUM_E}
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let h (match e
             (a f2) f2
             (b f3) f3))
    (let r (call.fn h))
    (drop h)
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=15)

    check_positive_dual("struct_match_result_closure", r'''(anl 1
  (module smoke.s3bjm_pos_struct)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let e (make Holder (field f f)))
    (let h (match e
             (Holder (field f f2)) f2))
    (let r (call.fn h))
    (drop h)
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=15)

    check_positive_dual("result_match_result_closure", r'''(anl 1
  (module smoke.s3bjm_pos_result)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let z (const u32 3))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let r (result.ok f))
    (let h (match r
             (ok f2) f2
             (err _) (closure (params) (ret u32) (effects)
                       (captures (borrow-mut z))
                       (return (deref z)))))
    (let v (call.fn h))
    (drop h)
    (set x (const u32 10))
    (set z (const u32 5))
    (return (add v (add x z)))))
''', expected_ret=20)

    check_positive_dual("arm_projection_extract", r'''(anl 1
  (module smoke.s3bjm_pos_proj)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (type enum E
    (variant a (field h Holder))
    (variant b (field h Holder)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let holder (make Holder (field f f)))
    (let e (make E a (field h holder)))
    (let h (match e
             (a h2) (do (let r1 (get h2 f)) (drop h2) r1)
             (b h3) (do (let r2 (get h3 f)) (drop h3) r2)))
    (let v (call.fn h))
    (drop h)
    (set x (const u32 10))
    (return (add v x))))
''', expected_ret=15)

    check_positive_dual("arm_temp_closure_expr", r'''(anl 1
  (module smoke.s3bjm_pos_temp)
  (type enum E (variant a) (variant b))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 2))
    (let e (make E a))
    (let h (match e
             (a) (closure (params) (ret u32) (effects)
                   (captures (borrow-mut x))
                   (write x (add (deref x) (const u32 4)))
                   (return (deref x)))
             (b) (closure (params) (ret u32) (effects)
                   (captures (borrow-mut y))
                   (return (deref y)))))
    (let v (call.fn h))
    (drop h)
    (set x (const u32 10))
    (set y (const u32 20))
    (return (add v (add x y)))))
''', expected_ret=35)

    check_positive_dual("repeated_construct_drop_loop", r'''(anl 1
  (module smoke.s3bjm_pos_loop)
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32))))))
  (fn main (params) (ret u32) (effects alloc)
    (let acc (const u32 0))
    (let i (const u32 0))
    (while (lt i (const u32 3))
      (do
        (let x i)
        (let f (closure (params) (ret u32) (effects)
                  (captures (borrow-mut x))
                  (write x (add (deref x) (const u32 1)))
                  (return (deref x))))
        (let e (make E a (field f f)))
        (let h (match e (a f2) f2 (b f3) f3))
        (set acc (add acc (call.fn h)))
        (drop h)
        (set i (add i (const u32 1)))))
    (return acc)))
''', expected_ret=6)

    check_positive_dual("branch_if_match_and_mixed_copy", r'''(anl 1
  (module smoke.s3bjm_pos_branch)
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (copy u32) (borrow-mut r u32)))))
    (variant b (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (copy u32) (borrow-mut r u32))))))
  (fn main (params) (ret u32) (effects alloc)
    (let b (const bool true))
    (let k (const u32 2))
    (let x (const u32 1))
    (let y (const u32 5))
    (let f (closure (params) (ret u32) (effects) (captures k (borrow-mut x))
              (write x (add (deref x) k))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures k (borrow-mut y))
              (write y (add (deref y) k))
              (return (deref y))))
    (let e1 (make E a (field f f)))
    (let h1 (match e1 (a f2) f2 (b f3) f3))
    (let r1 (call.fn h1))
    (drop h1)
    (set x (const u32 10))
    (let e2 (make E b (field f g)))
    (let h2 (if b
              (match e2 (a f2) f2 (b f3) f3)
              (match e2 (a f2) f2 (b f3) f3)))
    (let r2 (call.fn h2))
    (drop h2)
    (set y (const u32 20))
    (return (add r1 (add r2 (add x y))))))
''', expected_ret=40)

    check_positive_dual("consume_via_direct_call", f'''(anl 1
  (module smoke.s3bjm_pos_direct)
  {ENUM_E}
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let r (call.fn (match e
                      (a f2) f2
                      (b f3) f3)))
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=15)

    check_positive_dual("consume_via_cross_function_arg", f'''(anl 1
  (module smoke.s3bjm_pos_cross)
  {ENUM_E}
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
    (let e (make E a (field f f)))
    (let r (call apply (match e
                         (a f2) f2
                         (b f3) f3)))
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=15)

    check_positive_dual("cross_function_enum_param_match", f'''(anl 1
  (module smoke.s3bjm_pos_eparam)
  {ENUM_E}
  (fn take (params (e E)) (ret u32) (effects alloc)
    (let h (match e (a f2) f2 (b f3) f3))
    (let v (call.fn h))
    (drop h)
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

    check_positive_dual("local_struct_store", f'''(anl 1
  (module smoke.s3bjm_pos_lstruct)
  {ENUM_E}
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let h (make Holder (field f
             (match e
               (a f2) f2
               (b f3) f3))))
    (let r (call.fn (get h f)))
    (drop h)
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=15)

    check_positive_dual("local_array_store", f'''(anl 1
  (module smoke.s3bjm_pos_larray)
  {ENUM_E}
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 4)))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let h (match e (a f2) f2 (b f3) f3))
    (let arr (array (closure (regions r) (params) (ret u32) (effects)
                            (captures (borrow-mut r u32))) h))
    (drop arr)
    (set x (const u32 10))
    (return x)))
''', expected_ret=10)

    # Import rewrite: imported module constructs/calls/drops match-result
    # closures and extracts/configures sources.
    lib_src = f'''(anl 1
  (module smoke.s3bjm_lib)
  {ENUM_E}
  (fn bump (params (x u32)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 3)))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let h (match e
             (a f2) f2
             (b f3) f3))
    (let v (call.fn h))
    (drop h)
    (set x (const u32 20))
    (return (add v x)))
  (fn extract (params (x u32)) (ret u32) (effects alloc)
    (let y (const u32 7))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 5)))
              (return (deref x))))
    (let r (result.ok f))
    (let h (match r
             (ok f2) f2
             (err _) (closure (params) (ret u32) (effects)
                       (captures (borrow-mut y))
                       (return (deref y)))))
    (let v (call.fn h))
    (drop h)
    (set x (const u32 20))
    (return (add v x))))
'''
    main_dir = TMP / "import_main"
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "lib.anl").write_text(lib_src, encoding="utf-8")
    main = main_dir / "main.anl"
    main.write_text(r'''(anl 1
  (module smoke.s3bjm_main)
  (import "lib.anl" (only bump extract))
  (fn main (params) (ret u32) (effects alloc)
    (let a (call bump (const u32 4)))
    (let b (call extract (const u32 1)))
    (return (add a b))))
''', encoding="utf-8")
    ri = run([ANLANG, "run", main])
    if ri.returncode != 0 or ri.stdout != b"53\n" or ri.stderr:
        fail("import match result closure interpreter mismatch", ri.stdout,
             ri.stderr)
    exe = TMP / "import_main.bin"
    rb = run([ANLANG, "build", main, "-o", exe])
    if rb.returncode != 0 or not exe.exists() or rb.stderr:
        fail("import match result closure build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    if rn.returncode != 53 or rn.stdout != b"" or rn.stderr:
        fail("import match result closure native mismatch",
             f"rc={rn.returncode}", "stdout=" + repr(rn.stdout),
             "stderr=" + repr(rn.stderr))
    global POS
    POS += 1


CORE_POS = r'''(anlir 1
  (module smoke.s3bjm_core_pos)
  (types
    (type enum E (variant a (field f (closure (regions r) (params) (ret u32) (effects) (captures (borrow-mut r u32))))) (variant b (field f (closure (regions r) (params) (ret u32) (effects) (captures (borrow-mut r u32))))))
  )
  (functions
    (fn main
      (params)
      (ret u32)
      (effects alloc)
      (locals
        (x u32)
        (f (closure (regions r0) (params) (ret u32) (effects) (captures (borrow-mut r0 u32))))
        (e E)
        (match_scrut0 E)
        (f2 (closure (regions r) (params) (ret u32) (effects) (captures (borrow-mut r u32))))
        (match_tmp0 (closure (regions r) (params) (ret u32) (effects) (captures (borrow-mut r u32))))
        (f3 (closure (regions r) (params) (ret u32) (effects) (captures (borrow-mut r u32))))
        (h (closure (regions r) (params) (ret u32) (effects) (captures (borrow-mut r u32))))
        (r u32)
      )
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (store $x %0)
          (let %1 (capture.env (borrow-mut r0 $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2es3bjm_core_pos__0))
          (store $f %2)
          (let %4 (move $f))
          (let %3 (make.enum E a (field f %4)))
          (store $e %3)
          (let %5 (move $e))
          (store $match_scrut0 %5)
          (let %6 (tag E $match_scrut0))
          (let %7 (const u32 0))
          (let %8 (cmp eq u32 %6 %7))
          (switch %8 (case true @mb0_0) (case false @mn0_0))
        )
        (block @mb0_0
          (let %9 (move (variant $match_scrut0 a f)))
          (store $f2 %9)
          (let %10 (move $f2))
          (store $match_tmp0 %10)
          (drop $match_scrut0)
          (br @mj0)
        )
        (block @mn0_0
          (let %11 (move (variant $match_scrut0 b f)))
          (store $f3 %11)
          (let %12 (move $f3))
          (store $match_tmp0 %12)
          (drop $match_scrut0)
          (br @mj0)
        )
        (block @mj0
          (let %13 (move $match_tmp0))
          (store $h %13)
          (let %14 (call.closure $h))
          (store $r %14)
          (closure.drop $h)
          (let %15 (const u32 10))
          (let %16 (move $x))
          (drop %16)
          (store $x %15)
          (let %17 (copy $r))
          (let %18 (copy $x))
          (let %19 (arith wrap add u32 %17 %18))
          (drop $r)
          (drop $x)
          (return %19)
        )
      ))
    (fn anl_closure_smoke_2es3bjm_core_pos__0
      (regions r0)
      (params (closure_env (capture-env (borrow-mut r0 u32))))
      (ret u32)
      (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (copy (deref %0)))
          (let %2 (const u32 4))
          (let %3 (arith wrap add u32 %1 %2))
          (store (deref %0) %3)
          (let %4 (const unit))
          (let %5 (copy (deref %0)))
          (return %5)
        )
      ))
  ))
'''


def test_positive_core():
    check_positive_dual("core_match_result_closure", CORE_POS,
                        expected_ret=15, filename="main.anlir")


def test_negative():
    global NEG, CMD_COUNT
    header = f'''(anl 1
  (module smoke.s3bjm_neg_MOD)
  {ENUM_E}
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let e (make E a (field f f)))
'''
    # Returning match-result closure from a function escapes its region.
    expect_reject("return_match_result_escape", f'''(anl 1
  (module smoke.s3bjm_neg_escape)
  {ENUM_E}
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
''', "E_REGION_ESCAPE", "REGION", "closure escapes captured region r")

    # Returning a match-result closure inside a returned aggregate also
    # escapes its captured region.
    expect_reject("return_aggregate_with_match_result", r'''(anl 1
  (module smoke.s3bjm_neg_agg_escape)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn make (params) (ret Holder) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let e (make Holder (field f f)))
    (let h (match e (Holder (field f f2)) f2))
    (return (make Holder (field f h))))
  (fn main (params) (ret u32) (effects abort) (abort)))
''', "E_REGION_ESCAPE", "REGION", "closure escapes captured region r")

    # Source conflicts while the match-result closure is alive.
    for label, body, rule in (
            ("source_read_while_live",
             "(let h (match e (a f2) f2 (b f3) f3))\n"
             "    (let y x)\n    (drop h)\n    (return y)", "ANL"),
            ("source_write_while_live",
             "(let h (match e (a f2) f2 (b f3) f3))\n"
             "    (set x (const u32 2))\n    (drop h)\n    (return x)",
             "ANL"),
            ("source_drop_while_live",
             "(let h (match e (a f2) f2 (b f3) f3))\n"
             "    (drop x)\n    (drop h)\n    (return (const u32 0))", "ANL"),
            ("source_shared_borrow_while_live",
             "(let h (match e (a f2) f2 (b f3) f3))\n"
             "    (let y (with-borrow x b (deref b)))\n"
             "    (drop h)\n    (return y)", "ANL"),
            ("second_closure_while_live",
             "(let h (match e (a f2) f2 (b f3) f3))\n"
             "    (let g (closure (params) (ret u32) (effects)\n"
             "               (captures (borrow-mut x)) (return (deref x))))\n"
             "    (drop g)\n    (drop h)\n    (return (const u32 0))", "V5")):
        msg = ("new loan conflicts with an active loan" if rule == "V5"
               else "place conflicts with an active loan")
        expect_reject(label, header.replace("MOD", label) + "    " + body +
                      "))\n", "E_LOAN_CONFLICT", rule, msg)

    expect_reject("source_noncopy_move_while_live", r'''(anl 1
  (module smoke.s3bjm_neg_srcmove)
  (type struct S (field x u32))
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r S)))))
    (variant b (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r S))))))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1))))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut s))
              (return (get s x))))
    (let e (make E a (field f f)))
    (let h (match e
             (a f2) f2
             (b f3) f3))
    (let s2 s)
    (drop h)
    (drop s2)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    # Duality/linearity of the result closure itself.
    expect_reject("result_use_after_move", f'''(anl 1
  (module smoke.s3bjm_neg_uam)
  {ENUM_E}
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let h (match e
             (a f2) f2
             (b f3) f3))
    (let h2 h)
    (drop h)
    (drop h2)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("result_double_drop", f'''(anl 1
  (module smoke.s3bjm_neg_dd)
  {ENUM_E}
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

    expect_reject("result_unconsumed", f'''(anl 1
  (module smoke.s3bjm_neg_unc)
  {ENUM_E}
  (fn use (params (e E)) (ret u32) (effects alloc)
    (let h (match e (a f2) f2 (b f3) f3))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let r (call use e))
    (set x (const u32 10))
    (return r)))
''', "E_UNCONSUMED_VALUE", "V4",
       "owned local is not consumed before return")

    # Missing alloc for a match arm temporary closure expression.
    expect_reject("missing_alloc", r'''(anl 1
  (module smoke.s3bjm_neg_alloc)
  (type enum E (variant a) (variant b))
  (fn main (params) (ret u32) (effects)
    (let x (const u32 1))
    (let e (make E a))
    (let h (match e
             (a) (closure (params) (ret u32) (effects)
                   (captures (borrow-mut x)) (return (deref x)))
             (b) (closure (params) (ret u32) (effects)
                   (captures (borrow-mut x)) (return (deref x)))))
    (drop h)
    (return (const u32 0))))
''', "E_EFFECT_MISMATCH", "V11", "closure construction requires alloc")

    # Match arm type mismatch diagnostics stay unchanged.
    expect_reject("arms_different_types", r'''(anl 1
  (module smoke.s3bjm_neg_mismatch)
  (type enum E3
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b (field v u32)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let e (make E3 a (field f f)))
    (let h (match e
             (a f2) f2
             (b v) v))
    (drop h)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "enum match branches have different types")

    # Multi-closure aggregate extraction via match remains rejected.
    expect_reject("multi_closure_match_extract", r'''(anl 1
  (module smoke.s3bjm_neg_multi)
  (type enum E2
    (variant a
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))
      (field g (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32)))))
    (variant b
      (field f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))
      (field g (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32))))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 2))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let g (closure (params) (ret u32) (effects) (captures (borrow-mut y))
              (return (deref y))))
    (let e (make E2 a (field f f) (field g g)))
    (let h (match e
             (a f2 g2) f2
             (b f3 g3) f3))
    (drop h)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", MULTI_EXTRACT_MSG)

    # By-value/shared-borrow capture of a match-result closure stays rejected.
    cap_header = f'''(anl 1
  (module smoke.s3bjm_neg_cap_MOD)
  {ENUM_E}
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (let e (make E a (field f f)))
    (let h (match e (a f2) f2 (b f3) f3))
'''
    expect_reject("capture_result_by_value",
                  cap_header.replace("MOD", "val") +
                  "    (let g (closure (params) (ret u32) (effects) "
                  "(captures h) (return (const u32 0))))\n"
                  "    (drop g)\n    (drop h)\n"
                  "    (return (const u32 0))))\n",
                  "E_UNSUPPORTED", "TYPE", NESTED_MSG)
    expect_reject("capture_result_shared_borrow",
                  cap_header.replace("MOD", "brw") +
                  "    (let g (closure (params) (ret u32) (effects) "
                  "(captures (borrow h)) (return (const u32 0))))\n"
                  "    (drop g)\n    (drop h)\n"
                  "    (return (const u32 0))))\n",
                  "E_UNSUPPORTED", "TYPE", NESTED_MSG)

    # Lift-body inner capture restriction stays unchanged.
    expect_reject("lift_inner_capture_restriction", r'''(anl 1
  (module smoke.s3bjm_neg_lift)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (let h (closure (params) (ret u32) (effects) (captures g)
                        (return (const u32 0))))
              (drop h)
              (drop g)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", NESTED_MSG)

    # Public .anh/C ABI/trait/coro/generic closure rejections stay intact.
    expect_reject("export_c_closure", r'''(anl 1
  (module smoke.s3bjm_neg_export)
  (fn cb (params (f (closure (regions r) (params u32) (ret u32) (effects)
                                (captures (borrow-mut r u32)))))
    (ret u32) (effects) (export c)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
       "closure type is not allowed in C ABI signatures")

    expect_reject("trait_closure", r'''(anl 1
  (module smoke.s3bjm_neg_trait_sig)
  (trait T (fn m (params (f (closure (regions r)
                                    (params u32) (ret u32) (effects)
                                    (captures (borrow-mut r u32)))))
                       (ret u32) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "closure types are not allowed in trait signatures in this version")

    expect_reject("coro_body_closure", r'''(anl 1
  (module smoke.s3bjm_neg_coro)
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
  (module smoke.s3bjm_neg_generic)
  (fn use (type-params (T))
    (params (x T)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return (deref x))))
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "generic closures are not supported in this version")

    pub = write_case("neg_public", "main.anl", f'''(anl 1
  (module smoke.s3bjm_neg_public)
  {ENUM_E}
  (fn take (params (e E)) (ret u32) (effects alloc)
    (let h (match e (a f2) f2 (b f3) f3))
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
            fail(f"public interface {cmd} match-result closure rejection failed",
                 text)
    NEG += 1

    # Command-matrix consistency for a match-result closure source conflict.
    p = write_case("neg_matrix", "main.anl",
                   header.replace("MOD", "matrix") +
                   "    (let h (match e (a f2) f2 (b f3) f3))\n"
                   "    (let y x)\n"
                   "    (drop h)\n"
                   "    (return y)))\n")
    expected_re = (r"^E_LOAN_CONFLICT \[ANL\] at \d+:\d+: "
                   r"place conflicts with an active loan$")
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

    # Core `.anlir` negatives derived from the Core positive.
    expect_reject("core_match_result_source_conflict",
                  CORE_POS.replace("smoke.s3bjm_core_pos",
                                   "smoke.s3bjm_core_conf").replace(
                      "          (let %14 (call.closure $h))\n",
                      "          (let %20 (copy $x))\n"
                      "          (let %14 (call.closure $h))\n"),
                  "E_LOAN_CONFLICT", "V5",
                  "place conflicts with an active loan",
                  filename="main.anlir", core=True)
    expect_reject("core_match_result_double_drop",
                  CORE_POS.replace("smoke.s3bjm_core_pos",
                                   "smoke.s3bjm_core_dd").replace(
                      "          (closure.drop $h)\n",
                      "          (closure.drop $h)\n"
                      "          (closure.drop $h)\n"),
                  "E_INIT_READ", "V1", "use of moved local",
                  filename="main.anlir", core=True)
    expect_reject("core_match_result_use_after_move",
                  CORE_POS.replace("smoke.s3bjm_core_pos",
                                   "smoke.s3bjm_core_uam").replace(
                      "          (let %14 (call.closure $h))\n",
                      "          (let %20 (move $h))\n"
                      "          (let %14 (call.closure $h))\n"),
                  "E_INIT_READ", "V1", "use of moved local",
                  filename="main.anlir", core=True)
    core_unc = CORE_POS.replace("smoke.s3bjm_core_pos",
                                "smoke.s3bjm_core_unc")
    cut = core_unc.index("          (let %14 (call.closure $h))\n")
    tail = core_unc.index("        )\n      ))\n    (fn anl_closure_")
    core_unc = (core_unc[:cut] +
                "          (let %14 (const u32 0))\n"
                "          (return %14)\n" +
                core_unc[tail:])
    expect_reject("core_match_result_unconsumed", core_unc,
                  "E_UNCONSUMED_VALUE", "V4",
                  "owned local is not consumed before return",
                  filename="main.anlir", core=True)
    expect_reject("core_match_result_return_escape", r'''(anlir 1
  (module smoke.s3bjm_core_escape)
  (types
    (type enum E (variant a (field f (closure (regions r) (params) (ret u32) (effects) (captures (borrow-mut r u32))))) (variant b (field f (closure (regions r) (params) (ret u32) (effects) (captures (borrow-mut r u32)))))))
  (functions
    (fn make (params)
      (ret (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow-mut r u32))))
      (effects alloc)
      (locals (x u32)
        (f (closure (regions r0) (params) (ret u32) (effects) (captures (borrow-mut r0 u32))))
        (e E) (match_scrut0 E)
        (f2 (closure (regions r) (params) (ret u32) (effects) (captures (borrow-mut r u32))))
        (match_tmp0 (closure (regions r) (params) (ret u32) (effects) (captures (borrow-mut r u32))))
        (f3 (closure (regions r) (params) (ret u32) (effects) (captures (borrow-mut r u32))))
        (h (closure (regions r) (params) (ret u32) (effects) (captures (borrow-mut r u32)))))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (store $x %0)
          (let %1 (capture.env (borrow-mut r0 $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2es3bjm_core_escape__0))
          (store $f %2)
          (let %4 (move $f))
          (let %3 (make.enum E a (field f %4)))
          (store $e %3)
          (let %5 (move $e))
          (store $match_scrut0 %5)
          (let %6 (tag E $match_scrut0))
          (let %7 (const u32 0))
          (let %8 (cmp eq u32 %6 %7))
          (switch %8 (case true @mb0_0) (case false @mn0_0)))
        (block @mb0_0
          (let %9 (move (variant $match_scrut0 a f)))
          (store $f2 %9)
          (let %10 (move $f2))
          (store $match_tmp0 %10)
          (drop $match_scrut0)
          (br @mj0))
        (block @mn0_0
          (let %11 (move (variant $match_scrut0 b f)))
          (store $f3 %11)
          (let %12 (move $f3))
          (store $match_tmp0 %12)
          (drop $match_scrut0)
          (br @mj0))
        (block @mj0
          (let %13 (move $match_tmp0))
          (store $h %13)
          (let %14 (move $h))
          (return %14))))
    (fn anl_closure_smoke_2es3bjm_core_escape__0
      (regions r0)
      (params (closure_env (capture-env (borrow-mut r0 u32))))
      (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (copy (deref %0)))
          (return %1))))))
''', "E_REGION_ESCAPE", "REGION", "closure escapes captured region r",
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
         ("closures-borrow-mut-match-test:",
          "tests/closures_borrow_mut_match_smoke.py")),
        ("CI workflow", ROOT / ".github" / "workflows" / "ci.yml",
         ("make closures-borrow-mut-match-test",)),
        ("check_sync", ROOT / "scripts" / "check_sync.py",
         ("closures-borrow-mut-match-test",
          "tests/closures_borrow_mut_match_smoke.py",
          "CLOSURES_BORROW_MUT_MATCH_OK")),
        ("docs_drift", ROOT / "tests" / "docs_drift_smoke.py",
         ("closures-borrow-mut-match-test",
          "tests/closures_borrow_mut_match_smoke.py",
          "CLOSURES_BORROW_MUT_MATCH_OK")),
        ("AI_TOOLING", ROOT / "docs" / "AI_TOOLING.md",
         ("make closures-borrow-mut-match-test",
          "tests/closures_borrow_mut_match_smoke.py",
          "CLOSURES_BORROW_MUT_MATCH_OK")),
        ("CLOSURES", ROOT / "docs" / "CLOSURES.md",
         ("make closures-borrow-mut-match-test",
          "tests/closures_borrow_mut_match_smoke.py",
          "CLOSURES_BORROW_MUT_MATCH_OK", "S3b-j")),
        ("LANGUAGE_COMPLETION", ROOT / "docs" / "LANGUAGE_COMPLETION.md",
         ("make closures-borrow-mut-match-test",
          "tests/closures_borrow_mut_match_smoke.py",
          "CLOSURES_BORROW_MUT_MATCH_OK", "S3b-j")),
        ("CHANGELOG", ROOT / "CHANGELOG.md",
         ("closures-borrow-mut-match-test",)),
        ("anlang-dev skill", ROOT / ".claude" / "skills" / "anlang-dev" /
         "SKILL.md", ("closures-borrow-mut-match-test",)),
        ("anlang skill", ROOT / ".claude" / "skills" / "anlang" /
         "SKILL.md", ("closures-borrow-mut-match-test",)),
        ("ANL_FORMAT", ROOT / "docs" / "ANL_FORMAT.md",
         ("S3b-j", "closures-borrow-mut-match-test")),
        ("CORE_IR", ROOT / "docs" / "CORE_IR.md",
         ("S3b-j",)),
        ("VALIDATOR", ROOT / "docs" / "VALIDATOR.md",
         ("S3b-j",)),
        ("LLVM_BACKEND", ROOT / "docs" / "LLVM_BACKEND.md",
         ("S3b-j",)),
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
    print(f"closures borrow mut match smoke ok ({POS} positives, {NEG} "
          f"negatives, {CORE_NEG} core negatives, {CMD_COUNT} command checks, "
          f"{WIRING} wiring checks)")
    print("CLOSURES_BORROW_MUT_MATCH_OK")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
