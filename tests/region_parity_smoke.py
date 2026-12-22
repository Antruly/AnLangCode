#!/usr/bin/env python3
"""Interpreter vs LLVM native parity proofs for region/own/shared lowering.

Covers the remaining issue #1 parity slice on both the reference interpreter
(`anlangc run`) and the LLVM native backend (`anlangc build`/`emit-llvm`/
`native-run`/clang):

- positive dual-backend identical-output cases: region alloc/borrow/reborrow
  (shared and mutable), `own` move/drop ordering including partial struct
  moves and nested handles, `shared` reference reads with refcount drops and
  cross-function returns, legal region return/escape through formal regions
  and functions closing dynamic regions, nested region calls, and `.anl`
  source-level borrow/slice/borrow-return lowering;
- boundary cases: empty dynamic regions, shared refcount transitions to the
  last handle, zero-length/tail slices and checked index fallback, and
  `check.cond` success;
- negative static cases where interpreter and native backends reject with the
  same diagnostic code: region escape (Core and `.anl`), double move,
  use-after-move (Core and `.anl`), borrow conflict (Core and `.anl`), shared
  payload immutability and closing a region with a live loan;
- runtime negative cases where both backends terminate with the same
  canonical `anl trap: <CODE>: <message>` line and exit code 70: failed
  `check.cond`, runtime slice bounds violation and a violated proven index
  bound;
- raw per-case markers, deterministic IR policy checks (no noalias/nonnull/
  dereferenceable/TBAA/freeze/assume assumptions), ASan/LSan preload runs,
  clang `-fsanitize=address,undefined` IR builds, sanitized compiler
  `build-san/anlangc` positive/trap runs, and repository wiring sync.
Prints REGION_PARITY_OK on success.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = Path(os.environ.get("ANLANG") or (ROOT / "build" / "anlangc"))
ANLANG_SAN = ROOT / "build-san" / "anlangc"
MAKEFILE = ROOT / "Makefile"
CI = ROOT / ".github" / "workflows" / "ci.yml"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
LLVM_DOC = ROOT / "docs" / "LLVM_BACKEND.md"
COMPLETION_DOC = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
SYNC = ROOT / "scripts" / "check_sync.py"
CHANGELOG = ROOT / "CHANGELOG.md"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"

CLANG = shutil.which("clang")
CC = shutil.which("cc") or shutil.which("gcc")
LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TRAP_RC = 70
TRAP_CONTRACT = b"anl trap: E_CONTROL_FLOW: contract check failed\n"
TRAP_SLICE = b"anl trap: E_CONTROL_FLOW: slice bounds out of range\n"
TRAP_BOUNDS = b"anl trap: E_BOUNDS_PROOF_MISSING: bounds proof failed at runtime\n"
BANNED_IR = ("noalias", "nonnull", "dereferenceable", "!tbaa", "!noalias",
             "getelementptr inbounds i8", "llvm.assume", "freeze")
DJ_RE = re.compile(r"^(E_[A-Z0-9_]+) \[([^\]]+)\] at \d+:\d+: (.*)$")

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit(
        "sanitized anlangc missing; sanitized compiler parity checks require "
        "make region-parity-test")
if not CLANG:
    raise SystemExit("clang missing; region parity smoke requires clang")

TMP = Path(tempfile.mkdtemp(prefix="anl-region-parity-"))
POSITIVE_COUNT = 0
BOUNDARY_COUNT = 0
STATIC_NEG_COUNT = 0
RUNTIME_TRAP_COUNT = 0
WIRING_COUNT = 0


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)


def clean_env(extra=None):
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE",
                "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE", "LD_PRELOAD", "ASAN_OPTIONS",
                "UBSAN_OPTIONS"):
        env.pop(key, None)
    env["LC_ALL"] = "C"
    if extra:
        env.update(extra)
    return env


def asan_env():
    return clean_env({
        "LD_PRELOAD": LIBASAN,
        "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=0",
        "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=1",
    }) if LIBASAN else clean_env()


def san_env():
    return clean_env({
        "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1:abort_on_error=1",
        "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1",
    })


def run_tool(args, env=None, exe=ANLANG, timeout=180):
    cmd = [str(exe)] + [str(a) for a in args]
    return subprocess.run(cmd, cwd=str(ROOT),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def run_exe(exe, env=None, timeout=120):
    return subprocess.run([str(exe)], cwd=str(ROOT),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def check_no_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "UndefinedBehaviorSanitizer",
                   "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def write_case(name, ext, source):
    path = TMP / f"{name}.{ext}"
    path.write_text(source, encoding="utf-8")
    return path


def check_ok(label, path):
    r = run_tool(["check", path])
    if r.returncode != 0 or r.stderr or b"check ok:" not in r.stdout:
        fail(f"{label}: check failed", r.stdout, r.stderr)


def emit_llvm(label, path):
    ll = TMP / f"{label}.ll"
    r = run_tool(["emit-llvm", path, ll])
    if r.returncode != 0 or r.stderr:
        fail(f"{label}: emit-llvm failed", r.stdout, r.stderr)
    return ll


def check_ir_policy(label, ll_path, needles=(), expected_text=None):
    text = ll_path.read_text(encoding="utf-8", errors="replace")
    for banned in BANNED_IR:
        if banned in text:
            fail(f"{label}: emitted IR contains forbidden token {banned!r}")
    for needle in needles:
        if needle not in text:
            fail(f"{label}: emitted IR missing {needle!r}")
    if expected_text is not None:
        if expected_text.decode("utf-8").strip() not in text:
            fail(f"{label}: canonical trap text missing from IR",
                 expected_text)
        if f"call void @exit(i32 {TRAP_RC})" not in text:
            fail(f"{label}: deterministic exit({TRAP_RC}) missing from IR")
    return text


def build_sanitized_ir(label, ll_path):
    obj = TMP / f"{label}.san.o"
    exe = TMP / f"{label}.san"
    compiled = run_tool(["-O1", "-g", "-fsanitize=address,undefined",
                         "-fno-omit-frame-pointer", "-c", "-x", "ir",
                         str(ll_path), "-o", str(obj)], exe=CLANG)
    if compiled.returncode != 0:
        fail(f"{label}: sanitized IR compile failed",
             compiled.stdout, compiled.stderr)
    linked = run_tool(["-fsanitize=address,undefined",
                       "-fno-omit-frame-pointer", str(obj),
                       "-lz", "-ldl", "-lm", "-lpthread", "-o", str(exe)],
                      exe=CC)
    if linked.returncode != 0:
        fail(f"{label}: sanitized link failed", linked.stdout, linked.stderr)
    return exe


def test_dual_positive(kind, name, ext, source, expected_stdout, needles=()):
    global POSITIVE_COUNT, BOUNDARY_COUNT
    path = write_case(name, ext, source)
    check_ok(name, path)

    interp = run_tool(["run", path])
    want_interp = expected_stdout + b"0\n"
    if (interp.returncode != 0 or interp.stdout != want_interp or
            interp.stderr):
        fail(f"{name}: interpreter mismatch",
             f"rc={interp.returncode}",
             "stdout: " + repr(interp.stdout),
             "expected: " + repr(want_interp),
             "stderr: " + interp.stderr.decode("utf-8", "replace"))

    sc_check = run_tool(["check", path], env=san_env(), exe=ANLANG_SAN)
    if sc_check.returncode != 0 or sc_check.stderr:
        fail(f"{name}: sanitized compiler check failed",
             sc_check.stdout, sc_check.stderr)
    check_no_sanitizer(f"{name} sanitized check", sc_check.stderr)
    sc_run = run_tool(["run", path], env=san_env(), exe=ANLANG_SAN)
    if (sc_run.returncode != 0 or sc_run.stdout != want_interp or
            sc_run.stderr):
        fail(f"{name}: sanitized compiler run mismatch",
             f"rc={sc_run.returncode}",
             "stdout: " + repr(sc_run.stdout),
             "expected: " + repr(want_interp),
             "stderr: " + sc_run.stderr.decode("utf-8", "replace"))
    check_no_sanitizer(f"{name} sanitized run", sc_run.stderr)

    ll1 = emit_llvm(name, path)
    ll2 = emit_llvm(name + "_repeat", path)
    if ll1.read_bytes() != ll2.read_bytes():
        fail(f"{name}: emit-llvm output is not deterministic")
    check_ir_policy(name, ll1, needles)

    exe = TMP / f"{name}.bin"
    built = run_tool(["build", path, "-o", exe])
    if built.returncode != 0 or built.stderr:
        fail(f"{name}: native build failed", built.stdout, built.stderr)
    if not exe.exists():
        fail(f"{name}: native build produced no executable")

    native = run_exe(exe)
    if (native.returncode != 0 or native.stdout != expected_stdout or
            native.stderr):
        fail(f"{name}: native mismatch",
             f"rc={native.returncode}",
             "stdout: " + repr(native.stdout),
             "expected: " + repr(expected_stdout),
             "stderr: " + native.stderr.decode("utf-8", "replace"))

    asan = run_exe(exe, env=asan_env())
    check_no_sanitizer(f"{name} ASan/LSan", asan.stderr)
    if (asan.returncode != 0 or asan.stdout != expected_stdout or
            asan.stderr):
        fail(f"{name}: ASan/LSan run mismatch",
             f"rc={asan.returncode}",
             "stdout: " + repr(asan.stdout),
             "stderr: " + asan.stderr.decode("utf-8", "replace"))

    san_exe = build_sanitized_ir(name, ll1)
    san = run_exe(san_exe, env=san_env())
    check_no_sanitizer(f"{name} sanitized IR", san.stderr)
    if (san.returncode != 0 or san.stdout != expected_stdout or
            san.stderr):
        fail(f"{name}: sanitized IR run mismatch",
             f"rc={san.returncode}",
             "stdout: " + repr(san.stdout),
             "stderr: " + san.stderr.decode("utf-8", "replace"))

    if kind == "positive":
        POSITIVE_COUNT += 1
    else:
        BOUNDARY_COUNT += 1
    print(f"REGION_PARITY_CASE kind={kind} name={name} "
          f"output={expected_stdout!r} interp_rc=0 native_rc=0 "
          f"interp=native asan_lsan=clean sanitized_ir=clean "
          f"sanitized_compiler=clean ir_policy=ok")


def parse_diag(output):
    text = output.decode("utf-8", "replace")
    for line in text.splitlines():
        match = DJ_RE.match(line.strip())
        if match:
            return match.group(1), match.group(2), match.group(3)
    return None


def test_static_negative(name, ext, source, code, message):
    global STATIC_NEG_COUNT
    path = write_case(name, ext, source)
    interp = run_tool(["run", path])
    if interp.returncode == 0:
        fail(f"{name}: interpreter accepted rejected program",
             interp.stdout, interp.stderr)
    interp_diag = parse_diag(interp.stdout + interp.stderr)
    if interp_diag is None:
        fail(f"{name}: unparseable interpreter diagnostic",
             interp.stdout, interp.stderr)
    if interp_diag[0] != code or message not in interp_diag[2]:
        fail(f"{name}: interpreter diagnostic mismatch",
             f"want code={code} message={message!r}",
             f"got {interp_diag}")

    ll_path = TMP / f"{name}.rejected.ll"
    exe = TMP / f"{name}.rejected.bin"
    for label, args in (
            ("emit-llvm", ["emit-llvm", path, ll_path]),
            ("build", ["build", path, "-o", exe]),
            ("native-run", ["native-run", path])):
        r = run_tool(args)
        if r.returncode == 0:
            fail(f"{name}/{label}: native path accepted rejected program",
                 r.stdout, r.stderr)
        diag = parse_diag(r.stdout + r.stderr)
        if diag is None:
            fail(f"{name}/{label}: unparseable native diagnostic",
                 r.stdout, r.stderr)
        if diag[0] != code or diag != interp_diag:
            fail(f"{name}/{label}: native diagnostic differs from interpreter",
                 f"want {interp_diag}", f"got {diag}")
    if ll_path.exists():
        fail(f"{name}: emit-llvm wrote IR for rejected program")
    if exe.exists():
        fail(f"{name}: build wrote binary for rejected program")

    STATIC_NEG_COUNT += 1
    print(f"REGION_PARITY_CASE kind=static-negative name={name} code={code} "
          f"rule={interp_diag[1]} message={interp_diag[2]!r} "
          f"interp=native commands=run,emit-llvm,build,native-run rc=1 "
          f"artifacts=none")


def test_runtime_trap(name, ext, source, expected_stderr):
    global RUNTIME_TRAP_COUNT
    path = write_case(name, ext, source)
    check_ok(name, path)
    code = expected_stderr.decode("utf-8").split(":")[1].strip()

    interp = run_tool(["run", path])
    if (interp.returncode != TRAP_RC or interp.stdout != b"" or
            interp.stderr != expected_stderr):
        fail(f"{name}: interpreter trap mismatch",
             f"rc={interp.returncode} want={TRAP_RC}",
             "stdout: " + repr(interp.stdout),
             "stderr: " + repr(interp.stderr),
             "expected stderr: " + repr(expected_stderr))

    sc_check = run_tool(["check", path], env=san_env(), exe=ANLANG_SAN)
    if sc_check.returncode != 0 or sc_check.stderr:
        fail(f"{name}: sanitized compiler check failed",
             sc_check.stdout, sc_check.stderr)
    check_no_sanitizer(f"{name} sanitized check", sc_check.stderr)
    sc_run = run_tool(["run", path], env=san_env(), exe=ANLANG_SAN)
    check_no_sanitizer(f"{name} sanitized compiler trap", sc_run.stderr)
    if (sc_run.returncode != TRAP_RC or sc_run.stdout != b"" or
            sc_run.stderr != expected_stderr):
        fail(f"{name}: sanitized compiler trap mismatch",
             f"rc={sc_run.returncode} want={TRAP_RC}",
             "stdout: " + repr(sc_run.stdout),
             "stderr: " + repr(sc_run.stderr))

    ll = emit_llvm(name, path)
    check_ir_policy(name, ll, expected_text=expected_stderr)

    exe = TMP / f"{name}.bin"
    built = run_tool(["build", path, "-o", exe])
    if built.returncode != 0 or built.stderr:
        fail(f"{name}: native build failed", built.stdout, built.stderr)
    for label, env in (("native", clean_env()), ("ASan/LSan", asan_env())):
        native = run_exe(exe, env=env)
        if label == "ASan/LSan":
            check_no_sanitizer(f"{name} ASan/LSan", native.stderr)
        if (native.returncode != TRAP_RC or native.stdout != b"" or
                native.stderr != expected_stderr):
            fail(f"{name}: {label} trap mismatch",
                 f"rc={native.returncode} want={TRAP_RC}",
                 "stdout: " + repr(native.stdout),
                 "stderr: " + repr(native.stderr),
                 "expected stderr: " + repr(expected_stderr))

    nr = run_tool(["native-run", path])
    if (nr.returncode != TRAP_RC or nr.stdout != b"" or
            nr.stderr != expected_stderr):
        fail(f"{name}: native-run trap mismatch",
             f"rc={nr.returncode} want={TRAP_RC}",
             "stdout: " + repr(nr.stdout),
             "stderr: " + repr(nr.stderr))

    san_exe = build_sanitized_ir(name, ll)
    san = run_exe(san_exe, env=san_env())
    check_no_sanitizer(f"{name} sanitized IR trap", san.stderr)
    if (san.returncode != TRAP_RC or san.stdout != b"" or
            san.stderr != expected_stderr):
        fail(f"{name}: sanitized IR trap mismatch",
             f"rc={san.returncode} want={TRAP_RC}",
             "stdout: " + repr(san.stdout),
             "stderr: " + repr(san.stderr))

    RUNTIME_TRAP_COUNT += 1
    print(f"REGION_PARITY_CASE kind=runtime-trap name={name} code={code} "
          f"rc={TRAP_RC} stderr={expected_stderr!r} interp=native "
          f"asan_lsan=clean sanitized_ir=clean sanitized_compiler=clean")


POSITIVE_CASES = [
    ("region_alloc_borrow_reborrow", "anlir", r'''(anlir 1 (module rp.region_alloc_borrow_reborrow)
  (types (type struct box (field h (own u32)) (field n u32)))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (const u32 13))
          (let %2 (region.open d0))
          (let %3 (region.alloc d0 %0))
          (let %4 (borrow.shared !a d0 (deref %3)))
          (let %5 (reborrow.shared !b d0 %4))
          (let %6 (copy (deref %5)))
          (print %6)
          (print " ")
          (loan.end !b)
          (loan.end !a)
          (let %7 (const u32 27))
          (let %8 (region.alloc d0 %7))
          (let %9 (borrow.mut !c d0 (deref %8)))
          (let %10 (reborrow.mut !d d0 %9))
          (let %11 (const u32 41))
          (store (deref %10) %11)
          (loan.end !d)
          (loan.end !c)
          (let %12 (copy (deref %8)))
          (print %12)
          (print " ")
          (let %13 (const u32 8))
          (let %14 (own.new %13))
          (let %15 (const u32 9))
          (let %16 (make.struct box (field h %14) (field n %15)))
          (let %17 (region.alloc d0 %16))
          (let %18 (copy (field (deref %17) n)))
          (print %18)
          (region.close %2)
          (print "\n")
          (let %19 (const i32 0))
          (return %19))))))
''', b"13 41 9\n",
     ["anl_region_open", "anl_region_push", "anl_region_close",
      "anl_obj_alloc_align", "anl_obj_free", "anl_drop_"]),
    ("own_move_drop_order", "anlir", r'''(anlir 1 (module rp.own_move_drop_order)
  (types (type struct triple (field a (own u32)) (field b (own u32)) (field c (own u32))))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (locals (t triple) (h (own u32)))
      (blocks
        (block @entry
          (let %0 (const u32 11))
          (let %1 (own.new %0))
          (let %2 (const u32 22))
          (let %3 (own.new %2))
          (let %4 (const u32 33))
          (let %5 (own.new %4))
          (let %6 (make.struct triple (field a %1) (field b %3) (field c %5)))
          (store $t %6)
          (let %7 (move (field $t b)))
          (let %8 (own.take %7))
          (print %8)
          (print " ")
          (let %9 (move (field $t a)))
          (let %10 (own.take %9))
          (print %10)
          (print " ")
          (drop $t)
          (let %11 (const u32 5))
          (let %12 (own.new %11))
          (store $h %12)
          (let %13 (move $h))
          (let %14 (own.take %13))
          (print %14)
          (print " ")
          (let %15 (const u32 6))
          (let %16 (own.new %15))
          (let %17 (own.new %16))
          (drop %17)
          (print "drop-ok\n")
          (let %18 (const i32 0))
          (return %18))))))
''', b"22 11 5 drop-ok\n",
     ["anl_obj_alloc_align", "anl_obj_free", "anl_drop_"]),
    ("shared_read_return", "anlir", r'''(anlir 1 (module rp.shared_read_return)
  (types (type struct box (field h (own u32)) (field n u32)))
  (functions
    (fn make_shared
      (params (x u32))
      (ret (shared box))
      (effects alloc)
      (blocks
        (block @entry
          (let %0 (copy $x))
          (let %1 (const u32 7))
          (let %2 (arith wrap add u32 %0 %1))
          (let %3 (own.new %2))
          (let %4 (const u32 99))
          (let %5 (make.struct box (field h %3) (field n %4)))
          (let %6 (shared.new %5))
          (return %6))))
    (fn read_shared
      (params (h (shared box)))
      (ret u32)
      (effects)
      (blocks
        (block @entry
          (let %0 (move $h))
          (let %1 (shared.borrow !a frame %0))
          (let %2 (copy (field (deref %1) n)))
          (loan.end !a)
          (let %3 (shared.clone %0))
          (let %4 (shared.borrow !b frame %3))
          (let %5 (copy (field (deref %4) n)))
          (loan.end !b)
          (shared.drop %3)
          (shared.drop %0)
          (return %5))))
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (const u32 12))
          (let %1 (call make_shared %0))
          (let %2 (shared.clone %1))
          (let %3 (call read_shared %2))
          (print %3)
          (print " ")
          (let %4 (shared.borrow !c frame %1))
          (let %5 (copy (field (deref %4) n)))
          (print %5)
          (print " ")
          (loan.end !c)
          (shared.drop %1)
          (print "shared-ok\n")
          (let %6 (const i32 0))
          (return %6))))))
''', b"99 99 shared-ok\n",
     ["anl_shared_alloc", "anl_shared_retain", "anl_shared_payload",
      "anl_drop_", "atomicrmw add", "atomicrmw sub"]),
    ("region_escape_return", "anlir", r'''(anlir 1 (module rp.region_escape_return)
  (types (type struct box (field h (own u32)) (field n u32)))
  (functions
    (fn region_value
      (params (base u32))
      (ret u32)
      (effects alloc)
      (blocks
        (block @entry
          (let %0 (copy $base))
          (let %1 (const u32 10))
          (let %2 (arith wrap add u32 %0 %1))
          (let %3 (own.new %2))
          (let %4 (const u32 77))
          (let %5 (make.struct box (field h %3) (field n %4)))
          (let %6 (region.open d0))
          (let %7 (region.alloc d0 %5))
          (let %8 (borrow.shared !a d0 (field (deref %7) n)))
          (let %9 (copy (deref %8)))
          (loan.end !a)
          (region.close %6)
          (return %9))))
    (fn id_ref
      (regions r0)
      (params (x (ref r0 u32)))
      (ret (ref r0 u32))
      (effects)
      (blocks
        (block @entry
          (let %0 (copy $x))
          (return %0))))
    (fn read_ref
      (regions r0)
      (params (x (ref r0 u32)))
      (ret u32)
      (effects)
      (blocks
        (block @entry
          (let %0 (copy (deref $x)))
          (return %0))))
    (fn read_box_ref
      (regions r0)
      (params (x (ref r0 box)))
      (ret u32)
      (effects)
      (blocks
        (block @entry
          (let %0 (copy (field (deref $x) n)))
          (return %0))))
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (locals (x u32))
      (blocks
        (block @entry
          (let %0 (const u32 5))
          (let %1 (call region_value %0))
          (print %1)
          (print " ")
          (let %2 (const u32 31))
          (store $x %2)
          (let %3 (borrow.shared !b frame $x))
          (let %4 (call id_ref %3))
          (let %5 (call read_ref %4))
          (print %5)
          (print " ")
          (loan.end !b)
          (let %6 (const u32 21))
          (let %7 (own.new %6))
          (let %8 (const u32 88))
          (let %9 (make.struct box (field h %7) (field n %8)))
          (let %10 (region.open d0))
          (let %11 (region.alloc d0 %9))
          (let %12 (borrow.shared !c d0 (deref %11)))
          (let %13 (call read_box_ref %12))
          (print %13)
          (print " ")
          (loan.end !c)
          (region.close %10)
          (print "return-ok\n")
          (let %14 (const i32 0))
          (return %14))))))
''', b"77 31 88 return-ok\n",
     ["anl_region_open", "anl_region_close", "anl_obj_alloc_align",
      "anl_obj_free"]),
    ("nested_region_calls", "anlir", r'''(anlir 1 (module rp.nested_region_calls)
  (types (type struct box (field h (own u32)) (field n u32)))
  (functions
    (fn inner
      (params (v u32))
      (ret u32)
      (effects alloc)
      (blocks
        (block @entry
          (let %0 (copy $v))
          (let %1 (const u32 100))
          (let %2 (arith wrap add u32 %0 %1))
          (let %3 (own.new %2))
          (let %4 (make.struct box (field h %3) (field n %0)))
          (let %5 (region.open d1))
          (let %6 (region.alloc d1 %4))
          (let %7 (borrow.shared !a d1 (field (deref %6) n)))
          (let %8 (copy (deref %7)))
          (loan.end !a)
          (region.close %5)
          (return %8))))
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (region.open d0))
          (let %1 (const u32 10))
          (let %2 (call inner %1))
          (print %2)
          (print " ")
          (let %3 (const u32 42))
          (let %4 (own.new %3))
          (let %5 (const u32 55))
          (let %6 (make.struct box (field h %4) (field n %5)))
          (let %7 (region.alloc d0 %6))
          (let %8 (borrow.shared !b d0 (field (deref %7) n)))
          (let %9 (copy (deref %8)))
          (print %9)
          (print " ")
          (loan.end !b)
          (let %10 (const u32 20))
          (let %11 (call inner %10))
          (print %11)
          (region.close %0)
          (print "\n")
          (let %12 (const i32 0))
          (return %12))))))
''', b"10 55 20\n",
     ["anl_region_open", "anl_region_push", "anl_region_close",
      "anl_drop_", "anl_obj_free"]),
    ("anl_borrow_slice_move", "anl", r'''(anl 1
  (module rp.anl_borrow_slice_move)
  (type struct box (field a u32) (field b u32))
  (fn sum_box
    (params (p box))
    (ret u32)
    (effects)
    (let a (get p a))
    (let b (get p b))
    (drop p)
    (return (add a b)))
  (fn main (params) (ret u32) (effects io)
    (let arr (array u32 (const u32 10) (const u32 20) (const u32 30) (const u32 40)))
    (let x (const u32 7))
    (let mutw (with-borrow-mut x r1
      (do (write r1 (add (deref r1) (const u32 5))) (const u32 1))))
    (let rd (with-borrow x r2 (deref r2)))
    (let sl (with-slice arr (const u64 1) (const u64 2) s
      (with-index s (const u64 1) e
        (do (let v (deref e)) (add (cast wrap u32 (len s)) v))
        (const u32 0))))
    (let elem0 (with-slice arr (const u64 0) (const u64 1) s2
      (with-index s2 (const u64 0) e2 (deref e2) (const u32 0))))
    (let total (add (add mutw rd) (add sl elem0)))
    (let sm (call sum_box (make box (field a x) (field b (const u32 3)))))
    (println (add total sm))
    (drop arr)
    (return (const u32 0))))
''', b"70\n", ["define dso_local i32 @main"]),
    ("anl_region_return", "anl", r'''(anl 1
  (module rp.anl_region_return)
  (fn read_ref
    (regions r0)
    (params (x (ref r0 u32)))
    (ret u32)
    (effects)
    (return (deref x)))
  (fn id_ref
    (regions r0)
    (params (x (ref r0 u32)))
    (ret (ref r0 u32))
    (effects)
    (return x))
  (fn main (params) (ret u32) (effects io)
    (let x (const u32 31))
    (let v (with-borrow x b
      (call read_ref (call id_ref b))))
    (println v)
    (return (const u32 0))))
''', b"31\n", ["define dso_local i32 @main"]),
]

BOUNDARY_CASES = [
    ("boundary_region_empty", "anlir", r'''(anlir 1 (module rp.boundary_region_empty)
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (region.open d0))
          (region.close %0)
          (let %1 (region.open d1))
          (region.close %1)
          (print "empty-ok\n")
          (let %2 (const i32 0))
          (return %2))))))
''', b"empty-ok\n",
     ["anl_region_open", "anl_region_close"]),
    ("boundary_shared_refcount", "anlir", r'''(anlir 1 (module rp.boundary_shared_refcount)
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (shared.new %0))
          (let %2 (shared.clone %1))
          (shared.drop %1)
          (let %3 (shared.borrow !a frame %2))
          (let %4 (copy (deref %3)))
          (print %4)
          (print "\n")
          (loan.end !a)
          (shared.drop %2)
          (let %5 (const i32 0))
          (return %5))))))
''', b"7\n", ["anl_shared_alloc", "atomicrmw add", "atomicrmw sub"]),
    ("boundary_slice_edges", "anl", r'''(anl 1
  (module rp.boundary_slice_edges)
  (fn main (params) (ret u32) (effects io)
    (let arr (array u32 (const u32 10) (const u32 20) (const u32 30)))
    (let empty0 (with-slice arr 0 0 s0 (len s0)))
    (let tail (with-slice arr (const u64 3) (const u64 0) s1 (len s1)))
    (let full (with-slice arr (const u64 0) (const u64 3) s2 (len s2)))
    (let last (with-slice arr (const u64 2) (const u64 1) s3
      (with-index s3 (const u64 0) e (deref e) (const u32 0))))
    (let fallback (with-slice arr (const u64 0) (const u64 2) s4
      (with-index s4 (const u64 2) e2 (deref e2) (const u32 999))))
    (println empty0)
    (println tail)
    (println full)
    (println last)
    (println fallback)
    (drop arr)
    (return (const u32 0))))
''', b"0\n0\n3\n30\n999\n", ["define dso_local i32 @main"]),
    ("boundary_check_cond_true", "anlir", r'''(anlir 1 (module rp.boundary_check_cond_true)
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io abort)
      (blocks
        (block @entry
          (let %0 (const u32 9))
          (let %1 (own.new %0))
          (let %2 (const bool true))
          (check.cond %2)
          (let %3 (own.take %1))
          (print %3)
          (print "\n")
          (let %4 (const i32 0))
          (return %4))))))
''', b"9\n", ["anl_obj_alloc_align", "anl_obj_free", "bb_check_ok_"]),
]

STATIC_NEGATIVE_CASES = [
    ("region_escape", "anlir", r'''(anlir 1 (module rp.neg_region_escape)
  (types (type struct holder (field r (ref frame u32))))
  (functions (fn f (params (x u32)) (ret holder) (effects)
    (blocks (block @entry
      (let %0 (borrow.shared !a frame $x))
      (let %1 (make.struct holder (field r %0)))
      (loan.end !a)
      (return %1))))))
''', "E_REGION_ESCAPE",
     "reference to frame or dynamic region escapes by return"),
    ("region_escape_rawptr", "anl", r'''(anl 1
  (module rp.neg_region_escape_rawptr)
  (fn leak (params) (ret (rawptr-mut u32)) (effects)
    (safety unsafe)
    (let x (const u32 1))
    (return (addr x)))
  (fn main (params) (ret unit) (effects) (return)))
''', "E_REGION_ESCAPE",
     "raw pointer to frame local cannot escape the current function"),
    ("double_move", "anlir", r'''(anlir 1 (module rp.neg_double_move)
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (const u32 1))
      (let %1 (own.new %0))
      (let %2 (own.take %1))
      (let %3 (own.take %1))
      (drop %2)
      (drop %3)
      (return))))))
''', "E_INIT_READ", "temporary is already consumed"),
    ("use_after_move", "anlir", r'''(anlir 1 (module rp.neg_use_after_move)
  (types (type struct box (field x u32)))
  (functions (fn f (params) (ret unit) (effects)
    (locals (s box))
    (blocks (block @entry
      (let %0 (const u32 7))
      (let %1 (make.struct box (field x %0)))
      (store $s %1)
      (let %2 (move $s))
      (let %3 (copy (field $s x)))
      (drop %2)
      (return))))))
''', "E_INIT_READ", "use of moved local"),
    ("use_after_move_anl", "anl", r'''(anl 1
  (module rp.neg_use_after_move_anl)
  (type struct box (field x u32))
  (fn main (params) (ret u32) (effects)
    (let a (make box (field x (const u32 7))))
    (let b a)
    (drop b)
    (let c a)
    (drop c)
    (return (const u32 0))))
''', "E_INIT_READ", "use of moved local"),
    ("borrow_conflict", "anlir", r'''(anlir 1 (module rp.neg_borrow_conflict)
  (functions (fn f (params (x u32)) (ret unit) (effects)
    (blocks (block @entry
      (let %0 (borrow.shared !a frame $x))
      (let %1 (borrow.mut !b frame $x))
      (loan.end !b)
      (loan.end !a)
      (return))))))
''', "E_LOAN_CONFLICT", "new loan conflicts with an active loan"),
    ("borrow_conflict_anl", "anl", r'''(anl 1
  (module rp.neg_borrow_conflict_anl)
  (fn main (params) (ret u32) (effects)
    (let x (const u32 5))
    (let n (with-borrow x r
      (with-borrow-mut x m (write m (const u32 9)))))
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "new loan conflicts with an active loan"),
    ("shared_immutable_store", "anlir", r'''(anlir 1 (module rp.neg_shared_immutable)
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (const u32 1))
      (let %1 (shared.new %0))
      (let %2 (const u32 2))
      (store (deref %1) %2)
      (shared.drop %1)
      (return))))))
''', "E_TYPE_INVALID", "shared payload is immutable"),
    ("region_close_live", "anlir", r'''(anlir 1 (module rp.neg_region_close_live)
  (functions (fn f (params (x u32)) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (region.open d0))
      (let %1 (borrow.shared !a d0 $x))
      (region.close %0)
      (loan.end !a)
      (return))))))
''', "E_REGION_CLOSE_LIVE", "loan is still active"),
]

RUNTIME_TRAP_CASES = [
    ("check_cond_false", "anlir", r'''(anlir 1 (module rp.trap_check_cond_false)
  (functions (fn main (params) (ret i32) (effects alloc abort)
    (blocks (block @entry
      (let %0 (const u32 5))
      (let %1 (own.new %0))
      (own.drop %1)
      (let %2 (const bool false))
      (check.cond %2)
      (let %3 (const i32 0))
      (return %3))))))
''', TRAP_CONTRACT),
    ("slice_bounds_false", "anl", r'''(anl 1
  (module rp.trap_slice_bounds)
  (fn main (params) (ret u32) (effects io)
    (let arr (array u32 (const u32 10) (const u32 20)))
    (let st (const u64 2))
    (let n (const u64 1))
    (let v (with-slice arr st n s (len s)))
    (println v)
    (return (const u32 0))))
''', TRAP_SLICE),
    ("bounds_proven_index", "anlir", r'''(anlir 1 (module rp.trap_bounds_index)
  (functions
    (fn main
      (params)
      (ret i32)
      (effects)
      (locals (i i32) (arr (array u32 4)))
      (blocks
        (block @entry
          (let %7 (const u32 0))
          (let %8 (make.array (array u32 4) %7 %7 %7 %7))
          (store $arr %8)
          (let %6 (const i32 -1))
          (store $i %6)
          (let %0 (const i32 2))
          (let %1 (copy $i))
          (let %2 (cmp ge i32 %0 %1))
          (switch %2 (case true @ok) (case false @bad)))
        (block @ok
          (let %3 (index.proven.shared frame !a $arr %1))
          (loan.end !a)
          (drop $arr)
          (let %4 (const i32 0))
          (return %4))
        (block @bad
          (drop $arr)
          (let %5 (const i32 0))
          (return %5))))))
''', TRAP_BOUNDS),
]


def test_wiring():
    global WIRING_COUNT
    makefile = MAKEFILE.read_text(encoding="utf-8")
    if not re.search(r"^region-parity-test:", makefile, re.M):
        fail("wiring: Makefile missing region-parity-test target")
    target = re.search(r"^region-parity-test:.*?(?=^\S|\Z)", makefile, re.M | re.S)
    if not target or "tests/region_parity_smoke.py" not in target.group(0):
        fail("wiring: Makefile region-parity-test does not run "
             "tests/region_parity_smoke.py")
    if "make region-parity-test" not in CI.read_text(encoding="utf-8"):
        fail("wiring: CI workflow missing make region-parity-test step")
    ai_doc = AI_DOC.read_text(encoding="utf-8")
    for needle in ("make region-parity-test", "tests/region_parity_smoke.py"):
        if needle not in ai_doc:
            fail(f"wiring: docs/AI_TOOLING.md missing {needle!r}")
    llvm_doc = LLVM_DOC.read_text(encoding="utf-8")
    for needle in ("make region-parity-test", "tests/region_parity_smoke.py",
                   "anl trap: E_CONTROL_FLOW: contract check failed"):
        if needle not in llvm_doc:
            fail(f"wiring: docs/LLVM_BACKEND.md missing {needle!r}")
    completion = COMPLETION_DOC.read_text(encoding="utf-8")
    for needle in ("make region-parity-test", "tests/region_parity_smoke.py"):
        if needle not in completion:
            fail(f"wiring: docs/LANGUAGE_COMPLETION.md missing {needle!r}")
    sync_text = SYNC.read_text(encoding="utf-8")
    for needle in ('"region-parity-test"', "tests/region_parity_smoke.py"):
        if needle not in sync_text:
            fail(f"wiring: scripts/check_sync.py missing {needle!r}")
    changelog = CHANGELOG.read_text(encoding="utf-8")
    for needle in ("region-parity-test", "tests/region_parity_smoke.py"):
        if needle not in changelog:
            fail(f"wiring: CHANGELOG.md missing {needle!r}")
    if (STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes()):
        fail("wiring: docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    WIRING_COUNT += 1
    print("REGION_PARITY_CASE kind=wiring name=repo makefile=ok ci=ok "
          "ai_tooling=ok llvm_backend=ok language_completion=ok "
          "check_sync=ok changelog=ok stdlib_mirror=ok")


def main():
    try:
        for name, ext, source, expected, needles in POSITIVE_CASES:
            test_dual_positive("positive", name, ext, source, expected,
                               needles)
        for name, ext, source, expected, needles in BOUNDARY_CASES:
            test_dual_positive("boundary", name, ext, source, expected,
                               needles)
        for name, ext, source, code, message in STATIC_NEGATIVE_CASES:
            test_static_negative(name, ext, source, code, message)
        for name, ext, source, expected_stderr in RUNTIME_TRAP_CASES:
            test_runtime_trap(name, ext, source, expected_stderr)
        test_wiring()
        asan_note = ("ASan/LSan preload" if LIBASAN
                     else "ASan/LSan preload unavailable")
        print(f"REGION_PARITY_OK: {POSITIVE_COUNT} positive dual-backend cases, "
              f"{BOUNDARY_COUNT} boundary cases, {STATIC_NEG_COUNT} static "
              f"negative diagnostic-code parity cases, {RUNTIME_TRAP_COUNT} "
              f"runtime trap parity cases, {WIRING_COUNT} wiring check; "
              f"interpreter/native identical output, deterministic IR policy, "
              f"sanitized IR/UBSan and sanitized compiler verified "
              f"({asan_note})")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
