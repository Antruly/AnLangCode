#!/usr/bin/env python3
"""Release readiness audit and consistency gate for AnLangCode + AnLang.

The gate is offline and deterministic.  It inspects both repositories
(compiler root and the `anlang` standard-library submodule), validates the
audit matrix in docs/RELEASE_READINESS.md against current repository facts,
checks that every non-passed item has a concrete backlog follow-up in
BACKLOG_AUDIT.md, verifies the documented evidence files exist and are
consistent, and exercises the VSIX and .deb packaging scripts into temporary
directories.

It never promotes an item to `passed` unless its local facts/evidence support
it: locally simulated CI logs are rejected (the authoritative CI evidence
validator is run), missing platform jobs stay `failed`, and stale Windows VM
evidence stays `unverified`.
"""

import argparse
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
DOC_REL = "docs/RELEASE_READINESS.md"
BACKLOG_REL = "BACKLOG_AUDIT.md"
STATUSES = ("passed", "failed", "unverified")
TABLE_HEADER = ["ID", "Area", "Item", "Status", "Evidence", "Owner", "Follow-up"]
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
OWNER = "zhuweiye"

REQUIRED_ROOT_FILES = [
    "LICENSE", "README.md", "README.zh-CN.md", "CONTRIBUTING.md", "SECURITY.md",
    "CODE_OF_CONDUCT.md", "GOVERNANCE.md", "DISCLAIMER.md",
    "THIRD_PARTY_NOTICES.md", "CHANGELOG.md",
]
REQUIRED_SUBMODULE_FILES = [
    "LICENSE", "README.md", "README.zh-CN.md", "SECURITY.md",
    "CODE_OF_CONDUCT.md", "GOVERNANCE.md", "DISCLAIMER.md",
    "THIRD_PARTY_NOTICES.md", "CHANGELOG.md", "VERSION",
]


def read_text(path: Path):
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def parse_semver(value: str) -> bool:
    return bool(SEMVER_RE.fullmatch(value.strip()))


def changelog_headings(text: str):
    return [m.group(1).strip() for m in
            re.finditer(r"^##\s+\[([^\]]+)\]", text, re.M)]


# --------------------------------------------------------------------------
# Version and changelog checks
# --------------------------------------------------------------------------

def compiler_version_info(root: Path):
    """Return (version, errors) for include/anlangc/version.h + CHANGELOG.md."""
    errors = []
    header = root / "include" / "anlangc" / "version.h"
    text = read_text(header)
    version = None
    if text is None:
        errors.append("missing include/anlangc/version.h")
    else:
        m = re.search(r'#define\s+ANLANG_VERSION_STRING\s+"([^"]*)"', text)
        if not m:
            errors.append("ANLANG_VERSION_STRING missing from version.h")
        else:
            version = m.group(1).strip()
            if not parse_semver(version):
                errors.append(f"ANLANG_VERSION_STRING is not semver: {version!r}")
            macros = {}
            for name in ("MAJOR", "MINOR", "PATCH"):
                mm = re.search(rf"#define\s+ANLANG_VERSION_{name}\s+(\d+)\b", text)
                if not mm:
                    errors.append(f"ANLANG_VERSION_{name} missing from version.h")
                else:
                    macros[name.lower()] = int(mm.group(1))
            if version and parse_semver(version) and len(macros) == 3:
                parts = tuple(int(p) for p in version.split("."))
                if (macros["major"], macros["minor"], macros["patch"]) != parts:
                    errors.append(
                        "version.h numeric macros do not match ANLANG_VERSION_STRING")
    changelog = read_text(root / "CHANGELOG.md")
    if changelog is None:
        errors.append("missing CHANGELOG.md")
    else:
        headings = changelog_headings(changelog)
        if "Unreleased" not in headings:
            errors.append("CHANGELOG.md missing [Unreleased] section")
        if version and version not in headings:
            errors.append(f"CHANGELOG.md missing [{version}] section")
    return version, errors


def anlang_version_errors(root: Path, compiler_version=None):
    errors = []
    version_path = root / "anlang" / "VERSION"
    text = read_text(version_path)
    version = None
    if text is None:
        errors.append("missing anlang/VERSION")
    else:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if len(lines) != 1 or not parse_semver(lines[0]):
            errors.append("anlang/VERSION must contain exactly one semver line")
        else:
            version = lines[0]
    changelog = read_text(root / "anlang" / "CHANGELOG.md")
    if changelog is None:
        errors.append("missing anlang/CHANGELOG.md")
    else:
        headings = changelog_headings(changelog)
        if "Unreleased" not in headings:
            errors.append("anlang/CHANGELOG.md missing [Unreleased] section")
        if version and version not in headings:
            errors.append(f"anlang/CHANGELOG.md missing [{version}] section")
    if version and compiler_version and version != compiler_version:
        errors.append(
            f"anlang/VERSION {version} does not match compiler {compiler_version}")
    return version, errors


def extension_version_info(root: Path):
    errors = []
    pkg_path = root / "editors" / "vscode" / "package.json"
    try:
        pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, [f"cannot read editors/vscode/package.json: {exc}"]
    version = pkg.get("version")
    if not isinstance(version, str) or not parse_semver(version):
        errors.append(f"extension package.json version is not semver: {version!r}")
        return None, errors
    for rel in ("README.md", "README.zh-CN.md"):
        text = read_text(root / rel)
        if text is None:
            errors.append(f"missing {rel}")
            continue
        if f"VS%20Code-{version}" not in text:
            errors.append(f"{rel} VS Code badge version is not {version}")
        if f"anlang-{version}.vsix" not in text:
            errors.append(f"{rel} install example does not reference anlang-{version}.vsix")
    ext_readme = read_text(root / "editors" / "vscode" / "README.md")
    if ext_readme is None or f"antruly.anlang-{version}" not in ext_readme:
        errors.append("editors/vscode/README.md does not reference the current extension version")
    # Generated .vsix artifacts must not be committed (CONTRIBUTING.md).
    if (root / ".git").exists():
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--", "editors/vscode/*.vsix"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if proc.returncode == 0 and proc.stdout.strip():
            errors.append("generated VSIX artifact is committed to git: " +
                          proc.stdout.strip().replace("\n", ", "))
    return version, errors


def binary_version_info(root: Path, expected: str | None):
    binary = root / "build" / "anlangc"
    if not binary.is_file():
        return "unverified", ["build/anlangc missing; run make first"]
    try:
        proc = subprocess.run([str(binary), "--version"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "failed", [f"cannot run build/anlangc --version: {exc}"]
    out = (proc.stdout + proc.stderr).strip()
    if proc.returncode != 0:
        return "failed", [f"build/anlangc --version exited {proc.returncode}"]
    if expected and expected not in out:
        return "failed", [f"build/anlangc --version does not report {expected}: {out!r}"]
    return "passed", []


# --------------------------------------------------------------------------
# Build script and Makefile checks
# --------------------------------------------------------------------------

def parse_make_vars(text: str):
    lines = text.splitlines()
    out: dict[str, list[str]] = {}
    i = 0
    pat = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(:=|\+=|\?=|=)\s*(.*)$")
    while i < len(lines):
        m = pat.match(lines[i])
        if not m:
            i += 1
            continue
        name, op, val = m.group(1), m.group(2), m.group(3)
        while val.rstrip().endswith("\\") and i + 1 < len(lines):
            val = val.rstrip()[:-1] + " " + lines[i + 1].strip()
            i += 1
        if op == "+=":
            out.setdefault(name, []).append(val)
        else:
            out[name] = [val]
        i += 1
    return {k: " ".join(v) for k, v in out.items()}


def make_tokens(value: str):
    return [tok for tok in value.replace("\\", " ").split() if tok]


def makefile_targets(text: str):
    return set(re.findall(r"^([A-Za-z0-9_.-]+)\s*:", text, re.M))


def runtime_object_names(value: str):
    names = set()
    for tok in make_tokens(value):
        m = re.search(r"/(anl_[A-Za-z0-9_]+)\.o$", tok)
        if m:
            names.add(m.group(1))
    return names


def mbedtls_object_names(value: str):
    names = set()
    for tok in make_tokens(value):
        m = re.search(r"/(mt_[A-Za-z0-9_]+)\.o$", tok)
        if m:
            names.add(m.group(1))
    return names


def posix_makefile_info(root: Path):
    errors = []
    text = read_text(root / "Makefile")
    if text is None:
        return errors, {}
    variables = parse_make_vars(text)
    lib_src = make_tokens(variables.get("LIB_SRC", ""))
    if not lib_src:
        errors.append("Makefile LIB_SRC is empty or unparsable")
    for src in lib_src:
        if not (root / src).is_file():
            errors.append(f"Makefile LIB_SRC references missing file: {src}")
    for target in ("all", "test", "sanitize", "bench", "sync-test",
                   "consistency-test", "release-readiness-test", "deb"):
        if target not in makefile_targets(text):
            errors.append(f"Makefile missing target: {target}")
    if "tests/release-readiness_smoke.py" not in text:
        errors.append("Makefile release-readiness-test does not run tests/release-readiness_smoke.py")
    # Runtime sources are built through explicit object lists in JSON_OBJ.
    json_obj = variables.get("JSON_OBJ", "")
    for name in runtime_object_names(json_obj):
        src = root / "runtime" / f"{name}.c"
        if not src.is_file():
            errors.append(f"Makefile JSON_OBJ references missing runtime source: runtime/{name}.c")
    return errors, variables


def makefile_win_parity_errors(root: Path):
    errors = []
    posix = read_text(root / "Makefile")
    win = read_text(root / "Makefile.win")
    if win is None:
        return ["missing Makefile.win"], {}
    if posix is None:
        return ["missing Makefile"], {}
    pv = parse_make_vars(posix)
    wv = parse_make_vars(win)
    p_lib = set(make_tokens(pv.get("LIB_SRC", "")))
    w_lib = set(make_tokens(wv.get("LIB_SRC", "")))
    if not w_lib:
        errors.append("Makefile.win LIB_SRC is empty or unparsable")
    missing_lib = sorted(p_lib - w_lib)
    extra_lib = sorted(w_lib - p_lib)
    if missing_lib:
        errors.append("Makefile.win LIB_SRC missing: " + ", ".join(missing_lib))
    if extra_lib:
        errors.append("Makefile.win LIB_SRC has unexpected extra sources: " + ", ".join(extra_lib))
    p_rt = runtime_object_names(pv.get("JSON_OBJ", ""))
    w_rt = runtime_object_names(wv.get("RT_OBJ", ""))
    missing_rt = sorted(p_rt - w_rt)
    if missing_rt:
        errors.append("Makefile.win RT_OBJ missing runtime objects: " + ", ".join(missing_rt))
    p_mt = mbedtls_object_names(pv.get("JSON_OBJ", ""))
    w_mt = set()
    for src in make_tokens(wv.get("MT_SRC", "")):
        m = re.search(r"/([A-Za-z0-9_]+)\.c$", src)
        if m:
            w_mt.add("mt_" + m.group(1))
    if p_mt != w_mt:
        errors.append("Makefile.win mbedTLS source list does not match POSIX Makefile")
    for src in make_tokens(wv.get("MT_SRC", "")):
        if not (root / src).is_file():
            errors.append(f"Makefile.win MT_SRC references missing file: {src}")
    for obj in sorted(w_rt):
        if obj == "anl_win32_libc":
            src = root / "runtime" / "anl_win32_libc.c"
        else:
            src = root / "runtime" / f"{obj}.c"
        if not src.is_file():
            errors.append(f"Makefile.win RT_OBJ references missing source: {src.relative_to(root)}")
    return errors, {"missing_lib": missing_lib, "missing_rt": missing_rt}


# --------------------------------------------------------------------------
# CI matrix and evidence checks
# --------------------------------------------------------------------------

def load_ci_evidence_module():
    spec = importlib.util.spec_from_file_location(
        "release_readiness_ci_evidence", ROOT / "scripts" / "ci_evidence.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load scripts/ci_evidence.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def workflow_platform_support(text: str):
    return {
        "ubuntu": bool(re.search(r"runs-on:\s*ubuntu", text)),
        "macos": bool(re.search(r"runs-on:\s*macos", text)),
        "windows": bool(re.search(r"runs-on:\s*windows", text)),
        "sanitizers": "make sanitize" in text,
    }


def repo_workflow_path(root: Path, repo: str):
    if repo == "Antruly/AnLangCode":
        return root / ".github" / "workflows" / "ci.yml"
    if repo == "Antruly/AnLang":
        return root / "anlang" / ".github" / "workflows" / "ci.yml"
    return None


def parse_ci_matrix_rows(root: Path):
    text = read_text(root / "docs" / "evidence" / "CI_EVIDENCE.md")
    rows = []
    if text is None:
        return rows
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 8:
            continue
        repo, platform, job, sha, conclusion, url, evidence, notes = cells
        if repo not in ("Antruly/anio", "Antruly/AnLangCode", "Antruly/AnLang"):
            continue
        m = re.search(r"/actions/runs/(\d+)", url)
        rows.append({
            "repo": repo, "platform": platform, "job": job, "sha": sha,
            "conclusion": conclusion, "url": url, "evidence": evidence,
            "notes": notes, "run_id": int(m.group(1)) if m else 0,
        })
    return rows


def platform_ci_status(root: Path, repo: str, platform: str, rows=None):
    """Derive honest status from workflow coverage + latest archived evidence."""
    workflow = repo_workflow_path(root, repo)
    if workflow is None or not workflow.is_file():
        return "failed", [f"workflow file missing for {repo}"]
    wtext = read_text(workflow) or ""
    support = workflow_platform_support(wtext)
    if not support.get(platform):
        return "failed", [f"{repo} workflow does not define {platform} coverage"]
    if rows is None:
        rows = parse_ci_matrix_rows(root)
    relevant = [r for r in rows if r["repo"] == repo and r["platform"] == platform]
    if not relevant:
        return "failed", [f"CI_EVIDENCE.md has no {repo} {platform} row"]
    actual = [r for r in relevant if r["conclusion"] != "blocked"]
    if not actual:
        blockers = sorted({r["notes"] for r in relevant if r["notes"]})
        return "failed", ["platform blocked: " + "; ".join(blockers)]
    latest_run = max(r["run_id"] for r in relevant)
    latest_actual = [r for r in actual if r["run_id"] == latest_run]
    if not latest_actual:
        latest_actual = sorted(actual, key=lambda r: r["run_id"])[-1:]
        latest_run = latest_actual[0]["run_id"]
    failures = [r for r in latest_actual if r["conclusion"] != "success"]
    if failures:
        jobs = ", ".join(f"{r['job']} ({r['conclusion']})" for r in failures)
        return "failed", [f"latest archived run {latest_run} has failures: {jobs}"]
    return "passed", []


def ci_evidence_errors(root: Path):
    try:
        module = load_ci_evidence_module()
    except Exception as exc:  # pragma: no cover - defensive
        return [f"cannot load ci_evidence validator: {exc}"]
    try:
        return module.validate(root)
    except Exception as exc:
        return [f"ci_evidence validator raised: {exc}"]


# --------------------------------------------------------------------------
# Documentation, evidence and packaging checks
# --------------------------------------------------------------------------

def security_doc_errors(root: Path):
    errors = []
    sections = ["# Security Policy", "## Supported versions",
                "## Reporting a vulnerability", "## Security boundary"]
    for rel in ("SECURITY.md", "anlang/SECURITY.md"):
        text = read_text(root / rel)
        if text is None:
            errors.append(f"missing {rel}")
            continue
        for needle in sections:
            if needle not in text:
                errors.append(f"{rel} missing section {needle!r}")
    return errors


def legal_doc_errors(root: Path):
    errors = []
    for name in REQUIRED_ROOT_FILES:
        p = root / name
        if not p.is_file() or p.stat().st_size == 0:
            errors.append(f"missing or empty root file: {name}")
    for name in REQUIRED_SUBMODULE_FILES:
        p = root / "anlang" / name
        if not p.is_file() or p.stat().st_size == 0:
            errors.append(f"missing or empty submodule file: anlang/{name}")
    return errors


def known_limits_errors(root: Path):
    errors = []
    checks = [
        ("README.md", ["## Current status", "Gaps vs other languages", "Pre-1.0"]),
        ("README.zh-CN.md", ["## 当前状态", "与其他语言的差距"]),
        ("anlang/README.md", ["## Current status"]),
        ("docs/WINDOWS.md", ["Status date", "unverified"]),
        ("docs/WINDOWS_TEST_LOG.md", ["Windows 10", "anlangc.exe"]),
        ("docs/LANGUAGE_COMPLETION.md", ["LANGUAGE_COMPLETION"]),
        ("docs/DEBUGGING.md", ["gdb"]),
        ("DISCLAIMER.md", ["No warranty"]),
    ]
    for rel, needles in checks:
        text = read_text(root / rel)
        if text is None:
            errors.append(f"missing {rel}")
            continue
        for needle in needles:
            if needle not in text:
                errors.append(f"{rel} missing known-limitations marker {needle!r}")
    return errors


def stdlib_sync_errors(root: Path):
    errors = []
    a = root / "docs" / "STDLIB.md"
    b = root / "anlang" / "docs" / "STDLIB.md"
    if not a.is_file() or not b.is_file():
        return ["docs/STDLIB.md or anlang/docs/STDLIB.md missing"]
    if a.read_bytes() != b.read_bytes():
        errors.append("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    doc = read_text(a) or ""
    modules = []
    for f in sorted((root / "anlang" / "lib" / "std").glob("*.anl")):
        text = read_text(f) or ""
        m = re.search(r"\(module\s+([^\s\)]+)", text)
        if m:
            modules.append(m.group(1))
            if m.group(1) not in doc:
                errors.append(f"stdlib module missing from docs/STDLIB.md: {m.group(1)}")
    mcp = read_text(root / "mcp" / "anlang_mcp.py") or ""
    m = re.search(r"List\s+(\d+)\s+standard library modules", mcp)
    if not m:
        errors.append("mcp/anlang_mcp.py stdlib module count missing")
    elif int(m.group(1)) != len(modules):
        errors.append(
            f"mcp/anlang_mcp.py stdlib count {m.group(1)} != {len(modules)} modules")
    return errors


def repro_doc_errors(root: Path):
    errors = []
    doc = read_text(root / "docs" / "REPRODUCIBLE_BUILDS.md")
    if doc is None:
        return ["missing docs/REPRODUCIBLE_BUILDS.md"]
    for needle in ("anlang.build-manifest/1", "make repro-manifest-test",
                   "tests/repro_manifest_smoke.py", "debug_info"):
        if needle not in doc:
            errors.append(f"docs/REPRODUCIBLE_BUILDS.md missing {needle!r}")
    compiler = read_text(root / "docs" / "COMPILER.md") or ""
    if "verify-repro-manifest" not in compiler:
        errors.append("docs/COMPILER.md missing verify-repro-manifest")
    makefile = read_text(root / "Makefile") or ""
    if "repro-manifest-test" not in makefile:
        errors.append("Makefile missing repro-manifest-test target")
    if not (root / "tests" / "repro_manifest_smoke.py").is_file():
        errors.append("missing tests/repro_manifest_smoke.py")
    return errors


def bench_evidence_errors(root: Path):
    errors = []
    baseline_path = root / "tests" / "bench" / "baseline.json"
    try:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"invalid tests/bench/baseline.json: {exc}")
        baseline = None
    if isinstance(baseline, dict):
        if not isinstance(baseline.get("expected_output"), str) or not baseline["expected_output"].strip():
            errors.append("tests/bench/baseline.json missing expected_output")
        results = baseline.get("results")
        if not isinstance(results, dict) or "anlang/clang" not in results:
            errors.append("tests/bench/baseline.json missing anlang/clang result")
        else:
            row = results["anlang/clang"]
            if not isinstance(row, dict) or not row.get("output_ok"):
                errors.append("tests/bench/baseline.json anlang/clang result not output_ok")
    size_path = root / "tests" / "bench" / "size_baseline.json"
    try:
        size = json.loads(size_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"invalid tests/bench/size_baseline.json: {exc}")
        size = None
    if isinstance(size, dict):
        if size.get("format") != "anlang-bench-size 1":
            errors.append("size_baseline.json format is not anlang-bench-size 1")
        sres = size.get("results")
        if not isinstance(sres, dict) or not sres:
            errors.append("size_baseline.json has no results")
        else:
            for name, row in sres.items():
                src = row.get("source") if isinstance(row, dict) else None
                if not src or not (root / src).is_file():
                    errors.append(f"size_baseline.json sample {name} source missing: {src!r}")
    bench_doc = read_text(root / "docs" / "BENCHMARKS.md") or ""
    for needle in ("make bench-size", "tests/bench/baseline.json",
                   "tests/bench/size_baseline.json"):
        if needle not in bench_doc:
            errors.append(f"docs/BENCHMARKS.md missing {needle!r}")
    return errors


def windows_evidence_errors(root: Path):
    errors = []
    wins = read_text(root / "docs" / "WINDOWS.md")
    log = read_text(root / "docs" / "WINDOWS_TEST_LOG.md")
    if wins is None or not wins.strip():
        errors.append("missing docs/WINDOWS.md")
    elif "unverified" not in wins:
        errors.append("docs/WINDOWS.md does not mark unverified areas")
    if log is None or not log.strip():
        errors.append("missing docs/WINDOWS_TEST_LOG.md")
    elif "anlangc.exe" not in log or "run.cmd" not in log:
        errors.append("docs/WINDOWS_TEST_LOG.md lacks raw Windows guest commands/output")
    return errors


def windows_current_baseline_status(root: Path):
    """Passed only when a fresh current-baseline Windows VM log is archived."""
    fresh = root / "docs" / "evidence" / "windows" / "current-baseline.log"
    text = read_text(fresh)
    if text is None or not text.strip():
        return "unverified", [
            "no archived current-baseline Windows VM log "
            "(docs/evidence/windows/current-baseline.log)"]
    if "anlangc.exe" not in text or "Windows 10" not in text:
        return "unverified", ["archived Windows log lacks current VM run markers"]
    return "passed", []


def windows_packaging_status(root: Path):
    candidates = sorted((root / "scripts").glob("package_win*")) \
        if (root / "scripts").is_dir() else []
    make_win = read_text(root / "Makefile.win") or ""
    has_dist = bool(re.search(r"^(dist|package-windows|win-dist)\s*:", make_win, re.M))
    if candidates or has_dist:
        return "passed", []
    return "failed", ["no Windows release packaging script or Makefile.win dist target"]


def stdlib_evidence_errors(root: Path):
    errors = []
    doc_path = root / "docs" / "evidence" / "STDLIB_EVIDENCE.md"
    doc = read_text(doc_path)
    if doc is None or not doc.strip():
        return ["missing docs/evidence/STDLIB_EVIDENCE.md"]
    for needle in ("STDLIB_EVIDENCE", "docs/evidence/logs"):
        if needle not in doc:
            errors.append(f"docs/evidence/STDLIB_EVIDENCE.md missing {needle!r}")
    refs = sorted(set(re.findall(r"logs/([A-Za-z0-9_.-]+\.log)", doc)))
    log_dir = root / "docs" / "evidence" / "logs"
    if not log_dir.is_dir():
        errors.append("missing docs/evidence/logs directory")
    else:
        for name in refs:
            p = log_dir / name
            if not p.is_file() or p.stat().st_size == 0:
                errors.append(f"stdlib evidence log missing or empty: docs/evidence/logs/{name}")
        if len(list(log_dir.glob("*.log"))) < 10:
            errors.append("docs/evidence/logs has too few archived logs")
    return errors


def gate_wiring_errors(root: Path):
    errors = []
    for rel in ("docs/RELEASE_READINESS.md", "tests/release-readiness_smoke.py",
                "scripts/release_readiness.py", "scripts/package_deb.py",
                "scripts/package_vsix.py", "BACKLOG_AUDIT.md"):
        if not (root / rel).is_file():
            errors.append(f"missing release gate file: {rel}")
    makefile = read_text(root / "Makefile") or ""
    if "release-readiness-test" not in makefile:
        errors.append("Makefile missing release-readiness-test target")
    if "tests/release-readiness_smoke.py" not in makefile:
        errors.append("Makefile does not invoke tests/release-readiness_smoke.py")
    ci = read_text(root / ".github" / "workflows" / "ci.yml") or ""
    if "make release-readiness-test" not in ci:
        errors.append("CI workflow missing make release-readiness-test step")
    ai = read_text(root / "docs" / "AI_TOOLING.md") or ""
    for needle in ("release-readiness-test", "tests/release-readiness_smoke.py",
                   "docs/RELEASE_READINESS.md"):
        if needle not in ai:
            errors.append(f"docs/AI_TOOLING.md missing {needle!r}")
    sync = read_text(root / "scripts" / "check_sync.py") or ""
    for needle in ("release-readiness-test", "RELEASE_READINESS.md"):
        if needle not in sync:
            errors.append(f"scripts/check_sync.py missing {needle!r}")
    return errors


def vsix_artifact_errors(vsix_path: Path, version: str):
    errors = []
    if not vsix_path.is_file():
        return [f"packaged VSIX missing: {vsix_path}"]
    try:
        with zipfile.ZipFile(vsix_path) as zf:
            names = set(zf.namelist())
            bad = zf.testzip()
            if bad is not None:
                errors.append(f"VSIX corrupt member: {bad}")
            for required in ("[Content_Types].xml", "extension.vsixmanifest",
                             "extension/package.json", "extension/extension.js",
                             "extension/dap.js", "extension/README.md"):
                if required not in names:
                    errors.append(f"VSIX missing {required}")
            if any(n.startswith("extension/test/") for n in names):
                errors.append("VSIX must not include extension/test files")
            if "extension/package.json" in names:
                pkg = json.loads(zf.read("extension/package.json").decode("utf-8"))
                if pkg.get("version") != version:
                    errors.append("VSIX package.json version mismatch")
            if "extension.vsixmanifest" in names:
                manifest = zf.read("extension.vsixmanifest").decode("utf-8")
                if f'Version="{version}"' not in manifest:
                    errors.append("VSIX manifest version mismatch")
    except (OSError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
        errors.append(f"VSIX validation failed: {exc}")
    return errors


def vsix_packaging_status(root: Path):
    script = root / "scripts" / "package_vsix.py"
    if not script.is_file():
        return "failed", ["missing scripts/package_vsix.py"], []
    version, verrs = extension_version_info(root)
    if verrs:
        return "failed", verrs, []
    with tempfile.TemporaryDirectory(prefix="anlangc-vsix-") as tmp:
        proc = subprocess.run(
            [sys.executable, str(script), "--out-dir", tmp],
            cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if proc.returncode != 0:
            return "failed", [f"package_vsix.py failed: {proc.stderr.strip()}"], []
        out = Path(tmp) / f"anlang-{version}.vsix"
        errs = vsix_artifact_errors(out, version)
    return ("passed" if not errs else "failed"), errs, []


def normalize_run_output(interp: str, native: str):
    """Match tests/consistency.py: `anlangc run` prints the returned value."""
    if interp == native:
        return interp
    if interp.startswith(native):
        tail = interp[len(native):].strip()
        if re.fullmatch(r"-?\d+|true|false|unit", tail):
            return interp[:len(native)]
    return None


def deb_packaging_status(root: Path):
    script = root / "scripts" / "package_deb.py"
    if not script.is_file():
        return "failed", ["missing scripts/package_deb.py"], []
    if shutil.which("dpkg-deb") is None:
        return "unverified", ["dpkg-deb not installed"], []
    version, verrs = compiler_version_info(root)
    if verrs or not version:
        return "failed", verrs or ["cannot determine compiler version"], []
    with tempfile.TemporaryDirectory(prefix="anlangc-deb-check-") as tmp:
        out_dir = Path(tmp) / "out"
        proc = subprocess.run(
            [sys.executable, str(script), "--root", str(root),
             "--output-dir", str(out_dir)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if proc.returncode != 0:
            return "failed", [f"package_deb.py failed: {proc.stderr.strip()}"], []
        debs = list(out_dir.glob("anlangc_*.deb"))
        if len(debs) != 1:
            return "failed", ["package_deb.py did not produce one .deb"], []
        deb = debs[0]
        errs = []
        info = subprocess.run(["dpkg-deb", "--info", str(deb)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if info.returncode != 0:
            errs.append(f"dpkg-deb --info failed: {info.stderr.strip()}")
        else:
            for needle in ("Package: anlangc", f"Version: {version}",
                           "Architecture:", "Description:"):
                if needle not in info.stdout:
                    errs.append(f"deb control missing {needle!r}")
        contents = subprocess.run(["dpkg-deb", "--contents", str(deb)],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if contents.returncode != 0:
            errs.append(f"dpkg-deb --contents failed: {contents.stderr.strip()}")
        else:
            for needle in ("usr/lib/anlang/anlangc", "usr/bin/anlangc",
                           "usr/lib/anlang/libanlangrt.so.1",
                           "usr/lib/anlang/libanlangrt.a",
                           "usr/share/doc/anlangc/copyright"):
                if needle not in contents.stdout:
                    errs.append(f"deb contents missing {needle}")
        unpack = Path(tmp) / "unpack"
        unpack.mkdir()
        proc = subprocess.run(["dpkg-deb", "-x", str(deb), str(unpack)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if proc.returncode != 0:
            errs.append(f"dpkg-deb -x failed: {proc.stderr.strip()}")
        else:
            installed = unpack / "usr" / "lib" / "anlang" / "anlangc"
            if not installed.is_file():
                errs.append("unpacked package missing usr/lib/anlang/anlangc")
            else:
                vr = subprocess.run([str(installed), "--version"],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, timeout=30)
                if vr.returncode != 0 or version not in (vr.stdout + vr.stderr):
                    errs.append("unpacked anlangc --version mismatch or failure")
                # Run an end-to-end interpreter + native compile from the package.
                probe = Path(tmp) / "probe.anl"
                probe.write_text(
                    "(anl 1\n"
                    "  (module release.pkg_probe)\n"
                    "  (fn main\n"
                    "    (params)\n"
                    "    (ret u32)\n"
                    "    (effects io)\n"
                    "    (println \"deb-probe-ok\")\n"
                    "    (return (const u32 0))))\n", encoding="utf-8")
                ri = subprocess.run([str(installed), "run", str(probe)],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, timeout=60)
                if ri.returncode != 0 or "deb-probe-ok" not in ri.stdout:
                    errs.append("unpacked anlangc interpreter probe failed")
                exe = Path(tmp) / "probe-bin"
                rb = subprocess.run([str(installed), "build", str(probe), "-o", str(exe)],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, timeout=120)
                if rb.returncode != 0 or not exe.is_file():
                    errs.append("unpacked anlangc native build probe failed: " + rb.stderr.strip())
                else:
                    rn = subprocess.run([str(exe)], stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, text=True, timeout=60)
                    if rn.returncode != 0:
                        errs.append("unpacked anlangc native probe failed")
                    else:
                        norm = normalize_run_output(ri.stdout, rn.stdout)
                        if norm is None:
                            errs.append("unpacked anlangc native probe output mismatch")
    return ("passed" if not errs else "failed"), errs, []


# --------------------------------------------------------------------------
# Audit matrix
# --------------------------------------------------------------------------

def make_item(item_id, area, title, status, evidence, follow_up="-", detail=None):
    return {
        "id": item_id, "area": area, "item": title, "status": status,
        "evidence": evidence, "owner": OWNER, "follow_up": follow_up,
        "detail": list(detail or []),
    }


def evaluate(root: Path, include_packaging: bool = True):
    root = root.resolve()
    items = []

    version, verrs = compiler_version_info(root)
    items.append(make_item(
        "VER-CODE-001", "版本/CHANGELOG",
        "AnLangCode 编译器版本头与 CHANGELOG 一致（semver + Unreleased + 当前版本条目）",
        "passed" if not verrs else "failed",
        ["include/anlangc/version.h", "CHANGELOG.md"], "-", verrs))

    bstatus, berrs = binary_version_info(root, version)
    items.append(make_item(
        "VER-CODE-002", "版本/CHANGELOG",
        "构建产物 build/anlangc --version 与版本头一致",
        bstatus, ["build/anlangc", "include/anlangc/version.h"], "-", berrs))

    _, aerrs = anlang_version_errors(root, version)
    items.append(make_item(
        "VER-ANL-001", "版本/CHANGELOG",
        "AnLang 子模块 VERSION/CHANGELOG 与编译器版本一致",
        "passed" if not aerrs else "failed",
        ["anlang/VERSION", "anlang/CHANGELOG.md"], "-", aerrs))

    _, eerrs = extension_version_info(root)
    items.append(make_item(
        "VER-EXT-001", "版本/CHANGELOG",
        "VS Code 扩展版本（package.json/README/安装示例）一致且未提交 .vsix 产物",
        "passed" if not eerrs else "failed",
        ["editors/vscode/package.json", "README.md", "README.zh-CN.md",
         "editors/vscode/README.md"], "-", eerrs))

    perrs, _ = posix_makefile_info(root)
    items.append(make_item(
        "BLD-001", "构建脚本",
        "POSIX Makefile 源列表/测试与发布目标完整",
        "passed" if not perrs else "failed",
        ["Makefile"], "-", perrs))

    werrs, _ = makefile_win_parity_errors(root)
    items.append(make_item(
        "BLD-002", "构建脚本",
        "Makefile.win 编译器库、运行时与 mbedTLS 源列表与 POSIX Makefile 对齐",
        "passed" if not werrs else "failed",
        ["Makefile.win", "Makefile"], "-", werrs))

    if include_packaging:
        vstatus, verr, _ = vsix_packaging_status(root)
    else:
        vstatus, verr = "unverified", ["packaging check skipped"]
    items.append(make_item(
        "PKG-001", "打包",
        "VSIX 打包脚本可生成并校验扩展包（manifest/入口/版本）",
        vstatus, ["scripts/package_vsix.py", "editors/vscode/package.json"],
        "-", verr))

    if include_packaging:
        dstatus, derr, _ = deb_packaging_status(root)
    else:
        dstatus, derr = "unverified", ["packaging check skipped"]
    items.append(make_item(
        "PKG-002", "打包",
        ".deb 打包脚本可生成并解包验证 anlangc 包（解释器/原生探针）",
        dstatus, ["scripts/package_deb.py"], "-", derr))

    wstatus, werr = windows_packaging_status(root)
    items.append(make_item(
        "PKG-003", "打包",
        "Windows 发布打包产物/脚本（zip/installer）",
        wstatus, ["Makefile.win", "docs/WINDOWS.md"],
        "-" if wstatus == "passed" else "BA-017", werr))

    ci_rows = parse_ci_matrix_rows(root)
    ci_specs = [
        ("CI-CODE-UBUNTU", "CI 矩阵", "Antruly/AnLangCode ubuntu CI 覆盖与最新归档证据",
         "Antruly/AnLangCode", "ubuntu", ["docs/evidence/CI_EVIDENCE.md"]),
        ("CI-CODE-SANITIZERS", "CI 矩阵", "Antruly/AnLangCode sanitizers（ASan/UBSan）覆盖与归档证据",
         "Antruly/AnLangCode", "sanitizers",
         ["docs/evidence/CI_EVIDENCE.md",
          "docs/evidence/ci/anlangcode/50767429057/sanitizers-green.log"]),
        ("CI-CODE-MACOS", "CI 矩阵", "Antruly/AnLangCode macOS job 与 runner 证据",
         "Antruly/AnLangCode", "macos",
         ["docs/evidence/ci/anlangcode/blockers/macos.json"]),
        ("CI-CODE-WINDOWS", "CI 矩阵", "Antruly/AnLangCode Windows job 与 runner 证据",
         "Antruly/AnLangCode", "windows",
         ["docs/evidence/ci/anlangcode/blockers/windows.json"]),
        ("CI-ANLANG-UBUNTU", "CI 矩阵", "Antruly/AnLang ubuntu CI 覆盖与最新归档证据",
         "Antruly/AnLang", "ubuntu",
         ["docs/evidence/ci/anlang/50876171491/docs-fail.log",
          "docs/evidence/ci/anlang/50876171491/stdlib.log"]),
        ("CI-ANLANG-MACOS", "CI 矩阵", "Antruly/AnLang macOS job 与 runner 证据",
         "Antruly/AnLang", "macos",
         ["docs/evidence/ci/anlang/blockers/macos.json"]),
        ("CI-ANLANG-WINDOWS", "CI 矩阵", "Antruly/AnLang Windows job 与 runner 证据",
         "Antruly/AnLang", "windows",
         ["docs/evidence/ci/anlang/blockers/windows.json"]),
        ("CI-ANLANG-SANITIZERS", "CI 矩阵", "Antruly/AnLang sanitizers job 与证据",
         "Antruly/AnLang", "sanitizers",
         ["docs/evidence/ci/anlang/blockers/sanitizers.json"]),
    ]
    for item_id, area, title, repo, platform, evidence in ci_specs:
        st, err = platform_ci_status(root, repo, platform, ci_rows)
        items.append(make_item(
            item_id, area, title, st, evidence,
            "-" if st == "passed" else "BA-016", err))

    cerrs = ci_evidence_errors(root)
    items.append(make_item(
        "CI-EVIDENCE-001", "CI 矩阵",
        "跨平台 CI 证据树通过离线权威校验（拒绝本地模拟日志）",
        "passed" if not cerrs else "failed",
        ["docs/evidence/CI_EVIDENCE.md", "scripts/ci_evidence.py", "docs/evidence/ci"],
        "-", cerrs))

    be = bench_evidence_errors(root)
    items.append(make_item(
        "EVD-BENCH-001", "证据文件",
        "性能/二进制大小基线 JSON 与 docs/BENCHMARKS.md 一致完整",
        "passed" if not be else "failed",
        ["tests/bench/baseline.json", "tests/bench/size_baseline.json",
         "docs/BENCHMARKS.md"], "-", be))

    we = windows_evidence_errors(root)
    items.append(make_item(
        "EVD-WIN-001", "证据文件",
        "Windows 状态矩阵与原始 VM 测试日志文件存在且内容完整",
        "passed" if not we else "failed",
        ["docs/WINDOWS.md", "docs/WINDOWS_TEST_LOG.md"], "-", we))

    wv_status, wv_err = windows_current_baseline_status(root)
    items.append(make_item(
        "WIN-VERIFY-001", "Windows",
        "当前 rebase 基线在 Windows 10 VM 复跑并归档原始输出",
        wv_status, ["docs/WINDOWS.md", "docs/WINDOWS_TEST_LOG.md"],
        "-" if wv_status == "passed" else "BA-017", wv_err))

    se = stdlib_evidence_errors(root)
    items.append(make_item(
        "EVD-STDLIB-001", "证据文件",
        "标准库证据仪表盘与 docs/evidence/logs 日志引用一致",
        "passed" if not se else "failed",
        ["docs/evidence/STDLIB_EVIDENCE.md", "docs/evidence/logs"], "-", se))

    sec = security_doc_errors(root)
    items.append(make_item(
        "DOC-SEC-001", "文档/安全",
        "AnLangCode 与 AnLang 安全策略含支持版本/私下报告/安全边界",
        "passed" if not sec else "failed",
        ["SECURITY.md", "anlang/SECURITY.md"], "-", sec))

    legal = legal_doc_errors(root)
    items.append(make_item(
        "DOC-LEGAL-001", "文档/安全",
        "许可证、贡献/治理/行为准则、免责声明与第三方声明文件齐全",
        "passed" if not legal else "failed",
        ["LICENSE", "DISCLAIMER.md", "THIRD_PARTY_NOTICES.md",
         "anlang/DISCLAIMER.md"], "-", legal))

    limits = known_limits_errors(root)
    items.append(make_item(
        "DOC-LIMITS-001", "文档/安全",
        "已知限制与当前状态（README 差距/状态、Windows 未验证标记）",
        "passed" if not limits else "failed",
        ["README.md", "README.zh-CN.md", "docs/WINDOWS.md",
         "docs/LANGUAGE_COMPLETION.md"], "-", limits))

    sync = stdlib_sync_errors(root)
    items.append(make_item(
        "DOC-SYNC-001", "文档/安全",
        "docs/STDLIB.md 与 anlang/docs/STDLIB.md 字节一致且 MCP 模块计数匹配",
        "passed" if not sync else "failed",
        ["docs/STDLIB.md", "anlang/docs/STDLIB.md", "mcp/anlang_mcp.py"],
        "-", sync))

    repro = repro_doc_errors(root)
    items.append(make_item(
        "DOC-REPRO-001", "文档/安全",
        "可复现构建文档/门禁/测试引用一致",
        "passed" if not repro else "failed",
        ["docs/REPRODUCIBLE_BUILDS.md", "tests/repro_manifest_smoke.py"],
        "-", repro))

    wiring = gate_wiring_errors(root)
    items.append(make_item(
        "DOC-GATE-001", "文档/安全",
        "发布就绪门禁接入 Makefile/CI/AI_TOOLING/check_sync 且 RELEASE_READINESS.md 存在",
        "passed" if not wiring else "failed",
        ["Makefile", ".github/workflows/ci.yml", "docs/AI_TOOLING.md",
         "scripts/check_sync.py", "docs/RELEASE_READINESS.md"], "-", wiring))

    return items


# --------------------------------------------------------------------------
# Audit doc parsing/validation
# --------------------------------------------------------------------------

def parse_audit_table(text: str):
    lines = text.splitlines()
    header_idx = None
    for i, line in enumerate(lines):
        if not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells == TABLE_HEADER:
            header_idx = i
            break
    if header_idx is None:
        return None, ["docs/RELEASE_READINESS.md missing audit table header"]
    rows = []
    i = header_idx + 1
    if i < len(lines) and re.fullmatch(r"\|(?:\s*:?-{3,}:?\s*\|)+", lines[i].strip()):
        i += 1
    while i < len(lines) and lines[i].lstrip().startswith("|"):
        line = lines[i].strip()
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) != len(TABLE_HEADER):
            return None, [f"RELEASE_READINESS.md table row has {len(cells)} columns, expected 7"]
        rows.append(dict(zip(TABLE_HEADER, cells)))
        i += 1
    if not rows:
        return None, ["RELEASE_READINESS.md audit table has no rows"]
    return rows, []


def validate_release_doc(root: Path, items):
    root = root.resolve()
    errors = []
    doc_path = root / DOC_REL
    text = read_text(doc_path)
    if text is None:
        return [f"missing {DOC_REL}"]
    for needle in ("make release-readiness-test", "passed", "failed", "unverified"):
        if needle not in text:
            errors.append(f"{DOC_REL} missing {needle!r}")
    # Relative markdown links must resolve.
    for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", text):
        if target.startswith(("http://", "https://", "mailto:")):
            continue
        path = (doc_path.parent / target).resolve()
        try:
            path.relative_to(root)
        except ValueError:
            errors.append(f"{DOC_REL} link escapes repository: {target}")
            continue
        if not path.exists():
            errors.append(f"{DOC_REL} broken link: {target}")
    rows, perrs = parse_audit_table(text)
    errors.extend(perrs)
    if rows is None:
        return errors
    expected = {it["id"]: it for it in items}
    seen = set()
    backlog = read_text(root / BACKLOG_REL) or ""
    for row in rows:
        item_id = row["ID"].strip("` ")
        if item_id in seen:
            errors.append(f"{DOC_REL}: duplicate audit row {item_id}")
        seen.add(item_id)
        if item_id not in expected:
            errors.append(f"{DOC_REL}: unknown audit id {item_id}")
            continue
        exp = expected[item_id]
        status = row["Status"].strip("` ")
        if status not in STATUSES:
            errors.append(f"{DOC_REL}: {item_id} invalid status {status!r}")
            continue
        if status != exp["status"]:
            detail = "; ".join(exp["detail"]) if exp["detail"] else ""
            errors.append(
                f"{DOC_REL}: {item_id} claims {status} but repository facts say "
                f"{exp['status']}" + (f" ({detail})" if detail else ""))
        if not row["Owner"].strip() or row["Owner"].strip() in ("-", "TBD", "TODO"):
            errors.append(f"{DOC_REL}: {item_id} owner missing")
        if not row["Item"].strip() or not row["Area"].strip():
            errors.append(f"{DOC_REL}: {item_id} area/item missing")
        evidence = re.findall(r"`([^`]+)`", row["Evidence"])
        if not evidence:
            errors.append(f"{DOC_REL}: {item_id} has no backticked evidence path")
        for token in evidence:
            token = token.strip()
            if token.startswith("/") or ".." in Path(token).parts:
                errors.append(f"{DOC_REL}: {item_id} unsafe evidence path {token!r}")
                continue
            target = (root / token).resolve()
            try:
                target.relative_to(root)
            except ValueError:
                errors.append(f"{DOC_REL}: {item_id} evidence escapes repository {token!r}")
                continue
            if not target.exists():
                errors.append(f"{DOC_REL}: {item_id} evidence path missing: {token}")
            elif target.is_file() and target.stat().st_size == 0:
                errors.append(f"{DOC_REL}: {item_id} evidence file empty: {token}")
        follow_up = row["Follow-up"].strip().strip("`")
        if status == "passed":
            if exp["follow_up"] != "-":
                errors.append(f"{DOC_REL}: {item_id} passed but evaluator expects follow-up")
            if follow_up not in ("-", "", "n/a", "N/A"):
                errors.append(f"{DOC_REL}: passed item {item_id} should use '-' follow-up")
        else:
            if not re.fullmatch(r"BA-\d+", follow_up):
                errors.append(
                    f"{DOC_REL}: non-passed {item_id} needs a BA-NNN backlog follow-up")
            elif not re.search(rf"^###\s+{re.escape(follow_up)}\b", backlog, re.M):
                errors.append(
                    f"{DOC_REL}: {item_id} follow-up {follow_up} missing from {BACKLOG_REL}")
    missing = sorted(set(expected) - seen)
    if missing:
        errors.append(f"{DOC_REL}: missing audit rows: " + ", ".join(missing))
    return errors


def cmd_validate(args):
    root = Path(args.root).resolve()
    items = evaluate(root, include_packaging=not args.skip_packaging)
    errors = validate_release_doc(root, items)
    if errors:
        print("release readiness check failed:", file=sys.stderr)
        for err in errors:
            print(f" - {err}", file=sys.stderr)
        return 1
    counts = {s: sum(1 for it in items if it["status"] == s) for s in STATUSES}
    for it in items:
        detail = (" — " + "; ".join(it["detail"])) if it["detail"] else ""
        print(f"{it['id']}: {it['status']} ({it['owner']}, follow-up {it['follow_up']}){detail}")
    print(f"release readiness gate ok: {len(items)} items, "
          f"{counts['passed']} passed, {counts['failed']} failed, "
          f"{counts['unverified']} unverified")
    return 0


def cmd_status(args):
    root = Path(args.root).resolve()
    items = evaluate(root, include_packaging=not args.skip_packaging)
    if args.json:
        print(json.dumps(items, indent=2, ensure_ascii=False))
        return 0
    for it in items:
        print(f"{it['id']}\t{it['status']}\t{'; '.join(it['detail'])}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_val = sub.add_parser("validate", help="validate docs/RELEASE_READINESS.md and evidence")
    p_val.add_argument("--root", default=str(ROOT))
    p_val.add_argument("--skip-packaging", action="store_true",
                       help="skip VSIX/deb packaging subprocess checks (tests only)")
    p_val.set_defaults(func=cmd_validate)
    p_status = sub.add_parser("status", help="print computed audit item statuses")
    p_status.add_argument("--root", default=str(ROOT))
    p_status.add_argument("--json", action="store_true")
    p_status.add_argument("--skip-packaging", action="store_true")
    p_status.set_defaults(func=cmd_status)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
