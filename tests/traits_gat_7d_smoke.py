#!/usr/bin/env python3
"""BA-005 stage 7D GAT empty-parameter semantics and full acceptance gate.

Covers:
- malformed empty GAT parameter lists `(assoc type NAME (type-params ()))`
  uniformly rejected with the stable `E_TYPE_INVALID [TYPE] associated type
  type-params must not be empty` diagnostic in `.anl`, `.anlir` and imported
  modules, including whitespace boundaries, generic impl/supertrait/assoc
  const combinations, `--json`, and all CLI commands without stdout, IR or
  native artifacts;
- empty GAT binding parameter lists rejected with the existing arity/shape
  diagnostics for zero-arity and generic GAT bindings;
- zero-arity associated type `(assoc type NAME)` and non-empty GAT parameter
  lists remain accepted with unchanged static-dispatch semantics on both the
  reference interpreter and the LLVM native backend, including generic impls,
  trait default bodies, `.anlir` and imported GAT declarations;
- `.anh` contract serialization of valid GAT/zero-arity declarations and
  bindings is deterministic, `anh --check` succeeds and detects changes, and
  malformed empty-parameter GAT declarations/bindings in interfaces are
  rejected without artifacts;
- interpreter/native line-by-line parity, two-run emit-llvm SHA-256
  determinism with trait metadata erased, and ASan/LSan checks for the
  sanitized compiler and native binaries;
- docs/Makefile/CI/check_sync/AI_TOOLING/STDLIB synced surfaces contain the
  new gate and no stale GAT `E_UNSUPPORTED` text.
Prints TRAITS_GAT_7D_OK on success.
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
ANLANG_SAN = ROOT / "build-san" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make traits-gat-7d-test")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-gat-7d-"))
EMPTY_MSG = "associated type type-params must not be empty"
STALE_TEXT = "generic associated types " + "are not supported in this version"
DOCS = [
    "docs/TRAITS_GAT.md",
    "docs/TRAITS.md",
    "docs/ANL_FORMAT.md",
    "docs/LANGUAGE_COMPLETION.md",
    "docs/AI_TOOLING.md",
    "docs/TRAITS_OBJECTS.md",
    "docs/evidence/STDLIB_EVIDENCE.md",
    "CHANGELOG.md",
    "BACKLOG_AUDIT.md",
    ".claude/skills/anlang/SKILL.md",
    ".claude/skills/anlang-dev/SKILL.md",
]

DUAL_COUNT = 0
BOUNDARY_COUNT = 0
NEG_COUNT = 0
CMD_COUNT = 0
CONTRACT_COUNT = 0
IR_SHA_COUNT = 0
SAN_COUNT = 0
DOC_CHECKS = 0
SYNC_CHECKS = 0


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


def assert_no_crash(label, text):
    for needle in ("Segmentation fault", "AddressSanitizer", "LeakSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:",
                   "core dumped", "defined with type", "clang"):
        if needle in text:
            fail(f"{label}: crash/backend artifact leaked: {needle!r}", text)


def check_no_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "AddressSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:",
                   "SUMMARY: "):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def write_case(name, filename, source):
    d = TMP / name
    d.mkdir(parents=True, exist_ok=True)
    path = d / filename
    path.write_text(source, encoding="utf-8")
    return path


def diag_regex(code, rule, message):
    return (r"^" + re.escape(code) + r" \[" + re.escape(rule) +
            r"\] at \d+:\d+: " + re.escape(message) + r"$")


def first_line(text):
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return lines[0] if lines else ""


def expect_check_ok(label, path):
    r = run(["check", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 0 or "check ok:" not in text:
        fail(f"{label}: check failed", text)
    assert_no_crash(label, text)


def check_dual(label, path, expected_stdout, expected_ret=0):
    global DUAL_COUNT, IR_SHA_COUNT
    expect_check_ok(label, path)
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


def expect_diag_and_json(label, path, code, rule, message):
    global NEG_COUNT
    pattern = diag_regex(code, rule, message)
    for cmd in ("parse", "check", "run"):
        r = run([cmd, path])
        out = r.stdout.decode("utf-8", "replace")
        err = r.stderr.decode("utf-8", "replace")
        text = out + err
        if r.returncode != 1:
            fail(f"{label}/{cmd}: expected exit code 1, got {r.returncode}",
                 text)
        if not re.match(pattern, first_line(text)):
            fail(f"{label}/{cmd}: unstable diagnostic",
                 f"expected /{pattern}/", "got: " + repr(first_line(text)),
                 text)
        if out.strip():
            fail(f"{label}/{cmd}: unexpected stdout on diagnostic", out)
        assert_no_crash(f"{label}/{cmd}", text)
    rj = run(["--json", "check", path])
    textj = (rj.stdout + rj.stderr).decode("utf-8", "replace")
    if rj.returncode != 1:
        fail(f"{label}: expected JSON exit code 1, got {rj.returncode}",
             textj)
    found = False
    for line in textj.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("code") == code and obj.get("rule") == rule and \
                obj.get("message") == message and \
                isinstance(obj.get("line"), int) and \
                isinstance(obj.get("column"), int):
            found = True
            break
    if not found:
        fail(f"{label}: JSON diagnostic missing", textj)
    NEG_COUNT += 1


def expect_command_matrix(label, path, code, rule, message):
    global CMD_COUNT
    pattern = diag_regex(code, rule, message)
    for cmd in ("parse", "check", "run"):
        r = run([cmd, path])
        out = r.stdout.decode("utf-8", "replace")
        err = r.stderr.decode("utf-8", "replace")
        text = out + err
        if r.returncode != 1:
            fail(f"{label}/{cmd}: expected exit code 1, got {r.returncode}",
                 text)
        if not re.match(pattern, first_line(text)):
            fail(f"{label}/{cmd}: diagnostic mismatch", text)
        if cmd == "run" and out.strip():
            fail(f"{label}/run: unexpected program stdout", out)
        assert_no_crash(f"{label}/{cmd}", text)
        CMD_COUNT += 1
    ll = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".neg.ll")
    r = run(["emit-llvm", path, ll])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or not re.match(pattern, first_line(text)):
        fail(f"{label}/emit-llvm: expected unified rejection", text)
    if ll.exists():
        fail(f"{label}/emit-llvm: wrote LLVM IR despite rejection")
    assert_no_crash(f"{label}/emit-llvm", text)
    CMD_COUNT += 1
    exe = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".neg.bin")
    r = run(["build", path, "-o", exe, "--force"])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or not re.match(pattern, first_line(text)):
        fail(f"{label}/build: expected unified rejection", text)
    if exe.exists():
        fail(f"{label}/build: produced native binary despite rejection")
    assert_no_crash(f"{label}/build", text)
    CMD_COUNT += 1
    r = run(["native-run", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or not re.match(pattern, first_line(text)):
        fail(f"{label}/native-run: expected unified rejection", text)
    assert_no_crash(f"{label}/native-run", text)
    CMD_COUNT += 1


POS_BASIC = '''(anl 1
  (module smoke.gat7d_pos)
  (type struct Box (type-params (T)) (field value T))
  (trait Container
    (assoc type Plain)
    (assoc type Item (type-params (T)))
    (fn first (params (c Self)) (ret Plain) (effects))
    (fn make (params (x Self)) (ret (Item u64)) (effects))
    (fn via (params (c Self)) (ret Plain) (effects)
      (return (call.trait (Container Self) first c))))
  (impl Container u64
    (assoc type Plain u64)
    (assoc type Item (type-params (U)) (Box U))
    (fn first (params (c u64)) (ret u64) (effects) (return c))
    (fn make (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x)))))
  (fn main (params) (ret u32) (effects io)
    (println (call.trait (Container u64) first (const u64 5)))
    (println (call.trait (Container u64) via (const u64 6)))
    (let b (call.trait (Container u64) make (const u64 7)))
    (println (get b value))
    (drop b)
    (return (const u32 0))))
'''

POS_GENERIC = '''(anl 1
  (module smoke.gat7d_pos_generic)
  (type struct Box (type-params (T)) (field value T))
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (trait Container
    (assoc type Item (type-params (T)))
    (fn make (params (x Self)) (ret (Item u64)) (effects)))
  (impl (type-params (T)) Container (Box T)
    (assoc type Item (type-params (U)) (Pair T U))
    (fn make (params (x (Box T))) (ret (Pair T u64)) (effects)
      (let v (get x value))
      (drop x)
      (return (make (Pair T u64)
                (field first v) (field second (const u64 21))))))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 9))))
    (let r (call.trait (Container (Box u64)) make b))
    (println (get r second))
    (drop r)
    (return (const u32 0))))
'''

POS_ANLIR = '''(anlir 1
  (module smoke.gat7d_pos_ir)
  (types
    (trait Tr
      (assoc type Plain)
      (assoc type Item (type-params (T)))
      (fn first (params (c Self)) (ret Plain) (effects)))
    (impl Tr u64
      (assoc type Plain u64)
      (assoc type Item (type-params (U)) u64)
      (fn first (params (c u64)) (ret u64) (effects)
        (blocks (block @entry
          (let %1 (copy $c))
          (return %1))))))
  (functions
    (fn main (params) (ret u32) (effects io)
      (blocks (block @entry
        (let %0 (const u64 8))
        (let %1 (call.trait (Tr u64) first %0))
        (print %1)
        (print "\\n")
        (let %2 (const unit))
        (let %3 (const u32 0))
        (return %3))))))
'''

PLAIN_ANL = '''(anl 1
  (module smoke.gat7d_plain)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''


def test_positive_dual_and_boundaries():
    global BOUNDARY_COUNT
    p = write_case("pos_basic", "main.anl", POS_BASIC)
    check_dual("positive_zero_and_gat", p, b"5\n6\n7\n")

    p = write_case("pos_generic", "main.anl", POS_GENERIC)
    check_dual("positive_generic_impl_gat", p, b"21\n")

    p = write_case("pos_anlir", "main.anlir", POS_ANLIR)
    check_dual("positive_core_zero_and_gat", p, b"8\n")

    # imported GAT trait and zero-arity declaration remain accepted.
    d = TMP / "pos_import"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.gat7d_imp_lib)
  (trait Container
    (assoc type Plain)
    (assoc type Item (type-params (T)))
    (fn first (params (c Self)) (ret Plain) (effects)))
  (fn helper (params) (ret u32) (effects) (return (const u32 1))))
''', encoding="utf-8")
    main_path = d / "main.anl"
    main_path.write_text('''(anl 1
  (module smoke.gat7d_imp_main)
  (import "lib.anl" (only Container helper))
  (fn main (params) (ret u32) (effects) (return (call helper))))
''', encoding="utf-8")
    expect_check_ok("positive_import_gat", main_path)
    BOUNDARY_COUNT += 1

    # lower round-trip of zero-arity + GAT declaration/binding.
    r = run(["lower", TMP / "pos_basic" / "main.anl"])
    if r.returncode != 0 or r.stderr:
        fail("lower positive GAT source failed", r.stdout, r.stderr)
    lowered = r.stdout.decode("utf-8", "replace")
    for needle in ("(assoc type Plain)", "(assoc type Item (type-params (T)))",
                   "(assoc type Item (type-params (U)) (Box U))"):
        if needle not in lowered:
            fail(f"lowered Core missing {needle!r}", lowered)
    BOUNDARY_COUNT += 1


def test_empty_parameter_negatives():
    global BOUNDARY_COUNT
    cases = [
        ("anl_empty", "main.anl", '''(anl 1
  (module smoke.gat7d_neg_empty)
  (trait Tr (assoc type Item (type-params ()))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', EMPTY_MSG),
        ("anl_empty_whitespace", "main.anl", '''(anl 1
  (module smoke.gat7d_neg_ws)
  (trait Tr (assoc type Item ( type-params  ( ) ))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', EMPTY_MSG),
        ("anl_empty_generic_impl", "main.anl", '''(anl 1
  (module smoke.gat7d_neg_genimpl)
  (type struct Box (type-params (T)) (field value T))
  (trait Container
    (assoc type Item (type-params (T)))
    (assoc type Bad (type-params ())))
  (impl (type-params (T)) Container (Box T)
    (assoc type Item (type-params (U)) (Box U))
    (assoc type Bad u64))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', EMPTY_MSG),
        ("anl_empty_supertrait", "main.anl", '''(anl 1
  (module smoke.gat7d_neg_super)
  (trait Base (fn b (params (c Self)) (ret u64) (effects)))
  (trait Tr
    (assoc type Item (type-params ()))
    (supertrait Base)
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', EMPTY_MSG),
        ("anl_empty_assoc_const", "main.anl", '''(anl 1
  (module smoke.gat7d_neg_const)
  (trait Tr
    (assoc type Item (type-params ()))
    (assoc const N u64 (const u64 1)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', EMPTY_MSG),
        ("anlir_empty_top", "main.anlir", '''(anlir 1
  (module smoke.gat7d_neg_ir)
  (trait Tr (assoc type Item (type-params ()))
    (fn get (params (c u64)) (ret u64) (effects)))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''', EMPTY_MSG),
        ("anlir_empty_types", "main.anlir", '''(anlir 1
  (module smoke.gat7d_neg_ir_types)
  (types
    (trait Tr (assoc type Item (type-params ()))
      (fn get (params (c u64)) (ret u64) (effects))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''', EMPTY_MSG),
        ("anlir_empty_ws", "main.anlir", '''(anlir 1
  (module smoke.gat7d_neg_ir_ws)
  (trait Tr (assoc type Item ( type-params ( ) ))
    (fn get (params (c u64)) (ret u64) (effects)))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''', EMPTY_MSG),
        ("anl_impl_binding_empty_gat", "main.anl", '''(anl 1
  (module smoke.gat7d_neg_bind_gat)
  (trait Tr (assoc type Item (type-params (T)))
    (fn get (params (c Self)) (ret (Item u64)) (effects)))
  (impl Tr u64 (assoc type Item (type-params ()) u64)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "impl associated type binding for Item must declare 1 type parameter"),
        ("anl_impl_binding_empty_generic", "main.anl", '''(anl 1
  (module smoke.gat7d_neg_bind_gen)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr (assoc type Item (type-params (T))))
  (impl (type-params (T)) Tr (Box T)
    (assoc type Item (type-params ()) (Box T)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "impl associated type binding for Item must declare 1 type parameter"),
        ("anl_impl_binding_empty_zero", "main.anl", '''(anl 1
  (module smoke.gat7d_neg_bind_zero)
  (trait Tr (assoc type Item)
    (fn get (params (c Self)) (ret Item) (effects)))
  (impl Tr u64 (assoc type Item (type-params ()) u64)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "impl associated type binding must be (assoc type NAME TYPE)"),
    ]
    for label, filename, source, message in cases:
        p = write_case("neg_" + label, filename, source)
        expect_diag_and_json(label, p, "E_TYPE_INVALID", "TYPE", message)

    # Imported module containing empty GAT parameters is rejected with the
    # same stable diagnostic.
    d = TMP / "neg_import"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.gat7d_neg_imp_lib)
  (trait Tr (assoc type Item (type-params ()))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn helper (params) (ret u32) (effects) (return (const u32 1))))
''', encoding="utf-8")
    main_path = d / "main.anl"
    main_path.write_text('''(anl 1
  (module smoke.gat7d_neg_imp_main)
  (import "lib.anl" (only helper))
  (fn main (params) (ret u32) (effects) (return (call helper))))
''', encoding="utf-8")
    expect_diag_and_json("anl_import_empty", main_path, "E_TYPE_INVALID",
                         "TYPE", EMPTY_MSG)
    BOUNDARY_COUNT += 1

    # Full CLI/artifact matrix for representative .anl, .anlir and imported
    # inputs.
    for label, path in (
        ("anl_empty", TMP / "neg_anl_empty" / "main.anl"),
        ("anlir_empty_top", TMP / "neg_anlir_empty_top" / "main.anlir"),
        ("anl_import_empty", main_path),
    ):
        expect_command_matrix(label, path, "E_TYPE_INVALID", "TYPE", EMPTY_MSG)


def test_anh_contract():
    global CONTRACT_COUNT
    src = TMP / "pos_basic" / "main.anl"
    if not src.exists():
        fail("positive source missing for .anh contract")
    iface1 = TMP / "gat7d.1.anh"
    iface2 = TMP / "gat7d.2.anh"
    for iface in (iface1, iface2):
        r = run(["anh", src, "-o", iface])
        if r.returncode != 0 or r.stderr:
            fail("anh generation failed", r.stdout, r.stderr)
        assert_no_crash("anh generation", (r.stdout + r.stderr).decode(
            "utf-8", "replace"))
    b1 = iface1.read_bytes()
    b2 = iface2.read_bytes()
    if b1 != b2 or hashlib.sha256(b1).hexdigest() != \
            hashlib.sha256(b2).hexdigest():
        fail("GAT .anh output not deterministic")
    text = b1.decode("utf-8", "replace")
    for needle in (
        "  (traits\n",
        "(trait Container (assoc type Plain) "
        "(assoc type Item (type-params (T)))",
        "(assoc type Plain u64)",
        "(assoc type Item (type-params (U)) (Box U))",
    ):
        if needle not in text:
            fail(f"GAT .anh missing {needle!r}", text)
    r = run(["anh", "--check", iface1, src])
    ctext = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 0 or "anh check ok:" not in ctext:
        fail("GAT .anh --check failed", ctext)
    CONTRACT_COUNT += 1

    # Malformed empty GAT declaration in an interface is rejected.
    bad_decl = text.replace("(assoc type Item (type-params (T)))",
                            "(assoc type Item (type-params ()))")
    bad1 = TMP / "gat7d.bad_decl.anh"
    bad1.write_text(bad_decl, encoding="utf-8")
    r = run(["anh", "--check", bad1, src])
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 1 or "invalid interface structure" not in err or \
            out.strip():
        fail("malformed empty GAT declaration interface accepted", out, err)
    assert_no_crash("bad_iface_empty_decl", out + err)
    CONTRACT_COUNT += 1

    # Malformed empty GAT binding in an interface is rejected.
    bad_bind = text.replace(
        "(assoc type Item (type-params (U)) (Box U))",
        "(assoc type Item (type-params ()) (Box U))")
    bad2 = TMP / "gat7d.bad_bind.anh"
    bad2.write_text(bad_bind, encoding="utf-8")
    r = run(["anh", "--check", bad2, src])
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 1 or "invalid interface structure" not in err or \
            out.strip():
        fail("malformed empty GAT binding interface accepted", out, err)
    assert_no_crash("bad_iface_empty_bind", out + err)
    CONTRACT_COUNT += 1

    # GAT parameter rename is detected by .anh check.
    renamed = text.replace("(assoc type Item (type-params (T)))",
                           "(assoc type Item (type-params (X)))")
    bad3 = TMP / "gat7d.change_param.anh"
    bad3.write_text(renamed, encoding="utf-8")
    r = run(["anh", "--check", bad3, src])
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 1:
        fail("GAT parameter rename not detected", out, err)
    CONTRACT_COUNT += 1

    # Trait-free .anh stays deterministic and free of GAT metadata.
    plain = write_case("plain", "main.anl", PLAIN_ANL)
    r1 = run(["anh", plain])
    r2 = run(["anh", plain])
    if r1.returncode != 0 or r1.stderr or r1.stdout != r2.stdout:
        fail("trait-free .anh failed/non-deterministic", r1.stdout, r1.stderr)
    for needle in (b"(traits", b"(impls", b"assoc type", b"type-params"):
        if needle in r1.stdout:
            fail(f"trait-free .anh gained {needle!r}", r1.stdout)
    CONTRACT_COUNT += 1


def test_sanitized_compiler():
    global SAN_COUNT
    pos = TMP / "pos_basic" / "main.anl"
    r = run(["check", pos], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized positive check", r.stderr)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 0 or "check ok:" not in text:
        fail("sanitized positive check mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    r = run(["run", pos], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized positive run", r.stderr)
    if r.returncode != 0 or r.stdout != b"5\n6\n7\n0\n" or r.stderr:
        fail("sanitized positive run mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    neg = TMP / "neg_anl_empty" / "main.anl"
    r = run(["check", neg], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized empty negative check", r.stderr)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or "E_TYPE_INVALID" not in text or \
            EMPTY_MSG not in text:
        fail("sanitized empty negative check mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    negir = TMP / "neg_anlir_empty_top" / "main.anlir"
    r = run(["parse", negir], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized .anlir empty negative", r.stderr)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or "E_TYPE_INVALID" not in text or \
            EMPTY_MSG not in text:
        fail("sanitized .anlir empty negative mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1


def read_text(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_docs_and_sync():
    global DOC_CHECKS, SYNC_CHECKS
    for rel in DOCS:
        path = ROOT / rel
        if not path.is_file():
            fail(f"doc missing: {rel}")
        text = path.read_text(encoding="utf-8")
        if STALE_TEXT in text:
            fail(f"{rel} contains stale GAT rejection text")
        DOC_CHECKS += 1
    gat_doc = read_text("docs/TRAITS_GAT.md")
    for needle in ("阶段 7D", "make traits-gat-7d-test",
                   "tests/traits_gat_7d_smoke.py", "TRAITS_GAT_7D_OK",
                   EMPTY_MSG):
        if needle not in gat_doc:
            fail(f"docs/TRAITS_GAT.md missing {needle!r}")
    for rel in ("docs/TRAITS.md", "docs/ANL_FORMAT.md",
                "docs/LANGUAGE_COMPLETION.md", "docs/AI_TOOLING.md",
                "CHANGELOG.md", "BACKLOG_AUDIT.md"):
        text = read_text(rel)
        if "traits-gat-7d-test" not in text:
            fail(f"{rel} missing traits-gat-7d-test")
    for rel in ("docs/TRAITS.md", "docs/ANL_FORMAT.md",
                "docs/LANGUAGE_COMPLETION.md", "docs/AI_TOOLING.md",
                "docs/STDLIB.md"):
        if EMPTY_MSG not in read_text(rel):
            fail(f"{rel} missing empty GAT parameter diagnostic")
    stdlib = ROOT / "docs" / "STDLIB.md"
    sub_stdlib = ROOT / "anlang" / "docs" / "STDLIB.md"
    if stdlib.read_bytes() != sub_stdlib.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    for needle in ("traits-gat-7d-test", "tests/traits_gat_7d_smoke.py"):
        if needle not in stdlib.read_text(encoding="utf-8"):
            fail(f"docs/STDLIB.md missing {needle!r}")
    mods = []
    for f in sorted((ROOT / "lib" / "std").glob("*.anl")):
        m = re.search(r"\(module\s+([^\s\)]+)", f.read_text(encoding="utf-8"))
        if m:
            mods.append(m.group(1))
    mcp_text = read_text("mcp/anlang_mcp.py")
    if f"List {len(mods)} standard library modules" not in mcp_text:
        fail(f"mcp/anlang_mcp.py stdlib module count is not {len(mods)}")
    makefile = read_text("Makefile")
    if not re.search(r"^traits-gat-7d-test\s*:\s*all\s*$", makefile, re.M):
        fail("Makefile missing traits-gat-7d-test target")
    if "python3 tests/traits_gat_7d_smoke.py" not in makefile:
        fail("Makefile traits-gat-7d-test does not run new smoke")
    ci = read_text(".github/workflows/ci.yml")
    if "make traits-gat-7d-test" not in ci:
        fail("CI workflow missing make traits-gat-7d-test step")
    ai_doc = read_text("docs/AI_TOOLING.md")
    if "make traits-gat-7d-test" not in ai_doc:
        fail("docs/AI_TOOLING.md missing make traits-gat-7d-test entry")
    check_sync = read_text("scripts/check_sync.py")
    for needle in ("traits-gat-7d-test", "tests/traits_gat_7d_smoke.py"):
        if needle not in check_sync:
            fail(f"scripts/check_sync.py missing {needle!r}")
    src_parser = read_text("src/text/parser.c")
    src_frontend = read_text("src/text/frontend.c")
    if STALE_TEXT in src_parser or STALE_TEXT in src_frontend:
        fail("compiler source still contains stale GAT rejection text")
    if EMPTY_MSG not in src_parser or EMPTY_MSG not in src_frontend:
        fail("compiler source missing empty GAT parameter diagnostic")
    for rel in (".claude/skills/anlang/SKILL.md",
                ".claude/skills/anlang-dev/SKILL.md"):
        if "traits-gat-7d-test" not in read_text(rel):
            fail(f"{rel} missing traits-gat-7d-test reference")
    SYNC_CHECKS += 1
    DOC_CHECKS += 1


def main():
    test_positive_dual_and_boundaries()
    test_empty_parameter_negatives()
    test_anh_contract()
    test_sanitized_compiler()
    test_docs_and_sync()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if LIBASAN else "ASan/LSan preload unavailable"
    print(f"TRAITS_GAT_7D_OK: {DUAL_COUNT} dual-backend positive checks, "
          f"{BOUNDARY_COUNT} boundary checks, {NEG_COUNT} negative diagnostic "
          f"checks, {CMD_COUNT} command/JSON consistency checks, "
          f"{CONTRACT_COUNT} .anh contract checks, "
          f"{IR_SHA_COUNT} SHA-256 deterministic IR checks, "
          f"{SAN_COUNT} sanitized compiler checks, {DOC_CHECKS} doc checks, "
          f"{SYNC_CHECKS} sync checks, {asan_note}")
    print("traits gat 7d smoke ok")


if __name__ == "__main__":
    main()
