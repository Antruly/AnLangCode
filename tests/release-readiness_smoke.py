#!/usr/bin/env python3
"""Positive/negative/boundary checks for the release readiness audit gate.

Covers:
  * the real repository audit matrix and evidence tree via
    `scripts/release_readiness.py validate` (including VSIX and .deb packaging);
  * self-tests of version/CHANGELOG, extension version, Makefile parity, CI
    matrix status derivation, audit-table validation, evidence checks and
    packaging validators on synthetic fixtures;
  * dual-backend (reference interpreter + LLVM native) positive, negative and
    boundary probes for the release candidate compiler.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
SPEC = importlib.util.spec_from_file_location(
    "release_readiness", ROOT / "scripts" / "release_readiness.py")
if SPEC is None or SPEC.loader is None:
    raise SystemExit("cannot load scripts/release_readiness.py")
RR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RR)

GROUPS = 0


def fail(label, *details):
    print("FAIL:", label)
    for d in details:
        if isinstance(d, bytes):
            d = d.decode("utf-8", "replace")
        print(d)
    sys.exit(1)


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def group():
    global GROUPS
    GROUPS += 1


def clean_env():
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE", "ANLANG_CLANG",
                "ANLANG_MINGW_GCC", "ANLANG_RUNTIME_ARCHIVE",
                "ANLANG_RUNTIME_SHARED"):
        env.pop(key, None)
    return env


def audit_doc(rows, extra_links=""):
    lines = [
        "# Release Readiness",
        "",
        "Gate: `make release-readiness-test`; statuses: passed, failed, unverified.",
        extra_links,
        "",
        "| ID | Area | Item | Status | Evidence | Owner | Follow-up |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines) + "\n"


def test_version_checks(td: Path):
    root = td / "ver"
    write(root / "include/anlangc/version.h",
          "#define ANLANG_VERSION_MAJOR 0\n"
          "#define ANLANG_VERSION_MINOR 1\n"
          "#define ANLANG_VERSION_PATCH 0\n"
          '#define ANLANG_VERSION_STRING "0.1.0"\n')
    write(root / "CHANGELOG.md",
          "# Changelog\n\n## [Unreleased]\n\n## [0.1.0] - 2026-12-22\n")
    v, errs = RR.compiler_version_info(root)
    if v != "0.1.0" or errs:
        fail("version positive rejected", errs)
    # Boundary: semver shape and macro/string agreement.
    if not RR.parse_semver("0.1.0") or RR.parse_semver("0.1") or RR.parse_semver("v0.1.0"):
        fail("semver boundary parser wrong")
    write(root / "include/anlangc/version.h",
          "#define ANLANG_VERSION_MAJOR 0\n"
          "#define ANLANG_VERSION_MINOR 2\n"
          "#define ANLANG_VERSION_PATCH 0\n"
          '#define ANLANG_VERSION_STRING "0.1.0"\n')
    _, errs = RR.compiler_version_info(root)
    if not any("do not match" in e for e in errs):
        fail("version macro mismatch not detected", errs)
    write(root / "include/anlangc/version.h",
          "#define ANLANG_VERSION_MAJOR 0\n"
          "#define ANLANG_VERSION_MINOR 1\n"
          "#define ANLANG_VERSION_PATCH 0\n"
          '#define ANLANG_VERSION_STRING "0.1.0"\n')
    write(root / "CHANGELOG.md", "# Changelog\n\n## [0.1.0] - 2026-12-22\n")
    _, errs = RR.compiler_version_info(root)
    if not any("Unreleased" in e for e in errs):
        fail("missing Unreleased not detected", errs)
    write(root / "CHANGELOG.md", "# Changelog\n\n## [Unreleased]\n")
    _, errs = RR.compiler_version_info(root)
    if not any("missing [0.1.0]" in e for e in errs):
        fail("missing version heading not detected", errs)

    # Submodule VERSION + CHANGELOG consistency.
    write(root / "anlang/VERSION", "0.1.0\n")
    write(root / "anlang/CHANGELOG.md",
          "# Changelog\n\n## [Unreleased]\n\n## [0.1.0] - 2026-12-22\n")
    _, errs = RR.anlang_version_errors(root, "0.1.0")
    if errs:
        fail("submodule version positive rejected", errs)
    write(root / "anlang/VERSION", "0.1.0\n0.1.0\n")
    _, errs = RR.anlang_version_errors(root, "0.1.0")
    if not any("exactly one semver" in e for e in errs):
        fail("multi-line VERSION boundary not rejected", errs)
    write(root / "anlang/VERSION", "0.2.0\n")
    _, errs = RR.anlang_version_errors(root, "0.1.0")
    if not any("does not match compiler" in e for e in errs):
        fail("cross-repo version mismatch not rejected", errs)
    (root / "anlang/VERSION").unlink()
    _, errs = RR.anlang_version_errors(root, "0.1.0")
    if not any("missing anlang/VERSION" in e for e in errs):
        fail("missing VERSION not rejected", errs)
    group()


def test_extension_version(td: Path):
    root = td / "ext"
    write(root / "editors/vscode/package.json",
          json.dumps({"name": "anlang", "version": "1.2.3"}))
    for rel in ("README.md", "README.zh-CN.md"):
        write(root / rel,
              "badge VS%20Code-1.2.3-007acc\n"
              "code --install-extension editors/vscode/anlang-1.2.3.vsix\n")
    write(root / "editors/vscode/README.md", "antruly.anlang-1.2.3\n")
    version, errs = RR.extension_version_info(root)
    if version != "1.2.3" or errs:
        fail("extension version positive rejected", errs)
    write(root / "README.md", "badge VS%20Code-1.2.2\nanlang-1.2.3.vsix\n")
    _, errs = RR.extension_version_info(root)
    if not any("badge" in e for e in errs):
        fail("stale extension badge not detected", errs)
    write(root / "README.md", "VS%20Code-1.2.3\nanlang-1.2.2.vsix\n")
    _, errs = RR.extension_version_info(root)
    if not any("install example" in e for e in errs):
        fail("stale install example not detected", errs)
    write(root / "README.md",
          "badge VS%20Code-1.2.3\nanlang-1.2.3.vsix\n")
    write(root / "editors/vscode/package.json",
          json.dumps({"name": "anlang", "version": "1.2"}))
    _, errs = RR.extension_version_info(root)
    if not any("not semver" in e for e in errs):
        fail("non-semver extension version not rejected", errs)
    # Tracked generated artifact must be rejected when a git index exists.
    write(root / "editors/vscode/package.json",
          json.dumps({"name": "anlang", "version": "1.2.3"}))
    write(root / "editors/vscode/anlang-1.2.3.vsix", "fake")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "editors/vscode/anlang-1.2.3.vsix"],
                   check=True)
    _, errs = RR.extension_version_info(root)
    if not any("committed to git" in e for e in errs):
        fail("tracked VSIX artifact not rejected", errs)
    group()


def test_makefile_checks(td: Path):
    vars_ = RR.parse_make_vars("LIB_SRC := a.c \\\n b.c\nX += one\nX += two\n")
    if RR.make_tokens(vars_["LIB_SRC"]) != ["a.c", "b.c"] or vars_["X"] != "one two":
        fail("make variable parser wrong", vars_)
    root = td / "mk"
    write(root / "src/a.c", "int a;\n")
    write(root / "runtime/anl_x.c", "int x;\n")
    write(root / "third_party/mbedtls/library/sha.c", "int s;\n")
    write(root / "tests/release-readiness_smoke.py", "print('ok')\n")
    make_targets = "\n".join(f"{t}:\n\t@true" for t in (
        "all", "test", "sanitize", "bench", "sync-test", "consistency-test",
        "release-readiness-test", "deb"))
    base = (
        "LIB_SRC := src/a.c\n"
        "JSON_OBJ := $(BUILD_DIR)/jsonobj/anl_x.o $(BUILD_DIR)/jsonobj/mt_sha.o\n"
        f"{make_targets}\n"
        "release-readiness-test:\n\tpython3 tests/release-readiness_smoke.py\n")
    win = (
        "LIB_SRC := src/a.c\n"
        "RT_OBJ := $(BUILD_DIR)/rtobj/anl_x.o\n"
        "MT_SRC := third_party/mbedtls/library/sha.c\n"
        "MT_OBJ := $(patsubst third_party/mbedtls/library/%.c,$(BUILD_DIR)/mtobj/%.o,$(MT_SRC))\n")
    write(root / "Makefile", base)
    write(root / "Makefile.win", win)
    errs, _ = RR.posix_makefile_info(root)
    if errs:
        fail("POSIX makefile positive rejected", errs)
    errs, _ = RR.makefile_win_parity_errors(root)
    if errs:
        fail("Makefile.win parity positive rejected", errs)
    write(root / "Makefile.win", win.replace("LIB_SRC := src/a.c", "LIB_SRC :="))
    errs, _ = RR.makefile_win_parity_errors(root)
    if not any("LIB_SRC missing" in e for e in errs):
        fail("Makefile.win missing library source not rejected", errs)
    write(root / "Makefile.win", win.replace("anl_x.o", ""))
    errs, _ = RR.makefile_win_parity_errors(root)
    if not any("RT_OBJ missing" in e for e in errs):
        fail("Makefile.win missing runtime object not rejected", errs)
    write(root / "Makefile.win", win.replace("third_party/mbedtls/library/sha.c", ""))
    errs, _ = RR.makefile_win_parity_errors(root)
    if not any("mbedTLS source list" in e for e in errs):
        fail("Makefile.win mbedTLS mismatch not rejected", errs)
    write(root / "Makefile", base.replace("release-readiness-test:", "other:"))
    errs, _ = RR.posix_makefile_info(root)
    if not any("missing target: release-readiness-test" in e for e in errs):
        fail("missing Makefile target not rejected", errs)
    group()


def test_ci_status(td: Path):
    root = td / "ci"
    write(root / ".github/workflows/ci.yml",
          "jobs:\n  b:\n    runs-on: ubuntu-24.04\n    steps:\n"
          "      - run: make sanitize\n")
    def row(conclusion, run_id, job="job", platform="ubuntu"):
        return {"repo": "Antruly/AnLangCode", "platform": platform, "job": job,
                "sha": "a" * 40, "conclusion": conclusion, "url": "",
                "evidence": "", "notes": "", "run_id": run_id}
    st, err = RR.platform_ci_status(root, "Antruly/AnLangCode", "ubuntu",
                                    [row("success", 10)])
    if st != "passed":
        fail("CI success positive rejected", st, err)
    st, err = RR.platform_ci_status(root, "Antruly/AnLangCode", "ubuntu",
                                    [row("failure", 10, "build")])
    if st != "failed" or not any("failures" in e for e in err):
        fail("CI failure negative not rejected", st, err)
    # Boundary: run recency decides; mixed jobs in the same run fail.
    st, _ = RR.platform_ci_status(root, "Antruly/AnLangCode", "ubuntu",
                                  [row("failure", 9), row("success", 10)])
    if st != "passed":
        fail("newer success boundary wrong", st)
    st, _ = RR.platform_ci_status(root, "Antruly/AnLangCode", "ubuntu",
                                  [row("success", 9), row("failure", 10)])
    if st != "failed":
        fail("newer failure boundary wrong", st)
    st, _ = RR.platform_ci_status(root, "Antruly/AnLangCode", "ubuntu",
                                  [row("success", 10, "stdlib"),
                                   row("failure", 10, "docs")])
    if st != "failed":
        fail("same-run mixed job boundary wrong", st)
    st, err = RR.platform_ci_status(root, "Antruly/AnLangCode", "ubuntu",
                                    [row("blocked", 10, "(missing)")])
    if st != "failed":
        fail("blocked-only CI row not failed", st, err)
    st, err = RR.platform_ci_status(root, "Antruly/AnLangCode", "macos",
                                    [row("success", 10, platform="macos")])
    if st != "failed" or not any("does not define macos" in e for e in err):
        fail("missing workflow platform not rejected", st, err)
    write(root / ".github/workflows/ci.yml",
          "jobs:\n  b:\n    runs-on: macos-latest\n    runs-on: ubuntu-24.04\n"
          "    steps:\n      - run: make sanitize\n")
    st, err = RR.platform_ci_status(root, "Antruly/AnLangCode", "macos",
                                    [row("success", 10, platform="macos")])
    if st != "passed":
        fail("macos supported success boundary wrong", st, err)
    st, err = RR.platform_ci_status(root, "Antruly/AnLangCode", "sanitizers",
                                    [row("success", 10, platform="sanitizers")])
    if st != "passed":
        fail("sanitizer step support wrong", st, err)
    group()


def test_doc_validation(td: Path):
    root = td / "doc"
    write(root / "docs/evidence/a.log", "evidence\n")
    (root / "docs/evidence/ci").mkdir(parents=True)
    write(root / "BACKLOG_AUDIT.md",
          "# Backlog\n\n### BA-016 CI gap\n\n### BA-017 Windows gap\n")
    expected = [
        RR.make_item("VER-1", "版本", "item", "passed", ["docs/evidence/a.log"]),
        RR.make_item("CI-1", "CI", "item", "failed", ["docs/evidence/ci"],
                     follow_up="BA-016"),
        RR.make_item("WIN-1", "Windows", "item", "unverified",
                     ["docs/evidence/a.log"], follow_up="BA-017"),
    ]
    good_rows = [
        ["VER-1", "版本", "item", "passed", "`docs/evidence/a.log`", "zhuweiye", "-"],
        ["CI-1", "CI", "item", "failed", "`docs/evidence/ci`", "zhuweiye", "`BA-016`"],
        ["WIN-1", "Windows", "item", "unverified", "`docs/evidence/a.log`", "zhuweiye", "`BA-017`"],
    ]
    write(root / "docs/RELEASE_READINESS.md", audit_doc(good_rows))
    errs = RR.validate_release_doc(root, expected)
    if errs:
        fail("audit doc positive rejected", errs)

    def check_bad(label, rows, needle, extra=""):
        write(root / "docs/RELEASE_READINESS.md", audit_doc(rows, extra))
        errs = RR.validate_release_doc(root, expected)
        if not any(needle in e for e in errs):
            fail(f"audit negative not detected: {label}", errs)

    false_pass = [row[:] for row in good_rows]
    false_pass[1][3] = "passed"
    false_pass[1][6] = "-"
    check_bad("false passed", false_pass, "claims passed")
    missing_follow = [row[:] for row in good_rows]
    missing_follow[1][6] = "-"
    check_bad("missing follow-up", missing_follow, "needs a BA-NNN")
    unknown_follow = [row[:] for row in good_rows]
    unknown_follow[1][6] = "`BA-999`"
    check_bad("unregistered follow-up", unknown_follow, "BA-999")
    missing_ev = [row[:] for row in good_rows]
    missing_ev[0][4] = "`docs/evidence/missing.log`"
    check_bad("missing evidence", missing_ev, "evidence path missing")
    traversal = [row[:] for row in good_rows]
    traversal[0][4] = "`../outside.log`"
    check_bad("evidence traversal", traversal, "unsafe evidence path")
    bad_status = [row[:] for row in good_rows]
    bad_status[0][3] = "ok"
    check_bad("invalid status", bad_status, "invalid status")
    blank_owner = [row[:] for row in good_rows]
    blank_owner[0][5] = ""
    check_bad("blank owner", blank_owner, "owner missing")
    passed_follow = [row[:] for row in good_rows]
    passed_follow[0][6] = "`BA-016`"
    check_bad("passed follow-up", passed_follow, "should use '-'")
    check_bad("missing row", good_rows[:2], "missing audit rows")
    check_bad("duplicate row", good_rows + [good_rows[0]], "duplicate audit row")
    check_bad("broken link", good_rows, "broken link", "[x](missing.md)")
    group()


def test_evidence_checks(td: Path):
    root = td / "evd"
    write(root / "tests/bench/startup.anl", "(anl 1 (module a))\n")
    write(root / "tests/bench/baseline.json", json.dumps({
        "expected_output": "x\n",
        "results": {"anlang/clang": {"output_ok": True}}}))
    write(root / "tests/bench/size_baseline.json", json.dumps({
        "format": "anlang-bench-size 1",
        "results": {"startup": {"source": "tests/bench/startup.anl"}}}))
    write(root / "docs/BENCHMARKS.md",
          "make bench-size tests/bench/baseline.json tests/bench/size_baseline.json\n")
    if RR.bench_evidence_errors(root):
        fail("bench evidence positive rejected", RR.bench_evidence_errors(root))
    write(root / "tests/bench/baseline.json", json.dumps({
        "expected_output": "",
        "results": {"anlang/clang": {"output_ok": False}}}))
    if not any("expected_output" in e for e in RR.bench_evidence_errors(root)):
        fail("empty benchmark expected_output not rejected")
    (root / "tests/bench/startup.anl").unlink()
    if not any("source missing" in e for e in RR.bench_evidence_errors(root)):
        fail("missing benchmark source not rejected")
    write(root / "docs/BENCHMARKS.md", "nothing\n")
    if not any("docs/BENCHMARKS.md missing" in e for e in RR.bench_evidence_errors(root)):
        fail("stale benchmark doc not rejected")

    # STDLIB dual-copy + MCP count.
    sroot = td / "std"
    write(sroot / "anlang/lib/std/a.anl", "(anl 1 (module std.a))\n")
    write(sroot / "docs/STDLIB.md", "# std\nstd.a\n")
    write(sroot / "anlang/docs/STDLIB.md", "# std\nstd.a\n")
    write(sroot / "mcp/anlang_mcp.py", '"List 1 standard library modules"\n')
    if RR.stdlib_sync_errors(sroot):
        fail("stdlib sync positive rejected", RR.stdlib_sync_errors(sroot))
    write(sroot / "anlang/docs/STDLIB.md", "# different\n")
    if not any("differ" in e for e in RR.stdlib_sync_errors(sroot)):
        fail("STDLIB byte mismatch not rejected")
    write(sroot / "anlang/docs/STDLIB.md", "# std\nstd.a\n")
    write(sroot / "mcp/anlang_mcp.py", '"List 2 standard library modules"\n')
    if not any("count 2" in e for e in RR.stdlib_sync_errors(sroot)):
        fail("MCP stdlib count mismatch not rejected")
    write(sroot / "mcp/anlang_mcp.py", '"List 1 standard library modules"\n')
    write(sroot / "docs/STDLIB.md", "# std\n")
    write(sroot / "anlang/docs/STDLIB.md", "# std\n")
    if not any("module missing" in e for e in RR.stdlib_sync_errors(sroot)):
        fail("missing stdlib module documentation not rejected")

    # Windows evidence and current-baseline status.
    wroot = td / "win"
    write(wroot / "docs/WINDOWS.md", "Status date: 2026\nunverified paths\n")
    write(wroot / "docs/WINDOWS_TEST_LOG.md", "Windows 10 anlangc.exe run.cmd\n")
    if RR.windows_evidence_errors(wroot):
        fail("windows evidence positive rejected", RR.windows_evidence_errors(wroot))
    write(wroot / "docs/WINDOWS_TEST_LOG.md", "Windows 10\n")
    if not any("lacks raw Windows guest" in e for e in RR.windows_evidence_errors(wroot)):
        fail("incomplete Windows log not rejected")
    st, err = RR.windows_current_baseline_status(wroot)
    if st != "unverified":
        fail("missing current-baseline log not unverified", st, err)
    write(wroot / "docs/evidence/windows/current-baseline.log",
          "Windows 10 anlangc.exe build ok\n")
    st, err = RR.windows_current_baseline_status(wroot)
    if st != "passed":
        fail("current-baseline log boundary wrong", st, err)
    write(wroot / "docs/evidence/windows/current-baseline.log", "partial\n")
    st, _ = RR.windows_current_baseline_status(wroot)
    if st != "unverified":
        fail("marker-less Windows log should stay unverified", st)
    st, err = RR.windows_packaging_status(wroot)
    if st != "failed":
        fail("missing Windows packaging script not failed", st, err)
    write(wroot / "scripts/package_win.py", "#!/usr/bin/env python3\n")
    st, err = RR.windows_packaging_status(wroot)
    if st != "passed":
        fail("Windows packaging script boundary wrong", st, err)

    # Security docs negative: a missing section must be detected.
    secroot = td / "sec"
    write(secroot / "SECURITY.md", "# Security Policy\n## Supported versions\n")
    write(secroot / "anlang/SECURITY.md",
          "# Security Policy\n## Supported versions\n## Reporting a vulnerability\n"
          "## Security boundary\n")
    if not any("Reporting a vulnerability" in e or "Security boundary" in e
               for e in RR.security_doc_errors(secroot)):
        fail("incomplete security policy not rejected")
    group()


def test_packaging_validators(td: Path):
    # VSIX archive structural validator positive/negative/boundary.
    good = td / "good.vsix"
    with zipfile.ZipFile(good, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("extension.vsixmanifest", '<Identity Version="1.2.3"/>')
        zf.writestr("extension/package.json", json.dumps({"version": "1.2.3"}))
        zf.writestr("extension/extension.js", "// js")
        zf.writestr("extension/dap.js", "// dap")
        zf.writestr("extension/README.md", "readme")
    if RR.vsix_artifact_errors(good, "1.2.3"):
        fail("VSIX validator positive rejected", RR.vsix_artifact_errors(good, "1.2.3"))
    bad = td / "bad.vsix"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("extension.vsixmanifest", '<Identity Version="9.9.9"/>')
        zf.writestr("extension/package.json", json.dumps({"version": "1.2.3"}))
        zf.writestr("extension/test/secret.js", "// leaked")
    errs = RR.vsix_artifact_errors(bad, "1.2.3")
    if not any("missing" in e for e in errs) or not any("must not include" in e for e in errs):
        fail("VSIX validator negative not detected", errs)
    if not any("manifest version" in e for e in errs):
        fail("VSIX manifest mismatch not detected", errs)

    # .deb script negative path: missing build outputs must fail clearly.
    root = td / "debsrc"
    write(root / "include/anlangc/version.h",
          '#define ANLANG_VERSION_STRING "0.1.0"\n')
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts/package_deb.py"), "--root", str(root),
         "--output-dir", str(td / "debout")],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode == 0 or "missing build artifact" not in proc.stderr \
            or "run make first" not in proc.stderr:
        fail("package_deb negative path not rejected",
             f"rc={proc.returncode} stderr={proc.stderr!r}")
    group()


def test_dual_backend(td: Path):
    if not ANLANG.is_file():
        fail("build/anlangc missing; run make first")
    env = clean_env()

    def run(args, timeout=120):
        return subprocess.run([str(ANLANG)] + [str(a) for a in args],
                              cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout)

    def normalize(interp: bytes, native: bytes):
        if interp == native:
            return interp
        if interp.startswith(native):
            tail = interp[len(native):].decode("utf-8", "replace").strip()
            if re.fullmatch(r"-?\d+|true|false|unit", tail):
                return interp[:len(native)]
        return None

    # Positive: interpreter and native produce the same output.
    pos = td / "probe.anl"
    write(pos,
          "(anl 1\n  (module release.readiness_probe)\n  (fn main\n"
          "    (params)\n    (ret u32)\n    (effects io)\n"
          "    (println \"release-readiness probe\")\n"
          "    (return (const u32 0))))\n")
    ri = run(["run", pos])
    rb = run(["build", pos, "-o", td / "probe-bin"])
    if ri.returncode != 0 or rb.returncode != 0:
        fail("dual-backend positive compile/run failed", ri.stderr, rb.stderr)
    rn = subprocess.run([str(td / "probe-bin")], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rn.returncode != 0 or normalize(ri.stdout, rn.stdout) is None \
            or b"release-readiness probe" not in rn.stdout:
        fail("dual-backend positive output mismatch",
             f"interp={ri.stdout!r} native={rn.stdout!r} rc={rn.returncode}")

    # Boundary: empty output and zero exit; interpreter prints numeric return only.
    empty = td / "empty.anl"
    write(empty,
          "(anl 1\n  (module release.empty_probe)\n  (fn main\n"
          "    (params)\n    (ret u32)\n    (effects)\n"
          "    (return (const u32 0))))\n")
    ei = run(["run", empty])
    eb = run(["build", empty, "-o", td / "empty-bin"])
    if ei.returncode != 0 or eb.returncode != 0:
        fail("dual-backend boundary compile/run failed", ei.stderr, eb.stderr)
    en = subprocess.run([str(td / "empty-bin")], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if en.returncode != 0 or en.stdout != b"" \
            or normalize(ei.stdout, en.stdout) is None:
        fail("dual-backend boundary mismatch",
             f"interp={ei.stdout!r} native={en.stdout!r}")

    # Negative: malformed source rejected by check, interpreter and native build.
    bad = td / "bad.anl"
    write(bad,
          "(anl 1\n  (module release.bad\n"
          "  (fn main (params) (ret u32) (effects) (return (const u32 0)))\n")
    c = run(["check", bad])
    i = run(["run", bad])
    b = run(["build", bad, "-o", td / "bad-bin"])
    for label, r in (("check", c), ("run", i), ("build", b)):
        if r.returncode == 0:
            fail(f"dual-backend negative {label} unexpectedly succeeded")
        if "unterminated list" not in r.stderr.decode("utf-8", "replace"):
            fail(f"dual-backend negative {label} missing diagnostic",
                 r.stderr.decode("utf-8", "replace"))
    group()


def main():
    if not ANLANG.is_file():
        fail("build/anlangc missing; run make first")

    # Positive: real repository audit gate (includes VSIX/.deb packaging runs).
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts/release_readiness.py"), "validate"],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0 or "release readiness gate ok:" not in proc.stdout:
        fail("real release readiness validation failed", proc.stdout, proc.stderr)
    items = RR.evaluate(ROOT, include_packaging=False)
    ids = {it["id"] for it in items}
    for expected_id in ("VER-CODE-001", "VER-ANL-001", "VER-EXT-001",
                        "BLD-001", "BLD-002", "PKG-001", "PKG-002",
                        "PKG-003", "CI-CODE-SANITIZERS", "CI-EVIDENCE-001",
                        "EVD-BENCH-001", "EVD-WIN-001", "EVD-STDLIB-001",
                        "DOC-SEC-001", "DOC-LEGAL-001", "DOC-LIMITS-001",
                        "DOC-SYNC-001", "DOC-REPRO-001", "DOC-GATE-001"):
        if expected_id not in ids:
            fail(f"expected audit item missing: {expected_id}")
    statuses = {it["id"]: it["status"] for it in items}
    if statuses.get("PKG-003") != "passed":
        fail(f"PKG-003 must pass with win-dist target, got {statuses.get('PKG-003')}")
    for expected_id in ("CI-CODE-UBUNTU", "CI-CODE-MACOS",
                        "CI-CODE-WINDOWS", "CI-ANLANG-UBUNTU",
                        "CI-ANLANG-MACOS", "CI-ANLANG-WINDOWS",
                        "CI-ANLANG-SANITIZERS"):
        if statuses.get(expected_id) != "failed":
            fail(f"expected failed item {expected_id} got {statuses.get(expected_id)}")
    if statuses.get("WIN-VERIFY-001") != "unverified":
        fail(f"WIN-VERIFY-001 must stay unverified, got {statuses.get('WIN-VERIFY-001')}")
    print("ok: real repository audit matrix and packaging gate passed")

    with tempfile.TemporaryDirectory(prefix="anlangc-release-ready-") as tmp:
        td = Path(tmp)
        test_version_checks(td)
        print("ok: version/changelog positive, negative and boundary checks")
        test_extension_version(td)
        print("ok: extension version and artifact hygiene checks")
        test_makefile_checks(td)
        print("ok: POSIX/Windows Makefile parity checks")
        test_ci_status(td)
        print("ok: CI matrix status derivation checks")
        test_doc_validation(td)
        print("ok: audit table positive/negative/boundary checks")
        test_evidence_checks(td)
        print("ok: benchmark/stdlib/Windows evidence checks")
        test_packaging_validators(td)
        print("ok: VSIX/deb packaging validator checks")
        test_dual_backend(td)
        print("ok: dual-backend interpreter/native positive, negative and boundary checks")

    print(f"release readiness smoke ok: {len(items)} audit items, "
          f"{GROUPS} self-test groups, 3 dual-backend cases")


if __name__ == "__main__":
    main()
