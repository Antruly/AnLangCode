#!/usr/bin/env python3
"""S2 owned-capture and mutable-state closure gate.

Covers:
- `(move NAME)` captures of Copy and non-Copy values (structs, own handles,
  nested closures), source move semantics, capture.set mutable state (whole
  value reinitialization, field reads, borrow reads), repeated borrowed calls,
  branch/loop construction and drop order, aggregate storage auto-drop, import
  rewriting, closure signatures returning/passing move captures, effect
  propagation and deterministic `.anlir`/IR lowering;
- negatives: use/drop after move (`E_INIT_READ`), repeated drop, call after
  drop, unconsumed closure (`E_UNCONSUMED_VALUE`), moving/dropping owned
  captures out of the closure body, mutating Copy captures, missing `alloc`,
  body/call effect mismatches, borrow/borrow-mut/unsafe/region/generic/trait/
  coroutine/FFI/export C/public interface rejection, malformed Core closure
  types/instructions and `capture.set` on Copy/out-of-range slots;
- interpreter vs LLVM native line-by-line output parity with ASan/LSan clean
  runs, deterministic emit-llvm SHA-256, reverse-order capture drop IR check,
  no-closure IR/`.anh` byte stability and `.anh` closure-internal filtering.
Prints CLOSURES_MOVE_OK and `closures move smoke ok` on success.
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

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-move-", dir="/tmp"))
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
    return p, h1


def test_positive_moves():
    global POS
    # Mutable Copy move capture: source moved; repeated calls see updated state.
    check_positive_dual("mutable_copy_move_capture", '''(anl 1
  (module smoke.move_copy_mut)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (set x (add x (const u32 1)))
              (return x)))
    (let a (call.fn f))
    (let b (call.fn f))
    (drop f)
    (return (add a b))))
''', expected_ret=5)

    # Non-Copy struct moved into capture, Copy-field read, whole-value set.
    check_positive_dual("noncopy_struct_set", '''(anl 1
  (module smoke.move_struct_set)
  (type struct S (field x u32) (field y u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 10)) (field y (const u32 3))))
    (let f (closure (params) (ret u32) (effects) (captures (move s))
              (let old (get s x))
              (let extra (get s y))
              (set s (make S (field x (add old extra))
                            (field y (add extra (const u32 1)))))
              (return (get s x))))
    (let a (call.fn f))
    (let b (call.fn f))
    (drop f)
    (return (add a b))))
''', expected_ret=30)

    # Early return restores the current capture state for later calls.
    check_positive_dual("early_return_restore", '''(anl 1
  (module smoke.move_early)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params (b bool)) (ret u32) (effects) (captures (move x))
              (if b (do (return x)) (do (set x (const u32 9))))
              (return x)))
    (let a (call.fn f (const bool false)))
    (let c (call.fn f (const bool false)))
    (drop f)
    (return (add a c))))
''', expected_ret=18)

    # Borrow read of a non-Copy move capture inside its body.
    check_positive_dual("borrow_read_capture", '''(anl 1
  (module smoke.move_borrow_read)
  (type struct S (field x u32) (field y u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 3)) (field y (const u32 4))))
    (let f (closure (params) (ret u32) (effects) (captures (move s))
              (let a (with-borrow s r (get s y)))
              (return (add a (get s x)))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', expected_ret=7)

    # Mixed Copy/move capture order, mutable Copy+non-Copy state and drop.
    check_positive_dual("mixed_order", '''(anl 1
  (module smoke.move_mixed_order)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let k (const u32 2))
    (let s (make S (field x (const u32 5))))
    (let n (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures k (move s) (move n))
              (set n (add n (const u32 1)))
              (set s (make S (field x (add (get s x) k))))
              (return (add (get s x) n))))
    (let a (call.fn f))
    (let b (call.fn f))
    (drop f)
    (return (add a b))))
''', expected_ret=21)

    # Nested owned closure capture, repeated calls and drop propagation.
    check_positive_dual("nested_move_closure", '''(anl 1
  (module smoke.move_nested)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let x (make S (field x (const u32 4))))
    (let inner (closure (params) (ret u32) (effects) (captures (move x))
                  (set x (make S (field x (add (get x x) (const u32 1)))))
                  (return (get x x))))
    (let outer (closure (params) (ret u32) (effects) (captures (move inner))
                  (let a (call.fn inner))
                  (let b (call.fn inner))
                  (return (add a b))))
    (let r (call.fn outer))
    (drop outer)
    (return r)))
''', expected_ret=11)

    # Aggregate auto-drop of a closure holding a move capture.
    check_positive_dual("aggregate_move_drop", '''(anl 1
  (module smoke.move_agg)
  (type struct S (field x u32))
  (type struct Holder
    (field f (closure (params u32) (ret u32) (effects) (captures (move S)))))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 6))))
    (let f (closure (params (y u32)) (ret u32) (effects) (captures (move s))
              (return (add (get s x) y))))
    (let h (make Holder (field f f)))
    (let r (call.fn (get h f) (const u32 2)))
    (drop h)
    (return r)))
''', expected_ret=8)

    # Branch initialization: both branches move the same source into a closure.
    check_positive_dual("branch_move", '''(anl 1
  (module smoke.move_branch)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let b (const bool true))
    (let x (make S (field x (const u32 7))))
    (let f (if b
             (closure (params) (ret u32) (effects) (captures (move x))
               (return (get x x)))
             (closure (params) (ret u32) (effects) (captures (move x))
               (return (get x x)))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', expected_ret=7)

    # Loop-local ownership and per-iteration drop order.
    check_positive_dual("loop_move", '''(anl 1
  (module smoke.move_loop)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let acc (const u32 0))
    (let i (const u32 0))
    (while (lt i (const u32 3))
      (do
        (let x (make S (field x i)))
        (let f (closure (params) (ret u32) (effects) (captures (move x))
                  (set x (make S (field x (add (get x x) (const u32 1)))))
                  (return (get x x))))
        (set acc (add acc (call.fn f)))
        (drop f)
        (set i (add i (const u32 1)))))
    (return acc)))
''', expected_ret=6)

    # Effectful set expression inside closure body, propagated at the call site.
    check_positive_dual("effects_move", '''(anl 1
  (module smoke.move_effects)
  (fn bump (params) (ret u32) (effects io)
    (println "b")
    (return (const u32 1)))
  (fn main (params) (ret u32) (effects alloc io)
    (let x (const u32 0))
    (let f (closure (params) (ret u32) (effects io) (captures (move x))
              (set x (call bump))
              (return x)))
    (let a (call.fn f))
    (let b (call.fn f))
    (drop f)
    (return (add a b))))
''', expected_stdout=b"b\nb\n", expected_ret=2)

    # Pass/return closure signature with a move capture type.
    check_positive_dual("signature_move", '''(anl 1
  (module smoke.move_sig)
  (type struct S (field x u32))
  (fn invoke (params (f (closure (params u32) (ret u32) (effects) (captures (move S)))) (y u32))
    (ret u32) (effects)
    (let r (call.fn f y))
    (drop f)
    (return r))
  (fn make (params (k u32))
    (ret (closure (params) (ret u32) (effects) (captures (move u32))))
    (effects alloc)
    (return
      (closure (params) (ret u32) (effects) (captures (move k))
        (set k (add k (const u32 1)))
        (return k))))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 20))))
    (let f (closure (params (y u32)) (ret u32) (effects) (captures (move s))
              (return (add (get s x) y))))
    (let a (call invoke f (const u32 3)))
    (let g (call make (const u32 7)))
    (let b (call.fn g))
    (let c (call.fn g))
    (drop g)
    (return (add (add a b) c))))
''', expected_ret=40)

    # Import rewriting of move captures, mutable set and closure type.
    imp = TMP / "pos_import_move"
    imp.mkdir(parents=True, exist_ok=True)
    (imp / "lib.anl").write_text('''(anl 1
  (module smoke.move_implib)
  (type struct S (field x u32))
  (fn make
    (params (k u32))
    (ret (closure (params u32) (ret u32) (effects) (captures (move S))))
    (effects alloc)
    (let s (make S (field x k)))
    (return
      (closure (params (y u32)) (ret u32) (effects) (captures (move s))
        (set s (make S (field x (add (get s x) y))))
        (return (get s x))))))
''', encoding="utf-8")
    imp_main = imp / "main.anl"
    imp_main.write_text('''(anl 1
  (module smoke.move_imp_main)
  (import "lib.anl" (only make))
  (fn main (params) (ret u32) (effects alloc)
    (let f (call make (const u32 10)))
    (let a (call.fn f (const u32 5)))
    (let b (call.fn f (const u32 2)))
    (drop f)
    (return (add a b))))
''', encoding="utf-8")
    ri = run([ANLANG, "run", imp_main])
    if ri.returncode != 0 or ri.stdout != b"32\n" or ri.stderr:
        fail("import move closure interpreter failed", ri.stdout, ri.stderr)
    exe = TMP / "pos_import_move.bin"
    rb = run([ANLANG, "build", imp_main, "-o", exe])
    if rb.returncode != 0 or rb.stderr:
        fail("import move closure build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rn.returncode != 32 or rn.stdout or b"Sanitizer" in rn.stderr:
        fail("import move closure native mismatch", rn.stdout, rn.stderr)
    POS += 1


def test_positive_core():
    # Core .anlir owned capture: capture.get moves slot, drop releases once.
    check_positive_dual("core_own_capture", '''(anlir 1
  (module smoke.move_core_own)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (locals (o (own u32)))
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (own.new %0))
          (store $o %1)
          (let %2 (capture.env (move $o)))
          (let %3 (closure.make %2 anl_closure_smoke_2emove_5fcore_5fown__0))
          (let %4 (call.closure %3))
          (closure.drop %3)
          (return %4))))
    (fn anl_closure_smoke_2emove_5fcore_5fown__0
      (params (env (capture-env (move (own u32)))))
      (ret u32) (effects)
      (locals (c (own u32)))
      (blocks
        (block @entry
          (let %0 (capture.get $env 0))
          (store $c %0)
          (let %1 (move $c))
          (capture.set $env 0 %1)
          (let %2 (const u32 9))
          (return %2))))))
''', expected_ret=9, filename="main.anlir")

    # Core capture.set replaces an owned slot: old local dropped, new value
    # stored in env and dropped exactly once at closure.drop.
    check_positive_dual("core_own_set", '''(anlir 1
  (module smoke.move_core_set)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (locals (o (own u32)))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (let %1 (own.new %0))
          (store $o %1)
          (let %2 (capture.env (move $o)))
          (let %3 (closure.make %2 anl_closure_smoke_2emove_5fcore_5fset__0))
          (call.closure %3)
          (closure.drop %3)
          (let %4 (const u32 0))
          (return %4))))
    (fn anl_closure_smoke_2emove_5fcore_5fset__0
      (params (env (capture-env (move (own u32)))))
      (ret unit) (effects alloc)
      (locals (c (own u32)))
      (blocks
        (block @entry
          (let %0 (capture.get $env 0))
          (store $c %0)
          (drop $c)
          (let %1 (const u32 8))
          (let %2 (own.new %1))
          (capture.set $env 0 %2)
          (return))))))
''', expected_ret=0, filename="main.anlir")

    # Core capture.set replaces an initialized owned slot: the old value is
    # dropped at capture.set and the new value at closure.drop (both once).
    check_positive_dual("core_set_replace_old", '''(anlir 1
  (module smoke.move_core_replace)
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (locals (o (own u32)))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (let %1 (own.new %0))
          (store $o %1)
          (let %2 (capture.env (move $o)))
          (let %3 (const u32 2))
          (let %4 (own.new %3))
          (capture.set %2 0 %4)
          (let %5 (closure.make %2 anl_closure_smoke_2emove_5fcore_5frepl__0))
          (call.closure %5)
          (closure.drop %5)
          (let %6 (const u32 0))
          (return %6))))
    (fn anl_closure_smoke_2emove_5fcore_5frepl__0
      (params (env (capture-env (move (own u32)))))
      (ret unit) (effects)
      (blocks (block @entry (return))))))
''', expected_ret=0, filename="main.anlir")

    # Reverse capture drop order: second capture (Pair) dropped before first
    # (own u32); checked structurally in emitted IR below.
    order_src = '''(anlir 1
  (module smoke.move_order)
  (types (type struct Pair (field h (own u32))))
  (functions
    (fn main
      (params) (ret u32) (effects alloc)
      (locals (o0 (own u32)) (p Pair))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (let %1 (own.new %0))
          (store $o0 %1)
          (let %2 (const u32 2))
          (let %3 (own.new %2))
          (let %4 (make.struct Pair (field h %3)))
          (store $p %4)
          (let %5 (capture.env (move $o0) (move $p)))
          (let %6 (closure.make %5 anl_closure_smoke_2emove_5forder__0))
          (call.closure %6)
          (closure.drop %6)
          (let %8 (const u32 0))
          (return %8))))
    (fn anl_closure_smoke_2emove_5forder__0
      (params (env (capture-env (move (own u32)) (move Pair))))
      (ret unit) (effects)
      (locals (c0 (own u32)) (c1 Pair))
      (blocks
        (block @entry
          (let %0 (capture.get $env 0))
          (store $c0 %0)
          (let %1 (capture.get $env 1))
          (store $c1 %1)
          (let %2 (move $c0))
          (capture.set $env 0 %2)
          (let %3 (move $c1))
          (capture.set $env 1 %3)
          (return))))))
'''
    p, _ = check_positive_dual("core_reverse_drop_order", order_src,
                               expected_ret=0, filename="main.anlir")
    ll = run([ANLANG, "emit-llvm", p])
    text = ll.stdout.decode("utf-8", "replace")
    if ll.returncode != 0 or ll.stderr:
        fail("order emit-llvm failed", ll.stderr)
    helpers = {}
    for m in re.finditer(
            r"define internal dso_local void @(anl_drop_\d+)\(ptr %p\)[^{]*\{"
            r"(.*?)\n\}", text, re.S):
        helpers[m.group(1)] = m.group(2)
    pair_helper = next((name for name, body in helpers.items()
                        if "%struct.Pair" in body), None)
    own_helper = next((name for name, body in helpers.items()
                       if "%struct.Pair" not in body and
                       "call void @anl_obj_free(ptr %h)" in body), None)
    if pair_helper is None or own_helper is None:
        fail("order drop helper discovery failed", helpers)
    main_body = text.split("define dso_local i32 @main", 1)[1]
    main_body = main_body.split("\n}\n", 1)[0]
    drop_pos = main_body.find("@anl_obj_free")
    if drop_pos < 0:
        fail("order main missing env free", main_body)
    call_pair = main_body.rfind(f"call void @{pair_helper}(", 0, drop_pos)
    call_own = main_body.rfind(f"call void @{own_helper}(", 0, drop_pos)
    if call_pair < 0 or call_own < 0 or call_pair > call_own:
        fail("reverse capture drop order not reflected in IR",
             pair_helper, own_helper, call_pair, call_own, main_body)


def test_negative_moves():
    global NEG
    expect_reject("use_after_move", '''(anl 1
  (module smoke.move_neg_uam)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (return x)))
    (let y (add x (const u32 1)))
    (drop f)
    (return y)))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("drop_after_move", '''(anl 1
  (module smoke.move_neg_dam)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (return x)))
    (drop x)
    (drop f)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("double_drop", '''(anl 1
  (module smoke.move_neg_dd)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (return x)))
    (drop f)
    (drop f)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("call_after_drop", '''(anl 1
  (module smoke.move_neg_cad)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (return x)))
    (drop f)
    (let r (call.fn f))
    (return r)))
''', "E_INIT_READ", "V1", "use of moved local")

    expect_reject("unconsumed", '''(anl 1
  (module smoke.move_neg_unconsumed)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (return x)))
    (return (const u32 0))))
''', "E_UNCONSUMED_VALUE", "V4",
       "owned local is not consumed before return")

    expect_reject("move_out_return", '''(anl 1
  (module smoke.move_neg_mor)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 1))))
    (let f (closure (params) (ret S) (effects) (captures (move s))
              (return s)))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL",
       "cannot move out of owned closure capture; use set or return a copied value")

    expect_reject("move_out_field", '''(anl 1
  (module smoke.move_neg_mof)
  (type struct Inner (field y u32))
  (type struct Outer (field inner Inner))
  (fn main (params) (ret u32) (effects alloc)
    (let in (make Inner (field y (const u32 2))))
    (let o (make Outer (field inner in)))
    (let f (closure (params) (ret u32) (effects) (captures (move o))
              (let x (get o inner))
              (return (get x y))))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL",
       "cannot move out of owned closure capture; use set or return a copied value")

    expect_reject("drop_owned_capture", '''(anl 1
  (module smoke.move_neg_doc)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (drop x)
              (return (const u32 0))))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL",
       "cannot move out of owned closure capture; use set or return a copied value")

    expect_reject("nested_move_out", '''(anl 1
  (module smoke.move_neg_nmo)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (let g (closure (params) (ret u32) (effects) (captures (move x))
                        (return x)))
              (drop g)
              (return x)))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL",
       "cannot move out of owned closure capture; use set or return a copied value")

    expect_reject("non_copy_bare_capture", '''(anl 1
  (module smoke.move_neg_ncbc)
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

    expect_reject("duplicate_mixed_capture", '''(anl 1
  (module smoke.move_neg_dup)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params) (ret u32) (effects) (captures (move x) x)
              (return x)))
    (drop f)
    (return (const u32 0))))
''', "E_DUPLICATE_NAME", "NAME", "duplicate closure capture x")

    expect_reject("set_copy_capture", '''(anl 1
  (module smoke.move_neg_sc)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures x)
              (set x (const u32 2))
              (return x)))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "cannot mutate copy capture x")

    expect_reject("set_type_mismatch", '''(anl 1
  (module smoke.move_neg_stm)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (set x (const u64 2))
              (return x)))
    (drop f)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "set value type mismatch")

    expect_reject("missing_alloc", '''(anl 1
  (module smoke.move_neg_alloc)
  (fn main (params) (ret u32) (effects)
    (let x (const u32 0))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (return x)))
    (drop f)
    (return (const u32 0))))
''', "E_EFFECT_MISMATCH", "V11", "closure construction requires alloc")

    expect_reject("body_effect_set", '''(anl 1
  (module smoke.move_neg_be)
  (fn bump (params) (ret u32) (effects io)
    (println "b")
    (return (const u32 1)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 0))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (set x (call bump))
              (return x)))
    (drop f)
    (return (const u32 0))))
''', "E_EFFECT_MISMATCH", "V11",
       "operation effect is not allowed by function declaration")

    expect_reject("call_effect", '''(anl 1
  (module smoke.move_neg_ce)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 0))
    (let f (closure (params) (ret u32) (effects io) (captures (move x))
              (println "b")
              (return x)))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', "E_EFFECT_MISMATCH", "V11", "indirect call requires effect io")

    for label, mode, code, rule, msg in (
            ("borrow_mut", "(borrow-mut x)", "E_UNSUPPORTED", "TYPE",
             "borrow-mut closure capture x can only be used with deref, "
             "write or field projection in this version"),
            ("borrow_malformed", "(borrow)", "E_TYPE_INVALID", "ANL",
             "malformed closure capture")):
        expect_reject("capture_" + label, f'''(anl 1
  (module smoke.move_neg_{label})
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params) (ret u32) (effects) (captures {mode})
              (return x)))
    (drop f)
    (return (const u32 0))))
''', code, rule, msg)

    expect_reject("unsafe_closure_move", '''(anl 1
  (module smoke.move_neg_unsafe)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (safety unsafe) (params) (ret u32) (effects)
              (captures (move x))
              (return x)))
    (let r (call.fn f))
    (drop f)
    (return r)))
''', "E_UNSAFE_CONTEXT", "UNSAFE",
       "call to unsafe closure requires unsafe context")

    expect_reject("region_closure_move", '''(anl 1
  (module smoke.move_neg_region)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (regions r) (params) (ret u32) (effects)
              (captures (move x))
              (return x)))
    (drop f)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "closure region parameters are not supported in this version")

    expect_reject("generic_closure_move", '''(anl 1
  (module smoke.move_neg_generic)
  (fn use (type-params (T))
    (params (f (closure (params u32) (ret u32) (effects)
                        (captures (move T)))))
    (ret u32) (effects)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "generic closures are not supported in this version")

    expect_reject("trait_signature_move", '''(anl 1
  (module smoke.move_neg_trait)
  (type struct S (field x u32))
  (trait T (fn m (params (f (closure (params u32) (ret u32) (effects)
                                      (captures (move S)))))
                       (ret u32) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
       "closure types are not allowed in trait signatures in this version")

    expect_reject("coro_body_move", '''(anl 1
  (module smoke.move_neg_coro)
  (coro c (params) (ret i64) (yield i64) (effects) (alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (return x)))
    (drop f)
    (yield (const i64 1))
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", "closure is not supported inside coro")

    expect_reject("export_c_move", '''(anl 1
  (module smoke.move_neg_export)
  (type struct S (field x u32))
  (fn cb (params (f (closure (params u32) (ret u32) (effects)
                              (captures (move S)))))
    (ret u32) (effects) (export c)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
       "closure type is not allowed in C ABI signatures")

    expect_reject("core_capture_set_copy", '''(anlir 1
  (module smoke.move_neg_csc)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (copy $x)))
        (capture.set %1 0 %0)
        (return %0))))))
''', "E_TYPE_INVALID", "TYPE", "cannot mutate copy capture",
       filename="main.anlir", core=True)

    expect_reject("core_capture_set_range", '''(anlir 1
  (module smoke.move_neg_csr)
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (x u32))
      (blocks (block @entry
        (let %0 (const u32 1))
        (store $x %0)
        (let %1 (capture.env (move $x)))
        (capture.set %1 3 %0)
        (return %0))))))
''', "E_TYPE_INVALID", "TYPE", "capture slot index is out of range",
       filename="main.anlir", core=True)

    expect_reject("core_copy_noncopy_type", '''(anlir 1
  (module smoke.move_neg_ccn)
  (types (type struct P (field x u32)))
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (locals (p P))
      (blocks (block @entry
        (let %0 (const u32 1))
        (let %1 (make.struct P (field x %0)))
        (store $p %1)
        (let %2 (capture.env (copy $p)))
        (return %0))))))
''', "E_TYPE_INVALID", "TYPE", "closure copy capture requires a Copy type",
       filename="main.anlir", core=True)

    pub = write_case("neg_public_move", "main.anl", '''(anl 1
  (module smoke.move_neg_pub)
  (type struct S (field x u32))
  (fn make (params (k u32))
    (ret (closure (params) (ret u32) (effects) (captures (move S))))
    (effects alloc)
    (let s (make S (field x k)))
    (return (closure (params) (ret u32) (effects) (captures (move s))
              (return (get s x)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
    for cmd in ("anh", "anhi"):
        r = run([ANLANG, cmd, pub])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if (r.returncode != 1 or "E_UNSUPPORTED [INTERFACE]" not in text or
                "closure types are not allowed in module interfaces in this version" not in text):
            fail(f"public interface {cmd} move closure rejection failed", text)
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
    pos = write_case("move_iface_allowed", "main.anl", '''(anl 1
  (module smoke.move_iface_ok)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (set x (add x (const u32 1)))
              (return x)))
    (let r (call.fn f))
    (drop f)
    (return r)))
''')
    ah2 = run([ANLANG, "anh", pos])
    anhi2 = run([ANLANG, "anhi", pos])
    if ah2.returncode != 0 or anhi2.returncode != 0:
        fail("move closure module .anh/anhi positive failed", ah2.stderr, anhi2.stderr)
    for token in (b"closure", b"anl_closure_"):
        if token in ah2.stdout or token in anhi2.stdout:
            fail("move closure public interface leaked closure internals", token)
    DOC += 1


def main():
    test_positive_moves()
    test_positive_core()
    test_negative_moves()
    test_no_closure_stability()
    print(f"closures move smoke ok ({POS} positives, {NEG} negatives, "
          f"{CORE_NEG} core negatives)")
    print("CLOSURES_MOVE_OK")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
