#!/usr/bin/env python3
"""Positive, negative and boundary checks for the cross-platform CI evidence gate.

The real evidence tree is validated first. Every negative case mutates an
isolated copy under a temporary directory and must be rejected by the offline
validator, including locally simulated macOS/Windows logs.
"""
import contextlib
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC_REL = Path("docs/evidence/CI_EVIDENCE.md")
EVIDENCE_REL = Path("docs/evidence")
SPEC = importlib.util.spec_from_file_location("ci_evidence", ROOT / "scripts" / "ci_evidence.py")
if SPEC is None or SPEC.loader is None:
    raise SystemExit("cannot load scripts/ci_evidence.py")
CI_EVIDENCE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CI_EVIDENCE)
MAX_BYTES = CI_EVIDENCE.MAX_EVIDENCE_BYTES


def fail(msg, details=None):
    print("FAIL:", msg)
    if details:
        print(details if isinstance(details, str) else "\n".join(details))
    sys.exit(1)


def prepare(td: Path, name: str) -> Path:
    root = td / name
    shutil.copytree(ROOT / EVIDENCE_REL, root / EVIDENCE_REL)
    return root


def validate_quiet(root: Path):
    with contextlib.redirect_stdout(io.StringIO()):
        return CI_EVIDENCE.validate(root)


def expect_error(td: Path, name: str, mutate, needle: str):
    root = prepare(td, name)
    mutate(root)
    errors = validate_quiet(root)
    if not errors:
        fail(f"negative case unexpectedly passed: {name}")
    joined = "\n".join(errors)
    if needle not in joined:
        fail(f"negative case {name} missing diagnostic {needle!r}", joined[:4000])


def edit_doc(root: Path, transform):
    p = root / DOC_REL
    text = p.read_text(encoding="utf-8")
    new = transform(text)
    if new == text:
        fail(f"doc mutation made no change for {p}")
    p.write_text(new, encoding="utf-8")


def edit_json(path: Path, **updates):
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(updates)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def main():
    # --- positive: the checked-in real-run evidence passes ---------------
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "ci_evidence.py"),
                           "validate"], cwd=str(ROOT),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    if proc.returncode != 0 or "ci evidence ok:" not in out:
        fail("checked-in evidence validation failed", out + err)
    if "real platforms: macos, sanitizers, ubuntu, windows" not in out:
        fail("checked-in evidence lacks real macOS/Windows/sanitizer platform coverage", out)
    print("ok: positive real-run evidence tree accepted")
    errors = validate_quiet(ROOT)
    if errors:
        fail("imported validator disagrees with CLI", "\n".join(errors))

    # Each matrix row must be backed by real metadata/log files or an explicit blocker.
    doc_path = ROOT / DOC_REL
    doc_text = doc_path.read_text(encoding="utf-8")
    for repo in CI_EVIDENCE.REPOS:
        if repo not in doc_text:
            fail(f"matrix missing repo {repo}")
    for platform in CI_EVIDENCE.PLATFORMS:
        if f"| {platform} |" not in doc_text:
            fail(f"matrix missing platform column value {platform}")
    for rel in (
        "docs/evidence/ci/anio/50632499574/macos.json",
        "docs/evidence/ci/anio/50632499574/windows.log",
        "docs/evidence/ci/anlangcode/50767429057/sanitizers-green.log",
        "docs/evidence/ci/anlang/50876171491/stdlib.log",
    ):
        if not (ROOT / rel).is_file():
            fail(f"expected real evidence file missing: {rel}")
    print("ok: matrix coverage and archived logs present")

    with tempfile.TemporaryDirectory(prefix="ci-evidence-smoke-") as tmp:
        td = Path(tmp)

        # --- negative: document / matrix integrity -----------------------
        expect_error(td, "missing_doc",
                     lambda r: (r / DOC_REL).unlink(),
                     "evidence file missing: docs/evidence/CI_EVIDENCE.md")
        def drop_anlangcode_macos(root: Path):
            edit_doc(root, lambda t: "\n".join(
                line for line in t.splitlines()
                if not line.startswith("| Antruly/AnLangCode | macos |")) + "\n")
        expect_error(td, "missing_platform", drop_anlangcode_macos,
                     "platform coverage missing for Antruly/AnLangCode: ['macos']")
        expect_error(td, "invalid_url",
                     lambda r: edit_doc(
                         r, lambda t: t.replace(
                             "https://github.com/Antruly/anio/actions/runs/50875751852",
                             "http://example.invalid/actions/runs/50875751852", 1)),
                     "malformed run URL")
        expect_error(td, "broken_link",
                     lambda r: edit_doc(
                         r, lambda t: t.replace(
                             "ci/anio/50875751852/ubuntu.json",
                             "ci/anio/50875751852/missing.json")),
                     "linked file missing")
        expect_error(td, "path_traversal",
                     lambda r: edit_doc(
                         r, lambda t: t.replace(
                             "ci/anio/50875751852/ubuntu.json",
                             "../README.md")),
                     "parent traversal rejected")
        expect_error(td, "invalid_sha",
                     lambda r: edit_doc(
                         r, lambda t: t.replace(
                             "| Antruly/anio | ubuntu | Build and test (ubuntu-latest) | 2e98884193e95f8ba042f306d13c0082280e7d1f",
                             "| Antruly/anio | ubuntu | Build and test (ubuntu-latest) | deadbeef")),
                     "invalid commit SHA")
        expect_error(td, "unknown_platform",
                     lambda r: edit_doc(
                         r, lambda t: t.replace(
                             "| Antruly/anio | ubuntu | Build and test (ubuntu-latest) | 2e98884193e95f8ba042f306d13c0082280e7d1f",
                             "| Antruly/anio | solaris | Build and test (ubuntu-latest) | 2e98884193e95f8ba042f306d13c0082280e7d1f")),
                     "unknown platform")
        expect_error(td, "invalid_conclusion",
                     lambda r: edit_doc(
                         r, lambda t: t.replace(
                             "| Antruly/anio | ubuntu | Build and test (ubuntu-latest) | 2e98884193e95f8ba042f306d13c0082280e7d1f | success |",
                             "| Antruly/anio | ubuntu | Build and test (ubuntu-latest) | 2e98884193e95f8ba042f306d13c0082280e7d1f | maybe |")),
                     "invalid conclusion")
        expect_error(td, "missing_evidence_file",
                     lambda r: (r / "docs/evidence/ci/anio/50632499574/windows.log").unlink(),
                     "linked file missing")
        print("ok: document, matrix and link negatives rejected")

        # --- negative: macOS/Windows local simulation is rejected --------
        macos_meta = Path("docs/evidence/ci/anio/50632499574/macos.json")
        macos_log = Path("docs/evidence/ci/anio/50632499574/macos.log")
        expect_error(td, "local_source",
                     lambda r: edit_json(r / macos_meta, source="local-simulated"),
                     "non-GitHub source rejected")
        expect_error(td, "local_source_command",
                     lambda r: edit_json(r / macos_meta, source_command="python3 local_run.py"),
                     "source_command must be gh run view/download")

        def fake_macos_log(root: Path):
            meta_path = root / macos_meta
            log_path = root / macos_log
            fake = b"local macos simulation: all tests passed\n"
            log_path.write_bytes(fake)
            edit_json(meta_path, evidence_bytes=len(fake),
                      evidence_sha256=CI_EVIDENCE.sha256(fake))
        expect_error(td, "local_macos_log", fake_macos_log,
                     "local simulation rejected")

        def fake_windows_log(root: Path):
            meta_path = root / "docs/evidence/ci/anio/50632499574/windows.json"
            log_path = root / "docs/evidence/ci/anio/50632499574/windows.log"
            fake = b"2026-12-22T00:00:00Z pretending to be windows\n"
            log_path.write_bytes(fake)
            edit_json(meta_path, evidence_bytes=len(fake),
                      evidence_sha256=CI_EVIDENCE.sha256(fake))
        expect_error(td, "local_windows_log", fake_windows_log,
                     "local simulation rejected")
        print("ok: simulated macOS/Windows logs and non-gh sources rejected")

        # --- negative: metadata/hash/archive integrity -------------------
        expect_error(td, "hash_mismatch",
                     lambda r: edit_json(r / macos_meta, evidence_sha256="0" * 64),
                     "evidence_sha256 mismatch")
        expect_error(td, "conclusion_mismatch",
                     lambda r: edit_json(r / macos_meta, conclusion="failure"),
                     "conclusion mismatch")
        expect_error(td, "sha_mismatch",
                     lambda r: edit_json(r / macos_meta, head_sha="0" * 40),
                     "head_sha mismatch")
        expect_error(td, "missing_meta_field",
                     lambda r: (lambda p: p.write_text(
                         json.dumps({k: v for k, v in json.loads(p.read_text()).items()
                                     if k != "source"}, indent=2)))(r / macos_meta),
                     "missing metadata fields")
        expect_error(td, "blocked_reason",
                     lambda r: edit_json(
                         r / "docs/evidence/ci/anlangcode/blockers/macos.json",
                         reason=""),
                     "reason missing or too short")
        expect_error(td, "blocked_snapshot_sha",
                     lambda r: edit_json(
                         r / "docs/evidence/ci/anlangcode/blockers/macos.json",
                         workflow_sha256="f" * 64),
                     "workflow_sha256 mismatch")

        def binary_log(root: Path):
            log_path = root / macos_log
            data = log_path.read_bytes() + b"\x00\x01"
            log_path.write_bytes(data)
            edit_json(root / macos_meta, evidence_bytes=len(data),
                      evidence_sha256=CI_EVIDENCE.sha256(data))
        expect_error(td, "binary_evidence", binary_log, "binary")

        def oversized_log(root: Path):
            log_path = root / macos_log
            data = log_path.read_bytes() + b"x" * (MAX_BYTES + 1)
            log_path.write_bytes(data)
        expect_error(td, "oversized_evidence", oversized_log, "too large")
        print("ok: metadata, hash, blocker and binary/size negatives rejected")

        # --- boundary: exact 256 KiB evidence file is accepted ------------
        boundary_meta = Path("docs/evidence/ci/anlangcode/50870413331/build-fail.json")
        meta_path = ROOT / boundary_meta
        meta_obj = json.loads(meta_path.read_text(encoding="utf-8"))
        base_log_rel = Path(meta_obj["evidence_file"])
        base_log = (ROOT / base_log_rel).read_bytes()
        if len(base_log) >= MAX_BYTES:
            fail("boundary fixture log already at/over limit")

        def pad_log(root: Path, size: int):
            log_path = root / base_log_rel
            data = (root / base_log_rel).read_bytes()
            data = data + b" " * (size - len(data))
            log_path.write_bytes(data)
            edit_json(root / boundary_meta, evidence_bytes=len(data),
                      evidence_sha256=CI_EVIDENCE.sha256(data))

        root_ok = prepare(td, "boundary_exact")
        pad_log(root_ok, MAX_BYTES)
        errs = validate_quiet(root_ok)
        if errs:
            fail("boundary exact-limit evidence was rejected", "\n".join(errs))
        root_bad = prepare(td, "boundary_over")
        pad_log(root_bad, MAX_BYTES + 1)
        errs = validate_quiet(root_bad)
        if not any("too large" in e for e in errs):
            fail("boundary over-limit evidence was not rejected", "\n".join(errs))
        print("ok: 256 KiB exact/over boundary handled")

    print("ci crossplatform evidence smoke ok")


if __name__ == "__main__":
    main()
