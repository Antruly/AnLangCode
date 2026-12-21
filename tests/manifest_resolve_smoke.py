#!/usr/bin/env python3
"""Verify manifest-mode import resolution (docs/MODULES.md sections 3 and 6.2)."""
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
CASES = ROOT / "tests" / "cases"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def fail(label, *details):
    print(f"FAIL: {label}")
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def ok(label):
    print(f"ok - {label}")


def check(label, cond, *details):
    if not cond:
        fail(label, *details)
    ok(label)


def make_env(extra=None):
    env = os.environ.copy()
    env.pop("ANLANG_INCLUDE_PATH", None)
    if extra:
        env.update(extra)
    return env


def run(args, cwd, env=None):
    return subprocess.run(
        [str(ANLANG), *map(str, args)],
        cwd=str(cwd),
        env=env if env is not None else make_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
    )


def module_file(value):
    return (
        "(anl 1 (module t.pick) (fn f (params) (ret i64) (effects) "
        f"(return (const i64 {value}))))\n"
    )


def main_file(spec):
    return (
        "(anl 1 (module t.main)\n"
        f'  (import "{spec}")\n'
        "  (fn main (params) (ret i64) (effects)\n"
        "    (return (call t.pick.f))))\n"
    )


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def expect_run(label, project, spec, expected, cwd=None):
    write(project / "src" / "main.anl", main_file(spec))
    result = run(["run", "src/main.anl"], cwd if cwd is not None else project)
    if result.returncode != 0:
        fail(f"{label}: run failed", result.stdout, result.stderr)
    got = result.stdout.decode("utf-8", "replace").strip()
    if got != str(expected) or result.stderr:
        fail(f"{label}: unexpected output", result.stdout, result.stderr)
    ok(label)


def expect_fail(label, project, spec, needle, cwd=None, extra_env=None):
    write(project / "src" / "main.anl", main_file(spec))
    result = run(["check", "src/main.anl"],
                 cwd if cwd is not None else project, env=extra_env)
    stderr = result.stderr.decode("utf-8", "replace")
    if result.returncode != 1 or needle not in stderr:
        fail(f"{label}: expected failure containing {needle!r}",
             result.stdout, result.stderr)
    return stderr


with tempfile.TemporaryDirectory(prefix="anlmanifest-resolve-") as td:
    base = Path(td)

    # --- search order 0a/0b/1/2/3/4, include order, dependency sort --------
    order = base / "order"
    (order / "src").mkdir(parents=True)
    (order / "z_inc").mkdir()
    (order / "a_inc").mkdir()
    (base / "dep_alpha").mkdir()
    (base / "dep_zeta").mkdir()
    write(order / "anlang.toml",
          '[package]\n'
          'name = "order"\n'
          'include = ["z_inc", "a_inc"]\n'
          '\n'
          '[dependencies]\n'
          'zeta = { path = "../dep_zeta" }\n'
          'alpha = { path = "../dep_alpha" }\n')

    # 0a: absolute import works outside declared roots.
    write(base / "abs_outside.anl", module_file(60))
    expect_run("search 0a absolute", order, str(base / "abs_outside.anl"), 60)

    # 0b: explicit ./ has authority over package root (even when same basename).
    write(order / "src" / "relpick.anl", module_file(70))
    write(order / "relpick.anl", module_file(71))
    expect_run("search 0b explicit ./ authority", order, "./relpick.anl", 70)
    write(order / "src" / "main.anl", main_file("../relpick.anl"))
    write(order / "relpick.anl", module_file(72))
    r = run(["run", "src/main.anl"], order)
    check("search 0b explicit ../ inside package root",
          r.returncode == 0 and r.stdout.decode().strip() == "72",
          r.stdout, r.stderr)

    # explicit missing does not fall through to package root / include / deps
    write(order / "onlyroot.anl", module_file(73))
    stderr = expect_fail("explicit relative missing is authoritative", order,
                         "./onlyroot.anl", "IO [IMPORT]")
    check("explicit missing diagnostic has from:line:column",
          f"{(order / 'src' / 'main.anl').resolve()}:2:" in stderr and
          "tried roots:" not in stderr, stderr)

    # 1: package root precedes include roots and the importer directory.
    write(order / "pkgpick.anl", module_file(1))
    write(order / "a_inc" / "pkgpick.anl", module_file(2))
    write(base / "dep_alpha" / "pkgpick.anl", module_file(3))
    write(order / "src" / "pkgpick.anl", module_file(4))
    expect_run("search 1 package root first", order, "pkgpick.anl", 1)

    # 2: include array declaration order (z_inc before a_inc by declaration).
    write(order / "z_inc" / "incpick.anl", module_file(10))
    write(order / "a_inc" / "incpick.anl", module_file(20))
    write(order / "src" / "incpick.anl", module_file(21))
    expect_run("search 2 include declaration order", order,
               "incpick.anl", 10)

    # include roots precede dependency roots.
    write(order / "a_inc" / "incdep.anl", module_file(80))
    write(base / "dep_alpha" / "incdep.anl", module_file(81))
    expect_run("search 2 include precedes dependency", order,
               "incdep.anl", 80)

    # 3: dependency roots sorted by name ASCII (alpha before zeta).
    write(base / "dep_zeta" / "deppick.anl", module_file(30))
    write(base / "dep_alpha" / "deppick.anl", module_file(40))
    write(order / "src" / "deppick.anl", module_file(55))
    expect_run("search 3 dependency ASCII sort", order, "deppick.anl", 40)

    # 4: importer current directory fallback when 1-3 miss.
    write(order / "src" / "curpick.anl", module_file(50))
    expect_run("search 4 importer directory fallback", order, "curpick.anl", 50)

    # manifest resolution does not depend on the process working directory.
    write(order / "src" / "main.anl", main_file("pkgpick.anl"))
    r = run(["run", str(order / "src" / "main.anl")], base)
    check("resolution independent of cwd",
          r.returncode == 0 and r.stdout.decode().strip() == "1",
          r.stdout, r.stderr)

    # Include array order also works through a required "." path entry.
    write(order / "anlang.toml",
          '[package]\nname = "order"\ninclude = ["./z_inc", "a_inc"]\n'
          '[dependencies]\nzeta = { path = "../dep_zeta" }\n'
          'alpha = { path = "../dep_alpha" }\n')
    expect_run("include normalized declarations keep order", order,
               "incpick.anl", 10)

    # --- std/ reservation and std.* module-id guard ------------------------
    stdproj = base / "stdproj"
    (stdproj / "src").mkdir(parents=True)
    (stdproj / "inc").mkdir()
    (base / "std_dep").mkdir()
    write(stdproj / "anlang.toml",
          '[package]\nname = "stdproj"\ninclude = ["inc"]\n'
          '[dependencies]\ndep = { path = "../std_dep" }\n')
    write(stdproj / "std" / "only.anl", module_file(99))
    write(stdproj / "src" / "std" / "only.anl", module_file(98))
    stderr = expect_fail("std/ cannot be shadowed by package/current roots",
                         stdproj, "std/only.anl", "IO [IMPORT]")
    check("std/ missing lists only include/dependency roots",
          "package:" not in stderr and "current:" not in stderr, stderr)

    write(stdproj / "inc" / "std" / "only.anl", module_file(88))
    write(base / "std_dep" / "std" / "only.anl", module_file(77))
    expect_run("std/ resolves via include before dependency", stdproj,
               "std/only.anl", 88)
    (stdproj / "inc" / "std" / "only.anl").unlink()
    expect_run("std/ resolves via dependency skipping package root",
               stdproj, "std/only.anl", 77)

    write(stdproj / "inc" / "fake" / "evil.anl",
          "(anl 1 (module std.evil) (fn f (params) (ret i64) (effects) "
          "(return (const i64 66))))\n")
    write(stdproj / "src" / "main.anl",
          "(anl 1 (module t.main)\n"
          '  (import "fake/evil.anl")\n'
          "  (fn main (params) (ret i64) (effects)\n"
          "    (return (call std.evil.f))))\n")
    r = run(["check", "src/main.anl"], stdproj)
    err = r.stderr.decode("utf-8", "replace")
    check("std.* module-id guard rejects renamed path",
          r.returncode == 1 and "E_TYPE_INVALID [MANIFEST]" in err and
          re.search(r"main\.anl:\d+:\d+", err) is not None, r.stdout, r.stderr)

    write(stdproj / "inc" / "std" / "evil.anl",
          "(anl 1 (module std.evil) (fn f (params) (ret i64) (effects) "
          "(return (const i64 22))))\n")
    write(stdproj / "src" / "main.anl",
          "(anl 1 (module t.main)\n"
          '  (import "std/evil.anl")\n'
          "  (fn main (params) (ret i64) (effects)\n"
          "    (return (call std.evil.f))))\n")
    r = run(["run", "src/main.anl"], stdproj)
    check("std/ path allows std.* module via include",
          r.returncode == 0 and r.stdout.decode().strip() == "22",
          r.stdout, r.stderr)

    # --- escape hard errors, symlinks, missing diagnostics -----------------
    esc = base / "escape"
    (esc / "src").mkdir(parents=True)
    (esc / "inc").mkdir()
    write(base / "outside.anl",
          "(anl 1 (module t.out) (fn f (params) (ret i64) (effects) "
          "(return (const i64 5))))\n")
    write(esc / "anlang.toml", '[package]\nname = "escape"\ninclude = ["inc"]\n')
    main_path = esc / "src" / "main.anl"
    write(main_path,
          "(anl 1\n"
          "  (module t.main)\n"
          '  (import "../../outside.anl")\n'
          "  (fn main (params) (ret i64) (effects)\n"
          "    (return (call t.out.f))))\n")
    r = run(["check", "src/main.anl"], esc)
    err = r.stderr.decode("utf-8", "replace")
    check(".. escape hard error E_TYPE_INVALID [MANIFEST] with file:line",
          r.returncode == 1 and "E_TYPE_INVALID [MANIFEST]" in err and
          f"{main_path.resolve()}:3:" in err, r.stdout, r.stderr)
    jr = run(["--json", "check", "src/main.anl"], esc)
    jlines = [ln for ln in jr.stderr.decode("utf-8", "replace").splitlines()
              if ln.startswith("{")]
    jdata = json.loads(jlines[0]) if jlines else {}
    check("escape JSON diagnostic has code/rule/line",
          jr.returncode == 1 and jdata.get("code") == "E_TYPE_INVALID" and
          jdata.get("rule") == "MANIFEST" and jdata.get("line") == 3,
          jr.stdout, jr.stderr)

    os.symlink(base / "outside.anl", esc / "link.anl")
    write(main_path,
          "(anl 1\n"
          "  (module t.main)\n"
          '  (import "link.anl")\n'
          "  (fn main (params) (ret i64) (effects)\n"
          "    (return (call t.out.f))))\n")
    r = run(["check", "src/main.anl"], esc)
    err = r.stderr.decode("utf-8", "replace")
    check("symlink escape hard error E_TYPE_INVALID [MANIFEST] with file:line",
          r.returncode == 1 and "E_TYPE_INVALID [MANIFEST]" in err and
          f"{main_path.resolve()}:3:" in err, r.stdout, r.stderr)

    write(esc / "src" / "main.anl",
          "(anl 1\n"
          "  (module t.main)\n"
          '  (import "missing.anl")\n'
          "  (fn main (params) (ret i64) (effects)\n"
          "    (return (const i64 0))))\n")
    r = run(["check", "src/main.anl"], esc)
    err = r.stderr.decode("utf-8", "replace")
    check("missing import reports IO [IMPORT] with from:line and tried roots",
          r.returncode == 1 and "IO [IMPORT]" in err and
          f"{main_path.resolve()}:3:" in err and
          '"missing.anl"' in err.replace("'", '"') and
          "tried roots:" in err, r.stdout, r.stderr)

    # --- ANLANG_INCLUDE_PATH ignored in manifest, active in legacy ---------
    envproj = base / "envproj"
    (envproj / "src").mkdir(parents=True)
    envdir = base / "envdir"
    envdir.mkdir()
    write(envdir / "only.anl", module_file(9))
    write(envproj / "anlang.toml", 'name = "envproj"\n')
    env = make_env({"ANLANG_INCLUDE_PATH": str(envdir)})
    write(envproj / "src" / "main.anl", main_file("only.anl"))
    r = run(["check", "src/main.anl"], envproj, env=env)
    check("ANLANG_INCLUDE_PATH ignored in manifest mode",
          r.returncode == 1 and b"IO [IMPORT]" in r.stderr, r.stdout, r.stderr)
    (envproj / "anlang.toml").unlink()
    r = run(["run", "src/main.anl"], envproj, env=env)
    check("ANLANG_INCLUDE_PATH still works in legacy mode",
          r.returncode == 0 and r.stdout.decode().strip() == "9",
          r.stdout, r.stderr)

    # --- import cycle ------------------------------------------------------
    cyc = base / "cycle"
    (cyc / "src").mkdir(parents=True)
    write(cyc / "anlang.toml", 'name = "cycle"\n')
    write(cyc / "src" / "main.anl", main_file("b.anl"))
    write(cyc / "src" / "b.anl",
          "(anl 1 (module t.b) (import \"main.anl\")\n"
          "  (fn f (params) (ret i64) (effects) (return (const i64 2))))\n")
    r = run(["check", "src/main.anl"], cyc)
    check("import cycle still reports cyclic module import",
          r.returncode == 1 and
          b"cyclic module import" in r.stderr, r.stdout, r.stderr)

    # --- .anh interface verification propagates resolution errors ----------
    buildproj = base / "buildproj"
    (buildproj / "src").mkdir(parents=True)
    write(buildproj / "anlang.toml", 'name = "buildproj"\n')
    sub = buildproj / "src" / "sub.anl"
    sub_iface = buildproj / "src" / "sub.anh"
    write(sub,
          "(anl 1 (module t.sub)\n"
          "  (fn f (params) (ret i64) (effects) (return (const i64 1))))\n")
    gen = run(["anh", "src/sub.anl", "-o", "src/sub.anh"], buildproj)
    check("generated .anh fixture", gen.returncode == 0 and sub_iface.exists(),
          gen.stdout, gen.stderr)
    write(sub,
          "(anl 1 (module t.sub)\n"
          '  (import "missing.anl")\n'
          "  (fn f (params) (ret i64) (effects) (return (const i64 1))))\n")
    write(buildproj / "src" / "main.anl",
          "(anl 1 (module t.main)\n"
          '  (import "sub.anl")\n'
          "  (fn main (params) (ret i64) (effects)\n"
          "    (return (call t.sub.f))))\n")
    r = run(["build", "src/main.anl", "-o", str(base / "buildproj_out")],
            buildproj)
    check(".anh verification propagates missing import resolution error",
          r.returncode == 1 and b"IO [IMPORT]" in r.stderr and
          b"missing.anl" in r.stderr and
          not (base / "buildproj_out").exists(), r.stdout, r.stderr)

    # --- cache invalidation, clang call counts, .anlinstcache --------------
    real_clang = shutil.which("clang")
    if real_clang is None:
        fail("clang not found")
    wrapper = base / "clang-wrap.sh"
    count_log = base / "clang-count.log"
    wrapper.write_text(
        "#!/bin/sh\n"
        'echo call >> "$ANLANG_COUNT_LOG"\n'
        'exec "$ANLANG_REAL_CLANG" "$@"\n'
    )
    wrapper.chmod(0o755)
    count_log.write_text("")
    cenv = make_env({
        "ANLANG_CLANG": str(wrapper),
        "ANLANG_REAL_CLANG": real_clang,
        "ANLANG_COUNT_LOG": str(count_log),
    })

    def clang_calls():
        return len(count_log.read_text().splitlines())

    cacheproj = base / "cacheproj"
    (cacheproj / "src").mkdir(parents=True)
    (cacheproj / "inc").mkdir()
    write(cacheproj / "anlang.toml",
          '[package]\nname = "cacheproj"\ninclude = ["inc"]\n')
    lib_source = (
        "(anl 1 (module t.lib) (fn f (params) (ret i64) (effects) "
        "(return (const i64 2))))\n"
    )
    write(cacheproj / "inc" / "lib.anl", lib_source)
    write(cacheproj / "src" / "main.anl",
          "(anl 1 (module t.main)\n"
          '  (import "lib.anl")\n'
          "  (fn main (params) (ret i32) (effects io)\n"
          "    (println (call t.lib.f))\n"
          "    (return (const i32 0))))\n")
    app = base / "cacheproj_app"
    r = run(["build", "src/main.anl", "-o", str(app)], cacheproj, env=cenv)
    check("manifest build first clang call",
          r.returncode == 0 and clang_calls() == 1, r.stdout, r.stderr)
    r = run(["build", "src/main.anl", "-o", str(app)], cacheproj, env=cenv)
    check("manifest cache hit unchanged clang count",
          r.returncode == 0 and clang_calls() == 1 and
          b"up to date" in r.stderr, r.stdout, r.stderr)
    exe = subprocess.run([str(app)], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE)
    check("manifest-built executable runs", exe.returncode == 0 and
          exe.stdout.decode().strip() == "2", exe.stdout, exe.stderr)

    # Identical file in the higher-priority package root changes the resolved
    # target without changing expanded source; resolved_imports must invalidate.
    write(cacheproj / "lib.anl", lib_source)
    r = run(["build", "src/main.anl", "-o", str(app)], cacheproj, env=cenv)
    check("resolved target change invalidates cache",
          r.returncode == 0 and clang_calls() == 2 and
          b"up to date" not in r.stderr, r.stdout, r.stderr)
    r = run(["build", "src/main.anl", "-o", str(app)], cacheproj, env=cenv)
    check("cache hit after resolved target change",
          r.returncode == 0 and clang_calls() == 2 and
          b"up to date" in r.stderr, r.stdout, r.stderr)

    manifest_file = cacheproj / "anlang.toml"
    manifest_file.write_text(manifest_file.read_text() + "# comment change\n")
    r = run(["build", "src/main.anl", "-o", str(app)], cacheproj, env=cenv)
    check("manifest bytes change invalidates cache",
          r.returncode == 0 and clang_calls() == 3, r.stdout, r.stderr)
    r = run(["build", "src/main.anl", "-o", str(app)], cacheproj, env=cenv)
    check("cache hit after manifest bytes change",
          r.returncode == 0 and clang_calls() == 3 and
          b"up to date" in r.stderr, r.stdout, r.stderr)
    cache_lines = Path(str(app) + ".anlcache").read_text().splitlines()
    check(".anlcache format unchanged",
          len(cache_lines) == 3 and
          cache_lines[0] == "anlangc-build-cache 1" and
          cache_lines[1].startswith("version=") and
          re.fullmatch(r"fingerprint=[0-9a-f]{64}", cache_lines[2]) is not None,
          cache_lines)

    # .anlinstcache manifest stays path-free in manifest mode.
    instproj = base / "instproj"
    (instproj / "src").mkdir(parents=True)
    (instproj / "inc").mkdir()
    write(instproj / "anlang.toml",
          '[package]\nname = "instproj"\ninclude = ["inc"]\n')
    write(instproj / "inc" / "generics_dwarf_lib.anl",
          (CASES / "generics_dwarf_lib.anl").read_text())
    write(instproj / "src" / "main.anl",
          (CASES / "generics_dwarf_main.anl").read_text()
          .replace('"generics_dwarf_lib.anl"', '"generics_dwarf_lib.anl"'))
    inst_out = base / "instproj_app"
    before_calls = clang_calls()
    r = run(["build", "src/main.anl", "-o", str(inst_out)], instproj,
            env=cenv)
    instcache = Path(str(inst_out) + ".anlinstcache")
    inst_text = instcache.read_text() if instcache.exists() else ""
    check("manifest generic build produces path-free .anlinstcache",
          r.returncode == 0 and instcache.exists() and
          "instance=" in inst_text and "/" not in inst_text and
          "\\" not in inst_text and clang_calls() == before_calls + 1,
          r.stdout, r.stderr, inst_text)

    # --- no-manifest .anlcache behavior matches legacy ---------------------
    legacy = base / "legacy"
    (legacy / "src").mkdir(parents=True)
    write(legacy / "src" / "util.anl", lib_source)
    write(legacy / "src" / "main.anl",
          "(anl 1 (module t.main)\n"
          '  (import "util.anl")\n'
          "  (fn main (params) (ret i32) (effects io)\n"
          "    (println (call t.lib.f))\n"
          "    (return (const i32 0))))\n")
    legacy_out = base / "legacy_app"
    before_calls = clang_calls()
    r = run(["build", "src/main.anl", "-o", str(legacy_out)], legacy,
            env=cenv)
    check("legacy build first clang call",
          r.returncode == 0 and clang_calls() == before_calls + 1,
          r.stdout, r.stderr)
    r = run(["build", "src/main.anl", "-o", str(legacy_out)], legacy,
            env=cenv)
    check("legacy cache hit unchanged clang count",
          r.returncode == 0 and clang_calls() == before_calls + 1 and
          b"up to date" in r.stderr, r.stdout, r.stderr)
    lcache = Path(str(legacy_out) + ".anlcache").read_text().splitlines()
    check("legacy .anlcache has unchanged three-line format",
          len(lcache) == 3 and lcache[0] == "anlangc-build-cache 1" and
          re.fullmatch(r"fingerprint=[0-9a-f]{64}", lcache[2]) is not None,
          lcache)
    write(legacy / "src" / "util.anl",
          lib_source.replace("(const i64 2)", "(const i64 3)"))
    r = run(["build", "src/main.anl", "-o", str(legacy_out)], legacy,
            env=cenv)
    check("legacy imported-source change invalidates cache",
          r.returncode == 0 and clang_calls() == before_calls + 2,
          r.stdout, r.stderr)

    # --- deps output stays literal and unchanged ---------------------------
    write(order / "src" / "main.anl",
          "(anl 1 (module t.main)\n"
          '  (import "pkgpick.anl")\n'
          "  (fn main (params) (ret i64) (effects)\n"
          "    (return (call t.pick.f))))\n")
    r = run(["deps", "src/main.anl"], order)
    check("deps emits literal import strings unchanged",
          r.returncode == 0 and
          r.stdout == b'{"module":"t.main","imports":["pkgpick.anl"]}\n' and
          r.stderr == b"", r.stdout, r.stderr)

print("manifest resolve smoke ok")
