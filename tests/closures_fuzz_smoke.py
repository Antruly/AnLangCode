#!/usr/bin/env python3
"""Stage 6 closure fuzz / negative-corpus gate.

Covers:
- deterministic fixed-seed generation and mutation of closure `.anl` source
  forms: Copy/move/borrow/borrow-mut/unsafe captures, nested closures, malformed
  and truncated capture/parameter lists, invalid types/effects, oversized
  capture/parameter/effect lists, deep list nesting and raw syntax truncation;
  every rejected input must exit 1 with a stable diagnostic code pattern and
  write no IR/binary artifact, while accepted inputs must lower to
  deterministic `emit-llvm`/`lower` output;
- malformed Core `.anlir` closure corpus (closure types, `capture.env`,
  `closure.make`, `call.closure`, `closure.drop`, `capture.get`, `capture.set`;
  invalid forms/arities/types/slots) with stable `E_*` rejection, exit 1, no
  crash and no artifact, plus one Core positive control;
- malformed `.anh` interface corpus imported by an `.anl` consumer: valid
  legacy/native baselines, closure types in public functions/types/consts/trait
  sections, malformed `(closures ...)` segments, invalid/truncated/wrong-version
  structure, malformed types/functions/consts and bad native ABI metadata
  (contract/abi/layout/target/compiler/codegen), each rejected with exit 1,
  stable diagnostic and no artifact (plus `anh --check` where applicable), and a
  bounded fixed-seed mutation pass over valid legacy/native `.anh` seeds;
- bounded deterministic generator of valid closure programs over Copy, move,
  borrow, borrow-mut and unsafe (including rawptr and move) captures: reference
  interpreter vs LLVM native parity with ASan/LSan-preloaded native runs when
  available, two `emit-llvm` SHA-256 agreement, deterministic `lower` output
  and no-closure IR/`.anh` byte stability.
Prints CLOSURES_FUZZ_OK and `closures fuzz smoke ok` on success.
"""
import hashlib
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

# Fixed seeds. Keep in sync with docs/SECURITY_TESTING.md.
CLOSURES_SOURCE_SEED = 0x5EED0F0C
CLOSURES_VALID_SEED = 0x5EED0F0D
CLOSURES_ANH_SEED = 0x5EED0F0E

CASE_TIMEOUT = 5.0
BUILD_TIMEOUT = 180.0
OUTPUT_CAP = 256 * 1024
SOURCE_MUTATIONS = 120
ANH_MUTATIONS = 120
VALID_PROGRAM_COUNT = 14
CORE_LIFT = "anl_closure_fuzz_2ecoreprobe__0"

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-fuzz-", dir="/tmp"))
(TMP / "tmp").mkdir(exist_ok=True)
(TMP / "xdg").mkdir(exist_ok=True)
(TMP / "artifacts").mkdir(exist_ok=True)

DIAG_LINE_RE = re.compile(
    r"^([A-Z][A-Z0-9_]*)\s+\[([A-Z0-9_-]+)\]\s+at\s+\d+:\d+:\s+\S.*$", re.M)
CODE_RE = re.compile(r"^(FORMAT|E_[A-Z0-9_]+)$")

STATS = {
    "source_fixed": 0,
    "source_mutated": 0,
    "source_accepts": 0,
    "source_rejects": 0,
    "core_rejects": 0,
    "core_positives": 0,
    "anh_fixed": 0,
    "anh_mutated": 0,
    "anh_accepts": 0,
    "anh_rejects": 0,
    "valid_positives": 0,
    "stability_checks": 0,
}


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
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE", "ANLANG_CLANG",
                "ANLANG_MINGW_GCC", "ANLANG_RUNTIME_ARCHIVE", "LD_PRELOAD",
                "LD_LIBRARY_PATH", "ASAN_OPTIONS", "UBSAN_OPTIONS"):
        env.pop(key, None)
    env["LC_ALL"] = "C"
    env["TMPDIR"] = str(TMP / "tmp")
    env["XDG_CACHE_HOME"] = str(TMP / "xdg")
    return env


def asan_env():
    env = clean_env()
    if LIBASAN:
        env["LD_PRELOAD"] = LIBASAN
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
        env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    return env


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer",
                   "AddressSanitizer:DEADLYSIGNAL",
                   "UndefinedBehaviorSanitizer", "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr[:2000])


def invoke(args, label, timeout=CASE_TIMEOUT, env=None):
    cmd = [str(a) for a in args]
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT), env=env or clean_env(),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout)
    except subprocess.TimeoutExpired:
        fail(f"{label}: timeout after {timeout}s", " ".join(cmd))
    if len(proc.stdout) + len(proc.stderr) > OUTPUT_CAP:
        fail(f"{label}: output cap exceeded ({OUTPUT_CAP} bytes)",
             " ".join(cmd))
    check_sanitizer(label, proc.stderr)
    if proc.returncode < 0:
        fail(f"{label}: crashed with signal {-proc.returncode}",
             " ".join(cmd), proc.stderr[:2000])
    return proc


def safe_name(label):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", label)


def write_bytes_case(label, filename, data):
    d = TMP / safe_name(label)
    d.mkdir(parents=True, exist_ok=True)
    path = d / filename
    path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


def parse_diagnostic(stderr):
    text = stderr.decode("utf-8", "replace")
    match = DIAG_LINE_RE.search(text)
    if match:
        return match.group(1), match.group(0)
    return None, text.splitlines()[0] if text.splitlines() else ""


def require_reject(label, proc, allow_format=False, expected=None,
                   message=None):
    if proc.returncode != 1:
        fail(f"{label}: expected exit 1, got {proc.returncode}",
             proc.stderr[:2000])
    if proc.stdout:
        fail(f"{label}: rejected input printed stdout", proc.stdout[:500])
    code, line = parse_diagnostic(proc.stderr)
    if code is None or not CODE_RE.match(code):
        fail(f"{label}: missing stable diagnostic code",
             "got: " + repr(line), proc.stderr[:2000])
    if not allow_format and code == "FORMAT":
        fail(f"{label}: expected E_* diagnostic, got FORMAT", line)
    if expected is not None and code != expected:
        fail(f"{label}: diagnostic code mismatch",
             f"expected {expected}, got {code}", line)
    if message is not None:
        text = proc.stderr.decode("utf-8", "replace")
        if message not in text:
            fail(f"{label}: diagnostic message mismatch",
                 f"expected substring {message!r}", line, proc.stderr[:2000])
    return code


def verify_reject_artifacts(label, path, allow_format=False, expected=None,
                            message=None, strict=False,
                            allow_build_diag=False):
    ll = TMP / "artifacts" / (safe_name(label) + ".ll")
    exe = TMP / "artifacts" / (safe_name(label) + ".bin")
    cache = Path(str(exe) + ".anlcache")
    for artifact in (ll, exe, cache):
        if artifact.exists():
            artifact.unlink()
    strict_code = expected if strict else None
    strict_msg = message if strict else None
    r = invoke([ANLANG, "emit-llvm", path, ll], label + "/emit-llvm")
    require_reject(label + "/emit-llvm", r, allow_format=True,
                   expected=strict_code, message=strict_msg)
    if ll.exists():
        fail(f"{label}: emit-llvm wrote artifact on rejection", str(ll))
    r = invoke([ANLANG, "build", path, "-o", exe], label + "/build")
    build_text = r.stderr.decode("utf-8", "replace")
    if (allow_build_diag and r.returncode == 1 and not r.stdout and
            any(tag in build_text for tag in (
                "native library ", "native interface ", "interface check "
                "failed", "interface mismatch"))):
        pass
    else:
        require_reject(label + "/build", r, allow_format=True,
                       expected=strict_code, message=strict_msg)
    for artifact, what in ((exe, "binary"), (cache, "cache")):
        if artifact.exists():
            fail(f"{label}: build wrote {what} on rejection", str(artifact))


def verify_accepted_ir(label, path):
    ll1 = invoke([ANLANG, "emit-llvm", path], label + "/emit-llvm#1")
    if ll1.returncode != 0 or ll1.stderr or not ll1.stdout:
        fail(f"{label}: emit-llvm failed on accepted input",
             ll1.stdout[:500], ll1.stderr[:2000])
    ll2 = invoke([ANLANG, "emit-llvm", path], label + "/emit-llvm#2")
    if ll2.returncode != 0 or ll2.stderr or not ll2.stdout:
        fail(f"{label}: second emit-llvm failed", ll2.stderr[:2000])
    if ll1.stdout != ll2.stdout:
        h1 = hashlib.sha256(ll1.stdout).hexdigest()
        h2 = hashlib.sha256(ll2.stdout).hexdigest()
        fail(f"{label}: emit-llvm output is nondeterministic", h1, h2)
    h = hashlib.sha256(ll1.stdout).hexdigest()
    if path.suffix == ".anl":
        lr1 = invoke([ANLANG, "lower", path], label + "/lower#1")
        if lr1.returncode != 0 or lr1.stderr or not lr1.stdout:
            fail(f"{label}: lower failed on accepted input",
                 lr1.stdout[:500], lr1.stderr[:2000])
        lr2 = invoke([ANLANG, "lower", path], label + "/lower#2")
        if lr2.returncode != 0 or lr2.stderr or not lr2.stdout:
            fail(f"{label}: second lower failed", lr2.stderr[:2000])
        if lr1.stdout != lr2.stdout:
            fail(f"{label}: lower output is nondeterministic")
    return h


# ---------------------------------------------------------------------------
# Source `.anl` grammar and mutation corpus
# ---------------------------------------------------------------------------

def main_module(name, body, fx="alloc", with_struct=False,
                tail="\n    (return (const u32 0))", declare_x=True,
                declare_s=None, struct_def=None):
    decls = ""
    setup = ""
    if with_struct:
        decls = "  " + (struct_def or "(type struct S (field x u32))") + "\n"
    if declare_s is None:
        declare_s = with_struct
    if declare_x:
        setup += "    (let x (const u32 5))\n"
    if declare_s:
        setup += "    (let s (make S (field x (const u32 1))))\n"
    return (
        f"(anl 1\n  (module fuzz.cs_{name})\n{decls}"
        f"  (fn main (params) (ret u32) (effects {fx})\n"
        f"{setup}    {body}{tail}))\n"
    )


def closure_type_program(name, body, fx="alloc"):
    return (
        f"(anl 1\n  (module fuzz.cs_{name})\n"
        f"  (fn apply (params (f (closure (regions r) (params u32) "
        f"(ret u32) (effects) (captures (copy u32))))) (ret u32) "
        f"(effects alloc)\n    {body}\n    (drop f)\n"
        f"    (return (const u32 0)))\n"
        f"  (fn main (params) (ret u32) (effects {fx}) "
        f"(return (const u32 0))))\n"
    )


def build_source_cases():
    """Return curated source corpus entries (name, bytes, expectation, code)."""
    cases = []

    def add(name, source, expect="reject_e", code=None):
        data = source if isinstance(source, bytes) else source.encode("utf-8")
        cases.append((name, data, expect, code))

    # Positive controls spanning every supported capture form.
    add("pos_zero_capture", main_module(
        "pos_zero",
        """(let f (closure (params (y u32)) (ret u32) (effects) (captures)
              (return (add y (const u32 3)))))
    (let r1 (call.fn f (const u32 2)))
    (let r2 (call.fn f (const u32 4)))
    (return (add r1 r2))""", tail=""), expect="accept")
    add("pos_copy_capture", main_module(
        "pos_copy",
        """(let f (closure (params (y u32)) (ret u32) (effects) (captures x)
              (return (add x y))))
    (let r (call.fn f (const u32 7)))
    (drop f)
    (return r)""", tail=""), expect="accept")
    add("pos_move_capture", main_module(
        "pos_move",
        """(let f (closure (params) (ret u32) (effects) (captures (move x))
              (set x (add x (const u32 1)))
              (return x)))
    (let r (call.fn f))
    (drop f)
    (return r)""", tail=""), expect="accept")
    add("pos_borrow_capture", main_module(
        "pos_borrow",
        """(let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x))))
    (let r (call.fn f))
    (drop f)
    (return r)""", tail=""), expect="accept")
    add("pos_borrow_mut_capture", main_module(
        "pos_borrow_mut",
        """(let f (closure (params) (ret u32) (effects) (captures (borrow-mut x))
              (write x (add (deref x) (const u32 2)))
              (return (deref x))))
    (let r (call.fn f))
    (drop f)
    (return r)""", tail=""), expect="accept")
    add("pos_unsafe_capture", main_module(
        "pos_unsafe",
        """(let f (closure (safety unsafe) (params) (ret u32) (effects)
              (captures x)
              (return (add x (const u32 1)))))
    (let r (unsafe (call.fn f)))
    (drop f)
    (return r)""", tail=""), expect="accept")
    add("pos_mixed_capture", main_module(
        "pos_mixed",
        """(let f (closure (params (y u32)) (ret u32) (effects)
              (captures x (move s))
              (set s (make S (field x (add (get s x) y))))
              (return (add x (get s x)))))
    (let r (call.fn f (const u32 2)))
    (drop f)
    (return r)""", with_struct=True, tail=""), expect="accept")
    add("pos_nested_move", main_module(
        "pos_nested",
        """(let inner (closure (params) (ret u32) (effects) (captures (move s))
              (set s (make S (field x (add (get s x) (const u32 1)))))
              (return (get s x))))
    (let outer (closure (params) (ret u32) (effects) (captures (move inner))
              (let a (call.fn inner))
              (let b (call.fn inner))
              (return (add a b))))
    (let r (call.fn outer))
    (drop outer)
    (return r)""", with_struct=True, tail=""), expect="accept")

    # Balanced malformed closure grammar/captures/types/effects.
    add("grammar_missing_params", main_module(
        "grammar_missing_params",
        "(let f (closure (ret u32) (effects) (captures x) (return x)))"
        "\n    (drop f)"), code="E_TYPE_INVALID")
    add("grammar_missing_ret", main_module(
        "grammar_missing_ret",
        "(let f (closure (params) (effects) (captures x) (return x)))"
        "\n    (drop f)"), code="E_TYPE_INVALID")
    add("grammar_missing_effects", main_module(
        "grammar_missing_effects",
        "(let f (closure (params) (ret u32) (captures x) (return x)))"
        "\n    (drop f)"), code="E_TYPE_INVALID")
    add("grammar_missing_captures", main_module(
        "grammar_missing_captures",
        "(let f (closure (params) (ret u32) (effects) (return x)))"
        "\n    (drop f)"), code="E_TYPE_INVALID")
    add("grammar_wrong_clause_order", main_module(
        "grammar_wrong_clause_order",
        "(let f (closure (ret u32) (params) (effects) (captures x) (return x)))"
        "\n    (drop f)"), code="E_TYPE_INVALID")
    add("grammar_bad_safety_empty", main_module(
        "grammar_bad_safety_empty",
        "(let f (closure (safety) (params) (ret u32) (effects) (captures x)"
        " (return x)))\n    (drop f)"), code="E_TYPE_INVALID")
    add("grammar_bad_safety_safe", main_module(
        "grammar_bad_safety_safe",
        "(let f (closure (safety safe) (params) (ret u32) (effects)"
        " (captures x) (return x)))\n    (drop f)"), code="E_TYPE_INVALID")
    add("grammar_bad_safety_extra", main_module(
        "grammar_bad_safety_extra",
        "(let f (closure (safety unsafe unsafe) (params) (ret u32) (effects)"
        " (captures x) (return x)))\n    (drop f)"), code="E_TYPE_INVALID")
    add("grammar_closure_regions", main_module(
        "grammar_closure_regions",
        "(let f (closure (regions r) (params) (ret u32) (effects)"
        " (captures x) (return x)))\n    (drop f)"), code="E_UNSUPPORTED")
    add("grammar_closure_export", main_module(
        "grammar_closure_export",
        "(let f (closure (export c) (params) (ret u32) (effects)"
        " (captures x) (return x)))\n    (drop f)"), code="E_UNSUPPORTED")
    add("grammar_closure_type_params", main_module(
        "grammar_closure_type_params",
        "(let f (closure (type-params (T)) (params) (ret u32) (effects)"
        " (captures x) (return x)))\n    (drop f)"), code="E_UNSUPPORTED")
    add("params_missing_type", main_module(
        "params_missing_type",
        "(let f (closure (params (y)) (ret u32) (effects) (captures x)"
        " (return x)))\n    (drop f)"), code="E_TYPE_INVALID")
    add("params_extra_type", main_module(
        "params_extra_type",
        "(let f (closure (params (y u32 u64)) (ret u32) (effects)"
        " (captures x) (return x)))\n    (drop f)"), code="E_TYPE_INVALID")
    add("params_atom", main_module(
        "params_atom",
        "(let f (closure (params y) (ret u32) (effects) (captures x)"
        " (return x)))\n    (drop f)"), code="E_TYPE_INVALID")
    add("params_duplicate", main_module(
        "params_duplicate",
        "(let f (closure (params (y u32) (y u32)) (ret u32) (effects)"
        " (captures x) (return x)))\n    (drop f)"), code="E_DUPLICATE_NAME")
    add("params_unknown_type", main_module(
        "params_unknown_type",
        "(let f (closure (params (y bogus)) (ret u32) (effects)"
        " (captures x) (return x)))\n    (drop f)"), code="E_UNKNOWN_NAME")
    add("ret_unknown_type", main_module(
        "ret_unknown_type",
        "(let f (closure (params) (ret bogus) (effects) (captures x)"
        " (return x)))\n    (drop f)"), code="E_TYPE_INVALID")
    add("ret_empty", main_module(
        "ret_empty",
        "(let f (closure (params) (ret) (effects) (captures x) (return x)))"
        "\n    (drop f)"), code="E_TYPE_INVALID")
    add("effects_unknown", main_module(
        "effects_unknown",
        "(let f (closure (params) (ret u32) (effects bogus) (captures x)"
        " (return x)))\n    (drop f)"), code="E_TYPE_INVALID")
    add("effects_duplicate", main_module(
        "effects_duplicate",
        "(let f (closure (params) (ret u32) (effects io io) (captures x)"
        " (return x)))\n    (drop f)"), code="E_TYPE_INVALID")

    # Malformed/truncated capture lists (balanced) and nested list shapes.
    for label, cap in (
            ("capture_clone_mode", "(clone x)"),
            ("capture_copy_mode", "(copy x)"),
            ("capture_move_no_name", "(move)"),
            ("capture_borrow_no_name", "(borrow)"),
            ("capture_borrow_mut_no_name", "(borrow-mut)"),
            ("capture_move_extra", "(move x y)"),
            ("capture_borrow_extra", "(borrow x x)"),
            ("capture_move_field", "(move (get s x))"),
            ("capture_borrow_field", "(borrow (get s x))"),
            ("capture_nested_list", "((move x))"),
            ("capture_nested_too_deep", "(move (move (move x)))")):
        add(label, main_module(
            label,
            f"(let f (closure (params) (ret u32) (effects) (captures {cap})"
            f" (return x)))\n    (drop f)", with_struct=True),
            code="E_TYPE_INVALID")
    add("capture_unknown", main_module(
        "capture_unknown",
        "(let f (closure (params) (ret u32) (effects) (captures z)"
        " (return (const u32 0))))\n    (drop f)"), code="E_UNKNOWN_NAME")
    add("capture_dup_bare", main_module(
        "capture_dup_bare",
        "(let f (closure (params) (ret u32) (effects) (captures x x)"
        " (return x)))\n    (drop f)"), code="E_DUPLICATE_NAME")
    add("capture_dup_move_bare", main_module(
        "capture_dup_move_bare",
        "(let f (closure (params) (ret u32) (effects) (captures (move x) x)"
        " (return x)))\n    (drop f)"), code="E_DUPLICATE_NAME")
    add("capture_dup_borrow_move", main_module(
        "capture_dup_borrow_move",
        "(let f (closure (params) (ret u32) (effects)"
        " (captures (borrow x) (move x)) (return x)))\n    (drop f)"),
        code="E_DUPLICATE_NAME")
    add("capture_dup_borrow_mut_borrow", main_module(
        "capture_dup_borrow_mut_borrow",
        "(let f (closure (params) (ret u32) (effects)"
        " (captures (borrow-mut x) (borrow x)) (return (const u32 0))))"
        "\n    (drop f)"), code="E_DUPLICATE_NAME")
    add("capture_dup_with_param", main_module(
        "capture_dup_with_param",
        "(let f (closure (params (x u32)) (ret u32) (effects) (captures x)"
        " (return x)))\n    (drop f)"), code="E_DUPLICATE_NAME")
    add("capture_noncopy_bare", main_module(
        "capture_noncopy_bare",
        "(let f (closure (params) (ret u32) (effects) (captures s)"
        " (return (const u32 0))))\n    (drop f)", with_struct=True),
        code="E_TYPE_INVALID")

    # Ownership, loans, mutation and effect negatives.
    add("mut_copy_set", main_module(
        "mut_copy_set",
        "(let f (closure (params) (ret u32) (effects) (captures x)"
        " (set x (const u32 2)) (return x)))\n    (drop f)"),
        code="E_TYPE_INVALID")
    add("mut_copy_drop", main_module(
        "mut_copy_drop",
        "(let f (closure (params) (ret u32) (effects) (captures x)"
        " (drop x) (return x)))\n    (drop f)"), code="E_TYPE_INVALID")
    add("borrow_set", main_module(
        "borrow_set",
        "(let f (closure (params) (ret u32) (effects) (captures (borrow x))"
        " (set x (const u32 2)) (return (deref x))))\n    (drop f)"),
        code="E_TYPE_INVALID")
    add("borrow_write", main_module(
        "borrow_write",
        "(let f (closure (params) (ret u32) (effects) (captures (borrow x))"
        " (write x (const u32 2)) (return (const u32 0))))\n    (drop f)"),
        code="E_TYPE_INVALID")
    add("borrow_drop", main_module(
        "borrow_drop",
        "(let f (closure (params) (ret u32) (effects) (captures (borrow x))"
        " (drop x) (return (const u32 0))))\n    (drop f)"),
        code="E_TYPE_INVALID")
    add("borrow_mut_value", main_module(
        "borrow_mut_value",
        "(let f (closure (params) (ret u32) (effects)"
        " (captures (borrow-mut x)) (let y x) (return y)))\n    (drop f)"),
        code="E_UNSUPPORTED")
    add("borrow_mut_set", main_module(
        "borrow_mut_set",
        "(let f (closure (params) (ret u32) (effects)"
        " (captures (borrow-mut x)) (set x (const u32 2))"
        " (return (deref x))))\n    (drop f)"), code="E_TYPE_INVALID")
    add("borrow_mut_drop", main_module(
        "borrow_mut_drop",
        "(let f (closure (params) (ret u32) (effects)"
        " (captures (borrow-mut x)) (drop x) (return (const u32 0))))"
        "\n    (drop f)"), code="E_UNSUPPORTED")
    add("borrow_mut_reborrow_conflict", main_module(
        "borrow_mut_reborrow_conflict",
        "(let f (closure (params) (ret u32) (effects)"
        " (captures (borrow-mut x))"
        " (let r (with-borrow-mut x b (do (write x (const u32 2))"
        " (deref b)))) (return r)))\n    (drop f)"),
        code="E_LOAN_CONFLICT")
    add("nested_inner_capture_by_outer", main_module(
        "nested_inner_capture_by_outer",
        "(let f (closure (params) (ret u32) (effects alloc)"
        " (captures (borrow-mut x))"
        " (let g (closure (params) (ret u32) (effects)"
        " (captures (borrow-mut x)) (return (deref x))))"
        " (let h (closure (params) (ret u32) (effects)"
        " (captures (move g)) (return (call.fn g))))"
        " (let v (call.fn h)) (drop h) (return v)))"
        "\n    (drop f)"),
        code="E_UNSUPPORTED")
    add("nested_inner_missing_alloc", main_module(
        "nested_inner_missing_alloc",
        "(let f (closure (params) (ret u32) (effects)"
        " (captures (borrow-mut x))"
        " (let g (closure (params) (ret u32) (effects)"
        " (captures (borrow-mut x)) (return (deref x))))"
        " (drop g) (return (deref x))))\n    (drop f)"),
        code="E_EFFECT_MISMATCH")
    add("move_out_return", main_module(
        "move_out_return",
        "(let f (closure (params) (ret S) (effects) (captures (move s))"
        " (return s)))\n    (drop f)", with_struct=True),
        code="E_TYPE_INVALID")
    add("unsafe_no_captures", main_module(
        "unsafe_no_captures",
        "(let f (closure (safety unsafe) (params) (ret u32) (effects)"
        " (captures) (return (const u32 0))))\n    (drop f)",
        fx=""), code="E_UNSUPPORTED")
    add("safe_rawptr_param", main_module(
        "safe_rawptr_param",
        "(let f (closure (params (p (rawptr u32))) (ret u32) (effects)"
        " (captures) (return (const u32 0))))\n    (return (const u32 0))",
        fx="", tail=""), code="E_TYPE_INVALID")
    add("safe_rawptr_capture", main_module(
        "safe_rawptr_capture",
        """(let p (unsafe (addr x)))
    (let f (closure (params) (ret u32) (effects) (captures p)
              (return (const u32 0))))
    (drop f)""", tail="\n    (return (const u32 0))"), code="E_TYPE_INVALID")
    add("missing_alloc", main_module(
        "missing_alloc",
        "(let f (closure (params) (ret u32) (effects) (captures x)"
        " (return x)))\n    (drop f)", fx=""), code="E_EFFECT_MISMATCH")
    add("body_effect", main_module(
        "body_effect",
        "(let f (closure (params) (ret u32) (effects) (captures x)"
        " (println \"hi\") (return x)))\n    (drop f)"),
        code="E_EFFECT_MISMATCH")
    add("call_effect", main_module(
        "call_effect",
        """(let f (closure (params) (ret u32) (effects io) (captures x)
              (println "hi")
              (return x)))
    (let r (call.fn f))
    (drop f)
    (return r)""", tail="", fx="alloc"),
        code="E_EFFECT_MISMATCH")
    add("unconsumed", main_module(
        "unconsumed",
        "(let f (closure (params) (ret u32) (effects) (captures x)"
        " (return x)))"), code="E_UNCONSUMED_VALUE")
    add("drop_no_capture", main_module(
        "drop_no_capture",
        "(let f (closure (params) (ret u32) (effects) (captures)"
        " (return (const u32 0))))\n    (drop f)", fx=""),
        code="E_LINEAR_DROP")
    add("use_after_move", main_module(
        "use_after_move",
        """(let f (closure (params) (ret u32) (effects) (captures (move x))
              (return x)))
    (let y (add x (const u32 1)))
    (drop f)
    (return y)""", tail=""), code="E_INIT_READ")
    add("double_drop", main_module(
        "double_drop",
        "(let f (closure (params) (ret u32) (effects) (captures (move x))"
        " (return x)))\n    (drop f)\n    (drop f)"), code="E_INIT_READ")
    add("call_after_drop", main_module(
        "call_after_drop",
        """(let f (closure (params) (ret u32) (effects) (captures (move x))
              (return x)))
    (drop f)
    (let r (call.fn f))
    (return r)""", tail=""), code="E_INIT_READ")
    add("borrow_source_set_live", main_module(
        "borrow_source_set_live",
        """(let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x))))
    (set x (const u32 2))
    (drop f)
    (return x)""", tail=""), code="E_LOAN_CONFLICT")
    add("borrow_mut_source_read_live", main_module(
        "borrow_mut_source_read_live",
        """(let f (closure (params) (ret u32) (effects)
              (captures (borrow-mut x))
              (return (deref x))))
    (let y x)
    (drop f)
    (return y)""", tail=""), code="E_LOAN_CONFLICT")
    add("unsafe_call_safe_ctx", main_module(
        "unsafe_call_safe_ctx",
        """(let f (closure (safety unsafe) (params) (ret u32) (effects)
              (captures x)
              (return x)))
    (let r (call.fn f))
    (drop f)
    (return r)""", tail=""),
        code="E_UNSAFE_CONTEXT")
    add("closure_body_missing_return", main_module(
        "closure_body_missing_return",
        "(let f (closure (params) (ret u32) (effects) (captures x)))"
        "\n    (drop f)"), code="E_TYPE_INVALID")

    # Escape, cross-function, handle and closure-type forms.
    add("borrow_return_escape", '''(anl 1
  (module fuzz.cs_escape)
  (fn make (params)
    (ret (closure (regions r) (params) (ret u32) (effects)
                  (captures (borrow r u32))))
    (effects alloc)
    (let x (const u32 1))
    (return (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x)))))
  (fn main (params) (ret u32) (effects) (abort)))
''', code="E_REGION_ESCAPE")
    add("borrow_mut_return_escape", '''(anl 1
  (module fuzz.cs_escape_mut)
  (fn make (params)
    (ret (closure (regions r) (params) (ret u32) (effects)
                  (captures (borrow-mut r u32))))
    (effects alloc)
    (let x (const u32 1))
    (return (closure (params) (ret u32) (effects)
              (captures (borrow-mut x))
              (return (deref x)))))
  (fn main (params) (ret u32) (effects) (abort)))
''', code="E_REGION_ESCAPE")
    add("borrow_mut_cross_fn", '''(anl 1
  (module fuzz.cs_cross)
  (fn apply
    (params (f (closure (regions r) (params) (ret u32) (effects)
                        (captures (borrow-mut r u32)))))
    (ret u32) (effects alloc)
    (let v (call.fn f))
    (drop f)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects)
              (captures (borrow-mut x))
              (return (deref x))))
    (let r (call apply f))
    (drop f)
    (return r)))
''', code="E_INIT_READ")
    add("own_borrow_capture", '''(anl 1
  (module fuzz.cs_own)
  (fn use (params (h (own u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow h))
              (return (const u32 0))))
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', expect="accept")
    add("own_borrow_mut_handle_move_conflict", '''(anl 1
  (module fuzz.cs_own_move)
  (fn use (params (h (own u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (return (const u32 0))))
    (let h2 h)
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', code="E_LOAN_CONFLICT")
    add("shared_borrow_mut_capture", '''(anl 1
  (module fuzz.cs_shared)
  (fn use (params (h (shared u32))) (ret u32) (effects alloc)
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut h))
              (return (const u32 0))))
    (drop f)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', code="E_TYPE_INVALID")
    add("closure_type_missing_captures", closure_type_program(
        "closure_type_missing_captures", "(return (const u32 0))"),
        code="E_TYPE_INVALID")
    add("closure_type_empty_captures", '''(anl 1
  (module fuzz.cs_type_empty)
  (fn apply
    (params (f (closure (params u32) (ret u32) (effects) (captures))))
    (ret u32) (effects)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', code="E_TYPE_INVALID")
    add("closure_type_malformed_capture", '''(anl 1
  (module fuzz.cs_type_badcap)
  (fn apply
    (params (f (closure (params u32) (ret u32) (effects)
                        (captures (clone u32)))))
    (ret u32) (effects)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', code="E_TYPE_INVALID")
    add("closure_type_unknown_region", '''(anl 1
  (module fuzz.cs_type_region)
  (fn apply
    (params (f (closure (regions r) (params u32) (ret u32) (effects)
                        (captures (borrow q u32)))))
    (ret u32) (effects)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', code="E_UNKNOWN_NAME")
    add("closure_type_bad_effect", '''(anl 1
  (module fuzz.cs_type_effect)
  (fn apply
    (params (f (closure (params u32) (ret u32) (effects bogus)
                        (captures (copy u32)))))
    (ret u32) (effects)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', code="E_TYPE_INVALID")

    # Oversized length/depth boundaries.
    for n in (33, 64, 129):
        caps = " ".join("x" for _ in range(n))
        add(f"bounds_captures_{n}", main_module(
            f"bounds_captures_{n}",
            f"(let f (closure (params) (ret u32) (effects) (captures {caps})"
            f" (return x)))\n    (drop f)"), code="E_TYPE_INVALID")
    params129 = " ".join(f"(p{i} u32)" for i in range(129))
    add("bounds_params_129", main_module(
        "bounds_params_129",
        f"(let f (closure (params {params129}) (ret u32) (effects)"
        f" (captures x) (return x)))\n    (drop f)"), code="E_TYPE_INVALID")
    effs = " ".join("io" for _ in range(33))
    add("bounds_effects_33", main_module(
        "bounds_effects_33",
        f"(let f (closure (params) (ret u32) (effects {effs}) (captures x)"
        f" (return x)))\n    (drop f)"), code="E_TYPE_INVALID")
    effs = " ".join("bogus" for _ in range(80))
    add("bounds_effects_80_unknown", main_module(
        "bounds_effects_80_unknown",
        f"(let f (closure (params) (ret u32) (effects {effs}) (captures x)"
        f" (return x)))\n    (drop f)"), code="E_TYPE_INVALID")
    longname = "z" * 512
    add("bounds_long_capture_name", main_module(
        "bounds_long_capture_name",
        f"(let f (closure (params) (ret u32) (effects) (captures {longname})"
        f" (return x)))\n    (drop f)"), code="E_UNKNOWN_NAME")
    for depth in (256, 512):
        inner = "(const u32 1)"
        for _ in range(depth):
            inner = f"(add {inner} (const u32 1))"
        add(f"bounds_deep_{depth}", main_module(
            f"bounds_deep_{depth}",
            f"(let f (closure (params) (ret u32) (effects) (captures x)"
            f" (return {inner})))\n    (drop f)"), expect="reject_syntax")
    inner = "(const u32 1)"
    for _ in range(64):
        inner = f"(add {inner} (const u32 1))"
    add("bounds_deep_64_accept", main_module(
        "bounds_deep_64",
        f"(let f (closure (params) (ret u32) (effects) (captures x)"
        f" (return {inner})))\n    (drop f)"), expect="accept")

    # Raw truncated/unbalanced closure syntax (stable FORMAT diagnostics).
    add("trunc_captures", '''(anl 1 (module fuzz.cs_trunc1)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures x
    (return (const u32 0))))
''', expect="reject_syntax")
    add("trunc_params", '''(anl 1 (module fuzz.cs_trunc2)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params (y u32) (ret u32) (effects) (captures x)
      (return x)))
    (drop f)
    (return (const u32 0))))
''', expect="reject_syntax")
    add("trunc_capture_entry", '''(anl 1 (module fuzz.cs_trunc3)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (move x
      (return x)))
    (drop f)
    (return (const u32 0))))
''', expect="reject_syntax")
    add("unterminated_string", '''(anl 1 (module fuzz.cs_trunc4)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures x)
      (println "oops)
      (return x)))
    (drop f)
    (return (const u32 0))))
''', expect="reject_syntax")
    add("unterminated_comment", '''(anl 1 (module fuzz.cs_trunc5)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures x)
      #| oops
      (return x)))
    (drop f)
    (return (const u32 0))))
''', expect="reject_syntax")
    add("trunc_at_eof", '''(anl 1 (module fuzz.cs_trunc6)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures x)
      (return x)))
    (drop f)
    (return''', expect="reject_syntax")
    add("nul_in_closure", b'''(anl 1 (module fuzz.cs_nul)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures x) (return x)))
\x00    (drop f)
    (return (const u32 0))))
''', expect="reject_syntax")
    add("invalid_utf8_in_comment", b'''(anl 1 (module fuzz.cs_utf8)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    #| \xff\xfe |#
    (let f (closure (params) (ret u32) (effects) (captures x) (return x)))
    (drop f)
    (return (const u32 0))))
''', expect="accept")

    return cases


def source_seed_programs():
    """Closure source seeds for the deterministic mutation pass."""
    return [
        b'''(anl 1
  (module fuzz.seed_copy)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (params (y u32)) (ret u32) (effects) (captures x)
              (return (add x y))))
    (let r (call.fn f (const u32 7)))
    (drop f)
    (return r)))
''',
        b'''(anl 1
  (module fuzz.seed_move)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 1))
    (let f (closure (params) (ret u32) (effects) (captures (move x))
              (set x (add x (const u32 1)))
              (return x)))
    (let r (call.fn f))
    (drop f)
    (return r)))
''',
        b'''(anl 1
  (module fuzz.seed_borrow)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 3))
    (let f (closure (params) (ret u32) (effects) (captures (borrow x))
              (return (deref x))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''',
        b'''(anl 1
  (module fuzz.seed_borrow_mut)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 3))
    (let f (closure (params) (ret u32) (effects)
              (captures (borrow-mut x))
              (write x (add (deref x) (const u32 2)))
              (return (deref x))))
    (let r (call.fn f))
    (drop f)
    (return r)))
''',
        b'''(anl 1
  (module fuzz.seed_unsafe)
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 5))
    (let f (closure (safety unsafe) (params) (ret u32) (effects)
              (captures x)
              (return (add x (const u32 1)))))
    (let r (unsafe (call.fn f)))
    (drop f)
    (return r)))
''',
        b'''(anl 1
  (module fuzz.seed_zero)
  (fn main (params) (ret u32) (effects alloc)
    (let f (closure (params (y u32)) (ret u32) (effects) (captures)
              (return (add y (const u32 3)))))
    (let r (call.fn f (const u32 2)))
    (return r)))
''',
        b'''(anl 1
  (module fuzz.seed_mixed)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let k (const u32 4))
    (let s (make S (field x (const u32 6))))
    (let f (closure (params (z u32)) (ret u32) (effects)
              (captures k (move s))
              (set s (make S (field x (add (get s x) z))))
              (return (add k (get s x)))))
    (let r (call.fn f (const u32 2)))
    (drop f)
    (return r)))
''',
        b'''(anl 1
  (module fuzz.seed_nested)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects alloc)
    (let s (make S (field x (const u32 4))))
    (let inner (closure (params) (ret u32) (effects) (captures (move s))
                  (set s (make S (field x (add (get s x) (const u32 1)))))
                  (return (get s x))))
    (let outer (closure (params) (ret u32) (effects)
                  (captures (move inner))
                  (let a (call.fn inner))
                  (let b (call.fn inner))
                  (return (add a b))))
    (let r (call.fn outer))
    (drop outer)
    (return r)))
''',
        b'''(anl 1
  (module fuzz.seed_type)
  (fn apply
    (params (f (closure (regions r) (params u32) (ret u32) (effects)
                        (captures (copy u32)))))
    (ret u32) (effects)
    (let v (call.fn f (const u32 1)))
    (drop f)
    (return v))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u32 2))
    (let f (closure (params (y u32)) (ret u32) (effects) (captures x)
              (return (add x y))))
    (return (call apply f))))
''',
    ]


MUTATION_TOKENS = [
    b"(", b")", b"()", b"(captures", b"(move", b"(borrow", b"(borrow-mut",
    b"(safety unsafe)", b"x", b"y", b"u32", b"io", b"alloc", b"bogus",
    b"#|", b"|#", b'"unterminated', b"(const u32 999999999999999999999)",
    b"(", b")", b"let", b"drop", b"return", b"unsafe", b"set", b"write",
    b"deref", b"move", b"borrow", b"borrow-mut", b"regions", b"r", b"\\",
    b"\x00", b"\xff",
]


def mutate_source(rng, src):
    data = bytearray(src)
    mode = rng.randrange(5)
    if mode == 0:
        pos = rng.randrange(len(data) + 1)
        tok = rng.choice(MUTATION_TOKENS)
        data[pos:pos] = tok
    elif mode == 1 and data:
        pos = rng.randrange(len(data))
        end = min(len(data), pos + rng.randrange(1, 25))
        del data[pos:end]
    elif mode == 2 and data:
        pos = rng.randrange(len(data))
        end = min(len(data), pos + rng.randrange(1, 12))
        data[pos:end] = rng.choice(MUTATION_TOKENS)
    elif mode == 3 and data:
        data = data[:rng.randrange(len(data) + 1)]
    else:
        pos = rng.randrange(len(data) + 1)
        data[pos:pos] = bytes([rng.randrange(256)])
    return bytes(data)


def run_source_corpus():
    started = time.monotonic()
    fixed_cases = build_source_cases()
    for idx, (name, data, expect, code) in enumerate(fixed_cases):
        path = write_bytes_case("curated_" + name, "main.anl", data)
        r = invoke([ANLANG, "check", path], "source/" + name)
        if expect == "accept":
            if r.returncode != 0 or r.stderr or b"check ok:" not in r.stdout:
                fail(f"source/{name}: positive control rejected",
                     r.stdout[:500], r.stderr[:2000])
            verify_accepted_ir("source/" + name, path)
            STATS["source_accepts"] += 1
        else:
            allow_format = expect == "reject_syntax"
            require_reject("source/" + name, r, allow_format, code)
            verify_reject_artifacts("source/" + name, path, allow_format, code)
            STATS["source_rejects"] += 1
        STATS["source_fixed"] += 1

    rng = random.Random(CLOSURES_SOURCE_SEED)
    seeds = source_seed_programs()
    for idx in range(SOURCE_MUTATIONS):
        src = mutate_source(rng, seeds[idx % len(seeds)])
        label = f"mut_{idx:03d}"
        path = write_bytes_case("mutation_" + label, "main.anl", src)
        r = invoke([ANLANG, "check", path], "source/" + label)
        if r.returncode == 0:
            if r.stderr or b"check ok:" not in r.stdout:
                fail(f"source/{label}: accepted mutant check output invalid",
                     r.stdout[:500], r.stderr[:2000])
            verify_accepted_ir("source/" + label, path)
            STATS["source_accepts"] += 1
        else:
            require_reject("source/" + label, r, allow_format=True)
            verify_reject_artifacts("source/" + label, path,
                                    allow_format=True)
            STATS["source_rejects"] += 1
        STATS["source_mutated"] += 1

    elapsed = time.monotonic() - started
    print(f"source corpus ok: fixed={len(fixed_cases)} "
          f"mutated={SOURCE_MUTATIONS} seed=0x{CLOSURES_SOURCE_SEED:x} "
          f"elapsed={elapsed:.2f}s")


# ---------------------------------------------------------------------------
# Malformed Core `.anlir` closure corpus
# ---------------------------------------------------------------------------

def lift_fn(symbol=CORE_LIFT, env="(capture-env (copy u32))",
            extra_params=" (y u32)", ret="u32", effects="", extra="",
            locals_="(c u32)", body=None):
    if body is None:
        if extra_params:
            body = (
                "(let %0 (capture.get $env 0)) (store $c %0) "
                "(let %1 (copy $c)) (let %2 (copy $y)) "
                "(let %3 (arith wrap add u32 %1 %2)) "
                "(drop $c) (drop $y) (return %3)")
        else:
            body = (
                "(let %0 (capture.get $env 0)) (store $c %0) "
                "(let %1 (copy $c)) (return %1)")
    return (
        f"(fn {symbol}\n"
        f"      (params (env {env}){extra_params})\n"
        f"      (ret {ret})\n"
        f"      (effects {effects})\n"
        f"      {extra}\n"
        f"      (locals {locals_})\n"
        f"      (blocks (block @entry {body})))"
    )


def core_module(main_locals, main_body, *, name="fuzz.coreprobe",
                main_params="", main_effects="alloc", types="",
                lift=None, tail=True):
    types_form = f"(types {types})" if types else ""
    lift_form = lift if lift is not None else lift_fn()
    tail_form = ""
    if tail:
        tail_form = "\n          (let %90 (const u32 0))\n          (return %90)"
    return (
        f"(anlir 1\n"
        f"  (module {name})\n"
        f"  {types_form}\n"
        f"  (functions\n"
        f"    (fn main\n"
        f"      (params {main_params})\n"
        f"      (ret u32)\n"
        f"      (effects {main_effects})\n"
        f"      (locals {main_locals})\n"
        f"      (blocks\n"
        f"        (block @entry\n"
        f"          {main_body}{tail_form})))\n"
        f"    {lift_form}))\n"
    )


def core_valid_main_body():
    return (
        "(let %0 (const u32 5))\n"
        "          (store $x %0)\n"
        "          (let %1 (capture.env (copy $x)))\n"
        "          (let %2 (closure.make %1 "
        f"{CORE_LIFT}))\n"
        "          (store $f %2)\n"
        "          (let %3 (const u32 7))\n"
        "          (let %4 (call.closure $f %3))\n"
        "          (closure.drop $f)\n"
        "          (return %4)")


def build_core_cases():
    cases = []

    def add(name, source, code):
        cases.append((name, source.encode("utf-8"), code))

    def type_case(name, ty, code, extra=""):
        add(name, core_module(
            "(x u32)", "", main_params=f"(f {ty})" + extra), code)

    # Closure type forms.
    type_case("type_missing_captures",
              "(closure (params u32) (ret u32) (effects))",
              "E_TYPE_INVALID")
    type_case("type_empty_captures",
              "(closure (params u32) (ret u32) (effects) (captures))",
              "E_TYPE_INVALID")
    type_case("type_bad_capture_mode",
              "(closure (params u32) (ret u32) (effects) "
              "(captures (clone u32)))", "E_TYPE_INVALID")
    type_case("type_copy_capture_arity",
              "(closure (params u32) (ret u32) (effects) "
              "(captures (copy)))", "E_TYPE_INVALID")
    type_case("type_borrow_capture_arity",
              "(closure (params u32) (ret u32) (effects) "
              "(captures (borrow r)))", "E_TYPE_INVALID")
    type_case("type_borrow_unknown_region",
              "(closure (regions r) (params u32) (ret u32) (effects) "
              "(captures (borrow q u32)))", "E_UNKNOWN_NAME")
    type_case("type_duplicate_region",
              "(closure (regions r r) (params u32) (ret u32) (effects) "
              "(captures (borrow r u32)))", "E_DUPLICATE_NAME")
    type_case("type_reserved_region",
              "(closure (regions frame) (params u32) (ret u32) (effects) "
              "(captures (borrow frame u32)))", "E_TYPE_INVALID")
    type_case("type_rawptr_safe",
              "(closure (params u32) (ret u32) (effects) "
              "(captures (copy (ptr u32))))", "E_TYPE_INVALID")
    type_case("type_rawptr_unsafe_nocap",
              "(closure (safety unsafe) (params u32) (ret u32) (effects) "
              "(captures))", "E_UNSUPPORTED")
    type_case("type_copy_noncopy",
              "(closure (params u32) (ret u32) (effects) "
              "(captures (copy (array u32 2))))", "E_TYPE_INVALID")
    type_case("type_borrow_mut_shared",
              "(closure (regions r) (params u32) (ret u32) (effects) "
              "(captures (borrow-mut r (shared u32))))", "E_TYPE_INVALID")
    type_case("type_unknown_capture_type",
              "(closure (params u32) (ret u32) (effects) "
              "(captures (copy bogus)))", "E_UNKNOWN_NAME")
    type_case("type_type_params",
              "(closure (type-params (T)) (params u32) (ret u32) (effects) "
              "(captures (copy u32)))", "E_TYPE_INVALID")
    type_case("type_bad_safety",
              "(closure (safety safe) (params u32) (ret u32) (effects) "
              "(captures (copy u32)))", "E_TYPE_INVALID")
    type_case("type_malformed_ret",
              "(closure (params u32) (ret) (effects) "
              "(captures (copy u32)))", "E_TYPE_INVALID")
    type_case("type_extra_clause",
              "(closure (params u32) (ret u32) (effects) "
              "(captures (copy u32)) (regions r))", "E_TYPE_INVALID")
    type_case("type_malformed_capture_env", "(capture-env)",
              "E_TYPE_INVALID")

    # capture.env operands.
    add("env_bad_mode", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(let %1 (capture.env (clone $x)))"), "E_TYPE_INVALID")
    add("env_copy_missing_place", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(let %1 (capture.env (copy)))"), "E_TYPE_INVALID")
    add("env_borrow_missing_place", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(let %1 (capture.env (borrow)))"), "E_TYPE_INVALID")
    add("env_nonlocal_place", core_module(
        "(p P)",
        "(let %0 (const u32 1)) "
        "(let %1 (capture.env (borrow r (field $p x))))",
        types="(type struct P (field x u32))"), "E_TYPE_INVALID")
    add("env_copy_noncopy", core_module(
        "(p P)",
        "(let %0 (const u32 1)) "
        "(let %1 (make.struct P (field x %0))) "
        "(store $p %1) (let %2 (capture.env (copy $p)))",
        types="(type struct P (field x u32))"), "E_TYPE_INVALID")
    add("env_unknown_local", core_module(
        "(x u32)", "(let %0 (capture.env (copy $nope)))"), "E_UNKNOWN_NAME")
    add("env_borrow_mut_shared", core_module(
        "",
        "(let %0 (capture.env (borrow-mut r $h)))",
        main_params="(h (shared u32))"), "E_TYPE_INVALID")

    # closure.make forms.
    add("make_non_env", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        f"(let %1 (closure.make %0 {CORE_LIFT}))"), "E_TYPE_INVALID")
    add("make_bad_symbol", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(let %1 (capture.env (copy $x))) "
        "(let %2 (closure.make %1 foo))"), "E_TYPE_INVALID")
    add("make_unknown_lift", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(let %1 (capture.env (copy $x))) "
        "(let %2 (closure.make %1 anl_closure_fuzz_2ecoreprobe__9))"),
        "E_UNKNOWN_NAME")
    add("make_sig_mismatch", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(let %1 (capture.env (copy $x))) "
        f"(let %2 (closure.make %1 {CORE_LIFT}))",
        lift=lift_fn(env="(capture-env (copy u64))")), "E_TYPE_MISMATCH")
    add("make_missing_alloc", core_module(
        "(x u32) (f (closure (params u32) (ret u32) (effects) "
        "(captures (copy u32))))",
        core_valid_main_body(), main_effects="", tail=False),
        "E_EFFECT_MISMATCH")

    # call.closure / closure.drop forms.
    c_locals = ("(x u32) (f (closure (params u32) (ret u32) (effects) "
                "(captures (copy u32))))")

    def cbody(tail):
        return (
            "(let %0 (const u32 5))\n"
            "          (store $x %0)\n"
            "          (let %1 (capture.env (copy $x)))\n"
            f"          (let %2 (closure.make %1 {CORE_LIFT}))\n"
            "          (store $f %2)\n"
            f"          {tail}\n"
            "          (closure.drop $f)\n"
            "          (let %80 (const u32 0))\n"
            "          (return %80)")

    add("call_non_closure", core_module(
        "(x u32)",
        "(let %0 (const u32 5)) (let %3 (call.closure %0)) "
        "(let %80 (const u32 0)) (return %80)", tail=False),
        "E_TYPE_INVALID")
    add("call_arity_too_few", core_module(
        c_locals, cbody("(let %3 (call.closure $f))"), tail=False),
        "E_TYPE_MISMATCH")
    add("call_arity_too_many", core_module(
        c_locals, cbody("(let %3 (call.closure $f %0 %0))"), tail=False),
        "E_TYPE_MISMATCH")
    add("call_arg_type_mismatch", core_module(
        c_locals,
        cbody("(let %3 (const u64 7)) (let %4 (call.closure $f %3))"),
        tail=False), "E_TYPE_MISMATCH")
    add("call_unsafe_safe_context", core_module(
        "(x u32) (f (closure (safety unsafe) (params u32) (ret u32) "
        "(effects) (captures (copy u32))))",
        cbody("(let %3 (const u32 7)) (let %4 (call.closure $f %3))"),
        lift=lift_fn(extra="(safety unsafe)"), tail=False),
        "E_UNSAFE_CONTEXT")
    add("call_after_drop", core_module(
        c_locals,
        "(let %0 (const u32 5))\n"
        "          (store $x %0)\n"
        "          (let %1 (capture.env (copy $x)))\n"
        f"          (let %2 (closure.make %1 {CORE_LIFT}))\n"
        "          (store $f %2)\n"
        "          (closure.drop $f)\n"
        "          (let %3 (const u32 7))\n"
        "          (let %4 (call.closure $f %3))\n"
        "          (return %4)", tail=False), "E_INIT_READ")
    add("drop_non_closure", core_module(
        "(x u32)",
        "(let %0 (const u32 5)) (closure.drop %0) "
        "(let %80 (const u32 0)) (return %80)", tail=False),
        "E_TYPE_INVALID")
    add("drop_twice", core_module(
        c_locals, cbody("(let %3 (const u32 7)) "
                        "(let %4 (call.closure $f %3)) "
                        "(closure.drop $f)"), tail=False), "E_INIT_READ")

    # capture.get / capture.set forms.
    add("get_non_env", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(let %1 (capture.get %0 0))"), "E_TYPE_INVALID")
    add("get_out_of_range", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(let %1 (capture.env (copy $x))) "
        "(let %2 (capture.get %1 5))"), "E_TYPE_INVALID")
    add("get_out_of_range_large", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(let %1 (capture.env (copy $x))) "
        "(let %2 (capture.get %1 999999))"), "E_TYPE_INVALID")
    add("set_non_env", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(capture.set %0 0 %0)"), "E_TYPE_INVALID")
    add("set_copy_slot", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(let %1 (capture.env (copy $x))) "
        "(capture.set %1 0 %0)"), "E_TYPE_INVALID")
    add("set_borrow_slot", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(let %1 (capture.env (borrow r $x))) "
        "(capture.set %1 0 %0)"), "E_TYPE_INVALID")
    add("set_borrow_mut_slot", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(let %1 (capture.env (borrow-mut r $x))) "
        "(capture.set %1 0 %0)"), "E_TYPE_INVALID")
    add("set_out_of_range", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(let %1 (capture.env (move $x))) "
        "(capture.set %1 4 %0)"), "E_TYPE_INVALID")
    add("set_type_mismatch", core_module(
        "(x u32)",
        "(let %0 (const u32 1)) (store $x %0) "
        "(let %1 (capture.env (move $x))) "
        "(let %2 (const u64 2)) "
        "(capture.set %1 0 %2)"), "E_TYPE_MISMATCH")

    return cases


def core_positive_source():
    return core_module(
        "(x u32) (f (closure (params u32) (ret u32) (effects) "
        "(captures (copy u32))))",
        core_valid_main_body(), tail=False)


def run_core_corpus():
    started = time.monotonic()
    cases = build_core_cases()
    for name, data, code in cases:
        path = write_bytes_case("core_" + name, "main.anlir", data)
        r = invoke([ANLANG, "check", path], "core/" + name)
        require_reject("core/" + name, r, allow_format=False, expected=code)
        verify_reject_artifacts("core/" + name, path, allow_format=False,
                                expected=code)
        STATS["core_rejects"] += 1
    pos = write_bytes_case("core_positive", "main.anlir", core_positive_source())
    r = invoke([ANLANG, "check", pos], "core/positive")
    if r.returncode != 0 or r.stderr or b"check ok" not in r.stdout:
        fail("core/positive: positive control rejected",
             r.stdout[:500], r.stderr[:2000])
    verify_accepted_ir("core/positive", pos)
    STATS["core_positives"] += 1
    elapsed = time.monotonic() - started
    print(f"core malformed corpus ok: rejects={len(cases)} positives=1 "
          f"elapsed={elapsed:.2f}s")


# ---------------------------------------------------------------------------
# Malformed `.anh` interface import corpus
# ---------------------------------------------------------------------------

ANH_EMPTY_CODEGEN_HASH = hashlib.sha256(b"").hexdigest()
ANH_CONSUMER_SOURCE = '''(anl 1
  (module probe.anh_main)
  (import "lib.anh" (only add2))
  (fn main (params) (ret u32) (effects)
    (return (call add2 (const u32 1) (const u32 2)))))
'''
ANH_SOURCE_FN = '''(anl 1
  (module probe.lib)
  (fn add2 (params (a u32) (b u32)) (ret u32) (effects)
    (return (add a b))))
'''
ANH_SOURCE_TYPED = '''(anl 1
  (module probe.lib)
  (type struct P (field x u32))
  (fn add2 (params (a u32) (b u32)) (ret u32) (effects)
    (return (add a b))))
'''
ANH_SOURCE_CONST = '''(anl 1
  (module probe.lib)
  (const k u32 7)
  (fn add2 (params (a u32) (b u32)) (ret u32) (effects)
    (return (add a b))))
'''
ANH_LEGACY_FN = '''(anh 1
  (module probe.lib)
  (types)
  (functions
    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))
)
'''
ANH_LEGACY_TYPED = '''(anh 1
  (module probe.lib)
  (types
    (type struct P (field x u32)))
  (functions
    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))
)
'''
ANH_NATIVE_TYPES = '''  (types
    (type struct P (field x u32)))
  (functions
    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))
'''
ANH_NATIVE_FNS = '''  (types)
  (functions
    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))
'''
ANH_NATIVE_FUNCTIONS = '''  (functions
    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))
'''


def native_anh_text(sections, version, *, abi_line=None, codegen=None):
    body = "(anh 1\n  (module probe.lib)\n" + sections + ")\n"
    contract = hashlib.sha256(body.encode("utf-8")).hexdigest()
    if codegen is None:
        codegen = ANH_EMPTY_CODEGEN_HASH
    if abi_line is None:
        abi_line = (
            '  (abi (version 1) (layout-version 1) '
            '(target "x86_64-pc-linux-gnu") '
            f'(compiler-version "{version}") '
            f'(contract-hash "{contract}") (codegen-hash "{codegen}"))\n')
    lines = body.splitlines(keepends=True)
    return "".join(lines[:2]) + abi_line + "".join(lines[2:])


def build_anh_cases(version):
    cases = []

    def add(name, data, expect="reject", code=None, message=None,
            check_anh=True, source=ANH_SOURCE_FN, allow_format=False):
        if isinstance(data, str):
            data = data.encode("utf-8")
        cases.append({
            "name": name, "data": data, "expect": expect, "code": code,
            "message": message, "check_anh": check_anh, "source": source,
            "allow_format": allow_format or code == "FORMAT",
        })

    def add_native(name, sections, code=None, message=None, **kw):
        add(name, native_anh_text(sections, version), code=code,
            message=message, **kw)

    # Positive controls: legacy/native interfaces without closures still
    # import, check and lower deterministically.
    add("legacy_baseline_fn", ANH_LEGACY_FN, expect="accept",
        check_anh=True, source=ANH_SOURCE_FN)
    add("legacy_baseline_typed", ANH_LEGACY_TYPED, expect="accept",
        check_anh=True, source=ANH_SOURCE_TYPED)
    add("legacy_baseline_const",
        "(anh 1\n  (module probe.lib)\n  (consts (const k u32 7))\n"
        "  (types)\n  (functions\n"
        "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))\n)\n",
        expect="accept", check_anh=True, source=ANH_SOURCE_CONST)
    add("native_baseline_typed", native_anh_text(ANH_NATIVE_TYPES, version),
        expect="accept", check_anh=True, source=ANH_SOURCE_TYPED)

    # Closure types in legacy public interface positions.
    clos_param = ("(closure (params u32) (ret u32) (effects) "
                  "(captures (copy u32)))")
    clos_msg = "closure types are not allowed in module interfaces in this version"
    legacy_fns = (
        "(anh 1\n  (module probe.lib)\n  (types)\n  (functions\n"
        "    (fn add2 (params %s) (ret u32) (effects)))\n)\n")
    add("legacy_closure_param",
        legacy_fns % f"(f {clos_param})",
        code="E_UNSUPPORTED", message=clos_msg)
    add("legacy_closure_ret",
        "(anh 1\n  (module probe.lib)\n  (types)\n  (functions\n"
        f"    (fn add2 (params (a u32) (b u32)) (ret {clos_param}) "
        "(effects)))\n)\n",
        code="E_UNSUPPORTED", message=clos_msg)
    add("legacy_closure_type_struct_field",
        "(anh 1\n  (module probe.lib)\n  (types\n"
        f"    (type struct H (field f {clos_param})))\n  (functions\n"
        "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))\n)\n",
        code="E_UNSUPPORTED", message=clos_msg)
    add("legacy_closure_type_enum_variant",
        "(anh 1\n  (module probe.lib)\n  (types\n"
        f"    (type enum E (variant v (field f {clos_param}))))\n"
        "  (functions\n"
        "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))\n)\n",
        code="E_UNSUPPORTED", message=clos_msg)
    add("legacy_closure_type_array_nested",
        legacy_fns % f"(x (array {clos_param} 2))",
        code="E_UNSUPPORTED", message=clos_msg)
    add("legacy_closure_move_capture",
        legacy_fns % ("(f (closure (params u32) (ret u32) (effects) "
                      "(captures (move u32))))"),
        code="E_UNSUPPORTED", message=clos_msg)
    add("legacy_closure_borrow_capture",
        legacy_fns % ("(f (closure (regions r) (params u32) (ret u32) "
                      "(effects) (captures (borrow r u32))))"),
        code="E_UNSUPPORTED", message=clos_msg)
    add("legacy_closure_unsafe",
        legacy_fns % ("(f (closure (safety unsafe) (params u32) (ret u32) "
                      "(effects) (captures (copy u32))))"),
        code="E_UNSUPPORTED", message=clos_msg)
    add("legacy_closure_const",
        "(anh 1\n  (module probe.lib)\n  (consts\n"
        f"    (const k {clos_param} 0))\n  (types)\n  (functions\n"
        "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))\n)\n",
        code="E_UNSUPPORTED",
        message="unsupported const declaration in interface")
    add("legacy_closure_trait_section",
        "(anh 1\n  (module probe.lib)\n  (types)\n  (functions\n"
        "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))\n"
        "  (traits\n"
        f"    (trait T (fn m (params (f {clos_param})) (ret u32) "
        "(effects))))\n)\n",
        code="E_UNSUPPORTED",
        message="importing .anh interfaces with traits/impls/templates is not "
                "supported")

    # Closure types in native public interface positions.
    add_native("native_closure_param",
               "  (types)\n  (functions\n"
               f"    (fn add2 (params (f {clos_param})) (ret u32) (effects)))\n",
               code="E_UNSUPPORTED", message=clos_msg)
    add_native("native_closure_ret",
               "  (types)\n  (functions\n"
               f"    (fn add2 (params (a u32) (b u32)) (ret {clos_param}) "
               "(effects)))\n",
               code="E_UNSUPPORTED", message=clos_msg)
    add_native("native_closure_type_struct_field",
               "  (types\n"
               f"    (type struct H (field f {clos_param})))\n  (functions\n"
               "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))\n",
               code="E_UNSUPPORTED", message=clos_msg)
    add_native("native_closure_type_enum_variant",
               "  (types\n"
               f"    (type enum E (variant v (field f {clos_param}))))\n"
               "  (functions\n"
               "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))\n",
               code="E_UNSUPPORTED", message=clos_msg)
    add_native("native_closure_array_nested",
               "  (types)\n  (functions\n"
               f"    (fn add2 (params (x (array {clos_param} 2))) "
               "(ret u32) (effects)))\n",
               code="E_UNSUPPORTED", message=clos_msg)
    add_native("native_closure_unsafe_param",
               "  (types)\n  (functions\n"
               "    (fn add2 (params (f (closure (safety unsafe) "
               "(params u32) (ret u32) (effects) (captures (copy u32))))) "
               "(ret u32) (effects)))\n",
               code="E_UNSUPPORTED", message=clos_msg)
    add_native("native_closure_const",
               "  (consts\n"
               f"    (const k {clos_param} 0))\n" + ANH_NATIVE_FNS,
               code="E_UNSUPPORTED",
               message="unsupported const type ? in native interface")
    add_native("native_closure_trait_section",
               ANH_NATIVE_FNS +
               "  (traits\n"
               f"    (trait T (fn m (params (f {clos_param})) (ret u32) "
               "(effects))))\n",
               code="E_TYPE_INVALID",
               message="native interface sections must be module/abi/[(deps ...)]/[(consts ...)]/"
                       "types/functions")

    # Malformed `(closures ...)` sections and fields.
    legacy_sections = (
        "(anh 1\n  (module probe.lib)\n  (types)\n  (functions\n"
        "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))\n"
        "%s\n)\n")
    for name, section in (
            ("legacy_closures_empty", "(closures)"),
            ("legacy_closures_abi1", "(closures (abi-version 1))"),
            ("legacy_closures_abi99", "(closures (abi-version 99))"),
            ("legacy_closures_duplicate",
             "(closures (abi-version 1)) (closures (abi-version 1))"),
            ("legacy_closures_malformed_field", "(closures (abi-version))")):
        add(name, legacy_sections % section, code="E_TYPE_INVALID",
            message="invalid or duplicate interface section")
    add("legacy_closures_fn_field",
        "(anh 1\n  (module probe.lib)\n  (types)\n  (functions\n"
        "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects) "
        "(closures (abi-version 1))))\n)\n",
        code="E_TYPE_INVALID",
        message="invalid function declaration in interface")
    add_native("native_closures_section",
               ANH_NATIVE_FNS + "  (closures (abi-version 1))\n",
               code="E_TYPE_INVALID",
               message="native interface sections must be module/abi/[(deps ...)]/[(consts ...)]/"
                       "types/functions")
    add_native("native_closures_malformed",
               ANH_NATIVE_FNS + "  (closures (bogus))\n",
               code="E_TYPE_INVALID",
               message="native interface sections must be module/abi/[(deps ...)]/[(consts ...)]/"
                       "types/functions")

    # Invalid/truncated interface structure and wrong versions.
    add("legacy_wrong_anh_version",
        "(anh 2\n  (module probe.lib)\n  (types)\n  (functions\n"
        "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_TYPE_INVALID",
        message="native interface must be (anh 1 (module ...) (abi ...)")
    add("legacy_wrong_root_opcode",
        "(anl 1 (module probe.lib) (types) (functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_TYPE_INVALID",
        message="native interface must be (anh 1 (module ...) (abi ...)")
    add("legacy_missing_types",
        "(anh 1 (module probe.lib) (functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_TYPE_INVALID", message="invalid legacy interface structure")
    add("legacy_missing_functions",
        "(anh 1 (module probe.lib) (types))\n",
        code="E_TYPE_INVALID", message="invalid legacy interface structure")
    add("legacy_missing_module",
        "(anh 1 (types) (functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_TYPE_INVALID", message="invalid legacy interface structure")
    add("legacy_module_atom",
        "(anh 1 probe.lib (types) (functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_TYPE_INVALID", message="invalid module declaration")
    add_native("native_missing_functions_section", "  (types)\n",
               code="E_TYPE_INVALID",
               message="native interface must be (anh 1 (module ...) (abi ...)")
    add_native("native_missing_types_section",
               "  (functions\n"
               "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))\n",
               code="E_TYPE_INVALID",
               message="native interface must be (anh 1 (module ...) (abi ...)")
    add("legacy_duplicate_section_types",
        "(anh 1 (module probe.lib) (types) (types) (functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_TYPE_INVALID", message="invalid or duplicate interface section")
    add("legacy_unknown_section",
        "(anh 1 (module probe.lib) (types) (functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))) "
        "(bogus))\n",
        code="E_TYPE_INVALID", message="invalid or duplicate interface section")
    add("legacy_extra_atom",
        "(anh 1 (module probe.lib) (types) (functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))) junk)\n",
        code="E_TYPE_INVALID", message="invalid or duplicate interface section")
    add("legacy_truncated_unclosed",
        "(anh 1 (module probe.lib) (types)\n",
        code="E_TYPE_INVALID", message="invalid interface syntax")
    add("legacy_garbage", "{{{", code="E_TYPE_INVALID",
        message="invalid interface syntax")
    add("legacy_empty", "", code="E_TYPE_INVALID",
        message="invalid interface syntax")
    add("legacy_nul",
        b"(anh 1 (module probe.lib) (types) (functions\n"
        b"  (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))\x00)\n",
        code="E_TYPE_INVALID", message="invalid interface syntax")
    add("legacy_bad_utf8_trunc",
        b"(anh 1 (module probe.lib) (types) (functions\n"
        b"  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n"
        b"#| \xc3",
        code="E_TYPE_INVALID", message="invalid interface syntax")
    add("legacy_deep_nesting", "(" * 6000 + ")" * 6000,
        code="E_TYPE_INVALID", message="invalid interface syntax")
    add("legacy_bad_nested_type_arity",
        "(anh 1 (module probe.lib) (types\n"
        "  (type struct P (field x (array u32))))\n"
        "  (functions\n"
        "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_TYPE_INVALID",
        message="array type takes an element type and length")
    add("native_too_many_types",
        native_anh_text(
            "  (types " +
            " ".join(f"(type opaque T{i})" for i in range(4097)) +
            ")\n  (functions\n"
            "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))\n",
            version),
        code="E_TYPE_INVALID",
        message="native interface has too many declarations")

    # Malformed types, duplicate/unknown function fields and malformed consts.
    add("legacy_bad_type_kind",
        "(anh 1 (module probe.lib) (types (type bogus P)) (functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_TYPE_INVALID",
        message="invalid type declaration in interface")
    add("legacy_bad_type_field",
        "(anh 1 (module probe.lib) (types (type struct P (field x))) "
        "(functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_TYPE_INVALID",
        message="invalid type declaration in interface")
    add_native("native_bad_type_kind",
               "  (types\n    (type bogus P))\n" + ANH_NATIVE_FUNCTIONS,
               code="E_TYPE_INVALID",
               message="invalid type declaration in native interface")
    add_native("native_bad_type_field",
               "  (types\n    (type struct P (field x)))\n" +
               ANH_NATIVE_FUNCTIONS,
               code="E_TYPE_INVALID",
               message="invalid type declaration in native interface")
    add("legacy_unknown_fn_field",
        "(anh 1 (module probe.lib) (types) (functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects) "
        "(bogus))))\n",
        code="E_TYPE_INVALID",
        message="invalid function declaration in interface")
    add("legacy_missing_params",
        "(anh 1 (module probe.lib) (types) (functions\n"
        "  (fn add2 (ret u32) (effects))))\n",
        code="E_TYPE_INVALID",
        message="invalid function declaration in interface")
    add("legacy_missing_ret",
        "(anh 1 (module probe.lib) (types) (functions\n"
        "  (fn add2 (params) (effects))))\n",
        code="E_TYPE_INVALID",
        message="invalid function declaration in interface")
    add("legacy_missing_effects",
        "(anh 1 (module probe.lib) (types) (functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32))))\n",
        code="E_TYPE_INVALID",
        message="invalid function declaration in interface")
    add("legacy_bad_params_shape",
        "(anh 1 (module probe.lib) (types) (functions\n"
        "  (fn add2 (params (a)) (ret u32) (effects))))\n",
        code="E_TYPE_INVALID",
        message="invalid function declaration in interface")
    add("legacy_dup_ret",
        "(anh 1 (module probe.lib) (types) (functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (ret u32) "
        "(effects))))\n",
        code="E_TYPE_INVALID", message="duplicate import-fn ret")
    add("legacy_dup_params",
        "(anh 1 (module probe.lib) (types) (functions\n"
        "  (fn add2 (params (a u32)) (params (b u32)) (ret u32) "
        "(effects))))\n",
        code="E_TYPE_INVALID", message="duplicate import-fn params")
    add("legacy_dup_param_name",
        "(anh 1 (module probe.lib) (types) (functions\n"
        "  (fn add2 (params (a u32) (a u32)) (ret u32) (effects))))\n",
        code="FORMAT", message="duplicate parameter name")
    add("legacy_dup_fn",
        "(anh 1 (module probe.lib) (types) (functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="FORMAT", message="duplicate imported function name")
    add_native("native_dup_ret",
               "  (types)\n  (functions\n"
               "    (fn add2 (params (a u32) (b u32)) (ret u32) "
               "(ret u32) (effects)))\n",
               code="E_TYPE_INVALID",
               message="invalid function declaration in native interface")
    add_native("native_unknown_field",
               "  (types)\n  (functions\n"
               "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects) "
               "(bogus 1)))\n",
               code="E_TYPE_INVALID",
               message="invalid function declaration in native interface")
    add_native("native_missing_ret",
               "  (types)\n  (functions\n"
               "    (fn add2 (params (a u32) (b u32)) (effects)))\n",
               code="E_TYPE_INVALID",
               message="invalid function declaration in native interface")
    add_native("native_missing_params",
               "  (types)\n  (functions\n"
               "    (fn add2 (ret u32) (effects)))\n",
               code="E_TYPE_INVALID",
               message="invalid function declaration in native interface")
    add_native("native_bad_param_shape",
               "  (types)\n  (functions\n"
               "    (fn add2 (params (a)) (ret u32) (effects)))\n",
               code="E_TYPE_INVALID",
               message="invalid function declaration in native interface")
    add_native("native_dup_fn",
               "  (types)\n  (functions\n"
               "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects))\n"
               "    (fn add2 (params (a u32) (b u32)) (ret u32) (effects)))\n",
               code="E_TYPE_INVALID",
               message="duplicate export add2 in native interface")
    add_native("native_dup_param",
               "  (types)\n  (functions\n"
               "    (fn add2 (params (a u32) (a u32)) (ret u32) (effects)))\n",
               code="FORMAT", message="duplicate parameter name")
    add("legacy_const_wrong_arity",
        "(anh 1 (module probe.lib) (consts (const k u32)) (types) "
        "(functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_UNSUPPORTED",
        message="unsupported const declaration in interface")
    add("legacy_const_bad_type",
        "(anh 1 (module probe.lib) (consts (const k bogus 1)) (types) "
        "(functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_UNSUPPORTED",
        message="unsupported const declaration in interface")
    add("legacy_const_overflow",
        "(anh 1 (module probe.lib) "
        "(consts (const k u32 99999999999999999999999)) (types) (functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_UNSUPPORTED",
        message="unsupported const declaration in interface")
    add("legacy_const_bad_value",
        "(anh 1 (module probe.lib) (consts (const k u32 xyz)) (types) "
        "(functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_UNSUPPORTED",
        message="unsupported const declaration in interface")
    add("legacy_const_bad_string",
        "(anh 1 (module probe.lib) (consts (const k string 7)) (types) "
        "(functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_UNSUPPORTED",
        message="unsupported const declaration in interface")
    add("legacy_const_dup",
        "(anh 1 (module probe.lib) "
        "(consts (const k u32 1) (const k u32 2)) (types) (functions\n"
        "  (fn add2 (params (a u32) (b u32)) (ret u32) (effects))))\n",
        code="E_DUPLICATE_NAME", message="duplicate const in interface")
    add_native("native_const_bad_value_type",
               "  (consts (const k u32 \"x\"))\n" + ANH_NATIVE_FNS,
               code="E_UNSUPPORTED",
               message="unsupported const value for k in native interface")
    add_native("native_const_bad_name",
               "  (consts (const 1 u32 1))\n" + ANH_NATIVE_FNS,
               code="E_UNSUPPORTED",
               message="unsupported const name in native interface")
    add_native("native_const_dup",
               "  (consts (const k u32 1) (const k u32 2))\n" +
               ANH_NATIVE_FNS,
               code="E_DUPLICATE_NAME",
               message="duplicate const k in native interface")
    add_native("native_const_overflow",
               "  (consts (const k u32 99999999999999999999999))\n" +
               ANH_NATIVE_FNS,
               code="E_UNSUPPORTED",
               message="unsupported const value for k in native interface")

    # Native ABI metadata tampering/mismatch.
    base_native = native_anh_text(ANH_NATIVE_TYPES, version)
    base_contract = hashlib.sha256(
        ("(anh 1\n  (module probe.lib)\n" + ANH_NATIVE_TYPES + ")\n")
        .encode("utf-8")).hexdigest()
    add("native_wrong_abi_version",
        base_native.replace("(version 1)", "(version 2)", 1),
        code="E_TYPE_INVALID",
        message="unsupported native ABI version 2 (compiler supports 1)")
    add("native_abi_version_zero",
        base_native.replace("(version 1)", "(version 0)", 1),
        code="E_TYPE_INVALID",
        message="unsupported native ABI version 0 (compiler supports 1)")
    add("native_wrong_layout",
        base_native.replace("(layout-version 1)", "(layout-version 2)", 1),
        code="E_TYPE_INVALID",
        message="unsupported native layout version 2 (compiler supports 1)")
    add("native_wrong_target",
        base_native.replace("x86_64-pc-linux-gnu", "aarch64-linux-gnu", 1),
        code="E_TYPE_INVALID",
        message="target mismatch: module aarch64-linux-gnu, compiler "
                "x86_64-pc-linux-gnu")
    add("native_wrong_compiler",
        base_native.replace(f'"{version}"', '"9.9.9"', 1),
        code="E_TYPE_INVALID",
        message=f"compiler version mismatch: module 9.9.9, compiler {version}")
    add("native_bad_contract_hash",
        base_native.replace(base_contract, "0" * 64, 1),
        code="E_TYPE_INVALID",
        message="contract hash mismatch: interface declares " + "0" * 64)
    add("native_short_contract_hash",
        base_native.replace(f'(contract-hash "{base_contract}")',
                            '(contract-hash "abcd")', 1),
        code="E_TYPE_INVALID", message="invalid contract hash")
    add("native_malformed_codegen_hash",
        base_native.replace(f'(codegen-hash "{ANH_EMPTY_CODEGEN_HASH}")',
                            '(codegen-hash "xyz")', 1),
        code="E_TYPE_INVALID", message="invalid codegen hash")
    add("native_bad_abi_field",
        base_native.replace("(layout-version 1)", "(bogus 1)", 1),
        code="E_TYPE_INVALID", message="unknown field in (abi ...) section")
    add("native_abi_missing_field",
        base_native.replace(" (layout-version 1)", "", 1),
        code="E_TYPE_INVALID", message="incomplete (abi ...) section")
    add("native_malformed_abi_placement",
        base_native.replace("  (abi ", "(abi ", 1),
        code="E_TYPE_INVALID",
        message="malformed (abi ...) placement in native interface")
    dup_abi = (
        '  (abi (version 1) (layout-version 1) '
        '(target "x86_64-pc-linux-gnu") '
        f'(compiler-version "{version}") '
        f'(contract-hash "{base_contract}") '
        f'(codegen-hash "{ANH_EMPTY_CODEGEN_HASH}"))\n')
    add("native_dup_abi",
        native_anh_text(ANH_NATIVE_TYPES, version, abi_line=dup_abi + dup_abi),
        code="E_TYPE_INVALID",
        message="native interface sections must be module/abi/[(deps ...)]/[(consts ...)]/"
                "types/functions")
    add("native_bad_module",
        base_native.replace("(module probe.lib)", "(module)", 1),
        code="E_TYPE_INVALID",
        message="invalid module declaration in native interface")

    return cases


ANH_MUTATION_TOKENS = [
    b"(", b")", b"()", b"(closures", b"(closures (abi-version 1))",
    b"(closure", b"(capture-env", b"(abi", b"(version 1)", b"(types",
    b"(functions", b"(consts", b"(const", b"(fn", b"add2", b"u32",
    b"bogus", b"#|", b"|#", b'"unterminated', b"\x00", b"\xff",
    b"(abi-version 99)", b"(layout-version 2)", b"(target \"aarch64\")",
    b'"0.9.9"', b"ret", b"params", b"effects", b"move", b"borrow",
    b"(type", b"(field", b"(export c)",
]


def mutate_anh(rng, src):
    data = bytearray(src)
    mode = rng.randrange(5)
    if mode == 0:
        pos = rng.randrange(len(data) + 1)
        tok = rng.choice(ANH_MUTATION_TOKENS)
        data[pos:pos] = tok
    elif mode == 1 and data:
        pos = rng.randrange(len(data))
        end = min(len(data), pos + rng.randrange(1, 20))
        del data[pos:end]
    elif mode == 2 and data:
        pos = rng.randrange(len(data))
        end = min(len(data), pos + rng.randrange(1, 10))
        data[pos:end] = rng.choice(ANH_MUTATION_TOKENS)
    elif mode == 3 and data:
        data = data[:rng.randrange(len(data) + 1)]
    else:
        pos = rng.randrange(len(data) + 1)
        data[pos:pos] = bytes([rng.randrange(256)])
    return bytes(data)


def require_anh_check_reject(label, proc, message=None):
    if proc.returncode != 1:
        fail(f"{label}: expected exit 1 from anh --check, got "
             f"{proc.returncode}", proc.stderr[:2000])
    if proc.stdout:
        fail(f"{label}: anh --check printed stdout on rejection",
             proc.stdout[:500])
    text = proc.stderr.decode("utf-8", "replace")
    first = text.splitlines()[0] if text.splitlines() else ""
    has_code = any(CODE_RE.match(m.group(1))
                   for m in DIAG_LINE_RE.finditer(text))
    if not (first.startswith("anh check failed") or has_code):
        fail(f"{label}: missing stable anh --check diagnostic",
             "got: " + repr(first), proc.stderr[:2000])
    if message is not None and message not in text:
        fail(f"{label}: anh --check diagnostic message mismatch",
             f"expected substring {message!r}", text[:2000])


def run_anh_corpus():
    started = time.monotonic()
    seed_dir = TMP / "anh_seed"
    seed_dir.mkdir(parents=True, exist_ok=True)
    seed_src = seed_dir / "lib.anl"
    seed_src.write_text(ANH_SOURCE_TYPED, encoding="utf-8")
    native_typed_path = seed_dir / "native.anh"
    r = invoke([ANLANG, "anh", "--native", seed_src, "-o", native_typed_path],
               "anh/seed-native")
    if r.returncode != 0 or r.stderr or not native_typed_path.exists():
        fail("anh/seed-native: native .anh generation failed",
             r.stdout[:500], r.stderr[:2000])
    native_typed_bytes = native_typed_path.read_bytes()
    match = re.search(rb'\(compiler-version "([^"]+)"\)', native_typed_bytes)
    if match is None:
        fail("anh/seed-native: missing compiler-version in native .anh",
             native_typed_bytes[:500])
    version = match.group(1).decode("utf-8")

    cases = build_anh_cases(version)
    for case in cases:
        name = case["name"]
        label = "anh/" + name
        lib = write_bytes_case("anh_" + name, "lib.anh", case["data"])
        case_dir = lib.parent
        consumer = case_dir / "main.anl"
        consumer.write_text(ANH_CONSUMER_SOURCE, encoding="utf-8")
        source = case_dir / "lib.anl"
        source.write_text(case["source"], encoding="utf-8")
        r = invoke([ANLANG, "check", consumer], label)
        if case["expect"] == "accept":
            if r.returncode != 0 or r.stderr or b"check ok:" not in r.stdout:
                fail(f"{label}: positive baseline rejected",
                     r.stdout[:500], r.stderr[:2000])
            verify_accepted_ir(label, consumer)
            if case["check_anh"]:
                ra = invoke([ANLANG, "anh", "--check", lib, source],
                            label + "/anh-check")
                if (ra.returncode != 0 or ra.stderr or
                        b"anh check ok: probe.lib" not in ra.stdout):
                    fail(f"{label}: baseline anh --check failed",
                         ra.stdout[:500], ra.stderr[:2000])
            STATS["anh_accepts"] += 1
        else:
            require_reject(label, r, allow_format=case["allow_format"],
                           expected=case["code"], message=case["message"])
            verify_reject_artifacts(label, consumer,
                                    allow_format=case["allow_format"],
                                    expected=case["code"],
                                    message=case["message"], strict=True,
                                    allow_build_diag=True)
            if case["check_anh"]:
                ra = invoke([ANLANG, "anh", "--check", lib, source],
                            label + "/anh-check")
                require_anh_check_reject(label + "/anh-check", ra)
            STATS["anh_rejects"] += 1
        STATS["anh_fixed"] += 1

    rng = random.Random(CLOSURES_ANH_SEED)
    seeds = [ANH_LEGACY_FN.encode("utf-8"),
             native_typed_bytes,
             ANH_LEGACY_TYPED.encode("utf-8")]
    for idx in range(ANH_MUTATIONS):
        data = mutate_anh(rng, seeds[idx % len(seeds)])
        label = f"anh/mut_{idx:03d}"
        lib = write_bytes_case("anh_mut_" + f"{idx:03d}", "lib.anh", data)
        case_dir = lib.parent
        consumer = case_dir / "main.anl"
        consumer.write_text(ANH_CONSUMER_SOURCE, encoding="utf-8")
        r = invoke([ANLANG, "check", consumer], label)
        if r.returncode == 0:
            if r.stderr or b"check ok:" not in r.stdout:
                fail(f"{label}: accepted mutant check output invalid",
                     r.stdout[:500], r.stderr[:2000])
            verify_accepted_ir(label, consumer)
            STATS["anh_accepts"] += 1
        else:
            require_reject(label, r, allow_format=True)
            STATS["anh_rejects"] += 1
        STATS["anh_mutated"] += 1
    elapsed = time.monotonic() - started
    print(f"anh interface corpus ok: fixed={STATS['anh_fixed']} "
          f"mutated={ANH_MUTATIONS} accepts={STATS['anh_accepts']} "
          f"rejects={STATS['anh_rejects']} seed=0x{CLOSURES_ANH_SEED:x} "
          f"elapsed={elapsed:.2f}s")


# ---------------------------------------------------------------------------
# Bounded deterministic valid-program generator
# ---------------------------------------------------------------------------

def generate_valid_programs():
    """Return deterministic (name, source, expected_main_return) programs."""
    rng = random.Random(CLOSURES_VALID_SEED)
    programs = []

    def rv(lo=1, hi=9):
        return rng.randrange(lo, hi + 1)

    def add_program(name, body, expected, fx="alloc", with_struct=False,
                    tail="", struct_def=None):
        src = main_module("valid_" + name, body, fx=fx,
                          with_struct=with_struct, tail=tail,
                          declare_x=False, declare_s=False,
                          struct_def=struct_def)
        programs.append((name, src, expected))

    # 0: zero-capture closure normalized to fn value.
    k, x1, x2 = rv(), rv(), rv()
    add_program(
        "zero_capture",
        f"""(let f (closure (params (y u32)) (ret u32) (effects) (captures)
              (return (add y (const u32 {k})))))
    (let r1 (call.fn f (const u32 {x1})))
    (let r2 (call.fn f (const u32 {x2})))
    (return (add r1 r2))""",
        (x1 + k) + (x2 + k))

    # 1: single Copy capture snapshot with repeated calls.
    a, x1, x2 = rv(), rv(), rv()
    add_program(
        "copy_single",
        f"""(let a (const u32 {a}))
    (let f (closure (params (y u32)) (ret u32) (effects) (captures a)
              (return (add (mul a y) a))))
    (set a (const u32 {rv(10, 20)}))
    (let r1 (call.fn f (const u32 {x1})))
    (let r2 (call.fn f (const u32 {x2})))
    (drop f)
    (return (add r1 r2))""",
        (a * x1 + a) + (a * x2 + a))

    # 2: two Copy captures mixed with snapshot source mutation.
    a, b, x1, x2 = rv(), rv(), rv(), rv()
    add_program(
        "copy_pair",
        f"""(let a (const u32 {a}))
    (let b (const u32 {b}))
    (let f (closure (params (y u32)) (ret u32) (effects) (captures a b)
              (return (add (add a b) y))))
    (set a (const u32 {rv(10, 20)}))
    (set b (const u32 {rv(10, 20)}))
    (let r1 (call.fn f (const u32 {x1})))
    (let r2 (call.fn f (const u32 {x2})))
    (drop f)
    (return (add r1 r2))""",
        (a + b + x1) + (a + b + x2))

    # 3: single move capture with mutable state.
    a, d1, d2 = rv(), rv(), rv()
    add_program(
        "move_single",
        f"""(let x (const u32 {a}))
    (let f (closure (params (d u32)) (ret u32) (effects) (captures (move x))
              (set x (add x d))
              (return x)))
    (let r1 (call.fn f (const u32 {d1})))
    (let r2 (call.fn f (const u32 {d2})))
    (drop f)
    (return (add r1 r2))""",
        (a + d1) + (a + d1 + d2))

    # 4: two move captures with independent mutable state.
    a, b, d1, d2, k = rv(), rv(), rv(), rv(), rv()
    add_program(
        "move_pair",
        f"""(let x (const u32 {a}))
    (let y (const u32 {b}))
    (let f (closure (params (d u32)) (ret u32) (effects)
              (captures (move x) (move y))
              (set x (add x d))
              (set y (add y (const u32 {k})))
              (return (add x y))))
    (let r1 (call.fn f (const u32 {d1})))
    (let r2 (call.fn f (const u32 {d2})))
    (drop f)
    (return (add r1 r2))""",
        ((a + d1) + (b + k)) +
        ((a + d1 + d2) + (b + 2 * k)))

    # 5: non-Copy struct move capture with whole-value set.
    a, b, d1, d2, k = rv(), rv(), rv(), rv(), rv()
    add_program(
        "move_struct",
        f"""(let s (make S (field x (const u32 {a})) (field y (const u32 {b}))))
    (let f (closure (params (d u32)) (ret u32) (effects) (captures (move s))
              (set s (make S (field x (add (get s x) d))
                            (field y (add (get s y) (const u32 {k})))))
              (return (add (get s x) (get s y)))))
    (let r1 (call.fn f (const u32 {d1})))
    (let r2 (call.fn f (const u32 {d2})))
    (drop f)
    (return (add r1 r2))""",
        ((a + d1) + (b + k)) +
        ((a + d1 + d2) + (b + 2 * k)),
        with_struct=True,
        struct_def="(type struct S (field x u32) (field y u32))")

    # 6: two shared borrow captures, repeated calls, source released after drop.
    a, b, x1, x2, a2 = rv(), rv(), rv(), rv(), rv(10, 20)
    add_program(
        "borrow_pair",
        f"""(let a (const u32 {a}))
    (let b (const u32 {b}))
    (let f (closure (params (y u32)) (ret u32) (effects)
              (captures (borrow a) (borrow b))
              (return (add (add (deref a) (deref b)) y))))
    (let r1 (call.fn f (const u32 {x1})))
    (let r2 (call.fn f (const u32 {x2})))
    (drop f)
    (set a (const u32 {a2}))
    (return (add (add r1 r2) a))""",
        ((a + b + x1) + (a + b + x2)) + a2)

    # 7: single borrow capture plus pre-drop source read.
    a, x1, x2, a2 = rv(), rv(), rv(), rv(10, 20)
    add_program(
        "borrow_single",
        f"""(let a (const u32 {a}))
    (let f (closure (params (y u32)) (ret u32) (effects) (captures (borrow a))
              (return (add (deref a) y))))
    (let s a)
    (let r1 (call.fn f (const u32 {x1})))
    (let r2 (call.fn f (const u32 {x2})))
    (drop f)
    (set a (const u32 {a2}))
    (return (add (add r1 r2) (add s a)))""",
        ((a + x1) + (a + x2)) + (a + a2))

    # 8: borrow-mut scalar capture with interleaved writes.
    a, b, d1, d2, k = rv(), rv(), rv(), rv(), rv()
    add_program(
        "borrow_mut_pair",
        f"""(let a (const u32 {a}))
    (let b (const u32 {b}))
    (let f (closure (params (d u32)) (ret u32) (effects)
              (captures (borrow-mut a) (borrow-mut b))
              (write a (add (deref a) d))
              (write b (add (deref b) (const u32 {k})))
              (return (add (deref a) (deref b)))))
    (let r1 (call.fn f (const u32 {d1})))
    (let r2 (call.fn f (const u32 {d2})))
    (drop f)
    (let y a)
    (let z b)
    (return (add (add r1 r2) (add y z)))""",
        ((a + d1) + (b + k)) +
        ((a + d1 + d2) + (b + 2 * k)) +
        (a + d1 + d2) + (b + 2 * k))

    # 9: single borrow-mut capture with repeated mutations.
    a, d1, d2, mode = rv(), rv(), rv(), rv(1, 3)
    add_program(
        "borrow_mut_single",
        f"""(let a (const u32 {a}))
    (let f (closure (params) (ret u32) (effects) (captures (borrow-mut a))
              (write a (add (deref a) (const u32 {mode})))
              (return (deref a))))
    (let r1 (call.fn f))
    (let r2 (call.fn f))
    (drop f)
    (let y a)
    (return (add (add r1 r2) y))""",
        (a + mode) + (a + 2 * mode) + (a + 2 * mode))

    # 10: borrow-mut struct capture with field write and repeated calls.
    a, b, d1, d2, k = rv(), rv(), rv(), rv(), rv()
    add_program(
        "borrow_mut_struct",
        f"""(let s (make S (field x (const u32 {a})) (field y (const u32 {b}))))
    (let f (closure (params (d u32)) (ret u32) (effects)
              (captures (borrow-mut s))
              (write s (make S (field x (add (get s x) d))
                              (field y (add (get s y) (const u32 {k})))))
              (return (add (get s x) (get s y)))))
    (let r1 (call.fn f (const u32 {d1})))
    (let r2 (call.fn f (const u32 {d2})))
    (drop f)
    (let sx (get s x))
    (let sy (get s y))
    (return (add (add r1 r2) (add sx sy)))""",
        ((a + d1) + (b + k)) +
        ((a + d1 + d2) + (b + 2 * k)) +
        (a + d1 + d2) + (b + 2 * k),
        with_struct=True,
        struct_def="(type struct S (field x u32) (field y u32))")

    # 11: unsafe closure with Copy capture called inside (unsafe ...).
    a, x1, x2 = rv(), rv(), rv()
    add_program(
        "unsafe_copy",
        f"""(let a (const u32 {a}))
    (let f (closure (safety unsafe) (params (y u32)) (ret u32) (effects)
              (captures a)
              (return (add a y))))
    (let r1 (unsafe (call.fn f (const u32 {x1}))))
    (let r2 (unsafe (call.fn f (const u32 {x2}))))
    (drop f)
    (return (add r1 r2))""",
        (a + x1) + (a + x2))

    # 12: unsafe closure capturing a raw pointer.
    a, d = rv(), rv()
    add_program(
        "unsafe_rawptr",
        f"""(let x (const u32 {a}))
    (let p (unsafe (addr x)))
    (let f (closure (safety unsafe) (params) (ret u32) (effects)
              (captures p)
              (ptr.store p (add (ptr.load p) (const u32 {d})))
              (return (ptr.load p))))
    (let r1 (unsafe (call.fn f)))
    (let r2 (unsafe (call.fn f)))
    (drop f)
    (return (add r1 r2))""",
        (a + d) + (a + 2 * d))

    # 13: unsafe closure with move capture and mutable state.
    a, d1, d2 = rv(), rv(), rv()
    add_program(
        "unsafe_move",
        f"""(let x (const u32 {a}))
    (let f (closure (safety unsafe) (params (d u32)) (ret u32) (effects)
              (captures (move x))
              (set x (add x d))
              (return x)))
    (let r1 (unsafe (call.fn f (const u32 {d1}))))
    (let r2 (unsafe (call.fn f (const u32 {d2}))))
    (drop f)
    (return (add r1 r2))""",
        (a + d1) + (a + d1 + d2))

    return programs


def run_valid_generator():
    started = time.monotonic()
    programs = generate_valid_programs()
    if len(programs) != VALID_PROGRAM_COUNT:
        fail("valid generator count mismatch",
             f"expected {VALID_PROGRAM_COUNT}, got {len(programs)}")
    for name, src, expected_ret in programs:
        label = "valid/" + name
        path = write_bytes_case("valid_" + name, "main.anl", src)
        r = invoke([ANLANG, "check", path], label + "/check")
        if r.returncode != 0 or r.stderr or b"check ok:" not in r.stdout:
            fail(f"{label}: check failed", r.stdout[:500], r.stderr[:2000])
        ri = invoke([ANLANG, "run", path], label + "/run")
        expected_stdout = f"{expected_ret}\n".encode()
        if ri.returncode != 0 or ri.stderr or ri.stdout != expected_stdout:
            fail(f"{label}: interpreter mismatch",
                 f"rc={ri.returncode}", "stdout=" + repr(ri.stdout),
                 "expected=" + repr(expected_stdout), ri.stderr[:2000])
        exe = TMP / "artifacts" / (safe_name(name) + ".valid.bin")
        rb = invoke([ANLANG, "build", path, "-o", exe],
                    label + "/build", timeout=BUILD_TIMEOUT)
        if rb.returncode != 0 or rb.stderr or not exe.exists():
            fail(f"{label}: native build failed", rb.stdout[:500],
                 rb.stderr[:2000])
        try:
            rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=BUILD_TIMEOUT)
        except subprocess.TimeoutExpired:
            fail(f"{label}: native timeout")
        if len(rn.stdout) + len(rn.stderr) > OUTPUT_CAP:
            fail(f"{label}: native output cap exceeded")
        check_sanitizer(label + "/native", rn.stderr)
        if (rn.returncode != expected_ret or rn.stdout or rn.stderr):
            fail(f"{label}: native mismatch",
                 f"rc={rn.returncode} expected={expected_ret}",
                 "stdout=" + repr(rn.stdout), "stderr=" + repr(rn.stderr))
        ll1 = invoke([ANLANG, "emit-llvm", path], label + "/emit-llvm#1")
        ll2 = invoke([ANLANG, "emit-llvm", path], label + "/emit-llvm#2")
        if (ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0 or
                ll2.stderr or not ll1.stdout or ll1.stdout != ll2.stdout):
            fail(f"{label}: emit-llvm determinism failed",
                 ll1.stderr[:1000], ll2.stderr[:1000])
        h1 = hashlib.sha256(ll1.stdout).hexdigest()
        h2 = hashlib.sha256(ll2.stdout).hexdigest()
        if len(h1) != 64 or h1 != h2:
            fail(f"{label}: emit-llvm SHA-256 mismatch", h1, h2)
        lr1 = invoke([ANLANG, "lower", path], label + "/lower#1")
        lr2 = invoke([ANLANG, "lower", path], label + "/lower#2")
        if (lr1.returncode != 0 or lr1.stderr or lr2.returncode != 0 or
                lr2.stderr or not lr1.stdout or lr1.stdout != lr2.stdout):
            fail(f"{label}: lower determinism failed",
                 lr1.stderr[:1000], lr2.stderr[:1000])
        STATS["valid_positives"] += 1
    elapsed = time.monotonic() - started
    print(f"valid closure generator ok: programs={len(programs)} "
          f"seed=0x{CLOSURES_VALID_SEED:x} elapsed={elapsed:.2f}s")


def check_no_closure_stability():
    global STATS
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
    path = write_bytes_case("no_closure_stability", "main.anl", src)
    ll = invoke([ANLANG, "emit-llvm", path], "stability/emit-llvm")
    ah = invoke([ANLANG, "anh", path], "stability/anh")
    if ll.returncode != 0 or ll.stderr or ah.returncode != 0 or ah.stderr:
        fail("no-closure baseline failed", ll.stderr[:1000], ah.stderr[:1000])
    ll_hash = hashlib.sha256(ll.stdout).hexdigest()
    ah_hash = hashlib.sha256(ah.stdout).hexdigest()
    if ll_hash != "7b1d2a95e755e816fad35125f55b5f779abe789f4a133f8110499167f9d4dc71":
        fail("no-closure emit-llvm bytes changed", ll_hash)
    if ah_hash != "924a574af77b40fc5ef647b0d4bfc398633d07a5f7e38f670441300403d5fd0d":
        fail("no-closure .anh bytes changed", ah_hash)
    for token in (b"(closure", b"closure.make", b"call.closure",
                  b"closures_codegen", b"anl_closure_"):
        if token in ll.stdout or token in ah.stdout:
            fail("no-closure output leaked closure token", token)
    STATS["stability_checks"] += 1


def main():
    started = time.monotonic()
    run_source_corpus()
    run_core_corpus()
    run_anh_corpus()
    run_valid_generator()
    check_no_closure_stability()
    elapsed = time.monotonic() - started
    shutil.rmtree(TMP, ignore_errors=True)
    print(
        f"closures fuzz ok: source_fixed={STATS['source_fixed']} "
        f"source_mutated={STATS['source_mutated']} "
        f"source_accepts={STATS['source_accepts']} "
        f"source_rejects={STATS['source_rejects']} "
        f"core_rejects={STATS['core_rejects']} "
        f"core_positives={STATS['core_positives']} "
        f"anh_fixed={STATS['anh_fixed']} "
        f"anh_mutated={STATS['anh_mutated']} "
        f"anh_accepts={STATS['anh_accepts']} "
        f"anh_rejects={STATS['anh_rejects']} "
        f"valid_programs={STATS['valid_positives']} "
        f"stability_checks={STATS['stability_checks']} "
        f"seeds=0x{CLOSURES_SOURCE_SEED:x}/0x{CLOSURES_VALID_SEED:x}/"
        f"0x{CLOSURES_ANH_SEED:x} "
        f"elapsed={elapsed:.2f}s")
    print("CLOSURES_FUZZ_OK")
    print("closures fuzz smoke ok")


if __name__ == "__main__":
    main()
