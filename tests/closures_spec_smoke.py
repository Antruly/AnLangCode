#!/usr/bin/env python3
"""Closure/capture design specification and current-rejection contract gate.

Covers:
- docs/CLOSURES.md exists with the required design sections, capture syntax,
  ownership/region/own/mutability rules, effect/unsafe propagation, interaction
  rules, `.anh`/incremental-hashing contract, error-code tables and staged
  roadmap headings with per-stage gates; no forbidden words or scratch paths;
  every relative Markdown link resolves;
- docs/ANL_FORMAT.md and docs/LANGUAGE_COMPLETION.md point to the closure spec
  and its test gate while keeping the documented "no closure syntax" gap;
- Makefile, CI, docs/AI_TOOLING.md, scripts/check_sync.py, CHANGELOG.md and
  the byte-identical docs/STDLIB.md copies stay in sync; MCP stdlib module
  count matches lib/std;
- the current compiler rejects closure-like forms consistently (closure /
  lambda / fn expressions, capture expressions, closure types in .anl/.anlir
  and imports, fnref with capture lists) with stable diagnostics, exit code 1,
  no stdout program output, no artifacts and no crash, including `--json` and
  the parse/check/run/emit-llvm/build/native-run command matrix where the
  frontend reports language diagnostics;
- existing static function values, borrowed regions and aggregate function
  value boundaries still pass on the reference interpreter and the LLVM native
  backend with ASan/LSan checks.
Prints CLOSURES_SPEC_OK and `closures spec smoke ok` on success.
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
CLOSURES_DOC = ROOT / "docs" / "CLOSURES.md"
ANL_FORMAT = ROOT / "docs" / "ANL_FORMAT.md"
COMPLETION_DOC = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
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

TMP = Path(tempfile.mkdtemp(prefix="anl-closures-spec-"))
DOC_CHECKS = 0
LINK_COUNT = 0
SYNC_CHECKS = 0
NEG_COUNT = 0
CORE_NEG_COUNT = 0
CMD_COUNT = 0
POS_COUNT = 0

REQUIRED_SECTIONS = [
    "## 1. 背景与当前状态",
    "## 2. 闭包语法与类型",
    "## 3. 捕获规则与所有权",
    "## 4. 区域、生命周期与 `own` 交互",
    "## 5. 可变捕获规则",
    "## 6. 效果、unsafe 与安全边界",
    "## 7. 与现有语言特性的交互",
    "## 8. Core IR 降级、解释器与 LLVM 表示",
    "## 9. `.anh` 契约与增量/缓存哈希",
    "## 10. 错误码表与负例矩阵",
    "## 11. 分阶段实现路线图与每阶段门禁",
    "## 12. 非目标、风险与同步清单",
]

REQUIRED_ROADMAP_HEADINGS = [
    "### 阶段 0：规格与拒绝契约（已完成）",
    "### 阶段 1：前端语法、类型与捕获检查",
    "### 阶段 2：Core IR 降级与验证",
    "### 阶段 3：参考解释器执行",
    "### 阶段 4：LLVM 原生后端与双后端一致性",
    "### 阶段 5：泛型、trait 方法值、协程、FFI 与接口/哈希互操作",
    "### 阶段 6：安全、fuzz、性能与文档收敛（issue #4）",
]

REQUIRED_TEXT = [
    "没有闭包语法",
    "issue #1",
    "issue #4",
    "(closure",
    "closure-expr :=",
    "(params",
    "(ret",
    "(effects",
    "(captures",
    "(move NAME)",
    "(borrow NAME)",
    "(borrow-mut NAME)",
    "Copy",
    "(fnref NAME)",
    "(fnref (inst NAME TYPE...))",
    "call.fn",
    "call.indirect",
    "(call.fn ...)",
    "fnptr",
    "extern_fn",
    "own",
    "own.take",
    "own.drop",
    "region",
    "(ref r T)",
    "(ref-mut r T)",
    "E_REGION_ESCAPE",
    "E_LOAN_CONFLICT",
    "E_LOAN_AFTER_END",
    "E_LOAN_OUTLIVES_REGION",
    "E_LOAN_END_LIVE_REF",
    "E_LOAN_END_LIVE_REF",
    "E_INIT_READ",
    "E_UNCONSUMED_VALUE",
    "E_LINEAR_DROP",
    "E_EFFECT_MISMATCH",
    "E_UNSAFE_CONTEXT",
    "E_UNSUPPORTED",
    "E_TYPE_INVALID",
    "E_TYPE_MISMATCH",
    "E_DUPLICATE_NAME",
    "E_UNKNOWN_NAME",
    "E_FFI_ABI",
    "unknown expression form",
    "unknown type closure",
    "unknown type form",
    "unknown instruction",
    "fnref takes a function name",
    "anl_closure_",
    "capture.env",
    "closure.make",
    "call.closure",
    "closure.drop",
    "closures_codegen",
    "SHA-256",
    "`.anh`",
    "ABI 版本",
    "增量",
    "实例缓存",
    "泛型",
    "trait",
    "(method",
    "协程",
    "FFI",
    "(export c)",
    "unsafe",
    "(safety unsafe)",
    "thread.spawn",
    "CLOSURES.md",
    "ANL_FORMAT.md",
    "LANGUAGE_COMPLETION.md",
    "FUNCTION_VALUES.md",
    "TRAITS_OBJECTS.md",
    "COROUTINES.md",
    "C_FFI.md",
    "CORE_IR.md",
    "VALIDATOR.md",
    "LLVM_BACKEND.md",
    "GENERICS.md",
    "DIAGNOSTICS.md",
    "AI_TOOLING.md",
    "make closures-spec-test",
    "tests/closures_spec_smoke.py",
    "CLOSURES_SPEC_OK",
    "make closures-syntax-test",
    "make closures-core-test",
    "make closures-interp-test",
    "make closures-backend-test",
    "make closures-parity-test",
    "make closures-interop-test",
    "make closures-fuzz-test",
    "make closures-bench-test",
    "make docs-drift-test",
    "make sync-test",
    "make consistency-test",
    "不修改 `src/`",
]

REQUIRED_TABLE_TEXT = [
    "unknown expression form",
    "unknown type closure",
    "unknown type form",
    "unknown instruction",
    "fnref takes a function name",
    "non-Copy capture requires explicit",
    "cannot mutate copy capture",
    "cannot mutate shared borrow capture",
    "cannot move out of owned closure capture",
    "unknown region",
    "duplicate closure capture",
    "closure value is not Copy",
    "closure construction requires alloc",
    "call to unsafe closure requires unsafe context",
    "unconsumed closure value",
    "closure capture conflicts with active loan",
    "closure escapes captured region",
    "closure capture region does not outlive",
    "closure type is not allowed in C ABI signatures",
    "closure types are not allowed in module interfaces in this version",
    "closure types are not allowed in trait signatures in this version",
    "closure values are not supported in coroutine slots in this version",
    "unsupported closure ABI version N (expected 1)",
    "E_TYPE_INVALID",
    "E_UNKNOWN_NAME",
    "E_DUPLICATE_NAME",
    "E_TYPE_MISMATCH",
    "E_EFFECT_MISMATCH",
    "E_UNSAFE_CONTEXT",
    "E_INIT_READ",
    "E_UNCONSUMED_VALUE",
    "E_LINEAR_DROP",
    "E_LOAN_CONFLICT",
    "E_LOAN_AFTER_END",
    "E_LOAN_OUTLIVES_REGION",
    "E_REGION_ESCAPE",
    "E_UNSUPPORTED",
    "E_FFI_ABI",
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
    links = relative_links(text)
    if doc_path == CLOSURES_DOC and not links:
        fail("docs/CLOSURES.md has no relative links")
    for target in links:
        clean = unquote(target.split("#", 1)[0].split("?", 1)[0])
        if not clean:
            continue
        resolved = (doc_path.parent / clean).resolve()
        if not resolved.exists():
            fail(f"{doc_path.name}: unresolved relative link {target!r}",
                 str(resolved))
        LINK_COUNT += 1


def check_forbidden_doc_text():
    text = read_text(CLOSURES_DOC)
    lower = text.lower()
    for word in FORBIDDEN_WORDS:
        if word in lower:
            fail("docs/CLOSURES.md contains forbidden word", word)
    for pattern in SCRATCH_PATTERNS:
        if re.search(pattern, text):
            fail("docs/CLOSURES.md contains scratch/absolute path", pattern)
    for needle in ("/tmp/", "/home/", "/Users/", "scratch"):
        if needle in text:
            fail("docs/CLOSURES.md contains scratch path token", needle)


def test_docs_and_sync():
    global DOC_CHECKS, SYNC_CHECKS
    if not CLOSURES_DOC.is_file():
        fail("docs/CLOSURES.md missing")
    doc = read_text(CLOSURES_DOC)
    if len(doc) < 12000:
        fail("docs/CLOSURES.md unexpectedly short", f"{len(doc)} chars")
    for heading in REQUIRED_SECTIONS:
        if heading not in doc:
            fail(f"docs/CLOSURES.md missing required section {heading!r}")
    for heading in REQUIRED_ROADMAP_HEADINGS:
        if heading not in doc:
            fail(f"docs/CLOSURES.md missing roadmap heading {heading!r}")
    for needle in REQUIRED_TEXT:
        if needle not in doc:
            fail(f"docs/CLOSURES.md missing required design text {needle!r}")
    table_rows = [ln for ln in doc.splitlines() if ln.strip().startswith("|")]
    if len(table_rows) < 45:
        fail("docs/CLOSURES.md diagnostic/contract/plan tables missing",
             f"{len(table_rows)} table rows")
    for needle in REQUIRED_TABLE_TEXT:
        if not any(needle in row for row in table_rows):
            fail("docs/CLOSURES.md table missing required row text", needle)
    for stage in range(7):
        if f"### 阶段 {stage}：" not in doc:
            fail("docs/CLOSURES.md roadmap stage numbering incomplete",
                 f"stage {stage}")
    check_forbidden_doc_text()
    check_doc_links(CLOSURES_DOC)
    DOC_CHECKS += 1

    anl_format = read_text(ANL_FORMAT)
    for needle in ("CLOSURES.md", "closures-spec-test",
                   "closures_spec_smoke.py", "没有闭包"):
        if needle not in anl_format:
            fail(f"docs/ANL_FORMAT.md missing closure spec reference {needle!r}")
    if "[CLOSURES.md](CLOSURES.md)" not in anl_format:
        fail("docs/ANL_FORMAT.md missing relative link to CLOSURES.md")
    check_doc_links(ANL_FORMAT)
    DOC_CHECKS += 1

    completion = read_text(COMPLETION_DOC)
    for needle in ("docs/CLOSURES.md", "[CLOSURES.md](CLOSURES.md)",
                   "make closures-spec-test",
                   "tests/closures_spec_smoke.py", "没有闭包语法"):
        if needle not in completion:
            fail(f"docs/LANGUAGE_COMPLETION.md missing {needle!r}")
    check_doc_links(COMPLETION_DOC)
    DOC_CHECKS += 1

    ai_doc = read_text(AI_DOC)
    for needle in ("closures-spec-test", "tests/closures_spec_smoke.py",
                   "docs/CLOSURES.md", "CLOSURES_SPEC_OK"):
        if needle not in ai_doc:
            fail(f"docs/AI_TOOLING.md missing {needle!r}")
    makefile = read_text(MAKEFILE)
    if not re.search(r"^closures-spec-test\s*:\s*all\s*$", makefile, re.M):
        fail("Makefile missing closures-spec-test target")
    if "python3 tests/closures_spec_smoke.py" not in makefile:
        fail("Makefile closures-spec-test does not run closures spec smoke")
    ci_text = read_text(CI)
    if "make closures-spec-test" not in ci_text:
        fail(".github/workflows/ci.yml missing make closures-spec-test step")
    sync_text = read_text(CHECK_SYNC)
    for needle in ("closures-spec-test", "tests/closures_spec_smoke.py",
                   "docs/CLOSURES.md"):
        if needle not in sync_text:
            fail(f"scripts/check_sync.py missing {needle!r}")
    changelog = read_text(CHANGELOG)
    for needle in ("docs/CLOSURES.md", "closures-spec-test", "CLOSURES_SPEC_OK"):
        if needle not in changelog:
            fail(f"CHANGELOG.md missing {needle!r}")
    if not STDLIB_DOC.is_file() or not SUBMODULE_STDLIB_DOC.is_file():
        fail("stdlib docs missing")
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    stdlib_text = read_text(STDLIB_DOC)
    for needle in ("CLOSURES.md", "closures-spec-test"):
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
          f"{len(REQUIRED_ROADMAP_HEADINGS)} roadmap stages, "
          f"{len(REQUIRED_TEXT)} required design texts, "
          f"{len(REQUIRED_TABLE_TEXT)} table anchors, no forbidden words or "
          f"scratch paths")
    print(f"sync contract: Makefile/CI/AI_TOOLING/check_sync/CHANGELOG/"
          f"STDLIB/{len(mods)} stdlib modules ok")


def write_case(name, filename, source):
    d = TMP / name
    d.mkdir(parents=True, exist_ok=True)
    path = d / filename
    path.write_text(source, encoding="utf-8")
    return path


def expect_rejection(label, path, code, rule, message):
    global NEG_COUNT, CORE_NEG_COUNT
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
    if code.startswith("E_"):
        NEG_COUNT += 1
    else:
        CORE_NEG_COUNT += 1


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
    global CMD_COUNT
    cases = [
        ("closure_expr", "main.anl", '''(anl 1
  (module smoke.clos_neg_expr)
  (fn main (params) (ret u32) (effects)
    (let x (const u32 5))
    (let f (closure (params (y u32)) (ret u32) (effects)
              (captures (borrow-mut x))
              (return (add x y))))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
             "borrow-mut closure capture x can only be used with deref, "
             "write or field projection in this version"),
        ("lambda_expr", "main.anl", '''(anl 1
  (module smoke.clos_neg_lambda)
  (fn main (params) (ret u32) (effects)
    (let f (lambda (params (x u32)) (ret u32) (effects) (return x)))
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "unknown expression form"),
        ("fn_expr", "main.anl", '''(anl 1
  (module smoke.clos_neg_fn_expr)
  (fn main (params) (ret u32) (effects)
    (let f (fn (params (x u32)) (ret u32) (effects) (return x)))
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "unknown expression form"),
        ("capture_expr", "main.anl", '''(anl 1
  (module smoke.clos_neg_capture)
  (fn main (params) (ret u32) (effects)
    (let x (const u32 5))
    (let f (capture x))
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "unknown expression form"),
        ("closure_safety_expr", "main.anl", '''(anl 1
  (module smoke.clos_neg_safety)
  (fn main (params) (ret u32) (effects)
    (let f (closure (safety unsafe) (params) (ret u32) (effects) (captures)
              (return (const u32 0))))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
             "unsafe closures without captures are not supported in this "
             "version"),
        ("closure_capture_field", "main.anl", '''(anl 1
  (module smoke.clos_neg_capture_field)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects)
    (let s (make S (field x (const u32 1))))
    (let f (closure (params) (ret u32) (effects)
              (captures (move (get s x)))
              (return (const u32 0))))
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "malformed closure capture"),
        ("closure_type_param", "main.anl", '''(anl 1
  (module smoke.clos_neg_type_param)
  (fn apply (params (f (closure (regions r)
                          (params u32) (ret u32) (effects)
                          (captures (borrow-mut r (shared u32))))))
    (ret u32) (effects)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
             "cannot mutably borrow shared handle"),
        ("closure_type_return", "main.anl", '''(anl 1
  (module smoke.clos_neg_type_return)
  (fn make (params) (ret (closure (params u32) (ret u32) (effects)
                              (captures (copy u32))))
    (effects)
    (return (closure (params (x u32)) (ret u32) (effects) (captures)
              (return x))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "ANL", "return type mismatch"),
        ("closure_type_field", "main.anl", '''(anl 1
  (module smoke.clos_neg_type_field)
  (type struct Holder
    (field f (closure (params u32) (ret u32) (effects))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE", "malformed closure type"),
        ("closure_type_export", "main.anl", '''(anl 1
  (module smoke.clos_neg_type_export)
  (fn cb (params (f (closure (params u32) (ret u32) (effects)
                                (captures (copy u32)))))
    (ret u32) (effects) (export c)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
             "closure type is not allowed in C ABI signatures"),
        ("fnref_captures", "main.anl", '''(anl 1
  (module smoke.clos_neg_fnref)
  (fn add1 (params (x u32)) (ret u32) (effects)
    (return (add x (const u32 1))))
  (fn main (params) (ret u32) (effects)
    (let x (const u32 5))
    (let f (fnref add1 (captures (move x))))
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "fnref takes a function name"),
        ("core_closure_type", "main.anlir", '''(anlir 1 (module smoke.clos_neg_core_type)
  (functions
    (fn main
      (params (f (closure (params u32) (ret u32) (effects))))
      (ret u32)
      (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''', "E_TYPE_INVALID", "TYPE", "malformed closure type"),
        ("core_closure_expr", "main.anlir", '''(anlir 1 (module smoke.clos_neg_core_expr)
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (closure (params) (ret u32) (effects) (captures)))
        (return %0))))))
''', "FORMAT", "SYNTAX", "unknown instruction"),
    ]
    paths = []
    for label, filename, source, code, rule, message in cases:
        path = write_case(label, filename, source)
        paths.append((label, path, code, rule, message))
        expect_rejection(label, path, code, rule, message)

    # Imported module carrying a closure type must surface the same rejection.
    imp = TMP / "imported_closure_type"
    imp.mkdir()
    (imp / "lib.anl").write_text('''(anl 1
  (module smoke.clos_neg_imp_lib)
  (fn helper
    (params (f (closure (params u32) (ret u32) (effects))))
    (ret u32)
    (effects)
    (return (const u32 1))))
''', encoding="utf-8")
    imp_main = imp / "main.anl"
    imp_main.write_text('''(anl 1
  (module smoke.clos_neg_imp_main)
  (import "lib.anl" (only helper))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    paths.append(("imported_closure_type", imp_main, "E_TYPE_INVALID", "TYPE",
                  "malformed closure type"))
    expect_rejection("imported_closure_type", imp_main, "E_TYPE_INVALID",
                     "TYPE", "malformed closure type")

    lang_cases = [entry for entry in paths if entry[2].startswith("E_")]
    for label, path, code, rule, message in lang_cases:
        expect_json(label, path, code, rule, message)

    by_label = {label: (path, code, rule, msg)
                for label, path, code, rule, msg in paths}
    for label in ("closure_expr", "closure_type_param", "closure_type_export",
                  "fnref_captures", "imported_closure_type"):
        path, code, rule, msg = by_label[label]
        expect_command_matrix(label, path, code, rule, msg,
                              "clos_neg_" + label)

    # Core .anlir forms must also reject before emitting IR/binary artifacts.
    for label in ("core_closure_type", "core_closure_expr"):
        path, code, rule, msg = by_label[label]
        expected_re = (r"^" + re.escape(code) + r" \[" + re.escape(rule) +
                       r"\] at \d+:\d+: " + re.escape(msg) + r"$")
        ll = TMP / f"clos_neg_{label}.ll"
        r = run([ANLANG, "emit-llvm", path, ll])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or not re.match(
                expected_re, text.splitlines()[0] if text else ""):
            fail(f"{label}/emit-llvm: expected unified rejection", text)
        if ll.exists():
            fail(f"{label}/emit-llvm: wrote LLVM IR despite rejection")
        CMD_COUNT += 1
        exe = TMP / f"clos_neg_{label}.bin"
        r = run([ANLANG, "build", path, "-o", exe])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or not re.match(
                expected_re, text.splitlines()[0] if text else ""):
            fail(f"{label}/build: expected unified rejection", text)
        if exe.exists():
            fail(f"{label}/build: produced native binary despite rejection")
        CMD_COUNT += 1

    # Positive boundary: malformed (non-closure) fnref/static function diagnostics
    # remain stable and are not weakened by the closure spec.
    fnref_local = write_case("fnref_local_baseline", "main.anl", '''(anl 1
  (module smoke.clos_neg_fnref_local)
  (fn main (params) (ret u32) (effects)
    (let x (const u32 1))
    (let f (fnref x))
    (return (const u32 0))))
''')
    expect_rejection("fnref_local_baseline", fnref_local,
                     "E_TYPE_INVALID", "ANL", "fnref target is not a function")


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


def test_positive_baselines():
    fnvalue_src = '''(anl 1
  (module smoke.closures_baseline_fnvalue)
  (fn add1
    (params (x u32))
    (ret u32)
    (effects)
    (return (add x (const u32 1))))
  (fn apply
    (params (f (fn (params u32) (ret u32) (effects))) (x u32))
    (ret u32)
    (effects)
    (return (call.fn f x)))
  (fn main
    (params)
    (ret u32)
    (effects)
    (let a (call apply (fnref add1) (const u32 4)))
    (let b (call.fn (fnref add1) a))
    (return b)))
'''
    p = write_case("baseline_fnvalue", "main.anl", fnvalue_src)
    check_positive_dual("baseline_static_fnvalue_higher_order", p, b"", 6)

    region_src = '''(anl 1
  (module smoke.closures_baseline_region)
  (fn main
    (params)
    (ret u32)
    (effects io)
    (let x (const u32 7))
    (let y (with-borrow x r (deref r)))
    (let z (with-borrow-mut x m
             (do
               (write m (add (deref m) (const u32 3)))
               (deref m))))
    (println y)
    (println z)
    (return (const u32 0))))
'''
    p = write_case("baseline_region", "main.anl", region_src)
    check_positive_dual("baseline_region_borrow", p, b"7\n10\n", 0)

    boundary_src = '''(anl 1
  (module smoke.closures_baseline_boundary)
  (type struct step
    (field op (fn (params u32) (ret u32) (effects))))
  (fn inc
    (params (x u32))
    (ret u32)
    (effects)
    (return (add x (const u32 1))))
  (fn pick
    (params)
    (ret (fn (params u32) (ret u32) (effects)))
    (effects)
    (return (fnref inc)))
  (fn main
    (params)
    (ret u32)
    (effects)
    (let s (make step (field op (fnref inc))))
    (let f (call pick))
    (let a (call.fn (get s op) (const u32 1)))
    (let b (call.fn f (const u32 2)))
    (return (add a b))))
'''
    p = write_case("baseline_boundary", "main.anl", boundary_src)
    check_positive_dual("baseline_aggregate_fnvalue_boundary", p, b"", 5)

    ll1 = run([ANLANG, "emit-llvm", p])
    ll2 = run([ANLANG, "emit-llvm", p])
    if (ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0
            or ll2.stderr or not ll1.stdout or ll1.stdout != ll2.stdout):
        fail("baseline emit-llvm determinism failed", ll1.stderr, ll2.stderr)
    for forbidden in (b"(closure", b"closure.make", b"call.closure",
                      b"closures_codegen"):
        if forbidden in ll1.stdout:
            fail(f"baseline emit-llvm unexpectedly contains {forbidden!r}")


def test_implemented_closures():
    """Implemented S1 closure rejections converted to positives."""
    src = '''(anl 1
  (module smoke.closures_impl_positive)
  (type struct Holder
    (field f (closure (params u32) (ret u32) (effects)
                      (captures (copy u32)))))
  (fn main
    (params)
    (ret u32)
    (effects alloc)
    (let x (const u32 5))
    (let f (closure (params (y u32)) (ret u32) (effects) (captures x)
              (return (add x y))))
    (let h (make Holder (field f f)))
    (let r (call.fn (get h f) (const u32 7)))
    (drop h)
    (return r)))
'''
    p = write_case("closure_impl_positive", "main.anl", src)
    check_positive_dual("closure_impl_positive", p, b"", 12)
    r = run([ANLANG, "check", p])
    if r.returncode != 0 or b"check ok:" not in r.stdout:
        fail("closure impl positive check failed", r.stdout, r.stderr)


def main():
    test_docs_and_sync()
    test_rejections()
    test_implemented_closures()
    test_positive_baselines()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"CLOSURES_SPEC_OK: {DOC_CHECKS} doc contract checks, "
          f"{LINK_COUNT} relative links resolved, {SYNC_CHECKS} sync checks, "
          f"{NEG_COUNT} current rejection checks, "
          f"{CORE_NEG_COUNT} Core .anlir rejection checks, "
          f"{CMD_COUNT} command/JSON consistency checks, "
          f"{POS_COUNT} dual-backend positive checks")
    print("closures spec smoke ok")


if __name__ == "__main__":
    main()
