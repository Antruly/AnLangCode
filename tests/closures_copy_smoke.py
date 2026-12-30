#!/usr/bin/env python3
"""S1 Copy-capture closure vertical-slice gate.

Covers:
- zero-capture closures normalized to static (fn ...) values and interop with fnref;
- Copy captures (0/1/N, mixed types, snapshot semantics), repeated borrowed calls,
  passing/returning/aggregate/control-flow escape inside the module, explicit drop,
  effect propagation (alloc on construction, closure body effects at call sites);
- negatives: malformed/lacking captures, unknown/duplicate captures, non-Copy bare
  capture, unsupported borrow/borrow-mut, unsafe/regional/generic/trait/coro/
  export C/public interface closure forms, missing alloc, unconsumed closure,
  linear drop of no-capture closure, Copy violation, capture mutation/drop, call
  effect/type errors, malformed Core closure types/instructions and capture.set;
- interpreter vs LLVM native line-by-line output parity with ASan/LSan clean runs,
  deterministic emit-llvm SHA-256, no-closure IR/.anh byte stability and import
  rewriting of closure expressions/types.
Prints CLOSURES_COPY_OK and `closures copy smoke ok` on success.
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

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-copy-"))
POS = 0
NEG = 0
CORE_NEG = 0
DOC = 0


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
                "ASAN_OPTIONS", "UBSAN_OPTIONS"):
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
    # rejections must not emit IR or binaries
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
    return p, h1


def test_positive_closures():
    global POS
    # zero-capture closure normalized to fn, Copy and interoperable with fnref
    p0 = write_case("pos_zero", "main.anl", '''(anl 1
  (module smoke.copy_zero)
  (fn inc (params (x u32)) (ret u32) (effects)
    (return (add x (const u32 1))))
  (fn apply (params (f (fn (params u32) (ret u32) (effects))) (x u32))
    (ret u32) (effects)
    (return (call.fn f x)))
  (fn main (params) (ret u32) (effects)
    (let c (closure (params (x u32)) (ret u32) (effects)
              (captures)
              (return (add x (const u32 2)))))
    (let d c)
    (let e c)
    (let a (call.fn d (const u32 3)))
    (let b (call.fn e (const u32 4)))
    (let z (call apply (fnref inc) a))
    (return (add (add z b) (call.fn (fnref inc) (const u32 0))))))
''')
    r = run([ANLANG, "check", p0])
    if r.returncode != 0 or b"check ok:" not in r.stdout:
        fail("zero closure check failed", r.stdout, r.stderr)
    ri = run([ANLANG, "run", p0])
    if ri.returncode != 0 or ri.stdout != b"13\n":
        fail("zero closure interpreter failed", ri.stdout, ri.stderr)
    exe = TMP / "pos_zero.bin"
    rb = run([ANLANG, "build", p0, "-o", exe])
    if rb.returncode != 0:
        fail("zero closure native build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rn.returncode != 13 or rn.stdout != b"" or b"Sanitizer" in rn.stderr:
        fail("zero closure native mismatch", rn.stdout, rn.stderr)
    zl1 = run([ANLANG, "emit-llvm", p0])
    zl2 = run([ANLANG, "emit-llvm", p0])
    if (zl1.returncode != 0 or zl2.returncode != 0 or zl1.stderr or zl2.stderr or
            not zl1.stdout or zl1.stdout != zl2.stdout or
            hashlib.sha256(zl1.stdout).hexdigest() !=
            hashlib.sha256(zl2.stdout).hexdigest()):
        fail("zero closure emit-llvm determinism failed", zl1.stderr, zl2.stderr)
    POS += 1

    # 1 copy capture + repeated calls + snapshot + drop
    check_positive_dual("single_capture_repeat", '''(anl 1
  (module smoke.copy_single)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params (y u32)) (ret u32) (effects) (captures x)
              (return (add x y))))
    (set x (const u32 99))
    (let a (call.fn f (const u32 7)))
    (let b (call.fn f (const u32 3)))
    (drop f)
    (return (add a b))))
''', expected_ret=20)

    # N mixed captures, deterministic layout
    check_positive_dual("multi_capture", '''(anl 1
  (module smoke.copy_multi)
  (fn main (params) (ret u32) (effects alloc io)
    (let a (const u32 10))
    (let s "ab")
    (let b (const u64 20))
    (let f (closure (params (x u32)) (ret u32) (effects io)
              (captures a s b)
              (let n (str.len s))
              (println s)
              (let ub (cast wrap u32 b))
              (return (add (add a x) ub))))
    (let r (call.fn f (const u32 1)))
    (drop f)
    (return r)))
''', expected_stdout=b"ab\n", expected_ret=31)

    # pass/return/aggregate/control flow escape inside module
    check_positive_dual("pass_return_aggregate_if", '''(anl 1
  (module smoke.copy_escape)
  (type struct Holder
    (field f (closure (params u32) (ret u32) (effects)
                      (captures (copy u32))))
    (field tag u32))
  (fn invoke (params (f (closure (params u32) (ret u32) (effects)
                                  (captures (copy u32))))
                     (x u32))
    (ret u32) (effects)
    (let r (call.fn f x))
    (drop f)
    (return r))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let b (const bool true))
    (let g (if b
             (closure (params (y u32)) (ret u32) (effects) (captures x)
               (return (add x y)))
             (closure (params (y u32)) (ret u32) (effects) (captures x)
               (return (mul x y)))))
    (let h (make Holder (field f g) (field tag (const u32 9))))
    (let r (call invoke (closure (params (z u32)) (ret u32) (effects)
                          (captures x)
                          (return (add x z)))
                        (const u32 4)))
    (let q (call.fn (get h f) (get h tag)))
    (drop h)
    (return (add r q))))
''', expected_ret=23)

    # import rewriting of closure expr/type/body calls
    imp = TMP / "pos_import"
    imp.mkdir(parents=True, exist_ok=True)
    (imp / "lib.anl").write_text('''(anl 1
  (module smoke.copy_implib)
  (fn plus (private) (params (a u32) (b u32)) (ret u32) (effects)
    (return (add a b)))
  (fn make
    (params (k u32))
    (ret (closure (params u32) (ret u32) (effects) (captures (copy u32))))
    (effects alloc)
    (return
      (closure (params (y u32)) (ret u32) (effects) (captures k)
        (return (call plus k y))))))
''', encoding="utf-8")
    imp_main = imp / "main.anl"
    imp_main.write_text('''(anl 1
  (module smoke.copy_impmain)
  (import "lib.anl" (only make))
  (fn main (params) (ret u32) (effects alloc)
    (let f (call make (const u32 10)))
    (let r (call.fn f (const u32 5)))
    (drop f)
    (return r)))
''', encoding="utf-8")
    ri = run([ANLANG, "run", imp_main])
    if ri.returncode != 0 or ri.stdout != b"15\n" or ri.stderr:
        fail("import closure interpreter failed", ri.stdout, ri.stderr)
    exe = TMP / "pos_import.bin"
    rb = run([ANLANG, "build", imp_main, "-o", exe])
    if rb.returncode != 0 or rb.stderr:
        fail("import closure build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rn.returncode != 15 or rn.stdout or b"Sanitizer" in rn.stderr:
        fail("import closure native mismatch", rn.stdout, rn.stderr)
    POS += 1

    # Core .anlir positive
    check_positive_dual("core_anlir_positive", '''(anlir 1
  (module smoke.copy_core)
  (functions
    (fn main
      (params)
      (ret u32)
      (effects alloc)
      (locals
        (x u32)
        (f (closure (params u32) (ret u32) (effects) (captures (copy u32)))))
      (blocks
        (block @entry
          (let %0 (const u32 5))
          (store $x %0)
          (let %1 (capture.env (copy $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2ecopy_2ecore__0))
          (store $f %2)
          (let %3 (const u32 7))
          (let %4 (call.closure $f %3))
          (closure.drop $f)
          (return %4))))
    (fn anl_closure_smoke_2ecopy_2ecore__0
      (params (env (capture-env (copy u32))) (y u32))
      (ret u32)
      (effects)
      (locals (c u32))
      (blocks
        (block @entry
          (let %0 (capture.get $env 0))
          (store $c %0)
          (let %1 (copy $c))
          (let %2 (copy $y))
          (let %3 (arith wrap add u32 %1 %2))
          (drop $c)
          (drop $y)
          (return %3))))))
''', expected_ret=12, filename="main.anlir")


def test_negative_closures():
    global NEG
    expect_reject("missing_captures", '''(anl 1
  (module smoke.copy_neg_nocap)
  (fn main (params) (ret u32) (effects)
    (let x (const u32 5))
    (let f (closure (params (y u32)) (ret u32) (effects)
              (return (add x y))))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL",
       "malformed closure: expected params, ret, effects and captures")

    expect_reject("unknown_capture", '''(anl 1
  (module smoke.copy_neg_unknown)
  (fn main (params) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures z)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown closure capture z")

    expect_reject("duplicate_capture", '''(anl 1
  (module smoke.copy_neg_dup)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params) (ret u32) (effects) (captures x x)
              (return x)))
    (drop f)
    (return (const u32 0))))
''', "E_DUPLICATE_NAME", "NAME", "duplicate closure capture x")

    expect_reject("non_copy_capture", '''(anl 1
  (module smoke.copy_neg_noncopy)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 5))))
    (let f (closure (params) (ret u32) (effects) (captures s)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL",
       "non-Copy capture requires explicit (move NAME), (borrow NAME) or "
       "(borrow-mut NAME)")

    for label, mode, code, rule, msg in (
            ("borrow_mut", "(borrow-mut x)", "E_UNSUPPORTED", "TYPE",
             "borrow-mut closure capture x can only be used with deref, "
             "write or field projection in this version"),
            ("borrow_malformed", "(borrow)", "E_TYPE_INVALID", "ANL",
             "malformed closure capture")):
        expect_reject("capture_" + label, f'''(anl 1
  (module smoke.copy_neg_{label})
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params) (ret u32) (effects) (captures {mode})
              (return x)))
    (drop f)
    (return (const u32 0))))
''', code, rule, msg)

    expect_reject("unsafe_closure", '''(anl 1
  (module smoke.copy_neg_unsafe)
  (fn main (params) (ret u32) (effects)
    (let f (closure (safety unsafe) (params) (ret u32) (effects) (captures)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "unsafe closures without captures are not supported in this version")

    expect_reject("missing_alloc", '''(anl 1
  (module smoke.copy_neg_alloc)
  (fn main (params) (ret u32) (effects)
    (let x (const u32 5))
    (let f (closure (params (y u32)) (ret u32) (effects) (captures x)
              (return (add x y))))
    (drop f)
    (return (const u32 0))))
''', "E_EFFECT_MISMATCH", "V11", "closure construction requires alloc")

    expect_reject("body_effect", '''(anl 1
  (module smoke.copy_neg_body_effect)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params) (ret u32) (effects) (captures x)
              (println "hi")
              (return x)))
    (drop f)
    (return (const u32 0))))
''', "E_EFFECT_MISMATCH", "V11",
       "operation effect is not allowed by function declaration")

    expect_reject("call_effect", '''(anl 1
  (module smoke.copy_neg_call_effect)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params) (ret u32) (effects io) (captures x)
              (println "hi")
              (return x)))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', "E_EFFECT_MISMATCH", "V11", "indirect call requires effect io")

    expect_reject("unconsumed", '''(anl 1
  (module smoke.copy_neg_unconsumed)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params) (ret u32) (effects) (captures x)
              (return x)))
    (return (const u32 0))))
''', "E_UNCONSUMED_VALUE", "V4",
       "owned local is not consumed before return")

    expect_reject("drop_no_capture", '''(anl 1
  (module smoke.copy_neg_drop0)
  (fn main (params) (ret u32) (effects)
    (let f (closure (params) (ret u32) (effects) (captures)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_LINEAR_DROP", "V4", "value cannot be dropped")

    expect_reject("mutate_capture", '''(anl 1
  (module smoke.copy_neg_mut)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures x)
              (set x (const u32 2))
              (return x)))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "cannot mutate copy capture x")

    expect_reject("drop_capture", '''(anl 1
  (module smoke.copy_neg_dropcap)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures x)
              (drop x)
              (return x)))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "cannot mutate copy capture x")

    expect_reject("arg_mismatch", '''(anl 1
  (module smoke.copy_neg_arg)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params (y u32)) (ret u32) (effects) (captures x)
              (return (add x y))))
    (let r (call.fn f (const u64 2)))
    (drop f)
    (return r)))
''', "E_TYPE_MISMATCH", "ANL", "call.fn argument type mismatch")

    expect_reject("return_mismatch", '''(anl 1
  (module smoke.copy_neg_ret)
  (fn make (params) (ret (closure (params u32) (ret u32) (effects)
                                  (captures (copy u32))))
    (effects)
    (return (closure (params (x u32)) (ret u32) (effects) (captures)
              (return x))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "ANL", "return type mismatch")

    expect_reject("closure_type_mismatch_call", '''(anl 1
  (module smoke.copy_neg_sig)
  (fn use (params (f (closure (params u32) (ret u32) (effects alloc)
                              (captures (copy u32)))))
    (ret u32) (effects)
    (let r (call.fn f (const u32 1)))
    (drop f)
    (return r))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params (y u32)) (ret u32) (effects) (captures x)
              (return (add x y))))
    (let r (call use f))
    (return r)))
''', "E_TYPE_MISMATCH", "ANL", "call argument type mismatch")

    expect_reject("export_c", '''(anl 1
  (module smoke.copy_neg_export)
  (fn cb (params (f (closure (params u32) (ret u32) (effects)
                              (captures (copy u32)))))
    (ret u32) (effects) (export c)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
       "closure type is not allowed in C ABI signatures")

    expect_reject("trait_signature", '''(anl 1
  (module smoke.copy_neg_trait)
  (trait T (fn m (params (f (closure (params u32) (ret u32) (effects)
                                      (captures (copy u32)))))
                       (ret u32) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "closure types are not allowed in trait signatures in this version")

    expect_reject("coro_slot", '''(anl 1
  (module smoke.copy_neg_coro_slot)
  (coro c (params (f (closure (params u32) (ret u32) (effects)
                               (captures (copy u32)))))
          (ret i64) (yield i64) (effects)
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "closure values are not supported in coroutine slots in this version")

    expect_reject("coro_body", '''(anl 1
  (module smoke.copy_neg_coro_body)
  (coro c (params) (ret i64) (yield i64) (effects) (alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures x) (return x)))
    (drop f)
    (yield (const i64 1))
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", "closure is not supported inside coro")

    expect_reject("generic_closure_type", '''(anl 1
  (module smoke.copy_neg_generic)
  (fn use (type-params (T))
    (params (f (closure (params u32) (ret u32) (effects)
                        (captures (copy u32)))))
    (ret u32) (effects)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "generic closures are not supported in this version")

    expect_reject("core_malformed_type", '''(anlir 1
  (module smoke.copy_neg_core_type)
  (functions
    (fn main
      (params (f (closure (params u32) (ret u32) (effects))))
      (ret u32)
      (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_TYPE_INVALID", "TYPE", "malformed closure type", filename="main.anlir",
       core=True)

    expect_reject("core_unknown_instruction", '''(anlir 1
  (module smoke.copy_neg_core_instr)
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (closure (params) (ret u32) (effects) (captures)))
        (return %0))))))
''', "FORMAT", "SYNTAX", "unknown instruction", filename="main.anlir",
       core=True)

    expect_reject("core_copy_closure", '''(anlir 1
  (module smoke.copy_neg_core_copy)
  (functions
    (fn main
      (params)
      (ret u32)
      (effects alloc)
      (locals
        (x u32)
        (f (closure (params) (ret u32) (effects) (captures (copy u32)))))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (store $x %0)
          (let %1 (capture.env (copy $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2ecopy_2eneg__0))
          (store $f %2)
          (let %3 (copy $f))
          (closure.drop %3)
          (closure.drop $f)
          (return %0))))
    (fn anl_closure_smoke_2ecopy_2eneg__0
      (params (env (capture-env (copy u32))))
      (ret u32)
      (effects)
      (blocks
        (block @entry
          (let %0 (const u32 0))
          (return %0))))))
''', "E_TYPE_MISMATCH", "TYPE", "closure value is not Copy",
       filename="main.anlir", core=True)

    expect_reject("core_capture_set", '''(anlir 1
  (module smoke.copy_neg_core_set)
  (functions
    (fn main
      (params)
      (ret u32)
      (effects alloc)
      (locals (x u32))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (store $x %0)
          (let %1 (capture.env (copy $x)))
          (capture.set %1 0 %0)
          (return %0))))))
''', "E_TYPE_INVALID", "TYPE",
       "cannot mutate copy capture",
       filename="main.anlir", core=True)

    expect_reject("core_capture_borrow", '''(anlir 1
  (module smoke.copy_neg_core_borrow)
  (functions
    (fn main
      (params)
      (ret u32)
      (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (let %1 (capture.env (borrow-mut $x)))
          (return %0))))))
''', "E_TYPE_INVALID", "TYPE",
       "malformed capture.env operand",
       filename="main.anlir", core=True)

    # public interface (.anh / anhi) rejects closure signatures
    pub = write_case("neg_public_interface", "main.anl", '''(anl 1
  (module smoke.copy_neg_iface)
  (fn make
    (params (k u32))
    (ret (closure (params u32) (ret u32) (effects) (captures (copy u32))))
    (effects alloc)
    (return (closure (params (y u32)) (ret u32) (effects) (captures k)
              (return (add k y)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
    r = run([ANLANG, "anh", pub])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if (r.returncode != 1 or
            "E_UNSUPPORTED [INTERFACE]" not in text or
            "closure types are not allowed in module interfaces in this version" not in text):
        fail("public interface .anh rejection failed", text)
    r = run([ANLANG, "anhi", pub])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if (r.returncode != 1 or
            "E_UNSUPPORTED [INTERFACE]" not in text or
            "closure types are not allowed in module interfaces in this version" not in text):
        fail("public interface anhi rejection failed", text)
    NEG += 1


def test_no_closure_stability():
    global DOC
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
    # Valid closure module .anh excludes internal lifts and closure tokens.
    pos = write_case("closure_iface_allowed", "main.anl", '''(anl 1
  (module smoke.copy_iface_ok)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params (y u32)) (ret u32) (effects) (captures x)
              (return (add x y))))
    (let r (call.fn f (const u32 1)))
    (drop f)
    (return r)))
''')
    ah2 = run([ANLANG, "anh", pos])
    anhi2 = run([ANLANG, "anhi", pos])
    if ah2.returncode != 0 or anhi2.returncode != 0:
        fail("closure module .anh/anhi positive failed", ah2.stderr, anhi2.stderr)
    for token in (b"closure", b"anl_closure_"):
        if token in ah2.stdout or token in anhi2.stdout:
            fail("closure module public interface leaked closure internals", token)
    DOC += 1


def main():
    test_positive_closures()
    test_negative_closures()
    test_no_closure_stability()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"CLOSURES_COPY_OK: {POS} dual-backend positive checks, "
          f"{NEG} negative diagnostic checks, {CORE_NEG} Core negative checks, "
          f"{DOC} interface/stability checks")
    print("closures copy smoke ok")


if __name__ == "__main__":
    main()
