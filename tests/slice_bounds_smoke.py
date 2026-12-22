#!/usr/bin/env python3
"""BA-008/009: runtime slice bounds and with-index boundary contract.

Verifies the vertical slice for runtime-evaluated `with-slice` /
`with-slice-mut` START/LEN bounds on both the reference interpreter and the
LLVM native backend:

- runtime expressions (locals, arithmetic, u32/u64/i64 non-negative values)
  work as slice bounds; literals keep the classic Core shape;
- boundary values are exact: zero length at 0, 0 < start < N, and start == N,
  full slices, and the last single element;
- out-of-range, negative signed values and start/len overflow trap
  deterministically with the canonical line
  `anl trap: E_CONTROL_FLOW: slice bounds out of range` and exit code 70 on
  the interpreter, clang-compiled IR, `anlangc native-run`, ASan/UBSan builds
  and the sanitized compiler, with no undefined behaviour or sanitizer report;
- compile-time integer literals that are out of range or negative are still
  rejected by `check`/`run`/`emit-llvm`/`build`, and non-integer bounds are
  rejected with `E_TYPE_MISMATCH`;
- `with-index`/`with-index-mut` accept runtime indices (including signed
  negative and u64-maximum values) and take the fallback branch without UB;
- non-Copy `deref` keeps the stable `E_UNSUPPORTED` diagnostic;
- direct Core `.anlir` slice.from with integer temporaries and literal bounds
  matches both backends;
- docs, Makefile, CI, sync expectations and the mirrored STDLIB docs stay in
  sync.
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
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
ANL_FORMAT = ROOT / "docs" / "ANL_FORMAT.md"
LANGUAGE_COMPLETION = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
LLVM_BACKEND_DOC = ROOT / "docs" / "LLVM_BACKEND.md"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SYNC = ROOT / "scripts" / "check_sync.py"

CLANG = shutil.which("clang")
CC = shutil.which("cc") or shutil.which("gcc")
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make slice-bounds-test")
if not CLANG:
    raise SystemExit("clang missing; slice bounds smoke requires clang")

TRAP_RC = 70
TRAP_MSG = b"anl trap: E_CONTROL_FLOW: slice bounds out of range\n"
BANNED_IR = ("noalias", "nonnull", "dereferenceable", "!tbaa", "!noalias",
             "llvm.assume")
LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-slice-bounds-"))
POSITIVE_COUNT = 0
TRAP_COUNT = 0
NEGATIVE_COUNT = 0
SAN_COUNT = 0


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
    if extra:
        env.update(extra)
    return env


def asan_env():
    env = clean_env()
    if LIBASAN:
        env["LD_PRELOAD"] = LIBASAN
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def san_env():
    return clean_env({
        "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1:abort_on_error=1",
        "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1",
    })


def run(args, env=None, exe=None, timeout=180):
    cmd = [str(exe if exe is not None else ANLANG)] + [str(a) for a in args]
    return subprocess.run(cmd, cwd=str(ROOT),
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


def write_case(name, ext, source):
    path = TMP / f"{name}{ext}"
    path.write_text(source, encoding="utf-8")
    return path


def emit_llvm(name, path):
    ll = TMP / f"{name}.ll"
    r = run(["emit-llvm", path, ll])
    if r.returncode != 0 or r.stderr:
        fail(f"{name}: emit-llvm failed", r.stdout, r.stderr)
    text = ll.read_text(encoding="utf-8", errors="replace")
    for banned in BANNED_IR:
        if banned in text:
            fail(f"{name}: emitted IR contains forbidden token {banned!r}")
    return ll, text


def run_tool(args):
    return subprocess.run([str(a) for a in args], cwd=str(ROOT),
                          env=clean_env(), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=180)


def build_sanitized_ir(name, ll_path):
    obj = TMP / f"{name}.san.o"
    exe = TMP / f"{name}.san"
    compiled = run_tool([CLANG, "-O1", "-g", "-fsanitize=address,undefined",
                         "-fno-omit-frame-pointer", "-c", "-x", "ir",
                         str(ll_path), "-o", str(obj)])
    if compiled.returncode != 0:
        fail(f"{name}: sanitized IR compile failed",
             compiled.stdout, compiled.stderr)
    linked = run_tool([CC, "-fsanitize=address,undefined",
                       "-fno-omit-frame-pointer", str(obj),
                       "-lz", "-ldl", "-lm", "-lpthread", "-o", str(exe)])
    if linked.returncode != 0:
        fail(f"{name}: sanitized link failed", linked.stdout, linked.stderr)
    return exe


def run_native_exe(label, exe, expected_stdout, expected_rc, expected_stderr,
                   use_asan_preload=True):
    clean = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=120)
    if (clean.returncode != expected_rc or clean.stdout != expected_stdout or
            clean.stderr != expected_stderr):
        fail(f"{label}: native mismatch",
             f"rc={clean.returncode} want={expected_rc}",
             "stdout: " + repr(clean.stdout),
             "expected stdout: " + repr(expected_stdout),
             "stderr: " + repr(clean.stderr),
             "expected stderr: " + repr(expected_stderr))
    if use_asan_preload:
        leaked = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=120)
        if (leaked.returncode != expected_rc or
                leaked.stdout != expected_stdout or
                leaked.stderr != expected_stderr):
            fail(f"{label}: ASan/LSAN run mismatch",
                 f"rc={leaked.returncode} want={expected_rc}",
                 "stdout: " + repr(leaked.stdout),
                 "stderr: " + repr(leaked.stderr))
        check_no_sanitizer(f"{label} ASan/LSAN", leaked.stderr)


def run_sanitized_compiler(label, path, expected_stdout, expected_rc,
                           expected_stderr):
    global SAN_COUNT
    env = san_env()
    checked = run(["check", path], env=env, exe=ANLANG_SAN)
    if checked.returncode != 0:
        fail(f"{label}: sanitized check failed", checked.stdout, checked.stderr)
    check_no_sanitizer(f"{label} sanitized check", checked.stderr)
    ran = run(["run", path], env=env, exe=ANLANG_SAN)
    if (ran.returncode != expected_rc or ran.stdout != expected_stdout or
            ran.stderr != expected_stderr):
        fail(f"{label}: sanitized interpreter mismatch",
             f"rc={ran.returncode} want={expected_rc}",
             "stdout: " + repr(ran.stdout),
             "expected stdout: " + repr(expected_stdout),
             "stderr: " + repr(ran.stderr),
             "expected stderr: " + repr(expected_stderr))
    check_no_sanitizer(f"{label} sanitized run", ran.stderr)
    SAN_COUNT += 2


def run_positive(label, path, expected_stdout, ir_needles=(), do_san=True):
    global POSITIVE_COUNT
    checked = run(["check", path])
    if checked.returncode != 0 or checked.stderr:
        fail(f"{label}: check failed", checked.stdout, checked.stderr)
    interp = run(["run", path])
    want_interp = expected_stdout + b"0\n"
    if (interp.returncode != 0 or interp.stdout != want_interp or
            interp.stderr):
        fail(f"{label}: interpreter mismatch",
             f"rc={interp.returncode}",
             "stdout: " + repr(interp.stdout),
             "expected: " + repr(want_interp),
             "stderr: " + repr(interp.stderr))

    ll, ir_text = emit_llvm(label, path)
    for needle in ir_needles:
        if needle not in ir_text:
            fail(f"{label}: emitted IR missing {needle!r}")
    exe = TMP / f"{label}.bin"
    built = run(["build", path, "-o", exe])
    if built.returncode != 0 or built.stderr:
        fail(f"{label}: native build failed", built.stdout, built.stderr)
    run_native_exe(label, exe, expected_stdout, 0, b"")

    if do_san:
        san_exe = build_sanitized_ir(f"{label}_ir", ll)
        san = subprocess.run([str(san_exe)], cwd=str(ROOT), env=clean_env(),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             timeout=120)
        if (san.returncode != 0 or san.stdout != expected_stdout or
                san.stderr):
            fail(f"{label}: sanitized IR run mismatch",
                 f"rc={san.returncode}", "stdout: " + repr(san.stdout),
                 "stderr: " + repr(san.stderr))
        check_no_sanitizer(f"{label} sanitized IR", san.stderr)
        run_sanitized_compiler(label, path, want_interp, 0, b"")
    POSITIVE_COUNT += 1


def run_trap(label, path, ir_needles=(), do_san=True):
    global TRAP_COUNT
    checked = run(["check", path])
    if checked.returncode != 0 or checked.stderr:
        fail(f"{label}: check failed (expected runtime trap)",
             checked.stdout, checked.stderr)
    interp = run(["run", path])
    if (interp.returncode != TRAP_RC or interp.stdout != b"" or
            interp.stderr != TRAP_MSG):
        fail(f"{label}: interpreter trap mismatch",
             f"rc={interp.returncode} want={TRAP_RC}",
             "stdout: " + repr(interp.stdout),
             "stderr: " + repr(interp.stderr),
             "expected stderr: " + repr(TRAP_MSG))

    ll, ir_text = emit_llvm(label, path)
    for needle in ir_needles:
        if needle not in ir_text:
            fail(f"{label}: emitted IR missing {needle!r}")
    exe = TMP / f"{label}.bin"
    built = run(["build", path, "-o", exe])
    if built.returncode != 0 or built.stderr:
        fail(f"{label}: native build failed", built.stdout, built.stderr)
    run_native_exe(label, exe, b"", TRAP_RC, TRAP_MSG)

    native_run = run(["native-run", path])
    if (native_run.returncode != TRAP_RC or native_run.stdout != b"" or
            native_run.stderr != TRAP_MSG):
        fail(f"{label}: native-run trap mismatch",
             f"rc={native_run.returncode} want={TRAP_RC}",
             "stdout: " + repr(native_run.stdout),
             "stderr: " + repr(native_run.stderr))

    if do_san:
        san_exe = build_sanitized_ir(f"{label}_ir", ll)
        san = subprocess.run([str(san_exe)], cwd=str(ROOT), env=clean_env(),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             timeout=120)
        if (san.returncode != TRAP_RC or san.stdout != b"" or
                san.stderr != TRAP_MSG):
            fail(f"{label}: sanitized IR trap mismatch",
                 f"rc={san.returncode} want={TRAP_RC}",
                 "stdout: " + repr(san.stdout),
                 "stderr: " + repr(san.stderr))
        check_no_sanitizer(f"{label} sanitized IR", san.stderr)
        run_sanitized_compiler(label, path, b"", TRAP_RC, TRAP_MSG)
    TRAP_COUNT += 1


def expect_check_reject(label, source, code, needles=()):
    global NEGATIVE_COUNT
    path = write_case("bad_" + re.sub(r"[^A-Za-z0-9_]", "_", label),
                      ".anl", source)
    for cmd in ("check", "run"):
        r = run([cmd, path])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode == 0:
            fail(f"{label}: {cmd} accepted program", text)
        if code not in text:
            fail(f"{label}: {cmd} missing code {code}", text)
        for needle in needles:
            if needle not in text:
                fail(f"{label}: {cmd} missing text {needle!r}", text)
    out = TMP / f"bad_{re.sub(r'[^A-Za-z0-9_]', '_', label)}.ll"
    r = run(["emit-llvm", path, out])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or code not in text:
        fail(f"{label}: emit-llvm did not reject with {code}", text)
    if out.exists():
        fail(f"{label}: emit-llvm wrote output for rejected program")
    NEGATIVE_COUNT += 1


POSITIVE_SRC = r'''(anl 1
  (module smoke.slice_bounds_runtime)
  (fn main (params) (ret u32) (effects io)
    (let arr (array u32 (const u32 10) (const u32 20) (const u32 30)
                        (const u32 40) (const u32 50)))
    (let st (const u64 1))
    (let n (const u64 3))
    (let len0 (with-slice arr st n sa (len sa)))
    (let first (with-slice arr st n sb
      (with-index sb (const u64 0) ra (deref ra) (const u32 0))))
    (let last (with-slice arr st n sc
      (with-index sc (add (const u64 1) (const u64 1)) rc
        (deref rc) (const u32 0))))
    (let oob (with-slice arr st n sd
      (with-index sd (const u64 3) rd (deref rd) (const u32 777))))
    (let neg (with-slice arr st n se
      (with-index se (const i64 -1) re (deref re) (const u32 778))))
    (let huge (with-slice arr st n sf
      (with-index sf (const u64 18446744073709551615) rf (deref rf)
        (const u32 779))))
    (let mutu (with-slice-mut arr st n sg
      (with-index-mut sg (add (const u64 0) (const u64 1)) rg
        (do (write rg (const u32 99)) (const u32 1)) (const u32 0))))
    (let changed (with-slice arr st n sh
      (with-index sh (const u64 1) rh (deref rh) (const u32 0))))
    (let oobmut (with-slice-mut arr st n si
      (with-index-mut si (const u64 5) ri
        (do (write ri (const u32 5)) (const u32 1)) (const u32 555))))
    (let k (const u64 1))
    (let st2 (add k (const u64 1)))
    (let n2 (const u32 2))
    (let mid (with-slice arr st2 n2 sj
      (with-index sj (const i64 0) rj (deref rj) (const u32 0))))
    (let midlast (with-slice arr st2 n2 sk
      (with-index sk (const i32 1) rk (deref rk) (const u32 0))))
    (println len0)
    (println first)
    (println last)
    (println oob)
    (println neg)
    (println huge)
    (println mutu)
    (println changed)
    (println oobmut)
    (println mid)
    (println midlast)
    (drop arr)
    (return (const u32 0))))
'''
POSITIVE_OUT = b"3\n20\n40\n777\n778\n779\n1\n99\n555\n99\n40\n"

BOUNDARY_SRC = r'''(anl 1
  (module smoke.slice_bounds_boundary)
  (fn main (params) (ret u32) (effects io)
    (let arr (array u32 (const u32 10) (const u32 20) (const u32 30)
                        (const u32 40) (const u32 50)))
    (let n (const u64 5))
    (let z0 (with-slice arr 0 0 za (len za)))
    (let z0i (with-slice arr (const u64 0) (const u64 0) zb
      (with-index zb (const u64 0) rzb (deref rzb) (const u32 111))))
    (let zend (with-slice arr n (const u64 0) zc (len zc)))
    (let zendi (with-slice arr n (const u64 0) zd
      (with-index zd (const u64 0) rzd (deref rzd) (const u32 222))))
    (let zmid (with-slice arr (const u64 2) (const u64 0) ze (len ze)))
    (let full (with-slice arr (const u64 0) n zf (len zf)))
    (let last (with-slice arr (const u64 4) (const u64 1) zg
      (with-index zg (const u64 0) rzg (deref rzg) (const u32 0))))
    (let st (const u64 5))
    (let ln (const u64 0))
    (let dynend (with-slice arr st ln zh (len zh)))
    (let zm (with-slice-mut arr (const u64 5) (const u64 0) zi
      (with-index-mut zi (const u64 0) rzi
        (do (write rzi (const u32 9)) (const u32 1)) (const u32 333))))
    (let mw (with-slice-mut arr (const u64 4) (const u64 1) zj
      (with-index-mut zj (const u64 0) rzj
        (do (write rzj (const u32 77)) (const u32 1)) (const u32 0))))
    (let after (with-slice arr (const u64 4) (const u64 1) zk
      (with-index zk (const u64 0) rzk (deref rzk) (const u32 0))))
    (println z0)
    (println z0i)
    (println zend)
    (println zendi)
    (println zmid)
    (println full)
    (println last)
    (println dynend)
    (println zm)
    (println mw)
    (println after)
    (drop arr)
    (return (const u32 0))))
'''
BOUNDARY_OUT = b"0\n111\n0\n222\n0\n5\n50\n0\n333\n1\n77\n"

CORE_POSITIVE = r'''(anlir 1 (module smoke.slice_bounds_core)
  (functions
    (fn main
      (params)
      (ret i32)
      (effects io)
      (locals (arr (array u32 3)) (st u64) (n u64))
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (const u32 8))
          (let %2 (const u32 9))
          (let %3 (make.array (array u32 3) %0 %1 %2))
          (store $arr %3)
          (let %4 (const u64 1))
          (store $st %4)
          (let %5 (const u64 2))
          (store $n %5)
          (let %6 (copy $st))
          (let %7 (copy $n))
          (let %8 (slice.from.shared frame !a $arr %6 %7))
          (let %9 (slice.len %8))
          (loan.end !a)
          (print %9)
          (print " ")
          (let %10 (slice.from.shared frame !b $arr 0 3))
          (let %11 (slice.len %10))
          (loan.end !b)
          (print %11)
          (print "\n")
          (drop $arr)
          (let %12 (const i32 0))
          (return %12))))))
'''

CORE_TRAP = r'''(anlir 1 (module smoke.slice_bounds_core_trap)
  (functions
    (fn main
      (params)
      (ret i32)
      (effects)
      (locals (arr (array u32 3)) (st u64) (n u64))
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (const u32 8))
          (let %2 (const u32 9))
          (let %3 (make.array (array u32 3) %0 %1 %2))
          (store $arr %3)
          (let %4 (const u64 2))
          (store $st %4)
          (let %5 (const u64 2))
          (store $n %5)
          (let %6 (copy $st))
          (let %7 (copy $n))
          (let %8 (slice.from.shared frame !a $arr %6 %7))
          (let %9 (slice.len %8))
          (loan.end !a)
          (drop $arr)
          (let %10 (const i32 0))
          (return %10))))))
'''


MUT_TRAP = """(anl 1
  (module smoke.slice_bounds_mut_trap)
  (fn main (params) (ret u32) (effects)
    (let arr (array u32 (const u32 10) (const u32 20) (const u32 30)))
    (let st (const u64 2))
    (let n (const u64 2))
    (let v (with-slice-mut arr st n s (len s)))
    (drop arr)
    (return (const u32 0))))
"""


def trap_program(name, st_expr, n_expr):
    return f'''(anl 1
  (module smoke.slice_bounds_{name})
  (fn main (params) (ret u32) (effects)
    (let arr (array u32 (const u32 10) (const u32 20) (const u32 30)))
    (let st {st_expr})
    (let n {n_expr})
    (let v (with-slice arr st n s (len s)))
    (let r (cast wrap u32 v))
    (drop arr)
    (return r)))
'''


TRAP_CASES = {
    "start_past_end": ("(const u64 4)", "(const u64 0)"),
    "start_plus_len": ("(const u64 3)", "(const u64 1)"),
    "len_too_long": ("(const u64 1)", "(const u64 3)"),
    "len_overflow": ("(const u64 1)", "(const u64 18446744073709551615)"),
    "start_overflow": ("(const u64 18446744073709551615)", "(const u64 1)"),
    "start_max_zero_len": ("(const u64 18446744073709551615)",
                           "(const u64 0)"),
    "negative_start_i64": ("(const i64 -1)", "(const u64 0)"),
    "negative_start_i32": ("(const i32 -1)", "(const u64 0)"),
    "negative_len_i64": ("(const u64 0)", "(const i64 -1)"),
    "computed_out_of_range": ("(add (const u64 1) (const u64 1))",
                              "(add (const u64 1) (const u64 1))"),
}


def test_positive_and_boundaries():
    pos_path = write_case("positive", ".anl", POSITIVE_SRC)
    lowered = run(["lower", pos_path])
    if lowered.returncode != 0 or lowered.stderr:
        fail("positive: lower failed", lowered.stdout, lowered.stderr)
    lowered_text = lowered.stdout.decode("utf-8", "replace")
    if not re.search(r"slice\.from\.shared frame !l\d+ \$arr %\d+ %\d+",
                     lowered_text):
        fail("positive: runtime bounds did not lower to temporaries",
             lowered_text)
    run_positive(
        "positive", pos_path, POSITIVE_OUT,
        ir_needles=("bb_slice_trap", "bb_slice_ok", "icmp ule i64",
                    "slice bounds out of range"))

    bound_path = write_case("boundary", ".anl", BOUNDARY_SRC)
    bound_lower = run(["lower", bound_path])
    if bound_lower.returncode != 0 or bound_lower.stderr:
        fail("boundary: lower failed", bound_lower.stdout, bound_lower.stderr)
    boundary_lower_text = bound_lower.stdout.decode("utf-8", "replace")
    if not re.search(r"slice\.from\.shared frame !l\d+ \$arr 0 0",
                     boundary_lower_text):
        fail("boundary: literal bounds lost classic Core shape",
             boundary_lower_text)
    run_positive(
        "boundary", bound_path, BOUNDARY_OUT,
        ir_needles=("bb_slice_trap", "bb_slice_ok",
                    "slice bounds out of range"))

    core_path = write_case("core_positive", ".anlir", CORE_POSITIVE)
    run_positive("core_positive", core_path, b"2 3\n",
                 ir_needles=("bb_slice_trap", "bb_slice_ok"))


def test_runtime_traps():
    for name, (st_expr, n_expr) in TRAP_CASES.items():
        path = write_case(f"trap_{name}", ".anl",
                          trap_program(name, st_expr, n_expr))
        run_trap(f"trap_{name}", path,
                 ir_needles=("bb_slice_trap", "bb_slice_ok",
                             "slice bounds out of range"))
    neg_ir = write_case("trap_signed_nonneg_guard", ".anl",
                        trap_program("signed_guard",
                                     "(const i64 -2)", "(const u64 0)"))
    run_trap("trap_signed_nonneg_guard", neg_ir,
             ir_needles=("icmp sge i64", "bb_slice_trap"))
    core_trap = write_case("trap_core", ".anlir", CORE_TRAP)
    run_trap("trap_core", core_trap,
             ir_needles=("bb_slice_trap", "slice bounds out of range"))
    mut_trap = write_case("trap_mut", ".anl", MUT_TRAP)
    run_trap("trap_mut", mut_trap,
             ir_needles=("bb_slice_trap", "slice bounds out of range"))


def test_deref_noncopy_positive():
    elem_src = '''(anl 1
  (module smoke.slice_index_deref_noncopy)
  (type struct S (field x u32) (field s string))
  (fn main (params) (ret u32) (effects io)
    (let arr (array S (make S (field x (const u32 7)) (field s "elem"))))
    (let v (with-slice-mut arr 0 1 s
      (with-index-mut s (const u64 0) r
        (deref r)
        (make S (field x (const u32 0)) (field s "fallback")))))
    (println (get v x))
    (println (get v s))
    (drop v)
    (drop arr)
    (return (const u32 0))))
'''
    path = write_case("deref_noncopy_elem", ".anl", elem_src)
    run_positive("deref_noncopy_elem", path, b"7\nelem\n",
                 ir_needles=("define dso_local i32 @main",))

    deref_src = '''(anl 1
  (module smoke.slice_deref_noncopy)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects io)
    (let s (make S (field x (const u32 3))))
    (let r (with-borrow-mut s b (deref b)))
    (println (get r x))
    (drop r)
    (return (const u32 0))))
'''
    path = write_case("deref_noncopy_struct", ".anl", deref_src)
    run_positive("deref_noncopy_struct", path, b"3\n",
                 ir_needles=("define dso_local i32 @main",))


def test_compile_time_rejections():
    expect_check_reject(
        "literal_start_oob",
        """(anl 1
  (module smoke.slice_bad_literal_start)
  (fn main (params) (ret u32) (effects)
    (let arr (array u32 (const u32 1) (const u32 2)))
    (let v (with-slice arr 3 0 s (len s)))
    (drop arr)
    (return (const u32 0))))
""",
        "E_TYPE_INVALID", ("slice bounds are out of range",))
    expect_check_reject(
        "literal_len_oob",
        '''(anl 1
  (module smoke.slice_bad_literal_len)
  (fn main (params) (ret u32) (effects)
    (let arr (array u32 (const u32 1) (const u32 2)))
    (let v (with-slice arr 1 2 s (len s)))
    (drop arr)
    (return (const u32 0))))
''',
        "E_TYPE_INVALID", ("slice bounds are out of range",))
    expect_check_reject(
        "literal_negative",
        '''(anl 1
  (module smoke.slice_bad_negative_literal)
  (fn main (params) (ret u32) (effects)
    (let arr (array u32 (const u32 1) (const u32 2)))
    (let v (with-slice arr -1 1 s (len s)))
    (drop arr)
    (return (const u32 0))))
''',
        "E_TYPE_INVALID", ("slice bounds are out of range",))
    expect_check_reject(
        "non_integer_bound",
        '''(anl 1
  (module smoke.slice_bad_bound_type)
  (fn main (params) (ret u32) (effects)
    (let arr (array u32 (const u32 1) (const u32 2)))
    (let b (const bool true))
    (let v (with-slice arr b 1 s (len s)))
    (drop arr)
    (return (const u32 0))))
''',
        "E_TYPE_MISMATCH", ("slice bounds must be integers",))


def test_tooling_sync():
    makefile = MAKEFILE.read_text(encoding="utf-8")
    ai_doc = AI_DOC.read_text(encoding="utf-8")
    anl_format = ANL_FORMAT.read_text(encoding="utf-8")
    completion = LANGUAGE_COMPLETION.read_text(encoding="utf-8")
    llvm_doc = LLVM_BACKEND_DOC.read_text(encoding="utf-8")
    ci = CI.read_text(encoding="utf-8")
    sync = SYNC.read_text(encoding="utf-8")
    if "slice-bounds-test:" not in makefile:
        fail("sync: Makefile missing slice-bounds-test target")
    if "tests/slice_bounds_smoke.py" not in makefile:
        fail("sync: Makefile does not run tests/slice_bounds_smoke.py")
    for needle in ("slice-bounds-test", "tests/slice_bounds_smoke.py"):
        if needle not in ai_doc:
            fail(f"sync: docs/AI_TOOLING.md missing {needle!r}")
    if "make slice-bounds-test" not in ci:
        fail("sync: ci.yml missing make slice-bounds-test step")
    if '"slice-bounds-test"' not in sync:
        fail("sync: scripts/check_sync.py missing slice-bounds-test")
    for needle in ("slice bounds out of range", "E_CONTROL_FLOW",
                   "E_UNSUPPORTED", "with-slice", "with-index",
                   "运行期", "deref"):
        if needle not in anl_format:
            fail(f"sync: docs/ANL_FORMAT.md missing {needle!r}")
    for needle in ("slice-bounds-test", "tests/slice_bounds_smoke.py",
                   "slice bounds out of range", "deref"):
        if needle not in completion:
            fail(f"sync: docs/LANGUAGE_COMPLETION.md missing {needle!r}")
    if "slice bounds out of range" not in llvm_doc:
        fail("sync: docs/LLVM_BACKEND.md missing slice bounds trap contract")
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("sync: docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    if "slice bounds out of range" not in STDLIB_DOC.read_text(encoding="utf-8"):
        fail("sync: docs/STDLIB.md missing slice bounds contract note")


def main():
    if not LIBASAN:
        print("note: libasan not found; native LD_PRELOAD ASan/LSan checks skipped")
    test_positive_and_boundaries()
    test_runtime_traps()
    test_deref_noncopy_positive()
    test_compile_time_rejections()
    test_tooling_sync()
    print(f"SLICE_BOUNDS_SMOKE_OK: {POSITIVE_COUNT} dual-backend positive cases, "
          f"{TRAP_COUNT} deterministic runtime trap cases "
          f"(interpreter/clang/native-run/ASan/UBSan/LSan), "
          f"{NEGATIVE_COUNT} compile-time rejection checks, "
          f"{SAN_COUNT} sanitized compiler checks, tooling sync ok")


if __name__ == "__main__":
    main()
