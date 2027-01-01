#!/usr/bin/env python3
"""S3b-f nested inner borrow-mut closure construction gate.

Covers constructing and using a nested `(borrow-mut x)` closure inside the
lift body of an outer `(borrow-mut x)` closure:

- primary construct/call/drop then outer source reuse, deterministic
  emit-llvm, no runtime region/loan instructions, no unjustified alias
  attributes, and lower metadata (`(capture.env (borrow-mut r0 (deref %0)))`);
- inner closure dropped by scope via a local aggregate, sequential inner
  closures, move to a local then drop, struct/enum aggregate storage, struct
  field source writes, outer multiple borrow-mut captures, closure parameter
  plus Copy capture mixes, triple nested inner closures, loop and
  cross-function synchronous pass, and import rewrite;
- stable rejections for returning an inner closure out of the outer lift body,
  aggregate return escape, use-after-drop/double-drop/use-after-move,
  unconsumed inner closure, source read/write/reborrow/move/drop conflicts
  while the inner closure is live, capturing the inner closure by an
  enclosing closure by move/borrow/value, storing it into an owned outer
  capture slot, constructing inner closures from non-borrow-mut captures or
  shared borrows/captures, shared borrow of an outer borrow-mut capture, and
  missing alloc on the outer closure;
- Core `.anlir` positive/negative cases, interpreter vs LLVM native line-by-
  line parity with ASan/LSan clean runs, deterministic emit-llvm SHA-256,
  no-closure IR/`.anh` byte stability, and gate wiring checks.

Prints CLOSURES_BORROW_MUT_INNER_OK and `closures borrow mut inner smoke ok`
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

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-borrow-mut-inner-", dir="/tmp"))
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


def test_positive_inner():
    p, ll = check_positive_dual("primary_inner_call_drop_reuse", '''(anl 1
  (module smoke.bin_primary)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects) (captures (borrow-mut x))
                        (write x (add (deref x) (const u32 4)))
                        (return (deref x))))
              (let a (call.fn g))
              (let b (call.fn g))
              (drop g)
              (write x (add (deref x) (const u32 1)))
              (return (add (deref x) (add a b)))))
    (let r (call.fn f))
    (drop f)
    (set x (const u32 100))
    (return (add r x))))
''', expected_ret=124)
    for token in (b"region.open", b"region.close", b"borrow.shared",
                  b"borrow.mut", b"loan.end"):
        if token in ll:
            fail("primary_inner_call_drop_reuse: lowered runtime region/loan op",
                 token)
    for token in (b"noalias", b"dereferenceable", b"nonnull"):
        if token in ll:
            fail("primary_inner_call_drop_reuse: unjustified alias attribute",
                 token)
    rl = run([ANLANG, "lower", p])
    if rl.returncode != 0 or rl.stderr:
        fail("primary_inner_call_drop_reuse: lower failed", rl.stderr)
    for needle in (b"(capture.env (borrow-mut r0 (deref %0)))",
                   b"(capture-env (borrow-mut r0 u32))"):
        if needle not in rl.stdout:
            fail("primary_inner_call_drop_reuse: lowered metadata missing",
                 needle)
    for token in (b"(reborrow.", b"region.open", b"region.close",
                  b"loan.end"):
        if token in rl.stdout:
            fail("primary_inner_call_drop_reuse: unexpected lowered loan op",
                 token)

    check_positive_dual("inner_scope_aggregate_drop", r'''(anl 1
  (module smoke.bin_scope)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (if (const bool true)
                (do
                  (let g (closure (params) (ret u32) (effects)
                            (captures (borrow-mut x))
                            (write x (add (deref x) (const u32 3)))
                            (return (deref x))))
                  (let h (make Holder (field f g)))
                  (let v (call.fn (get h f)))
                  (drop v))
                (do
                  (let z (const u32 0))
                  (drop z)))
              (write x (add (deref x) (const u32 1)))
              (return (deref x))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', expected_ret=5)

    check_positive_dual("sequential_inner_closures", '''(anl 1
  (module smoke.bin_seq)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g1 (closure (params) (ret u32) (effects)
                         (captures (borrow-mut x))
                         (write x (add (deref x) (const u32 1)))
                         (return (deref x))))
              (let a (call.fn g1))
              (drop g1)
              (let g2 (closure (params) (ret u32) (effects)
                         (captures (borrow-mut x))
                         (write x (add (deref x) (const u32 2)))
                         (return (deref x))))
              (let b (call.fn g2))
              (drop g2)
              (return (deref x))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', expected_ret=4)

    check_positive_dual("inner_move_local_drop_reuse", '''(anl 1
  (module smoke.bin_move)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (write x (add (deref x) (const u32 2)))
                        (return (deref x))))
              (let h g)
              (let a (call.fn h))
              (drop h)
              (write x (add (deref x) (const u32 1)))
              (return (deref x))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', expected_ret=4)

    check_positive_dual("inner_aggregate_struct", r'''(anl 1
  (module smoke.bin_agg_struct)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (write x (add (deref x) (const u32 4)))
                        (return (deref x))))
              (let h (make Holder (field f g)))
              (let a (call.fn (get h f)))
              (drop h)
              (return (deref x))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', expected_ret=5)

    check_positive_dual("inner_aggregate_enum", r'''(anl 1
  (module smoke.bin_agg_enum)
  (type enum E
    (variant a (field f (closure (regions r) (params) (ret u32) (effects)
                                 (captures (borrow-mut r u32)))))
    (variant b))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (write x (add (deref x) (const u32 4)))
                        (return (deref x))))
              (let e (make E a (field f g)))
              (let v (match e
                       (a f2) (do (let r (call.fn f2)) (drop f2) r)
                       (b) (const u32 0)))
              (write x (add (deref x) (const u32 1)))
              (return (add v (deref x)))))
    (let r (call.fn f))
    (drop f)
    (set x (const u32 100))
    (return (add r x))))
''', expected_ret=111)

    check_positive_dual("inner_struct_source_fields", r'''(anl 1
  (module smoke.bin_fields)
  (type struct S (field a u32) (field b u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field a (const u32 1)) (field b (const u32 2))))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut s))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut s))
                        (write s (make S (field a (add (get s a) (const u32 5)))
                                         (field b (get s b))))
                        (return (add (get s a) (get s b)))))
              (let v (call.fn g))
              (drop g)
              (return (add v (get s a)))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', expected_ret=14)

    check_positive_dual("inner_outer_two_captures", '''(anl 1
  (module smoke.bin_two)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 10))
    (let f (closure (params) (ret u32) (effects alloc)
              (captures (borrow-mut x) (borrow-mut y))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (write x (add (deref x) (const u32 2)))
                        (return (deref x))))
              (let v (call.fn g))
              (drop g)
              (write y (add (deref y) v))
              (return (add v (deref y)))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', expected_ret=16)

    check_positive_dual("inner_param_and_copy_mix", '''(anl 1
  (module smoke.bin_mix)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params (k u32)) (ret u32) (effects alloc)
              (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures k (borrow-mut x))
                        (write x (add (deref x) k))
                        (return (deref x))))
              (let v (call.fn g))
              (drop g)
              (return (add v k))))
    (let r (call.fn f (const u32 7)))
    (drop f)
    (return r)))
''', expected_ret=15)

    check_positive_dual("inner_triple_nested", '''(anl 1
  (module smoke.bin_triple)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects alloc)
                        (captures (borrow-mut x))
                        (let h (closure (params) (ret u32) (effects)
                                   (captures (borrow-mut x))
                                   (write x (add (deref x) (const u32 4)))
                                   (return (deref x))))
                        (let v (call.fn h))
                        (drop h)
                        (return v)))
              (let v (call.fn g))
              (drop g)
              (return v)))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', expected_ret=5)

    check_positive_dual("inner_loop", '''(anl 1
  (module smoke.bin_loop)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 0))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (for i (const u32 0) (const u32 3) (do
                (let g (closure (params) (ret u32) (effects)
                          (captures (borrow-mut x))
                          (write x (add (deref x) (const u32 2)))
                          (return (deref x))))
                (let t (call.fn g))
                (drop t)
                (drop g)))
              (return (deref x))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', expected_ret=6)

    check_positive_dual("inner_cross_function_pass", '''(anl 1
  (module smoke.bin_pass)
  (fn consume (params (g (closure (regions r) (params) (ret u32) (effects)
                                  (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let v (call.fn g))
    (drop g)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (write x (add (deref x) (const u32 4)))
                        (return (deref x))))
              (let v (call consume g))
              (write x (add (deref x) (const u32 1)))
              (return (add v (deref x)))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', expected_ret=11)


def test_positive_import():
    global POS
    d = TMP / "import_inner"
    d.mkdir(parents=True, exist_ok=True)
    lib_src = r'''(anl 1
  (module smoke.bin_lib)
  (fn bump (params (x u32)) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (write x (add (deref x) (const u32 3)))
                        (return (deref x))))
              (let v (call.fn g))
              (drop g)
              (write x (add (deref x) (const u32 2)))
              (return (add v (deref x)))))
    (let r (call.fn f))
    (drop f)
    (return (add r x))))
'''
    (d / "lib.anl").write_text(lib_src, encoding="utf-8")
    main = d / "main.anl"
    main.write_text(r'''(anl 1
  (module smoke.bin_main)
  (import "lib.anl" (only bump))
  (fn main (params) (ret u32) (effects alloc)
    (return (call bump (const u32 1)))))
''', encoding="utf-8")
    ri = run([ANLANG, "run", main])
    if ri.returncode != 0 or ri.stdout != b"16\n" or ri.stderr:
        fail("import inner closure interpreter mismatch", ri.stdout, ri.stderr)
    exe = TMP / "import_inner.bin"
    rb = run([ANLANG, "build", main, "-o", exe])
    if rb.returncode != 0 or not exe.exists():
        fail("import inner closure build failed", rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    if rn.returncode != 16 or rn.stdout != b"" or rn.stderr:
        fail("import inner closure native mismatch",
             f"rc={rn.returncode}", "stdout=" + repr(rn.stdout),
             "stderr=" + repr(rn.stderr))
    POS += 1


CORE_POSITIVE = r'''(anlir 1
  (module smoke.bin_core_pos)
  (functions
    (fn main
      (params)
      (ret u32)
      (effects alloc)
      (locals
        (x u32)
        (f (closure (regions r0) (params) (ret u32) (effects alloc) (captures (borrow-mut r0 u32))))
        (r u32)
      )
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (store $x %0)
          (let %1 (capture.env (borrow-mut r0 $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2ebin_core_pos__0))
          (store $f %2)
          (let %3 (call.closure $f))
          (store $r %3)
          (closure.drop $f)
          (let %4 (copy $r))
          (let %5 (copy $x))
          (let %6 (arith wrap add u32 %4 %5))
          (drop $r)
          (drop $x)
          (return %6)
        )
      ))
    (fn anl_closure_smoke_2ebin_core_pos__0
      (regions r0)
      (params (closure_env (capture-env (borrow-mut r0 u32))))
      (ret u32)
      (effects alloc)
      (locals
        (g (closure (regions r0) (params) (ret u32) (effects) (captures (borrow-mut r0 u32))))
        (a u32)
      )
      (blocks
        (block @entry
          (let %0 (capture.get $closure_env 0))
          (let %1 (capture.env (borrow-mut r0 (deref %0))))
          (let %2 (closure.make %1 anl_closure_smoke_2ebin_core_pos__1))
          (store $g %2)
          (let %3 (call.closure $g))
          (store $a %3)
          (closure.drop $g)
          (let %4 (copy (deref %0)))
          (let %5 (const u32 1))
          (let %6 (arith wrap add u32 %4 %5))
          (store (deref %0) %6)
          (let %7 (const unit))
          (let %8 (copy (deref %0)))
          (drop $a)
          (return %8)
        )
      ))
    (fn anl_closure_smoke_2ebin_core_pos__1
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


CORE_RETURN_ESCAPE = r'''(anlir 1
  (module smoke.bin_core_bad_escape)
  (functions
    (fn outer
      (regions r0)
      (params (e (capture-env (borrow-mut r0 u32))))
      (ret (closure (regions r1) (params) (ret u32) (effects)
                    (captures (borrow-mut r1 u32))))
      (effects alloc)
      (locals
        (g (closure (regions r1) (params) (ret u32) (effects)
                    (captures (borrow-mut r1 u32)))))
      (blocks (block @entry
        (let %0 (capture.get $e 0))
        (let %1 (capture.env (borrow-mut r1 (deref %0))))
        (let %2 (closure.make %1 anl_closure_smoke_2ebin_core_bad_escape__0))
        (store $g %2)
        (let %3 (move $g))
        (return %3))))
    (fn anl_closure_smoke_2ebin_core_bad_escape__0
      (regions r1)
      (params (e (capture-env (borrow-mut r1 u32))))
      (ret u32) (effects)
      (blocks (block @entry
        (let %0 (capture.get $e 0))
        (let %1 (copy (deref %0)))
        (return %1))))
    (fn main (params) (ret u32) (effects alloc)
      (blocks (block @entry
        (let %0 (const u32 1))
        (return %0))))))
'''


CORE_SHARED_REF_CAPTURE = r'''(anlir 1
  (module smoke.bin_core_shared_ref)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (y u32))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $y %0)
        (let %1 (borrow.shared !l frame $y))
        (let %2 (capture.env (borrow-mut s (deref %1))))
        (return %0))))))
'''


CORE_MISSING_ALLOC = r'''(anlir 1
  (module smoke.bin_core_missing_alloc)
  (functions
    (fn outer
      (regions r0)
      (params (e (capture-env (borrow-mut r0 u32))))
      (ret u32) (effects)
      (locals
        (g (closure (regions r0) (params) (ret u32) (effects)
                    (captures (borrow-mut r0 u32)))))
      (blocks (block @entry
        (let %0 (capture.get $e 0))
        (let %1 (capture.env (borrow-mut r0 (deref %0))))
        (let %2 (closure.make %1 anl_closure_smoke_2ebin_core_missing_alloc__0))
        (store $g %2)
        (closure.drop $g)
        (let %3 (const u32 0))
        (return %3))))
    (fn anl_closure_smoke_2ebin_core_missing_alloc__0
      (regions r0)
      (params (e (capture-env (borrow-mut r0 u32))))
      (ret u32) (effects)
      (blocks (block @entry
        (let %0 (capture.get $e 0))
        (let %1 (copy (deref %0)))
        (return %1))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
'''


def test_positive_core():
    p, ll = check_positive_dual("core_inner_positive", CORE_POSITIVE,
                                expected_ret=12, filename="main.anlir")
    for token in (b"noalias", b"dereferenceable", b"nonnull"):
        if token in ll:
            fail("core_inner_positive: unjustified alias attribute", token)
    rl = run([ANLANG, "lower", p])
    for token in (b"region.open", b"region.close", b"loan.end"):
        if token in rl.stdout:
            fail("core_inner_positive: unexpected runtime loan op", token)


def test_negative_inner():
    global NEG, CMD_COUNT
    nested_msg = ("nested closure captures of borrow-mut closures are not "
                  "supported in this version")

    expect_reject("inner_return_escape", '''(anl 1
  (module smoke.bin_neg_escape)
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

    expect_reject("inner_aggregate_return_escape", r'''(anl 1
  (module smoke.bin_neg_agg_escape)
  (type struct Holder
    (field f (closure (regions r) (params) (ret u32) (effects)
                      (captures (borrow-mut r u32)))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (return (make Holder (field f g)))))
    (drop f)
    (return (const u32 0))))
''', "E_REGION_ESCAPE", "REGION", "closure escapes captured region r")

    expect_reject("inner_use_after_drop", '''(anl 1
  (module smoke.bin_neg_uad)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (drop g)
              (let v (call.fn g))
              (return v)))
    (drop f)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("inner_double_drop", '''(anl 1
  (module smoke.bin_neg_dd)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (drop g)
              (drop g)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("inner_use_after_move", '''(anl 1
  (module smoke.bin_neg_uam)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (let h g)
              (drop h)
              (drop g)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("inner_unconsumed", '''(anl 1
  (module smoke.bin_neg_unconsumed)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (let v (call.fn g))
              (return v)))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', "E_UNCONSUMED_VALUE", "V4",
       "owned local is not consumed before return")

    expect_reject("inner_conflict_read", '''(anl 1
  (module smoke.bin_neg_read)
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

    expect_reject("inner_conflict_write", '''(anl 1
  (module smoke.bin_neg_write)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (write x (const u32 2))
              (drop g)
              (return (deref x))))
    (drop f)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "V5", "place conflicts with an active loan")

    expect_reject("inner_conflict_reborrow_mut", '''(anl 1
  (module smoke.bin_neg_reborrow_mut)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (with-borrow-mut x b
                (write b (const u32 9)))
              (drop g)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "V5", "new loan conflicts with an active loan")

    expect_reject("inner_conflict_reborrow_shared", '''(anl 1
  (module smoke.bin_neg_reborrow_shared)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (let r (with-borrow x b (deref b)))
              (drop g)
              (return r)))
    (drop f)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "V5", "new loan conflicts with an active loan")

    expect_reject("inner_conflict_move_value", '''(anl 1
  (module smoke.bin_neg_move)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (let y x)
              (drop g)
              (return y)))
    (drop f)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    expect_reject("inner_conflict_drop_source", '''(anl 1
  (module smoke.bin_neg_drop_src)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (drop x)
              (drop g)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "ANL", "place conflicts with an active loan")

    expect_reject("inner_capture_by_outer_move", '''(anl 1
  (module smoke.bin_neg_cap_move)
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

    expect_reject("inner_capture_by_outer_borrow", '''(anl 1
  (module smoke.bin_neg_cap_borrow)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut x))
                        (return (deref x))))
              (let h (closure (params) (ret u32) (effects) (captures (borrow g))
                        (return (const u32 0))))
              (drop h)
              (drop g)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", nested_msg)

    expect_reject("inner_capture_by_outer_value", '''(anl 1
  (module smoke.bin_neg_cap_value)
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
''', "E_UNSUPPORTED", "TYPE", nested_msg)

    expect_reject("inner_store_into_owned_capture_set", '''(anl 1
  (module smoke.bin_neg_set_escape)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let y (const u32 2))
    (let s (closure (params) (ret u32) (effects) (captures (borrow-mut y))
              (return (deref y))))
    (let f (closure (params) (ret u32) (effects alloc)
              (captures (borrow-mut x) (move s))
              (let g (closure (params) (ret u32) (effects) (captures (borrow-mut x))
                        (write x (add (deref x) (const u32 7)))
                        (return (deref x))))
              (set s g)
              (return (const u32 0))))
    (let a (call.fn f))
    (drop f)
    (return a)))
''', "E_UNSUPPORTED", "TYPE", nested_msg)

    expect_reject("inner_from_copy_outer_capture", '''(anl 1
  (module smoke.bin_neg_from_copy)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures x)
              (let g (closure (params) (ret u32) (effects) (captures (borrow-mut x))
                        (return (deref x))))
              (drop g)
              (return x)))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", nested_msg)

    expect_reject("inner_from_shared_outer_capture", '''(anl 1
  (module smoke.bin_neg_from_shared)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow x))
              (let g (closure (params) (ret u32) (effects) (captures (borrow-mut x))
                        (return (deref x))))
              (drop g)
              (return (deref x))))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", nested_msg)

    expect_reject("inner_from_move_outer_capture", '''(anl 1
  (module smoke.bin_neg_from_move)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (move x))
              (let g (closure (params) (ret u32) (effects) (captures (borrow-mut x))
                        (return (deref x))))
              (drop g)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", nested_msg)

    expect_reject("inner_from_outer_param", '''(anl 1
  (module smoke.bin_neg_from_param)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params (p u32)) (ret u32) (effects alloc)
              (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects)
                        (captures (borrow-mut p))
                        (return p)))
              (drop g)
              (return p)))
    (let r (call.fn f (const u32 1)))
    (drop f)
    (return r)))
''', "E_UNSUPPORTED", "TYPE", nested_msg)

    expect_reject("inner_shared_capture_of_outer_bm", '''(anl 1
  (module smoke.bin_neg_shared_bm)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects alloc) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects) (captures (borrow x))
                        (return (deref x))))
              (drop g)
              (return (deref x))))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", nested_msg)

    expect_reject("inner_missing_alloc", '''(anl 1
  (module smoke.bin_neg_alloc)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (let g (closure (params) (ret u32) (effects) (captures (borrow-mut x))
                        (return (deref x))))
              (drop g)
              (return (deref x))))
    (drop f)
    (return (const u32 0))))
''', "E_EFFECT_MISMATCH", "V11", "closure construction requires alloc")

    # Core negatives.
    core_conflict = CORE_POSITIVE.replace(
        "          (store $a %3)\n          (closure.drop $g)\n",
        "          (store $a %3)\n          (let %99 (copy (deref %0)))\n"
        "          (closure.drop $g)\n", 1)
    expect_reject("core_inner_source_conflict", core_conflict,
                  "E_LOAN_CONFLICT", "V5",
                  "place conflicts with an active loan",
                  filename="main.anlir", core=True)

    core_dd = CORE_POSITIVE.replace(
        "          (closure.drop $g)\n",
        "          (closure.drop $g)\n          (closure.drop $g)\n", 1)
    expect_reject("core_inner_double_drop", core_dd,
                  "E_INIT_READ", "V1", "use of moved local",
                  filename="main.anlir", core=True)

    expect_reject("core_inner_return_escape", CORE_RETURN_ESCAPE,
                  "E_REGION_ESCAPE", "REGION",
                  "closure escapes captured region r1",
                  filename="main.anlir", core=True)

    expect_reject("core_inner_shared_ref_capture", CORE_SHARED_REF_CAPTURE,
                  "E_TYPE_INVALID", "TYPE",
                  "cannot mutate through an immutable reference",
                  filename="main.anlir", core=True)

    expect_reject("core_inner_missing_alloc", CORE_MISSING_ALLOC,
                  "E_EFFECT_MISMATCH", "V11",
                  "closure construction requires alloc",
                  filename="main.anlir", core=True)

    # Command matrix consistency for the new nested rejection.
    p = write_case("neg_matrix", "main.anl", '''(anl 1
  (module smoke.bin_neg_matrix)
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


def test_wiring():
    global WIRING
    checks = [
        ("Makefile target", ROOT / "Makefile",
         ("closures-borrow-mut-inner-test:",
          "tests/closures_borrow_mut_inner_smoke.py")),
        ("CI workflow", ROOT / ".github" / "workflows" / "ci.yml",
         ("make closures-borrow-mut-inner-test",)),
        ("check_sync", ROOT / "scripts" / "check_sync.py",
         ("closures-borrow-mut-inner-test",
          "tests/closures_borrow_mut_inner_smoke.py",
          "CLOSURES_BORROW_MUT_INNER_OK")),
        ("docs_drift", ROOT / "tests" / "docs_drift_smoke.py",
         ("closures-borrow-mut-inner-test",
          "tests/closures_borrow_mut_inner_smoke.py",
          "CLOSURES_BORROW_MUT_INNER_OK")),
        ("AI_TOOLING", ROOT / "docs" / "AI_TOOLING.md",
         ("make closures-borrow-mut-inner-test",
          "tests/closures_borrow_mut_inner_smoke.py",
          "CLOSURES_BORROW_MUT_INNER_OK")),
        ("CLOSURES", ROOT / "docs" / "CLOSURES.md",
         ("make closures-borrow-mut-inner-test",
          "tests/closures_borrow_mut_inner_smoke.py",
          "CLOSURES_BORROW_MUT_INNER_OK",
          "S3b-f")),
        ("LANGUAGE_COMPLETION", ROOT / "docs" / "LANGUAGE_COMPLETION.md",
         ("make closures-borrow-mut-inner-test",
          "tests/closures_borrow_mut_inner_smoke.py",
          "CLOSURES_BORROW_MUT_INNER_OK",
          "S3b-f")),
        ("CHANGELOG", ROOT / "CHANGELOG.md",
         ("closures-borrow-mut-inner-test",)),
        ("anlang-dev skill", ROOT / ".claude" / "skills" / "anlang-dev" /
         "SKILL.md", ("closures-borrow-mut-inner-test",)),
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
    test_positive_inner()
    test_positive_import()
    test_positive_core()
    test_negative_inner()
    test_no_closure_stability()
    test_wiring()
    print(f"closures borrow mut inner smoke ok ({POS} positives, {NEG} "
          f"negatives, {CORE_NEG} core negatives, {CMD_COUNT} command checks, "
          f"{WIRING} wiring checks)")
    print("CLOSURES_BORROW_MUT_INNER_OK")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
