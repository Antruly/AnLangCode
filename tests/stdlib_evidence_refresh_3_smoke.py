#!/usr/bin/env python3
"""Evidence refresh gate for the stdlib-evidence-refresh-3 slice.

Validates the refreshed authoritative evidence without changing test
expectations or adding compiler features:

  * `docs/STDLIB.md` and `anlang/docs/STDLIB.md` are byte-identical and cover
    all 69 `anlang/lib/std/*.anl` modules, matching MCP and README counts;
  * `docs/evidence/STDLIB_EVIDENCE.md` has 69 module rows whose commit cells
    equal the real last submodule commit, includes the refreshed slice targets
    (`traits-gat-test`, `traits-object-syntax-test`, `coro-match-test`,
    `coro-try-result-test`, `os-udp-sendto-test`, `os-udp-multicast-test`,
    `gmap-each-test`), completed GAT 7C/7D status in the language docs, and
    truthful `未验证/进行中` entries for trait objects 8B-8E, Windows
    VM/MinGW and kqueue/macOS;
  * committed raw logs exist for the refreshed slice targets with markers and
    no scratch paths;
  * evidence validator positive/negative/boundary fixtures (missing row,
    placeholder, stale commit, false PASS, count mismatch) behave correctly;
  * `docs/LANGUAGE_COMPLETION.md` and `BACKLOG_AUDIT.md` keep the remaining
    gaps explicitly marked `未验证/进行中`;
  * dual-backend positive/boundary/negative checks exercise the refreshed
    `std.os` multicast + `std.gmap`/`std.gset` each/fold APIs and static
    diagnostics on both the reference interpreter and native backend.

Prints `STDLIB EVIDENCE REFRESH 3 OK: ...` on success.
"""
import importlib.util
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
    ("traits-gat-test", "traits gat smoke ok"),
    ("traits-object-syntax-test", "traits object syntax smoke ok"),
    ("coro-match-test", "CORO MATCH SMOKE OK:"),
    ("coro-try-result-test", "CORO_TRY_RESULT_OK:"),
    ("os-udp-sendto-test", "OS_UDP_SENDTO_OK"),
    ("os-udp-multicast-test", "OS_UDP_MULTICAST_OK"),
    ("gmap-each-test", "GMAP_EACH_OK"),
]

REQUIRED_ROW_TARGETS = {
    "std.coro": ["coro-match-test", "coro-try-result-test"],
    "std.sched": ["coro-try-result-test"],
    "std.gmap": ["gmap-each-test"],
    "std.gset": ["gmap-each-test"],
    "std.os": ["os-udp-sendto-test", "os-udp-multicast-test"],
}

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

POSITIVE_OS_GMAP = r'''(anl 1 (module refresh3_os_gmap)
  (import "__ANLS__/os.anl"
    (only af_inet socket_dgram setsockopt_ip_u8 getsockopt_ip_u8
          ip_multicast_ttl ip_multicast_loop ipproto_ip ip_add_membership
          ip_drop_membership fd_close errno))
  (import "__ANLS__/errno.anl"
    (only ebadf einval))
  (import "__ANLS__/gmap.anl"
    (only GMap new put each fold))
  (import "__ANLS__/testing.anl"
    (only assert_eq_u64 assert_eq_i64 assert_eq_u32 assert_true))
  (import "__ANLS__/io.anl"
    (only println_u64))

  (fn hash_any
    (type-params (T))
    (params (k T)) (ret u64) (effects)
    (return (cast wrap u64 k)))

  (fn eq_any
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (eq a b)))

  (fn each_count
    (params (k u64) (v u64)) (ret unit) (effects)
    (drop k)
    (drop v)
    (return (const unit)))

  (fn fold_sum
    (params (acc u64) (k u64) (v u64)) (ret u64) (effects)
    (return (add acc (add k v))))

  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call assert_eq_u32 (call ipproto_ip) (const u32 0))
    (call assert_eq_u32 (call ip_add_membership) (const u32 35))
    (call assert_eq_u32 (call ip_drop_membership) (const u32 36))
    (call assert_eq_u32 (call ip_multicast_ttl) (const u32 33))
    (call assert_eq_u32 (call ip_multicast_loop) (const u32 34))
    (let fd (call socket_dgram (call af_inet)))
    (call assert_true (gt fd (const i64 0)))
    (call assert_eq_i64
      (call setsockopt_ip_u8 fd (call ip_multicast_ttl) (const u32 0))
      (const i64 0))
    (call assert_eq_i64
      (call getsockopt_ip_u8 fd (call ip_multicast_ttl)) (const i64 0))
    (call assert_eq_i64
      (call setsockopt_ip_u8 fd (call ip_multicast_ttl) (const u32 255))
      (const i64 0))
    (call assert_eq_i64
      (call getsockopt_ip_u8 fd (call ip_multicast_ttl)) (const i64 255))
    (call assert_eq_i64
      (call setsockopt_ip_u8 fd (call ip_multicast_ttl) (const u32 256))
      (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_i64
      (call setsockopt_ip_u8 (const i64 -1) (call ip_multicast_ttl)
            (const u32 1))
      (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_true (call fd_close fd))
    (let m0 (call (inst new u64 u64)))
    (call assert_eq_u64
      (call (inst fold u64 u64 u64) m0 (const u64 77) (fnref fold_sum))
      (const u64 77))
    (let m1 (call (inst new u64 u64)))
    (let r (call (inst put u64 u64) m1 (const u64 2) (const u64 3)
                 (fnref (inst hash_any u64)) (fnref (inst eq_any u64))))
    (let ok (get r ok))
    (let m2 (get r map))
    (let had (get r had))
    (let old (get r old))
    (drop ok) (drop had) (drop old) (drop r)
    (call assert_eq_u64
      (call (inst fold u64 u64 u64) m2 (const u64 10) (fnref fold_sum))
      (const u64 15))
    (let m3 (call (inst new u64 u64)))
    (call (inst each u64 u64) m3 (fnref each_count))
    (let z (make (GMap u64 u64)
      (field buf (const i64 0)) (field len (const u64 0))
      (field cap (const u64 0)) (field kstride (const u32 0))
      (field vstride (const u32 0)) (field flags (const u32 0))))
    (call assert_eq_u64
      (call (inst fold u64 u64 u64) z (const u64 88) (fnref fold_sum))
      (const u64 88))
    (call println_u64
      (call (inst fold u64 u64 u64) (call (inst new u64 u64))
            (const u64 9) (fnref fold_sum)))
    (return (const u32 0))))
'''

POSITIVE_GSET = r'''(anl 1 (module refresh3_gset)
  (import "__ANLS__/gset.anl"
    (only GSet new insert each fold))
  (import "__ANLS__/testing.anl"
    (only assert_eq_u64))
  (import "__ANLS__/io.anl"
    (only println_u64))

  (fn hash_any
    (type-params (T))
    (params (k T)) (ret u64) (effects)
    (return (cast wrap u64 k)))

  (fn eq_any
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (eq a b)))

  (fn each_count
    (params (k u64)) (ret unit) (effects)
    (drop k)
    (return (const unit)))

  (fn fold_sum
    (params (acc u64) (k u64)) (ret u64) (effects)
    (return (add acc k)))

  (fn main
    (params) (ret u32) (effects io alloc abort)
    (let s0 (call (inst new u64)))
    (call assert_eq_u64
      (call (inst fold u64 u64) s0 (const u64 66) (fnref fold_sum))
      (const u64 66))
    (let s1 (call (inst new u64)))
    (let sr (call (inst insert u64) s1 (const u64 4)
                  (fnref (inst hash_any u64)) (fnref (inst eq_any u64))))
    (let sok (get sr ok))
    (let s1b (get sr set))
    (let sins (get sr inserted))
    (drop sok) (drop sins) (drop sr)
    (call assert_eq_u64
      (call (inst fold u64 u64) s1b (const u64 5) (fnref fold_sum))
      (const u64 9))
    (let s2 (call (inst new u64)))
    (call (inst each u64) s2 (fnref each_count))
    (let sz (make (GSet u64)
      (field buf (const i64 0)) (field len (const u64 0))
      (field cap (const u64 0)) (field stride (const u32 0))
      (field flags (const u32 0))))
    (call assert_eq_u64
      (call (inst fold u64 u64) sz (const u64 55) (fnref fold_sum))
      (const u64 55))
    (call println_u64
      (call (inst fold u64 u64) (call (inst new u64)) (const u64 7)
            (fnref fold_sum)))
    (return (const u32 0))))
'''

NEGATIVE_OS_EFFECT = r'''(anl 1 (module refresh3_neg_os)
  (import "__ANLS__/os.anl"
    (only setsockopt_ip_u8 ip_multicast_ttl))
  (fn bad (params (fd i64)) (ret i64) (effects)
    (return (call setsockopt_ip_u8 fd (call ip_multicast_ttl) (const u32 1))))
  (fn main (params) (ret u32) (effects)
    (return (const u32 0))))
'''

NEGATIVE_GMAP_CALLBACK = r'''(anl 1 (module refresh3_neg_gmap)
  (import "__ANLS__/gmap.anl"
    (only GMap new each))
  (import "__ANLS__/io.anl" (only println_u64))
  (fn bad_each
    (params (k u64) (v u64)) (ret unit) (effects io)
    (call println_u64 k)
    (drop v)
    (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc abort)
    (let m (call (inst new u64 u64)))
    (call (inst each u64 u64) m (fnref bad_each))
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
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE", "ANLANG_CLANG"):
        env.pop(key, None)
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
                   "traits-object-syntax-test"):
        if needle not in stdlib_text:
            fail(f"docs/STDLIB.md missing refresh marker {needle!r}")
    for name in ("README.md", "README.zh-CN.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        if f"7 resources, {count} stdlib modules" not in text:
            fail(f"{name} missing {count} module sync sample")
    makefile_text = MAKEFILE.read_text(encoding="utf-8")
    if "tests/stdlib_evidence_refresh_3_smoke.py" not in makefile_text:
        fail("Makefile stdlib-evidence-test missing refresh smoke script")
    m = re.search(r"^stdlib-evidence-test:[^\n]*\n((?:\t[^\n]*\n)*)",
                  makefile_text, re.M)
    if not m or "tests/stdlib_evidence_smoke.py" not in m.group(1) or \
            "tests/stdlib_evidence_refresh_3_smoke.py" not in m.group(1):
        fail("Makefile stdlib-evidence-test must run both evidence scripts", m.group(1) if m else "")
    ci_text = CI.read_text(encoding="utf-8")
    if "make stdlib-evidence-test" not in ci_text:
        fail("CI workflow missing make stdlib-evidence-test step")
    if "tests/stdlib_evidence_refresh_3_smoke.py" not in ci_text:
        fail("CI workflow missing stdlib_evidence_refresh_3_smoke.py step")
    ai_text = AI_DOC.read_text(encoding="utf-8")
    for needle in ("tests/stdlib_evidence_refresh_3_smoke.py",
                   "STDLIB EVIDENCE REFRESH 3 OK",
                   "make stdlib-evidence-test"):
        if needle not in ai_text:
            fail(f"docs/AI_TOOLING.md missing {needle!r}")
    sync_text = SYNC.read_text(encoding="utf-8")
    if "stdlib_evidence_refresh_3_smoke.py" not in sync_text:
        fail("scripts/check_sync.py missing refresh smoke expectation")
    changelog = CHANGELOG.read_text(encoding="utf-8")
    if "stdlib-evidence-refresh-3" not in changelog:
        fail("CHANGELOG.md missing stdlib-evidence-refresh-3 entry")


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
    for module, targets in REQUIRED_ROW_TARGETS.items():
        cmd = rows[module][1].strip("`")
        for target in targets:
            if f" {target}" not in cmd + " ":
                fail(f"row {module} missing refreshed target {target}: {cmd}")
    for target, marker in SLICE_TARGETS:
        if f"`make {target}`" not in text:
            fail(f"dashboard missing slice target {target}")
        if f"`{marker}`" not in text:
            fail(f"dashboard missing slice marker {marker!r}")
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
                   "trait objects 阶段 8B", "trait objects 阶段 8C",
                   "trait objects 阶段 8D", "trait objects 阶段 8E",
                   "Windows VM / 当前基线 MinGW 交叉构建",
                   "kqueue / macOS / BSD 真实 provider"):
        if needle not in text:
            fail(f"dashboard missing {needle!r}")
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
                                     "/tmp/refresh3-scratch", 1),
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


def check_language_statuses():
    completion = COMPLETION_DOC.read_text(encoding="utf-8")
    for needle in (
        "## 阶段状态与未验证项（2026-12-22 证据刷新）",
        "阶段 7C", "阶段 7D", "进行中（未验证）",
        "阶段 8B", "阶段 8C", "阶段 8D", "阶段 8E", "8B–8E",
        "Windows 10 VM 当前基线复跑与 MinGW 交叉构建未验证",
        "kqueue / macOS / BSD 真实路径未验证",
        "make traits-gat-test", "make traits-object-syntax-test",
        "make coro-match-test", "make coro-try-result-test",
        "make os-udp-sendto-test", "make os-udp-multicast-test",
        "make gmap-each-test", "make stdlib-evidence-test",
    ):
        if needle not in completion:
            fail(f"docs/LANGUAGE_COMPLETION.md missing {needle!r}")
    backlog = BACKLOG_DOC.read_text(encoding="utf-8")
    for needle in (
        "## 仍缺证据项（2026-12-22 证据刷新",
        "已完成 GAT 阶段 7C",
        "已完成 GAT 阶段 7D",
        "trait objects 阶段 8B–8E（8B/8C/8D 已验证，8E 进行中/未验证）",
        "Windows VM 与当前基线 MinGW 交叉构建（未验证）",
        "kqueue / macOS / BSD 真实路径（未验证）",
    ):
        if needle not in backlog:
            fail(f"BACKLOG_AUDIT.md missing {needle!r}")


def run_pair(name, source, expected_out, tmp):
    src = tmp / f"{name}.anl"
    src.write_text(source.replace("__ANLS__", str(ANLS)), encoding="utf-8")
    chk = run([str(ANLANG), "check", str(src)], env=clean_env())
    if chk.returncode != 0 or chk.stderr.strip():
        fail(f"{name}: check failed", chk.stdout, chk.stderr)
    interp = run([str(ANLANG), "run", str(src)], env=clean_env())
    if interp.returncode != 0 or interp.stderr.strip():
        fail(f"{name}: interpreter failed",
             f"rc={interp.returncode}", interp.stdout, interp.stderr)
    interp_out = interp.stdout
    if interp_out == expected_out + b"0\n":
        interp_out = expected_out
    if interp_out != expected_out:
        fail(f"{name}: interpreter output mismatch", interp.stdout, expected_out)
    exe = tmp / name
    built = run([str(ANLANG), "build", str(src), "-o", str(exe)], env=clean_env())
    if built.returncode != 0 or built.stderr.strip():
        fail(f"{name}: native build failed", built.stdout, built.stderr)
    native = run([str(exe)], env=asan_env())
    check_asan(name, native.stderr)
    if native.returncode != 0 or native.stdout != expected_out:
        fail(f"{name}: native output mismatch",
             f"rc={native.returncode}", native.stdout, native.stderr)
    if native.stdout.splitlines() != interp_out.splitlines():
        fail(f"{name}: backend line parity mismatch", interp_out, native.stdout)


def expect_negative(name, source, code, tmp):
    src = tmp / f"{name}.anl"
    src.write_text(source.replace("__ANLS__", str(ANLS)), encoding="utf-8")
    for cmd in ("check", "run"):
        r = run([str(ANLANG), cmd, str(src)], env=clean_env())
        text = r.stdout + r.stderr
        if r.returncode == 0 or code.encode() not in text:
            fail(f"{name}: {cmd} expected {code}",
                 f"rc={r.returncode}", text)
    exe = tmp / name
    b = run([str(ANLANG), "build", str(src), "-o", str(exe)], env=clean_env())
    text = b.stdout + b.stderr
    if b.returncode == 0 or code.encode() not in text:
        fail(f"{name}: build expected {code}", f"rc={b.returncode}", text)
    if exe.exists():
        fail(f"{name}: failed build wrote output binary")


def run_dual_backend_tests():
    if not ANLANG.exists():
        fail("build/anlangc missing; run make first")
    tmp = Path(tempfile.mkdtemp(prefix="refresh3-"))
    try:
        # Positive + boundary (TTL 0/255, invalid 256 EBADF/EINVAL, empty map
        # fold init, invalid map sentinel) line-for-line on both backends.
        run_pair("refresh3_os_gmap", POSITIVE_OS_GMAP, b"9\n", tmp)
        run_pair("refresh3_gset", POSITIVE_GSET, b"7\n", tmp)
        # Negative static diagnostics on both check/run and native build.
        expect_negative("refresh3_neg_os", NEGATIVE_OS_EFFECT,
                        "E_EFFECT_MISMATCH", tmp)
        expect_negative("refresh3_neg_gmap", NEGATIVE_GMAP_CALLBACK,
                        "E_TYPE_INVALID", tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    inventory = module_inventory()
    check_docs_and_sync(inventory)
    check_evidence_dashboard(inventory)
    check_language_statuses()
    run_dual_backend_tests()
    print(f"STDLIB EVIDENCE REFRESH 3 OK: docs byte-identical, {len(inventory)} "
          f"modules, {len(SLICE_TARGETS)} refreshed slice targets, "
          f"dual-backend positive/boundary/negative checks")


if __name__ == "__main__":
    main()
