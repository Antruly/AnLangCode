#!/usr/bin/env python3
"""BA-005 stage 8 trait objects, dynamic dispatch and method values spec gate.

Covers:
- docs/TRAITS_OBJECTS.md exists, has the required design sections and required
  contract text, contains no forbidden tool/placeholder words or scratch
  paths, and every relative Markdown link resolves;
- docs/TRAITS.md records the stage 8 status line and links to the trait
  objects design while keeping the existing stable rejection contract;
- Makefile, CI, docs/AI_TOOLING.md, scripts/check_sync.py, CHANGELOG.md and
  the byte-identical docs/STDLIB.md copies stay in sync (MCP stdlib module
  count unchanged);
- the current compiler rejects 6+ trait-object/method-value/boundary forms
  (trait name as parameter/return/field/generic arg/constructor type/function
  type parameter, `.anlir` trait type, `(dyn Trait)` parameters/returns/fields/
  generic args/function types/imports, trait method `fnref`/`inst` forms,
  method-value expression/call forms, generic trait/generic trait method/
  trait method bounds and empty GAT parameter list boundary) with stable
  `E_UNSUPPORTED`/`E_UNKNOWN_NAME`/`E_TYPE_INVALID` diagnostics, exit code 1
  and no crash;
- `--json` and all CLI commands consistently reject without stdout or output
  artifacts;
- non-trait-object static trait and trait-free boundary programs still pass on
  both the reference interpreter and the LLVM native backend (including an
  explicit concrete wrapper callback through `fnref`/`call.fn`).
Prints TRAITS_OBJECTS_SPEC_OK on success.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
TRAITS_DOC = ROOT / "docs" / "TRAITS.md"
OBJECTS_DOC = ROOT / "docs" / "TRAITS_OBJECTS.md"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
MAKEFILE = ROOT / "Makefile"
CI = ROOT / ".github" / "workflows" / "ci.yml"
CHECK_SYNC = ROOT / "scripts" / "check_sync.py"
CHANGELOG = ROOT / "CHANGELOG.md"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"
MCP = ROOT / "mcp" / "anlang_mcp.py"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-objects-spec-"))
DOC_CHECKS = 0
LINK_COUNT = 0
SYNC_CHECKS = 0
NEG_COUNT = 0
EXTRA_NEG_COUNT = 0
CMD_COUNT = 0
POS_COUNT = 0

REQUIRED_SECTIONS = [
    "## 1. 背景与当前状态",
    "## 2. `(dyn Trait)` 表示、胖指针与 vtable 布局",
    "## 3. 对象安全规则（object safety）",
    "## 4. 方法值（method value）",
    "## 5. 单态化 vs 动态分派取舍",
    "## 6. `.anh` 契约与 ABI 版本",
    "## 7. 稳定诊断与错误码表",
    "## 8. 非目标",
    "## 9. 分阶段实现计划与验收命令",
    "## 10. 风险与同步清单",
]

REQUIRED_TEXT = [
    "阶段 8",
    "BA-005",
    "(dyn Trait)",
    "(dyn.make",
    "(call.dyn",
    "(method",
    "vtable",
    "胖指针",
    "对象安全",
    "方法值",
    "接收者绑定",
    "效果",
    "所有权",
    "单态化",
    "动态分派",
    "`.anh`",
    "ABI 版本",
    "VTABLE_ABI_VERSION",
    "E_UNSUPPORTED",
    "E_UNKNOWN_NAME",
    "E_TYPE_INVALID",
    "E_TRAIT_BOUND",
    "E_TRAIT_METHOD",
    "E_IMPL_CONFLICT",
    "E_ORPHAN_IMPL",
    "E_TYPE_MISMATCH",
    "E_EFFECT_MISMATCH",
    "E_DUPLICATE_NAME",
    "E_TRAIT_OBJECT",
    "E_FFI_ABI",
    "unknown type Eq",
    "unknown type dyn",
    "function is not visible",
    "unknown function Trait",
    "generic traits are not supported in this version",
    "generic trait methods are not supported in this version",
    "trait method bounds are not supported in this version",
    "associated type type-params must not be empty",
    "coherence",
    "孤儿规则",
    "supertrait",
    "默认体",
    "泛型 impl",
    "`.anh` 逐字节不变",
    "make traits-object-spec-test",
    "tests/traits_objects_spec_smoke.py",
    "TRAITS_OBJECTS_SPEC_OK",
    "TRAITS.md",
    "TRAITS_GAT.md",
    "FUNCTION_VALUES.md",
    "ANL_FORMAT.md",
    "TARGET_ABI.md",
    "DIAGNOSTICS.md",
    "AI_TOOLING.md",
    "风险",
    "同步清单",
    "验收命令",
    "不修改 `src/`",
]

REQUIRED_TABLE_TEXT = [
    "unknown type TR",
    "unknown type dyn",
    "function is not visible",
    "unknown function Trait",
    "unknown expression form",
    "call target must be a function name or (inst NAME TYPE...)",
    "generic traits are not supported in this version",
    "generic trait methods are not supported in this version",
    "trait method bounds are not supported in this version",
    "associated type type-params must not be empty",
    "E_UNSUPPORTED",
    "E_UNKNOWN_NAME",
    "E_TYPE_INVALID",
    "E_TRAIT_OBJECT",
    "E_TRAIT_BOUND",
    "E_TYPE_MISMATCH",
    "E_EFFECT_MISMATCH",
    "E_FFI_ABI",
    "unsupported trait object ABI version N (expected 1)",
]

FORBIDDEN_WORDS = [
    "claude",
    "anthropic",
    "chatgpt",
    "openai",
    "copilot",
    "codex",
    "gemini",
    "cursor",
    "co-authored-by",
    "gpt-4",
    "todo",
    "tbd",
    "fixme",
    "xxx",
    "待补充",
    "待定",
]

SCRATCH_PATTERNS = [
    r"(?i)\bscratch\b",
    r"(?<![\w.])/(?:tmp|home|Users|var/tmp)/",
    r"[A-Za-z]:\\",
]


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


def run(args, cwd=ROOT, timeout=120):
    return subprocess.run([str(a) for a in args], cwd=str(cwd), env=clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def write_case(name, filename, source):
    d = TMP / name
    d.mkdir(parents=True, exist_ok=True)
    path = d / filename
    path.write_text(source, encoding="utf-8")
    return path


def relative_links(text):
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"`[^`]*`", "", text)
    targets = []
    for match in re.finditer(r"\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)", text):
        target = match.group(1).strip("<>")
        if (target.startswith("http://") or target.startswith("https://") or
                target.startswith("mailto:") or target.startswith("#")):
            continue
        targets.append(target)
    return targets


def check_doc_links(doc_path):
    global LINK_COUNT
    text = read_text(doc_path)
    for target in relative_links(text):
        clean = unquote(target.split("#", 1)[0].split("?", 1)[0])
        if not clean:
            continue
        resolved = (doc_path.parent / clean).resolve()
        if not resolved.exists():
            fail(f"{doc_path.name}: unresolved relative link {target!r}",
                 str(resolved))
        LINK_COUNT += 1


def check_forbidden_doc_text():
    text = read_text(OBJECTS_DOC)
    lower = text.lower()
    for word in FORBIDDEN_WORDS:
        if word in lower:
            fail("docs/TRAITS_OBJECTS.md contains forbidden word", word)
    for pattern in SCRATCH_PATTERNS:
        if re.search(pattern, text):
            fail("docs/TRAITS_OBJECTS.md contains scratch/absolute path",
                 pattern)
    for needle in ("/tmp/", "/home/", "/Users/", "scratch"):
        if needle in text:
            fail("docs/TRAITS_OBJECTS.md contains scratch path token", needle)


def test_docs_and_sync():
    global DOC_CHECKS, SYNC_CHECKS
    if not OBJECTS_DOC.is_file():
        fail("docs/TRAITS_OBJECTS.md missing")
    doc = read_text(OBJECTS_DOC)
    if len(doc) < 8000:
        fail("docs/TRAITS_OBJECTS.md unexpectedly short", f"{len(doc)} chars")
    for heading in REQUIRED_SECTIONS:
        if heading not in doc:
            fail(f"docs/TRAITS_OBJECTS.md missing required section {heading!r}")
    for needle in REQUIRED_TEXT:
        if needle not in doc:
            fail(f"docs/TRAITS_OBJECTS.md missing required design text {needle!r}")
    table_rows = [ln for ln in doc.splitlines() if ln.strip().startswith("|")]
    if len(table_rows) < 20:
        fail("docs/TRAITS_OBJECTS.md diagnostic/plan tables missing",
             f"{len(table_rows)} table rows")
    for needle in REQUIRED_TABLE_TEXT:
        if not any(needle in row for row in table_rows):
            fail("docs/TRAITS_OBJECTS.md table missing required row text", needle)
    for marker in ("## 1.", "## 2.", "## 3.", "## 4.", "## 5.",
                   "## 6.", "## 7.", "## 8.", "## 9.", "## 10."):
        if marker not in doc:
            fail("docs/TRAITS_OBJECTS.md section numbering incomplete", marker)
    check_forbidden_doc_text()
    check_doc_links(OBJECTS_DOC)
    DOC_CHECKS += 1

    if not TRAITS_DOC.is_file():
        fail("docs/TRAITS.md missing")
    traits_doc = read_text(TRAITS_DOC)
    for needle in ("阶段 8", "docs/TRAITS_OBJECTS.md", "TRAITS_OBJECTS.md",
                   "make traits-object-spec-test",
                   "tests/traits_objects_spec_smoke.py",
                   "TRAITS_OBJECTS_SPEC_OK",
                   "associated type type-params must not be empty"):
        if needle not in traits_doc:
            fail(f"docs/TRAITS.md missing stage 8 text {needle!r}")
    if "[TRAITS_OBJECTS.md](TRAITS_OBJECTS.md)" not in traits_doc:
        fail("docs/TRAITS.md missing relative link to TRAITS_OBJECTS.md")
    check_doc_links(TRAITS_DOC)
    DOC_CHECKS += 1

    ai_doc = read_text(AI_DOC)
    for needle in ("traits-object-spec-test",
                   "tests/traits_objects_spec_smoke.py",
                   "TRAITS_OBJECTS.md"):
        if needle not in ai_doc:
            fail(f"docs/AI_TOOLING.md missing {needle!r}")
    makefile = read_text(MAKEFILE)
    if not re.search(r"^traits-object-spec-test\s*:\s*all\s*$", makefile, re.M):
        fail("Makefile missing traits-object-spec-test target")
    if "python3 tests/traits_objects_spec_smoke.py" not in makefile:
        fail("Makefile traits-object-spec-test does not run objects spec smoke")
    ci_text = read_text(CI)
    if "make traits-object-spec-test" not in ci_text:
        fail(".github/workflows/ci.yml missing make traits-object-spec-test step")
    sync_text = read_text(CHECK_SYNC)
    for needle in ("traits-object-spec-test",
                   "tests/traits_objects_spec_smoke.py",
                   "docs/TRAITS_OBJECTS.md"):
        if needle not in sync_text:
            fail(f"scripts/check_sync.py missing {needle!r}")
    changelog = read_text(CHANGELOG)
    for needle in ("TRAITS_OBJECTS.md", "traits-object-spec-test"):
        if needle not in changelog:
            fail(f"CHANGELOG.md missing {needle!r}")
    if not STDLIB_DOC.is_file() or not SUBMODULE_STDLIB_DOC.is_file():
        fail("stdlib docs missing")
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    stdlib_text = read_text(STDLIB_DOC)
    for needle in ("TRAITS_OBJECTS.md", "traits-object-spec-test"):
        if needle not in stdlib_text:
            fail(f"docs/STDLIB.md missing {needle!r}")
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
    DOC_CHECKS += 1
    SYNC_CHECKS += 1
    print(f"docs contract: {len(REQUIRED_SECTIONS)} sections, "
          f"{len(REQUIRED_TEXT)} required design texts, "
          f"{len(REQUIRED_TABLE_TEXT)} table anchors, no forbidden words or "
          f"scratch paths")
    print(f"sync contract: Makefile/CI/AI_TOOLING/check_sync/CHANGELOG/"
          f"STDLIB/{len(mods)} stdlib modules ok")


TRAIT_DECL = "(trait Tr (fn get (params (c Self)) (ret u64) (effects)))"
IMPL_DECL = ("(impl Tr u64 (fn get (params (c u64)) (ret u64) (effects) "
             "(return c)))")


def rejection_cases():
    cases = [
        ("trait_as_param", "main.anl", f'''(anl 1
  (module smoke.objects_trait_param)
  {TRAIT_DECL}
  (fn use (params (x Tr)) (ret u64) (effects) (return (const u64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown type Tr"),
        ("trait_as_return", "main.anl", f'''(anl 1
  (module smoke.objects_trait_return)
  {TRAIT_DECL}
  (fn make (params) (ret Tr) (effects) (return (const u64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown type Tr"),
        ("trait_as_field", "main.anl", f'''(anl 1
  (module smoke.objects_trait_field)
  {TRAIT_DECL}
  (type struct S (field value Tr))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown type Tr"),
        ("trait_as_generic_arg", "main.anl", f'''(anl 1
  (module smoke.objects_trait_generic)
  {TRAIT_DECL}
  (type struct Box (type-params (T)) (field value T))
  (fn use (params (b (Box Tr))) (ret u64) (effects) (return (const u64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown type Tr"),
        ("trait_as_fn_type_param", "main.anl", f'''(anl 1
  (module smoke.objects_trait_fntype)
  {TRAIT_DECL}
  (fn use (params (f (fn (params Tr) (ret u64) (effects))))
    (ret u64) (effects) (return (const u64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown type Tr"),
        ("trait_as_constructor_type", "main.anl", f'''(anl 1
  (module smoke.objects_trait_ctor)
  {TRAIT_DECL}
  (fn main (params) (ret u32) (effects)
    (let x (const Tr 0))
    (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown type Tr"),
        ("trait_as_type_core", "main.anlir", '''(anlir 1 (module smoke.objects_core_trait)
  (trait Tr (fn get (params (c Self)) (ret u64) (effects)))
  (functions
    (fn main (params (x Tr)) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNKNOWN_NAME", "NAME", "unknown type Tr"),
        ("dyn_param", "main.anl", f'''(anl 1
  (module smoke.objects_dyn_param)
  {TRAIT_DECL}
  (fn use (params (x (dyn Tr))) (ret u64) (effects)
    (return (const u64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Tr is not object-safe: method get takes Self by value"),
        ("dyn_return", "main.anl", f'''(anl 1
  (module smoke.objects_dyn_return)
  {TRAIT_DECL}
  (fn make (params) (ret (dyn Tr)) (effects) (return (const u64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Tr is not object-safe: method get takes Self by value"),
        ("dyn_field", "main.anl", f'''(anl 1
  (module smoke.objects_dyn_field)
  {TRAIT_DECL}
  (type struct S (field value (dyn Tr)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Tr is not object-safe: method get takes Self by value"),
        ("dyn_generic_arg", "main.anl", f'''(anl 1
  (module smoke.objects_dyn_generic)
  {TRAIT_DECL}
  (type struct Box (type-params (T)) (field value T))
  (fn use (params (b (Box (dyn Tr)))) (ret u64) (effects)
    (return (const u64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Tr is not object-safe: method get takes Self by value"),
        ("dyn_fn_type_param", "main.anl", f'''(anl 1
  (module smoke.objects_dyn_fntype)
  {TRAIT_DECL}
  (fn use (params (f (fn (params (dyn Tr)) (ret u64) (effects))))
    (ret u64) (effects) (return (const u64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Tr is not object-safe: method get takes Self by value"),
        ("fnref_trait_method", "main.anl", f'''(anl 1
  (module smoke.objects_fnref_method)
  {TRAIT_DECL}
  {IMPL_DECL}
  (fn main (params) (ret u32) (effects)
    (let f (fnref get))
    (return (const u32 0))))
''', "E_UNKNOWN_NAME", "ANL", "function is not visible"),
        ("fnref_inst_trait_first", "main.anl", f'''(anl 1
  (module smoke.objects_fnref_inst_trait)
  {TRAIT_DECL}
  {IMPL_DECL}
  (fn main (params) (ret u32) (effects)
    (let f (fnref (inst Tr u64 get)))
    (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown function Tr"),
        ("fnref_inst_method_first", "main.anl", f'''(anl 1
  (module smoke.objects_fnref_inst_method)
  {TRAIT_DECL}
  {IMPL_DECL}
  (fn main (params) (ret u32) (effects)
    (let f (fnref (inst get u64)))
    (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown function get"),
        ("generic_trait_decl", "main.anl", '''(anl 1
  (module smoke.objects_generic_trait)
  (trait Tr (type-params (T))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
         "generic traits are not supported in this version"),
        ("generic_trait_method", "main.anl", '''(anl 1
  (module smoke.objects_generic_method)
  (trait Tr
    (fn get (type-params (T)) (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
         "generic trait methods are not supported in this version"),
        ("trait_method_bounds", "main.anl", '''(anl 1
  (module smoke.objects_method_bounds)
  (trait Tr
    (fn get (bounds (Tr Self)) (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
         "trait method bounds are not supported in this version"),
        ("gat_boundary", "main.anl", '''(anl 1
  (module smoke.objects_gat_boundary)
  (trait Tr (assoc type Item (type-params ())))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
         "associated type type-params must not be empty"),
        ("gat_boundary_core", "main.anlir", '''(anlir 1
  (module smoke.objects_gat_boundary_core)
  (trait Tr (assoc type Item (type-params ())))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_TYPE_INVALID", "TYPE",
         "associated type type-params must not be empty"),
        ("method_expr_short", "main.anl", f'''(anl 1
  (module smoke.objects_method_expr)
  {TRAIT_DECL}
  {IMPL_DECL}
  (fn main (params) (ret u32) (effects)
    (let x (const u64 5))
    (let f (method x get))
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "unknown expression form"),
        ("method_expr_explicit", "main.anl", f'''(anl 1
  (module smoke.objects_method_expr2)
  {TRAIT_DECL}
  {IMPL_DECL}
  (fn main (params) (ret u32) (effects)
    (let x (const u64 5))
    (let f (method (Tr u64)))
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "unknown expression form"),
        ("method_call_sugar", "main.anl", f'''(anl 1
  (module smoke.objects_method_call)
  {TRAIT_DECL}
  {IMPL_DECL}
  (fn main (params) (ret u32) (effects)
    (let x (const u64 5))
    (let y (call (Tr.get x)))
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL",
         "call target must be a function name or (inst NAME TYPE...)"),
    ]
    paths = []
    for label, filename, source, code, rule, message in cases:
        path = write_case(label, filename, source)
        paths.append((label, path, code, rule, message))
    return paths


def expect_rejection(label, path, code, rule, message):
    global NEG_COUNT, EXTRA_NEG_COUNT
    r = run([ANLANG, "check", path])
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    text = out + err
    if r.returncode != 1:
        fail(f"{label}: expected exit code 1, got {r.returncode}", text)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        fail(f"{label}: no diagnostic output")
    expected_re = (r"^" + re.escape(code) + r" \[" + re.escape(rule) +
                   r"\] at \d+:\d+: " + re.escape(message) + r"$")
    if not re.match(expected_re, lines[0]):
        fail(f"{label}: unstable diagnostic",
             f"expected /{expected_re}/", "got: " + repr(lines[0]), text)
    for needle in ("Segmentation fault", "AddressSanitizer", "LeakSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:",
                   "core dumped", "defined with type", "clang"):
        if needle in text:
            fail(f"{label}: crash/backend artifact leaked: {needle!r}", text)
    if code in ("E_UNSUPPORTED", "E_UNKNOWN_NAME"):
        NEG_COUNT += 1
    elif code in ("E_TYPE_INVALID", "E_TRAIT_OBJECT"):
        EXTRA_NEG_COUNT += 1
    else:
        fail(f"{label}: unexpected rejection code class", code)


def expect_json(label, path, code, rule, message):
    global CMD_COUNT
    r = run([ANLANG, "--json", "check", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1:
        fail(f"{label}: expected JSON exit code 1, got {r.returncode}", text)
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
        out = r.stdout.decode("utf-8", "replace")
        err = r.stderr.decode("utf-8", "replace")
        text = out + err
        if r.returncode != 1:
            fail(f"{label}/{cmd}: expected exit code 1, got {r.returncode}",
                 text)
        first = text.splitlines()[0] if text.splitlines() else ""
        if not re.match(expected_re, first):
            fail(f"{label}/{cmd}: diagnostic mismatch", text)
        if cmd == "run" and out:
            fail(f"{label}/run: unexpected program stdout before rejection", out)
        CMD_COUNT += 1

    ll = TMP / f"{artifact_stem}.ll"
    r = run([ANLANG, "emit-llvm", path, ll])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or not re.match(
            expected_re, text.splitlines()[0] if text else ""):
        fail(f"{label}/emit-llvm: expected unified exit 1 rejection", text)
    if ll.exists():
        fail(f"{label}/emit-llvm: wrote LLVM IR despite rejection")
    CMD_COUNT += 1

    exe = TMP / f"{artifact_stem}.bin"
    r = run([ANLANG, "build", path, "-o", exe])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or not re.match(
            expected_re, text.splitlines()[0] if text else ""):
        fail(f"{label}/build: expected unified exit 1 rejection", text)
    if exe.exists():
        fail(f"{label}/build: produced native binary despite rejection")
    CMD_COUNT += 1

    r = run([ANLANG, "native-run", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or not re.match(
            expected_re, text.splitlines()[0] if text else ""):
        fail(f"{label}/native-run: expected unified exit 1 rejection", text)
    for needle in ("defined with type", "clang", "Segmentation fault",
                   "AddressSanitizer", "runtime error:"):
        if needle in text:
            fail(f"{label}/native-run: crash/clang artifact leaked: {needle!r}",
                 text)
    CMD_COUNT += 1


def test_rejections():
    cases = rejection_cases()

    # Imported module containing (dyn Trait) must surface the same rejection.
    imp = TMP / "imported_dyn"
    imp.mkdir()
    (imp / "lib.anl").write_text('''(anl 1
  (module smoke.objects_imp_lib)
  (trait Tr (fn get (params (c Self)) (ret u64) (effects)))
  (fn helper (params) (ret u32) (effects) (return (const u32 1))))
''', encoding="utf-8")
    main_path = imp / "main.anl"
    main_path.write_text('''(anl 1
  (module smoke.objects_imp_main)
  (import "lib.anl" (only helper))
  (fn use (params (x (dyn Tr))) (ret u64) (effects)
    (return (const u64 0)))
  (fn main (params) (ret u32) (effects) (return (call helper))))
''', encoding="utf-8")
    cases.append(("imported_dyn", main_path, "E_UNKNOWN_NAME", "NAME",
                  "unknown trait Tr"))

    for label, path, code, rule, message in cases:
        expect_rejection(label, path, code, rule, message)
        expect_json(label, path, code, rule, message)

    by_label = {label: (path, code, rule, msg)
                for label, path, code, rule, msg in cases}
    for label in ("trait_as_param", "dyn_param", "fnref_trait_method",
                  "generic_trait_decl",
                  "trait_as_type_core", "method_expr_short",
                  "imported_dyn", "gat_boundary", "gat_boundary_core"):
        path, code, rule, msg = by_label[label]
        expect_command_matrix(label, path, code, rule, msg,
                              "objects_neg_" + label)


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


def test_positive_boundaries():
    trait_free = '''(anl 1
  (module smoke.objects_boundary_generic)
  (type struct Box (type-params (T)) (field value T))
  (fn get_box (type-params (T)) (params (b (Box T))) (ret T) (effects)
    (return (get b value)))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 9))))
    (println (call (inst get_box u64) b))
    (return (const u32 0))))
'''
    p = write_case("boundary_generic", "main.anl", trait_free)
    check_positive_dual("boundary_generic_no_trait", p, b"9\n", 0)

    static_trait = '''(anl 1
  (module smoke.objects_boundary_trait)
  (trait Container
    (assoc type Item)
    (fn first (params (c Self)) (ret Item) (effects)))
  (impl Container u64
    (assoc type Item u64)
    (fn first (params (c u64)) (ret u64) (effects) (return c)))
  (trait Counted
    (assoc const N u64 3)
    (fn count (params (c Self)) (ret u64) (effects)
      (return (const.trait (Counted Self) N))))
  (impl Counted u64
    (assoc const N 4))
  (fn wrapper_first (params (c u64)) (ret u64) (effects)
    (return (call.trait (Container u64) first c)))
  (fn apply
    (params (f (fn (params u64) (ret u64) (effects))) (x u64))
    (ret u64) (effects)
    (return (call.fn f x)))
  (fn main (params) (ret u32) (effects io)
    (let x (call.trait (Container u64) first (const u64 5)))
    (let y (call.trait (Counted u64) count (const u64 0)))
    (let z (call apply (fnref wrapper_first) (const u64 6)))
    (println (add x (add y z)))
    (return (const u32 0))))
'''
    p = write_case("boundary_trait", "main.anl", static_trait)
    check_positive_dual("boundary_static_trait_wrapper", p, b"15\n", 0)

    dyn_boundary = '''(anl 1
  (module smoke.objects_boundary_dyn)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn box_u64 (params (x u64)) (ret (dyn Tr)) (effects alloc)
    (return (dyn.make Tr x)))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 8))
    (let d (call box_u64 x))
    (drop d)
    (println (const u64 8))
    (return (const u32 0))))
'''
    p = write_case("boundary_dyn", "main.anl", dyn_boundary)
    check_positive_dual("boundary_dyn_make_drop", p, b"8\n", 0)


def main():
    test_docs_and_sync()
    test_rejections()
    test_positive_boundaries()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"TRAITS_OBJECTS_SPEC_OK: {DOC_CHECKS} doc contract checks, "
          f"{LINK_COUNT} relative links resolved, {SYNC_CHECKS} sync checks, "
          f"{NEG_COUNT} E_UNSUPPORTED/E_UNKNOWN_NAME rejection checks, "
          f"{EXTRA_NEG_COUNT} strict method-value rejection checks, "
          f"{CMD_COUNT} command/JSON consistency checks, "
          f"{POS_COUNT} dual-backend positive checks")
    print("traits objects spec smoke ok")


if __name__ == "__main__":
    main()
