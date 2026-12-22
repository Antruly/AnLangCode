#!/usr/bin/env python3
"""BA-005 stage 7C generic impl, supertrait and bounds propagation smoke test.

Covers:
- generic impl local GAT parameter substitution with impl-level type
  parameters, multi-parameter and nested bindings, alpha-renamed local
  parameters, default methods, and bounds propagation through generic impls;
- supertrait parent GAT projection resolution (single and transitive
  supertraits, traits with both their own GAT and a supertrait, parent
  default bodies, `const.trait` projection targets, reversed declaration
  order, and generic parent/child impls);
- cross-module import expansion, `.anl`/`.anlir` lowering round-trips;
- coherence and orphan rule preservation for GAT generic impls (overlapping
  template/concrete impls, cross-module orphan rejection and allowed local
  type direction) and inherited parent binding boundaries;
- negative diagnostics for bound propagation failures, missing parent impls,
  parent projection bounds, missing/extra projection arity, local parameter
  shadowing, and empty GAT parameter lists rejected as `E_TYPE_INVALID
  associated type type-params must not be empty`;
- interpreter vs LLVM native line-by-line parity, two-run SHA-256
  deterministic trait-erased LLVM IR, and ASan/LSan checks for both the
  sanitized compiler and native binaries.
Prints TRAITS_GAT_GENERIC_OK on success.
"""
import json
import os
import re
import shutil
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ANLANG_SAN = ROOT / "build-san" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make traits-gat-generic-test")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-gat-generic-"))
DUAL_COUNT = 0
BOUNDARY_COUNT = 0
NEG_COUNT = 0
CMD_COUNT = 0
SAN_COUNT = 0
IR_SHA_COUNT = 0

GAT_EMPTY_TEXT = "associated type type-params must not be empty"


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)


def clean_env():
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE",
                "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE", "LD_PRELOAD", "ASAN_OPTIONS",
                "UBSAN_OPTIONS"):
        env.pop(key, None)
    env["LC_ALL"] = "C"
    return env


def asan_env():
    env = clean_env()
    if LIBASAN:
        env["LD_PRELOAD"] = LIBASAN
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
        env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    return env


def san_env():
    env = clean_env()
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1:abort_on_error=1"
    env["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
    return env


def run(args, env=None, exe=ANLANG, timeout=180):
    return subprocess.run([str(exe)] + [str(a) for a in args], cwd=str(ROOT),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def check_no_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "AddressSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:",
                   "SUMMARY: "):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def assert_no_crash(label, text):
    for needle in ("Segmentation fault", "AddressSanitizer", "LeakSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:",
                   "core dumped", "defined with type", "clang"):
        if needle in text:
            fail(f"{label}: crash/backend artifact leaked: {needle!r}", text)


def write_case(name, filename, source):
    d = TMP / name
    d.mkdir(parents=True, exist_ok=True)
    path = d / filename
    path.write_text(source, encoding="utf-8")
    return path


def first_line(text):
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return lines[0] if lines else ""


def check_dual(label, path, expected_stdout, expected_ret=0):
    global DUAL_COUNT, IR_SHA_COUNT
    rc = run(["check", path])
    text = (rc.stdout + rc.stderr).decode("utf-8", "replace")
    if rc.returncode != 0 or "check ok:" not in text:
        fail(f"{label}: check failed", text)
    ri = run(["run", path])
    expected = expected_stdout + f"{expected_ret}\n".encode()
    if ri.returncode != 0 or ri.stderr or ri.stdout != expected:
        fail(f"{label}: interpreter mismatch",
             f"rc={ri.returncode}",
             "stdout: " + repr(ri.stdout),
             "expected: " + repr(expected),
             "stderr: " + ri.stderr.decode("utf-8", "replace"))
    exe = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".bin")
    rb = run(["build", path, "-o", exe, "--force"])
    if rb.returncode != 0 or rb.stderr:
        fail(f"{label}: native build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    check_no_sanitizer(f"{label}: native run", rn.stderr)
    if rn.returncode != expected_ret or rn.stdout != expected_stdout or \
            rn.stderr:
        fail(f"{label}: native mismatch",
             f"rc={rn.returncode} expected={expected_ret}",
             "stdout: " + repr(rn.stdout),
             "expected_stdout: " + repr(expected_stdout),
             "stderr: " + repr(rn.stderr))
    ll1 = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".1.ll")
    ll2 = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".2.ll")
    for ll in (ll1, ll2):
        rl = run(["emit-llvm", path, ll])
        if rl.returncode != 0 or rl.stderr:
            fail(f"{label}: emit-llvm failed", rl.stdout, rl.stderr)
    b1 = ll1.read_bytes()
    b2 = ll2.read_bytes()
    if b1 != b2 or hashlib.sha256(b1).hexdigest() != \
            hashlib.sha256(b2).hexdigest():
        fail(f"{label}: emit-llvm SHA-256 not deterministic")
    t1 = b1.decode("utf-8", "replace")
    for needle in ("call.trait", "vtable", "assoc-type", "assoc-const",
                   "assoc type", "type-params"):
        if needle in t1:
            fail(f"{label}: trait metadata leaked into LLVM IR: {needle}")
    DUAL_COUNT += 1
    IR_SHA_COUNT += 1


def expect_diag(label, path, code, rule, message, exact=True,
                commands=("check",)):
    global NEG_COUNT
    for cmd in commands:
        r = run([cmd, path])
        out = r.stdout.decode("utf-8", "replace")
        err = r.stderr.decode("utf-8", "replace")
        text = out + err
        if r.returncode != 1:
            fail(f"{label}/{cmd}: expected exit code 1, got {r.returncode}",
                 text)
        line = first_line(text)
        if exact:
            pattern = (r"^" + re.escape(code) + r" \[" + re.escape(rule) +
                       r"\] at \d+:\d+: " + re.escape(message) + r"$")
            if not re.match(pattern, line):
                fail(f"{label}/{cmd}: unstable diagnostic",
                     f"expected /{pattern}/", "got: " + repr(line), text)
        else:
            if code not in line or f"[{rule}]" not in line or \
                    message not in line:
                fail(f"{label}/{cmd}: wrong diagnostic", line, text)
        if cmd == "run" and out:
            fail(f"{label}/{cmd}: unexpected program stdout on diagnostic", out)
        assert_no_crash(f"{label}/{cmd}", text)
    rj = run(["--json", "check", path])
    textj = (rj.stdout + rj.stderr).decode("utf-8", "replace")
    if rj.returncode != 1:
        fail(f"{label}: expected JSON exit code 1, got {rj.returncode}",
             textj)
    found = False
    for ln in textj.splitlines():
        ln = ln.strip()
        if not ln.startswith("{"):
            continue
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError:
            continue
        msg = obj.get("message") or ""
        if obj.get("code") == code and obj.get("rule") == rule and \
                ((msg == message) if exact else (message in msg)) and \
                isinstance(obj.get("line"), int) and \
                isinstance(obj.get("column"), int):
            found = True
            break
    if not found:
        fail(f"{label}: JSON diagnostic missing", textj)
    NEG_COUNT += 1


def expect_command_matrix(label, path, code, rule, message, exact=True):
    global CMD_COUNT
    for cmd in ("check", "run"):
        r = run([cmd, path])
        out = r.stdout.decode("utf-8", "replace")
        err = r.stderr.decode("utf-8", "replace")
        text = out + err
        if r.returncode != 1:
            fail(f"{label}/{cmd}: expected exit code 1, got {r.returncode}",
                 text)
        line = first_line(text)
        if code not in line or f"[{rule}]" not in line:
            fail(f"{label}/{cmd}: wrong diagnostic", line, text)
        if exact and message not in line:
            fail(f"{label}/{cmd}: missing message {message!r}", line, text)
        if not exact and message not in line:
            fail(f"{label}/{cmd}: missing message {message!r}", line, text)
        if cmd == "run" and out:
            fail(f"{label}/run: unexpected program stdout", out)
        assert_no_crash(f"{label}/{cmd}", text)
        CMD_COUNT += 1
    ll = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".neg.ll")
    r = run(["emit-llvm", path, ll])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or code not in text or ll.exists():
        fail(f"{label}/emit-llvm: expected rejection without IR", text)
    assert_no_crash(f"{label}/emit-llvm", text)
    CMD_COUNT += 1
    exe = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".neg.bin")
    r = run(["build", path, "-o", exe, "--force"])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or code not in text or exe.exists():
        fail(f"{label}/build: expected rejection without binary", text)
    assert_no_crash(f"{label}/build", text)
    CMD_COUNT += 1
    r = run(["native-run", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or code not in text:
        fail(f"{label}/native-run: expected rejection", text)
    assert_no_crash(f"{label}/native-run", text)
    CMD_COUNT += 1


LOCAL_BINDING = '''(anl 1
  (module smoke.gat7c_local_binding)
  (type struct Box (type-params (T)) (field value T))
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (trait Container
    (assoc type Item (type-params (T)))
    (assoc type PairItem (type-params (A B)))
    (fn make (params (x Self)) (ret (Item u64)) (effects))
    (fn twice (params (x Self)) (ret (Item u64)) (effects)
      (return (call.trait (Container Self) make x)))
    (fn both (params (x Self)) (ret (PairItem bool u64)) (effects)))
  (impl (type-params (T)) Container (Box T)
    (assoc type Item (type-params (U)) (Pair T U))
    (assoc type PairItem (type-params (A B)) (Pair A (Pair T B)))
    (fn make (params (x (Box T))) (ret (Pair T u64)) (effects)
      (let v (get x value))
      (drop x)
      (return (make (Pair T u64)
                (field first v) (field second (const u64 7)))))
    (fn both (params (x (Box T))) (ret (Pair bool (Pair T u64))) (effects)
      (let v (get x value))
      (drop x)
      (let inner (make (Pair T u64)
                   (field first v) (field second (const u64 8))))
      (return (make (Pair bool (Pair T u64))
                (field first (const bool true)) (field second inner)))))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 5))))
    (let p (call.trait (Container (Box u64)) make b))
    (println (get p first))
    (println (get p second))
    (drop p)
    (let b2 (make (Box bool) (field value (const bool true))))
    (let p2 (call.trait (Container (Box bool)) make b2))
    (println (get p2 first))
    (println (get p2 second))
    (drop p2)
    (let b3 (make (Box u64) (field value (const u64 5))))
    (let p3 (call.trait (Container (Box u64)) twice b3))
    (println (get p3 first))
    (println (get p3 second))
    (drop p3)
    (let b4 (make (Box u64) (field value (const u64 6))))
    (let p4 (call.trait (Container (Box u64)) both b4))
    (println (get p4 first))
    (let inner (get p4 second))
    (println (get inner first))
    (println (get inner second))
    (drop inner)
    (drop p4)
    (return (const u32 0))))
'''

BOUNDS_NESTED = '''(anl 1
  (module smoke.gat7c_bounds_nested)
  (type struct Box (type-params (T)) (field value T))
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (trait Tag
    (assoc type Out (type-params (T)))
    (fn make (params (x Self)) (ret (Out u64)) (effects)))
  (trait Wrap
    (assoc type Out (type-params (T)))
    (fn go (params (x Self)) (ret (Out u64)) (effects)))
  (impl Tag u64
    (assoc type Out (type-params (U)) (Box U))
    (fn make (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x)))))
  (impl Tag bool
    (assoc type Out (type-params (U)) (Pair bool U))
    (fn make (params (x bool)) (ret (Pair bool u64)) (effects)
      (return (make (Pair bool u64)
                (field first x) (field second (const u64 2))))))
  (impl (type-params (T)) (bounds (Tag T)) Wrap (Box T)
    (assoc type Out (type-params (U)) (assoc-type Tag Out T U))
    (fn go (params (x (Box T))) (ret (assoc-type Tag Out T u64)) (effects)
      (let v (get x value))
      (drop x)
      (return (call.trait (Tag T) make v))))
  (fn use_wrap (type-params (T)) (bounds (Wrap T))
    (params (x T)) (ret (assoc-type Wrap Out T u64)) (effects)
    (return (call.trait (Wrap T) go x)))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 12))))
    (let r (call.trait (Wrap (Box u64)) go b))
    (println (get r value))
    (drop r)
    (let c (make (Box bool) (field value (const bool true))))
    (let p (call.trait (Wrap (Box bool)) go c))
    (println (get p first))
    (println (get p second))
    (drop p)
    (let d (make (Box u64) (field value (const u64 14))))
    (let q (call (inst use_wrap (Box u64)) d))
    (println (get q value))
    (drop q)
    (return (const u32 0))))
'''

SUPER_ALL = '''(anl 1
  (module smoke.gat7c_super_all)
  (type struct Box (type-params (T)) (field value T))
  (trait Base
    (assoc type Item (type-params (T)))
    (assoc const N u64 (const u64 4))
    (fn make (params (x Self)) (ret (Item u64)) (effects)))
  (trait Mid
    (supertrait Base)
    (fn produce (params (x Self)) (ret (assoc-type Base Item Self u64)) (effects)
      (return (call.trait (Base Self) make x)))
    (fn n (params (c Self)) (ret u64) (effects)
      (return (const.trait (Base (assoc-type Base Item Self u64)) N))))
  (trait Leaf (supertrait Mid))
  (trait Dual
    (supertrait Base)
    (assoc type Own (type-params (T)))
    (fn own (params (x Self)) (ret (assoc-type Base Item Self u64)) (effects)
      (return (call.trait (Base Self) make x))))
  (impl Base u64
    (assoc type Item (type-params (U)) (Box U))
    (assoc const N 17)
    (fn make (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x)))))
  (impl Base (Box u64)
    (assoc type Item (type-params (U)) (Box U))
    (assoc const N 23)
    (fn make (params (x (Box u64))) (ret (Box u64)) (effects) (return x)))
  (impl Mid u64)
  (impl Leaf u64)
  (impl Dual u64
    (assoc type Own (type-params (U)) (Box U)))
  (fn use_leaf (type-params (T)) (bounds (Leaf T))
    (params (x T)) (ret (assoc-type Base Item T u64)) (effects)
    (return (call.trait (Base T) make x)))
  (fn main (params) (ret u32) (effects io)
    (let p (call.trait (Mid u64) produce (const u64 13)))
    (println (get p value))
    (drop p)
    (println (call.trait (Mid u64) n (const u64 0)))
    (let l (call (inst use_leaf u64) (const u64 7)))
    (println (get l value))
    (drop l)
    (let d (call.trait (Dual u64) own (const u64 8)))
    (println (get d value))
    (drop d)
    (return (const u32 0))))
'''

SUPER_GENERIC_REV = '''(anl 1
  (module smoke.gat7c_gen_super_rev)
  (type struct Box (type-params (T)) (field value T))
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (trait Base
    (assoc type Item (type-params (T)))
    (fn make (params (x Self)) (ret (Item u64)) (effects)))
  (trait Child
    (supertrait Base)
    (fn wrap (params (x Self)) (ret (assoc-type Base Item Self u64)) (effects)))
  (impl (type-params (T)) Child (Box T)
    (fn wrap (params (x (Box T))) (ret (Pair T u64)) (effects)
      (let v (get x value))
      (drop x)
      (return (make (Pair T u64)
                (field first v) (field second (const u64 9))))))
  (impl (type-params (T)) Base (Box T)
    (assoc type Item (type-params (U)) (Pair T U))
    (fn make (params (x (Box T))) (ret (Pair T u64)) (effects)
      (let v (get x value))
      (drop x)
      (return (make (Pair T u64)
                (field first v) (field second (const u64 7))))))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 4))))
    (let p (call.trait (Child (Box u64)) wrap b))
    (println (get p first))
    (println (get p second))
    (drop p)
    (let c (make (Box bool) (field value (const bool true))))
    (let q (call.trait (Child (Box bool)) wrap c))
    (println (get q first))
    (println (get q second))
    (drop q)
    (return (const u32 0))))
'''


def test_positive_dual():
    p = write_case("local_binding", "main.anl", LOCAL_BINDING)
    check_dual("generic_impl_local_binding", p,
               b"5\n7\ntrue\n7\n5\n7\ntrue\n6\n8\n")

    p = write_case("bounds_nested", "main.anl", BOUNDS_NESTED)
    check_dual("generic_impl_bounds_nested", p,
               b"12\ntrue\n2\n14\n")

    p = write_case("super_all", "main.anl", SUPER_ALL)
    check_dual("supertrait_parent_gat_transitive", p,
               b"13\n23\n7\n8\n")

    p = write_case("super_generic_rev", "main.anl", SUPER_GENERIC_REV)
    check_dual("supertrait_generic_impl_reverse_order", p,
               b"4\n9\ntrue\n9\n")

    # Cross-module import expansion preserves generic impl GAT bindings,
    # bounds propagation and nested projection bindings.
    d = TMP / "import_generic"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.gat7c_import_generic_lib)
  (type struct Box (type-params (T)) (field value T))
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (trait Base
    (assoc type Item (type-params (T)))
    (fn make (params (x Self)) (ret (Item u64)) (effects)))
  (trait Wrap
    (assoc type Out (type-params (T)))
    (fn go (params (x Self)) (ret (Out u64)) (effects)))
  (impl Base u64
    (assoc type Item (type-params (U)) (Box U))
    (fn make (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x)))))
  (impl (type-params (T)) (bounds (Base T)) Wrap (Box T)
    (assoc type Out (type-params (U)) (assoc-type Base Item T U))
    (fn go (params (x (Box T))) (ret (assoc-type Base Item T u64)) (effects)
      (let v (get x value))
      (drop x)
      (return (call.trait (Base T) make v))))
  (fn use_wrap (type-params (T)) (bounds (Wrap T))
    (params (x T)) (ret (assoc-type Wrap Out T u64)) (effects)
    (return (call.trait (Wrap T) go x))))
''', encoding="utf-8")
    main_path = d / "main.anl"
    main_path.write_text('''(anl 1
  (module smoke.gat7c_import_generic_main)
  (import "lib.anl" (only Box Pair Base Wrap use_wrap))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 77))))
    (let r (call (inst use_wrap (Box u64)) b))
    (println (get r value))
    (drop r)
    (return (const u32 0))))
''', encoding="utf-8")
    check_dual("cross_module_generic_import", main_path, b"77\n")

    # Lowered Core round-trip preserves generic impl GAT bindings, bounds and
    # supertrait parent projections and behaves identically on both backends.
    src = write_case("roundtrip_bounds", "main.anl", BOUNDS_NESTED)
    rl = run(["lower", src])
    if rl.returncode != 0 or rl.stderr:
        fail("lower generic GAT source failed", rl.stdout, rl.stderr)
    low = rl.stdout.decode("utf-8", "replace")
    for needle in ("(impl (type-params (T)) (bounds (Tag T)) Wrap (Box T)",
                   "(assoc type Out (type-params (U))",
                   "(assoc-type Tag Out T U)",
                   "(ret (assoc-type Tag Out T u64))"):
        if needle not in low:
            fail(f"lowered generic GAT Core missing {needle!r}", low)
    core_path = TMP / "roundtrip_bounds.anlir"
    core_path.write_bytes(rl.stdout)
    check_dual("anlir_roundtrip_generic_gat", core_path,
               b"12\ntrue\n2\n14\n")

    src2 = write_case("roundtrip_super", "main.anl", SUPER_ALL)
    rl2 = run(["lower", src2])
    if rl2.returncode != 0 or rl2.stderr:
        fail("lower supertrait GAT source failed", rl2.stdout, rl2.stderr)
    low2 = rl2.stdout.decode("utf-8", "replace")
    for needle in ("(supertrait Mid)", "(supertrait Base)",
                   "(assoc-type Base Item Self u64)",
                   "(assoc-type Base Item T u64)"):
        if needle not in low2:
            fail(f"lowered supertrait GAT Core missing {needle!r}", low2)
    core2 = TMP / "roundtrip_super.anlir"
    core2.write_bytes(rl2.stdout)
    check_dual("anlir_roundtrip_supertrait_gat", core2,
               b"13\n23\n7\n8\n")


def test_positive_boundaries():
    global BOUNDARY_COUNT
    # Existing 7B accepted form with a syntactically unused local GAT parameter
    # remains a boundary compatibility check.
    unused = write_case("boundary_unused_param", "main.anl", '''(anl 1
  (module smoke.gat7c_unused_param)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr (assoc type Item (type-params (T))))
  (impl (type-params (T)) Tr (Box T)
    (assoc type Item (type-params (U)) (Box T)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
    rc = run(["check", unused])
    text = (rc.stdout + rc.stderr).decode("utf-8", "replace")
    if rc.returncode != 0 or "check ok:" not in text:
        fail("unused GAT local param boundary rejected", text)
    BOUNDARY_COUNT += 1

    # Declaration-only generic impl and trait with both own GAT and supertrait.
    decl = write_case("boundary_decl", "main.anl", '''(anl 1
  (module smoke.gat7c_decl_boundary)
  (type struct Box (type-params (T)) (field value T))
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (trait Base (assoc type Item (type-params (T))))
  (trait Child
    (supertrait Base)
    (assoc type Extra (type-params (A B)))
    (fn get (params (c Self)) (ret (assoc-type Base Item Self u64)) (effects)))
  (impl (type-params (T)) Base (Box T)
    (assoc type Item (type-params (U)) (Pair T U)))
  (impl (type-params (T)) Child (Box T)
    (assoc type Extra (type-params (A B)) (Pair A B))
    (fn get (params (c (Box T))) (ret (Pair T u64)) (effects)
      (let v (get c value))
      (drop c)
      (return (make (Pair T u64)
                (field first v) (field second (const u64 2))))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
    rc = run(["check", decl])
    text = (rc.stdout + rc.stderr).decode("utf-8", "replace")
    if rc.returncode != 0 or "check ok:" not in text:
        fail("generic impl + supertrait declaration boundary rejected", text)
    BOUNDARY_COUNT += 1

    # Imported foreign trait with locally declared generic target and GAT
    # binding is allowed by the orphan rule.
    d = TMP / "orphan_allowed"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.gat7c_orph_allowed_lib)
  (trait Foreign
    (assoc type Item (type-params (T)))
    (fn id (params (x Self)) (ret Self) (effects))))
''', encoding="utf-8")
    m = d / "main.anl"
    m.write_text('''(anl 1
  (module smoke.gat7c_orph_allowed_main)
  (import "lib.anl" (only Foreign))
  (type struct Box (type-params (T)) (field value T))
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (impl (type-params (T)) Foreign (Box T)
    (assoc type Item (type-params (U)) (Pair T U))
    (fn id (params (x (Box T))) (ret (Box T)) (effects) (return x)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    rc = run(["check", m])
    text = (rc.stdout + rc.stderr).decode("utf-8", "replace")
    if rc.returncode != 0 or "check ok:" not in text:
        fail("local generic target orphan boundary rejected", text)
    BOUNDARY_COUNT += 1


def test_negative():
    cases = []

    def add(label, filename, source, code, rule, message, exact=True,
            commands=("check",)):
        cases.append((label, filename, source, code, rule, message, exact,
                      commands))

    add("bound_propagation_missing", "main.anl", '''(anl 1
  (module smoke.gat7c_neg_bound)
  (type struct Box (type-params (T)) (field value T))
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (trait Tag
    (assoc type Out (type-params (T)))
    (fn make (params (x Self)) (ret (Out u64)) (effects)))
  (trait Wrap
    (assoc type Out (type-params (T)))
    (fn go (params (x Self)) (ret (Out u64)) (effects)))
  (impl Tag u64
    (assoc type Out (type-params (U)) (Box U))
    (fn make (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x)))))
  (impl (type-params (T)) (bounds (Tag T)) Wrap (Box T)
    (assoc type Out (type-params (U)) (Pair T U))
    (fn go (params (x (Box T))) (ret (Pair T u64)) (effects)
      (let v (get x value))
      (drop x)
      (return (make (Pair T u64)
                (field first v) (field second (const u64 1))))))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box bool) (field value (const bool true))))
    (let p (call.trait (Wrap (Box bool)) go b))
    (println (get p first))
    (return (const u32 0))))
''', "E_TRAIT_BOUND", "TYPE", "no impl of trait Tag for type bool")

    add("missing_parent_impl_projection", "main.anl", '''(anl 1
  (module smoke.gat7c_neg_missing_parent)
  (type struct Box (type-params (T)) (field value T))
  (trait Base
    (assoc type Item (type-params (T)))
    (fn make (params (x Self)) (ret (Item u64)) (effects)))
  (trait Child
    (supertrait Base)
    (fn wrap (params (x Self)) (ret (assoc-type Base Item Self u64)) (effects)))
  (impl Child u64
    (fn wrap (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_BOUND", "TYPE", "no impl of trait Base for type u64")

    add("parent_projection_missing_bound", "main.anlir", '''(anlir 1
  (module smoke.gat7c_neg_super_bound)
  (types
    (trait Base (assoc type Item (type-params (T))))
    (trait Child (supertrait Base)))
  (functions
    (fn bad (type-params (T))
      (params (x T))
      (ret (assoc-type Base Item T u64))
      (effects)
      (blocks (block @entry (let %0 (copy $x)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_TRAIT_BOUND", "TYPE",
        "associated type Base.Item requires bound (Base T)")

    add("generic_impl_method_bound_missing", "main.anl", '''(anl 1
  (module smoke.gat7c_neg_method_bound)
  (type struct Box (type-params (T)) (field value T))
  (trait Base
    (assoc type Item (type-params (T)))
    (fn make (params (x Self)) (ret (Item u64)) (effects)))
  (trait Child
    (supertrait Base)
    (fn get (params (x Self)) (ret (assoc-type Base Item Self u64)) (effects)))
  (impl Base u64
    (assoc type Item (type-params (U)) (Box U))
    (fn make (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x)))))
  (impl Child u64
    (fn get (params (x u64)) (ret (Box u64)) (effects)
      (return (call.trait (Base u64) make x))))
  (fn bad (type-params (T))
    (params (x T)) (ret (assoc-type Base Item T u64)) (effects)
    (return (call.trait (Base T) make x)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_BOUND", "TYPE",
        "trait method Base.make requires bound (Base T)")

    add("coherence_generic_gat_overlap", "main.anl", '''(anl 1
  (module smoke.gat7c_neg_coh)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr (assoc type Item (type-params (T))))
  (impl (type-params (T)) Tr (Box T)
    (assoc type Item (type-params (U)) (Box U)))
  (impl (type-params (T)) Tr (Box T)
    (assoc type Item (type-params (U)) U))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_IMPL_CONFLICT", "TYPE",
        "conflicting impl of trait Tr for type (Box T) (also declared earlier)")

    add("coherence_template_concrete_gat_overlap", "main.anl", '''(anl 1
  (module smoke.gat7c_neg_coh_conc)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr (assoc type Item (type-params (T))))
  (impl (type-params (T)) Tr (Box T)
    (assoc type Item (type-params (U)) (Box U)))
  (impl Tr (Box u64)
    (assoc type Item (type-params (U)) U))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_IMPL_CONFLICT", "TYPE",
        "conflicting impl of trait Tr for type (Box u64) (also declared earlier)")

    add("binding_shadow_impl_param", "main.anl", '''(anl 1
  (module smoke.gat7c_neg_shadow)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr (assoc type Item (type-params (T))))
  (impl (type-params (T)) Tr (Box T)
    (assoc type Item (type-params (T)) (Box T)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
        "impl associated type binding type parameter T shadows impl type parameter")

    add("projection_arity_generic_impl", "main.anl", '''(anl 1
  (module smoke.gat7c_neg_arity)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr
    (assoc type Item (type-params (T U)))
    (fn get (params (x Self)) (ret (Item u64)) (effects)))
  (impl (type-params (T)) Tr (Box T)
    (assoc type Item (type-params (A B)) (Box A))
    (fn get (params (x (Box T))) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value (const u64 0))))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "TYPE",
        "associated type Tr.Item expects 2 type arguments, got 1")

    add("empty_type_params_rejected", "main.anl", '''(anl 1
  (module smoke.gat7c_neg_empty)
  (trait Tr (assoc type Item (type-params ()))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE", GAT_EMPTY_TEXT)

    for label, filename, source, code, rule, message, exact, commands in cases:
        path = write_case("neg_" + label, filename, source)
        expect_diag(label, path, code, rule, message, exact=exact,
                    commands=commands)

    # Orphan generic impl with GAT binding across modules.
    d = TMP / "neg_orphan_generic"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.gat7c_orph_gen_lib)
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (trait Foreign
    (assoc type Item (type-params (T)))
    (fn id (params (x Self)) (ret Self) (effects))))
''', encoding="utf-8")
    m = d / "main.anl"
    m.write_text('''(anl 1
  (module smoke.gat7c_orph_gen_main)
  (import "lib.anl" (only Pair Foreign))
  (impl (type-params (T)) Foreign (Pair T bool)
    (assoc type Item (type-params (U)) (Pair T U))
    (fn id (params (x (Pair T bool))) (ret (Pair T bool)) (effects)
      (return x)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    expect_diag("orphan_generic_gat_impl", m, "E_ORPHAN_IMPL", "TYPE",
                "orphan impl of trait Foreign for foreign type (Pair T bool)")

    # Command/artifact rejection matrix on representative negatives.
    matrix = {
        "bound_propagation_missing": (
            TMP / "neg_bound_propagation_missing" / "main.anl"),
        "missing_parent_impl_projection": (
            TMP / "neg_missing_parent_impl_projection" / "main.anl"),
        "coherence_generic_gat_overlap": (
            TMP / "neg_coherence_generic_gat_overlap" / "main.anl"),
    }
    details = {
        "bound_propagation_missing": (
            "E_TRAIT_BOUND", "TYPE",
            "no impl of trait Tag for type bool", True),
        "missing_parent_impl_projection": (
            "E_TRAIT_BOUND", "TYPE",
            "no impl of trait Base for type u64", True),
        "coherence_generic_gat_overlap": (
            "E_IMPL_CONFLICT", "TYPE",
            "conflicting impl of trait Tr for type (Box T) "
            "(also declared earlier)", True),
    }
    for label, path in matrix.items():
        code, rule, message, exact = details[label]
        expect_command_matrix(label, path, code, rule, message, exact=exact)


def test_sanitized_compiler():
    global SAN_COUNT
    pos = TMP / "bounds_nested" / "main.anl"
    r = run(["check", pos], exe=ANLANG_SAN, env=san_env())
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    check_no_sanitizer("sanitized check generic GAT", r.stderr)
    if r.returncode != 0 or "check ok:" not in text:
        fail("sanitized generic GAT check mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    r = run(["run", pos], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized run generic GAT", r.stderr)
    if r.returncode != 0 or r.stdout != b"12\ntrue\n2\n14\n0\n" or r.stderr:
        fail("sanitized generic GAT run mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    sup = TMP / "super_all" / "main.anl"
    r = run(["run", sup], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized run supertrait GAT", r.stderr)
    if r.returncode != 0 or r.stdout != b"13\n23\n7\n8\n0\n" or r.stderr:
        fail("sanitized supertrait GAT run mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    neg = TMP / "neg_missing_parent_impl_projection" / "main.anl"
    r = run(["check", neg], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized generic GAT negative", r.stderr)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or "E_TRAIT_BOUND" not in text:
        fail("sanitized generic GAT negative mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1


def main():
    test_positive_dual()
    test_positive_boundaries()
    test_negative()
    test_sanitized_compiler()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if LIBASAN else "ASan/LSan preload unavailable"
    print(f"TRAITS_GAT_GENERIC_OK: {DUAL_COUNT} dual-backend positive checks, "
          f"{BOUNDARY_COUNT} boundary checks, {NEG_COUNT} negative diagnostic "
          f"checks, {CMD_COUNT} command-matrix checks, "
          f"{IR_SHA_COUNT} SHA-256 deterministic IR checks, "
          f"{SAN_COUNT} sanitized compiler checks, {asan_note}")
    print("traits gat generic smoke ok")


if __name__ == "__main__":
    main()
