#!/usr/bin/env python3
"""S3c unsafe-closure minimal vertical slice gate.

Covers:
- `(closure (safety unsafe) ...)` expression/type parsing through frontend,
  Core type parsing, checker/validator, interpreter, LLVM and import rewriting;
- unsafe closures capturing raw pointers (Copy captures), Copy captures called
  inside `(unsafe ...)` from safe code and directly inside `(safety unsafe)`
  functions, plus unsafe borrow/move captures;
- negatives: raw pointer capture/reference in safe closures, unsafe closures
  without captures, calling unsafe closures in safe contexts (`E_UNSAFE_CONTEXT`),
  safe/unsafe closure assignment/argument/return mismatches (`E_TYPE_MISMATCH`),
  public `.anh`/`anhi`, C ABI/`export c`, trait signatures and malformed/unsafe
  Core forms;
- interpreter vs LLVM native parity with ASan/LSan clean runs, deterministic
  emit-llvm SHA-256, and no-closure IR/`.anh` byte stability.
Prints CLOSURES_UNSAFE_OK and `closures unsafe smoke ok` on success.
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

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-unsafe-", dir="/tmp"))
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


def test_positive_unsafe():
    global POS
    # raw pointer capture (Copy) + direct unsafe body pointer operations.
    check_positive_dual("rawptr_capture", '''(anl 1
  (module smoke.unsafe_rawptr)
  (fn call (params (p (rawptr-mut u32))) (ret u32) (effects alloc)
    (safety unsafe)
    (let f (closure (safety unsafe) (params (d u32)) (ret u32) (effects)
              (captures p)
              (let old (ptr.load p))
              (ptr.store p (add old d))
              (return (ptr.load p))))
    (let r (call.fn f (const u32 2)))
    (drop f)
    (return r))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 40))
    (let p (unsafe (addr x)))
    (let r (unsafe (call call p)))
    (return r)))
''', expected_ret=42)

    # Safe caller wraps the unsafe closure call in `(unsafe ...)`.
    p, ll = check_positive_dual("unsafe_block_call", '''(anl 1
  (module smoke.unsafe_block)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (safety unsafe) (params (y u32)) (ret u32) (effects)
              (captures x)
              (return (add x y))))
    (let r (unsafe (call.fn f (const u32 3))))
    (drop f)
    (return r)))
''', expected_ret=8)
    low = run([ANLANG, "lower", p])
    if low.returncode != 0 or b"(safety unsafe)" not in low.stdout:
        fail("lowered Core missing unsafe closure/lift safety marker",
             low.stdout, low.stderr)
    if ll.count(b"anl_obj_alloc_align(i64 16, i64 8)") != 1:
        fail("unsafe closure runtime descriptor layout changed", ll)

    # Unsafe borrow and move captures keep S3a/S2 behavior under safety.
    check_positive_dual("borrow_move_captures", '''(anl 1
  (module smoke.unsafe_borrow_move)
  (fn main (params) (ret u32) (effects alloc)
    (let s (const u32 7))
    (let f (closure (safety unsafe) (params (d u32)) (ret u32) (effects)
              (captures (borrow s))
              (return (add (deref s) d))))
    (let a (unsafe (call.fn f (const u32 1))))
    (drop f)
    (let x (const u32 3))
    (let g (closure (safety unsafe) (params (d u32)) (ret u32) (effects)
              (captures (move x))
              (return (add x d))))
    (let b (unsafe (call.fn g (const u32 2))))
    (drop g)
    (return (add a b))))
''', expected_ret=13)

    # Import rewriting preserves unsafe closure type/expression/lift safety.
    imp = TMP / "pos_import"
    imp.mkdir(parents=True, exist_ok=True)
    (imp / "lib.anl").write_text('''(anl 1
  (module smoke.unsafe_implib)
  (fn make_run
    (params (k u32))
    (ret (closure (safety unsafe) (params u32) (ret u32) (effects)
                  (captures (copy u32))))
    (effects alloc)
    (return
      (closure (safety unsafe) (params (y u32)) (ret u32) (effects)
               (captures k)
               (return (add k y))))))
''', encoding="utf-8")
    imp_main = imp / "main.anl"
    imp_main.write_text('''(anl 1
  (module smoke.unsafe_impmain)
  (import "lib.anl" (only make_run))
  (fn main (params) (ret u32) (effects alloc)
    (let f (call make_run (const u32 10)))
    (let r (unsafe (call.fn f (const u32 5))))
    (drop f)
    (return r)))
''', encoding="utf-8")
    ri = run([ANLANG, "run", imp_main])
    if ri.returncode != 0 or ri.stdout != b"15\n" or ri.stderr:
        fail("import unsafe closure interpreter failed", ri.stdout, ri.stderr)
    exe = TMP / "pos_import.bin"
    rb = run([ANLANG, "build", imp_main, "-o", exe])
    if rb.returncode != 0 or rb.stderr:
        fail("import unsafe closure build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rn.returncode != 15 or rn.stdout or b"Sanitizer" in rn.stderr:
        fail("import unsafe closure native mismatch", rn.stdout, rn.stderr)
    POS += 1

    # Core .anlir positive: unsafe closure type, unsafe lift, wrapped call.
    check_positive_dual("core_anlir_positive", '''(anlir 1
  (module smoke.unsafe_core)
  (functions
    (fn main
      (params)
      (ret u32)
      (effects alloc)
      (locals
        (x u32)
        (f (closure (safety unsafe) (params u32) (ret u32) (effects)
                    (captures (copy u32)))))
      (blocks
        (block @entry
          (let %0 (const u32 5))
          (store $x %0)
          (let %1 (capture.env (copy $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2eunsafe_2ecore__0))
          (store $f %2)
          (let %3 (const u32 7))
          (let %4 (unsafe (call.closure $f %3)))
          (closure.drop $f)
          (return %4))))
    (fn anl_closure_smoke_2eunsafe_2ecore__0
      (params (env (capture-env (copy u32))) (y u32))
      (ret u32)
      (effects)
      (safety unsafe)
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


def test_negative_unsafe():
    global NEG, CMD_COUNT
    expect_reject("safe_closure_rawptr_capture", '''(anl 1
  (module smoke.unsafe_neg_rawcap)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 40))
    (let p (unsafe (addr x)))
    (let f (closure (params (y u32)) (ret u32) (effects)
              (captures p)
              (return y)))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
       "raw pointer types are not allowed in closure types")

    expect_reject("safe_closure_type_rawptr", '''(anl 1
  (module smoke.unsafe_neg_rawtype)
  (fn apply (params (f (closure (params u32) (ret u32) (effects)
                                (captures (copy (rawptr u32))))))
    (ret u32) (effects)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
       "raw pointer types are not allowed in closure types")

    expect_reject("unsafe_closure_no_captures", '''(anl 1
  (module smoke.unsafe_neg_nocap)
  (fn main (params) (ret u32) (effects)
    (let f (closure (safety unsafe) (params) (ret u32) (effects) (captures)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "unsafe closures without captures are not supported in this version")

    expect_reject("unsafe_call_safe_context", '''(anl 1
  (module smoke.unsafe_neg_call)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (safety unsafe) (params (y u32)) (ret u32) (effects)
              (captures x)
              (return (add x y))))
    (let r (call.fn f (const u32 3)))
    (drop f)
    (return r)))
''', "E_UNSAFE_CONTEXT", "UNSAFE",
       "call to unsafe closure requires unsafe context")

    expect_reject("safe_to_unsafe_param", '''(anl 1
  (module smoke.unsafe_neg_param)
  (fn apply (params (f (closure (safety unsafe) (params u32) (ret u32)
                                (effects) (captures (copy u32))))
                    (x u32)) (ret u32) (effects)
    (let r (unsafe (call.fn f x)))
    (drop f)
    (return r))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params (y u32)) (ret u32) (effects)
              (captures x)
              (return (add x y))))
    (let r (call apply f (const u32 1)))
    (return r)))
''', "E_TYPE_MISMATCH", "ANL", "call argument type mismatch")

    expect_reject("unsafe_to_safe_return", '''(anl 1
  (module smoke.unsafe_neg_return)
  (fn make (params)
    (ret (closure (params u32) (ret u32) (effects) (captures (copy u32))))
    (effects alloc)
    (let x (const u32 1))
    (return (closure (safety unsafe) (params (y u32)) (ret u32) (effects)
              (captures x)
              (return (add x y)))))
  (fn main (params) (ret u32) (effects alloc) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "ANL", "return type mismatch")

    expect_reject("unsafe_closure_export_c", '''(anl 1
  (module smoke.unsafe_neg_export)
  (fn cb (params (f (closure (safety unsafe) (params u32) (ret u32)
                                (effects) (captures (copy u32)))))
    (ret u32) (effects) (export c)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
       "closure type is not allowed in C ABI signatures")

    expect_reject("unsafe_closure_trait_sig", '''(anl 1
  (module smoke.unsafe_neg_trait)
  (trait T (fn m (params (f (closure (safety unsafe)
                                    (params u32) (ret u32) (effects)
                                    (captures (copy u32)))))
                       (ret u32) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "closure types are not allowed in trait signatures in this version")

    # Public .anh/anhi interface must reject unsafe closure signatures.
    pub = write_case("neg_public", "main.anl", '''(anl 1
  (module smoke.unsafe_neg_public)
  (fn make (params)
    (ret (closure (safety unsafe) (params) (ret u32) (effects)
                  (captures (copy u32))))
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
            fail(f"public interface {cmd} unsafe closure rejection failed",
                 text)
    NEG += 1

    # Core negatives.
    expect_reject("core_safe_rawptr_capture", '''(anlir 1
  (module smoke.unsafe_neg_core_raw)
  (functions
    (fn main (params) (ret u32) (effects)
      (locals (f (closure (params) (ret u32) (effects)
                          (captures (copy (ptr u32))))))
      (blocks (block @entry (return (const u32 0)))))))
''', "E_TYPE_INVALID", "TYPE",
       "raw pointer types are not allowed in closure types",
       filename="main.anlir", core=True)

    expect_reject("core_unsafe_no_captures", '''(anlir 1
  (module smoke.unsafe_neg_core_nocap)
  (functions
    (fn main (params) (ret u32) (effects)
      (locals (f (closure (safety unsafe) (params) (ret u32) (effects)
                          (captures))))
      (blocks (block @entry (return (const u32 0)))))))
''', "E_UNSUPPORTED", "TYPE",
       "unsafe closures without captures are not supported in this version",
       filename="main.anlir", core=True)

    expect_reject("core_unsafe_call_safe_context", '''(anlir 1
  (module smoke.unsafe_neg_core_call)
  (functions
    (fn main
      (params)
      (ret u32)
      (effects alloc)
      (locals
        (x u32)
        (f (closure (safety unsafe) (params u32) (ret u32) (effects)
                    (captures (copy u32)))))
      (blocks
        (block @entry
          (let %0 (const u32 5))
          (store $x %0)
          (let %1 (capture.env (copy $x)))
          (let %2 (closure.make %1 anl_closure_smoke_2eunsafe_2ecoreneg__0))
          (store $f %2)
          (let %3 (const u32 3))
          (let %4 (call.closure $f %3))
          (closure.drop $f)
          (return %4))))
    (fn anl_closure_smoke_2eunsafe_2ecoreneg__0
      (params (env (capture-env (copy u32))) (y u32))
      (ret u32)
      (effects)
      (safety unsafe)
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
''', "E_UNSAFE_CONTEXT", "UNSAFE",
       "call to unsafe closure requires unsafe context",
       filename="main.anlir", core=True)

    # Command matrix consistency for one unsafe-closure rejection.
    p = write_case("neg_matrix", "main.anl", '''(anl 1
  (module smoke.unsafe_neg_matrix)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (safety unsafe) (params (y u32)) (ret u32) (effects)
              (captures x)
              (return (add x y))))
    (let r (call.fn f (const u32 3)))
    (drop f)
    (return r)))
''')
    expected_re = (r"^E_UNSAFE_CONTEXT \[UNSAFE\] at \d+:\d+: call to unsafe "
                   r"closure requires unsafe context$")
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
    test_positive_unsafe()
    test_negative_unsafe()
    test_no_closure_stability()
    print(f"closures unsafe smoke ok ({POS} positives, {NEG} negatives, "
          f"{CORE_NEG} core negatives, {CMD_COUNT} command checks)")
    print("CLOSURES_UNSAFE_OK")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
