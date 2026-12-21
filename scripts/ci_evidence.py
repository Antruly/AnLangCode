#!/usr/bin/env python3
"""Collect and validate authoritative cross-platform GitHub Actions evidence.

The validator is offline: it checks docs/evidence/CI_EVIDENCE.md against the
downloaded run metadata/logs and rejects locally simulated macOS/Windows results.
The collector commands use the GitHub CLI (`gh run view`) to download real run
metadata and job logs.
"""
import argparse
import datetime
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPOS = ("Antruly/anio", "Antruly/AnLangCode", "Antruly/AnLang")
SLUGS = {"Antruly/anio": "anio", "Antruly/AnLangCode": "anlangcode", "Antruly/AnLang": "anlang"}
PLATFORMS = ("ubuntu", "macos", "windows", "sanitizers")
ACTUAL_CONCLUSIONS = ("success", "failure", "cancelled", "skipped", "neutral", "timed_out")
BLOCKED = "blocked"
SCHEMA = "ci-evidence/v1"
MAX_EVIDENCE_BYTES = 256 * 1024
DOC_REL = "docs/evidence/CI_EVIDENCE.md"
CI_DIR_REL = "docs/evidence/ci"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z")
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)\s]+)\)")
ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$")
JOB_URL_RE = re.compile(r"^https://github\.com/(Antruly/(?:anio|AnLangCode|AnLang))/actions/runs/(\d+)/job/(\d+)$")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def slug_for(repo: str) -> str:
    return SLUGS[repo]


def run_url_re(repo: str) -> re.Pattern:
    return re.compile(rf"^https://github\.com/{re.escape(repo)}/actions/runs/(\d+)$")


def rel_path(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def read_text_file(path: Path, rel: str, errors: list) -> str | None:
    if not path.is_file():
        errors.append(f"evidence file missing: {rel}")
        return None
    data = path.read_bytes()
    if len(data) > MAX_EVIDENCE_BYTES:
        errors.append(f"evidence file too large ({len(data)} > {MAX_EVIDENCE_BYTES} bytes): {rel}")
        return None
    if b"\x00" in data:
        errors.append(f"evidence file is binary (contains NUL): {rel}")
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        errors.append(f"evidence file is not UTF-8 ({exc}): {rel}")
        return None
    if not text.strip():
        errors.append(f"evidence file is empty: {rel}")
        return None
    return text


def load_json(path: Path, rel: str, errors: list) -> dict | None:
    text = read_text_file(path, rel, errors)
    if text is None:
        return None
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        errors.append(f"invalid JSON in {rel}: {exc}")
        return None
    if not isinstance(obj, dict):
        errors.append(f"evidence JSON must be an object: {rel}")
        return None
    return obj


def safe_link_target(doc: Path, target: str, root: Path, errors: list, label: str) -> Path | None:
    if target.startswith(("http://", "https://", "mailto:")):
        return None
    if "\\" in target or target.startswith("/"):
        errors.append(f"{label}: absolute or backslash link rejected: {target}")
        return None
    candidate = (doc.parent / target).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        errors.append(f"{label}: link escapes repository: {target}")
        return None
    if ".." in Path(target).parts:
        errors.append(f"{label}: parent traversal rejected: {target}")
        return None
    if not candidate.is_file():
        errors.append(f"{label}: linked file missing: {target}")
        return None
    return candidate


def validate_actual_row(row, doc: Path, root: Path, errors: list) -> tuple[bool, dict | None, Path | None]:
    repo, platform, job, sha, conclusion, url, evidence, notes = row
    row_label = f"{repo} {platform} {job!r}"
    if conclusion not in ACTUAL_CONCLUSIONS:
        errors.append(f"{row_label}: invalid conclusion {conclusion!r}")
        return False, None, None
    m = run_url_re(repo).match(url)
    if not m:
        errors.append(f"{row_label}: malformed run URL {url!r}")
        return False, None, None
    run_id = int(m.group(1))
    links = LINK_RE.findall(evidence)
    if not links:
        errors.append(f"{row_label}: evidence cell has no links")
        return False, None, None
    json_links = [l for l in links if l.endswith(".json")]
    log_links = [l for l in links if l.endswith(".log")]
    if len(json_links) != 1 or len(log_links) != 1:
        errors.append(f"{row_label}: evidence cell must link one .json metadata and one .log file")
        return False, None, None
    meta_path = safe_link_target(doc, json_links[0], root, errors, row_label)
    log_path = safe_link_target(doc, log_links[0], root, errors, row_label)
    if meta_path is None or log_path is None:
        return False, None, None
    evidence_root = (root / CI_DIR_REL).resolve()
    for p in (meta_path, log_path):
        try:
            p.relative_to(evidence_root)
        except ValueError:
            errors.append(f"{row_label}: evidence file must live under {CI_DIR_REL}: {rel_path(p, root)}")
            return False, None, None
    meta_rel = rel_path(meta_path, root)
    meta = load_json(meta_path, meta_rel, errors)
    if meta is None:
        return False, None, None
    required = ("schema", "repo", "platform", "job", "run_id", "job_id", "head_sha",
                "conclusion", "run_url", "job_url", "runner_labels", "source",
                "source_command", "evidence_file", "evidence_bytes", "evidence_sha256",
                "full_log_bytes", "full_log_sha256", "excerpt", "collected_at")
    missing = [k for k in required if k not in meta]
    if missing:
        errors.append(f"{meta_rel}: missing metadata fields: {missing}")
        return False, meta, log_path
    if meta["schema"] != SCHEMA:
        errors.append(f"{meta_rel}: unsupported schema {meta['schema']!r}")
    if meta["repo"] != repo:
        errors.append(f"{meta_rel}: repo mismatch ({meta['repo']!r} != {repo!r})")
    if meta["platform"] != platform:
        errors.append(f"{meta_rel}: platform mismatch ({meta['platform']!r} != {platform!r})")
    if meta["job"] != job:
        errors.append(f"{meta_rel}: job mismatch ({meta['job']!r} != {job!r})")
    if meta["head_sha"] != sha:
        errors.append(f"{meta_rel}: head_sha mismatch ({meta['head_sha']!r} != {sha!r})")
    if not SHA_RE.match(str(meta["head_sha"])):
        errors.append(f"{meta_rel}: invalid head_sha {meta['head_sha']!r}")
    if meta["conclusion"] != conclusion:
        errors.append(f"{meta_rel}: conclusion mismatch ({meta['conclusion']!r} != {conclusion!r})")
    if meta["run_url"] != url:
        errors.append(f"{meta_rel}: run_url mismatch ({meta['run_url']!r} != {url!r})")
    if meta["run_id"] != run_id:
        errors.append(f"{meta_rel}: run_id mismatch ({meta['run_id']!r} != {run_id})")
    if not isinstance(meta["job_id"], int) or meta["job_id"] <= 0:
        errors.append(f"{meta_rel}: invalid job_id {meta['job_id']!r}")
    expected_job_url = f"https://github.com/{repo}/actions/runs/{run_id}/job/{meta['job_id']}"
    if meta["job_url"] != expected_job_url:
        errors.append(f"{meta_rel}: job_url mismatch ({meta['job_url']!r} != {expected_job_url!r})")
    if not JOB_URL_RE.match(str(meta["job_url"])):
        errors.append(f"{meta_rel}: malformed job URL {meta['job_url']!r}")
    if not isinstance(meta["runner_labels"], list) or not meta["runner_labels"]:
        errors.append(f"{meta_rel}: runner_labels must be a non-empty list")
    else:
        labels = " ".join(str(x).lower() for x in meta["runner_labels"])
        expected_os = "macos" if platform == "macos" else "windows" if platform == "windows" else "ubuntu"
        if expected_os not in labels:
            errors.append(f"{meta_rel}: runner_labels {meta['runner_labels']!r} do not match platform {platform}")
    if meta["source"] != "github-actions-run-log":
        errors.append(f"{meta_rel}: non-GitHub source rejected: {meta['source']!r}")
    cmd = str(meta["source_command"])
    if not (cmd.startswith("gh run view ") or cmd.startswith("gh run download ")):
        errors.append(f"{meta_rel}: source_command must be gh run view/download: {cmd!r}")
    if not meta["evidence_file"].endswith(".log"):
        errors.append(f"{meta_rel}: evidence_file must point to a .log file")
    if meta["evidence_file"] != rel_path(log_path, root):
        errors.append(f"{meta_rel}: evidence_file mismatch ({meta['evidence_file']!r} != {rel_path(log_path, root)!r})")
    if not isinstance(meta["excerpt"], bool):
        errors.append(f"{meta_rel}: excerpt must be boolean")
    if not isinstance(meta["full_log_bytes"], int) or meta["full_log_bytes"] <= 0:
        errors.append(f"{meta_rel}: invalid full_log_bytes {meta['full_log_bytes']!r}")
    if not re.fullmatch(r"[0-9a-f]{64}", str(meta["full_log_sha256"])):
        errors.append(f"{meta_rel}: invalid full_log_sha256")
    if not ISO_RE.match(str(meta["collected_at"])):
        errors.append(f"{meta_rel}: invalid collected_at {meta['collected_at']!r}")

    log_rel = rel_path(log_path, root)
    log_text = read_text_file(log_path, log_rel, errors)
    if log_text is None:
        return False, meta, log_path
    log_bytes = log_path.read_bytes()
    if meta["evidence_bytes"] != len(log_bytes):
        errors.append(f"{meta_rel}: evidence_bytes mismatch ({meta['evidence_bytes']} != {len(log_bytes)})")
    if meta["evidence_sha256"] != sha256(log_bytes):
        errors.append(f"{meta_rel}: evidence_sha256 mismatch for {log_rel}")
    if not meta["excerpt"] and meta["full_log_sha256"] != meta["evidence_sha256"]:
        errors.append(f"{meta_rel}: non-excerpt full_log_sha256 must equal evidence_sha256")
    # A real GitHub Actions job log carries runner headers and timestamps. Local
    # stand-ins cannot satisfy these structural markers.
    for needle, why in (
        ("Current runner version:", "GitHub Actions runner header"),
        ("Complete job name:", "GitHub Actions job name header"),
    ):
        if needle not in log_text:
            errors.append(f"{log_rel}: missing {why} ({needle!r}); local simulation rejected")
    if job not in log_text:
        errors.append(f"{log_rel}: missing job name {job!r}")
    if not TIME_RE.search(log_text):
        errors.append(f"{log_rel}: missing GitHub Actions UTC timestamp markers; local simulation rejected")
    if platform == "macos":
        if "macOS" not in log_text or "Operating System" not in log_text:
            errors.append(f"{log_rel}: missing macOS runner operating-system markers; local simulation rejected")
    elif platform == "windows":
        if not re.search(r"Microsoft Windows|Windows Server|windows-20", log_text) or "Operating System" not in log_text:
            errors.append(f"{log_rel}: missing Windows runner operating-system markers; local simulation rejected")
    elif platform == "ubuntu":
        if not re.search(r"Ubuntu|ubuntu-24", log_text) or "Operating System" not in log_text:
            errors.append(f"{log_rel}: missing Ubuntu runner operating-system markers; local simulation rejected")
    elif platform == "sanitizers":
        if not re.search(r"(?i)sanitiz|addresssanitizer|ubsan|make sanitize", log_text):
            errors.append(f"{log_rel}: missing sanitizer markers")
    return True, meta, log_path


def validate_blocked_row(row, doc: Path, root: Path, errors: list) -> bool:
    repo, platform, job, sha, conclusion, url, evidence, notes = row
    row_label = f"{repo} {platform} {job!r}"
    if not SHA_RE.match(sha):
        errors.append(f"{row_label}: invalid commit SHA {sha!r}")
    m = run_url_re(repo).match(url)
    if not m:
        errors.append(f"{row_label}: malformed run URL {url!r}")
        return False
    run_id = int(m.group(1))
    links = LINK_RE.findall(evidence)
    if not links:
        errors.append(f"{row_label}: blocked evidence cell has no links")
        return False
    json_links = [l for l in links if l.endswith(".json")]
    if len(json_links) != 1:
        errors.append(f"{row_label}: blocked row must link one .json blocker file")
        return False
    bpath = safe_link_target(doc, json_links[0], root, errors, row_label)
    if bpath is None:
        return False
    evidence_root = (root / CI_DIR_REL).resolve()
    try:
        bpath.relative_to(evidence_root)
    except ValueError:
        errors.append(f"{row_label}: blocker file must live under {CI_DIR_REL}: {rel_path(bpath, root)}")
        return False
    rel = rel_path(bpath, root)
    data = load_json(bpath, rel, errors)
    if data is None:
        return False
    if data.get("schema") != SCHEMA:
        errors.append(f"{rel}: unsupported schema {data.get('schema')!r}")
    if data.get("repo") != repo or data.get("platform") != platform:
        errors.append(f"{rel}: repo/platform mismatch with matrix row")
    if data.get("status") != BLOCKED:
        errors.append(f"{rel}: blocker status must be {BLOCKED!r}")
    blocker = data.get("blocker")
    if not isinstance(blocker, str) or not re.fullmatch(r"[a-z0-9_]+", blocker):
        errors.append(f"{rel}: invalid blocker id {blocker!r}")
    reason = data.get("reason")
    if not isinstance(reason, str) or len(reason.strip()) < 30:
        errors.append(f"{rel}: blocker reason missing or too short")
    if data.get("checked_ref") != sha or not SHA_RE.match(str(data.get("checked_ref"))):
        errors.append(f"{rel}: checked_ref mismatch with matrix SHA")
    if data.get("checked_run_url") != url:
        errors.append(f"{rel}: checked_run_url mismatch with matrix URL")
    if data.get("checked_run_id") != run_id:
        errors.append(f"{rel}: checked_run_id mismatch with matrix URL")
    if not ISO_RE.match(str(data.get("checked_at"))):
        errors.append(f"{rel}: invalid checked_at")
    snap_rel = str(data.get("workflow_snapshot", ""))
    if not snap_rel.startswith(CI_DIR_REL + "/"):
        errors.append(f"{rel}: workflow_snapshot must be under {CI_DIR_REL}/")
        return False
    snap = (root / snap_rel).resolve()
    try:
        snap.relative_to(root.resolve())
    except ValueError:
        errors.append(f"{rel}: workflow snapshot escapes repository")
        return False
    snap_text = read_text_file(snap, snap_rel, errors)
    if snap_text is None:
        return False
    snap_bytes = snap.read_bytes()
    if data.get("workflow_sha256") != sha256(snap_bytes):
        errors.append(f"{rel}: workflow_sha256 mismatch for {snap_rel}")
    if data.get("workflow_bytes") != len(snap_bytes):
        errors.append(f"{rel}: workflow_bytes mismatch for {snap_rel}")
    if not str(data.get("workflow_path", "")).strip():
        errors.append(f"{rel}: workflow_path missing")
    if not notes.strip():
        errors.append(f"{row_label}: blocked row needs a short note")
    return True


def parse_matrix(doc_path: Path, doc_text: str, errors: list):
    rows = []
    for lineno, line in enumerate(doc_text.splitlines(), 1):
        if not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 8:
            errors.append(f"{DOC_REL}:{lineno}: matrix row must have 8 columns, got {len(cells)}")
            continue
        if cells[0] in REPOS:
            rows.append((lineno, tuple(cells)))
    if not rows:
        errors.append(f"{DOC_REL}: no platform matrix rows found")
    return rows


def validate(root: Path) -> list:
    errors: list = []
    doc = root / DOC_REL
    doc_text = read_text_file(doc, DOC_REL, errors)
    if doc_text is None:
        return errors
    if "make ci-evidence-test" not in doc_text:
        errors.append(f"{DOC_REL}: must document the make ci-evidence-test gate")
    # Verify every local markdown link in the evidence document resolves.
    for target in LINK_RE.findall(doc_text):
        if target.startswith(("http://", "https://", "mailto:")):
            continue
        safe_link_target(doc, target, root, errors, DOC_REL)
    rows = parse_matrix(doc, doc_text, errors)
    coverage = {repo: set() for repo in REPOS}
    actual = {repo: set() for repo in REPOS}
    actual_platforms_global = set()
    actual_count = 0
    blocked_count = 0
    for lineno, row in rows:
        repo, platform, job, sha, conclusion, url, evidence, notes = row
        if platform not in PLATFORMS:
            errors.append(f"{DOC_REL}:{lineno}: unknown platform {platform!r}")
            continue
        if not SHA_RE.match(sha):
            errors.append(f"{DOC_REL}:{lineno}: invalid commit SHA {sha!r}")
        if conclusion == BLOCKED:
            if validate_blocked_row(row, doc, root, errors):
                blocked_count += 1
            coverage[repo].add(platform)
        else:
            ok, meta, log_path = validate_actual_row(row, doc, root, errors)
            if ok:
                actual_count += 1
                coverage[repo].add(platform)
                actual[repo].add(platform)
                actual_platforms_global.add(platform)
    for repo in REPOS:
        missing = [p for p in PLATFORMS if p not in coverage[repo]]
        if missing:
            errors.append(f"platform coverage missing for {repo}: {missing}")
        if "ubuntu" not in actual[repo]:
            errors.append(f"{repo}: needs at least one real ubuntu job result")
    for platform in ("macos", "windows"):
        if platform not in actual_platforms_global:
            errors.append(f"no real {platform} job result found; local simulation is not accepted")
    # Enforce the evidence archive limits and text-only rule for every file.
    evidence_dir = root / "docs" / "evidence"
    if evidence_dir.is_dir():
        for path in sorted(evidence_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = rel_path(path, root)
            data = path.read_bytes()
            if len(data) > MAX_EVIDENCE_BYTES:
                errors.append(f"evidence archive file too large ({len(data)} > {MAX_EVIDENCE_BYTES}): {rel}")
            if b"\x00" in data:
                errors.append(f"evidence archive contains binary file: {rel}")
            if path.suffix.lower() in (".zip", ".gz", ".tgz", ".xz", ".7z", ".png", ".jpg", ".pdf"):
                errors.append(f"large/binary archive not allowed in evidence tree: {rel}")
    summary = {
        "repos": len(REPOS),
        "platforms": len(PLATFORMS),
        "rows": len(rows),
        "actual": actual_count,
        "blocked": blocked_count,
        "actual_platforms": sorted(actual_platforms_global),
    }
    if not errors:
        print("ci evidence ok: "
              f"{summary['rows']} matrix rows "
              f"({summary['actual']} real run entries, {summary['blocked']} blocked), "
              f"{summary['repos']} repos x {summary['platforms']} platforms, "
              f"real platforms: {', '.join(summary['actual_platforms'])}")
    return errors


def gh(args: list[str]) -> bytes:
    proc = subprocess.run(["gh", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise SystemExit(f"gh {' '.join(args)} failed ({proc.returncode}): "
                         f"{proc.stderr.decode('utf-8', 'replace').strip()}")
    return proc.stdout


def make_excerpt(full: bytes, max_bytes: int, focus_from: str | None,
                 focus_to: str | None) -> bytes:
    text = full.decode("utf-8", "replace")
    lines = text.splitlines(keepends=True)
    keep = set(range(min(45, len(lines))))
    keep.update(range(max(0, len(lines) - 80), len(lines)))
    if focus_from:
        starts = [i for i, line in enumerate(lines) if focus_from in line]
        if starts:
            i = starts[0]
            keep.update(range(max(0, i - 2), min(len(lines), i + 2)))
            end = min(len(lines), i + 120)
            if focus_to:
                for j in range(i + 1, len(lines)):
                    if focus_to in lines[j]:
                        end = j
                        break
            keep.update(range(i, end))
    selected = []
    for idx in sorted(keep):
        selected.append(lines[idx])
    out = "".join(selected)
    data = out.encode("utf-8")
    budget = max_bytes - 128
    while len(data) > budget and len(selected) > 10:
        selected = selected[:5] + selected[6:-5] + selected[-5:]
        data = "".join(selected).encode("utf-8")
    header = f"... [bounded excerpt selected from {len(lines)} GitHub Actions log lines] ...\n"
    data = header.encode("utf-8") + data
    if len(data) > max_bytes:
        data = data[:max_bytes]
    return data


def cmd_collect(args) -> int:
    root = Path(args.root).resolve()
    repo = args.repo
    if repo not in REPOS:
        raise SystemExit(f"unsupported repo: {repo}")
    if args.platform not in PLATFORMS:
        raise SystemExit(f"unsupported platform: {args.platform}")
    meta_json = gh(["run", "view", str(args.run), "--repo", repo, "--json",
                    "databaseId,headSha,headBranch,event,status,conclusion,url,"
                    "workflowName,createdAt,updatedAt,jobs"])
    run = json.loads(meta_json)
    job = next((j for j in run.get("jobs", []) if int(j.get("databaseId", -1)) == args.job), None)
    if job is None:
        raise SystemExit(f"job {args.job} not found in run {args.run} of {repo}")
    job_api = json.loads(gh(["api", f"repos/{repo}/actions/jobs/{args.job}"]))
    full_log = gh(["run", "view", str(args.run), "--repo", repo,
                   "--job", str(args.job), "--log"])
    max_bytes = args.max_bytes or MAX_EVIDENCE_BYTES
    excerpt = args.excerpt or len(full_log) > max_bytes
    if excerpt:
        evidence = make_excerpt(full_log, max_bytes, args.focus_from, args.focus_to)
    else:
        evidence = full_log
        if len(evidence) > MAX_EVIDENCE_BYTES:
            raise SystemExit("full log exceeds evidence size limit; use --excerpt")
    out_dir = root / CI_DIR_REL / slug_for(repo) / str(args.run)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = args.name or args.platform
    log_path = out_dir / f"{name}.log"
    meta_path = out_dir / f"{name}.json"
    log_path.write_bytes(evidence)
    collected_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta = {
        "schema": SCHEMA,
        "repo": repo,
        "platform": args.platform,
        "job": job.get("name", ""),
        "run_id": int(run["databaseId"]),
        "job_id": int(job["databaseId"]),
        "head_sha": run["headSha"],
        "head_branch": run.get("headBranch", ""),
        "event": run.get("event", ""),
        "workflow": run.get("workflowName", ""),
        "conclusion": job.get("conclusion"),
        "runner_labels": job_api.get("labels", job.get("labels", [])),
        "runner_name": job_api.get("runner_name", job.get("runnerName", "")),
        "run_url": run["url"],
        "job_url": job["url"],
        "source": "github-actions-run-log",
        "source_command": f"gh run view {args.run} --repo {repo} --job {args.job} --log",
        "collected_at": collected_at,
        "evidence_file": rel_path(log_path, root),
        "evidence_bytes": len(evidence),
        "evidence_sha256": sha256(evidence),
        "full_log_bytes": len(full_log),
        "full_log_sha256": sha256(full_log),
        "excerpt": excerpt,
        "note": args.note or "",
    }
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"collected {repo} run {args.run} job {args.job} ({args.platform}) -> "
          f"{rel_path(log_path, root)} ({len(evidence)} bytes, excerpt={excerpt})")
    return 0


def cmd_collect_blocker(args) -> int:
    root = Path(args.root).resolve()
    repo = args.repo
    if repo not in REPOS:
        raise SystemExit(f"unsupported repo: {repo}")
    if args.platform not in PLATFORMS:
        raise SystemExit(f"unsupported platform: {args.platform}")
    run = json.loads(gh(["run", "view", str(args.run_id), "--repo", repo, "--json",
                         "databaseId,headSha,url"]))
    snap = (root / args.snapshot).resolve()
    snap.relative_to(root.resolve())
    if not snap.is_file():
        raise SystemExit(f"workflow snapshot missing: {args.snapshot}")
    snap_bytes = snap.read_bytes()
    out_dir = root / CI_DIR_REL / slug_for(repo) / "blockers"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{args.platform}.json"
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = {
        "schema": SCHEMA,
        "repo": repo,
        "platform": args.platform,
        "status": BLOCKED,
        "blocker": args.blocker,
        "reason": args.reason,
        "checked_ref": args.ref,
        "checked_at": now,
        "checked_run_id": int(run["databaseId"]),
        "checked_run_url": run["url"],
        "workflow_path": args.workflow_path,
        "workflow_snapshot": rel_path(snap, root),
        "workflow_bytes": len(snap_bytes),
        "workflow_sha256": sha256(snap_bytes),
    }
    out_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"recorded blocker {repo} {args.platform}: {args.blocker} -> {rel_path(out_path, root)}")
    return 0


def cmd_validate(args) -> int:
    root = Path(args.root).resolve()
    errors = validate(root)
    if errors:
        print("ci evidence check failed:", file=sys.stderr)
        for err in errors:
            print(f" - {err}", file=sys.stderr)
        return 1
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_val = sub.add_parser("validate", help="validate evidence tree offline")
    p_val.add_argument("--root", default=str(ROOT))
    p_val.set_defaults(func=cmd_validate)

    p_col = sub.add_parser("collect", help="download a real job log through gh")
    p_col.add_argument("--root", default=str(ROOT))
    p_col.add_argument("--repo", required=True, choices=REPOS)
    p_col.add_argument("--run", required=True, type=int)
    p_col.add_argument("--job", required=True, type=int)
    p_col.add_argument("--platform", required=True, choices=PLATFORMS)
    p_col.add_argument("--name", default="")
    p_col.add_argument("--note", default="")
    p_col.add_argument("--max-bytes", type=int, default=0)
    p_col.add_argument("--excerpt", action="store_true")
    p_col.add_argument("--focus-from", default=None)
    p_col.add_argument("--focus-to", default=None)
    p_col.set_defaults(func=cmd_collect)

    p_blk = sub.add_parser("collect-blocker", help="record a platform gap blocker")
    p_blk.add_argument("--root", default=str(ROOT))
    p_blk.add_argument("--repo", required=True, choices=REPOS)
    p_blk.add_argument("--platform", required=True, choices=PLATFORMS)
    p_blk.add_argument("--ref", required=True)
    p_blk.add_argument("--run-id", required=True, type=int)
    p_blk.add_argument("--workflow-path", default=".github/workflows/ci.yml")
    p_blk.add_argument("--snapshot", required=True)
    p_blk.add_argument("--blocker", required=True)
    p_blk.add_argument("--reason", required=True)
    p_blk.set_defaults(func=cmd_collect_blocker)

    args = parser.parse_args(argv)
    if args.cmd == "collect" and args.max_bytes > MAX_EVIDENCE_BYTES:
        raise SystemExit("--max-bytes cannot exceed validator limit")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
