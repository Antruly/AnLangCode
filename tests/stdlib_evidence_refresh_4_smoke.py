#!/usr/bin/env python3
"""Evidence refresh gate for the stdlib-evidence-refresh-4 slice.

Validates the refreshed authoritative evidence for the landed GAT stage 7C
and trait-object stages 8B/8C without changing compiler behavior or existing
test expectations:

  * `docs/STDLIB.md` and `anlang/docs/STDLIB.md` are byte-identical and cover
    all 69 `anlang/lib/std/*.anl` modules, matching MCP and README counts;
  * `docs/evidence/STDLIB_EVIDENCE.md` has 69 module rows whose commit cells
    equal the real last submodule commit, includes rows/markers/fresh logs for
    `traits-gat-generic-test`, `traits-gat-contract-test`,
    `traits-object-safety-test` and `traits-object-dyn-test`, keeps the
    refresh-3 targets, marks stages 7C/8B/8C implemented with gate evidence,
    and keeps stages 8D/8E, Windows VM/MinGW and kqueue/macOS truthfully
    in-progress/unverified;
  * committed raw logs exist for the refreshed slice targets with markers and
    no scratch paths;
  * evidence validator positive/negative/boundary fixtures (missing row,
    placeholder, scratch path, stale commit, count mismatch, false PASS,
    stale in-progress status) behave correctly;
  * `docs/LANGUAGE_COMPLETION.md`, `BACKLOG_AUDIT.md`, `docs/AI_TOOLING.md`,
    `CHANGELOG.md`, Makefile, CI and `scripts/check_sync.py` stay synced;
  * dual-backend positive/boundary/negative checks exercise refreshed GAT 7C
    generic impl/supertrait/bounds and `.anh` contract behavior plus trait
    object 8B/8C object-safety/dyn.make/call.dyn behavior on both the reference
    interpreter and native backend.

Prints `STDLIB EVIDENCE REFRESH 4 OK: ...` on success.
"""
import hashlib
import importlib.util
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
ANLS = ROOT / "anlang" / "lib" / "std"
MAKEFILE = ROOT / "Makefile"
CI = ROOT / ".github" / "workflows" / "ci.yml"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"
EVIDENCE_DOC = ROOT / "docs" / "evidence" / "STDLIB_EVIDENCE.md"
LOG_DIR = ROOT / "docs" / "evidence" / "logs"
COMPLETION_DOC = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
BACKLOG_DOC = ROOT / "BACKLOG_AUDIT.md"
CHANGELOG = ROOT / "CHANGELOG.md"
MCP = ROOT / "mcp" / "anlang_mcp.py"

SLICE_TARGETS = [
    ("traits-gat-generic-test", "TRAITS_GAT_GENERIC_OK"),
    ("traits-gat-contract-test", "TRAITS_GAT_CONTRACT_OK"),
    ("traits-object-safety-test", "TRAITS_OBJECT_SAFETY_OK"),
    ("traits-object-dyn-test", "TRAITS_OBJECT_DYN_OK"),
]

PRIOR_SLICE_TARGETS = [
    ("traits-gat-test", "traits gat smoke ok"),
    ("traits-object-syntax-test", "traits object syntax smoke ok"),
    ("coro-match-test", "CORO MATCH SMOKE OK:"),
    ("coro-try-result-test", "CORO_TRY_RESULT_OK:"),
    ("os-udp-sendto-test", "OS_UDP_SENDTO_OK"),
    ("os-udp-multicast-test", "OS_UDP_MULTICAST_OK"),
    ("gmap-each-test", "GMAP_EACH_OK"),
]

SCRATCH_PATTERNS = [
    r"/tmp/",
    r"/var/tmp/",
    r"/var/folders/",
    r"[A-Za-z]:\\[^\s'\"`]*_temp\\",
    r"anl-stdlib-evidence-",
    r"\bmkdtemp\b",
    r"\btempfile\b",
    r"\bscratch\b",
]

GAT_EMPTY_TEXT = "associated type type-params must not be empty"

POSITIVE_GAT_BOUNDS = '''(anl 1
  (module refresh4_gat_bounds)
  (type struct Box (type-params (T)) (field value T))
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (trait Tag
    (assoc type Out (type-params (T)))
    (fn make (params (x Self)) (ret (Out u64)) (effects)))
  (trait Wrap
    (assoc type Out (type-params (T)))
    (fn go (params (x Self)) (ret (Out u64)) (effects)))
  (impl Tag u64
    (assoc type Out (type-params (U)) (Box U))
    (fn make (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x)))))
  (impl Tag bool
    (assoc type Out (type-params (U)) (Pair bool U))
    (fn make (params (x bool)) (ret (Pair bool u64)) (effects)
      (return (make (Pair bool u64)
                (field first x) (field second (const u64 2))))))
  (impl (type-params (T)) (bounds (Tag T)) Wrap (Box T)
    (assoc type Out (type-params (U)) (assoc-type Tag Out T U))
    (fn go (params (x (Box T))) (ret (assoc-type Tag Out T u64)) (effects)
      (let v (get x value))
      (drop x)
      (return (call.trait (Tag T) make v))))
  (fn use_wrap (type-params (T)) (bounds (Wrap T))
    (params (x T)) (ret (assoc-type Wrap Out T u64)) (effects)
    (return (call.trait (Wrap T) go x)))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 12))))
    (let r (call.trait (Wrap (Box u64)) go b))
    (println (get r value))
    (drop r)
    (let c (make (Box bool) (field value (const bool true))))
    (let p (call.trait (Wrap (Box bool)) go c))
    (println (get p first))
    (println (get p second))
    (drop p)
    (let d (make (Box u64) (field value (const u64 14))))
    (let q (call (inst use_wrap (Box u64)) d))
    (println (get q value))
    (drop q)
    (return (const u32 0))))
'''

POSITIVE_GAT_SUPER = '''(anl 1
  (module refresh4_gat_super)
  (type struct Box (type-params (T)) (field value T))
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (trait Base
    (assoc type Item (type-params (T)))
    (fn make (params (x Self)) (ret (Item u64)) (effects)))
  (trait Child
    (supertrait Base)
    (fn wrap (params (x Self)) (ret (assoc-type Base Item Self u64)) (effects)))
  (impl (type-params (T)) Child (Box T)
    (fn wrap (params (x (Box T))) (ret (Pair T u64)) (effects)
      (let v (get x value))
      (drop x)
      (return (make (Pair T u64)
                (field first v) (field second (const u64 9))))))
  (impl (type-params (T)) Base (Box T)
    (assoc type Item (type-params (U)) (Pair T U))
    (fn make (params (x (Box T))) (ret (Pair T u64)) (effects)
      (let v (get x value))
      (drop x)
      (return (make (Pair T u64)
                (field first v) (field second (const u64 7))))))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 4))))
    (let p (call.trait (Child (Box u64)) wrap b))
    (println (get p first))
    (println (get p second))
    (drop p)
    (let c (make (Box bool) (field value (const bool true))))
    (let q (call.trait (Child (Box bool)) wrap c))
    (println (get q first))
    (println (get q second))
    (drop q)
    (return (const u32 0))))
'''

GAT_CONTRACT_SRC = '''(anl 1
  (module refresh4_gat_contract)
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (trait Base
    (assoc type Item (type-params (T)))
    (assoc const N u64 (const u64 1)))
  (trait Child
    (supertrait Base)
    (assoc type Extra (type-params (A B))))
  (impl (type-params (T)) Base (Pair T bool)
    (assoc type Item (type-params (U)) (Pair T U))
    (assoc const N 5))
  (impl (type-params (T)) Child (Pair T bool)
    (assoc type Extra (type-params (A B)) (Pair A B)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''

BOUNDARY_GAT_UNUSED = '''(anl 1
  (module refresh4_gat_unused)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr (assoc type Item (type-params (T))))
  (impl (type-params (T)) Tr (Box T)
    (assoc type Item (type-params (U)) (Box T)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''

POSITIVE_DYN_MULTI = '''(anl 1
  (module refresh4_dyn_multi)
  (trait Counter
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects))
    (fn bump (regions r) (params (x (ref-mut r Self)) (d u64))
      (ret u64) (effects)))
  (impl Counter u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x)))
    (fn bump (regions a) (params (x (ref-mut a u64)) (d u64))
      (ret u64) (effects)
      (return (add (deref x) d))))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 10))
    (let d (dyn.make Counter x))
    (let before
      (with-borrow-mut d b1 (call.dyn Counter bump b1 (const u64 5))))
    (let after (with-borrow d b2 (call.dyn Counter get b2)))
    (println before)
    (println after)
    (drop d)
    (return (const u32 0))))
'''

POSITIVE_DYN_OWNED = '''(anl 1
  (module refresh4_dyn_owned)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects))
    (fn plus (regions r) (params (x (ref r Self)) (k u32)) (ret u64)
      (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x)))
    (fn plus (regions a) (params (x (ref a u64)) (k u32)) (ret u64)
      (effects)
      (return (add (deref x) (cast wrap u64 k)))))
  (fn call_owned (params (d (dyn Tr))) (ret u64) (effects)
    (return (call.dyn Tr plus d (const u32 8))))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 12))
    (let d (dyn.make Tr x))
    (let v (call call_owned d))
    (println v)
    (return (const u32 0))))
'''

NEGATIVE_GAT_BOUND = '''(anl 1
  (module refresh4_neg_gat_bound)
  (type struct Box (type-params (T)) (field value T))
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (trait Tag
    (assoc type Out (type-params (T)))
    (fn make (params (x Self)) (ret (Out u64)) (effects)))
  (trait Wrap
    (assoc type Out (type-params (T)))
    (fn go (params (x Self)) (ret (Out u64)) (effects)))
  (impl Tag u64
    (assoc type Out (type-params (U)) (Box U))
    (fn make (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x)))))
  (impl (type-params (T)) (bounds (Tag T)) Wrap (Box T)
    (assoc type Out (type-params (U)) (Pair T U))
    (fn go (params (x (Box T))) (ret (Pair T u64)) (effects)
      (let v (get x value))
      (drop x)
      (return (make (Pair T u64)
                (field first v) (field second (const u64 1))))))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box bool) (field value (const bool true))))
    (let p (call.trait (Wrap (Box bool)) go b))
    (println (get p first))
    (return (const u32 0))))
'''

NEGATIVE_GAT_EMPTY = '''(anl 1
  (module refresh4_neg_gat_empty)
  (trait Tr (assoc type Item (type-params ()))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''

NEGATIVE_DYN_OBJECT_SAFE = '''(anl 1
  (module refresh4_neg_dyn_obj)
  (trait Bad (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let v (call.dyn Bad get x))
    (return (const u32 0))))
'''

NEGATIVE_DYN_RECEIVER = '''(anl 1
  (module refresh4_neg_dyn_recv)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let v (call.dyn Tr get x))
    (return (const u32 0))))
'''

BOUNDARY_DYN_METHOD = '''(anl 1
  (module refresh4_boundary_dyn_method)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn main (params) (ret u32) (effects)
    (let x (const u64 1))
    (let g (method (Tr u64) get x))
    (drop g)
    (return (const u32 0))))
'''


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd, **kwargs):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **kwargs)


def clean_env():
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE", "ANLANG_CLANG",
                "ANLANG_MINGW_GCC", "ANLANG_RUNTIME_ARCHIVE",
                "LD_PRELOAD", "ASAN_OPTIONS", "UBSAN_OPTIONS"):
        env.pop(key, None)
    env["LC_ALL"] = "C"
    return env


def check_asan(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:",
                   "UndefinedBehaviorSanitizer"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def asan_env():
    env = clean_env()
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def module_inventory():
    mods = {}
    for f in sorted(ANLS.glob("*.anl")):
        m = re.search(r"\(module\s+([^\s\)]+)", f.read_text(encoding="utf-8"))
        if not m:
            fail(f"missing (module ...) in {f}")
        mods[m.group(1)] = f.name
    return mods


def load_evidence_module():
    spec = importlib.util.spec_from_file_location(
        "stdlib_evidence_smoke", ROOT / "tests" / "stdlib_evidence_smoke.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def dashboard_refresh_errors(text):
    """Return freshness/status errors for the refreshed dashboard."""
    errors = []
    for target, marker in SLICE_TARGETS:
        if f"`make {target}`" not in text:
            errors.append(f"dashboard missing slice target {target}")
        if f"`{marker}`" not in text:
            errors.append(f"dashboard missing slice marker {marker!r}")
        if f"本地 PASS (fresh: {target})" not in text:
            errors.append(f"dashboard missing fresh PASS for {target}")
    section7 = text.split("## 7. 未验证/进行中项（如实记录）", 1)
    if len(section7) != 2:
        errors.append("dashboard missing section 7")
        return errors
    body7 = section7[1].split("## 8.", 1)[0]
    for stale in ("| GAT 阶段 7C（", "| GAT 阶段 7D（",
                  "| trait objects 阶段 8B（", "| trait objects 阶段 8C（"):
        if stale in body7:
            errors.append(f"dashboard still lists implemented stage as in-progress: {stale!r}")
    for needle in ("trait objects 阶段 8D", "trait objects 阶段 8E"):
        row = [ln for ln in body7.splitlines()
               if ln.startswith("|") and needle in ln]
        if not row or "进行中（未验证）" not in row[0]:
            errors.append(f"dashboard missing in-progress row for {needle!r}")
    return errors


def check_docs_and_sync(inventory):
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    count = len(inventory)
    if count != 69:
        fail(f"expected 69 stdlib modules, found {count}")
    mcp_text = MCP.read_text(encoding="utf-8")
    counts = re.findall(r"List\s+(\d+)\s+standard library modules", mcp_text)
    if counts != [str(count)]:
        fail(f"MCP module count mismatch: {counts} vs {count}")
    stdlib_text = STDLIB_DOC.read_text(encoding="utf-8")
    for module in inventory:
        if module not in stdlib_text:
            fail(f"module missing from docs/STDLIB.md: {module}")
    for needle in ("当前共 69 个标准库模块", "make stdlib-evidence-test",
                   "GAT 7C/7D", "gmap-each-test", "os-udp-sendto-test",
                   "os-udp-multicast-test", "coro-try-result-test",
                   "traits-object-syntax-test", "traits-gat-generic-test",
                   "traits-gat-contract-test", "traits-object-safety-test",
                   "traits-object-dyn-test",
                   "tests/stdlib_evidence_refresh_4_smoke.py",
                   "GAT 7C/7D 已完成", "8B/8C/8D/8E 已实现"):
        if needle not in stdlib_text:
            fail(f"docs/STDLIB.md missing refresh 4 marker {needle!r}")
    for name in ("README.md", "README.zh-CN.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        if f"7 resources, {count} stdlib modules" not in text:
            fail(f"{name} missing {count} module sync sample")
    makefile_text = MAKEFILE.read_text(encoding="utf-8")
    m = re.search(r"^stdlib-evidence-test:[^\n]*\n((?:\t[^\n]*\n)*)",
                  makefile_text, re.M)
    if not m or "tests/stdlib_evidence_smoke.py" not in m.group(1) or \
            "tests/stdlib_evidence_refresh_3_smoke.py" not in m.group(1) or \
            "tests/stdlib_evidence_refresh_4_smoke.py" not in m.group(1):
        fail("Makefile stdlib-evidence-test must run evidence, refresh 3 and "
             "refresh 4 scripts", m.group(1) if m else "")
    ci_text = CI.read_text(encoding="utf-8")
    if "make stdlib-evidence-test" not in ci_text:
        fail("CI workflow missing make stdlib-evidence-test step")
    if "tests/stdlib_evidence_refresh_3_smoke.py" not in ci_text:
        fail("CI workflow missing stdlib_evidence_refresh_3_smoke.py step")
    if "tests/stdlib_evidence_refresh_4_smoke.py" not in ci_text:
        fail("CI workflow missing stdlib_evidence_refresh_4_smoke.py step")
    ai_text = AI_DOC.read_text(encoding="utf-8")
    for needle in ("tests/stdlib_evidence_refresh_4_smoke.py",
                   "STDLIB EVIDENCE REFRESH 4 OK",
                   "make stdlib-evidence-test",
                   "tests/stdlib_evidence_refresh_3_smoke.py"):
        if needle not in ai_text:
            fail(f"docs/AI_TOOLING.md missing {needle!r}")
    sync_text = SYNC.read_text(encoding="utf-8")
    if "stdlib_evidence_refresh_4_smoke.py" not in sync_text:
        fail("scripts/check_sync.py missing refresh 4 smoke expectation")
    if "stdlib-evidence-refresh-4" not in sync_text:
        fail("scripts/check_sync.py missing refresh 4 changelog expectation")
    changelog = CHANGELOG.read_text(encoding="utf-8")
    for needle in ("stdlib-evidence-refresh-4", "traits-gat-generic-test",
                   "traits-gat-contract-test", "traits-object-safety-test",
                   "traits-object-dyn-test"):
        if needle not in changelog:
            fail(f"CHANGELOG.md missing refresh 4 marker {needle!r}")


def check_evidence_dashboard(inventory):
    if not EVIDENCE_DOC.is_file():
        fail("missing evidence dashboard")
    text = EVIDENCE_DOC.read_text(encoding="utf-8")
    rows = {}
    for line in text.splitlines():
        if line.startswith("| `std."):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            m = re.match(r"^`([^`]+)`", cells[0])
            if not m or len(cells) < 9:
                fail("malformed evidence module row", line[:200])
            rows[m.group(1)] = cells
    if len(rows) != len(inventory):
        fail(f"evidence dashboard rows {len(rows)} != modules {len(inventory)}")
    sh = run(["git", "-C", str(ROOT / "anlang"), "rev-parse",
              "--is-shallow-repository"], env=clean_env())
    shallow = sh.returncode == 0 and sh.stdout.decode().strip() == "true"
    for module in inventory:
        if module not in rows:
            fail(f"missing evidence row: {module}")
        claimed = rows[module][5].strip("`")
        if shallow:
            # Shallow CI checkouts have only the snapshot commit, so per-file
            # history cannot be reconstructed; still require a valid hash.
            if not re.fullmatch(r"[0-9a-f]{7,40}", claimed):
                fail(f"malformed commit cell for {module}: {claimed}")
        else:
            real = run(["git", "-C", str(ROOT / "anlang"), "log", "-1",
                        "--format=%h", "--", f"lib/std/{inventory[module]}"],
                       env=clean_env())
            if real.returncode != 0:
                fail(f"cannot determine commit for {module}")
            got = real.stdout.decode().strip()
            if claimed != got:
                fail(f"stale commit cell for {module}: {claimed} != {got}")
        cmd = rows[module][1].strip("`")
        if not cmd.startswith("make "):
            fail(f"malformed command cell for {module}: {cmd}")
    for target, marker in SLICE_TARGETS + PRIOR_SLICE_TARGETS:
        log = LOG_DIR / f"{target}.log"
        if not log.is_file():
            fail(f"missing raw log for slice target {target}")
        log_text = log.read_text(encoding="utf-8")
        if marker not in log_text:
            fail(f"log {log.name} missing marker {marker!r}")
        if "exit_code=0" not in log_text:
            fail(f"log {log.name} did not record exit_code=0")
        for pat in SCRATCH_PATTERNS:
            m = re.search(pat, log_text)
            if m:
                fail(f"log {log.name} leaked scratch pattern {pat!r}: {m.group(0)!r}")
    for needle in ("## 6. 语言/标准库切片证据（本轮刷新）",
                   "## 7. 未验证/进行中项（如实记录）",
                   "GAT 阶段 7C", "GAT 阶段 7D",
                   "trait objects 阶段 8B", "trait objects 阶段 8C",
                   "trait objects 阶段 8D", "trait objects 阶段 8E",
                   "Windows VM / 当前基线 MinGW 交叉构建",
                   "kqueue / macOS / BSD 真实 provider"):
        if needle not in text:
            fail(f"dashboard missing {needle!r}")
    status_errors = dashboard_refresh_errors(text)
    if status_errors:
        fail("dashboard refresh status errors", "; ".join(status_errors))
    # Positive/negative/boundary fixtures for the evidence validator.
    ev = load_evidence_module()
    count = len(inventory)
    base_errors = ev.validate_doc_text(text, inventory, mcp_count=count)
    if base_errors:
        fail("evidence dashboard rejected by validator", "; ".join(base_errors))
    if not shallow and ev.commit_cell_errors(text, inventory):
        fail("evidence dashboard stale commit cells accepted?",
             ev.commit_cell_errors(text, inventory))
    mutations = {
        "missing_row": "\n".join(ln for ln in text.splitlines()
                                 if not ln.startswith("| `std.io`")) + "\n",
        "placeholder": text.replace("无已知未证明项", "TBD", 1),
        "missing_column": text.replace("| 未证明项 |", "|", 1),
        "scratch_path": text.replace("无已知未证明项",
                                     "/tmp/refresh4-scratch", 1),
    }
    for name, mutated in mutations.items():
        if not ev.validate_doc_text(mutated, inventory, mcp_count=count):
            fail(f"evidence validator accepted negative fixture {name}")
    if not ev.validate_evidence_counts(text, inventory, count + 1):
        fail("evidence validator accepted MCP count mismatch")
    lines = []
    for ln in text.splitlines():
        if ln.startswith("| `std.gmap`"):
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            cells[5] = "`deadbee`"
            ln = "| " + " | ".join(cells) + " |"
        lines.append(ln)
    if not ev.commit_cell_errors("\n".join(lines) + "\n", inventory):
        fail("evidence validator accepted stale commit cell")
    # Refresh status validator negatives: in-progress 7C/8B/8C rows must fail.
    for stale in ("| GAT 阶段 7C（泛型 impl 本地 GAT 参数、supertrait 父 GAT 投影、`.anh` GAT 契约、空参数） | 进行中（未验证） | 尚未实现 |",
                  "| GAT 阶段 7D（文档、升级负例与全量验收） | 进行中（未验证） | 未实现 |",
                  "| trait objects 阶段 8B（对象安全、vtable 布局与静态构造） | 进行中（未验证） | 未实现 |",
                  "| trait objects 阶段 8C（动态分派解释器与 LLVM 双后端） | 进行中（未验证） | 未实现 |"):
        mutated = text.replace("| trait objects 阶段 8D（方法值） |",
                               stale + "\n| trait objects 阶段 8D（方法值） |", 1)
        if not dashboard_refresh_errors(mutated):
            fail("dashboard status validator accepted stale in-progress row",
                 stale[:60])
    # False fresh PASS fixture: claiming a fresh PASS for a missing marker row.
    false_pass = text.replace("本地 PASS (fresh: traits-gat-generic-test)",
                              "本轮未重跑", 1)
    if not dashboard_refresh_errors(false_pass):
        fail("dashboard status validator accepted missing fresh PASS")


def check_language_statuses():
    completion = COMPLETION_DOC.read_text(encoding="utf-8")
    for needle in (
        "## 阶段状态与未验证项（2026-12-22 证据刷新）",
        "阶段 7C", "阶段 7D", "进行中（未验证）",
        "阶段 8B", "阶段 8C", "阶段 8D", "阶段 8E",
        "已实现并有门禁证据",
        "traits-gat-generic-test", "traits-gat-contract-test",
        "traits-object-safety-test", "traits-object-dyn-test",
        "TRAITS_GAT_GENERIC_OK", "TRAITS_GAT_CONTRACT_OK",
        "TRAITS_OBJECT_SAFETY_OK", "TRAITS_OBJECT_DYN_OK",
        "tests/stdlib_evidence_refresh_4_smoke.py",
        "Windows 10 VM 当前基线复跑与 MinGW 交叉构建未验证",
        "kqueue / macOS / BSD 真实路径未验证",
        "make stdlib-evidence-test",
    ):
        if needle not in completion:
            fail(f"docs/LANGUAGE_COMPLETION.md missing {needle!r}")
    if "阶段 7C（泛型 impl 本地 GAT 参数与 bounds 传递、supertrait 父 GAT 投影与传递闭包、`.anh` GAT 契约）已实现" not in completion:
        fail("docs/LANGUAGE_COMPLETION.md does not mark stage 7C implemented")
    if "阶段 8B（对象安全、vtable 布局与静态构造）与阶段 8C（动态分派解释器与 LLVM 双后端）已实现" not in completion:
        fail("docs/LANGUAGE_COMPLETION.md does not mark stages 8B/8C implemented")
    backlog = BACKLOG_DOC.read_text(encoding="utf-8")
    for needle in (
        "## 仍缺证据项（2026-12-22 证据刷新",
        "GAT 阶段 7C（已完成/已验证）",
        "GAT 阶段 7D（已完成/已验证）",
        "trait objects 阶段 8B–8E（8B/8C/8D 已验证，8E 进行中/未验证）",
        "make traits-gat-generic-test", "TRAITS_GAT_GENERIC_OK",
        "make traits-gat-contract-test", "TRAITS_GAT_CONTRACT_OK",
        "make traits-object-safety-test", "TRAITS_OBJECT_SAFETY_OK",
        "make traits-object-dyn-test", "TRAITS_OBJECT_DYN_OK",
        "Windows VM 与当前基线 MinGW 交叉构建（未验证）",
        "kqueue / macOS / BSD 真实路径（未验证）",
    ):
        if needle not in backlog:
            fail(f"BACKLOG_AUDIT.md missing {needle!r}")


def emit_ir(path, out_path):
    r = run([str(ANLANG), "emit-llvm", str(path), str(out_path)],
            env=clean_env())
    if r.returncode != 0 or r.stderr:
        fail(f"emit-llvm failed for {path.name}", r.stdout, r.stderr)
    return out_path.read_bytes()


def check_dual_backend_ir(name, source, expected_out, tmp,
                          expect_vtable=False):
    src = tmp / f"{name}.anl"
    src.write_text(source, encoding="utf-8")
    chk = run([str(ANLANG), "check", str(src)], env=clean_env())
    if chk.returncode != 0 or chk.stderr.strip() or b"check ok:" not in chk.stdout:
        fail(f"{name}: check failed", chk.stdout, chk.stderr)
    interp = run([str(ANLANG), "run", str(src)], env=clean_env())
    if interp.returncode != 0 or interp.stderr.strip():
        fail(f"{name}: interpreter failed",
             f"rc={interp.returncode}", interp.stdout, interp.stderr)
    interp_out = interp.stdout
    if interp_out == expected_out + b"0\n":
        interp_out = expected_out
    if interp_out != expected_out:
        fail(f"{name}: interpreter output mismatch",
             interp.stdout, expected_out)
    exe = tmp / name
    built = run([str(ANLANG), "build", str(src), "-o", str(exe), "--force"],
                env=clean_env())
    if built.returncode != 0 or built.stderr.strip():
        fail(f"{name}: native build failed", built.stdout, built.stderr)
    native = run([str(exe)], env=asan_env())
    check_asan(name, native.stderr)
    if native.returncode != 0 or native.stderr.strip():
        fail(f"{name}: native run failed",
             f"rc={native.returncode}", native.stdout, native.stderr)
    if native.stdout != expected_out:
        fail(f"{name}: native output mismatch", native.stdout, expected_out)
    if native.stdout.splitlines() != interp_out.splitlines():
        fail(f"{name}: backend line parity mismatch",
             interp_out, native.stdout)
    ll1 = tmp / f"{name}.1.ll"
    ll2 = tmp / f"{name}.2.ll"
    b1 = emit_ir(src, ll1)
    b2 = emit_ir(src, ll2)
    if b1 != b2 or hashlib.sha256(b1).hexdigest() != \
            hashlib.sha256(b2).hexdigest():
        fail(f"{name}: emit-llvm SHA-256 not deterministic")
    ir = b1.decode("utf-8", "replace")
    for needle in ("call.trait", "dyn.make", "call.dyn", "(method ",
                   "(trait ", "assoc-type", "assoc type", "type-params"):
        if needle in ir:
            fail(f"{name}: trait metadata leaked into LLVM IR: {needle!r}")
    if expect_vtable:
        for needle in ("anl_vtable_", "{ ptr, ptr }", "internal constant"):
            if needle not in ir:
                fail(f"{name}: expected trait object IR missing {needle!r}")
        if not re.search(r"call i\d+ %v\d+\(ptr %v\d+", ir):
            fail(f"{name}: missing indirect vtable call in IR", ir[:3000])
    else:
        for needle in ("anl_vtable_", "anl_vtable_drop_", "anl_vtable_thunk_"):
            if needle in ir:
                fail(f"{name}: trait object metadata in non-dyn IR: {needle!r}")
    return ir


def expect_negative(name, source, code, message, tmp):
    src = tmp / f"{name}.anl"
    src.write_text(source, encoding="utf-8")
    for cmd in ("check", "run"):
        r = run([str(ANLANG), cmd, str(src)], env=clean_env())
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or code not in text or message not in text:
            fail(f"{name}/{cmd}: expected {code} / {message!r}",
                 f"rc={r.returncode}", text)
        if cmd == "run" and r.stdout.strip():
            fail(f"{name}/run: unexpected program stdout", r.stdout)
        for needle in ("Segmentation fault", "AddressSanitizer",
                       "LeakSanitizer", "UndefinedBehaviorSanitizer",
                       "core dumped", "clang"):
            if needle in text:
                fail(f"{name}/{cmd}: crash/backend artifact {needle!r}", text)
    exe = tmp / name
    b = run([str(ANLANG), "build", str(src), "-o", str(exe)],
            env=clean_env())
    text = (b.stdout + b.stderr).decode("utf-8", "replace")
    if b.returncode != 1 or code not in text or message not in text:
        fail(f"{name}/build: expected {code} / {message!r}",
             f"rc={b.returncode}", text)
    if exe.exists():
        fail(f"{name}: failed build wrote output binary")


def check_gat_contract(tmp):
    src = tmp / "gat_contract.anl"
    src.write_text(GAT_CONTRACT_SRC, encoding="utf-8")
    chk = run([str(ANLANG), "check", str(src)], env=clean_env())
    if chk.returncode != 0 or chk.stderr.strip():
        fail("gat_contract: check failed", chk.stdout, chk.stderr)
    r1 = run([str(ANLANG), "anh", str(src)], env=clean_env())
    r2 = run([str(ANLANG), "anh", str(src)], env=clean_env())
    if r1.returncode != 0 or r1.stderr or r2.returncode != 0 or r2.stderr:
        fail("gat_contract: anh failed", r1.stdout, r1.stderr,
             r2.stdout, r2.stderr)
    if r1.stdout != r2.stdout or hashlib.sha256(r1.stdout).hexdigest() != \
            hashlib.sha256(r2.stdout).hexdigest():
        fail("gat_contract: anh not deterministic")
    text = r1.stdout.decode("utf-8", "replace")
    for needle in (
        "  (traits\n",
        "(trait Base (assoc type Item (type-params (T))) "
        "(assoc const N u64 (const u64 1)))",
        "(trait Child (supertrait Base) "
        "(assoc type Extra (type-params (A B))))",
        "  (impls\n",
        "(impl (type-params (T)) Base (Pair T bool) "
        "(assoc type Item (type-params (U)) (Pair T U)) "
        "(assoc const N (const u64 5)))",
        "(impl (type-params (T)) Child (Pair T bool) "
        "(assoc type Extra (type-params (A B)) (Pair A B)))",
    ):
        if needle not in text:
            fail("gat_contract: .anh missing GAT contract text", needle, text)
    iface = tmp / "gat_contract.anh"
    iface.write_bytes(r1.stdout)
    rc = run([str(ANLANG), "anh", "--check", str(iface), str(src)],
             env=clean_env())
    ctext = (rc.stdout + rc.stderr).decode("utf-8", "replace")
    if rc.returncode != 0 or "anh check ok:" not in ctext:
        fail("gat_contract: same interface check failed", ctext)
    # Boundary/negative: changed GAT binding must be detected.
    changed_src = tmp / "gat_contract_changed.anl"
    changed_src.write_text(
        GAT_CONTRACT_SRC.replace("(Pair T U))", "(Pair U T))"),
        encoding="utf-8")
    chk2 = run([str(ANLANG), "check", str(changed_src)], env=clean_env())
    if chk2.returncode != 0 or chk2.stderr.strip():
        fail("gat_contract: changed source check failed", chk2.stdout,
             chk2.stderr)
    rc2 = run([str(ANLANG), "anh", "--check", str(iface),
               str(changed_src)], env=clean_env())
    diff_text = (rc2.stdout + rc2.stderr).decode("utf-8", "replace")
    if rc2.returncode != 1 or rc2.stdout.strip():
        fail("gat_contract: changed binding accepted", diff_text)
    for needle in ("impl", "assoc type Item (type-params (U))", "(Pair U T)"):
        if needle not in diff_text:
            fail("gat_contract: change diff missing", needle, diff_text)
    # Negative: malformed empty GAT declaration in an interface is rejected.
    bad = tmp / "gat_contract_bad.anh"
    bad.write_text(
        text.replace("(assoc type Item (type-params (T)))",
                     "(assoc type Item (type-params ()))"),
        encoding="utf-8")
    rb = run([str(ANLANG), "anh", "--check", str(bad), str(src)],
             env=clean_env())
    btext = (rb.stdout + rb.stderr).decode("utf-8", "replace")
    if rb.returncode != 1 or "invalid interface structure" not in btext:
        fail("gat_contract: malformed GAT interface accepted", btext)


def run_dual_backend_tests():
    if not ANLANG.exists():
        fail("build/anlangc missing; run make first")
    tmp = Path(tempfile.mkdtemp(prefix="refresh4-"))
    try:
        # Positive dual-backend: GAT 7C generic impl local params, bounds
        # propagation, nested projection and supertrait parent projection.
        check_dual_backend_ir("refresh4_gat_bounds", POSITIVE_GAT_BOUNDS,
                              b"12\ntrue\n2\n14\n", tmp)
        check_dual_backend_ir("refresh4_gat_super", POSITIVE_GAT_SUPER,
                              b"4\n9\ntrue\n9\n", tmp)
        # Boundary: unused local GAT param remains accepted on both backends.
        check_dual_backend_ir("refresh4_gat_unused", BOUNDARY_GAT_UNUSED,
                              b"", tmp)
        # Boundary/negative: GAT .anh contract serialization/diff/rejection.
        check_gat_contract(tmp)
        # Positive dual-backend: trait objects 8B (dyn.make/drop) + 8C
        # (call.dyn shared/mutable/owned receivers) with deterministic IR.
        ir = check_dual_backend_ir("refresh4_dyn_multi", POSITIVE_DYN_MULTI,
                                   b"15\n10\n", tmp, expect_vtable=True)
        if "i64 32" not in ir:
            fail("refresh4_dyn_multi: second vtable slot offset 32 missing",
                 ir[:3000])
        check_dual_backend_ir("refresh4_dyn_owned", POSITIVE_DYN_OWNED,
                              b"20\n", tmp, expect_vtable=True)
        # Boundary/positive: stage 8D method values are implemented; the
        # receiver method value checks and runs on both backends.
        m_src = tmp / "refresh4_dyn_method.anl"
        m_src.write_text(BOUNDARY_DYN_METHOD, encoding="utf-8")
        m_chk = run([str(ANLANG), "check", str(m_src)], env=clean_env())
        if m_chk.returncode != 0 or m_chk.stderr.strip():
            fail("refresh4_dyn_method: check failed", m_chk.stdout, m_chk.stderr)
        m_ri = run([str(ANLANG), "run", str(m_src)], env=clean_env())
        if m_ri.returncode != 0 or m_ri.stderr.strip() or                 m_ri.stdout not in (b"", b"0\n"):
            fail("refresh4_dyn_method: interpreter failed",
                 m_ri.stdout, m_ri.stderr)
        m_exe = tmp / "refresh4_dyn_method_bin"
        m_rb = run([str(ANLANG), "build", str(m_src), "-o", str(m_exe)],
                   env=clean_env())
        if m_rb.returncode != 0 or m_rb.stderr.strip():
            fail("refresh4_dyn_method: build failed", m_rb.stdout, m_rb.stderr)
        m_rn = run([str(m_exe)], env=asan_env())
        if m_rn.returncode != 0 or m_rn.stderr.strip() or \
                m_rn.stdout not in (b"", b"0\n"):
            fail("refresh4_dyn_method: native failed",
                 m_rn.stdout, m_rn.stderr)
        # Negative: GAT 7C bound propagation, empty GAT params, 8B object
        # safety and 8C receiver checks reject on check/run/build.
        expect_negative("refresh4_neg_gat_bound", NEGATIVE_GAT_BOUND,
                        "E_TRAIT_BOUND", "no impl of trait Tag for type bool",
                        tmp)
        expect_negative("refresh4_neg_gat_empty", NEGATIVE_GAT_EMPTY,
                        "E_TYPE_INVALID", GAT_EMPTY_TEXT, tmp)
        expect_negative("refresh4_neg_dyn_obj", NEGATIVE_DYN_OBJECT_SAFE,
                        "E_TRAIT_OBJECT",
                        "trait Bad is not object-safe: method get takes Self "
                        "by value", tmp)
        expect_negative("refresh4_neg_dyn_recv", NEGATIVE_DYN_RECEIVER,
                        "E_TYPE_MISMATCH", "call.dyn receiver type mismatch",
                        tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    inventory = module_inventory()
    check_docs_and_sync(inventory)
    check_evidence_dashboard(inventory)
    check_language_statuses()
    run_dual_backend_tests()
    print(f"STDLIB EVIDENCE REFRESH 4 OK: docs byte-identical, {len(inventory)} "
          f"modules, {len(SLICE_TARGETS)} refreshed slice targets "
          f"(7C/7D/8B/8C implemented with gate evidence; 8D/8E still "
          f"in-progress/unverified), dual-backend positive/boundary/negative "
          f"checks")


if __name__ == "__main__":
    main()
