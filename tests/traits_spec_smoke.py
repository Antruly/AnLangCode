#!/usr/bin/env python3
"""BA-005 trait/impl contract gate (stage 2 static-dispatch slice).

Upgraded from the design-first E_UNSUPPORTED contract to the concrete stage 2
semantics without weakening any of the 22 negative diagnostic checks:

- docs/TRAITS.md has the required design sections, status update, error-code
  table with the implemented semantic diagnostics and is referenced from
  docs/LANGUAGE_COMPLETION.md;
- Makefile, CI, docs/AI_TOOLING.md and scripts/check_sync.py stay in sync;
- docs/STDLIB.md and anlang/docs/STDLIB.md stay byte-identical and the MCP
  standard-library module count matches lib/std;
- trait/impl/bounds/where inputs in .anl, .anlir and import expansion fail with
  stable semantic diagnostics (unknown trait, duplicate trait, malformed
  bounds, remaining unsupported top-level where, missing impl at
  instantiation) before the interpreter or LLVM backend runs (including
  --json and all CLI commands, no output artifacts);
- existing generics/fnvalues positive fixtures still pass on both the
  reference interpreter and the LLVM native backend.
"""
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
TRAITS_DOC = ROOT / "docs" / "TRAITS.md"
COMPLETION_DOC = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
MAKEFILE = ROOT / "Makefile"
CI = ROOT / ".github" / "workflows" / "ci.yml"
CHECK_SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"
MCP = ROOT / "mcp" / "anlang_mcp.py"
CASES = ROOT / "tests" / "cases"

CURRENT_MESSAGES = [
    "duplicate trait Eq",
    "unknown trait Eq",
    "bounds clause must list (TRAIT TYPE) obligations",
    "where clauses are not supported in this version",
]

IMPLEMENTED_CODES = [
    "E_TRAIT_BOUND",
    "E_ORPHAN_IMPL",
    "E_IMPL_CONFLICT",
    "E_TRAIT_METHOD",
]

REQUIRED_SECTIONS = [
    "## 1. 状态与范围",
    "## 2. 保留语法与当前解析现状",
    "## 3. v1 静态单态化分派语义",
    "## 4. Coherence 与孤儿规则",
    "## 5. 与泛型、函数值、区域与 FFI 的交互",
    "## 6. 解释器与 LLVM 双后端实现计划",
    "## 7. 非目标：动态分派与对象安全",
    "## 8. 错误码表",
    "## 9. 迁移路径与验收",
]

PLANNED_CODES = [
    "E_TRAIT_BOUND",
    "E_ORPHAN_IMPL",
    "E_IMPL_CONFLICT",
    "E_TRAIT_METHOD",
]

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-spec-"))
DOC_CHECKS = 0
SYNC_CHECKS = 0
NEG_COUNT = 0
CMD_COUNT = 0
POS_COUNT = 0


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)


def read_text(path):
    return Path(path).read_text(encoding="utf-8")


def clean_env():
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE",
                "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE"):
        env.pop(key, None)
    return env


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


def run(args, cwd=ROOT, timeout=120):
    return subprocess.run([str(a) for a in args], cwd=str(cwd), env=clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def write_case(name, filename, source):
    path = TMP / filename
    if isinstance(source, Path):
        path.write_bytes(source.read_bytes())
    else:
        path.write_text(source, encoding="utf-8")
    return path


def expect_diag(label, path, code, rule, message, check_position=True):
    global NEG_COUNT
    r = run([ANLANG, "check", path])
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    text = out + err
    if r.returncode == 0:
        fail(f"{label}: expected {code} rejection", text)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        fail(f"{label}: no diagnostic output")
    expected_re = (r"^" + re.escape(code) + r" \[" + re.escape(rule) +
                   r"\] at \d+:\d+: " + re.escape(message) + r"$")
    if not re.match(expected_re, lines[0]):
        fail(f"{label}: unstable diagnostic",
             f"expected /{expected_re}/", "got: " + repr(lines[0]), text)
    if check_position and not re.search(r"at \d+:\d+:", lines[0]):
        fail(f"{label}: missing source position", lines[0])
    if "defined with type" in text or "error:" in text or "clang" in text:
        fail(f"{label}: malformed backend/clang diagnostic leaked", text)
    NEG_COUNT += 1


def expect_json_diag(label, path, code, rule, message):
    global CMD_COUNT
    r = run([ANLANG, "--json", "check", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"{label}: expected JSON rejection", text)
    found = False
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("code") != code:
            fail(f"{label}: JSON code mismatch", obj)
        if obj.get("rule") != rule:
            fail(f"{label}: JSON rule mismatch", obj)
        if obj.get("message") != message:
            fail(f"{label}: JSON message mismatch", obj)
        if not isinstance(obj.get("line"), int) or not isinstance(obj.get("column"), int):
            fail(f"{label}: JSON line/column missing", obj)
        found = True
    if not found:
        fail(f"{label}: no JSON diagnostic line", text)
    CMD_COUNT += 1


def expect_command_matrix(label, path, code, rule, message, artifact_stem):
    global CMD_COUNT
    expected_re = (r"^" + re.escape(code) + r" \[" + re.escape(rule) +
                   r"\] at \d+:\d+: " + re.escape(message) + r"$")
    for cmd in ("parse", "check", "run"):
        r = run([ANLANG, cmd, path])
        out = r.stdout
        err = r.stderr.decode("utf-8", "replace")
        text = out.decode("utf-8", "replace") + err
        if r.returncode == 0:
            fail(f"{label}/{cmd}: expected rejection", text)
        first = text.splitlines()[0] if text.splitlines() else ""
        if not re.match(expected_re, first):
            fail(f"{label}/{cmd}: diagnostic mismatch", text)
        if cmd == "run" and out:
            fail(f"{label}/run: unexpected program stdout before rejection", out)
        CMD_COUNT += 1

    ll = TMP / f"{artifact_stem}.ll"
    r = run([ANLANG, "emit-llvm", path, ll])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or not re.match(expected_re,
                                          text.splitlines()[0] if text else ""):
        fail(f"{label}/emit-llvm: expected unified rejection", text)
    if ll.exists():
        fail(f"{label}/emit-llvm: wrote LLVM IR despite rejection")
    CMD_COUNT += 1

    exe = TMP / f"{artifact_stem}.bin"
    r = run([ANLANG, "build", path, "-o", exe])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or not re.match(expected_re,
                                          text.splitlines()[0] if text else ""):
        fail(f"{label}/build: expected unified rejection", text)
    if exe.exists():
        fail(f"{label}/build: produced native binary despite rejection")
    CMD_COUNT += 1

    r = run([ANLANG, "native-run", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or not re.match(expected_re,
                                          text.splitlines()[0] if text else ""):
        fail(f"{label}/native-run: expected unified rejection", text)
    if "defined with type" in text or "error:" in text:
        fail(f"{label}/native-run: malformed clang diagnostic leaked", text)
    CMD_COUNT += 1


def test_docs_and_sync():
    global DOC_CHECKS, SYNC_CHECKS
    if not TRAITS_DOC.is_file():
        fail("docs/TRAITS.md missing")
    doc = read_text(TRAITS_DOC)
    if len(doc) < 2000:
        fail("docs/TRAITS.md unexpectedly short", f"{len(doc)} chars")
    for heading in REQUIRED_SECTIONS:
        if heading not in doc:
            fail(f"docs/TRAITS.md missing required section {heading!r}")
    DOC_CHECKS += 1

    for needle in CURRENT_MESSAGES + IMPLEMENTED_CODES + [
        "E_UNSUPPORTED", "coherence", "孤儿规则", "静态单态化", "动态分派",
        "对象安全", "vtable", "泛型", "函数值", "区域", "FFI",
        "解释器", "LLVM", "src/eval/eval.c", "src/backend/llvm.c",
        "迁移路径", "make traits-spec-test", "tests/traits_spec_smoke.py",
        "make traits-test", "tests/traits_smoke.py",
        "GENERICS.md", "ANL_FORMAT.md", "FUNCTION_VALUES.md", "C_FFI.md",
        "LANGUAGE_COMPLETION.md",
    ]:
        if needle not in doc:
            fail(f"docs/TRAITS.md missing required design text {needle!r}")
    DOC_CHECKS += 1

    table_rows = [ln for ln in doc.splitlines() if ln.strip().startswith("|")]
    if len(table_rows) < 12:
        fail("docs/TRAITS.md error-code/registry tables missing",
             f"{len(table_rows)} table rows")
    for msg in CURRENT_MESSAGES:
        if not any(msg in row for row in table_rows):
            fail("docs/TRAITS.md error code table missing message row", msg)
    for code in IMPLEMENTED_CODES:
        if not any(code in row for row in table_rows):
            fail("docs/TRAITS.md error code table missing implemented code", code)
    DOC_CHECKS += 1

    completion = read_text(COMPLETION_DOC)
    for needle in ("docs/TRAITS.md", "make traits-spec-test",
                   "tests/traits_spec_smoke.py", "make traits-test",
                   "tests/traits_smoke.py"):
        if needle not in completion:
            fail(f"docs/LANGUAGE_COMPLETION.md missing {needle!r}")
    DOC_CHECKS += 1

    ai_doc = read_text(AI_DOC)
    for needle in ("traits-spec-test", "tests/traits_spec_smoke.py",
                   "traits-test", "tests/traits_smoke.py"):
        if needle not in ai_doc:
            fail(f"docs/AI_TOOLING.md missing {needle!r}")
    makefile = read_text(MAKEFILE)
    if not re.search(r"^traits-spec-test\s*:\s*all\s*$", makefile, re.M):
        fail("Makefile missing traits-spec-test target")
    if "python3 tests/traits_spec_smoke.py" not in makefile:
        fail("Makefile traits-spec-test does not run tests/traits_spec_smoke.py")
    if not re.search(r"^traits-test\s*:\s*all\s*$", makefile, re.M):
        fail("Makefile missing traits-test target")
    if "python3 tests/traits_smoke.py" not in makefile:
        fail("Makefile traits-test does not run tests/traits_smoke.py")
    ci_text = read_text(CI)
    for step in ("make traits-spec-test", "make traits-test"):
        if step not in ci_text:
            fail(f".github/workflows/ci.yml missing {step}")
    sync_text = read_text(CHECK_SYNC)
    for needle in ("traits-spec-test", "traits-test", "docs/TRAITS.md"):
        if needle not in sync_text:
            fail(f"scripts/check_sync.py missing {needle!r}")
    SYNC_CHECKS += 1

    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    stdlib_text = read_text(STDLIB_DOC)
    mods = []
    for f in sorted((ROOT / "lib" / "std").glob("*.anl")):
        m = re.search(r"\(module\s+([^\s\)]+)", read_text(f))
        if m:
            mods.append(m.group(1))
            if m.group(1) not in stdlib_text:
                fail(f"stdlib module missing from docs/STDLIB.md: {m.group(1)}")
    mcp_text = read_text(MCP)
    if f"List {len(mods)} standard library modules" not in mcp_text:
        fail(f"mcp/anlang_mcp.py stdlib module count is not {len(mods)}")
    SYNC_CHECKS += 1
    print(f"docs contract: {len(REQUIRED_SECTIONS)} sections, "
          f"{len(CURRENT_MESSAGES)} implemented message contracts, "
          f"{len(IMPLEMENTED_CODES)} implemented codes, {len(mods)} stdlib modules")
    print("sync contract: Makefile/CI/AI_TOOLING/check_sync/LANGUAGE_COMPLETION ok")


def test_negative_diagnostics():
    anl_cases = [
        ("trait_top", "trait_top.anl", '''(anl 1
  (module smoke.traits_trait)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_DUPLICATE_NAME", "NAME", "duplicate trait Eq"),
        ("impl_top", "impl_top.anl", '''(anl 1
  (module smoke.traits_impl)
  (type struct S (field x u32))
  (impl Eq S
    (fn eq (params (a S) (b S)) (ret bool) (effects)
      (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Eq"),
        ("bounds_basic", "bounds_basic.anl", '''(anl 1
  (module smoke.traits_bounds)
  (fn f (type-params (T)) (bounds (Eq T)) (params (x T)) (ret T) (effects)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Eq"),
        ("where_fn", "where_fn.anl", '''(anl 1
  (module smoke.traits_where)
  (fn f (type-params (T)) (where (Eq T)) (params (x T)) (ret T) (effects)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Eq"),
        ("where_top", "where_top.anl", '''(anl 1
  (module smoke.traits_topwhere)
  (where (Eq u64))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE", "where clauses are not supported in this version"),
        ("bounds_misplaced", "bounds_misplaced.anl", '''(anl 1
  (module smoke.traits_misplaced)
  (fn f (type-params (T)) (params (x T)) (ret T) (effects)
    (bounds (Eq T))
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
         "bounds/where must appear after type-params and before regions"),
        ("bounds_empty", "bounds_empty.anl", '''(anl 1
  (module smoke.traits_empty)
  (fn f (type-params (T)) (bounds) (params (x T)) (ret T) (effects)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
         "bounds clause must list (TRAIT TYPE) obligations"),
        ("bounds_unknown_trait", "bounds_unknown_trait.anl", '''(anl 1
  (module smoke.traits_unknown)
  (fn f (type-params (T)) (bounds (NoSuchTrait T)) (params (x T)) (ret T)
    (effects) (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait NoSuchTrait"),
        ("bounds_multiple", "bounds_multiple.anl", '''(anl 1
  (module smoke.traits_multi)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (fn f (type-params (T)) (bounds (Eq T) (Ord T)) (params (x T)) (ret T)
    (effects) (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Ord"),
        ("trait_and_bounds", "trait_and_bounds.anl", '''(anl 1
  (module smoke.traits_both)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (fn f (type-params (T)) (bounds (Eq T)) (params (x T)) (ret T) (effects)
    (return x))
  (fn main (params) (ret u32) (effects)
    (let r (call (inst f u64) (const u64 9)))
    (return (const u32 0))))
''', "E_TRAIT_BOUND", "TYPE",
         "in instance smoke.traits_both.f<u64>: no impl of trait Eq for type u64"),
    ]
    anlir_cases = [
        ("core_trait_top", "core_trait_top.anlir", '''(anlir 1 (module smoke.core_trait)
  (trait Eq (fn eq (params (a u64)) (ret bool) (effects)))
  (trait Eq (fn eq (params (a u64)) (ret bool) (effects)))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_DUPLICATE_NAME", "NAME", "duplicate trait Eq"),
        ("core_trait_types", "core_trait_types.anlir", '''(anlir 1 (module smoke.core_trait_types)
  (types
    (trait Eq (fn eq (params (a u64)) (ret bool) (effects)))
    (trait Eq (fn eq (params (a u64)) (ret bool) (effects))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_DUPLICATE_NAME", "NAME", "duplicate trait Eq"),
        ("core_impl_top", "core_impl_top.anlir", '''(anlir 1 (module smoke.core_impl)
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (const bool true))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Eq"),
        ("core_impl_types", "core_impl_types.anlir", '''(anlir 1 (module smoke.core_impl_types)
  (types (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (const bool true)))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Eq"),
        ("core_bounds", "core_bounds.anlir", '''(anlir 1 (module smoke.core_bounds)
  (functions
    (fn f (type-params (T)) (bounds (Eq T)) (params (x T)) (ret T) (effects)
      (blocks (block @entry (let %0 (copy $x)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Eq"),
        ("core_where", "core_where.anlir", '''(anlir 1 (module smoke.core_where)
  (functions
    (fn f (type-params (T)) (where (Eq T)) (params (x T)) (ret T) (effects)
      (blocks (block @entry (let %0 (copy $x)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Eq"),
        ("core_where_top", "core_where_top.anlir", '''(anlir 1 (module smoke.core_topwhere)
  (where (Eq u64))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNSUPPORTED", "TYPE",
         "where clauses are not supported in this version"),
    ]
    paths = []
    for label, filename, source, code, rule, message in anl_cases + anlir_cases:
        path = write_case(label, filename, source)
        paths.append((label, path, code, rule, message))
        expect_diag(label, path, code, rule, message)

    by_label = {label: (path, code, rule, msg)
                for label, path, code, rule, msg in paths}
    for label in ("trait_top", "bounds_basic", "core_trait_top",
                  "core_bounds", "core_impl_types", "core_where"):
        path, code, rule, msg = by_label[label]
        expect_command_matrix(label, path, code, rule, msg, "neg_" + label)
        expect_json_diag(label + "_json", path, code, rule, msg)

    # Import expansion must surface the same semantic diagnostics uniformly.
    import_lib_trait = '''(anl 1
  (module smoke.imp_trait_lib)
  (trait Eq (fn eq (params (a u64)) (ret bool) (effects)))
  (trait Eq (fn eq (params (a u64)) (ret bool) (effects)))
  (fn helper (params) (ret u32) (effects) (return (const u32 1))))
'''
    import_main = '''(anl 1
  (module smoke.imp_main)
  (import "lib_trait.anl" (only helper))
  (fn main (params) (ret u32) (effects) (return (call helper))))
'''
    lib_dir = TMP / "imp_trait"
    lib_dir.mkdir()
    write_case("imp_lib_trait", "imp_trait/lib_trait.anl", import_lib_trait)
    main_path = lib_dir / "main.anl"
    main_path.write_text(import_main, encoding="utf-8")
    expect_diag("imported_trait", main_path, "E_DUPLICATE_NAME", "NAME",
                "duplicate trait Eq")

    # Root module with an import must still reject the same semantic error.
    lib_ok = '''(anl 1
  (module smoke.imp_ok_lib)
  (fn helper (params) (ret u32) (effects) (return (const u32 1))))
'''
    root_trait = '''(anl 1
  (module smoke.imp_root_trait)
  (import "lib_ok.anl" (only helper))
  (trait Eq (fn eq (params (a u64)) (ret bool) (effects)))
  (trait Eq (fn eq (params (a u64)) (ret bool) (effects)))
  (fn main (params) (ret u32) (effects) (return (call helper))))
'''
    root_dir = TMP / "imp_root"
    root_dir.mkdir()
    (root_dir / "lib_ok.anl").write_text(lib_ok, encoding="utf-8")
    root_path = root_dir / "main.anl"
    root_path.write_text(root_trait, encoding="utf-8")
    expect_diag("root_with_import_trait", root_path, "E_DUPLICATE_NAME", "NAME",
                "duplicate trait Eq")

    # Imported modules with impl/bounds/where diagnostics.
    import_cases = [
        ("imp_lib_impl", "E_UNKNOWN_NAME", "NAME", "unknown trait Eq", '''(anl 1
  (module smoke.imp_lib_impl)
  (type struct S (field x u32))
  (impl Eq S (fn eq (params (a S) (b S)) (ret bool) (effects)
    (return (const bool true))))
  (fn helper (params) (ret u32) (effects) (return (const u32 1))))
''', '''(anl 1
  (module smoke.imp_impl_main)
  (import "lib.anl" (only helper))
  (fn main (params) (ret u32) (effects) (return (call helper))))
'''),
        ("imp_lib_bounds", "E_UNKNOWN_NAME", "NAME", "unknown trait Eq", '''(anl 1
  (module smoke.imp_lib_bounds)
  (fn helper (type-params (T)) (bounds (Eq T)) (params (x T)) (ret T)
    (effects) (return x)))
''', '''(anl 1
  (module smoke.imp_bounds_main)
  (import "lib.anl" (only helper))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("imp_lib_where", "E_UNKNOWN_NAME", "NAME", "unknown trait Eq", '''(anl 1
  (module smoke.imp_lib_where)
  (fn helper (type-params (T)) (where (Eq T)) (params (x T)) (ret T)
    (effects) (return x)))
''', '''(anl 1
  (module smoke.imp_where_main)
  (import "lib.anl" (only helper))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
    ]
    for label, code, rule, msg, lib_src, main_src in import_cases:
        d = TMP / label
        d.mkdir()
        (d / "lib.anl").write_text(lib_src, encoding="utf-8")
        m = d / "main.anl"
        m.write_text(main_src, encoding="utf-8")
        expect_diag(label, m, code, rule, msg)

    # Boundary: reserved-prefix rule remains intact for both prefixes.
    reserved = CASES / "generics_bad_reserved.anl"
    r = run([ANLANG, "check", reserved])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_DUPLICATE_NAME" not in text or "reserved prefix anl_mono_" not in text:
        fail("reserved prefix boundary changed", text)
    reserved_impl = write_case("reserved_impl", "reserved_impl.anl", '''(anl 1
  (module smoke.reserved_impl)
  (fn anl_impl_bad (params) (ret u32) (effects) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
    r = run([ANLANG, "check", reserved_impl])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_DUPLICATE_NAME" not in text or "reserved prefix anl_impl_" not in text:
        fail("reserved anl_impl_ prefix boundary changed", text)


def test_positive_corpus():
    global POS_COUNT
    src = '''(anl 1
  (module smoke.traits_boundary_generic)
  (type struct Box (type-params (T)) (field value T))
  (fn get_box (type-params (T)) (params (b (Box T))) (ret T) (effects)
    (return (get b value)))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 9))))
    (println (call (inst get_box u64) b))
    (return (const u32 0))))
'''
    boundary = write_case("boundary_generic", "boundary_generic.anl", src)
    check_positive_dual("boundary_generic_no_trait", boundary,
                        b"9\n", 0)

    fixture_specs = [
        ("generics_positive", "generics_positive.anl", None, b"", 0),
        ("generics_positive_use", "generics_positive_use.anl", None, b"", 0),
        ("generics_positive_body", "generics_positive_body.anl", None, b"", 0),
        ("generics_positive_inst_use", "generics_positive_inst_use.anl",
         None, b"", 1),
        ("generics_parity_container", "generics_parity_container.anl",
         "generics_parity_container.stdout", None, 0),
        ("generics_callbacks_backend_inline",
         "generics_callbacks_backend_inline.anl",
         None, b"10\n70000\n11\n5000000000\n", 0),
        ("generics_interp_option_pair", "generics_interp_option_pair.anl",
         "generics_interp_option_pair.stdout", None, 0),
        ("generics_interp_borrow_region", "generics_interp_borrow_region.anl",
         "generics_interp_borrow_region.stdout", None, 0),
        ("fnvalues_apply", "fnvalues_apply.anl", None, b"", 11),
        ("fnvalues_fold", "fnvalues_fold.anl", None, b"", 20),
    ]
    for label, filename, stdout_file, expected_stdout, expected_ret in fixture_specs:
        path = CASES / filename
        if not path.is_file():
            fail(f"{label}: positive fixture missing", str(path))
        if stdout_file is not None:
            expected_stdout = (CASES / stdout_file).read_bytes()
        check_positive_dual(label, path, expected_stdout, expected_ret)

    # emit-llvm stays deterministic and keeps monomorphized symbols.
    generic = CASES / "generics_callbacks_backend_inline.anl"
    ll1 = run([ANLANG, "emit-llvm", generic])
    ll2 = run([ANLANG, "emit-llvm", generic])
    if (ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0
            or ll2.stderr or not ll1.stdout or ll1.stdout != ll2.stdout):
        fail("positive emit-llvm determinism failed", ll1.stderr, ll2.stderr)
    if b"anl_mono_" not in ll1.stdout:
        fail("positive emit-llvm missing anl_mono_ instance symbols")
    for forbidden in (b"(type-params", b"(inst ", b"(call.trait"):
        if forbidden in ll1.stdout:
            fail(f"positive emit-llvm leaked {forbidden!r}")
    POS_COUNT += 1


def check_positive_dual(label, path, expected_stdout, expected_ret):
    global POS_COUNT
    r = run([ANLANG, "check", path])
    if r.returncode != 0 or b"check ok:" not in r.stdout or r.stderr:
        fail(f"{label}: check failed", r.stdout, r.stderr)

    ri = run([ANLANG, "run", path], timeout=180)
    interp_expected = expected_stdout + f"{expected_ret}\n".encode()
    if ri.returncode != 0 or ri.stdout != interp_expected or ri.stderr:
        fail(f"{label}: interpreter mismatch",
             f"rc={ri.returncode}",
             "stdout: " + repr(ri.stdout),
             "expected: " + repr(interp_expected),
             "stderr: " + ri.stderr.decode("utf-8", "replace"))
    POS_COUNT += 1

    exe = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".bin")
    rb = run([ANLANG, "build", str(path), "-o", str(exe)], timeout=180)
    if rb.returncode != 0 or rb.stderr:
        fail(f"{label}: native build failed",
             "stdout: " + repr(rb.stdout),
             "stderr: " + rb.stderr.decode("utf-8", "replace"))
    if not exe.exists():
        fail(f"{label}: native build produced no executable")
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
             "stdout: " + repr(rn.stdout),
             "expected_stdout: " + repr(expected_stdout),
             "stderr: " + repr(rn.stderr))
    POS_COUNT += 1


def main():
    test_docs_and_sync()
    test_negative_diagnostics()
    test_positive_corpus()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"TRAITS_SPEC_OK: {DOC_CHECKS} doc contract checks, "
          f"{SYNC_CHECKS} sync checks, {NEG_COUNT} negative diagnostic checks, "
          f"{CMD_COUNT} command-consistency checks, "
          f"{POS_COUNT} dual-backend positive checks")
    print("traits spec smoke ok")


if __name__ == "__main__":
    main()
