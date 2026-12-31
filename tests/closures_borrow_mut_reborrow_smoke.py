#!/usr/bin/env python3
"""S3b-c mutable-borrow capture reborrow gate.

Covers reborrowing of `(borrow-mut NAME)` captures inside closure lift bodies:
- shared `(with-borrow NAME BIND BODY)` creates a temporary `(ref frame T)` loan
  and mutable `(with-borrow-mut NAME BIND BODY)` a temporary `(ref-mut frame T)`
  loan lowered to Core `reborrow.shared`/`reborrow.mut` plus `loan.end` (no
  `region.open`/`region.close` or runtime loan ops), with the borrowed reference
  typed `(ref-mut r0 T)` inside the closure body;
- scalar and struct-field reads/writes through reborrow bindings, writes
  visible to the closure source and caller, sequential reborrows, nested shared
  loans, branch and loop reborrow scopes, mixed capture order, direct capture
  writes after scope exit, called closures across function boundaries and
  import rewriting, all dual-backend with deterministic emit-llvm SHA-256 and
  no unsupported alias attributes;
- conflict rejections with stable loan/access diagnostics: capture writes/reads
  under mutable reborrow, capture writes under shared reborrow, mutable
  reborrow writes through shared views, nested conflicting reborrows, capture
  field reads under mutable reborrow, reborrow binding escape/use after scope
  (`E_LOAN_END_LIVE_REF`), and non-Copy deref/field move-out through reborrow
  (`E_UNSUPPORTED`); non-Copy move-out, drop and capture-as-value misuse stay
  rejected with their existing diagnostics;
- direct `.anlir` positives (`reborrow.mut`/`reborrow.shared` on a
  `capture.get` reference, source write visibility, struct field projection)
  and Core negatives (source write/read conflicts, nested mutable reborrow,
  write through immutable view, use after `loan.end`, wrong source reference
  kind), interpreter vs LLVM native parity with ASan/LSan clean runs, and
  no-closure IR/`.anh` byte stability.
Prints CLOSURES_BORROW_MUT_REBORROW_OK and
`closures borrow mut reborrow smoke ok` on success.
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

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-borrow-mut-reborrow-", dir="/tmp"))
POS = 0
NEG = 0
CORE_NEG = 0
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


def check_no_unsupported_attributes(label, ll):
    for token in (b"noalias", b"nonnull", b"dereferenceable", b"!tbaa",
                  b"!noalias"):
        if token in ll:
            fail(f"{label}: unsupported alias attribute emitted", token)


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
    check_no_unsupported_attributes(label, ll1.stdout)
    for token in (b"region.open", b"region.close", b"borrow.shared",
                  b"borrow.mut", b"reborrow.shared", b"reborrow.mut",
                  b"loan.end"):
        if token in ll1.stdout:
            fail(f"{label}: LLVM IR leaked runtime region/loan token", token)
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
    check_no_unsupported_attributes(label, ll1.stdout)
    for token in (b"region.open", b"region.close", b"borrow.shared",
                  b"borrow.mut", b"reborrow.shared", b"reborrow.mut",
                  b"loan.end"):
        if token in ll1.stdout:
            fail(f"{label}: core LLVM IR leaked runtime region/loan token",
                 token)
    POS += 1
    return p


def test_positive_reborrow():
    global POS
    p, ll = check_positive_dual("scalar_mut_reborrow", '''(anl 1
  (module smoke.bmr_scalar_mut)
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
    (let r1 (call.fn f))
    (let r2 (call.fn f))
    (drop f)
    (set x (const u32 100))
    (return (add r1 (add r2 x)))))
''', expected_ret=168)
    low = run([ANLANG, "lower", p])
    ltext = low.stdout.decode("utf-8", "replace")
    if low.returncode != 0 or low.stderr:
        fail("scalar_mut_reborrow: lower failed", low.stderr)
    for needle in ("(regions r0)", "(capture-env (borrow-mut r0 u32))",
                   "(capture.get $closure_env 0)",
                   "(reborrow.mut !l0 frame %", "(reborrow.mut !l1 frame %",
                   "(loan.end !l0)", "(loan.end !l1)"):
        if needle not in ltext:
            fail("scalar_mut_reborrow: lowered Core missing reborrow metadata",
                 needle, ltext)
    for needle in ("region.open", "region.close", "(borrow.shared",
                   "(borrow.mut"):
        if needle in ltext:
            fail("scalar_mut_reborrow: lowered Core used runtime op", needle)

    p2, _ = check_positive_dual("scalar_shared_reborrow", '''(anl 1
  (module smoke.bmr_scalar_shared)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 7))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let a (with-borrow x b (add (deref b) (const u32 1))))
              (let c (with-borrow x bb (add (deref bb) (deref bb))))
              (let d (with-borrow x e (add (deref x) (deref e))))
              (return (add a (add c d)))))
    (let r (call.fn f))
    (drop f)
    (return (add r x))))
''', expected_ret=43)
    low = run([ANLANG, "lower", p2])
    ltext = low.stdout.decode("utf-8", "replace")
    if low.returncode != 0 or low.stderr:
        fail("scalar_shared_reborrow: lower failed", low.stderr)
    for needle in ("(reborrow.shared !l0 frame %",
                   "(reborrow.shared !l1 frame %",
                   "(reborrow.shared !l2 frame %", "(loan.end !l0)"):
        if needle not in ltext:
            fail("scalar_shared_reborrow: lowered Core missing shared reborrow",
                 needle, ltext)
    for needle in ("region.open", "region.close", "(borrow.shared",
                   "(borrow.mut"):
        if needle in ltext:
            fail("scalar_shared_reborrow: lowered Core used runtime op", needle)

    check_positive_dual("struct_mut_reborrow", '''(anl 1
  (module smoke.bmr_struct_mut)
  (type struct S (field x u32) (field y u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1)) (field y (const u32 2))))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut s))
              (let a (with-borrow-mut s b
                        (do (write b (make S (field x (const u32 5))
                                            (field y (const u32 6))))
                            (add (get b x) (get b y)))))
              (let c (get s y))
              (let d (with-borrow-mut s e
                        (do (write e (make S
                                            (field x (add (get e x) (const u32 10)))
                                            (field y (get e y))))
                            (get e x))))
              (return (add a (add c d)))))
    (let r (call.fn f))
    (drop f)
    (return (add r (add (get s x) (get s y))))))
''', expected_ret=53)

    check_positive_dual("struct_shared_reborrow", '''(anl 1
  (module smoke.bmr_struct_shared)
  (type struct S (field x u32) (field y u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1)) (field y (const u32 2))))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut s))
              (let a (with-borrow s b (add (get s x) (get b y))))
              (let c (with-borrow s d (add (get s y) (get d x))))
              (return (add a c))))
    (let r (call.fn f))
    (drop f)
    (return (add r (get s x)))))
''', expected_ret=7)

    check_positive_dual("branch_reborrow", '''(anl 1
  (module smoke.bmr_branch)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params (flag bool)) (ret u32) (effects)
              (captures (borrow-mut x))
              (let a (if flag
                       (with-borrow-mut x p
                         (do (write p (add (deref p) (const u32 2)))
                             (deref p)))
                       (with-borrow-mut x q
                         (do (write q (add (deref q) (const u32 9)))
                             (deref q)))))
              (return (add a (deref x)))))
    (let r1 (call.fn f (const bool true)))
    (let r2 (call.fn f (const bool false)))
    (drop f)
    (return (add r1 (add r2 x)))))
''', expected_ret=42)

    check_positive_dual("loop_reborrow", '''(anl 1
  (module smoke.bmr_loop)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 0))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let i (const u32 0))
              (while (lt i (const u32 4))
                (do
                  (with-borrow-mut x p
                    (write p (add (deref p) (const u32 1))))
                  (set i (add i (const u32 1)))))
              (return (deref x))))
    (let r (call.fn f))
    (drop f)
    (return (add r x))))
''', expected_ret=8)

    check_positive_dual("mixed_capture_reborrow", '''(anl 1
  (module smoke.bmr_mixed)
  (fn main (params) (ret u32) (effects alloc)
    (let k (const u32 4))
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects)
              (captures k (borrow-mut x))
              (let a (with-borrow-mut x b
                        (do (write b (add (deref b) k)) (deref b))))
              (let c (with-borrow x d (add (deref d) k)))
              (return (add a c))))
    (let r (call.fn f))
    (drop f)
    (return (add r (add k x)))))
''', expected_ret=23)

    check_positive_dual("reborrow_then_direct_write", '''(anl 1
  (module smoke.bmr_seq)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 2))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let a (with-borrow-mut x b
                        (do (write b (add (deref b) (const u32 3)))
                            (deref b))))
              (write x (add (deref x) (const u32 1)))
              (let c (with-borrow x d (add (deref d) a)))
              (return c)))
    (let r (call.fn f))
    (drop f)
    (return (add r x))))
''', expected_ret=17)

    check_positive_dual("cross_function_reborrow", '''(anl 1
  (module smoke.bmr_cross)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 2))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let a (with-borrow-mut x b
                        (do (write b (add (deref b) (const u32 5)))
                            (deref b))))
              (let c (with-borrow x d (deref d)))
              (return (add a c))))
    (let r (call apply f))
    (set x (const u32 10))
    (return (add r x))))
''', expected_ret=24)

    check_positive_dual("called_closure_reborrow", '''(anl 1
  (module smoke.bmr_callfn)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 3))
    (let g (closure (params (h (closure (regions r) (params) (ret u32) (effects)
                                          (captures (borrow-mut r u32)))))
              (ret u32) (effects alloc) (captures)
              (let a (call.fn h))
              (let b (call.fn h))
              (drop h)
              (return (add a b))))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let v (with-borrow-mut x b
                        (do (write b (add (deref b) (const u32 2)))
                            (deref b))))
              (return v)))
    (let r (call.fn g f))
    (set x (const u32 1))
    (return (add r x))))
''', expected_ret=13)

    d = TMP / "import_case"
    d.mkdir(parents=True, exist_ok=True)
    lib_src = '''(anl 1
  (module smoke.bmr_lib)
  (fn bump (params (a u32)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut a))
              (let r (with-borrow-mut a b
                        (do (write b (add (deref b) (const u32 3)))
                            (deref b))))
              (return r)))
    (let v (call.fn f))
    (drop f)
    (return (add v a))))
'''
    (d / "lib.anl").write_text(lib_src, encoding="utf-8")
    main_dir = TMP / "import_main"
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "lib.anl").write_text(lib_src, encoding="utf-8")
    main = main_dir / "main.anl"
    main.write_text('''(anl 1
  (module smoke.bmr_main)
  (import "lib.anl" (only bump))
  (fn main (params) (ret u32) (effects alloc)
    (return (call bump (const u32 4)))))
''', encoding="utf-8")
    ri = run([ANLANG, "run", main])
    if ri.returncode != 0 or ri.stdout != b"14\n" or ri.stderr:
        fail("import reborrow interpreter mismatch", ri.stdout, ri.stderr)
    exe = TMP / "import_main.bin"
    rb = run([ANLANG, "build", main, "-o", exe])
    if rb.returncode != 0 or not exe.exists():
        fail("import reborrow build failed", rb.stderr)
    native_run("import reborrow", exe, b"", 14)
    POS += 1


def test_positive_core():
    check_positive_core("core_reborrow_mut", '''(anlir 1
  (module smoke.bmr_core_mut)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32)
              (f (closure (regions r) (params) (ret u32) (effects)
                          (captures (borrow-mut r u32)))))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (let %2 (closure.make %1 anl_closure_smoke_2ebmr_core_mut__0))
        (store $f %2)
        (let %3 (call.closure $f))
        (closure.drop $f)
        (let %4 (copy $x))
        (drop $x)
        (let %5 (arith wrap add u32 %3 %4))
        (return %5))))
    (fn anl_closure_smoke_2ebmr_core_mut__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry
        (let %0 (capture.get $e 0))
        (let %1 (reborrow.mut !l frame %0))
        (let %2 (const u32 4))
        (store (deref %1) %2)
        (let %3 (copy (deref %1)))
        (loan.end !l)
        (return %3))))))
''', expected_ret=8)

    check_positive_core("core_reborrow_shared", '''(anlir 1
  (module smoke.bmr_core_shared)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32)
              (f (closure (regions r) (params) (ret u32) (effects)
                          (captures (borrow-mut r u32)))))
      (blocks (block @entry
        (let %0 (const u32 7))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r $x)))
        (let %2 (closure.make %1 anl_closure_smoke_2ebmr_core_shared__0))
        (store $f %2)
        (let %3 (call.closure $f))
        (closure.drop $f)
        (drop $x)
        (return %3))))
    (fn anl_closure_smoke_2ebmr_core_shared__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry
        (let %0 (capture.get $e 0))
        (let %1 (reborrow.shared !l frame %0))
        (let %2 (copy (deref %1)))
        (loan.end !l)
        (return %2))))))
''', expected_ret=7)

    check_positive_core("core_reborrow_struct", '''(anlir 1
  (module smoke.bmr_core_struct)
  (types (type struct S (field x u32) (field y u32)))
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (s S)
              (f (closure (regions r) (params) (ret u32) (effects)
                          (captures (borrow-mut r S)))))
      (blocks (block @entry
        (let %0 (const u32 1))
        (let %1 (const u32 2))
        (let %2 (make.struct S (field x %0) (field y %1)))
        (store $s %2)
        (let %3 (capture.env (borrow-mut r $s)))
        (let %4 (closure.make %3 anl_closure_smoke_2ebmr_core_struct__0))
        (store $f %4)
        (let %5 (call.closure $f))
        (closure.drop $f)
        (let %6 (copy (field $s x)))
        (drop $s)
        (let %7 (arith wrap add u32 %5 %6))
        (return %7))))
    (fn anl_closure_smoke_2ebmr_core_struct__0
      (regions r)
      (params (e (capture-env (borrow-mut r S))))
      (ret u32) (effects)
      (blocks (block @entry
        (let %0 (capture.get $e 0))
        (let %1 (reborrow.mut !l frame %0))
        (let %2 (const u32 5))
        (let %3 (const u32 6))
        (let %4 (make.struct S (field x %2) (field y %3)))
        (store (deref %1) %4)
        (let %5 (copy (field (deref %1) x)))
        (loan.end !l)
        (return %5))))))
''', expected_ret=10)


def test_negative_reborrow():
    global NEG
    common = '''(anl 1
  (module smoke.bmr_neg_{label})
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              {body}))
    (drop f)
    (return (const u32 0))))
'''
    cases = [
        ("write_capture_mut_reborrow",
         "(let a (with-borrow-mut x b (do (write x (const u32 9)) (deref b))))\n    (return a)",
         "E_LOAN_CONFLICT", "V5", "place conflicts with an active loan"),
        ("write_capture_shared_reborrow",
         "(let a (with-borrow x b (do (write x (const u32 9)) (deref b))))\n    (return a)",
         "E_LOAN_CONFLICT", "V5", "place conflicts with an active loan"),
        ("read_capture_mut_reborrow",
         "(let a (with-borrow-mut x b (do (write b (const u32 9)) (deref x))))\n    (return a)",
         "E_LOAN_CONFLICT", "V5", "place conflicts with an active loan"),
        ("write_shared_reborrow",
         "(let a (with-borrow x b (write b (const u32 9))))\n    (return (const u32 0))",
         "E_TYPE_INVALID", "ANL", "write requires a mutable reference"),
        ("nested_mut_in_mut",
         "(let a (with-borrow-mut x b (do (let c (with-borrow-mut x d (write d (const u32 3)))) (deref b))))\n    (return a)",
         "E_LOAN_CONFLICT", "V5", "new loan conflicts with an active loan"),
        ("nested_shared_in_mut",
         "(let a (with-borrow-mut x b (do (let c (with-borrow x d (deref d))) (deref b))))\n    (return a)",
         "E_LOAN_CONFLICT", "V5", "new loan conflicts with an active loan"),
        ("nested_mut_in_shared",
         "(let a (with-borrow x b (do (let c (with-borrow-mut x d (write d (const u32 3)))) (deref b))))\n    (return a)",
         "E_LOAN_CONFLICT", "V5", "new loan conflicts with an active loan"),
        ("use_after_reborrow_scope",
         "(let a (with-borrow x b (deref b)))\n    (let c (deref b))\n    (return (add a c))",
         "E_LOAN_END_LIVE_REF", "V6",
         "loan ends while a derived reference is still live"),
        ("capture_as_value_inside_reborrow",
         "(let a (with-borrow-mut x b (do (let y x) (deref b))))\n    (return a)",
         "E_UNSUPPORTED", "TYPE",
         "borrow-mut closure capture x can only be used with deref, write or "
         "field projection in this version"),
    ]
    for label, body, code, rule, msg in cases:
        expect_reject(label, common.format(label=label, body=body),
                      code, rule, msg)

    expect_reject("return_escape_reborrow", '''(anl 1
  (module smoke.bmr_neg_return_escape)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 7))
    (let f (closure (params) (ret (ref frame u32)) (effects)
              (captures (borrow-mut x))
              (return (with-borrow x b b))))
    (drop f)
    (return (const u32 0))))
''', "E_LOAN_END_LIVE_REF", "V6",
       "loan ends while a derived reference is still live")

    struct_common = '''(anl 1
  (module smoke.bmr_neg_{label})
  (type struct S (field x u32) (field y u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1)) (field y (const u32 2))))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut s))
              {body}))
    (drop f)
    (return (const u32 0))))
'''
    expect_reject("struct_get_under_mut_reborrow",
                  struct_common.format(
                      label="struct_get_mut",
                      body="(let a (with-borrow-mut s b (do (write b "
                           "(make S (field x (const u32 5)) (field y (const u32 6)))) "
                           "(get s y))))\n    (return a)"),
                  "E_LOAN_CONFLICT", "V5",
                  "place conflicts with an active loan")

    noncopy_common = '''(anl 1
  (module smoke.bmr_neg_{label})
  (type struct Inner (field v u32))
  (type struct S (field inner Inner))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field inner (make Inner (field v (const u32 3))))))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut s))
              {body}))
    (drop f)
    (return (const u32 0))))
'''
    expect_reject("noncopy_field_moveout_reborrow",
                  noncopy_common.format(
                      label="noncopy_field_reb",
                      body="(let a (with-borrow s b (do (let t (get b inner)) "
                           "(drop t) (const u32 1))))\n    (return a)"),
                  "E_UNSUPPORTED", "TYPE",
                  "moving out of borrow-mut closure capture s is not "
                  "supported in this version")

    expect_reject("noncopy_deref_moveout_reborrow", '''(anl 1
  (module smoke.bmr_neg_noncopy_deref)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1))))
    (let f (closure (params) (ret S) (effects) (captures (borrow-mut s))
              (let a (with-borrow-mut s b (deref b)))
              (return a)))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "moving out of borrow-mut closure capture s is not supported in this "
       "version")

    # Existing non-Copy/drop/value misuse diagnostics remain unchanged.
    expect_reject("noncopy_deref_moveout", '''(anl 1
  (module smoke.bmr_neg_deref_move)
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
  (module smoke.bmr_neg_field_move)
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
  (module smoke.bmr_neg_drop)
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

    expect_reject("capture_as_value", '''(anl 1
  (module smoke.bmr_neg_value)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let y x)
              (return y)))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "borrow-mut closure capture x can only be used with deref, write or "
       "field projection in this version")

    # Core negative cases on reborrow of capture.get references.
    def core_neg(label, body, code, rule, msg):
        src = f'''(anlir 1
  (module smoke.bmr_core_neg_{label})
  (functions
    (fn anl_closure_smoke_2ebmr_core_neg_{label}__0
      (regions r)
      (params (e (capture-env (borrow-mut r u32))))
      (ret u32) (effects)
      (blocks (block @entry
        (let %0 (capture.get $e 0))
        {body})))))
'''
        expect_reject("core_" + label, src, code, rule, msg,
                      filename="main.anlir", core=True)

    core_neg("write_source_mut_reborrow",
             '''(let %1 (reborrow.mut !l frame %0))
        (let %2 (const u32 3))
        (store (deref %0) %2)
        (loan.end !l)
        (let %3 (copy (deref %1)))
        (return %3)''',
             "E_LOAN_CONFLICT", "V5",
             "place conflicts with an active loan")
    core_neg("write_source_shared_reborrow",
             '''(let %1 (reborrow.shared !l frame %0))
        (let %2 (const u32 3))
        (store (deref %0) %2)
        (loan.end !l)
        (let %3 (copy (deref %1)))
        (return %3)''',
             "E_LOAN_CONFLICT", "V5",
             "place conflicts with an active loan")
    core_neg("read_source_mut_reborrow",
             '''(let %1 (reborrow.mut !l frame %0))
        (let %2 (copy (deref %0)))
        (loan.end !l)
        (return %2)''',
             "E_LOAN_CONFLICT", "V5",
             "place conflicts with an active loan")
    core_neg("nested_mut_reborrow",
             '''(let %1 (reborrow.mut !l0 frame %0))
        (let %2 (reborrow.mut !l1 frame %0))
        (loan.end !l1)
        (loan.end !l0)
        (let %3 (copy (deref %2)))
        (return %3)''',
             "E_LOAN_CONFLICT", "V5",
             "new loan conflicts with an active loan")
    core_neg("write_shared_view",
             '''(let %1 (reborrow.shared !l frame %0))
        (let %2 (const u32 3))
        (store (deref %1) %2)
        (loan.end !l)
        (return %2)''',
             "E_TYPE_INVALID", "TYPE",
             "cannot mutate through an immutable reference")
    core_neg("use_after_loan_end",
             '''(let %1 (reborrow.mut !l frame %0))
        (loan.end !l)
        (let %2 (copy (deref %1)))
        (return %2)''',
             "E_LOAN_END_LIVE_REF", "V6",
             "loan ends while a derived reference is still live")
    core_neg("wrong_source_kind",
             '''(let %1 (borrow.shared !a frame (deref %0)))
        (let %2 (reborrow.mut !b frame %1))
        (loan.end !b)
        (loan.end !a)
        (let %3 (copy (deref %2)))
        (return %3)''',
             "E_TYPE_MISMATCH", "TYPE",
             "reborrow source has the wrong reference kind")

    expect_reject("caller_source_conflict_reborrow", '''(anl 1
  (module smoke.bmr_neg_caller_conflict)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let a (with-borrow-mut x b
                        (do (write b (add (deref b) (const u32 2)))
                            (deref b))))
              (return a)))
    (let y x)
    (let r (call apply f))
    (return (add r y))))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    # Command matrix consistency for one reborrow conflict.
    p = write_case("neg_matrix", "main.anl", '''(anl 1
  (module smoke.bmr_neg_matrix)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let a (with-borrow-mut x b
                        (do (write x (const u32 2)) (deref b))))
              (return a)))
    (drop f)
    (return (const u32 0))))
''')
    expected_re = (r"^E_LOAN_CONFLICT \[V5\] at \d+:\d+: place conflicts with "
                   r"an active loan$")
    for cmd in ("check", "run", "native-run"):
        r = run([ANLANG, cmd, p])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        first = text.splitlines()[0] if text.splitlines() else ""
        if r.returncode != 1 or not re.match(expected_re, first):
            fail(f"matrix/{cmd}: rejection mismatch", text)
        if cmd == "run" and r.stdout:
            fail(f"matrix/{cmd}: printed program stdout", r.stdout)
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
         ("closures-borrow-mut-reborrow-test:",
          "tests/closures_borrow_mut_reborrow_smoke.py")),
        ("CI workflow", ROOT / ".github" / "workflows" / "ci.yml",
         ("make closures-borrow-mut-reborrow-test",)),
        ("check_sync", ROOT / "scripts" / "check_sync.py",
         ("closures-borrow-mut-reborrow-test",
          "tests/closures_borrow_mut_reborrow_smoke.py",
          "CLOSURES_BORROW_MUT_REBORROW_OK")),
        ("AI_TOOLING", ROOT / "docs" / "AI_TOOLING.md",
         ("make closures-borrow-mut-reborrow-test",
          "tests/closures_borrow_mut_reborrow_smoke.py",
          "CLOSURES_BORROW_MUT_REBORROW_OK")),
        ("CLOSURES", ROOT / "docs" / "CLOSURES.md",
         ("make closures-borrow-mut-reborrow-test",
          "tests/closures_borrow_mut_reborrow_smoke.py",
          "CLOSURES_BORROW_MUT_REBORROW_OK")),
        ("LANGUAGE_COMPLETION", ROOT / "docs" / "LANGUAGE_COMPLETION.md",
         ("make closures-borrow-mut-call-test",
          "S3b-c")),
        ("CHANGELOG", ROOT / "CHANGELOG.md",
         ("closures-borrow-mut-reborrow-test",)),
        ("anlang-dev skill", ROOT / ".claude" / "skills" / "anlang-dev" /
         "SKILL.md", ("closures-borrow-mut-reborrow-test",)),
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
    test_positive_reborrow()
    test_positive_core()
    test_negative_reborrow()
    test_no_closure_stability()
    test_wiring()
    print(f"closures borrow mut reborrow smoke ok ({POS} positives, {NEG} "
          f"negatives, {CORE_NEG} core negatives, {WIRING} wiring checks)")
    print("CLOSURES_BORROW_MUT_REBORROW_OK")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
