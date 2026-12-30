#!/usr/bin/env python3
"""BA-010 top-level constant slice gate (`(const NAME TYPE EXPR)`).

Covers:
- compile-time evaluation and type/effect checking of pure scalar/string/bool
  constants, including literal/known-constant combinations;
- duplicate-name, type-mismatch, circular-reference, forward-reference,
  non-pure-call, unsupported-type and unevaluable-expression diagnostics with
  stable diagnostic codes;
- cross-module import visibility (qualified/selective/private) and module-name
  isolation;
- LANG-02 1.x mutable-global rejection: top-level and function-level
  `var`/`global`/`static`/`mutable` forms in `.anl` (including import-rewrite
  and imported-module paths) and Core `.anlir` are rejected uniformly with
  `E_UNSUPPORTED` and no side effects;
- interpreter vs LLVM native backend parity for println/arithmetic/comparison/
  string values, integer/float boundaries and command-matrix rejection;
- ASan/LSan runs with the sanitized compiler build and the native binaries.
"""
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
MAKEFILE = ROOT / "Makefile"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
ANL_FORMAT = ROOT / "docs" / "ANL_FORMAT.md"
LANGUAGE_COMPLETION = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
SYNC = ROOT / "scripts" / "check_sync.py"
CI = ROOT / ".github" / "workflows" / "ci.yml"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"
MUTABLE_GLOBAL_MSG = "mutable global declarations are not supported in AnLang 1.x"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make top-level-const-test")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-top-level-const-"))
PAIR_COUNT = 0
NEG_COUNT = 0
SAN_COUNT = 0
CROSS_COUNT = 0
BOUND_COUNT = 0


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
    env["ANLANG_MODULE_GRAPH_DIR"] = str(TMP / "mg")
    if extra:
        env.update(extra)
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


def run(args, env=None, exe=ANLANG, timeout=120):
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


def write_case(name, files, entry="main.anl"):
    proj = TMP / name
    proj.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        path = proj / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return proj, proj / entry


def run_pair(label, path, expected_stdout, expected_ret=0, use_asan=True):
    global PAIR_COUNT
    ri = run(["run", path])
    interp_expected = expected_stdout + f"{expected_ret}\n".encode()
    if ri.returncode != 0 or ri.stdout != interp_expected or ri.stderr:
        fail(f"{label}: interpreter mismatch",
             f"rc={ri.returncode}",
             "stdout: " + repr(ri.stdout),
             "expected: " + repr(interp_expected),
             "stderr: " + ri.stderr.decode("utf-8", "replace"))
    exe = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".bin")
    rb = run(["build", path, "-o", exe, "--force"])
    if rb.returncode != 0 or rb.stderr:
        fail(f"{label}: native build failed",
             f"rc={rb.returncode}",
             "stdout: " + repr(rb.stdout),
             "stderr: " + rb.stderr.decode("utf-8", "replace"))
    rn = subprocess.run([str(exe)], cwd=str(ROOT),
                        env=asan_env() if use_asan else clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=120)
    if use_asan:
        check_no_sanitizer(label, rn.stderr)
    if rn.returncode != expected_ret or rn.stdout != expected_stdout:
        fail(f"{label}: native mismatch",
             f"rc={rn.returncode} (expected {expected_ret})",
             "stdout: " + repr(rn.stdout),
             "expected: " + repr(expected_stdout),
             "stderr: " + rn.stderr.decode("utf-8", "replace"))
    PAIR_COUNT += 1


def expect_check_reject(label, path, code, needles=()):
    global NEG_COUNT
    r = run(["check", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"{label}: expected rejection", text)
    if code not in text:
        fail(f"{label}: expected diagnostic code {code}", text)
    for needle in needles:
        if needle not in text:
            fail(f"{label}: expected diagnostic text {needle!r}", text)
    if "defined with type" in text or "error:" in text:
        fail(f"{label}: malformed compiler/clang diagnostic leaked", text)
    NEG_COUNT += 1
    return r


def expect_command_matrix(label, path, code, needles=()):
    global NEG_COUNT
    for cmd in ("check", "run"):
        r = run([cmd, path])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode == 0:
            fail(f"{label}/{cmd}: expected rejection", text)
        if code not in text:
            fail(f"{label}/{cmd}: expected diagnostic code {code}", text)
        for needle in needles:
            if needle not in text:
                fail(f"{label}/{cmd}: missing {needle!r}", text)
        if cmd == "run" and r.stdout:
            fail(f"{label}/run: unexpected stdout before rejection", r.stdout)
        NEG_COUNT += 1
    ll = TMP / f"{label}.ll"
    r = run(["emit-llvm", path, ll])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or code not in text:
        fail(f"{label}/emit-llvm: expected rejection", text)
    if ll.exists():
        fail(f"{label}/emit-llvm: wrote LLVM IR despite rejection")
    NEG_COUNT += 1
    exe = TMP / f"{label}.bin"
    r = run(["build", path, "-o", exe, "--force"])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or code not in text:
        fail(f"{label}/build: expected rejection", text)
    if exe.exists():
        fail(f"{label}/build: produced native binary despite rejection")
    NEG_COUNT += 1
    r = run(["native-run", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or code not in text:
        fail(f"{label}/native-run: expected rejection", text)
    if "defined with type" in text or "error:" in text:
        fail(f"{label}/native-run: malformed compiler/clang diagnostic leaked",
             text)
    NEG_COUNT += 1


BASIC_SRC = '''(anl 1
  (module smoke.const_basic)
  (const N u32 10)
  (const NEXT u32 (add N 1))
  (const BARE u32 (add NEXT 5))
  (const FLAG bool (gt BARE NEXT))
  (const FLAG2 bool (and FLAG (not false)))
  (const MSG string (str.concat "value=" "ok"))
  (const MSG_LEN u64 (str.len MSG))
  (const MSG_EQ bool (str.eq MSG "value=ok"))
  (const F f64 (fadd 1.5 2.25))
  (const NEG i32 (sub 0 7))
  (const SAT u8 (add.sat 250 10))
  (const WRAP u8 (add 250 10))
  (const SHIFT u32 (shl 1 31))
  (const BITS i8 (bitnot 0))
  (const SEL u32 (select (lt N NEXT) NEXT N))
  (const IFV u32 (if (eq N 10) 77 88))
  (const CASTED u64 (cast wrap u64 (const u32 42)))
  (const SLICE string (str.slice MSG 6 2))
  (fn main (params) (ret u32) (effects io)
    (println N)
    (println BARE)
    (println FLAG)
    (println FLAG2)
    (println MSG)
    (println MSG_LEN)
    (println MSG_EQ)
    (println F)
    (println NEG)
    (println SAT)
    (println WRAP)
    (println SHIFT)
    (println BITS)
    (println SEL)
    (println IFV)
    (println CASTED)
    (println SLICE)
    (println (add N (const u32 5)))
    (println (eq NEXT (const u32 11)))
    (println (str.eq MSG "value=ok"))
    (return (const u32 0))))
'''

BASIC_EXPECTED = (
    b"10\n16\ntrue\ntrue\nvalue=ok\n8\ntrue\n3.75\n-7\n255\n4\n"
    b"2147483648\n-1\n11\n77\n42\nok\n15\ntrue\ntrue\n"
)

BOUND_SRC = '''(anl 1
  (module smoke.const_bounds)
  (const I8MIN i8 -128)
  (const I8MAX i8 127)
  (const U64MAX u64 18446744073709551615)
  (const I64MIN i64 -9223372036854775808)
  (const U8MAX u8 255)
  (const EMPTY string "")
  (const F32 f32 0.5)
  (fn main (params) (ret u32) (effects io)
    (println I8MIN)
    (println I8MAX)
    (println U64MAX)
    (println I64MIN)
    (println U8MAX)
    (println EMPTY)
    (println F32)
    (println (add I8MAX (const i8 1)))
    (return (const u32 0))))
'''

BOUND_EXPECTED = (
    b"-128\n127\n18446744073709551615\n-9223372036854775808\n"
    b"255\n\n0.5\n-128\n"
)

LIB_A = '''(anl 1
  (module smoke.const_a)
  (const X u32 7)
  (const P (private) u32 3)
  (const SUM u32 (add X P))
  (fn get (params) (ret u32) (effects) (return SUM)))
'''

LIB_B = '''(anl 1
  (module smoke.const_b)
  (const X u32 11)
  (const LABEL string "from-b")
  (fn get (params) (ret u32) (effects) (return X)))
'''

CROSS_MAIN = '''(anl 1
  (module smoke.const_main)
  (import "a.anl")
  (import "b.anl" (only (X bx) LABEL))
  (const TOTAL u32 (add smoke.const_a.X bx))
  (const REPORT string (str.concat LABEL ":"))
  (fn main (params) (ret u32) (effects io)
    (println TOTAL)
    (println REPORT)
    (println (call smoke.const_a.get))
    (println (call smoke.const_b.get))
    (println (eq TOTAL (const u32 18)))
    (println (str.eq REPORT "from-b:"))
    (return (const u32 0))))
'''

CROSS_EXPECTED = b"18\nfrom-b:\n10\n11\ntrue\ntrue\n"


def test_positive():
    proj, path = write_case("basic", {"main.anl": BASIC_SRC})
    run_pair("basic", path, BASIC_EXPECTED)
    # The lower output must contain the evaluated literal values, not the
    # top-level const declarations.
    r = run(["lower", path])
    if r.returncode != 0 or r.stderr:
        fail("lower failed", r.stdout, r.stderr)
    lowered = r.stdout.decode("utf-8", "replace")
    if "(const N " in lowered or "(const MSG " in lowered:
        fail("lower output still contains top-level const declaration", lowered)
    if "(const u32 16)" not in lowered or '(string "value=ok")' not in lowered:
        fail("lower output missing compile-time evaluated constants", lowered)
    # Sanitized compiler check/run/lower on the same program (ASan/LSan/UBSan).
    global SAN_COUNT
    san = san_env()
    for cmd in ("check", "run"):
        r = run([cmd, path], env=san, exe=ANLANG_SAN)
        expected = (b"check ok: smoke.const_basic\n" if cmd == "check"
                    else BASIC_EXPECTED + b"0\n")
        if r.returncode != 0 or r.stdout != expected:
            fail(f"sanitized {cmd} mismatch",
                 f"rc={r.returncode} stdout={r.stdout!r}",
                 r.stderr.decode("utf-8", "replace"))
        check_no_sanitizer(f"sanitized {cmd}", r.stderr)
        SAN_COUNT += 1
    r = run(["lower", path], env=san, exe=ANLANG_SAN)
    if r.returncode != 0:
        fail("sanitized lower failed", r.stderr)
    check_no_sanitizer("sanitized lower", r.stderr)
    SAN_COUNT += 1


def test_boundaries():
    global BOUND_COUNT
    proj, path = write_case("bounds", {"main.anl": BOUND_SRC})
    run_pair("bounds", path, BOUND_EXPECTED)
    BOUND_COUNT += 1


def test_cross_module():
    global CROSS_COUNT, NEG_COUNT
    files = {"main.anl": CROSS_MAIN, "a.anl": LIB_A, "b.anl": LIB_B}
    proj, path = write_case("cross", files)
    run_pair("cross", path, CROSS_EXPECTED)
    CROSS_COUNT += 1
    # Sanitized compiler check/run over the multi-module expansion.
    san = san_env()
    r = run(["check", path], env=san, exe=ANLANG_SAN)
    if r.returncode != 0:
        fail("sanitized cross check failed", r.stderr)
    check_no_sanitizer("sanitized cross check", r.stderr)
    r = run(["run", path], env=san, exe=ANLANG_SAN)
    if r.returncode != 0 or r.stdout != CROSS_EXPECTED + b"0\n":
        fail("sanitized cross run mismatch", r.stdout, r.stderr)
    check_no_sanitizer("sanitized cross run", r.stderr)
    global SAN_COUNT
    SAN_COUNT += 2
    # Private constant cannot be selectively imported or qualified.
    priv_sel = TMP / "cross" / "priv_sel.anl"
    priv_sel.write_text('''(anl 1
  (module smoke.const_priv_sel)
  (import "a.anl" (only P))
  (fn main (params) (ret u32) (effects) (return P)))
''', encoding="utf-8")
    r = run(["check", priv_sel])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "imported name is not exported" not in text:
        fail("private const selective import was accepted", text)
    NEG_COUNT += 1
    priv_qual = TMP / "cross" / "priv_qual.anl"
    priv_qual.write_text('''(anl 1
  (module smoke.const_priv_qual)
  (import "a.anl")
  (fn main (params) (ret u32) (effects) (return smoke.const_a.P)))
''', encoding="utf-8")
    r = run(["check", priv_qual])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0:
        fail("private const qualified access was accepted", text)
    NEG_COUNT += 1


def test_negative():
    cases = [
        ("dup_const",
         '(anl 1 (module n.dup) (const A u32 1) (const A u32 2)\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_DUPLICATE_NAME", ("duplicate", "const")),
        ("dup_fn",
         '(anl 1 (module n.dupf) (const main u32 1)\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_DUPLICATE_NAME", ("duplicate",)),
        ("dup_type",
         '(anl 1 (module n.dupt) (type struct T (field x u32))\n'
         '  (const T u32 1)\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_DUPLICATE_NAME", ("duplicate",)),
        ("type_mismatch",
         '(anl 1 (module n.tm) (const A u32 (const i32 1))\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_TYPE_MISMATCH", ("initializer has type", "expected")),
        ("bool_from_int",
         '(anl 1 (module n.bi) (const A bool 1)\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_TYPE_MISMATCH", ("expected bool",)),
        ("operand_mismatch",
         '(anl 1 (module n.at) (const A u32 (add (const u32 1) (const i32 2)))\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_TYPE_MISMATCH", ("same integer type",)),
        ("self_cycle",
         '(anl 1 (module n.sc) (const A u32 (add A 1))\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_UNSUPPORTED", ("circular", "cycle")),
        ("mutual_cycle",
         '(anl 1 (module n.cyc) (const A u32 (add B 1))\n'
         '  (const B u32 (add A 1))\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_UNSUPPORTED", ("circular",)),
        ("forward_const",
         '(anl 1 (module n.fwd) (const A u32 B) (const B u32 1)\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_UNKNOWN_NAME", ("forward reference", "B")),
        ("forward_in_fn",
         '(anl 1 (module n.fnf) (fn main (params) (ret u32) (effects io)\n'
         '  (println A) (return (const u32 0))) (const A u32 1))',
         "E_UNKNOWN_NAME", ("forward reference", "A")),
        ("unknown_const",
         '(anl 1 (module n.un) (const A u32 MISSING)\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_UNKNOWN_NAME", ("unknown top-level const", "MISSING")),
        ("impure_call",
         '(anl 1 (module n.imp)\n'
         '  (fn side (params) (ret u32) (effects io)\n'
         '    (println "x") (return (const u32 1)))\n'
         '  (const A u32 (call side))\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_EFFECT_MISMATCH", ("must be pure", "side")),
        ("impure_print",
         '(anl 1 (module n.pr) (const A u32 (println "x"))\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_EFFECT_MISMATCH", ("must be pure",)),
        ("pure_call",
         '(anl 1 (module n.pure)\n'
         '  (fn p (params) (ret u32) (effects) (return (const u32 1)))\n'
         '  (const A u32 (call p))\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_UNSUPPORTED", ("cannot evaluate",)),
        ("unsupported_expr",
         '(anl 1 (module n.ue) (const A u32 (str.trim " x "))\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_UNSUPPORTED", ("cannot evaluate",)),
        ("unsupported_struct",
         '(anl 1 (module n.st) (type struct S (field x u32))\n'
         '  (const A S (const u32 1))\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_UNSUPPORTED", ("unsupported top-level const type",)),
        ("unsupported_array",
         '(anl 1 (module n.arr) (const A (array u32 2) (const u32 1))\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_UNSUPPORTED", ("unsupported top-level const type",)),
        ("unsupported_unit",
         '(anl 1 (module n.unit) (const A unit (const unit))\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_UNSUPPORTED", ("unsupported top-level const type",)),
        ("unsupported_i128",
         '(anl 1 (module n.u128) (const A u128 1)\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_UNSUPPORTED",
         ("128-bit integer types (i128/u128) are not supported",)),
        ("bad_shape",
         '(anl 1 (module n.shape) (const A u32)\n'
         '  (fn main (params) (ret u32) (effects) (return (const u32 0))))',
         "E_TYPE_INVALID", ("top-level const",)),
    ]
    global NEG_COUNT
    for name, src, code, needles in cases:
        proj, path = write_case("neg_" + name, {"main.anl": src})
        expect_check_reject(name, path, code, needles)
    # Representative failures through the complete command matrix.
    for name, src, code, needles in [
        cases[3],   # type_mismatch
        cases[7],   # mutual_cycle
        cases[11],  # impure_call
        cases[15],  # unsupported_struct
    ]:
        proj, path = write_case("matrix_" + name, {"main.anl": src})
        expect_command_matrix(name, path, code, needles)
    # Sanitized compiler diagnostics for a negative cycle case.
    _, cycle_path = write_case("san_cycle", {"main.anl": cases[7][1]})
    r = run(["check", cycle_path], env=san_env(), exe=ANLANG_SAN)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_UNSUPPORTED" not in text or "circular" not in text:
        fail("sanitized compiler negative cycle mismatch", text)
    check_no_sanitizer("sanitized compiler negative", r.stderr)
    global SAN_COUNT
    SAN_COUNT += 1


def test_mutable_global_rejection():
    global NEG_COUNT, SAN_COUNT

    def reject_check(label, path):
        expect_check_reject(label, path, "E_UNSUPPORTED",
                            (MUTABLE_GLOBAL_MSG,))

    def reject_matrix(label, path):
        global NEG_COUNT
        r = run(["parse", path])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode == 0:
            fail(f"{label}/parse: expected rejection", text)
        if "E_UNSUPPORTED" not in text or MUTABLE_GLOBAL_MSG not in text:
            fail(f"{label}/parse: missing unified diagnostic", text)
        if r.stdout:
            fail(f"{label}/parse: unexpected stdout before rejection", r.stdout)
        NEG_COUNT += 1
        expect_command_matrix(label, path, "E_UNSUPPORTED",
                              (MUTABLE_GLOBAL_MSG,))

    # Top-level mutable-global keywords in .anl.
    top_paths = {}
    for kw in ("var", "global", "static", "mutable"):
        src = (f'(anl 1\n  (module smoke.mut_{kw})\n'
               f'  ({kw} counter u32 (const u32 0))\n'
               f'  (fn main (params) (ret u32) (effects)\n'
               f'    (return (const u32 0))))\n')
        _, path = write_case("mut_top_" + kw, {"main.anl": src})
        top_paths[kw] = path
        reject_check("top-level " + kw, path)
    reject_matrix("mut_top_var_matrix", top_paths["var"])

    # Top-level mutable-global keywords in Core .anlir.
    core_paths = {}
    for kw in ("var", "global", "static", "mutable"):
        src = (f'(anlir 1\n'
               f'  ({kw} counter u32 (const u32 0))\n'
               f'  (module smoke.cmut_{kw})\n'
               f'  (functions (fn main (params) (ret u32) (effects)\n'
               f'    (blocks (block @entry\n'
               f'      (let %0 (const u32 0)) (return %0))))))\n')
        _, path = write_case("mut_anlir_" + kw, {"main.anlir": src},
                             entry="main.anlir")
        core_paths[kw] = path
        reject_check("core top-level " + kw, path)
    reject_matrix("mut_anlir_global_matrix", core_paths["global"])

    # Import rewriting must not silently drop a root or imported mutable global.
    lib = ('(anl 1\n  (module smoke.mut_lib)\n'
           '  (fn h (params) (ret u32) (effects)\n'
           '    (return (const u32 1))))\n')
    root = ('(anl 1\n  (module smoke.mut_root)\n'
            '  (import "./lib.anl" (only h))\n'
            '  (var counter u32 (const u32 0))\n'
            '  (fn main (params) (ret u32) (effects)\n'
            '    (return (call h))))\n')
    _, root_path = write_case("mut_root_import_var",
                              {"main.anl": root, "lib.anl": lib})
    reject_matrix("mut_root_import_var", root_path)
    imp_paths = {}
    for kw in ("global", "static", "mutable"):
        badlib = (f'(anl 1\n  (module smoke.mut_badlib_{kw})\n'
                  f'  ({kw} counter u32 (const u32 0))\n'
                  f'  (fn h (params) (ret u32) (effects)\n'
                  f'    (return (const u32 1))))\n')
        user = (f'(anl 1\n  (module smoke.mut_user_{kw})\n'
                f'  (import "./bad.anl" (only h))\n'
                f'  (fn main (params) (ret u32) (effects)\n'
                f'    (return (call h))))\n')
        _, path = write_case("mut_import_" + kw,
                             {"main.anl": user, "bad.anl": badlib})
        imp_paths[kw] = path
        reject_check("imported module " + kw, path)
    reject_matrix("mut_import_global_matrix", imp_paths["global"])

    # Illegal global forms inside .anl function bodies.
    fn_paths = {}
    for kw in ("global", "var"):
        src = (f'(anl 1\n  (module smoke.mut_fn_{kw})\n'
               f'  (fn main (params) (ret u32) (effects)\n'
               f'    ({kw} counter u32 (const u32 0))\n'
               f'    (return (const u32 0))))\n')
        _, path = write_case("mut_fn_" + kw, {"main.anl": src})
        fn_paths[kw] = path
        reject_check("function-level " + kw, path)
    reject_matrix("mut_fn_global_matrix", fn_paths["global"])

    # Illegal global forms inside Core .anlir function blocks and let RHS.
    core_fn_cases = [
        ("mut_anlir_fn_global", '''(anlir 1 (module smoke.cmut_fn_g)
  (functions (fn main (params) (ret u32) (effects)
    (blocks (block @entry
      (global counter u32 (const u32 0))
      (let %0 (const u32 0))
      (return %0))))))
'''),
        ("mut_anlir_fn_var_let", '''(anlir 1 (module smoke.cmut_fn_v)
  (functions (fn main (params) (ret u32) (effects)
    (blocks (block @entry
      (let %0 (var counter u32 (const u32 0)))
      (let %1 (const u32 0))
      (return %1))))))
'''),
    ]
    for label, src in core_fn_cases:
        _, path = write_case(label, {"main.anlir": src}, entry="main.anlir")
        reject_check(label, path)
        if label.endswith("_global"):
            reject_matrix(label + "_matrix", path)

    # --json diagnostics use the same code/rule/message.
    r = run(["--json", "check", top_paths["var"]])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if (r.returncode == 0 or '"code":"E_UNSUPPORTED"' not in text or
            '"rule":"ANL"' not in text or MUTABLE_GLOBAL_MSG not in text):
        fail("mutable global --json: expected unified diagnostic", text)
    NEG_COUNT += 1

    # Sanitized compiler reports the same diagnostic without sanitizer noise.
    r = run(["check", imp_paths["global"]], env=san_env(), exe=ANLANG_SAN)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if (r.returncode == 0 or "E_UNSUPPORTED" not in text or
            MUTABLE_GLOBAL_MSG not in text):
        fail("sanitized compiler mutable global mismatch", text)
    check_no_sanitizer("sanitized compiler mutable global", r.stderr)
    SAN_COUNT += 1


def test_docs_and_ci_sync():
    checks = [
        ("Makefile", MAKEFILE, "top-level-const-test"),
        ("Makefile", MAKEFILE, "tests/top_level_const_smoke.py"),
        ("docs/AI_TOOLING.md", AI_DOC, "top-level-const-test"),
        ("docs/AI_TOOLING.md", AI_DOC, "tests/top_level_const_smoke.py"),
        (".github/workflows/ci.yml", CI, "make top-level-const-test"),
        ("scripts/check_sync.py", SYNC, "top-level-const-test"),
        ("docs/LANGUAGE_COMPLETION.md", LANGUAGE_COMPLETION,
         "top-level-const-test"),
    ]
    for label, path, needle in checks:
        if not path.is_file() or needle not in path.read_text(encoding="utf-8"):
            fail(f"sync: {label} missing {needle!r}")
    fmt = ANL_FORMAT.read_text(encoding="utf-8")
    for needle in ("(const NAME TYPE EXPR)", "E_DUPLICATE_NAME",
                   "E_TYPE_MISMATCH", "E_EFFECT_MISMATCH", "E_UNSUPPORTED",
                   "E_UNKNOWN_NAME", "forward reference", "circular"):
        if needle not in fmt:
            fail(f"sync: docs/ANL_FORMAT.md missing {needle!r}")
    doc_needles = [
        ("docs/ANL_FORMAT.md", ANL_FORMAT,
         (MUTABLE_GLOBAL_MSG, "(var ...)", "(global ...)", "(static ...)",
          "(mutable ...)", "1.x", "原子/TLS")),
        ("docs/CORE_IR.md", ROOT / "docs" / "CORE_IR.md",
         (MUTABLE_GLOBAL_MSG, "(var ...)", "(global ...)", "(static ...)",
          "(mutable ...)", "3.1", "原子/TLS")),
        ("docs/VALIDATOR.md", ROOT / "docs" / "VALIDATOR.md",
         (MUTABLE_GLOBAL_MSG, "(var ...)", "(global ...)", "(static ...)",
          "(mutable ...)")),
        ("docs/DIAGNOSTICS.md", ROOT / "docs" / "DIAGNOSTICS.md",
         (MUTABLE_GLOBAL_MSG, "(var ...)", "(global ...)", "(static ...)",
          "(mutable ...)")),
        ("docs/LANGUAGE_COMPLETION.md", LANGUAGE_COMPLETION,
         (MUTABLE_GLOBAL_MSG, "E_UNSUPPORTED")),
    ]
    for label, path, needles in doc_needles:
        text = path.read_text(encoding="utf-8")
        for needle in needles:
            if needle not in text:
                fail(f"sync: {label} missing mutable-global contract {needle!r}")
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("sync: docs/STDLIB.md and anlang/docs/STDLIB.md differ")


def main():
    if not LIBASAN:
        print("note: libasan not found; native LD_PRELOAD ASan/LSan checks skipped")
    test_positive()
    test_boundaries()
    test_cross_module()
    test_negative()
    test_mutable_global_rejection()
    test_docs_and_ci_sync()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"top-level const smoke ok: {PAIR_COUNT} dual-backend positives, "
          f"{CROSS_COUNT} cross-module positives, {BOUND_COUNT} boundary cases, "
          f"{NEG_COUNT} negative checks, {SAN_COUNT} sanitized compiler checks")


if __name__ == "__main__":
    main()
