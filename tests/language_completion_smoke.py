#!/usr/bin/env python3
"""Language completion audit gate.

Verifies the capability matrix in docs/LANGUAGE_COMPLETION.md (every referenced
implementation path / Make target exists, rows are complete, status labels are
consistent), checks docs/tooling sync, then runs focused positive and negative
cases on both the reference interpreter and the LLVM native backend (including
the checked arithmetic/cast/shift and with-index-mut regressions found by this
audit, FFI/C-ABI/Windows-target slices, and probe tests for documented gaps).
"""
import ctypes
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
DOC = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
MAKEFILE = ROOT / "Makefile"
CI = ROOT / ".github" / "workflows" / "ci.yml"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
BACKLOG = ROOT / "BACKLOG_AUDIT.md"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

CASES_DIR = Path(tempfile.mkdtemp(prefix="anl-lang-completion-"))
CHECK_COUNT = 0
PAIR_COUNT = 0
NEG_COUNT = 0
GAP_COUNT = 0
SKIP_NOTES = []


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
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


def run(args, cwd=ROOT, env=None, input_bytes=None, timeout=120):
    return subprocess.run([str(a) for a in args], cwd=str(cwd),
                          env=env if env is not None else clean_env(),
                          input=input_bytes, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout)


def asan_env():
    env = clean_env()
    if LIBASAN:
        env["LD_PRELOAD"] = LIBASAN
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def check_no_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "UndefinedBehaviorSanitizer",
                   "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def write_project(name, entry_source=None, files=None, entry="main.anl"):
    proj = CASES_DIR / name
    proj.mkdir(parents=True, exist_ok=True)
    for rel, text in (files or {}).items():
        path = proj / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    if entry_source is not None:
        (proj / entry).write_text(entry_source)
    return proj, proj / entry


def run_pair(label, src_path, expected_stdout=b"", expected_ret=0,
             cwd=ROOT, use_asan=True):
    """Run interpreter and native, checking exact stdout and native exit."""
    global PAIR_COUNT
    ri = run([ANLANG, "run", src_path], cwd=cwd)
    interp_expected = expected_stdout + f"{expected_ret}\n".encode()
    if ri.returncode != 0 or ri.stdout != interp_expected or ri.stderr:
        fail(f"{label}: interpreter mismatch",
             f"rc={ri.returncode}",
             "stdout: " + repr(ri.stdout),
             "expected: " + repr(interp_expected),
             "stderr: " + ri.stderr.decode("utf-8", "replace"))

    exe = CASES_DIR / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".bin")
    rb = run([ANLANG, "build", str(src_path), "-o", str(exe)], cwd=cwd)
    if rb.returncode != 0 or rb.stderr:
        fail(f"{label}: native build failed",
             f"rc={rb.returncode}",
             "stdout: " + repr(rb.stdout),
             "stderr: " + rb.stderr.decode("utf-8", "replace"))
    env = asan_env() if use_asan else clean_env()
    rn = subprocess.run([str(exe)], cwd=str(cwd), env=env,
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


def expect_check_reject(label, paths, code, message_substr=None,
                        cmd_args=None, cwd=ROOT):
    global NEG_COUNT
    args = [ANLANG] + (cmd_args or ["check"]) + list(paths)
    r = run(args, cwd=cwd)
    combined = r.stdout + r.stderr
    text = combined.decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"{label}: expected rejection", text)
    if code not in text:
        fail(f"{label}: expected diagnostic code {code}", text)
    if message_substr is not None and message_substr not in text:
        fail(f"{label}: expected message substring {message_substr!r}", text)
    NEG_COUNT += 1
    return r


def expect_gap(label, src, code, message_substr=None, run_cmd="check"):
    """Assert a documented gap still produces its recorded diagnosis."""
    global GAP_COUNT
    proj, path = write_project("gap_" + re.sub(r"[^A-Za-z0-9_]", "_", label), src)
    args = [ANLANG, run_cmd, path]
    r = run(args, cwd=ROOT)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"gap {label}: expected failure/limitation", text)
    if code not in text:
        fail(f"gap {label}: expected {code}", text)
    if message_substr is not None and message_substr not in text:
        fail(f"gap {label}: expected message {message_substr!r}", text)
    GAP_COUNT += 1


def verify_matrix():
    global CHECK_COUNT
    if not DOC.is_file():
        fail("docs/LANGUAGE_COMPLETION.md missing")
    text = DOC.read_text(encoding="utf-8")
    start = text.find("<!-- LANGUAGE_MATRIX_START -->")
    end = text.find("<!-- LANGUAGE_MATRIX_END -->")
    if start < 0 or end < 0 or end <= start:
        fail("matrix markers missing in docs/LANGUAGE_COMPLETION.md")
    lines = [ln for ln in text[start:end].splitlines() if ln.strip().startswith("|")]
    if len(lines) < 3:
        fail("matrix table missing rows")
    header = [c.strip() for c in lines[0].strip().strip("|").split("|")]
    required_cols = ["ID", "能力", "实现位置", "解释器测试", "LLVM 测试",
                     "负例/安全测试", "证据/缺口", "优先级", "状态"]
    if header != required_cols:
        fail("matrix header mismatch", header)
    rows = {}
    makefile_text = MAKEFILE.read_text(encoding="utf-8")
    path_prefixes = ("src/", "include/", "runtime/", "tests/", "lib/",
                     "docs/", "scripts/", "examples/", "editors/", "anlang/",
                     ".github/")
    path_exact = {"Makefile", "BACKLOG_AUDIT.md"}
    for lineno, line in enumerate(lines[2:], 3):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != len(required_cols):
            fail(f"matrix row {lineno} has {len(cells)} cells, expected "
                 f"{len(required_cols)}", line)
        row = dict(zip(required_cols, cells))
        rid = row["ID"]
        if not re.fullmatch(r"[a-z0-9-]+", rid):
            fail(f"matrix row {lineno}: bad ID {rid!r}")
        if rid in rows:
            fail(f"duplicate matrix ID: {rid}")
        if row["状态"] not in ("verified", "partial", "gap"):
            fail(f"{rid}: bad status {row['状态']!r}")
        if row["优先级"] not in ("P0", "P1", "P2", "P3"):
            fail(f"{rid}: bad priority {row['优先级']!r}")
        if not row["证据/缺口"]:
            fail(f"{rid}: empty evidence/gap cell")

        def validate_refs(col):
            tokens = re.findall(r"`([^`]+)`", row[col])
            refs = []
            for tok in tokens:
                if tok.startswith("make "):
                    target = tok[5:].strip().split()[0]
                    if not re.search(rf"^{re.escape(target)}:", makefile_text, re.M):
                        fail(f"{rid}: Make target missing for {tok!r}")
                    refs.append(tok)
                elif tok.startswith(path_prefixes) or tok in path_exact:
                    path = ROOT / tok.rstrip("/")
                    if not path.exists():
                        fail(f"{rid}: referenced path missing: {tok!r}")
                    refs.append(tok)
            return refs

        impl_refs = validate_refs("实现位置")
        interp_refs = validate_refs("解释器测试")
        llvm_refs = validate_refs("LLVM 测试")
        neg_refs = validate_refs("负例/安全测试")
        if not impl_refs:
            fail(f"{rid}: no implementation paths")
        if not interp_refs or not llvm_refs or not neg_refs:
            fail(f"{rid}: missing test references (interp={len(interp_refs)}, "
                 f"llvm={len(llvm_refs)}, neg={len(neg_refs)})")
        if row["状态"] == "verified" and not (interp_refs and llvm_refs and neg_refs):
            fail(f"{rid}: verified row lacks full test evidence")
        rows[rid] = row
        CHECK_COUNT += 1

    required_ids = {
        "parse-frontend", "top-level-const", "check-types", "validate",
        "eval", "llvm", "modules", "generics", "fnvalues", "rawptr",
        "regions", "coro", "concurrency", "abi", "windows",
        "docs-tests-ci", "pattern-match",
    }
    missing = required_ids - set(rows)
    extra = set(rows) - required_ids
    if missing:
        fail("matrix missing required capabilities: " + ", ".join(sorted(missing)))
    if extra:
        fail("unexpected matrix IDs: " + ", ".join(sorted(extra)))

    gen_row = rows["generics"]
    if "traits-default-test" not in gen_row["解释器测试"]:
        fail("generics matrix row missing make traits-default-test reference")
    if ("tests/traits_default_smoke.py" not in gen_row["LLVM 测试"] and
            "tests/traits_default_smoke.py" not in gen_row["负例/安全测试"]):
        fail("generics matrix row missing tests/traits_default_smoke.py reference")
    if "traits-generic-test" not in gen_row["解释器测试"]:
        fail("generics matrix row missing make traits-generic-test reference")
    if ("tests/traits_generic_smoke.py" not in gen_row["LLVM 测试"] and
            "tests/traits_generic_smoke.py" not in gen_row["负例/安全测试"]):
        fail("generics matrix row missing tests/traits_generic_smoke.py reference")

    # Synced contracts that the matrix promises.
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    ai_text = AI_DOC.read_text(encoding="utf-8")
    if "language-completion-test" not in ai_text or "LANGUAGE_COMPLETION.md" not in ai_text:
        fail("docs/AI_TOOLING.md missing language-completion test/doc entry")
    if "language-completion-test" not in CI.read_text(encoding="utf-8"):
        fail("CI workflow missing language-completion-test step")
    sync_text = (ROOT / "scripts" / "check_sync.py").read_text(encoding="utf-8")
    if "language-completion-test" not in sync_text:
        fail("scripts/check_sync.py missing language-completion-test expectation")
    if not BACKLOG.is_file():
        fail("BACKLOG_AUDIT.md missing")
    backlog_text = BACKLOG.read_text(encoding="utf-8")
    for needle in ("BA-001", "BA-004", "BA-015", "#1", "#2", "#4", "#109"):
        if needle not in backlog_text:
            fail(f"BACKLOG_AUDIT.md missing {needle!r}")
    print(f"matrix ok: {len(rows)} capabilities, refs verified, docs/CI synced")


def test_parser_frontend_modules():
    global CHECK_COUNT
    lib = '''(anl 1
  (module smoke.lib)
  (type struct point (field left u32) (field right u32))
  (type enum choice (variant none) (variant some (field value u32)))
  (fn add_two (params (x u32)) (ret u32) (effects)
    (return (add x (const u32 2))))
  (fn make_point (params (x u32) (y u32)) (ret point) (effects)
    (return (make point (field left x) (field right y))))
  (fn hidden (private) (params) (ret u32) (effects)
    (return (const u32 7))))
'''
    main = '''(anl 1
  (module smoke.main)
  (import "lib.anl" (only (add_two inc) make_point point choice))
  (fn main (params) (ret u32) (effects io)
    (let p (call make_point (const u32 10) (const u32 20)))
    (let l (get p left))
    (let r (get p right))
    (drop p)
    (let c (make choice some (field value (call inc l))))
    (let v (match c (some z) z (none) (const u32 0)))
    (println (add v r))
    (return (const u32 0))))
'''
    proj, path = write_project("frontend_modules", main, {"lib.anl": lib})
    run_pair("frontend_modules", path, b"32\n", 0)

    fmt = run([ANLANG, "fmt", proj / "lib.anl"])
    if fmt.returncode != 0 or b"(anl 1" not in fmt.stdout:
        fail("fmt failed", fmt.stdout, fmt.stderr)
    summary = run([ANLANG, "summary", path])
    if summary.returncode != 0:
        fail("summary failed", summary.stderr)
    info = json.loads(summary.stdout.decode())
    if info.get("module") != "smoke.main":
        fail("summary module mismatch", summary.stdout)

    vislib = ROOT / "tests" / "cases" / "rawptr_bad_unsafe.anl"
    expect_check_reject("rawptr unsafe rejection", [vislib], "E_UNSAFE_CONTEXT")
    bad_private = '''(anl 1
  (module smoke.badprivate)
  (import "lib.anl" (only hidden))
  (fn main (params) (ret u32) (effects) (return (call hidden))))
'''
    _, bpath = write_project("bad_private", bad_private, {"lib.anl": lib})
    r = run([ANLANG, "check", bpath])
    if r.returncode == 0 or not r.stderr:
        fail("private import accepted", r.stdout, r.stderr)


def test_top_level_const():
    src = """(anl 1
  (module smoke.toplevelconst)
  (const BASE u32 40)
  (const ANSWER u32 (add BASE 2))
  (const LABEL string (str.concat "ans" "wer"))
  (const FLAG bool (gt ANSWER BASE))
  (fn main (params) (ret u32) (effects io)
    (println ANSWER)
    (println FLAG)
    (println LABEL)
    (println (str.eq LABEL "answer"))
    (return (const u32 0))))
"""
    _, path = write_project("top_level_const", src)
    run_pair("top_level_const", path, b"42\ntrue\nanswer\ntrue\n", 0)
    bad = """(anl 1
  (module smoke.toplevelconst_impure)
  (fn side (params) (ret u32) (effects io)
    (println "x") (return (const u32 1)))
  (const BAD u32 (call side))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
"""
    _, bad_path = write_project("top_level_const_impure", bad)
    expect_check_reject("top-level const impure call", [bad_path],
                        "E_EFFECT_MISMATCH", "must be pure")
    cycle = """(anl 1
  (module smoke.toplevelconst_cycle)
  (const A u32 (add B 1))
  (const B u32 (add A 1))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
"""
    _, cyc_path = write_project("top_level_const_cycle", cycle)
    expect_check_reject("top-level const cycle", [cyc_path],
                        "E_UNSUPPORTED", "circular")
    unsupported = """(anl 1
  (module smoke.toplevelconst_type)
  (type struct S (field x u32))
  (const BAD S (const u32 1))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
"""
    _, type_path = write_project("top_level_const_type", unsupported)
    expect_check_reject("top-level const unsupported type", [type_path],
                        "E_UNSUPPORTED", "unsupported top-level const type")


def test_arith_edges():
    src = '''(anl 1
  (module smoke.arith)
  (type struct box (field x u32))
  (type enum opt (variant none) (variant some (field b box)))
  (fn main (params) (ret u32) (effects io)
    (println (cast wrap u32 (add.sat (const u8 200) (const u8 100))))
    (println (cast wrap u32 (sub.sat (const u8 1) (const u8 5))))
    (println (cast wrap u32 (mul.sat (const u8 20) (const u8 20))))
    (println (cast wrap u32 (mul.sat (const u16 300) (const u16 300))))
    (println (mul.sat (const u32 70000) (const u32 70000)))
    (println (mul.sat (const u64 5000000000) (const u64 5000000000)))
    (println (mul.sat (const i8 100) (const i8 100)))
    (println (mul.sat (const i32 100000) (const i32 100000)))
    (println (match (div.checked (const u32 9) (const u32 2))
      (ok v) v (err) (const u32 0)))
    (println (match (rem.checked (const i32 -7) (const i32 3))
      (ok v) v (err) (const i32 0)))
    (println (match (div.checked (const u32 7) (const u32 0))
      (ok v) (const bool true) (err) (const bool false)))
    (println (match (rem.checked (const u32 7) (const u32 0))
      (ok v) (const bool true) (err) (const bool false)))
    (println (match (div.checked (const i32 -2147483648) (const i32 -1))
      (ok v) (const bool true) (err) (const bool false)))
    (println (match (rem.checked (const i32 -2147483648) (const i32 -1))
      (ok v) (const bool true) (err) (const bool false)))
    (println (match (cast checked u8 (const u32 200))
      (ok v) (cast wrap u32 v) (err) (const u32 999)))
    (println (match (cast checked u8 (const u32 300))
      (ok v) (cast wrap u32 v) (err) (const u32 999)))
    (println (match (cast checked i8 (const i32 -129))
      (ok v) (cast wrap u32 v) (err) (const u32 999)))
    (println (match (cast checked u8 (const f64 300.0))
      (ok v) (cast wrap u32 v) (err) (const u32 999)))
    (println (match (cast checked i8 (const f64 -128.0))
      (ok v) (cast wrap u32 v) (err) (const u32 999)))
    (let nan (fdiv (const f64 0.0) (const f64 0.0)))
    (println (match (cast checked i32 nan)
      (ok v) (const bool true) (err) (const bool false)))
    (let inf (fdiv (const f64 1.0) (const f64 0.0)))
    (println (match (cast checked i32 inf)
      (ok v) (const bool true) (err) (const bool false)))
    (println (cast bits i32 (const f32 1.0)))
    (println (cast bits f32 (const i32 1065353216)))
    (println (shl (const u32 1) (const u32 31)))
    (println (shl (const u32 1) (const u32 32)))
    (println (shr (const u8 255) (const u8 8)))
    (println (shr (const i32 -8) (const i32 1)))
    (println (fadd (const f64 1.5) (const f64 2.25)))
    (let total (const u32 0))
    (for i (const u32 0) (const u32 5) (do
      (if (eq i (const u32 2)) (do (continue)) (do))
      (set total (add total i))))
    (println total)
    (let o (make opt some (field b (make box (field x (const u32 7))))))
    (println (match o (some b) (get b x) (none) (const u32 0)))
    (return (const u32 0))))
'''
    proj, path = write_project("arith_edges", src)
    expected_lines = [
        "255", "0", "255", "65535", "4294967295",
        "18446744073709551615", "127", "2147483647",
        "4", "-1", "false", "false", "false", "false",
        "200", "999", "999", "999", "4294967168", "false", "false",
        "1065353216", "1", "2147483648", "1", "255", "-4", "3.75",
        "8", "7",
    ]
    expected = ("\n".join(expected_lines) + "\n").encode()
    run_pair("arith_edges", path, expected, 0)


def test_ownership_regions_rawptr():
    src = '''(anl 1
  (module smoke.own)
  (fn main (params) (ret u32) (effects io)
    (let arr (array u32 (const u32 10) (const u32 20) (const u32 30)))
    (let got (with-slice-mut arr 0 3 s
      (with-index-mut s (const u64 1) (e)
        (do (write e (const u32 99)) (const u32 1))
        (const u32 0))))
    (let got2 (with-slice arr 0 3 s2
      (with-index s2 (const u64 1) e2 (deref e2) (const u32 0))))
    (let oob (with-slice arr 0 3 s3
      (with-index s3 (const u64 9) e3 (deref e3) (const u32 77))))
    (let x (const u32 5))
    (let y (with-borrow-mut x r
      (do (write r (add (deref r) (const u32 3))) (deref r))))
    (let h (with-borrow x b (deref b)))
    (println got)
    (println got2)
    (println oob)
    (println y)
    (println h)
    (drop arr)
    (return (const u32 0))))
'''
    proj, path = write_project("ownership_regions", src)
    run_pair("ownership_regions", path, b"1\n99\n77\n8\n8\n", 0)

    rt_slice = '''(anl 1
  (module smoke.slice_runtime)
  (fn main (params) (ret u32) (effects io)
    (let arr (array u32 (const u32 10) (const u32 20) (const u32 30)))
    (let st (const u64 1))
    (let n (const u64 2))
    (let len0 (with-slice arr st n s (len s)))
    (let v (with-slice arr st n s2
      (with-index s2 (const u64 1) r (deref r) (const u32 0))))
    (println len0)
    (println v)
    (drop arr)
    (return (const u32 0))))
'''
    _, rt_path = write_project("slice_runtime_bounds", rt_slice)
    run_pair("slice_runtime_bounds", rt_path, b"2\n30\n", 0)

    deref_noncopy = '''(anl 1
  (module smoke.deref_noncopy)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects io)
    (let s (make S (field x (const u32 3))))
    (let r (with-borrow-mut s b (deref b)))
    (println (get r x))
    (drop r)
    (return (const u32 0))))
'''
    proj, path = write_project("deref_noncopy", deref_noncopy)
    run_pair("deref_noncopy", path, b"3\n", 0)

    deref_noncopy_generic = '''(anl 1
  (module smoke.deref_noncopy_generic)
  (type struct S (field x u32) (field s string))
  (fn id (type-params (T)) (params (x T)) (ret T) (effects)
    (let local x)
    (let r (with-borrow-mut local b (deref b)))
    (return r))
  (fn main (params) (ret u32) (effects io)
    (let s (make S (field x (const u32 3)) (field s "moved")))
    (let v (call (inst id S) s))
    (println (get v x))
    (println (get v s))
    (drop v)
    (return (const u32 0))))
'''
    proj, path = write_project("deref_noncopy_generic",
                               deref_noncopy_generic)
    run_pair("deref_noncopy_generic", path, b"3\nmoved\n", 0)

    run_pair("rawptr_ops", ROOT / "tests" / "cases" / "rawptr_ops.anl",
             b"", 11)

    expect_check_reject("rawptr bad unsafe",
                        [ROOT / "tests" / "cases" / "rawptr_bad_unsafe.anl"],
                        "E_UNSAFE_CONTEXT")
    expect_check_reject("rawptr bad unsafe emit-llvm",
                        [ROOT / "tests" / "cases" / "rawptr_bad_unsafe.anl"],
                        "E_UNSAFE_CONTEXT", cmd_args=["emit-llvm"])
    expect_check_reject("generic borrow conflict",
                        [ROOT / "tests" / "cases" /
                         "generics_interp_borrow_conflict.anl"],
                        "E_LOAN_CONFLICT")
    trap = run([ANLANG, "run",
                ROOT / "tests" / "cases" / "rawptr_trap_oob.anl"])
    if trap.returncode != 1 or b"raw memory error: out-of-bounds access" not in trap.stderr:
        fail("rawptr trap oob", trap.stdout, trap.stderr)
    global NEG_COUNT
    NEG_COUNT += 1


def test_generics_fnvalues():
    cases = ROOT / "tests" / "cases"
    run_pair("fnvalues_apply", cases / "fnvalues_apply.anl", b"", 11)
    run_pair("generics_callbacks_inline",
             cases / "generics_callbacks_backend_inline.anl",
             b"10\n70000\n11\n5000000000\n", 0)
    container_expected = (cases / "generics_parity_container.stdout").read_bytes()
    run_pair("generics_parity_container",
             cases / "generics_parity_container.anl", container_expected, 0)

    expect_check_reject("duplicate trait rejected",
                        [cases / "generics_bad_trait.anl"],
                        "E_DUPLICATE_NAME")
    expect_check_reject("fnvalue export rejected",
                        [cases / "fnvalues_bad_export.anl"], "E_TYPE_INVALID")
    expect_check_reject("fnvalue bad effect",
                        [cases / "fnvalues_bad_effect.anl"], "E_EFFECT_MISMATCH")


def test_coroutines():
    lib = '''(anl 1
  (module smoke.corolib)
  (coro gen
    (params (n i64))
    (ret i64)
    (yield i64)
    (effects alloc)
    (let base (mul n (const i64 10)))
    (yield (add base (const i64 1)))
    (set base (add base (const i64 2)))
    (yield base)
    (return (add base (const i64 3)))))
'''
    main = '''(anl 1
  (module smoke.coromain)
  (import "corolib.anl" (only gen_new gen_next gen_done gen_free))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call gen_new (const i64 2)))
    (println (call gen_next h))
    (println (call gen_next h))
    (println (call gen_next h))
    (println (call gen_done h))
    (call gen_free h)
    (return (const u32 0))))
'''
    proj, path = write_project("coro_gen", main, {"corolib.anl": lib})
    run_pair("coro_gen", path, b"21\n22\n25\ntrue\n", 0)

    entry = '''(anl 1 (module smoke.coroentry)
  (coro gen (params (n i64)) (ret i64) (yield i64) (effects io alloc)
    (for i (const u32 0) (const u32 3) (do
      (let v (cast wrap i64 i))
      (if (eq i (const u32 1)) (do (continue)) (do))
      (yield (add n v))))
    (match n
      (const i64 2) (do (yield (const i64 100)))
      _ (do (let t (const i64 200)) (yield t)))
    (return (const i64 7)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call gen_new (const i64 2)))
    (while (not (call gen_done h)) (do
      (println (call gen_next h))))
    (call gen_free h)
    (return (const u32 0))))
'''
    _, path = write_project("coro_entry", entry)
    run_pair("coro_entry", path, b"2\n4\n100\n7\n", 0)
    badlib = '''(anl 1 (module smoke.corobad)
  (coro gen (params (n string)) (ret i64) (yield i64) (effects alloc)
    (return (const i64 0))))
'''
    badmain = '''(anl 1 (module smoke.corobadmain)
  (import "corolib.anl" (only gen_new gen_next gen_done gen_free))
  (fn main (params) (ret u32) (effects io alloc) (return (const u32 0))))
'''
    _, path = write_project("coro_bad_string", badmain, {"corolib.anl": badlib})
    r = run([ANLANG, "check", path])
    if r.returncode == 0 or b"i64" not in r.stderr:
        fail("coro unsupported scalar type accepted", r.stdout, r.stderr)
    global NEG_COUNT
    NEG_COUNT += 1


def test_concurrency():
    src = '''(anl 1
  (module smoke.conc)
  (fn main (params) (ret u32) (effects io alloc task)
    (let a (sync.atomic_new_u64 (const u64 0)))
    (let old (sync.atomic_add_u64 a (const u64 5) (const u32 4)))
    (let v (sync.atomic_load_u64 a (const u32 4)))
    (let freed (sync.atomic_free a))
    (let m (sync.mutex_new))
    (let l (sync.mutex_lock m))
    (let u (sync.mutex_unlock m))
    (let mf (sync.mutex_free m))
    (println old)
    (println v)
    (println freed)
    (println l)
    (println u)
    (println mf)
    (return (const u32 0))))
'''
    _, path = write_project("concurrency", src)
    run_pair("concurrency_sync", path,
             b"0\n5\ntrue\ntrue\ntrue\ntrue\n", 0)
    run_pair("thread_spawn_sync",
             ROOT / "tests" / "cases" / "thread_spawn_sync.anl",
             b"2000\n", 0)

    cases = ROOT / "tests" / "cases"
    expect_check_reject("thread bad effect", [cases / "thread_bad_effect.anl"],
                        "E_EFFECT_MISMATCH")
    expect_check_reject("sync bad order", [cases / "sync_bad_order.anl"],
                        "E_TYPE_INVALID")
    blocked = run([ANLANG, "run", cases / "sync_condvar_wouldblock.anl"])
    if (blocked.returncode != 1 or b"would block on condvar wait" not in blocked.stderr
            or blocked.stdout):
        fail("sync condvar wouldblock", blocked.stdout, blocked.stderr)
    global NEG_COUNT
    NEG_COUNT += 1


def test_abi_ffi():
    cabi = '''(anl 1
  (module smoke.cabi)
  (fn add2
    (params (a i32) (b i32)) (ret i32) (effects) (export c)
    (return (add a b)))
  (fn raw_eq
    (params (p (rawptr u8)) (n u64)) (ret i32) (effects alloc)
    (safety unsafe) (export c)
    (let h (bytes.new_from_raw p n))
    (if (eq h (const i64 0)) (do (return (const i32 -1))) (do))
    (let s (bytes.as_string h (const u64 0) n))
    (let ok (str.eq s "hello"))
    (bytes.free h)
    (if ok (do (return (const i32 1))) (do))
    (return (const i32 0))))
'''
    (_proj, path) = write_project("cabi", cabi)
    lib_path = CASES_DIR / "libsmoke_cabi.so"
    rb = run([ANLANG, "build", "--shared", path, "-o", lib_path])
    if rb.returncode != 0 or rb.stderr:
        fail("cabi shared build failed", rb.stdout, rb.stderr)
    lib = ctypes.CDLL(str(lib_path))
    lib.add2.argtypes = [ctypes.c_int32, ctypes.c_int32]
    lib.add2.restype = ctypes.c_int32
    if lib.add2(2, 40) != 42:
        fail("cabi add2 mismatch", lib.add2(2, 40))
    lib.raw_eq.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
    lib.raw_eq.restype = ctypes.c_int32
    hello = ctypes.create_string_buffer(b"hello", 5)
    world = ctypes.create_string_buffer(b"world", 5)
    if lib.raw_eq(ctypes.cast(hello, ctypes.c_void_p), 5) != 1:
        fail("cabi raw_eq hello")
    if lib.raw_eq(ctypes.cast(world, ctypes.c_void_p), 5) != 0:
        fail("cabi raw_eq world")
    if lib.raw_eq(None, 3) != -1 or lib.raw_eq(None, 0) != 0:
        fail("cabi raw_eq null handling")
    global PAIR_COUNT
    PAIR_COUNT += 1

    binding = '''(anlbind 1 (id example.c) (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "libc.so.6"))
  (functions
    (fn abs (symbol "abs") (params (x c-int)) (ret c-int)
      (effects pure) (unwind none))))
'''
    src = '''(anl 1
  (module smoke.ffi)
  (fn main (params) (ret i32) (effects io)
    (let x (const i32 -5))
    (let y (unsafe (call.extern example.c abs x)))
    (println y)
    (return y)))
'''
    proj, fpath = write_project("ffi_abs", src, {"abs.anlbind": binding})
    abi = ROOT / "examples" / "hello" / "x86_64-linux.anlabi"
    bind = proj / "abs.anlbind"
    fc = run([ANLANG, "ffi-check", abi, bind, fpath])
    if fc.returncode != 0 or b"ffi check ok: smoke.ffi" not in fc.stdout:
        fail("ffi-check failed", fc.stdout, fc.stderr)
    fr = run([ANLANG, "ffi-run", abi, bind, fpath])
    if fr.returncode != 0 or fr.stdout != b"5\n5\n":
        fail("ffi-run mismatch", fr.stdout, fr.stderr)
    ll = CASES_DIR / "ffi_abs.ll"
    fe = run([ANLANG, "ffi-emit-llvm", abi, bind, fpath, ll])
    if fe.returncode != 0:
        fail("ffi-emit-llvm failed", fe.stdout, fe.stderr)
    exe = CASES_DIR / "ffi_abs.bin"
    if not shutil.which("clang"):
        fail("clang missing for FFI native compile check")
    cc = run(["clang", "-O2", ll, "-o", exe])
    if cc.returncode != 0:
        fail("clang FFI IR failed", cc.stdout, cc.stderr)
    rn = run([exe])
    if rn.returncode != 5 or rn.stdout != b"5\n":
        fail("ffi native mismatch", rn.stdout, rn.stderr)
    PAIR_COUNT += 1

    unsafe_src = '''(anl 1
  (module smoke.ffiunsafe)
  (fn main (params) (ret i32) (effects)
    (let x (const i32 -5))
    (let y (call.extern example.c abs x))
    (return y)))
'''
    uproj, upath = write_project("ffi_unsafe", unsafe_src,
                                 {"abs.anlbind": binding})
    expect_check_reject("ffi missing unsafe", [], "E_TYPE_INVALID",
                        "requires an unsafe block",
                        cmd_args=["ffi-check", abi, uproj / "abs.anlbind",
                                  upath])

    # Native .anh metadata + consistency check (dual ABI minimal slice).
    anh_out = CASES_DIR / "cabi.anh"
    anh = run([ANLANG, "anh", "--native", path, "-o", anh_out])
    if anh.returncode != 0 or b"(abi (version 1)" not in anh_out.read_bytes():
        fail("native anh generation failed", anh.stdout, anh.stderr)
    chk = run([ANLANG, "anh", "--check", anh_out, path])
    if chk.returncode != 0 or b"anh check ok" not in chk.stdout:
        fail("anh --check failed", chk.stdout, chk.stderr)
    PAIR_COUNT += 1


def test_windows_target():
    hello = ROOT / "examples" / "hello" / "hello.anl"
    ll = CASES_DIR / "hello_win.ll"
    r = run([ANLANG, "--target", "windows", "emit-llvm", hello, ll])
    if r.returncode != 0:
        fail("windows emit-llvm failed", r.stdout, r.stderr)
    text = ll.read_text(encoding="utf-8")
    if ('target datalayout = "e-m:w-p270:32:32-p271:32:32-p272:64:64-'
            'i64:64-i128:128-f80:128-n8:16:32:64-S128"') not in text:
        fail("windows datalayout missing", text[:400])
    if 'target triple = "x86_64-pc-windows-gnu"' not in text:
        fail("windows triple missing", text[:400])

    if shutil.which("clang"):
        obj = CASES_DIR / "hello_win.o"
        c = run(["clang", "--target=x86_64-pc-windows-gnu", "-c", "-x", "ir",
                 ll, "-o", obj])
        if c.returncode != 0 or not obj.exists():
            fail("windows COFF compile failed", c.stdout, c.stderr)
        data = obj.read_bytes()
        if len(data) < 2 or struct.unpack_from("<H", data, 0)[0] != 0x8664:
            fail("windows object is not an x86-64 COFF object", obj)
    else:
        fail("clang missing; cannot verify Windows IR compiles")

    dry = run([ANLANG, "--target", "windows", "build", hello,
               "-o", CASES_DIR / "hello.exe", "--dry-run"])
    if dry.returncode != 0:
        fail("windows build dry-run failed", dry.stdout, dry.stderr)
    d = dry.stdout.decode("utf-8", "replace")
    for needle in ("--target=x86_64-pc-windows-gnu",
                   "x86_64-w64-mingw32-gcc", "-lws2_32"):
        if needle not in d:
            fail(f"windows dry-run missing {needle!r}", d)

    bad = run([ANLANG, "--target", "windows", "build", "--anl-shared",
               hello, "-o", CASES_DIR / "bad.anl.so"])
    if bad.returncode == 0 or b"requires the Linux ELF target" not in bad.stderr:
        fail("anl-shared windows target not rejected", bad.stdout, bad.stderr)
    global NEG_COUNT
    NEG_COUNT += 1

    mingw = shutil.which("x86_64-w64-mingw32-gcc")
    if mingw and (ROOT / "build-win" / "libanlangrt.a").exists():
        print("ok: windows COFF/dry-run (MinGW real cross link available; "
              "VM execution not part of this smoke)")
    else:
        note = ("skip: real Windows cross link/VM not verified on this host "
                "(missing MinGW gcc or build-win/libanlangrt.a)")
        SKIP_NOTES.append(note)
        print(note)
    global PAIR_COUNT
    PAIR_COUNT += 1


def test_trait_default_method():
    src = """(anl 1
  (module smoke.g2)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)
      (return (eq a b))))
  (impl Eq u64)
  (fn main (params) (ret u32) (effects io)
    (if (call.trait Eq eq (const u64 5) (const u64 5))
      (println "default-eq") (println "bad"))
    (return (const u32 0))))
"""
    _, path = write_project("trait_default_method", src)
    run_pair("trait_default_method", path, b"default-eq\n", 0)
    bad = """(anl 1
  (module smoke.g2b)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)
      (return (const bool true))))
  (impl Eq u64)
  (fn main (params) (ret u32) (effects)
    (let x (call.trait Eq eq (const u64 1) (const bool true)))
    (return (const u32 0))))
"""
    _, bad_path = write_project("trait_default_method_bad", bad)
    expect_check_reject("trait_default_method_bad_args", [bad_path],
                        "E_TYPE_INVALID", "conflicting Self types")


def test_gap_probes():
    expect_gap("trait_generic_method",
               "(anl 1 (module smoke.g3) "
               "(trait Eq (fn eq (type-params (T)) (params (a T)) (ret bool) "
               "(effects))) "
               "(fn main (params) (ret u32) (effects) (return (const u32 0))))",
               "E_UNSUPPORTED", "generic trait methods are not supported")
    expect_gap("trait_associated_type",
               "(anl 1 (module smoke.g4) "
               "(trait Eq (type Item u64)) "
               "(fn main (params) (ret u32) (effects) (return (const u32 0))))",
               "E_UNSUPPORTED", "trait associated items are not supported")
    expect_gap("trait_as_type",
               "(anl 1 (module smoke.g5) "
               "(trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects))) "
               "(fn f (params (x Eq)) (ret u32) (effects) (return (const u32 0))) "
               "(fn main (params) (ret u32) (effects) (return (const u32 0))))",
               "E_UNKNOWN_NAME", "unknown type Eq")
    expect_gap("fnref_regions",
               "(anl 1 (module smoke.g8) "
               "(fn id (type-params (T)) (regions r) (params (x (ref r T))) "
               "(ret (ref r T)) (effects) (return x)) "
               "(fn main (params) (ret u32) (effects) "
               "(let f (fnref (inst id u32))) (return (const u32 0))))",
               "E_UNSUPPORTED", "fnref of a function with region parameters")
    expect_gap("closure_local_fnref",
               "(anl 1 (module smoke.g9) (fn main (params) (ret u32) (effects) "
               "(let x (const u32 1)) (let f (fnref x)) "
               "(return (const u32 0))))",
               "E_TYPE_INVALID", "fnref target is not a function")
    expect_gap("u128_rejected_at_parse_check",
               "(anl 1 (module smoke.g10) (fn main (params) (ret u32) (effects) "
               "(let a (add (const u128 1) (const u128 2))) "
               "(return (cast wrap u32 a))))",
               "E_UNSUPPORTED",
               "128-bit integer types (i128/u128) are not supported",
               run_cmd="run")
    expect_gap("mutable_global_rejected",
               "(anl 1 (module smoke.g11) "
               "(var counter u32 (const u32 0)) "
               "(fn main (params) (ret u32) (effects) "
               "(return (const u32 0))))",
               "E_UNSUPPORTED",
               "mutable global declarations are not supported in AnLang 1.x")
    print(f"gap probes ok: {GAP_COUNT} documented limitations confirmed")


def main():
    verify_matrix()
    test_parser_frontend_modules()
    test_top_level_const()
    test_arith_edges()
    test_ownership_regions_rawptr()
    test_generics_fnvalues()
    test_coroutines()
    test_concurrency()
    test_abi_ffi()
    test_windows_target()
    test_trait_default_method()
    test_gap_probes()
    # Ensure no stray temp binaries are needed after success.
    shutil.rmtree(CASES_DIR, ignore_errors=True)
    print(f"language completion smoke ok: {CHECK_COUNT} matrix rows, "
          f"{PAIR_COUNT} dual-backend checks, {NEG_COUNT} negative checks, "
          f"{GAP_COUNT} gap probes, {len(SKIP_NOTES)} explicit skip notes")


if __name__ == "__main__":
    main()
