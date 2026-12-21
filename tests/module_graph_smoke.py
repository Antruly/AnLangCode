#!/usr/bin/env python3
"""Per-module incremental build graph and artifact cache smoke test.

Covers:
  * entry/import dependency graph discovery and persisted manifest;
  * stable per-module interface hashes and independent cache objects;
  * leaf edits rebuild only the edited module and its dependents while
    unrelated modules reuse their artifacts;
  * verifiable JSON/log rebuild decisions;
  * interface change hashing, stale/corrupt interface diagnostics and
    interpreter/native parity;
  * deterministic artifacts/manifests and boundary single-module builds;
  * tampered/corrupt artifacts and manifests, symlink and path-traversal
    cache negatives, cache self-healing;
  * concurrent same-output and distinct-output builds.
"""
import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"
if not CLI.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="anl-module-graph-"))
REAL_CLANG = shutil.which("clang")
if REAL_CLANG is None:
    raise SystemExit("clang not found")

WRAPPER = TMP / "clang-wrap.sh"
CALL_LOG = TMP / "clang-calls.log"
WRAPPER.write_text(
    "#!/bin/sh\n"
    'echo call >> "$ANLANG_COUNT_LOG"\n'
    'if [ -n "$ANLANG_SLEEP" ]; then sleep "$ANLANG_SLEEP"; fi\n'
    'exec "$ANLANG_REAL_CLANG" "$@"\n'
)
WRAPPER.chmod(0o755)
CALL_LOG.write_text("")

BASE_ENV = os.environ.copy()
BASE_ENV["ANLANG_CLANG"] = str(WRAPPER)
BASE_ENV["ANLANG_REAL_CLANG"] = REAL_CLANG
BASE_ENV["ANLANG_COUNT_LOG"] = str(CALL_LOG)
BASE_ENV["TMPDIR"] = str(TMP)


def fail(label, *details):
    print("FAIL:", label)
    for d in details:
        if isinstance(d, bytes):
            d = d.decode("utf-8", "replace")
        print(d)
    sys.exit(1)


def clang_calls():
    return len(CALL_LOG.read_text().splitlines())


def env_for(cache_dir, extra=None):
    e = BASE_ENV.copy()
    e["ANLANG_MODULE_GRAPH_DIR"] = str(cache_dir)
    if extra:
        e.update(extra)
    return e


def run(args, cwd=TMP, env=None):
    return subprocess.run([str(CLI)] + [str(a) for a in args], cwd=str(cwd),
                          env=env if env is not None else BASE_ENV,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def expect_ok(label, args, cwd=TMP, env=None):
    p = run(args, cwd=cwd, env=env)
    if p.returncode != 0:
        fail(f"{label}: expected success", p.stdout, p.stderr)
    return p


def expect_fail(label, args, cwd=TMP, env=None, contains=()):
    p = run(args, cwd=cwd, env=env)
    if p.returncode == 0:
        fail(f"{label}: expected failure", p.stdout, p.stderr)
    if not p.stderr:
        fail(f"{label}: missing diagnostics", p.stdout)
    text = p.stderr.decode("utf-8", "replace")
    if isinstance(contains, (bytes, str)):
        contains = [contains]
    for needle in contains:
        if isinstance(needle, bytes):
            needle = needle.decode("utf-8", "replace")
        if needle not in text:
            fail(f"{label}: missing stderr {needle!r}", text)
    return p


def run_exe(path, expected, cwd=TMP, env=None):
    p = subprocess.run([str(path)], cwd=str(cwd),
                       env=env if env is not None else BASE_ENV,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0 or p.stderr or p.stdout.decode() != expected:
        fail(f"native executable mismatch: {path}",
             f"rc={p.returncode} stdout={p.stdout!r} stderr={p.stderr!r}",
             f"expected={expected!r}")


def interp_ok(src, expected_stdout):
    p = expect_ok(f"interpreter {src.name}", ["run", src], cwd=src.parent)
    if p.stderr:
        fail(f"interpreter stderr {src.name}", p.stderr)
    text = p.stdout.decode("utf-8", "replace")
    lines = text.splitlines()
    if not lines or lines[-1] != "0":
        fail(f"interpreter missing return 0 for {src.name}", text)
    if "\n".join(lines[:-1]) + "\n" != expected_stdout:
        fail(f"interpreter output mismatch for {src.name}",
             f"got={text!r} expected={expected_stdout!r}")


def build_with_report(label, src, out, cache_dir, report_path=None,
                      extra_args=(), expect_rc=0):
    args = ["build", src, "-o", out]
    if report_path is not None:
        args += ["--module-graph-json", report_path]
    args += list(extra_args)
    env = env_for(cache_dir)
    if expect_rc == 0:
        p = expect_ok(label, args, cwd=src.parent, env=env)
    else:
        p = expect_fail(label, args, cwd=src.parent, env=env, contains=())
    report = None
    if report_path is not None and expect_rc == 0:
        try:
            report = json.loads(Path(report_path).read_text())
        except Exception as exc:
            fail(f"{label}: invalid JSON report: {exc}",
                 Path(report_path).read_text() if Path(report_path).exists() else "")
    return p, report


def status_map(report):
    return {m["module"]: (m["status"], m["reason"])
            for m in report["modules"]}


def parse_manifest(path):
    raw = Path(path).read_bytes()
    lines = raw.decode().splitlines()
    if lines[0] != "anlangc-module-graph 1":
        fail("bad manifest magic", lines[:2])
    if not lines[-1].startswith("checksum="):
        fail("manifest missing checksum", lines[-1:])
    body = "\n".join(lines[:-1]) + "\n"
    want = hashlib.sha256(body.encode()).hexdigest()
    if lines[-1] != "checksum=" + want:
        fail("manifest checksum mismatch")
    entries = {}
    for line in lines[1:-1]:
        if not line.startswith("entry "):
            continue
        fields = {}
        for tok in line[len("entry "):].split(" "):
            k, v = tok.split("=", 1)
            fields[k] = v
        entries[fields["module"]] = fields
    return entries, body, want


LEAF = """(anl 1
  (module mg.leaf)
  (fn base (params (x u32)) (ret u32) (effects)
    (return (add x (const u32 1)))))
"""
MID = """(anl 1
  (module mg.mid)
  (import "leaf.anl" (only base))
  (fn mid_val (params (y u32)) (ret u32) (effects)
    (return (add (call base y) (const u32 10)))))
"""
UTIL = """(anl 1
  (module mg.util)
  (fn tag (params) (ret u32) (effects)
    (return (const u32 7))))
"""
MAIN = """(anl 1
  (module mg.main)
  (import "mid.anl" (only mid_val))
  (import "util.anl" (only tag))
  (fn main (params) (ret u32) (effects io)
    (println (add (call mid_val (const u32 5)) (call tag)))
    (return (const u32 0))))
"""

# ---------------------------------------------------------------------------
# 1. Positive path: graph discovery, artifacts, decisions, leaf rebuild.
# ---------------------------------------------------------------------------
proj = TMP / "proj"
proj.mkdir()
leaf = proj / "leaf.anl"
mid = proj / "mid.anl"
util = proj / "util.anl"
main = proj / "main.anl"
leaf.write_text(LEAF)
mid.write_text(MID)
util.write_text(UTIL)
main.write_text(MAIN)
for src in (leaf, mid, util):
    expect_ok(f"generate {src.stem}.anh", ["anh", src, "-o", proj / f"{src.stem}.anh"],
              cwd=proj)
interp_ok(main, "23\n")

cache = TMP / "cache-main"
out = proj / "app"
report1 = proj / "report1.json"
before = clang_calls()
p, r1 = build_with_report("initial build", main, out, cache, report1)
if clang_calls() != before + 1:
    fail("initial build clang count mismatch")
if r1["entry_module"] != "mg.main":
    fail("wrong entry module", r1)
expected_ids = ["mg.leaf", "mg.main", "mg.mid", "mg.util"]
if [m["module"] for m in r1["modules"]] != expected_ids:
    fail("modules not deterministically sorted", r1["modules"])
if r1["rebuilt"] != expected_ids or r1["reused"] != []:
    fail("initial report should rebuild all modules", r1)
if status_map(r1)["mg.leaf"][1] != "new":
    fail("initial reason mismatch", r1)
if r1["modules"][1]["dependencies"] != ["mg.mid", "mg.util"]:
    fail("main dependency list mismatch", r1["modules"][1])
for m in r1["modules"]:
    if len(m["source_hash"]) != 64 or len(m["interface_hash"]) != 64:
        fail("hash length mismatch", m)
    art = cache / "objects" / m["artifact"]
    if not art.is_file():
        fail("missing module artifact", art)
    if hashlib.sha256(art.read_bytes()).hexdigest() != m["artifact_hash"]:
        fail("artifact_hash mismatch", m)
    if int(m["source_hash"], 16) == 0:
        fail("zero source hash")
manifest_path = Path(r1["manifest"])
if not manifest_path.is_file():
    fail("manifest missing", manifest_path)
manifest, manifest_body, _ = parse_manifest(manifest_path)
if set(manifest) != set(expected_ids):
    fail("manifest module set mismatch", manifest)
if manifest["mg.main"]["deps"] != "mg.mid,mg.util":
    fail("manifest dependency field mismatch", manifest["mg.main"])
run_exe(out, "23\n")
before = clang_calls()

# Unchanged rebuild reuses all artifacts and clang cache.
p, r2 = build_with_report("unchanged build", main, out, cache,
                          proj / "report2.json")
if clang_calls() != before:
    fail("unchanged build invoked clang")
if b"up to date" not in p.stderr:
    fail("unchanged build missing up-to-date", p.stderr)
if r2["reused"] != expected_ids or r2["rebuilt"] != []:
    fail("unchanged report should reuse all", r2)
if any(reason != "unchanged" for _, reason in status_map(r2).values()):
    fail("unchanged reason mismatch", status_map(r2))

# Comment/whitespace-only edits do not dirty modules.
util_before_stat = (cache / "objects" / r2["modules"][3]["artifact"]).stat()
util.write_text(UTIL + "; trailing comment\n")
p, r3 = build_with_report("comment build", main, out, cache,
                          proj / "report3.json")
if r3["reused"] != expected_ids or r3["rebuilt"] != []:
    fail("comment edit should reuse all modules", r3)
if (cache / "objects" / r2["modules"][3]["artifact"]).stat().st_ino != util_before_stat.st_ino:
    fail("reused artifact was rewritten")

# Edit the leaf body: only leaf + dependents rebuild; util is reused.
leaf_interface_before = status_map(r3)["mg.leaf"]
leaf.write_text(LEAF.replace("(const u32 1)", "(const u32 2)"))
before = clang_calls()
p, r4 = build_with_report("leaf edit", main, out, cache, proj / "report4.json")
if clang_calls() != before + 1:
    fail("leaf edit should invoke clang once")
sm = status_map(r4)
if set(r4["rebuilt"]) != {"mg.leaf", "mg.mid", "mg.main"}:
    fail("leaf edit rebuilt set mismatch", r4["rebuilt"])
if r4["reused"] != ["mg.util"]:
    fail("leaf edit reused set mismatch", r4["reused"])
if sm["mg.leaf"][1] != "source-changed":
    fail("leaf reason mismatch", sm)
if sm["mg.mid"][1] != "dependency-changed" or sm["mg.main"][1] != "dependency-changed":
    fail("dependent reason mismatch", sm)
if sm["mg.util"] != ("reused", "unchanged"):
    fail("unrelated module should be reused", sm)
leaf_entry_old = next(m for m in r3["modules"] if m["module"] == "mg.leaf")
leaf_entry_new = next(m for m in r4["modules"] if m["module"] == "mg.leaf")
if leaf_entry_old["interface_hash"] != leaf_entry_new["interface_hash"]:
    fail("body-only edit changed interface hash")
if leaf_entry_old["source_hash"] == leaf_entry_new["source_hash"]:
    fail("body edit did not change source hash")
util_art = cache / "objects" / next(m for m in r4["modules"]
                                    if m["module"] == "mg.util")["artifact"]
if util_art.stat().st_ino != util_before_stat.st_ino:
    fail("unrelated artifact changed after leaf edit")
run_exe(out, "24\n")
interp_ok(main, "24\n")

# Log form emits verifiable rebuilt/reused lines.
p = expect_ok("module graph log", ["build", main, "-o", out, "--module-graph-log"],
              cwd=proj, env=env_for(cache))
log = p.stderr.decode()
for mid_name in expected_ids:
    if f"module {mid_name}: reused (unchanged)" not in log:
        fail("missing module log line", log)

# JSON to stdout is valid and deterministic ordered.
p = expect_ok("module graph json stdout",
              ["build", main, "-o", out, "--module-graph-json", "-"],
              cwd=proj, env=env_for(cache))
rj = json.loads(p.stdout.decode())
if rj["reused"] != expected_ids:
    fail("stdout report mismatch", p.stdout)

# ---------------------------------------------------------------------------
# 2. Interface change / mismatch and dual-backend diagnostics.
# ---------------------------------------------------------------------------
old_iface = proj / "leaf.anh"
old_text = old_iface.read_text()
new_leaf = """(anl 1
  (module mg.leaf)
  (fn base (params (x u32) (delta u32)) (ret u32) (effects)
    (return (add (add x delta) (const u32 2)))))
"""
new_mid = """(anl 1
  (module mg.mid)
  (import "leaf.anl" (only base))
  (fn mid_val (params (y u32)) (ret u32) (effects)
    (return (add (call base y (const u32 3)) (const u32 10)))))
"""
leaf.write_text(new_leaf)
mid.write_text(new_mid)
for label, cmd in (
    ("interpreter stale interface", ["run", main]),
    ("native stale interface", ["build", main, "-o", proj / "bad_out"]),
):
    expect_fail(label, cmd, cwd=proj, env=env_for(cache),
                contains=["interface mismatch:", "(delta u32)"])
if (proj / "bad_out").exists():
    fail("stale interface build wrote output")
# Regenerate interfaces; interface change propagates with interface-changed.
expect_ok("regen leaf anh", ["anh", leaf, "-o", old_iface], cwd=proj)
expect_ok("regen mid anh", ["anh", mid, "-o", proj / "mid.anh"], cwd=proj)
p, r5 = build_with_report("interface change", main, out, cache,
                          proj / "report5.json")
sm = status_map(r5)
if sm["mg.leaf"] != ("rebuilt", "interface-changed"):
    fail("leaf interface change reason mismatch", sm)
if set(r5["rebuilt"]) != {"mg.leaf", "mg.mid", "mg.main"} or r5["reused"] != ["mg.util"]:
    fail("interface change rebuild set mismatch", r5)
if sm["mg.mid"][1] != "source-changed":
    fail("mid source change reason mismatch", sm)
run_exe(out, "27\n")
interp_ok(main, "27\n")

# ---------------------------------------------------------------------------
# 3. Determinism: a clean cache at the same paths reproduces exact artifacts
#    and manifest bytes.
# ---------------------------------------------------------------------------
det_cache_a = TMP / "det-a"
det_cache_b = TMP / "det-b"
det_out = proj / "det_app"
_, ra = build_with_report("det build a", main, det_out, det_cache_a,
                          proj / "det-a.json")
art_a = {m["module"]: (det_cache_a / "objects" / m["artifact"]).read_bytes()
         for m in ra["modules"]}
man_a = Path(ra["manifest"]).read_bytes()
if det_out.exists():
    det_out.unlink()
_, rb = build_with_report("det build b", main, det_out, det_cache_b,
                          proj / "det-b.json")
art_b = {m["module"]: (det_cache_b / "objects" / m["artifact"]).read_bytes()
         for m in rb["modules"]}
man_b = Path(rb["manifest"]).read_bytes()
if art_a != art_b:
    fail("module artifacts are not deterministic")
if man_a != man_b:
    fail("module graph manifest is not deterministic")
if [m["key"] for m in ra["modules"]] != [m["key"] for m in rb["modules"]]:
    fail("module keys are not deterministic")
# Same cache/build repeated gives identical manifest bytes and valid checksum.
_, rc = build_with_report("det build a again", main, det_out, det_cache_a,
                          proj / "det-a2.json")
if Path(rc["manifest"]).read_bytes() != man_b:
    fail("manifest changed after repeated build")
parse_manifest(Path(rc["manifest"]))

# ---------------------------------------------------------------------------
# 4. Cache negatives: tampered/corrupt artifact, corrupt manifest, symlink
#    and path traversal in manifest, self-healing.
# ---------------------------------------------------------------------------
# Tamper the current artifact of mg.leaf.
_, r6 = build_with_report("before tamper", main, out, cache,
                          proj / "report6.json")
leaf_art = cache / "objects" / next(m for m in r6["modules"]
                                    if m["module"] == "mg.leaf")["artifact"]
good_art = leaf_art.read_bytes()
leaf_art.write_bytes(good_art + b"\n; tampered\n")
p, r7 = build_with_report("tampered artifact", main, out, cache,
                          proj / "report7.json")
sm = status_map(r7)
if sm["mg.leaf"] != ("rebuilt", "artifact-corrupt"):
    fail("tampered artifact not rejected", sm)
if leaf_art.read_bytes() != good_art:
    fail("tampered artifact was not repaired")
if sm["mg.util"][0] != "reused":
    fail("unrelated module should remain reused after artifact tamper", sm)
run_exe(out, "27\n")

# Corrupt manifest (invalid checksum) triggers full rebuild and rewrite.
manifest_path = Path(r7["manifest"])
good_manifest = manifest_path.read_bytes()
manifest_path.write_bytes(good_manifest[:-5] + b"00000\n")
p, r8 = build_with_report("corrupt manifest", main, out, cache,
                          proj / "report8.json")
sm = status_map(r8)
if any(reason != "manifest-invalid" for _, reason in sm.values()):
    fail("corrupt manifest reason mismatch", sm)
if manifest_path.read_bytes() != good_manifest:
    fail("manifest not rewritten deterministically after corruption")
parse_manifest(manifest_path)

# Symlinked artifact is rejected and self-healed.
outside = TMP / "outside-target.anlmo"
outside.write_bytes(b"malicious")
symlink_target = leaf_art
symlink_target.unlink()
symlink_target.symlink_to(outside)
_, r9 = build_with_report("symlink artifact", main, out, cache,
                          proj / "report9.json")
sm = status_map(r9)
if sm["mg.leaf"][0] != "rebuilt" or sm["mg.leaf"][1] != "artifact-corrupt":
    fail("symlink artifact not rejected", sm)
if symlink_target.is_symlink():
    fail("symlink artifact was not replaced by a regular file")
if outside.read_bytes() != b"malicious":
    fail("outside target modified")
run_exe(out, "27\n")

# Path traversal artifact field in a validly re-checksummed manifest is
# rejected as manifest-invalid and never followed.
raw = good_manifest.decode().splitlines()
changed = False
for i, line in enumerate(raw):
    if line.startswith("entry ") and "module=mg.leaf " in line:
        parts = line.split(" ")
        for j, tok in enumerate(parts):
            if tok.startswith("artifact="):
                parts[j] = "artifact=../outside-target.anlmo"
                changed = True
        raw[i] = " ".join(parts)
        break
if not changed:
    fail("failed to build path traversal manifest fixture")
body = "\n".join(raw[:-1]) + "\n"
raw[-1] = "checksum=" + hashlib.sha256(body.encode()).hexdigest()
manifest_path.write_text("\n".join(raw) + "\n")
_, r10 = build_with_report("path traversal manifest", main, out, cache,
                           proj / "report10.json")
sm = status_map(r10)
if any(reason != "manifest-invalid" for _, reason in sm.values()):
    fail("path traversal manifest not rejected", sm)
if outside.read_bytes() != b"malicious":
    fail("path traversal touched outside file")
if manifest_path.read_bytes() != good_manifest:
    fail("path traversal manifest not repaired")
run_exe(out, "27\n")

# Malformed artifact content and garbage manifest boundary.
leaf_art.write_bytes(b"anlangc-module-object 1\nbroken")
_, r11 = build_with_report("malformed artifact", main, out, cache,
                           proj / "report11.json")
if status_map(r11)["mg.leaf"][1] != "artifact-corrupt":
    fail("malformed artifact not detected", r11)
manifest_path.write_bytes(b"{{{ not a manifest\n")
_, r12 = build_with_report("garbage manifest", main, out, cache,
                           proj / "report12.json")
if any(reason != "manifest-invalid" for _, reason in status_map(r12).values()):
    fail("garbage manifest not rejected", r12)
run_exe(out, "27\n")

# ---------------------------------------------------------------------------
# 5. Boundary: single module (no imports) still has graph manifest/artifacts.
# ---------------------------------------------------------------------------
single_dir = TMP / "single"
single_dir.mkdir()
single = single_dir / "single.anl"
single.write_text("""(anl 1
  (module mg.single)
  (fn main (params) (ret u32) (effects io)
    (println (const u32 99))
    (return (const u32 0))))
""")
scache = TMP / "cache-single"
sout = single_dir / "single"
_, s1 = build_with_report("single build", single, sout, scache,
                          single_dir / "s1.json")
if s1["modules"][0]["module"] != "mg.single" or s1["rebuilt"] != ["mg.single"]:
    fail("single module first decision mismatch", s1)
run_exe(sout, "99\n")
interp_ok(single, "99\n")
_, s2 = build_with_report("single rebuild", single, sout, scache,
                          single_dir / "s2.json")
if s2["reused"] != ["mg.single"] or s2["rebuilt"] != []:
    fail("single module reuse mismatch", s2)
if not Path(s2["manifest"]).is_file():
    fail("single module manifest missing")
run_exe(sout, "99\n")
# Debug build still maps lines and reuses cached artifacts (including stored
# origin records) after the output is removed to force code generation.
dbg_out = single_dir / "single_dbg"
expect_ok("single debug build", ["build", single, "-o", dbg_out, "--debug"],
          cwd=single_dir, env=env_for(scache))
run_exe(dbg_out, "99\n")
dbg_out.unlink()
_, sd = build_with_report("single debug rebuild", single, dbg_out, scache,
                          single_dir / "sd.json", extra_args=["--debug"])
if sd["reused"] != ["mg.single"]:
    fail("debug rebuild should reuse module artifact", sd)
run_exe(dbg_out, "99\n")

# Invalid source fails cleanly on both backends without writing output.
bad_dir = TMP / "bad"
bad_dir.mkdir()
bad = bad_dir / "bad.anl"
bad.write_text("(anl 1 (module mg.bad)\n")
expect_fail("interpreter bad source", ["run", bad], cwd=bad_dir,
            env=env_for(scache))
bad_out = bad_dir / "bad_out"
expect_fail("native bad source", ["build", bad, "-o", bad_out], cwd=bad_dir,
            env=env_for(scache))
if bad_out.exists():
    fail("bad source build wrote output")

# ---------------------------------------------------------------------------
# 6. CLI option negatives.
# ---------------------------------------------------------------------------
expect_fail("module graph json on run",
            ["run", single, "--module-graph-json", str(TMP / "x.json")],
            cwd=single_dir, contains=["only supported with build"])
expect_fail("module graph duplicate option",
            ["build", single, "-o", sout, "--module-graph-json", "a.json",
             "--module-graph-json", "b.json"],
            cwd=single_dir, contains=["more than once"])
expect_fail("module graph missing value",
            ["build", single, "-o", sout, "--module-graph-json"],
            cwd=single_dir, contains=["requires a non-empty path"])

# ---------------------------------------------------------------------------
# 7. Concurrent builds: same output serializes and distinct outputs are safe.
# ---------------------------------------------------------------------------
conc_proj = TMP / "conc"
conc_proj.mkdir()
for src, text in (("leaf.anl", new_leaf), ("mid.anl", new_mid),
                  ("util.anl", UTIL), ("main.anl", MAIN),
                  ("leaf.anh", old_iface.read_text()),
                  ("mid.anh", (proj / "mid.anh").read_text()),
                  ("util.anh", (proj / "util.anh").read_text())):
    (conc_proj / src).write_text(text)
conc_cache = TMP / "cache-conc"
conc_main = conc_proj / "main.anl"
conc_out = conc_proj / "app"


def conc_same(_):
    return run(["build", conc_main, "-o", conc_out, "--module-graph-json",
                conc_proj / "same.json"],
               cwd=conc_proj,
               env=env_for(conc_cache, {"ANLANG_SLEEP": "0.05"}))


with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    results = list(pool.map(conc_same, range(4)))
bad = [r for r in results if r.returncode != 0]
if bad:
    fail("concurrent same-output build failed", bad[0].stdout, bad[0].stderr)
run_exe(conc_out, "27\n")
# A concurrent build may have written the report with any valid content.
rj = json.loads((conc_proj / "same.json").read_text())
if sorted(rj["rebuilt"] + rj["reused"]) != sorted(expected_ids):
    fail("concurrent same-output report mismatch", rj)
man_path = Path(rj["manifest"])
manifest, _, _ = parse_manifest(man_path)


def conc_distinct(i):
    out_i = conc_proj / f"app_{i}"
    rep_i = conc_proj / f"rep_{i}.json"
    p = run(["build", conc_main, "-o", out_i, "--module-graph-json", rep_i],
            cwd=conc_proj, env=env_for(conc_cache, {"ANLANG_SLEEP": "0.03"}))
    return i, out_i, rep_i, p


with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
    distinct = list(pool.map(conc_distinct, range(3)))
for i, out_i, rep_i, p in distinct:
    if p.returncode != 0:
        fail(f"distinct concurrent build {i} failed", p.stdout, p.stderr)
    run_exe(out_i, "27\n")
    rep = json.loads(Path(rep_i).read_text())
    if sorted(rep["rebuilt"] + rep["reused"]) != sorted(expected_ids):
        fail(f"distinct concurrent report {i} mismatch", rep)
    parse_manifest(Path(rep["manifest"]))

# No temporary files left behind in project or cache trees.
leftover = [str(p) for p in TMP.rglob(".anlangc-tmp-*")]
if leftover:
    fail("temporary artifacts left behind", leftover)
leftover_anl = [str(p) for p in proj.rglob("*.anlmo")]
if leftover_anl:
    fail("module objects leaked into project tree", leftover_anl)

print("module graph smoke ok")
