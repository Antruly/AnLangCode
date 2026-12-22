#!/usr/bin/env python3
"""BA-005 stage 7 generic associated types (GAT) specification gate.

Covers:
- docs/TRAITS_GAT.md exists, has the required design sections and required
  contract text, contains no forbidden tool/placeholder words or scratch
  paths, and every relative Markdown link resolves;
- docs/TRAITS.md records the stage 7 status line and links to the GAT design
  with the final empty-parameter diagnostic contract;
- Makefile, CI, docs/AI_TOOLING.md, scripts/check_sync.py, CHANGELOG.md and
  the byte-identical docs/STDLIB.md copies stay in sync (MCP stdlib module
  count unchanged);
- after stages 7B/7C/7D landed, the current compiler accepts declarations/
  method signatures/concrete and generic impl GAT bindings/`(const.trait ...)`
  projection targets/supertrait+GAT combinations and `.anlir`/imported GAT
  traits, while rejecting empty GAT parameter lists as `E_TYPE_INVALID`, and
  malformed non-GAT applied forms, impl binding shapes and extra-arg Core
  projections with stable `E_TYPE_INVALID` diagnostics, exit code 1 and no
  crash;
- `--json` and all CLI commands consistently reject without stdout or output
  artifacts;
- non-GAT trait and trait-free boundary programs still pass on both the
  reference interpreter and the LLVM native backend.
Prints TRAITS_GAT_SPEC_OK on success.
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
GAT_DOC = ROOT / "docs" / "TRAITS_GAT.md"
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

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-gat-spec-"))
DOC_CHECKS = 0
LINK_COUNT = 0
SYNC_CHECKS = 0
NEG_COUNT = 0
CMD_COUNT = 0
POS_COUNT = 0
SUPPORT_COUNT = 0

GAT_EMPTY_TEXT = "associated type type-params must not be empty"

REQUIRED_SECTIONS = [
    "## 1. 背景与当前状态",
    "## 2. 语法与约束",
    "## 3. 关联投影与单态化替换规则",
    "## 4. Coherence 与孤儿规则保持不变",
    "## 5. `.anh` 可选 `(traits ...)`/`(impls ...)` 契约扩展",
    "## 6. 稳定诊断与错误码表",
    "## 7. 非目标",
    "## 8. 分阶段实现计划与验收命令",
    "## 9. 风险与同步清单",
]

REQUIRED_TEXT = [
    "阶段 7",
    "BA-005",
    "(assoc type NAME (type-params (T ...)))",
    "(assoc type NAME (type-params (U ...)) TYPE)",
    "(assoc-type TRAIT ITEM SELF ARG1 ... ARGn)",
    "(Item ARG1 ... ARGn)",
    GAT_EMPTY_TEXT,
    "E_UNSUPPORTED",
    "E_TYPE_INVALID",
    "E_TYPE_MISMATCH",
    "E_TRAIT_METHOD",
    "E_IMPL_CONFLICT",
    "E_ORPHAN_IMPL",
    "E_TRAIT_BOUND",
    "E_UNKNOWN_NAME",
    "E_DUPLICATE_NAME",
    "E_EFFECT_MISMATCH",
    "coherence",
    "孤儿规则",
    "HRTB",
    "const generics",
    "trait 级类型参数",
    "specialization",
    "`.anh`",
    "(traits ...)",
    "(impls ...)",
    "逐字节不变",
    "supertrait",
    "泛型 impl",
    "默认体",
    "泛型函数",
    "make traits-gat-spec-test",
    "tests/traits_gat_spec_smoke.py",
    "TRAITS.md",
    "GENERICS.md",
    "ANL_FORMAT.md",
    "AI_TOOLING.md",
    "风险",
    "同步清单",
    "验收",
    "不修改 `src/`",
]

REQUIRED_TABLE_TEXT = [
    GAT_EMPTY_TEXT,
    "associated type Item cannot be applied to type arguments",
    "impl associated type binding must be (assoc type NAME TYPE)",
    "assoc-type must be (assoc-type TRAIT ITEM TYPE)",
    "E_UNSUPPORTED",
    "E_TYPE_INVALID",
    "E_TYPE_MISMATCH",
    "E_TRAIT_METHOD",
    "E_IMPL_CONFLICT",
    "E_ORPHAN_IMPL",
    "E_TRAIT_BOUND",
    "E_UNKNOWN_NAME",
    "E_DUPLICATE_NAME",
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
    if isinstance(source, Path):
        path.write_bytes(source.read_bytes())
    else:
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
    text = read_text(GAT_DOC)
    lower = text.lower()
    for word in FORBIDDEN_WORDS:
        if word in lower:
            fail("docs/TRAITS_GAT.md contains forbidden word", word)
    for pattern in SCRATCH_PATTERNS:
        if re.search(pattern, text):
            fail("docs/TRAITS_GAT.md contains scratch/absolute path",
                 pattern)
    for needle in ("/tmp/", "/home/", "/Users/", "scratch"):
        if needle in text:
            fail("docs/TRAITS_GAT.md contains scratch path token", needle)


def test_docs_and_sync():
    global DOC_CHECKS, SYNC_CHECKS
    if not GAT_DOC.is_file():
        fail("docs/TRAITS_GAT.md missing")
    doc = read_text(GAT_DOC)
    if len(doc) < 6000:
        fail("docs/TRAITS_GAT.md unexpectedly short", f"{len(doc)} chars")
    for heading in REQUIRED_SECTIONS:
        if heading not in doc:
            fail(f"docs/TRAITS_GAT.md missing required section {heading!r}")
    for needle in REQUIRED_TEXT:
        if needle not in doc:
            fail(f"docs/TRAITS_GAT.md missing required design text {needle!r}")
    table_rows = [ln for ln in doc.splitlines() if ln.strip().startswith("|")]
    if len(table_rows) < 15:
        fail("docs/TRAITS_GAT.md diagnostic/plan tables missing",
             f"{len(table_rows)} table rows")
    for needle in REQUIRED_TABLE_TEXT:
        if not any(needle in row for row in table_rows):
            fail("docs/TRAITS_GAT.md table missing required row text", needle)
    for marker in ("## 1.", "## 2.", "## 3.", "## 4.", "## 5.",
                   "## 6.", "## 7.", "## 8.", "## 9."):
        if marker not in doc:
            fail("docs/TRAITS_GAT.md section numbering incomplete", marker)
    check_forbidden_doc_text()
    check_doc_links(GAT_DOC)
    DOC_CHECKS += 1

    if not TRAITS_DOC.is_file():
        fail("docs/TRAITS.md missing")
    traits_doc = read_text(TRAITS_DOC)
    for needle in ("阶段 7", "docs/TRAITS_GAT.md", "TRAITS_GAT.md",
                   "make traits-gat-spec-test",
                   "tests/traits_gat_spec_smoke.py", GAT_EMPTY_TEXT):
        if needle not in traits_doc:
            fail(f"docs/TRAITS.md missing stage 7 text {needle!r}")
    if "[TRAITS_GAT.md](TRAITS_GAT.md)" not in traits_doc:
        fail("docs/TRAITS.md missing relative link to TRAITS_GAT.md")
    check_doc_links(TRAITS_DOC)
    DOC_CHECKS += 1

    ai_doc = read_text(AI_DOC)
    for needle in ("traits-gat-spec-test", "tests/traits_gat_spec_smoke.py",
                   "TRAITS_GAT.md"):
        if needle not in ai_doc:
            fail(f"docs/AI_TOOLING.md missing {needle!r}")
    makefile = read_text(MAKEFILE)
    if not re.search(r"^traits-gat-spec-test\s*:\s*all\s*$", makefile, re.M):
        fail("Makefile missing traits-gat-spec-test target")
    if "python3 tests/traits_gat_spec_smoke.py" not in makefile:
        fail("Makefile traits-gat-spec-test does not run GAT spec smoke")
    ci_text = read_text(CI)
    if "make traits-gat-spec-test" not in ci_text:
        fail(".github/workflows/ci.yml missing make traits-gat-spec-test step")
    sync_text = read_text(CHECK_SYNC)
    for needle in ("traits-gat-spec-test", "tests/traits_gat_spec_smoke.py",
                   "docs/TRAITS_GAT.md"):
        if needle not in sync_text:
            fail(f"scripts/check_sync.py missing {needle!r}")
    changelog = read_text(CHANGELOG)
    for needle in ("TRAITS_GAT.md", "traits-gat-spec-test"):
        if needle not in changelog:
            fail(f"CHANGELOG.md missing {needle!r}")
    if not STDLIB_DOC.is_file() or not SUBMODULE_STDLIB_DOC.is_file():
        fail("stdlib docs missing")
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    stdlib_text = read_text(STDLIB_DOC)
    for needle in ("TRAITS_GAT.md", "traits-gat-spec-test"):
        if needle not in stdlib_text:
            fail(f"docs/STDLIB.md missing {needle!r}")
    mods = []
    for f in sorted((ROOT / "lib" / "std").glob("*.anl")):
        m = re.search(r"\(module\s+([^\s\)]+)", read_text(f))
        if m:
            mods.append(m.group(1))
            if m.group(1) not in stdlib_text:
                fail(f"stdlib module missing from docs/STDLIB.md: {m.group(1)}")
    if "traits-gat-7d-test" not in ai_doc or \
            "tests/traits_gat_7d_smoke.py" not in ai_doc:
        fail("docs/AI_TOOLING.md missing traits-gat-7d-test reference")
    if "make traits-gat-7d-test" not in ci_text:
        fail("CI workflow missing make traits-gat-7d-test step")
    if "traits-gat-7d-test" not in makefile or \
            "tests/traits_gat_7d_smoke.py" not in makefile:
        fail("Makefile missing traits-gat-7d-test target or test script")
    if "traits-gat-7d-test" not in sync_text or \
            "tests/traits_gat_7d_smoke.py" not in sync_text:
        fail("scripts/check_sync.py missing traits-gat-7d-test checks")
    for needle in ("traits-gat-7d-test", "tests/traits_gat_7d_smoke.py",
                   "TRAITS_GAT_7D_OK"):
        if needle not in traits_doc:
            fail(f"docs/TRAITS.md missing {needle!r}")
    if "traits-gat-7d-test" not in changelog:
        fail("CHANGELOG.md missing traits-gat-7d-test reference")
    if "traits-gat-7d-test" not in stdlib_text:
        fail("docs/STDLIB.md missing traits-gat-7d-test reference")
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


def gat_cases():
    cases = [
        ("trait_gat_empty_params", "main.anl", '''(anl 1
  (module smoke.gat_empty)
  (trait Tr (assoc type Item (type-params ()))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE", GAT_EMPTY_TEXT),
        ("method_signature_applied_assoc", "main.anl", '''(anl 1
  (module smoke.gat_applied_method)
  (trait Tr (assoc type Item)
    (fn get (params (c Self)) (ret (Item u64)) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
         "associated type Item cannot be applied to type arguments"),
        ("impl_binding_gat_shape", "main.anl", '''(anl 1
  (module smoke.gat_impl_binding)
  (trait Tr (assoc type Item)
    (fn get (params (c Self)) (ret Item) (effects)))
  (impl Tr u64 (assoc type Item (type-params (T)) u64)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
         "impl associated type binding must be (assoc type NAME TYPE)"),
        ("const_trait_applied_assoc_self", "main.anl", '''(anl 1
  (module smoke.gat_const_self)
  (trait Tr (assoc type Item) (assoc const N u64 1)
    (fn get (params (c Self)) (ret u64) (effects)
      (return (const.trait (Tr (Item bool)) N))))
  (impl Tr u64 (assoc type Item u64) (assoc const N 1)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
         "associated type Item cannot be applied to type arguments"),
        ("const_trait_malformed_target", "main.anl", '''(anl 1
  (module smoke.gat_const_target)
  (trait Tr (assoc type Item) (assoc const N u64 1)
    (fn get (params (c Self)) (ret u64) (effects)
      (return (const.trait ((Tr) Self) N))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
         "const.trait target must be (TRAIT TYPE)"),
        ("core_projection_extra_args", "main.anlir", '''(anlir 1 (module smoke.gat_proj)
  (trait Tr (assoc type Item)
    (fn get (params (c u64)) (ret u64) (effects)))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u64 0))
        (let %1 (cast u64 (assoc-type Tr Item u64 u64) %0))
        (drop %1)
        (let %2 (const u32 0))
        (return %2))))))
''', "E_TYPE_INVALID", "TYPE",
         "assoc-type must be (assoc-type TRAIT ITEM TYPE)"),
        ("anlir_impl_binding_gat_shape", "main.anlir", '''(anlir 1 (module smoke.gat_core_impl)
  (trait Tr (assoc type Item)
    (fn get (params (c u64)) (ret u64) (effects)))
  (types (impl Tr u64 (assoc type Item (type-params (T)) u64)
    (fn get (params (c u64)) (ret u64) (effects)
      (blocks (block @entry (return c))))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_TYPE_INVALID", "TYPE",
         "impl associated type binding must be (assoc type NAME TYPE)"),
    ]
    paths = []
    for label, filename, source, code, rule, message in cases:
        path = write_case(label, filename, source)
        paths.append((label, path, code, rule, message))
    return paths

def expect_gat_rejection(label, path, code, rule, message):
    global NEG_COUNT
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
    if code not in ("E_UNSUPPORTED", "E_TYPE_INVALID"):
        fail(f"{label}: unexpected rejection code class", code)
    NEG_COUNT += 1


def expect_gat_json(label, path, code, rule, message):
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


def expect_gat_command_matrix(label, path, code, rule, message, artifact_stem,
                              include_parse=True):
    global CMD_COUNT
    expected_re = (r"^" + re.escape(code) + r" \[" + re.escape(rule) +
                   r"\] at \d+:\d+: " + re.escape(message) + r"$")
    commands = ("parse", "check", "run") if include_parse else ("check", "run")
    for cmd in commands:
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


def test_gat_rejections():
    cases = gat_cases()
    for label, path, code, rule, message in cases:
        expect_gat_rejection(label, path, code, rule, message)
        expect_gat_json(label, path, code, rule, message)

    by_label = {label: (path, code, rule, msg)
                for label, path, code, rule, msg in cases}
    for label in ("trait_gat_empty_params",
                  "method_signature_applied_assoc", "impl_binding_gat_shape",
                  "anlir_impl_binding_gat_shape"):
        path, code, rule, msg = by_label[label]
        expect_gat_command_matrix(label, path, code, rule, msg,
                                  "gat_neg_" + label)
    # Core type validation for an extra-argument projection happens after
    # syntax parse, so check/run/emit-llvm/build/native-run are the contract.
    path, code, rule, msg = by_label["core_projection_extra_args"]
    expect_gat_command_matrix("core_projection_extra_args", path, code, rule,
                              msg, "gat_neg_core_projection_extra_args",
                              include_parse=False)


def test_supported_gat_forms():
    global SUPPORT_COUNT
    supported = [
        ("trait_gat_single_param", "main.anl", '''(anl 1
  (module smoke.gat_single)
  (trait Tr (assoc type Item (type-params (T)))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("trait_gat_multi_param", "main.anl", '''(anl 1
  (module smoke.gat_multi)
  (trait Tr (assoc type Item (type-params (T U)))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("trait_gat_method_signature", "main.anl", '''(anl 1
  (module smoke.gat_method_sig)
  (trait Tr (assoc type Item (type-params (T)))
    (fn get (params (c Self)) (ret (Item u64)) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("trait_gat_const_trait_default", "main.anl", '''(anl 1
  (module smoke.gat_const_default)
  (trait Tr (assoc type Item (type-params (T))) (assoc const N u64 1)
    (fn get (params (c Self)) (ret u64) (effects)
      (return (const.trait (Tr (Item u64)) N))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("impl_binding_gat_trait", "main.anl", '''(anl 1
  (module smoke.gat_impl_trait)
  (trait Tr (assoc type Item (type-params (T)))
    (fn get (params (c Self)) (ret (Item u64)) (effects)))
  (impl Tr u64 (assoc type Item (type-params (T)) u64)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("anlir_trait_gat", "main.anlir", '''(anlir 1 (module smoke.gat_core_trait)
  (trait Tr (assoc type Item (type-params (T)))
    (fn get (params (c u64)) (ret u64) (effects)))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
'''),
        ("generic_impl_gat_trait", "main.anl", '''(anl 1
  (module smoke.gat_generic_impl)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr (assoc type Item (type-params (T))))
  (impl (type-params (T)) Tr (Box T)
    (assoc type Item (type-params (U)) (Box U)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("gat_with_supertrait", "main.anl", '''(anl 1
  (module smoke.gat_super)
  (trait Base (fn b (params (c Self)) (ret u64) (effects)))
  (trait Tr (assoc type Item (type-params (T)))
    (supertrait Base)
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
    ]
    for label, filename, source in supported:
        p = write_case("supported_" + label, filename, source)
        r = run([ANLANG, "check", p])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 0 or "check ok:" not in text:
            fail(f"{label}: supported GAT form rejected", text)
        SUPPORT_COUNT += 1
    imp = TMP / "supported_imported"
    imp.mkdir()
    (imp / "lib.anl").write_text('''(anl 1
  (module smoke.gat_imp_lib_supported)
  (trait Tr (assoc type Item (type-params (T)))
    (fn get (params (c Self)) (ret (Item u64)) (effects)))
  (fn helper (params) (ret u32) (effects) (return (const u32 1))))
''', encoding="utf-8")
    main_path = imp / "main.anl"
    main_path.write_text('''(anl 1
  (module smoke.gat_imp_main_supported)
  (import "lib.anl" (only helper))
  (fn main (params) (ret u32) (effects) (return (call helper))))
''', encoding="utf-8")
    r = run([ANLANG, "check", main_path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 0 or "check ok:" not in text:
        fail("imported_gat_trait: supported GAT import rejected", text)
    SUPPORT_COUNT += 1

def test_positive_boundaries():
    global POS_COUNT
    trait_free = '''(anl 1
  (module smoke.gat_boundary_generic)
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

    non_gat_trait = '''(anl 1
  (module smoke.gat_boundary_trait)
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
  (fn main (params) (ret u32) (effects io)
    (let x (call.trait (Container u64) first (const u64 5)))
    (let y (call.trait (Counted u64) count (const u64 0)))
    (println (add x y))
    (return (const u32 0))))
'''
    p = write_case("boundary_trait", "main.anl", non_gat_trait)
    check_positive_dual("boundary_non_gat_trait", p, b"9\n", 0)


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
    test_gat_rejections()
    test_supported_gat_forms()
    test_positive_boundaries()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"TRAITS_GAT_SPEC_OK: {DOC_CHECKS} doc contract checks, "
          f"{LINK_COUNT} relative links resolved, {SYNC_CHECKS} sync checks, "
          f"{NEG_COUNT} GAT rejection checks, "
          f"{CMD_COUNT} command/JSON consistency checks, "
          f"{SUPPORT_COUNT} supported GAT checks, "
          f"{POS_COUNT} dual-backend positive checks")
    print("traits gat spec smoke ok")


if __name__ == "__main__":
    main()
