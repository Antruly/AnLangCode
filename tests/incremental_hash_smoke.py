#!/usr/bin/env python3
"""Incremental content-hash, module interfaces, templates/cache and concurrency.

Covers dependency content hashes and interface change detection, transitive
dependency invalidation, unrelated/touch/comment/whitespace edits, cache hits,
stale/corrupt/missing-template interface errors on both the interpreter and the
native backend, public generic `.anh` templates with instance cache keys,
atomic cache/output handling, and concurrent builds.
"""
import concurrent.futures
import hashlib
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


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


tmp = Path(tempfile.mkdtemp(prefix="anl-incremental-hash-"))
real_clang = shutil.which("clang")
if real_clang is None:
    fail("clang not found")

wrapper = tmp / "clang-wrap.sh"
log = tmp / "clang-count.log"
wrapper.write_text(
    "#!/bin/sh\n"
    'echo call >> "$ANLANG_COUNT_LOG"\n'
    'if [ -n "$ANLANG_SLEEP" ]; then sleep "$ANLANG_SLEEP"; fi\n'
    'exec "$ANLANG_REAL_CLANG" "$@"\n'
)
wrapper.chmod(0o755)
log.write_text("")
env = os.environ.copy()
env["ANLANG_CLANG"] = str(wrapper)
env["ANLANG_REAL_CLANG"] = real_clang
env["ANLANG_COUNT_LOG"] = str(log)
env["TMPDIR"] = str(tmp)


def clang_calls():
    return len(log.read_text().splitlines())


def run(args, cwd=tmp, extra_env=None):
    e = env
    if extra_env:
        e = env.copy()
        e.update(extra_env)
    return subprocess.run(
        [str(CLI)] + [str(a) for a in args],
        cwd=str(cwd),
        env=e,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def expect_ok(label, args, cwd=tmp, stdout_contains=b"", stderr_contains=b"",
              extra_env=None):
    p = run(args, cwd=cwd, extra_env=extra_env)
    if p.returncode != 0:
        fail(f"{label}: expected success (rc={p.returncode})", p.stdout, p.stderr)
    if stdout_contains and stdout_contains not in p.stdout:
        fail(f"{label}: missing stdout {stdout_contains!r}", p.stdout, p.stderr)
    if stderr_contains and stderr_contains not in p.stderr:
        fail(f"{label}: missing stderr {stderr_contains!r}", p.stdout, p.stderr)
    return p


def expect_fail(label, args, cwd=tmp, contains=(), extra_env=None):
    p = run(args, cwd=cwd, extra_env=extra_env)
    err = p.stderr.decode("utf-8", "replace")
    if p.returncode == 0:
        fail(f"{label}: expected failure", p.stdout, p.stderr)
    if not p.stderr:
        fail(f"{label}: failed without diagnostics", p.stdout)
    if isinstance(contains, (bytes, str)):
        contains = [contains]
    for needle in contains:
        if isinstance(needle, bytes):
            needle = needle.decode("utf-8", "replace")
        if needle not in err:
            fail(f"{label}: expected stderr {needle!r}", err)
    return p


def run_exe(path, expected):
    p = subprocess.run([str(path)], cwd=str(tmp), env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        fail(f"native executable failed: {path}", p.stdout, p.stderr)
    if p.stderr:
        fail(f"native executable wrote stderr: {path}", p.stderr)
    if p.stdout.decode("utf-8", "replace") != expected:
        fail(f"native output mismatch for {path}: got {p.stdout!r}, "
             f"expected {expected!r}")


def interp_lines(path, expected_program_lines, cwd=tmp):
    p = expect_ok(f"interpreter run {path.name}", ["run", path], cwd=cwd)
    if p.stderr:
        fail(f"interpreter run wrote stderr: {path.name}", p.stderr)
    lines = p.stdout.decode("utf-8", "replace").splitlines()
    # run prints main's returned u32 after program output.
    if not lines or lines[-1] != "0":
        fail(f"interpreter missing returned 0 for {path.name}", p.stdout)
    if lines[:-1] != expected_program_lines:
        fail(f"interpreter output mismatch for {path.name}",
             f"got {lines[:-1]!r}, expected {expected_program_lines!r}")
    return p


def expect_up_to_date(label, args, before_calls, cwd=tmp):
    p = expect_ok(label, args, cwd=cwd)
    if b"up to date" not in p.stderr:
        fail(f"{label}: missing up-to-date message", p.stderr)
    if clang_calls() != before_calls:
        fail(f"{label}: clang called despite cache hit: "
             f"{clang_calls()} != {before_calls}")
    return p


def expect_build(label, args, cwd=tmp, extra_env=None):
    before = clang_calls()
    p = expect_ok(label, args, cwd=cwd, extra_env=extra_env)
    if p.stderr.find(b"up to date") >= 0:
        fail(f"{label}: unexpected up-to-date message", p.stderr)
    if clang_calls() != before + 1:
        fail(f"{label}: expected one clang call, got "
             f"{clang_calls() - before}", p.stderr)
    return p


# ---------------------------------------------------------------------------
# 1. Project with a transitive dependency chain and a sibling dependency.
# ---------------------------------------------------------------------------
proj = tmp / "proj"
proj.mkdir()
leaf = proj / "leaf.anl"
mid = proj / "mid.anl"
util = proj / "util.anl"
main = proj / "main.anl"
unrelated = proj / "unrelated.anl"
leaf_anh = proj / "leaf.anh"
mid_anh = proj / "mid.anh"
util_anh = proj / "util.anh"

LEAF_BODY = """(anl 1
  (module inc.leaf)
  (fn base
    (params (x u32))
    (ret u32)
    (effects)
    (return (add x (const u32 1)))))
"""
MID_SRC = """(anl 1
  (module inc.mid)
  (import "leaf.anl" (only base))
  (fn mid_val
    (params (y u32))
    (ret u32)
    (effects)
    (return (add (call base y) (const u32 10)))))
"""
UTIL_SRC = """(anl 1
  (module inc.util)
  (fn tag
    (params)
    (ret u32)
    (effects)
    (return (const u32 7))))
"""
MAIN_SRC = """(anl 1
  (module inc.main)
  (import "mid.anl" (only mid_val))
  (import "util.anl" (only tag))
  (fn main
    (params)
    (ret u32)
    (effects io)
    (println (add (call mid_val (const u32 5)) (call tag)))
    (return (const u32 0))))
"""
leaf.write_text(LEAF_BODY)
mid.write_text(MID_SRC)
util.write_text(UTIL_SRC)
main.write_text(MAIN_SRC)
unrelated.write_text(
    "(anl 1\n"
    "  (module inc.unrelated)\n"
    "  (fn other\n"
    "    (params) (ret u32) (effects)\n"
    "    (return (const u32 99))))\n"
)
for source, iface in ((leaf, leaf_anh), (mid, mid_anh), (util, util_anh)):
    expect_ok(f"generate {iface.name}", ["anh", source, "-o", iface])
    expect_ok(f"check {iface.name}", ["anh", "--check", iface, source],
              stdout_contains=b"anh check ok:")

# Interpreter positives before any edit.
interp_lines(main, ["23"], cwd=proj)
expect_ok("check interpreter project", ["check", main], cwd=proj,
          stdout_contains=b"check ok: inc.main")

# Native first build, then cache hit without invoking clang.
app = proj / "app"
expect_build("initial native build", ["build", main, "-o", app], cwd=proj)
if not app.exists() or not Path(str(app) + ".anlcache").exists():
    fail("initial build missing output or cache")
if Path(str(app) + ".anlinstcache").exists():
    fail("non-generic build created .anlinstcache")
run_exe(app, "23\n")
before = clang_calls()
expect_up_to_date("unchanged cache hit", ["build", main, "-o", app],
                  before, cwd=proj)
run_exe(app, "23\n")

# Unrelated file, mtime touch, comments and whitespace edits do not rebuild.
unrelated.write_text(unrelated.read_text().replace("const u32 99",
                                                   "const u32 42"))
os.utime(leaf, None)
main.write_text(main.read_text() + "\n; trailing comment\n")
leaf.write_text(LEAF_BODY + "\n; leaf comment\n")
expect_up_to_date("unrelated and comment edits", ["build", main, "-o", app],
                  before, cwd=proj)
main.write_text(MAIN_SRC.replace("(println ", "(println   "))
expect_up_to_date("whitespace-only edit", ["build", main, "-o", app],
                  before, cwd=proj)
main.write_text(MAIN_SRC)
run_exe(app, "23\n")

# Transitive body change invalidates downstream native build and interpreter.
leaf.write_text(LEAF_BODY.replace("(const u32 1)", "(const u32 2)"))
expect_ok("body-only interface check", ["anh", "--check", leaf_anh, leaf],
          cwd=proj, stdout_contains=b"anh check ok:")
expect_build("transitive dependency body edit",
             ["build", main, "-o", app], cwd=proj)
run_exe(app, "24\n")
interp_lines(main, ["24"], cwd=proj)
before = clang_calls()
expect_up_to_date("cache hit after body edit", ["build", main, "-o", app],
                  before, cwd=proj)

# ---------------------------------------------------------------------------
# 2. Interface change detection: stale/corrupt interfaces fail on both
#    backends; regenerating the interface rebuilds downstream.
# ---------------------------------------------------------------------------
NEW_LEAF = """(anl 1
  (module inc.leaf)
  (fn base
    (params (x u32) (delta u32))
    (ret u32)
    (effects)
    (return (add (add x delta) (const u32 2)))))
"""
NEW_MID = """(anl 1
  (module inc.mid)
  (import "leaf.anl" (only base))
  (fn mid_val
    (params (y u32))
    (ret u32)
    (effects)
    (return (add (call base y (const u32 3)) (const u32 10)))))
"""
leaf.write_text(NEW_LEAF)
mid.write_text(NEW_MID)

# Stale dependency interfaces are rejected by check/run/build/emit-llvm/
# native-run. mid.anh also covers the imported signature before it is removed.
for label, args in (
    ("check stale interface", ["check", main]),
    ("run stale interface", ["run", main]),
    ("emit-llvm stale interface", ["emit-llvm", main]),
    ("native-run stale interface", ["native-run", main]),
):
    p = expect_fail(label, args, cwd=proj,
                    contains=["interface mismatch:", "(delta u32)"])
    if b"leaf.anh" not in p.stderr and b"mid.anh" not in p.stderr:
        fail(f"{label}: missing interface path", p.stderr)
    if b"check failed:" in p.stderr or b"run failed:" in p.stderr:
        fail(f"{label}: emitted duplicate generic failure line", p.stderr)

clean_fail = tmp / "clean_fail"
clean_fail.mkdir()
expect_fail("build stale interface",
            ["build", main, "-o", clean_fail / "app"], cwd=proj,
            contains=["interface mismatch:", "(delta u32)"])
if list(clean_fail.iterdir()):
    fail("stale interface build left artifacts", list(clean_fail.iterdir()))

# With mid.anh absent, recursive verification reaches the stale leaf.anh.
mid_anh.unlink()
for label, args in (
    ("check stale leaf.anh", ["check", main]),
    ("run stale leaf.anh", ["run", main]),
):
    expect_fail(label, args, cwd=proj,
                contains=["interface mismatch:", "leaf.anh",
                          "function base:", "(delta u32)"])
expect_fail("build stale leaf.anh",
            ["build", main, "-o", clean_fail / "app"], cwd=proj,
            contains=["interface mismatch:", "leaf.anh", "function base:",
                      "(delta u32)"])
if list(clean_fail.iterdir()):
    fail("stale leaf interface build left artifacts",
         list(clean_fail.iterdir()))

# Regenerate the changed interfaces; downstream rebuilds and both backends
# produce the new value: base(5,3)=10, mid=20, +tag 7 = 27.
expect_ok("regenerate leaf interface", ["anh", leaf, "-o", leaf_anh], cwd=proj)
expect_ok("regenerated leaf check", ["anh", "--check", leaf_anh, leaf],
          cwd=proj, stdout_contains=b"anh check ok:")
expect_ok("regenerate mid interface", ["anh", mid, "-o", mid_anh], cwd=proj)
expect_ok("regenerated mid check", ["anh", "--check", mid_anh, mid],
          cwd=proj, stdout_contains=b"anh check ok:")
interp_lines(main, ["27"], cwd=proj)
expect_build("interface change rebuilds downstream",
             ["build", main, "-o", app], cwd=proj)
run_exe(app, "27\n")
before = clang_calls()
expect_up_to_date("cache hit after interface update",
                  ["build", main, "-o", app], before, cwd=proj)

# Corrupt interface: build/run/check fail and leave no output/cache artifacts.
good_leaf_anh = leaf_anh.read_bytes()
leaf_anh.write_bytes(b"{{{")
for label, args in (
    ("check corrupt interface", ["check", main]),
    ("run corrupt interface", ["run", main]),
    ("build corrupt interface", ["build", main, "-o", clean_fail / "app"]),
):
    expect_fail(label, args, cwd=proj,
                contains=["interface check failed:", "leaf.anh"])
if list(clean_fail.iterdir()):
    fail("corrupt interface build left artifacts", list(clean_fail.iterdir()))
expect_fail("anh --check corrupt interface",
            ["anh", "--check", leaf_anh, leaf], cwd=proj,
            contains=["invalid interface"])
leaf_anh.write_bytes(b"")
expect_fail("empty interface file", ["build", main, "-o", clean_fail / "app"],
            cwd=proj, contains=["interface check failed:", "leaf.anh"])
leaf_anh.write_bytes(good_leaf_anh)
expect_ok("restore interface", ["anh", "--check", leaf_anh, leaf], cwd=proj)

# Interface round-trip remains deterministic.
r1 = expect_ok("deterministic interface #1", ["anh", leaf], cwd=proj)
r2 = expect_ok("deterministic interface #2", ["anh", leaf], cwd=proj)
if r1.stdout != r2.stdout or sha256(r1.stdout) != sha256(r2.stdout):
    fail("interface generation is not deterministic")

# ---------------------------------------------------------------------------
# 3. Cache boundaries: corrupt cache, deleted output, --force, dry-run.
# ---------------------------------------------------------------------------
cache = Path(str(app) + ".anlcache")
cache.write_text("{{{ not a cache\n")
expect_build("corrupt cache rewrite", ["build", main, "-o", app], cwd=proj)
lines = cache.read_text().splitlines()
if len(lines) != 3 or lines[0] != "anlangc-build-cache 1" or \
        not lines[2].startswith("fingerprint="):
    fail("rewritten cache format mismatch", lines)
before = clang_calls()
expect_up_to_date("cache hit after corrupt cache rewrite",
                  ["build", main, "-o", app], before, cwd=proj)
app.unlink()
expect_build("deleted output rebuilds", ["build", main, "-o", app], cwd=proj)
before = clang_calls()
expect_build("--force rebuilds", ["build", main, "-o", app, "--force"],
             cwd=proj)
if clang_calls() != before + 1:
    fail("--force clang count mismatch")

dry_dir = tmp / "dry"
dry_dir.mkdir()
before = clang_calls()
p = expect_ok("dry-run", ["build", main, "-o", dry_dir / "app", "--dry-run"],
              cwd=proj)
if clang_calls() != before:
    fail("dry-run invoked clang")
if list(dry_dir.iterdir()):
    fail("dry-run left artifacts", list(dry_dir.iterdir()))

# Bad source fails cleanly on interpreter and native without leaving temp files.
bad_src = tmp / "bad.anl"
bad_src.write_text("(anl 1 (module bad)\n")
bad_clean = tmp / "bad_clean"
bad_clean.mkdir()
expect_fail("interpreter bad source", ["run", bad_src])
expect_fail("native bad source", ["build", bad_src, "-o", bad_clean / "app"])
if list(bad_clean.iterdir()):
    fail("bad native build left artifacts", list(bad_clean.iterdir()))

# ---------------------------------------------------------------------------
# 4. Generic `.anh` templates and instance cache.
# ---------------------------------------------------------------------------
gen = tmp / "gen"
gen.mkdir()
glib = gen / "glib.anl"
gmain = gen / "gmain.anl"
glib_anh = gen / "glib.anh"
gapp = gen / "gapp"
GLIB_SRC = """(anl 1
  (module inc.glib)
  (fn id
    (type-params (T))
    (params (x T))
    (ret T)
    (effects)
    (return x))
  (fn other
    (type-params (T))
    (params (x T))
    (ret T)
    (effects)
    (return x))
  (fn helper
    (params (x u32))
    (ret u32)
    (effects)
    (return (add x (const u32 1)))))
"""
GMAIN_SRC = """(anl 1
  (module inc.gmain)
  (import "glib.anl" (only id))
  (fn main
    (params)
    (ret u32)
    (effects io)
    (println (call (inst id u32) (const u32 41)))
    (return (const u32 0))))
"""
glib.write_text(GLIB_SRC)
gmain.write_text(GMAIN_SRC)
expect_ok("generate generic interface", ["anh", glib, "-o", glib_anh],
          cwd=gen)
gen_text = glib_anh.read_text()
for needle in ["(templates", "(fn id (type-params (T))",
               "(fn other (type-params (T))"]:
    if needle not in gen_text:
        fail(f"generic .anh missing {needle!r}", gen_text)


def parse_inst_manifest(path):
    if not path.exists():
        fail("missing instance cache manifest", str(path))
    lines = path.read_text().splitlines()
    if len(lines) < 3 or lines[0] != "anlangc-instance-cache 1" or \
            not lines[1].startswith("version="):
        fail("bad instance cache header", lines)
    entries = {}
    order = []
    for line in lines[2:]:
        if not line.startswith("instance=") or " key=" not in line:
            fail("malformed instance cache line", line)
        symbol, key = line[len("instance="):].split(" key=", 1)
        if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
            fail("malformed instance key", line)
        entries[symbol] = key
        order.append(symbol)
    if order != sorted(order) or len(order) != len(set(order)):
        fail("instance manifest is not sorted/unique", order)
    if "/" in path.read_text() or "\\" in path.read_text():
        fail("instance manifest leaked path", path.read_text())
    return entries, path.read_bytes()


interp_lines(gmain, ["41"], cwd=gen)
expect_build("generic first build", ["build", gmain, "-o", gapp], cwd=gen)
run_exe(gapp, "41\n")
manifest = Path(str(gapp) + ".anlinstcache")
entries, raw_manifest = parse_inst_manifest(manifest)
if len(entries) != 1:
    fail("expected exactly one generic instance", entries)
id_symbol = next(iter(entries))
if "id" not in id_symbol or not id_symbol.startswith("anl_mono_"):
    fail("unexpected generic instance symbol", id_symbol)
before = clang_calls()
expect_up_to_date("generic cache hit", ["build", gmain, "-o", gapp], before,
                  cwd=gen)
entries_hit, raw_hit = parse_inst_manifest(manifest)
if raw_hit != raw_manifest:
    fail("generic cache hit changed instance manifest")

# Non-template helper body edit rebuilds (content hash) but keeps the template
# instance key and manifest byte-identical.
glib.write_text(GLIB_SRC.replace("(const u32 1)", "(const u32 2)"))
expect_build("generic helper body edit", ["build", gmain, "-o", gapp], cwd=gen)
entries_helper, raw_helper = parse_inst_manifest(manifest)
if raw_helper != raw_manifest or entries_helper != entries:
    fail("non-template body edit changed instance cache",
         entries, entries_helper)
run_exe(gapp, "41\n")

# Unrelated template body edit rebuilds, but id's instance key is unchanged.
glib.write_text(glib.read_text().replace(
    "  (fn other\n    (type-params (T))\n    (params (x T))\n"
    "    (ret T)\n    (effects)\n    (return x))",
    "  (fn other\n    (type-params (T))\n    (params (x T))\n"
    "    (ret T)\n    (effects)\n    (let y x)\n    (return y))"))
expect_ok("regenerate generic interface after other edit",
          ["anh", glib, "-o", glib_anh], cwd=gen)
expect_build("unrelated template body edit",
             ["build", gmain, "-o", gapp], cwd=gen)
entries_other, raw_other = parse_inst_manifest(manifest)
if raw_other != raw_manifest or entries_other[id_symbol] != entries[id_symbol]:
    fail("unrelated template edit changed id instance key",
         entries, entries_other)

# Editing the instantiated template without regenerating .anh fails; both
# interpreter and native reject the stale template interface.
stale_glib = glib.read_text().replace(
    "  (fn id\n    (type-params (T))\n    (params (x T))\n"
    "    (ret T)\n    (effects)\n    (return x))",
    "  (fn id\n    (type-params (T))\n    (params (x T))\n"
    "    (ret T)\n    (effects)\n    (let y x)\n    (return y))")
if stale_glib == glib.read_text():
    fail("failed to construct template body edit")
glib.write_text(stale_glib)
for label, args in (
    ("run stale template .anh", ["run", gmain]),
    ("check stale template .anh", ["check", gmain]),
    ("build stale template .anh", ["build", gmain, "-o", gapp]),
):
    expect_fail(label, args, cwd=gen,
                contains=["interface mismatch:", "glib.anh",
                          "template function id:"])
expect_ok("regenerate stale template interface",
          ["anh", glib, "-o", glib_anh], cwd=gen)
expect_build("template body change rebuilds downstream",
             ["build", gmain, "-o", gapp], cwd=gen)
entries_changed, raw_changed = parse_inst_manifest(manifest)
if entries_changed[id_symbol] == entries[id_symbol]:
    fail("template body change did not change instance key",
         entries, entries_changed)
run_exe(gapp, "41\n")
interp_lines(gmain, ["41"], cwd=gen)

# Missing templates in an old-format interface fail on both backends.
stripped = gen_text[:gen_text.find("  (templates")] + ")\n"
glib_anh.write_text(stripped)
for label, args in (
    ("run missing template .anh", ["run", gmain]),
    ("build missing template .anh", ["build", gmain, "-o", gapp]),
):
    expect_fail(label, args, cwd=gen,
                contains=["interface mismatch:", "glib.anh",
                          "E_TYPE_INVALID [INTERFACE] generic template for",
                          "inc.glib.id<T>", "missing from interface"])
expect_ok("restore generic interface", ["anh", glib, "-o", glib_anh], cwd=gen)
expect_ok("restore generic build check", ["check", gmain], cwd=gen)
interp_lines(gmain, ["41"], cwd=gen)

# Malformed/empty template interface boundary.
glib_anh.write_bytes(b"(anh 1 (module inc.glib) (types) (functions) "
                     b"(templates (oops)))\n")
expect_fail("run malformed template .anh", ["run", gmain], cwd=gen,
            contains=["interface check failed:", "glib.anh"])
glib_anh.write_bytes(b"")
expect_fail("build empty template .anh", ["build", gmain, "-o", gapp], cwd=gen,
            contains=["interface check failed:", "glib.anh"])
expect_ok("regenerate generic interface final", ["anh", glib, "-o", glib_anh],
          cwd=gen)
before = clang_calls()
expect_up_to_date("cache hit after malformed interface recovery",
                  ["build", gmain, "-o", gapp], before, cwd=gen)
run_exe(gapp, "41\n")

# Stale/corrupt instance manifest triggers rebuild and is rewritten.
good_manifest = manifest.read_bytes()
manifest.write_text("{{{ not a manifest\n")
expect_build("corrupt instance manifest rewrite",
             ["build", gmain, "-o", gapp], cwd=gen)
if manifest.read_bytes() != good_manifest:
    fail("corrupt manifest was not rewritten to expected bytes")
before = clang_calls()
expect_up_to_date("generic cache hit after manifest recovery",
                  ["build", gmain, "-o", gapp], before, cwd=gen)

# ---------------------------------------------------------------------------
# 5. Concurrent build safety: per-output locking, atomic output/cache, and
#    clean failure/rebuild behavior.
# ---------------------------------------------------------------------------
conc = tmp / "conc"
conc.mkdir()
shutil.copyfile(leaf, conc / "leaf.anl")
shutil.copyfile(mid, conc / "mid.anl")
shutil.copyfile(util, conc / "util.anl")
shutil.copyfile(main, conc / "main.anl")
shutil.copyfile(leaf_anh, conc / "leaf.anh")
shutil.copyfile(util_anh, conc / "util.anh")
# mid.anh is body-insensitive and still matches the updated source.
expect_ok("mid interface consistency", ["anh", "--check", mid_anh, mid],
          cwd=proj, stdout_contains=b"anh check ok:")
shutil.copyfile(mid_anh, conc / "mid.anh")
conc_main = conc / "main.anl"
conc_out = conc / "app"


def conc_one(_):
    return run(["build", conc_main, "-o", conc_out], cwd=conc,
               extra_env={"ANLANG_SLEEP": "0.1"})


before = clang_calls()
with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
    results = list(pool.map(conc_one, range(6)))
bad = [r for r in results if r.returncode != 0]
if bad:
    fail("concurrent same-output build failed", bad[0].stdout, bad[0].stderr)
if clang_calls() != before + 1:
    fail("concurrent same-output builds should serialize to one clang call",
         f"got {clang_calls() - before}")
up = sum(1 for r in results if b"up to date" in r.stderr)
if up != len(results) - 1:
    fail("concurrent same-output waiters did not hit cache", up, results)
run_exe(conc_out, "27\n")
conc_cache = Path(str(conc_out) + ".anlcache")
cache_lines = conc_cache.read_text().splitlines()
if len(cache_lines) != 3 or cache_lines[0] != "anlangc-build-cache 1":
    fail("concurrent build cache format mismatch", cache_lines)
artifacts = sorted(p.name for p in conc.iterdir())
expected_artifacts = sorted([
    "leaf.anl", "leaf.anh", "mid.anl", "mid.anh", "util.anl", "util.anh",
    "main.anl", "app", "app.anlcache",
])
if artifacts != expected_artifacts:
    fail("concurrent build left unexpected artifacts", artifacts,
         expected_artifacts)
before = clang_calls()
expect_up_to_date("post-concurrency cache hit",
                  ["build", conc_main, "-o", conc_out], before, cwd=conc)

# Concurrent builds to distinct outputs are independent and each succeeds.
before = clang_calls()


def conc_distinct(i):
    out = conc / f"app_{i}"
    p = run(["build", conc_main, "-o", out], cwd=conc,
            extra_env={"ANLANG_SLEEP": "0.05"})
    return i, out, p


with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    distinct = list(pool.map(conc_distinct, range(4)))
for i, out, p in distinct:
    if p.returncode != 0:
        fail(f"distinct concurrent build {i} failed", p.stdout, p.stderr)
    if clang_calls() < before + 4:
        fail("distinct concurrent builds did not each invoke clang")
    run_exe(out, "27\n")
    if not Path(str(out) + ".anlcache").exists():
        fail(f"distinct concurrent build {i} missing cache")

# Concurrent generic builds share one output and write a valid manifest.
gen_conc_dir = tmp / "gen_conc"
gen_conc_dir.mkdir()
shutil.copyfile(glib, gen_conc_dir / "glib.anl")
shutil.copyfile(gmain, gen_conc_dir / "gmain.anl")
shutil.copyfile(glib_anh, gen_conc_dir / "glib.anh")
gen_conc_main = gen_conc_dir / "gmain.anl"
gen_conc_out = gen_conc_dir / "gapp"


def conc_gen_one(_):
    return run(["build", gen_conc_main, "-o", gen_conc_out],
               cwd=gen_conc_dir, extra_env={"ANLANG_SLEEP": "0.1"})


before = clang_calls()
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    gen_results = list(pool.map(conc_gen_one, range(4)))
if any(r.returncode != 0 for r in gen_results):
    first_bad = next(r for r in gen_results if r.returncode != 0)
    fail("concurrent generic build failed", first_bad.stdout, first_bad.stderr)
if clang_calls() != before + 1:
    fail("concurrent generic builds should serialize to one clang call",
         f"got {clang_calls() - before}")
run_exe(gen_conc_out, "41\n")
final_entries, final_raw = parse_inst_manifest(
    Path(str(gen_conc_out) + ".anlinstcache"))
if final_entries != entries_changed:
    fail("concurrent generic manifest mismatch", final_entries,
         entries_changed)
gen_artifacts = sorted(p.name for p in gen_conc_dir.iterdir())
if gen_artifacts != sorted([
        "glib.anl", "glib.anh", "gmain.anl", "gapp", "gapp.anlcache",
        "gapp.anlinstcache"]):
    fail("concurrent generic build left unexpected artifacts", gen_artifacts)
# No hidden temporary files anywhere in the test temp tree.
leftover = [str(p) for p in tmp.rglob(".anlangc-tmp-*")]
if leftover:
    fail("temporary build artifacts were left behind", leftover)

print("incremental hash smoke ok")
