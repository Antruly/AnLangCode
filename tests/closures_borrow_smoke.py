#!/usr/bin/env python3
"""S3a shared-borrow capture closure gate.

Covers:
- `(borrow NAME)` captures of local variables and function parameters: no
  value copy, pointer/reference environment slots compatible with S2 Copy/move
  closure layout, lifted body bindings of type `(ref REGION T)`, deterministic
  `r0..` capture regions in `.anlir`, no runtime region.open/close or region
  loan instructions, repeated calls, source shared reads, explicit/released
  loans after drop, aggregate storage, synchronous call passing and import
  rewriting;
- negatives:   `(borrow-mut ...)`, `(safety unsafe)`, field/aggregate borrow
  capture syntax, `(borrow-mut h)` on `(shared T)` handles, mutation of shared borrow
  captures (set/drop/write/with-borrow-mut/non-Copy deref), moving/dropping/
  reinitializing a borrowed source while the loan is live, returning/escaping
  borrow closures, public `.anh`/`anhi` borrow-closure interfaces, generic/
  trait/coroutine/FFI rejection, malformed/unknown/duplicate/reserved region
  Core forms, Core capture.set on borrow, Core source move conflict and return
  escape; S3b-h adds `(borrow NAME)` captures of `(own T)`/`(shared T)` handle
  payloads (lift `(ref r0 T)` bindings, deterministic `(capture.env (borrow r0
  $h))`, source loan conflict and payload consumption/releases);
- direct `.anlir` positive, interpreter vs LLVM native line-by-line parity
  with ASan/LSan clean runs, deterministic emit-llvm SHA-256, and no-closure
  IR/`.anh` byte stability.
Prints CLOSURES_BORROW_OK and `closures borrow smoke ok` on success.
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

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-borrow-", dir="/tmp"))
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
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    text = out + err
    if r.returncode != 1:
        fail(f"{label}: expected exit 1, got {r.returncode}", text)
    first = text.splitlines()[0] if text.splitlines() else ""
    expected = f"{code} [{rule}] at "
    if not first.startswith(expected) or not re.match(
            r"^" + re.escape(code) + r" \[" + re.escape(rule) +
            r"\] at \d+:\d+: " + re.escape(message) + r"$", first):
        fail(f"{label}: diagnostic mismatch",
             f"expected {code} [{rule}] ... {message}", "got: " + repr(first), text)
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


def test_positive_borrows():
    global POS
    # Local Copy source, deref read, repeated calls, source shared read,
    # explicit drop releases the loan so the source can be reassigned.
    check_positive_dual("local_copy_release", '''(anl 1
  (module smoke.borrow_local)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 3))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x))))
    (let y x)
    (let a (call.fn f))
    (let b (call.fn f))
    (drop f)
    (set x (const u32 8))
    (let g (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x))))
    (let c (call.fn g))
    (drop g)
    (return (add y (add a (add b c))))))
''', expected_ret=17)

    # Branch-constructed borrow closures merge the loan state at join.
    check_positive_dual("branch_borrow", '''(anl 1
  (module smoke.borrow_branch)
  (fn main (params) (ret u32) (effects alloc)
    (let b (const bool true))
    (let x (const u32 5))
    (let f (if b
             (closure (params) (ret u32) (effects) (captures (borrow x))
               (return (deref x)))
             (closure (params) (ret u32) (effects) (captures (borrow x))
               (return (deref x)))))
    (let r (call.fn f))
    (drop f)
    (set x (const u32 9))
    (return (add r x))))
''', expected_ret=14)

    # Function parameter source plus mixed Copy/move/borrow capture order.
    check_positive_dual("param_and_mixed_order", '''(anl 1
  (module smoke.borrow_mixed2)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let p (const u32 4))
    (let s (make S (field x (const u32 6))))
    (let k (const u32 5))
    (let f (closure (params (z u32)) (ret u32) (effects)
              (captures k (borrow p) (move s))
              (let old (get s x))
              (set s (make S (field x (add old z))))
              (return (add (deref p) (get s x)))))
    (let r1 (call.fn f (const u32 2)))
    (let r2 (call.fn f (const u32 1)))
    (drop f)
    (return (add k (add r1 r2)))))
''', expected_ret=30)

    # Non-Copy local struct borrowed for Copy field reads.
    check_positive_dual("struct_field_read", '''(anl 1
  (module smoke.borrow_field)
  (type struct S (field x u32) (field y u32))
  (fn read (params (s S)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow s))
              (return (add (get s x) (get s y)))))
    (let r (call.fn f))
    (drop f)
    (return r))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 10)) (field y (const u32 3))))
    (return (call read s))))
''', expected_ret=13)

    # Moving a borrow closure to another binding transfers the loan.
    check_positive_dual("move_binding_loan", '''(anl 1
  (module smoke.borrow_move_binding)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x))))
    (let g f)
    (let a (call.fn g))
    (drop g)
    (set x (const u32 7))
    (return (add a x))))
''', expected_ret=8)

    # Borrow closure stored in an aggregate; dropping the aggregate ends loan.
    check_positive_dual("aggregate_storage", '''(anl 1
  (module smoke.borrow_agg)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 4))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x))))
    (let h (make Holder (field f f)))
    (let a (call.fn (get h f)))
    (drop h)
    (set x (const u32 5))
    (return (add a x))))
''', expected_ret=9)

    # Synchronous pass of borrow closure to a function; loan ends at call.
    check_positive_dual("pass_to_function", '''(anl 1
  (module smoke.borrow_pass)
  (fn apply (params (f (closure (regions r) (params) (ret u32) (effects)
                               (captures (borrow r u32)))))
    (ret u32) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 6))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x))))
    (let r (call apply f))
    (set x (const u32 7))
    (return (add r x))))
''', expected_ret=13)

    # Loop-local borrow closure construction/drop and zero runtime regions.
    p, ll = check_positive_dual("loop_borrow", '''(anl 1
  (module smoke.borrow_loop)
  (fn main (params) (ret u32) (effects alloc)
    (let acc (const u32 0))
    (let i (const u32 0))
    (while (lt i (const u32 3))
      (do
        (let x i)
        (let f (closure (params) (ret u32) (effects) (captures (borrow x))
                  (return (deref x))))
        (set acc (add acc (call.fn f)))
        (drop f)
        (set i (add i (const u32 1)))))
    (return acc)))
''', expected_ret=3)
    for token in (b"region.open", b"region.close", b"borrow.shared",
                  b"borrow.mut", b"loan.end"):
        if token in ll:
            fail("loop_borrow: borrow capture lowered runtime region/loan op",
                 token)

    # Import rewrite: imported module constructs/calls a borrow closure.
    d = TMP / "import_case"
    d.mkdir(parents=True, exist_ok=True)
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.borrow_lib)
  (fn add_via (params (a u32)) (ret u32) (effects alloc)
    (let x (const u32 2))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x) (borrow a))
              (return (add (deref x) (deref a)))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', encoding="utf-8")
    main = write_case("import_main", "main.anl", '''(anl 1
  (module smoke.borrow_main)
  (import "lib.anl" (only add_via))
  (fn main (params) (ret u32) (effects alloc)
    (return (call add_via (const u32 5)))))
''')
    # rewrite import path relative to main file in same temp dir
    (TMP / "import_main" / "lib.anl").write_text(
        (d / "lib.anl").read_text(encoding="utf-8"), encoding="utf-8")
    ri = run([ANLANG, "run", main])
    if ri.returncode != 0 or ri.stdout != b"7\n" or ri.stderr:
        fail("import borrow closure interpreter mismatch", ri.stdout, ri.stderr)
    ll = TMP / "import_main.ll"
    rb = run([ANLANG, "emit-llvm", main, ll])
    if rb.returncode != 0 or not ll.exists():
        fail("import borrow closure emit-llvm failed", rb.stderr)
    exe = TMP / "import_main.bin"
    rb2 = run([ANLANG, "build", main, "-o", exe])
    if rb2.returncode != 0:
        fail("import borrow closure build failed", rb2.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    if rn.returncode != 7 or rn.stdout != b"" or rn.stderr:
        fail("import borrow closure native mismatch", f"rc={rn.returncode}",
             "stdout=" + repr(rn.stdout), "stderr=" + repr(rn.stderr))
    POS += 1

    # Lowered Core shape: canonical regions r0, capture.env borrow, ref binding.
    low = run([ANLANG, "lower", p])
    ltext = low.stdout.decode("utf-8", "replace")
    if low.returncode != 0 or low.stderr:
        fail("loop_borrow: lower failed", low.stderr)
    for needle in ("(regions r0)", "(capture.env (borrow r0 $x))",
                   "(x (ref r0 u32))"):
        if needle not in ltext:
            fail("loop_borrow: lowered Core missing borrow metadata",
                 needle, ltext)
    for needle in ("region.open", "region.close", "borrow.shared",
                   "borrow.mut", "loan.end"):
        if needle in ltext:
            fail("loop_borrow: lowered Core used runtime region/loan op",
                 needle)


def test_positive_core():
    global POS
    # Hand-written core positive from the documented S3a slice.
    src = '''(anlir 1
  (module smoke.borrow_core)
  (functions
    (fn main
      (params)
      (ret u32)
      (effects alloc)
      (locals
        (x u32)
        (f (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow r u32))))
        (a u32))
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (store $x %0)
          (let %1 (capture.env (borrow r $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2eborrow_core__0))
          (store $f %2)
          (let %3 (call.closure $f))
          (store $a %3)
          (closure.drop $f)
          (let %4 (copy $a))
          (drop $a)
          (drop $x)
          (return %4))))
    (fn anl_closure_smoke_2eborrow_core__0
      (regions r)
      (params (closure_env (capture-env (borrow r u32))))
      (ret u32)
      (effects)
      (locals (x (ref r u32)))
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (store $x %0)
          (let %1 (copy $x))
          (let %2 (copy (deref %1)))
          (return %2))))))
'''
    p = write_case("core_positive", "main.anlir", src)
    r = run([ANLANG, "check", p])
    if r.returncode != 0 or b"check ok" not in r.stdout or r.stderr:
        fail("core positive check failed", r.stdout, r.stderr)
    ri = run([ANLANG, "run", p])
    if ri.returncode != 0 or ri.stdout != b"7\n" or ri.stderr:
        fail("core positive interpreter mismatch", ri.stdout, ri.stderr)
    ll = TMP / "core_positive.ll"
    rb = run([ANLANG, "emit-llvm", p, ll])
    if rb.returncode != 0 or not ll.exists():
        fail("core positive emit-llvm failed", rb.stderr)
    exe = TMP / "core_positive.bin"
    rb2 = run([ANLANG, "build", p, "-o", exe])
    if rb2.returncode != 0:
        fail("core positive build failed", rb2.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    if rn.returncode != 7 or rn.stdout != b"" or rn.stderr:
        fail("core positive native mismatch", f"rc={rn.returncode}",
             "stdout=" + repr(rn.stdout), "stderr=" + repr(rn.stderr))
    POS += 1


def test_positive_handle_borrows():
    global POS
    # S3b-h: `.anl` `(borrow h)` on own/shared handle parameters lowers to a
    # payload `(ref r0 T)` lift binding (no runtime region/loan op).
    src_anl = '''(anl 1
  (module smoke.bpos_handle_anl)
  (fn use (params (h (own u32)) (s (shared u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects)
              (captures (borrow h) (borrow s))
              (return (add (deref h) (deref s)))))
    (let r (call.fn f))
    (drop f)
    (return r))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
'''
    p = write_case("pos_handle_anl", "main.anl", src_anl)
    rc = run([ANLANG, "check", p])
    if rc.returncode != 0 or b"check ok:" not in rc.stdout or rc.stderr:
        fail("handle_borrow_anl: check failed", rc.stdout, rc.stderr)
    low = run([ANLANG, "lower", p])
    if low.returncode != 0 or low.stderr:
        fail("handle_borrow_anl: lower failed", low.stderr)
    ltext = low.stdout.decode("utf-8", "replace")
    for needle in ("(capture.env (borrow r0 $h) (borrow r1 $s))",
                   "(captures (borrow r0 u32) (borrow r1 u32))",
                   "(h (ref r0 u32))", "(s (ref r1 u32))"):
        if needle not in ltext:
            fail("handle_borrow_anl: lowered metadata missing", needle, ltext)
    for token in ("region.open", "region.close", "borrow.shared",
                  "borrow.mut", "loan.end"):
        if token in ltext:
            fail("handle_borrow_anl: runtime region/loan op", token)
    ll = run([ANLANG, "emit-llvm", p])
    if ll.returncode != 0 or ll.stderr or not ll.stdout:
        fail("handle_borrow_anl: emit-llvm failed", ll.stderr)
    POS += 1

    # Core dual-backend positive: own and shared handle payload borrows,
    # repeated calls, payload consumption/release after closure drop.
    check_positive_dual("handle_borrow_core", '''(anlir 1
  (module smoke.bpos_handle_core)
  (functions
    (fn use_own
      (params (h (own u32)))
      (ret u32) (effects alloc)
      (locals (f (closure (regions r0) (params) (ret u32) (effects) (captures (borrow r0 u32)))) (r u32))
      (blocks
        (block @entry
          (let %0 (capture.env (borrow r0 $h)))
          (let %1 (closure.make %0 anl_closure_smoke_2ebpos_5fhandle_5fcore__0))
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
    (fn use_shared
      (params (h (shared u32)))
      (ret u32) (effects alloc)
      (locals (f (closure (regions r0) (params) (ret u32) (effects) (captures (borrow r0 u32)))) (r u32))
      (blocks
        (block @entry
          (let %0 (capture.env (borrow r0 $h)))
          (let %1 (closure.make %0 anl_closure_smoke_2ebpos_5fhandle_5fcore__0))
          (store $f %1)
          (let %2 (call.closure $f))
          (store $r %2)
          (closure.drop $f)
          (let %3 (move $h))
          (let %4 (shared.borrow !a frame %3))
          (let %5 (copy (deref %4)))
          (loan.end !a)
          (shared.drop %3)
          (let %6 (copy $r))
          (let %7 (arith wrap add u32 %5 %6))
          (return %7)
        )
      ))
    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (let %1 (own.new %0))
          (let %2 (call use_own %1))
          (let %3 (const u32 3))
          (let %4 (shared.new %3))
          (let %5 (call use_shared %4))
          (let %6 (arith wrap add u32 %2 %5))
          (return %6)
        )
      ))
    (fn anl_closure_smoke_2ebpos_5fhandle_5fcore__0
      (regions r0)
      (params (closure_env (capture-env (borrow r0 u32))))
      (ret u32) (effects)
      (locals (h (ref r0 u32)))
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (store $h %0)
          (let %1 (copy $h))
          (let %2 (copy (deref %1)))
          (return %2)
        )
      ))
  ))
''', expected_ret=8, filename="main.anlir")


def test_negative_borrows():
    global NEG, CMD_COUNT
    expect_reject("borrow_mut", '''(anl 1
  (module smoke.bneg_bm)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (return x)))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "borrow-mut closure capture x can only be used with deref, write or "
       "field projection in this version")

    expect_reject("unsafe_borrow", '''(anl 1
  (module smoke.bneg_unsafe)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (safety unsafe) (params) (ret u32) (effects)
              (captures (borrow x))
              (return (const u32 0))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', "E_UNSAFE_CONTEXT", "UNSAFE",
       "call to unsafe closure requires unsafe context")

    expect_reject("field_borrow_syntax", '''(anl 1
  (module smoke.bneg_field)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1))))
    (let f (closure (params) (ret u32) (effects)
              (captures (borrow (get s x)))
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "malformed closure capture")

    expect_reject("shared_borrow_mut_capture", '''(anl 1
  (module smoke.bneg_shared_bm)
  (fn use (params (h (shared u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (return (const u32 0))))
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE", "cannot mutably borrow shared handle")

    expect_reject("core_own_borrow_take_conflict", '''(anlir 1
  (module smoke.bneg_own_take)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (own.new %0))
          (let %2 (capture.env (borrow r0 (deref %1))))
          (let %3 (closure.make %2 anl_closure_smoke_2ebneg_5fown_5ftake__0))
          (let %4 (own.take %1))
          (closure.drop %3)
          (return %4)
        )
      ))
    (fn anl_closure_smoke_2ebneg_5fown_5ftake__0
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
''', "E_LOAN_CONFLICT", "V5",
       "handle cannot be consumed while its payload is borrowed",
       filename="main.anlir", core=True)

    expect_reject("mutate_set_borrow", '''(anl 1
  (module smoke.bneg_set)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (set x (const u32 2))
              (return (deref x))))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "cannot mutate shared borrow capture x")

    expect_reject("mutate_drop_borrow", '''(anl 1
  (module smoke.bneg_drop)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (drop x)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "cannot mutate shared borrow capture x")

    expect_reject("mutate_write_borrow", '''(anl 1
  (module smoke.bneg_write)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (write x (const u32 2))
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "cannot mutate shared borrow capture x")

    expect_reject("mutate_with_borrow_mut", '''(anl 1
  (module smoke.bneg_wbm)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (let r (with-borrow-mut x m (deref m)))
              (return r)))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "cannot mutate shared borrow capture x")

    expect_reject("mutate_deref_noncopy", '''(anl 1
  (module smoke.bneg_deref)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1))))
    (let f (closure (params) (ret S) (effects) (captures (borrow s))
              (return (deref s))))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "cannot mutate shared borrow capture s")

    expect_reject("source_set_while_borrowed", '''(anl 1
  (module smoke.bneg_srcset)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x))))
    (set x (const u32 2))
    (drop f)
    (return x)))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    expect_reject("source_drop_while_borrowed", '''(anl 1
  (module smoke.bneg_srcdrop)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x))))
    (drop x)
    (drop f)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    expect_reject("source_move_while_borrowed", '''(anl 1
  (module smoke.bneg_srcmove)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1))))
    (let f (closure (params) (ret u32) (effects) (captures (borrow s))
              (return (get s x))))
    (let t s)
    (drop t)
    (drop f)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    expect_reject("source_borrow_mut_while_borrowed", '''(anl 1
  (module smoke.bneg_srcbrm)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x))))
    (let m (with-borrow-mut x r (deref r)))
    (drop f)
    (return m)))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    expect_reject("return_borrow_closure", '''(anl 1
  (module smoke.bneg_escape)
  (fn make (params) (ret (closure (regions r) (params) (ret u32) (effects)
                                  (captures (borrow r u32))))
    (effects alloc)
    (let x (const u32 1))
    (return (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x)))))
  (fn main (params) (ret u32) (effects) (abort)))
''', "E_REGION_ESCAPE", "REGION", "closure escapes captured region r0")

    expect_reject("return_aggregate_borrow_closure", '''(anl 1
  (module smoke.bneg_agg_escape)
  (type struct Holder
    (field f (closure (regions r0) (params) (ret u32) (effects)
                      (captures (borrow r0 u32)))))
  (fn make (params) (ret Holder) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x))))
    (return (make Holder (field f f))))
  (fn main (params) (ret u32) (effects) (abort)))
''', "E_REGION_ESCAPE", "REGION", "closure escapes captured region r0")

    expect_reject("generic_borrow_closure", '''(anl 1
  (module smoke.bneg_generic)
  (fn use (type-params (T))
    (params (x T)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (const u32 0))))
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "generic closures are not supported in this version")

    expect_reject("trait_borrow_closure", '''(anl 1
  (module smoke.bneg_trait)
  (trait T (fn m (params (f (closure (regions r)
                                    (params u32) (ret u32) (effects)
                                    (captures (borrow r u32)))))
                       (ret u32) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "closure types are not allowed in trait signatures in this version")

    expect_reject("coro_body_borrow_closure", '''(anl 1
  (module smoke.bneg_coro)
  (coro c (params) (ret i64) (yield i64) (effects) (alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x))))
    (drop f)
    (yield (const i64 1))
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", "closure is not supported inside coro")

    expect_reject("export_c_borrow_closure", '''(anl 1
  (module smoke.bneg_export)
  (fn cb (params (f (closure (regions r) (params u32) (ret u32) (effects)
                                (captures (borrow r u32)))))
    (ret u32) (effects) (export c)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
       "closure type is not allowed in C ABI signatures")

    # Public .anh/anhi interface must reject borrow closure signatures.
    pub = write_case("neg_public_borrow", "main.anl", '''(anl 1
  (module smoke.bneg_public)
  (fn make (params)
    (ret (closure (regions r) (params) (ret u32) (effects)
                  (captures (borrow r u32))))
    (effects alloc abort)
    (abort))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
    for cmd in ("anh", "anhi"):
        r = run([ANLANG, cmd, pub])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if (r.returncode != 1 or "E_UNSUPPORTED [INTERFACE]" not in text or
                "closure types are not allowed in module interfaces in this version" not in text):
            fail(f"public interface {cmd} borrow closure rejection failed", text)
    NEG += 1

    # Core malformed/negative forms.
    expect_reject("core_capture_set_borrow", '''(anlir 1
  (module smoke.bneg_core_set)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow r $x)))
        (capture.set %1 0 %0)
        (return %0))))))
''', "E_TYPE_INVALID", "TYPE", "cannot mutate shared borrow capture",
       filename="main.anlir", core=True)

    expect_reject("core_borrow_mut_operand", '''(anlir 1
  (module smoke.bneg_core_bm)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow-mut r (field $x x))))
        (return %0))))))
''', "E_TYPE_INVALID", "TYPE",
       "capture.env requires a local place operand",
       filename="main.anlir", core=True)

    expect_reject("core_unknown_region", '''(anlir 1
  (module smoke.bneg_core_ureg)
  (functions
    (fn f (params (c (closure (regions r) (params) (ret u32) (effects)
                                   (captures (borrow q u32)))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNKNOWN_NAME", "NAME", "unknown region",
       filename="main.anlir", core=True)

    expect_reject("core_duplicate_region", '''(anlir 1
  (module smoke.bneg_core_dreg)
  (functions
    (fn f (params (c (closure (regions r r) (params) (ret u32) (effects)
                                     (captures (borrow r u32)))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_DUPLICATE_NAME", "NAME", "duplicate region r",
       filename="main.anlir", core=True)

    expect_reject("core_reserved_region", '''(anlir 1
  (module smoke.bneg_core_freg)
  (functions
    (fn f (params (c (closure (regions frame) (params) (ret u32) (effects)
                                         (captures (borrow frame u32)))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_TYPE_INVALID", "TYPE", "invalid region parameter name",
       filename="main.anlir", core=True)

    expect_reject("core_source_move_conflict", '''(anlir 1
  (module smoke.bneg_core_srcmove)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow r $x)))
        (let %2 (move $x))
        (return %0))))))
''', "E_LOAN_CONFLICT", "V5", "place conflicts with an active loan",
       filename="main.anlir", core=True)

    expect_reject("core_return_borrow_closure", '''(anlir 1
  (module smoke.bneg_core_ret)
  (functions
    (fn main (params)
      (ret (closure (regions r) (params) (ret u32) (effects)
                    (captures (borrow r u32))))
      (effects alloc)
      (locals (x u32))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (borrow r $x)))
        (let %2 (closure.make %1 anl_closure_smoke_2ebneg_core_ret__0))
        (return %2))))
    (fn anl_closure_smoke_2ebneg_core_ret__0
      (regions r)
      (params (e (capture-env (borrow r u32))))
      (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_REGION_ESCAPE", "REGION", "closure escapes captured region r",
       filename="main.anlir", core=True)

    expect_reject("core_capture_nonlocal_place", '''(anlir 1
  (module smoke.bneg_core_place)
  (types (type struct P (field x u32)))
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (p P))
      (blocks (block @entry
        (let %0 (const u32 1))
        (let %1 (capture.env (borrow r (field $p x))))
        (return %0))))))
''', "E_TYPE_INVALID", "TYPE", "capture.env requires a local place operand",
       filename="main.anlir", core=True)

    # Command matrix consistency for one borrow negative.
    p = write_case("neg_matrix_set", "main.anl", '''(anl 1
  (module smoke.bneg_matrix)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (set x (const u32 2))
              (return (deref x))))
    (drop f)
    (return (const u32 0))))
''')
    expected_re = (r"^E_TYPE_INVALID \[ANL\] at \d+:\d+: "
                   r"cannot mutate shared borrow capture x$")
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
    test_positive_borrows()
    test_positive_core()
    test_positive_handle_borrows()
    test_negative_borrows()
    test_no_closure_stability()
    print(f"closures borrow smoke ok ({POS} positives, {NEG} negatives, "
          f"{CORE_NEG} core negatives, {CMD_COUNT} command checks)")
    print("CLOSURES_BORROW_OK")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
