#!/usr/bin/env python3
"""Non-Copy `(deref R)` move-semantics vertical slice.

Covers moving non-Copy aggregate values (struct/enum/string-containing values
and arrays of them) out of a referenced place through a mutable reference on
both the reference interpreter and the LLVM native backend:

- source-level `(with-borrow-mut X R (deref R))` moves struct/enum/string
  values out of the borrowed place, preserves fields, and drops the moved
  value; the borrowed source is consumed and not auto-dropped;
- `(with-slice-mut ...)` + `(with-index-mut ...)` moves array elements out,
  including two distinct moved elements and a fallback value of the same
  non-Copy type;
- generic functions instantiate the deref move for non-Copy type arguments
  while keeping Copy instantiations on the copy path;
- `(move (deref REF))` works through formal region `(ref-mut r T)` parameters,
  through `(reborrow.mut ...)` chains, through struct fields, and for owned
  payloads in Core `.anlir` (double drop/zeroing parity);
- stable static diagnostics: use-after-move, double deref-move (same ref and
  second borrow), shared/immutable-reference move rejection, conflicting
  loans, and direct Core `(copy (deref ...))` on a non-Copy type;
- write/borrow rules are preserved (`write` through `ref-mut`, then move);
- interpreter/native identical output, deterministic IR policy, ASan/LSan
  preload runs, clang `-fsanitize=address,undefined` IR builds, and sanitized
  compiler checks.
Prints DEREF_NONCOPY_OK on success.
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
ANL_FORMAT = ROOT / "docs" / "ANL_FORMAT.md"
COMPLETION_DOC = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
LLVM_DOC = ROOT / "docs" / "LLVM_BACKEND.md"
CHANGELOG = ROOT / "CHANGELOG.md"
SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"

CLANG = shutil.which("clang")
CC = shutil.which("cc") or shutil.which("gcc")
LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)
BANNED_IR = ("noalias", "nonnull", "dereferenceable", "!tbaa", "!noalias",
             "llvm.assume", "freeze")
DJ_RE = re.compile(r"^(E_[A-Z0-9_]+) \[([^\]]+)\] at \d+:\d+: (.*)$")

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit(
        "sanitized anlangc missing; run make deref-noncopy-test")
if not CLANG:
    raise SystemExit("clang missing; deref non-copy smoke requires clang")

TMP = Path(tempfile.mkdtemp(prefix="anl-deref-noncopy-"))
POSITIVE_COUNT = 0
BOUNDARY_COUNT = 0
NEGATIVE_COUNT = 0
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
    if not LIBASAN:
        return clean_env()
    return clean_env({
        "LD_PRELOAD": LIBASAN,
        "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=0",
        "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=1",
    })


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
    text = ll.read_text(encoding="utf-8", errors="replace")
    for banned in BANNED_IR:
        if banned in text:
            fail(f"{label}: emitted IR contains forbidden token {banned!r}")
    return ll, text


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


def test_positive(kind, name, ext, source, expected_stdout, needles=()):
    global POSITIVE_COUNT, BOUNDARY_COUNT
    path = write_case(name, ext, source)
    check_ok(name, path)

    sc_check = run_tool(["check", path], env=san_env(), exe=ANLANG_SAN)
    if sc_check.returncode != 0 or sc_check.stderr:
        fail(f"{name}: sanitized compiler check failed",
             sc_check.stdout, sc_check.stderr)
    check_no_sanitizer(f"{name} sanitized check", sc_check.stderr)

    interp = run_tool(["run", path])
    want_interp = expected_stdout + b"0\n"
    if (interp.returncode != 0 or interp.stdout != want_interp or
            interp.stderr):
        fail(f"{name}: interpreter mismatch",
             f"rc={interp.returncode}",
             "stdout: " + repr(interp.stdout),
             "expected: " + repr(want_interp),
             "stderr: " + repr(interp.stderr.decode("utf-8", "replace")))

    sc_run = run_tool(["run", path], env=san_env(), exe=ANLANG_SAN)
    check_no_sanitizer(f"{name} sanitized interpreter", sc_run.stderr)
    if (sc_run.returncode != 0 or sc_run.stdout != want_interp or
            sc_run.stderr):
        fail(f"{name}: sanitized interpreter mismatch",
             f"rc={sc_run.returncode}",
             "stdout: " + repr(sc_run.stdout),
             "expected: " + repr(want_interp),
             "stderr: " + repr(sc_run.stderr))

    ll, ir_text = emit_llvm(name, path)
    for needle in needles:
        if needle not in ir_text:
            fail(f"{name}: emitted IR missing {needle!r}")

    exe = TMP / f"{name}.bin"
    built = run_tool(["build", path, "-o", exe])
    if built.returncode != 0 or built.stderr:
        fail(f"{name}: native build failed", built.stdout, built.stderr)

    native = run_exe(exe)
    if (native.returncode != 0 or native.stdout != expected_stdout or
            native.stderr):
        fail(f"{name}: native mismatch",
             f"rc={native.returncode}",
             "stdout: " + repr(native.stdout),
             "expected: " + repr(expected_stdout),
             "stderr: " + repr(native.stderr.decode("utf-8", "replace")))

    asan = run_exe(exe, env=asan_env())
    check_no_sanitizer(f"{name} ASan/LSan", asan.stderr)
    if (asan.returncode != 0 or asan.stdout != expected_stdout or
            asan.stderr):
        fail(f"{name}: ASan/LSan run mismatch",
             f"rc={asan.returncode}",
             "stdout: " + repr(asan.stdout),
             "stderr: " + repr(asan.stderr))

    san_exe = build_sanitized_ir(name, ll)
    san = run_exe(san_exe)
    check_no_sanitizer(f"{name} sanitized IR", san.stderr)
    if (san.returncode != 0 or san.stdout != expected_stdout or
            san.stderr):
        fail(f"{name}: sanitized IR run mismatch",
             f"rc={san.returncode}",
             "stdout: " + repr(san.stdout),
             "stderr: " + repr(san.stderr))

    if kind == "positive":
        POSITIVE_COUNT += 1
    else:
        BOUNDARY_COUNT += 1
    print(f"DEREF_NONCOPY_CASE kind={kind} name={name} stdout={expected_stdout!r} "
          f"interp=native asan_lsan=clean sanitized_ir=clean "
          f"sanitized_compiler=clean")


def parse_diag(output):
    text = output.decode("utf-8", "replace")
    for line in text.splitlines():
        match = DJ_RE.match(line.strip())
        if match:
            return match.group(1), match.group(2), match.group(3)
    return None


def test_static_negative(name, ext, source, code, message):
    global NEGATIVE_COUNT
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

    checked = run_tool(["check", path])
    if checked.returncode == 0:
        fail(f"{name}: check accepted rejected program",
             checked.stdout, checked.stderr)
    check_diag = parse_diag(checked.stdout + checked.stderr)
    if check_diag != interp_diag:
        fail(f"{name}: check diagnostic differs from interpreter",
             f"want {interp_diag}", f"got {check_diag}")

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
        if diag != interp_diag:
            fail(f"{name}/{label}: native diagnostic differs from interpreter",
                 f"want {interp_diag}", f"got {diag}")
    if ll_path.exists():
        fail(f"{name}: emit-llvm wrote IR for rejected program")
    if exe.exists():
        fail(f"{name}: build wrote binary for rejected program")

    NEGATIVE_COUNT += 1
    print(f"DEREF_NONCOPY_CASE kind=static-negative name={name} code={code} "
          f"rule={interp_diag[1]} message={interp_diag[2]!r} "
          f"interp=native commands=check,run,emit-llvm,build,native-run rc=1 "
          f"artifacts=none")


POSITIVE_CASES = [
    ("struct_move", "anl", r'''(anl 1
  (module smoke.deref_struct_move)
  (type struct Pair (field a u32) (field b u32))
  (fn main (params) (ret u32) (effects io)
    (let p (make Pair (field a (const u32 11)) (field b (const u32 31))))
    (let q (with-borrow-mut p r (deref r)))
    (println (get q a))
    (println (get q b))
    (drop q)
    (return (const u32 0))))
''', b"11\n31\n", ()),
    ("enum_move", "anl", r'''(anl 1
  (module smoke.deref_enum_move)
  (type enum Msg
    (variant text (field s string) (field n u32))
    (variant empty))
  (fn main (params) (ret u32) (effects io)
    (let m (make Msg text (field s "hello") (field n (const u32 42))))
    (let v (with-borrow-mut m r (deref r)))
    (match v
      (text s n) (do (println s) (println n))
      (empty) (println "empty"))
    (return (const u32 0))))
''', b"hello\n42\n", ()),
    ("string_struct_move", "anl", r'''(anl 1
  (module smoke.deref_string_struct)
  (type struct Doc
    (field title string)
    (field body string)
    (field rev u32))
  (fn main (params) (ret u32) (effects io)
    (let d (make Doc (field title "alpha") (field body "beta")
                     (field rev (const u32 7))))
    (let m (with-borrow-mut d r (deref r)))
    (println (get m title))
    (println (get m body))
    (println (get m rev))
    (drop m)
    (return (const u32 0))))
''', b"alpha\nbeta\n7\n", ()),
    ("array_element_move", "anl", r'''(anl 1
  (module smoke.deref_array_element)
  (type struct S (field x u32) (field s string))
  (fn main (params) (ret u32) (effects io)
    (let arr (array S
                (make S (field x (const u32 1)) (field s "a"))
                (make S (field x (const u32 2)) (field s "b"))))
    (let v1 (with-slice-mut arr 0 2 s1
      (with-index-mut s1 (const u64 0) r1
        (deref r1)
        (make S (field x (const u32 9)) (field s "z")))))
    (let v2 (with-slice-mut arr 0 2 s2
      (with-index-mut s2 (const u64 1) r2
        (deref r2)
        (make S (field x (const u32 9)) (field s "z")))))
    (println (get v1 x))
    (println (get v1 s))
    (println (get v2 x))
    (println (get v2 s))
    (drop v1)
    (drop v2)
    (drop arr)
    (return (const u32 0))))
''', b"1\na\n2\nb\n", ()),
    ("generic_move", "anl", r'''(anl 1
  (module smoke.deref_generic_move)
  (type struct Boxed (field n u32) (field s string))
  (fn take_ref (type-params (T)) (params (x T)) (ret T) (effects)
    (let local x)
    (let out (with-borrow-mut local r (deref r)))
    (return out))
  (fn main (params) (ret u32) (effects io)
    (let b (make Boxed (field n (const u32 9)) (field s "moved")))
    (let v (call (inst take_ref Boxed) b))
    (println (get v n))
    (println (get v s))
    (drop v)
    (let c (call (inst take_ref u64) (const u64 77)))
    (println c)
    (return (const u32 0))))
''', b"9\nmoved\n77\n", ()),
    ("region_ref_move", "anl", r'''(anl 1
  (module smoke.deref_region_ref)
  (type struct S (field x u32))
  (fn take_ref (regions r0) (params (x (ref-mut r0 S))) (ret S) (effects)
    (return (deref x)))
  (fn main (params) (ret u32) (effects io)
    (let s (make S (field x (const u32 12))))
    (let v (with-borrow-mut s b (call take_ref b)))
    (println (get v x))
    (drop v)
    (return (const u32 0))))
''', b"12\n", ()),
    ("write_then_move", "anl", r'''(anl 1
  (module smoke.deref_write_move)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects io)
    (let s (make S (field x (const u32 1))))
    (let v (with-borrow-mut s r
      (do (write r (make S (field x (const u32 8)))) (deref r))))
    (println (get v x))
    (drop v)
    (return (const u32 0))))
''', b"8\n", ()),
    ("copy_path_unchanged", "anl", r'''(anl 1
  (module smoke.deref_copy_path)
  (fn main (params) (ret u32) (effects io)
    (let x (const u32 5))
    (let a (with-borrow x r (deref r)))
    (let b (with-borrow-mut x m
      (do (write m (add (deref m) (const u32 1))) (deref m))))
    (println a)
    (println b)
    (return (const u32 0))))
''', b"5\n6\n", ()),
]

BOUNDARY_CASES = [
    ("core_own_box_move", "anlir", r'''(anlir 1 (module smoke.deref_own_box)
  (types (type struct box (field h (own u32)) (field n u32)))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (locals (s box) (r box))
      (blocks
        (block @entry
          (let %0 (const u32 41))
          (let %1 (own.new %0))
          (let %2 (const u32 7))
          (let %3 (make.struct box (field h %1) (field n %2)))
          (store $s %3)
          (let %25 (borrow.mut !a frame $s))
          (let %26 (move (deref %25)))
          (loan.end !a)
          (store $r %26)
          (let %4 (copy (field $r n)))
          (print %4)
          (print " ")
          (let %5 (move (field $r h)))
          (let %6 (own.take %5))
          (print %6)
          (print "\n")
          (drop $r)
          (let %7 (const i32 0))
          (return %7))))))
''', b"7 41\n", ("anl_obj_alloc_align", "anl_obj_free", "anl_drop_")),
    ("core_field_move", "anlir", r'''(anlir 1 (module smoke.deref_field_move)
  (types
    (type struct inner (field x u32))
    (type struct outer (field i inner) (field tag u32)))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects io)
      (locals (s outer) (r inner))
      (blocks
        (block @entry
          (let %0 (const u32 4))
          (let %1 (make.struct inner (field x %0)))
          (let %2 (const u32 9))
          (let %3 (make.struct outer (field i %1) (field tag %2)))
          (store $s %3)
          (let %4 (borrow.mut !a frame (field $s i)))
          (let %5 (move (deref %4)))
          (loan.end !a)
          (store $r %5)
          (let %6 (copy (field $r x)))
          (print %6)
          (print " ")
          (let %7 (copy (field $s tag)))
          (print %7)
          (print "\n")
          (drop $r)
          (drop $s)
          (let %8 (const i32 0))
          (return %8))))))
''', b"4 9\n", ()),
    ("core_reborrow_move", "anlir", r'''(anlir 1 (module smoke.deref_reborrow_move)
  (types (type struct box (field x u32) (field y u32)))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects io)
      (locals (s box) (r box))
      (blocks
        (block @entry
          (let %0 (const u32 4))
          (let %1 (const u32 9))
          (let %2 (make.struct box (field x %0) (field y %1)))
          (store $s %2)
          (let %3 (borrow.mut !a frame $s))
          (let %4 (reborrow.mut !b frame %3))
          (let %5 (move (deref %4)))
          (loan.end !b)
          (loan.end !a)
          (store $r %5)
          (let %6 (copy (field $r x)))
          (print %6)
          (print " ")
          (let %7 (copy (field $r y)))
          (print %7)
          (print "\n")
          (drop $r)
          (let %8 (const i32 0))
          (return %8))))))
''', b"4 9\n", ()),
    ("core_array_own_move", "anlir", r'''(anlir 1 (module smoke.deref_array_own)
  (types (type struct box (field h (own u32)) (field n u32)))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (locals (arr (array box 2)) (r box))
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (let %1 (own.new %0))
          (let %2 (const u32 11))
          (let %3 (make.struct box (field h %1) (field n %2)))
          (let %4 (const u32 2))
          (let %5 (own.new %4))
          (let %6 (const u32 22))
          (let %7 (make.struct box (field h %5) (field n %6)))
          (let %8 (make.array (array box 2) %3 %7))
          (store $arr %8)
          (let %9 (const u64 0))
          (let %10 (index.checked.mut frame !a $arr %9))
          (let %11 (result.is-ok %10))
          (switch %11 (case true @ok) (case false @bad)))
        (block @ok
          (let %12 (result.take-ok %10))
          (let %13 (move (deref %12)))
          (loan.end !a)
          (store $r %13)
          (let %14 (move $r))
          (drop %14)
          (drop $arr)
          (print "ok\n")
          (let %15 (const i32 0))
          (return %15))
        (block @bad
          (result.take-err %10)
          (loan.end !a)
          (drop $arr)
          (print "bad\n")
          (let %16 (const i32 0))
          (return %16))))))
''', b"ok\n", ("anl_obj_alloc_align", "anl_obj_free", "anl_drop_")),
]

STATIC_NEGATIVE_CASES = [
    ("use_after_move_source", "anl", r'''(anl 1
  (module smoke.neg_deref_use_after_move)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects)
    (let s (make S (field x (const u32 3))))
    (let r (with-borrow-mut s b (deref b)))
    (let x (get s x))
    (drop r)
    (return x)))
''', "E_INIT_READ", "use of moved local"),
    ("double_deref_move_same_ref", "anl", r'''(anl 1
  (module smoke.neg_deref_double_same_ref)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects)
    (let s (make S (field x (const u32 3))))
    (let r (with-borrow-mut s b
      (do (let a (deref b)) (let c (deref b)) a)))
    (drop r)
    (return (const u32 0))))
''', "E_INIT_READ", "use of moved local"),
    ("double_deref_move_second_borrow", "anl", r'''(anl 1
  (module smoke.neg_deref_double_borrow)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects)
    (let s (make S (field x (const u32 3))))
    (let a (with-borrow-mut s b (deref b)))
    (let c (with-borrow-mut s d (deref d)))
    (drop a)
    (drop c)
    (return (const u32 0))))
''', "E_INIT_READ", "use of moved local"),
    ("double_deref_move_slice_element", "anl", r'''(anl 1
  (module smoke.neg_deref_double_element)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects)
    (let arr (array S (make S (field x (const u32 1)))))
    (let v1 (with-slice-mut arr 0 1 s1
      (with-index-mut s1 (const u64 0) r1
        (deref r1)
        (make S (field x (const u32 9))))))
    (let v2 (with-slice-mut arr 0 1 s2
      (with-index-mut s2 (const u64 0) r2
        (deref r2)
        (make S (field x (const u32 9))))))
    (drop v1)
    (drop v2)
    (drop arr)
    (return (const u32 0))))
''', "E_INIT_READ", "use of moved local"),
    ("immutable_ref_move", "anl", r'''(anl 1
  (module smoke.neg_deref_immutable)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects)
    (let s (make S (field x (const u32 3))))
    (let r (with-borrow s b (deref b)))
    (drop r)
    (drop s)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "cannot move out of an immutable reference"),
    ("shared_payload_move", "anlir", r'''(anlir 1 (module smoke.neg_deref_shared)
  (types (type struct box (field x u32)))
  (functions
    (fn f (params) (ret unit) (effects alloc)
      (blocks (block @entry
        (let %0 (const u32 1))
        (let %1 (make.struct box (field x %0)))
        (let %2 (shared.new %1))
        (let %3 (move (deref %2)))
        (shared.drop %2)
        (drop %3)
        (return))))))
''', "E_TYPE_INVALID", "cannot move out of shared payload"),
    ("conflicting_loan_move", "anl", r'''(anl 1
  (module smoke.neg_deref_loan_conflict)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects)
    (let s (make S (field x (const u32 3))))
    (let n (with-borrow-mut s b
      (with-borrow s c (deref b))))
    (drop n)
    (return (const u32 0))))
''', "E_LOAN_CONFLICT", "new loan conflicts with an active loan"),
    ("core_double_move_direct", "anlir", r'''(anlir 1 (module smoke.neg_core_double_deref)
  (types (type struct box (field x u32)))
  (functions
    (fn f (params) (ret unit) (effects)
      (locals (s box))
      (blocks (block @entry
        (let %0 (const u32 1))
        (let %1 (make.struct box (field x %0)))
        (store $s %1)
        (let %2 (borrow.mut !a frame $s))
        (let %3 (move (deref %2)))
        (let %4 (move (deref %2)))
        (loan.end !a)
        (drop %3)
        (drop %4)
        (return))))))
''', "E_INIT_READ", "use of moved local"),
    ("core_copy_noncopy_deref", "anlir", r'''(anlir 1 (module smoke.neg_core_copy_deref)
  (types (type struct box (field x u32)))
  (functions
    (fn f (params) (ret unit) (effects)
      (locals (s box))
      (blocks (block @entry
        (let %0 (const u32 1))
        (let %1 (make.struct box (field x %0)))
        (store $s %1)
        (let %2 (borrow.mut !a frame $s))
        (let %3 (copy (deref %2)))
        (loan.end !a)
        (drop %3)
        (return))))))
''', "E_TYPE_INVALID", "copy requires a Copy type"),
]


def test_wiring():
    global WIRING_COUNT
    makefile = MAKEFILE.read_text(encoding="utf-8")
    if not re.search(r"^deref-noncopy-test:", makefile, re.M):
        fail("wiring: Makefile missing deref-noncopy-test target")
    target = re.search(r"^deref-noncopy-test:.*?(?=^\S|\Z)", makefile,
                       re.M | re.S)
    if not target or "tests/deref_noncopy_smoke.py" not in target.group(0):
        fail("wiring: Makefile deref-noncopy-test does not run "
             "tests/deref_noncopy_smoke.py")
    if "make deref-noncopy-test" not in CI.read_text(encoding="utf-8"):
        fail("wiring: CI workflow missing make deref-noncopy-test step")
    ai_doc = AI_DOC.read_text(encoding="utf-8")
    for needle in ("make deref-noncopy-test", "tests/deref_noncopy_smoke.py"):
        if needle not in ai_doc:
            fail(f"wiring: docs/AI_TOOLING.md missing {needle!r}")
    anl_format = ANL_FORMAT.read_text(encoding="utf-8")
    for needle in ("(deref R)", "move", "非 Copy", "E_TYPE_INVALID",
                   "cannot move out of an immutable reference"):
        if needle not in anl_format:
            fail(f"wiring: docs/ANL_FORMAT.md missing {needle!r}")
    if "deref of non-Copy values is not supported" in anl_format:
        fail("wiring: docs/ANL_FORMAT.md still documents old deref gap")
    completion = COMPLETION_DOC.read_text(encoding="utf-8")
    for needle in ("deref-noncopy-test", "tests/deref_noncopy_smoke.py",
                   "deref"):
        if needle not in completion:
            fail(f"wiring: docs/LANGUAGE_COMPLETION.md missing {needle!r}")
    if "deref of non-Copy values is not supported" in completion:
        fail("wiring: docs/LANGUAGE_COMPLETION.md still documents old gap")
    llvm_doc = LLVM_DOC.read_text(encoding="utf-8")
    if "deref" not in llvm_doc or "tests/deref_noncopy_smoke.py" not in llvm_doc:
        fail("wiring: docs/LLVM_BACKEND.md missing deref non-Copy lowering note")
    changelog = CHANGELOG.read_text(encoding="utf-8")
    for needle in ("deref-noncopy-test", "tests/deref_noncopy_smoke.py"):
        if needle not in changelog:
            fail(f"wiring: CHANGELOG.md missing {needle!r}")
    sync_text = SYNC.read_text(encoding="utf-8")
    for needle in ('"deref-noncopy-test"', "tests/deref_noncopy_smoke.py"):
        if needle not in sync_text:
            fail(f"wiring: scripts/check_sync.py missing {needle!r}")
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("wiring: docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    WIRING_COUNT += 1
    print("DEREF_NONCOPY_CASE kind=wiring name=repo makefile=ok ci=ok "
          "ai_tooling=ok anl_format=ok language_completion=ok llvm_backend=ok "
          "changelog=ok check_sync=ok stdlib_mirror=ok")


def main():
    try:
        for name, ext, source, expected, needles in POSITIVE_CASES:
            test_positive("positive", name, ext, source, expected, needles)
        for name, ext, source, expected, needles in BOUNDARY_CASES:
            test_positive("boundary", name, ext, source, expected, needles)
        for name, ext, source, code, message in STATIC_NEGATIVE_CASES:
            test_static_negative(name, ext, source, code, message)
        test_wiring()
        asan_note = ("ASan/LSan preload" if LIBASAN
                     else "ASan/LSan preload unavailable")
        print(f"DEREF_NONCOPY_OK: {POSITIVE_COUNT} positive dual-backend cases, "
              f"{BOUNDARY_COUNT} boundary cases, {NEGATIVE_COUNT} static "
              f"negative diagnostic-code parity cases, {WIRING_COUNT} wiring "
              f"check; interpreter/native identical output, deterministic IR "
              f"policy, ASan/LSan, sanitized IR/UBSan and sanitized compiler "
              f"verified ({asan_note})")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
