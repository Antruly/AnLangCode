#!/usr/bin/env python3
"""BA-001b: deterministic `proven` proof-failure trap semantics.

Verifies the unified contract shared by the reference interpreter and the
LLVM native backend:

- positive `proven` programs (bounds proof facts, arithmetic range/div/shift/
  negation proofs, boundary values) execute identically on both backends;
- `wrap`/`checked` modes keep their existing semantics (wrapping results and
  `ok=false` result values, never traps);
- programs accepted by the current validator whose runtime values violate a
  `proven` proof obligation terminate with the same canonical
  `anl trap: E_*: ...` stderr line and exit code 70 on the interpreter,
  `clang`-compiled textual IR, `anlangc native-run`, and ASan/UBSan builds;
- verifier proof failures (bounds/arith/div/shift/neg proof missing, loan
  conflict, uninitialized read, region escape) are rejected deterministically
  by `check`, `run`, `emit-llvm`, `build` and `native-run` with exit code 1,
  the expected diagnostic code/message, no emitted IR/binary (or overwrite),
  and no clang invocation;
- docs, Makefile, CI and sync expectations reference `make proven-trap-test`.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = Path(os.environ.get("ANLANG") or (ROOT / "build" / "anlangc"))
MAKEFILE = ROOT / "Makefile"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
CORE_IR_DOC = ROOT / "docs" / "CORE_IR.md"
LLVM_BACKEND_DOC = ROOT / "docs" / "LLVM_BACKEND.md"
LANG_COMPLETION_DOC = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SYNC = ROOT / "scripts" / "check_sync.py"

CLANG = shutil.which("clang")
CC = shutil.which("cc") or shutil.which("gcc")
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not CLANG:
    raise SystemExit("clang missing; proven trap smoke requires clang")

TRAP_EXIT_CODE = 70
BANNED_IR = ("noalias", "nonnull", "dereferenceable", "!tbaa", "!noalias",
             "getelementptr inbounds i8", "llvm.assume")

TMP = Path(tempfile.mkdtemp(prefix="anl-proven-trap-"))
POSITIVE_COUNT = 0
TRAP_COUNT = 0
NEGATIVE_COUNT = 0

PROVEN_POSITIVE = r'''(anlir 1 (module pt.positive_final)
  (functions
    (fn at_index
      (params (i u32))
      (ret u32)
      (effects)
      (locals (arr (array u32 4)))
      (blocks
        (block @entry
          (let %0 (const u32 10))
          (let %1 (const u32 20))
          (let %2 (const u32 30))
          (let %3 (const u32 40))
          (let %4 (make.array (array u32 4) %0 %1 %2 %3))
          (store $arr %4)
          (let %5 (copy $i))
          (let %6 (const u32 4))
          (let %7 (cmp lt u32 %5 %6))
          (switch %7 (case true @ok) (case false @bad)))
        (block @ok
          (let %8 (index.proven.shared frame !a $arr %5))
          (let %9 (copy (deref %8)))
          (loan.end !a)
          (drop $arr)
          (return %9))
        (block @bad
          (drop $arr)
          (let %10 (const u32 0))
          (return %10))))
    (fn add_small
      (params (x u32) (y u32))
      (ret u32)
      (effects)
      (blocks
        (block @entry
          (let %0 (copy $x))
          (let %1 (copy $y))
          (let %2 (const u32 100))
          (let %3 (const u32 100))
          (let %4 (cmp lt u32 %0 %2))
          (let %5 (cmp lt u32 %1 %3))
          (switch %4 (case true @chk) (case false @bad)))
        (block @chk (switch %5 (case true @ok) (case false @bad)))
        (block @ok
          (let %6 (arith proven add u32 %0 %1))
          (return %6))
        (block @bad
          (let %7 (const u32 0))
          (return %7))))
    (fn main
      (params)
      (ret i32)
      (effects io)
      (blocks
        (block @entry
          (let %0 (const u32 3))
          (let %1 (call at_index %0))
          (print %1)
          (print " ")
          (let %2 (const u32 7))
          (let %3 (const u32 9))
          (let %4 (call add_small %2 %3))
          (print %4)
          (print " ")
          (let %5 (const u32 4294967294))
          (let %6 (const u32 1))
          (let %7 (arith proven add u32 %5 %6))
          (print %7)
          (print " ")
          (let %8 (const u32 4294967295))
          (let %9 (const u32 1))
          (let %10 (arith proven sub u32 %8 %9))
          (print %10)
          (print " ")
          (let %11 (const u32 65535))
          (let %12 (const u32 65535))
          (let %13 (arith proven mul u32 %11 %12))
          (print %13)
          (print " ")
          (let %14 (const i32 -100))
          (let %15 (const i32 2))
          (let %16 (arith proven div i32 %14 %15))
          (print %16)
          (print " ")
          (let %17 (const u32 100))
          (let %18 (const u32 7))
          (let %19 (arith proven rem u32 %17 %18))
          (print %19)
          (print " ")
          (let %20 (const u32 1))
          (let %21 (const u32 31))
          (let %22 (shift proven shl u32 %20 %21))
          (print %22)
          (print " ")
          (let %23 (const i32 -2147483647))
          (let %24 (unary neg proven i32 %23))
          (print %24)
          (print "\n")
          (let %25 (const i32 0))
          (return %25))))))
'''
PROVEN_POSITIVE_OUT = (
    b"40 16 4294967295 4294967294 4294836225 -50 2 2147483648 2147483647\n")

NON_PROVEN = r'''(anlir 1 (module pt.nonproven)
  (functions
    (fn chk_add (params (a u32) (b u32)) (ret bool) (effects)
      (blocks
        (block @entry
          (let %0 (copy $a))
          (let %1 (copy $b))
          (let %2 (arith checked add u32 %0 %1))
          (let %3 (result.is-ok %2))
          (switch %3 (case true @ok) (case false @err)))
        (block @ok
          (let %4 (result.take-ok %2))
          (let %5 (const bool true))
          (return %5))
        (block @err
          (result.take-err %2)
          (let %6 (const bool false))
          (return %6))))
    (fn chk_div (params (a u32) (b u32)) (ret bool) (effects)
      (blocks
        (block @entry
          (let %0 (copy $a))
          (let %1 (copy $b))
          (let %2 (arith checked div u32 %0 %1))
          (let %3 (result.is-ok %2))
          (switch %3 (case true @ok) (case false @err)))
        (block @ok
          (let %4 (result.take-ok %2))
          (let %5 (const bool true))
          (return %5))
        (block @err
          (result.take-err %2)
          (let %6 (const bool false))
          (return %6))))
    (fn chk_shift (params (a u32) (b u32)) (ret bool) (effects)
      (blocks
        (block @entry
          (let %0 (copy $a))
          (let %1 (copy $b))
          (let %2 (shift checked shl u32 %0 %1))
          (let %3 (result.is-ok %2))
          (switch %3 (case true @ok) (case false @err)))
        (block @ok
          (let %4 (result.take-ok %2))
          (let %5 (const bool true))
          (return %5))
        (block @err
          (result.take-err %2)
          (let %6 (const bool false))
          (return %6))))
    (fn main
      (params)
      (ret i32)
      (effects io)
      (locals (arr (array u32 2)))
      (blocks
        (block @entry
          (let %0 (const u32 10))
          (let %1 (const u32 20))
          (let %2 (make.array (array u32 2) %0 %1))
          (store $arr %2)
          (let %3 (const u32 4294967295))
          (let %4 (const u32 1))
          (let %5 (arith wrap add u32 %3 %4))
          (print %5)
          (print " ")
          (let %7 (const u32 33))
          (let %6 (shift wrap shl u32 %4 %7))
          (print %6)
          (print " ")
          (let %8 (call chk_add %3 %4))
          (print %8)
          (print " ")
          (let %9 (call chk_div %4 %5))
          (print %9)
          (print " ")
          (let %10 (const u32 33))
          (let %11 (call chk_shift %4 %10))
          (print %11)
          (print " ")
          (let %12 (const u32 5))
          (let %13 (index.checked.shared frame !a $arr %12))
          (let %14 (result.is-ok %13))
          (switch %14 (case true @ok) (case false @err)))
        (block @ok
          (let %15 (result.take-ok %13))
          (loan.end !a)
          (print "true")
          (print "\n")
          (drop $arr)
          (let %16 (const i32 0))
          (return %16))
        (block @err
          (result.take-err %13)
          (loan.end !a)
          (print "false")
          (print "\n")
          (drop $arr)
          (let %17 (const i32 0))
          (return %17))))))
'''
NON_PROVEN_OUT = b"0 2 false false false false\n"

# Runtime proof-obligation violations. The current validator accepts these
# programs (its constant-range / signed-nonnegative approximation is
# incomplete), but at runtime the proven fact does not hold. Both backends
# must trap deterministically instead of continuing with UB/wrapped values.
RUNTIME_TRAPS = {
    "bounds": (
        r'''(anlir 1 (module pt.trap_bounds)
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
''',
        "anl trap: E_BOUNDS_PROOF_MISSING: bounds proof failed at runtime"),
    "arith_add": (
        r'''(anlir 1 (module pt.trap_add)
  (functions
    (fn main (params) (ret i32) (effects)
      (blocks (block @entry
        (let %0 (const i32 -2147483649))
        (let %1 (const i32 1))
        (let %2 (arith proven add i32 %0 %1))
        (let %3 (const i32 0))
        (return %3))))))
''',
        "anl trap: E_ARITH_PROOF_MISSING: arithmetic proof failed at runtime"),
    "arith_sub": (
        r'''(anlir 1 (module pt.trap_sub)
  (functions
    (fn main (params) (ret i32) (effects)
      (blocks (block @entry
        (let %0 (const i32 2147483648))
        (let %1 (const i32 2147483647))
        (let %2 (arith proven sub i32 %0 %1))
        (let %3 (const i32 0))
        (return %3))))))
''',
        "anl trap: E_ARITH_PROOF_MISSING: arithmetic proof failed at runtime"),
    "arith_div_zero": (
        r'''(anlir 1 (module pt.trap_divzero)
  (functions
    (fn main (params) (ret i32) (effects)
      (blocks (block @entry
        (let %0 (const u32 10))
        (let %1 (const u32 4294967296))
        (let %2 (arith proven div u32 %0 %1))
        (let %3 (const i32 0))
        (return %3))))))
''',
        "anl trap: E_ARITH_PROOF_MISSING: division by zero was not proven away"),
    "arith_rem_zero": (
        r'''(anlir 1 (module pt.trap_remzero)
  (functions
    (fn main (params) (ret i32) (effects)
      (blocks (block @entry
        (let %0 (const u32 10))
        (let %1 (const u32 4294967296))
        (let %2 (arith proven rem u32 %0 %1))
        (let %3 (const i32 0))
        (return %3))))))
''',
        "anl trap: E_ARITH_PROOF_MISSING: division by zero was not proven away"),
    "arith_div_overflow": (
        r'''(anlir 1 (module pt.trap_divovf)
  (functions
    (fn main (params) (ret i32) (effects)
      (blocks (block @entry
        (let %0 (const i32 2147483648))
        (let %1 (const i32 4294967295))
        (let %2 (arith proven div i32 %0 %1))
        (let %3 (const i32 0))
        (return %3))))))
''',
        "anl trap: E_ARITH_PROOF_MISSING: signed division overflow was not proven away"),
    "shift_range": (
        r'''(anlir 1 (module pt.trap_shift)
  (functions
    (fn main (params) (ret i32) (effects)
      (locals (k i32))
      (blocks (block @entry
        (let %0 (const i32 1))
        (let %1 (const i32 -1))
        (store $k %1)
        (let %2 (const i32 2))
        (let %3 (copy $k))
        (let %4 (cmp ge i32 %2 %3))
        (switch %4 (case true @ok) (case false @bad)))
      (block @ok
        (let %5 (shift proven shl i32 %0 %3))
        (let %6 (const i32 0))
        (return %6))
      (block @bad
        (let %7 (const i32 0))
        (return %7))))))
''',
        "anl trap: E_ARITH_PROOF_MISSING: shift proof failed at runtime"),
    "neg_overflow": (
        r'''(anlir 1 (module pt.trap_neg)
  (functions
    (fn main (params) (ret i32) (effects)
      (blocks (block @entry
        (let %0 (const i32 2147483648))
        (let %1 (unary neg proven i32 %0))
        (let %2 (const i32 0))
        (return %2))))))
''',
        "anl trap: E_ARITH_PROOF_MISSING: negation proof failed at runtime"),
}

NEGATIVE_CASES = {
    "bounds_proof_missing": (
        r'''(anlir 1 (module pt.neg_bounds)
  (functions
    (fn f
      (params (i u32))
      (ret unit)
      (effects)
      (locals (arr (array u32 2)))
      (blocks
        (block @entry
          (let %0 (copy $i))
          (let %1 (index.proven.shared frame !a $arr %0))
          (loan.end !a)
          (return))))))
''',
        "E_BOUNDS_PROOF_MISSING",
        "bounds proof obligation not discharged"),
    "arith_proof_missing": (
        r'''(anlir 1 (module pt.neg_arith)
  (functions
    (fn f
      (params (a u32) (b u32))
      (ret unit)
      (effects)
      (blocks
        (block @entry
          (let %0 (copy $a))
          (let %1 (copy $b))
          (let %2 (arith proven add u32 %0 %1))
          (return))))))
''',
        "E_ARITH_PROOF_MISSING",
        "arithmetic proof obligation not discharged"),
    "div_proof_missing": (
        r'''(anlir 1 (module pt.neg_div)
  (functions
    (fn f
      (params (a u32) (b u32))
      (ret unit)
      (effects)
      (blocks
        (block @entry
          (let %0 (copy $a))
          (let %1 (copy $b))
          (let %2 (arith proven div u32 %0 %1))
          (return))))))
''',
        "E_ARITH_PROOF_MISSING",
        "arithmetic proof obligation not discharged"),
    "shift_proof_missing": (
        r'''(anlir 1 (module pt.neg_shift)
  (functions
    (fn f
      (params (a u32) (b u32))
      (ret unit)
      (effects)
      (blocks
        (block @entry
          (let %0 (copy $a))
          (let %1 (copy $b))
          (let %2 (shift proven shl u32 %0 %1))
          (return))))))
''',
        "E_ARITH_PROOF_MISSING",
        "arithmetic proof obligation not discharged"),
    "neg_proof_missing": (
        r'''(anlir 1 (module pt.neg_unary)
  (functions
    (fn f
      (params (a i32))
      (ret unit)
      (effects)
      (blocks
        (block @entry
          (let %0 (copy $a))
          (let %1 (unary neg proven i32 %0))
          (return))))))
''',
        "E_ARITH_PROOF_MISSING",
        "negation proof obligation not discharged"),
    "loan_conflict": (
        r'''(anlir 1 (module pt.neg_loan)
  (functions
    (fn f
      (params (x u32))
      (ret unit)
      (effects)
      (blocks
        (block @entry
          (let %0 (borrow.mut !a frame $x))
          (let %1 (borrow.mut !b frame $x))
          (loan.end !b)
          (loan.end !a)
          (return))))))
''',
        "E_LOAN_CONFLICT",
        "new loan conflicts with an active loan"),
    "uninitialized_read": (
        r'''(anlir 1 (module pt.neg_init)
  (functions
    (fn f (params) (ret unit) (effects) (locals (x u32))
      (blocks (block @entry (let %0 (copy $x)) (return))))))
''',
        "E_INIT_READ",
        "read of uninitialized local"),
    "region_escape": (
        r'''(anlir 1 (module pt.neg_escape)
  (functions
    (fn f (params (x u32)) (ret (ref frame u32)) (effects)
      (blocks (block @entry
        (let %0 (borrow.shared !a frame $x))
        (return %0))))))
''',
        "E_REGION_ESCAPE",
        "reference to frame or dynamic region escapes by return"),
}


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
                "ANLANG_RUNTIME_ARCHIVE"):
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def run(args, cwd=ROOT, env=None, timeout=120):
    return subprocess.run([str(a) for a in args], cwd=str(cwd),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def asan_env():
    env = clean_env()
    libasan = next((p for p in [
        "/usr/lib/x86_64-linux-gnu/libasan.so.8",
        "/usr/lib/x86_64-linux-gnu/libasan.so.6",
    ] if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:",
                   "UndefinedBehaviorSanitizer"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def compiler_supports_sanitizers():
    if not CC:
        return False
    probe_c = TMP / "_san_probe.c"
    probe_o = TMP / "_san_probe"
    try:
        probe_c.write_text("int main(void) { return 0; }\n")
        p = run([CC, "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                 str(probe_c), "-o", str(probe_o)])
        return p.returncode == 0
    finally:
        probe_c.unlink(missing_ok=True)
        probe_o.unlink(missing_ok=True)


def check_ir_policy(name, ll):
    for banned in BANNED_IR:
        if banned in ll:
            fail(f"{name}: emitted LLVM IR contains forbidden token {banned!r}")


def write_case(name, ext, source):
    path = TMP / f"{name}{ext}"
    path.write_text(source, encoding="utf-8")
    return path


def build_sanitized(tmp, name, ll_path):
    obj = tmp / f"{name}.san.o"
    exe = tmp / f"{name}.san"
    compiled = run([CLANG, "-O1", "-g", "-fsanitize=address,undefined",
                    "-fno-omit-frame-pointer", "-c", "-x", "ir",
                    str(ll_path), "-o", str(obj)])
    if compiled.returncode != 0:
        fail(f"{name}: sanitized IR compile failed",
             compiled.stdout, compiled.stderr)
    linked = run([CC, "-fsanitize=address,undefined",
                  "-fno-omit-frame-pointer", str(obj),
                  "-lz", "-ldl", "-lm", "-lpthread", "-o", str(exe)])
    if linked.returncode != 0:
        fail(f"{name}: sanitized link failed", linked.stdout, linked.stderr)
    return exe


def test_positive(name, source, expected_native):
    global POSITIVE_COUNT
    path = write_case(name, ".anlir", source)
    checked = run([str(ANLANG), "check", str(path)])
    if checked.returncode != 0 or checked.stderr:
        fail(f"{name}: check failed", checked.stdout, checked.stderr)

    interp = run([str(ANLANG), "run", str(path)])
    want_interp = expected_native + b"0\n"
    if interp.returncode != 0 or interp.stderr:
        fail(f"{name}: interpreter failed", f"rc={interp.returncode}",
             interp.stdout, interp.stderr)
    if interp.stdout != want_interp:
        fail(f"{name}: interpreter output mismatch",
             f"got={interp.stdout!r} want={want_interp!r}")

    ll_path = TMP / f"{name}.ll"
    emitted = run([str(ANLANG), "emit-llvm", str(path), str(ll_path)])
    if emitted.returncode != 0 or emitted.stderr:
        fail(f"{name}: emit-llvm failed", emitted.stdout, emitted.stderr)
    ll = ll_path.read_text(encoding="utf-8")
    check_ir_policy(name, ll)

    exe = TMP / name
    built = run([CLANG, "-O2", "-g", str(ll_path), "-o", str(exe)])
    if built.returncode != 0:
        fail(f"{name}: clang build failed", built.stdout, built.stderr)
    native = run([str(exe)])
    if native.returncode != 0 or native.stderr:
        fail(f"{name}: native failed", f"rc={native.returncode}",
             native.stdout, native.stderr)
    if native.stdout != expected_native:
        fail(f"{name}: native output mismatch",
             f"got={native.stdout!r} want={expected_native!r}")

    leaked = run([str(exe)], env=asan_env())
    if leaked.returncode != 0 or leaked.stdout != expected_native:
        fail(f"{name}: ASan/LSAN run mismatch", f"rc={leaked.returncode}",
             leaked.stdout, leaked.stderr)
    check_sanitizer(f"{name} ASan/LSAN", leaked.stderr)

    san_exe = build_sanitized(TMP, name, ll_path)
    san = run([str(san_exe)])
    if san.returncode != 0 or san.stdout != expected_native:
        fail(f"{name}: sanitized run mismatch", f"rc={san.returncode}",
             san.stdout, san.stderr)
    check_sanitizer(f"{name} sanitized", san.stderr)
    POSITIVE_COUNT += 1


def test_runtime_trap(name, source, message):
    global TRAP_COUNT
    path = write_case(f"trap_{name}", ".anlir", source)
    want_err = (message + "\n").encode("utf-8")
    checked = run([str(ANLANG), "check", str(path)])
    if checked.returncode != 0 or checked.stderr:
        fail(f"trap_{name}: check failed", checked.stdout, checked.stderr)

    interp = run([str(ANLANG), "run", str(path)])
    if interp.returncode != TRAP_EXIT_CODE or interp.stdout != b"":
        fail(f"trap_{name}: interpreter trap mismatch",
             f"rc={interp.returncode} want={TRAP_EXIT_CODE}",
             f"stdout={interp.stdout!r}", interp.stderr)
    if interp.stderr != want_err:
        fail(f"trap_{name}: interpreter stderr mismatch",
             f"got={interp.stderr!r} want={want_err!r}")

    ll_path = TMP / f"trap_{name}.ll"
    emitted = run([str(ANLANG), "emit-llvm", str(path), str(ll_path)])
    if emitted.returncode != 0 or emitted.stderr:
        fail(f"trap_{name}: emit-llvm failed", emitted.stdout, emitted.stderr)
    ll = ll_path.read_text(encoding="utf-8")
    check_ir_policy(f"trap_{name}", ll)
    if message not in ll:
        fail(f"trap_{name}: canonical trap message missing from IR",
             message, ll[:2000])
    if f"call void @exit(i32 {TRAP_EXIT_CODE})" not in ll:
        fail(f"trap_{name}: deterministic exit code call missing from IR", ll[:2000])

    exe = TMP / f"trap_{name}"
    built = run([CLANG, "-O2", str(ll_path), "-o", str(exe)])
    if built.returncode != 0:
        fail(f"trap_{name}: clang build failed", built.stdout, built.stderr)
    native = run([str(exe)])
    if native.returncode != TRAP_EXIT_CODE or native.stdout != b"":
        fail(f"trap_{name}: native trap mismatch",
             f"rc={native.returncode} want={TRAP_EXIT_CODE}",
             f"stdout={native.stdout!r}", native.stderr)
    if native.stderr != want_err:
        fail(f"trap_{name}: native stderr mismatch",
             f"got={native.stderr!r} want={want_err!r}")

    nr = run([str(ANLANG), "native-run", str(path)])
    if nr.returncode != TRAP_EXIT_CODE or nr.stdout != b"" or nr.stderr != want_err:
        fail(f"trap_{name}: native-run trap mismatch",
             f"rc={nr.returncode} stdout={nr.stdout!r}", nr.stderr)

    san_exe = build_sanitized(TMP, f"trap_{name}", ll_path)
    san = run([str(san_exe)])
    if san.returncode != TRAP_EXIT_CODE or san.stdout != b"":
        fail(f"trap_{name}: sanitized trap mismatch",
             f"rc={san.returncode} want={TRAP_EXIT_CODE}", san.stderr)
    if san.stderr != want_err:
        fail(f"trap_{name}: sanitized stderr mismatch",
             f"got={san.stderr!r} want={want_err!r}")
    check_sanitizer(f"trap_{name} sanitized", san.stderr)
    TRAP_COUNT += 1


def write_fake_clang():
    marker = TMP / "fake_clang.marker"
    script = TMP / "fake_clang.sh"
    script.write_text("#!/bin/sh\nprintf invoked > \"$FAKE_CLANG_MARKER\"\n"
                      "echo 'clang invocation reached for rejected program' >&2\n"
                      "exit 99\n")
    script.chmod(0o755)
    return script, marker


def test_negative_compile(name, source, code, message, fake_clang, marker):
    global NEGATIVE_COUNT
    path = write_case(f"neg_{name}", ".anlir", source)

    def check_reject(label, args, env=None):
        r = run(args, env=env)
        out = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1:
            fail(f"{name}: {label} expected exit code 1, got {r.returncode}", out)
        if code not in out:
            fail(f"{name}: {label} missing diagnostic code {code!r}", out)
        if message not in out:
            fail(f"{name}: {label} missing message {message!r}", out)
        return out

    check_reject("check", [str(ANLANG), "check", str(path)])
    check_reject("run", [str(ANLANG), "run", str(path)])

    ll_path = TMP / f"neg_{name}.ll"
    ll_path.write_bytes(b"SENTINEL-IR\n")
    check_reject("emit-llvm", [str(ANLANG), "emit-llvm", str(path), str(ll_path)])
    if ll_path.read_bytes() != b"SENTINEL-IR\n":
        fail(f"{name}: emit-llvm overwrote output for rejected program")

    exe_path = TMP / f"neg_{name}.bin"
    exe_path.write_bytes(b"SENTINEL-BIN\n")
    env = clean_env({"ANLANG_CLANG": str(fake_clang),
                     "FAKE_CLANG_MARKER": str(marker)})
    marker.unlink(missing_ok=True)
    check_reject("build", [str(ANLANG), "build", str(path), "-o", str(exe_path)],
                 env=env)
    if exe_path.read_bytes() != b"SENTINEL-BIN\n":
        fail(f"{name}: build overwrote output for rejected program")
    if marker.exists():
        fail(f"{name}: build invoked clang for rejected program")

    marker.unlink(missing_ok=True)
    check_reject("native-run", [str(ANLANG), "native-run", str(path)], env=env)
    if marker.exists():
        fail(f"{name}: native-run invoked clang for rejected program")
    NEGATIVE_COUNT += 1


def test_tooling_sync():
    makefile = MAKEFILE.read_text(encoding="utf-8")
    ai_doc = AI_DOC.read_text(encoding="utf-8")
    core_ir = CORE_IR_DOC.read_text(encoding="utf-8")
    llvm_doc = LLVM_BACKEND_DOC.read_text(encoding="utf-8")
    lang_doc = LANG_COMPLETION_DOC.read_text(encoding="utf-8")
    ci = CI.read_text(encoding="utf-8")
    sync = SYNC.read_text(encoding="utf-8")
    if "proven-trap-test:" not in makefile:
        fail("tooling sync: Makefile missing proven-trap-test target")
    if "make proven-trap-test" not in ai_doc:
        fail("tooling sync: docs/AI_TOOLING.md missing make proven-trap-test")
    if "make proven-trap-test" not in ci:
        fail("tooling sync: ci.yml missing make proven-trap-test step")
    if '"proven-trap-test"' not in sync:
        fail("tooling sync: scripts/check_sync.py missing proven-trap-test")
    for needle in ("anl trap:", "E_BOUNDS_PROOF_MISSING",
                   "E_ARITH_PROOF_MISSING", "70"):
        if needle not in core_ir:
            fail(f"tooling sync: docs/CORE_IR.md missing {needle!r}")
    if "尚未统一为运行时 trap" in llvm_doc:
        fail("tooling sync: docs/LLVM_BACKEND.md still describes proven trap gap")
    if "尚未统一 trap" in lang_doc:
        fail("tooling sync: docs/LANGUAGE_COMPLETION.md still describes proven trap gap")
    if "tests/proven_trap_smoke.py" not in lang_doc:
        fail("tooling sync: docs/LANGUAGE_COMPLETION.md missing proven trap smoke")


def main():
    try:
        if not compiler_supports_sanitizers():
            fail("no working C compiler sanitizer runtime for ASan/UBSan")
        fake_clang, marker = write_fake_clang()
        test_positive("proven_positive", PROVEN_POSITIVE, PROVEN_POSITIVE_OUT)
        test_positive("non_proven_modes", NON_PROVEN, NON_PROVEN_OUT)
        for name, (source, message) in RUNTIME_TRAPS.items():
            test_runtime_trap(name, source, message)
        for name, (source, code, message) in NEGATIVE_CASES.items():
            test_negative_compile(name, source, code, message,
                                  fake_clang, marker)
        test_tooling_sync()
        print(f"PROVEN_TRAP_SMOKE_OK: {POSITIVE_COUNT} positive dual-backend "
              f"cases, {TRAP_COUNT} runtime trap cases "
              f"(interpreter/clang/native-run/ASan/UBSan), "
              f"{NEGATIVE_COUNT} verifier rejection cases, tooling sync ok")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
