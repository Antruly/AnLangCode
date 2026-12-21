#!/usr/bin/env python3
"""Verify the --manifest CLI option and anlangc manifest query command."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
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


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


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
        timeout=60,
    )


def module_text(module_id, value):
    return (
        f"(anl 1 (module {module_id})\n"
        "  (fn f (params) (ret i64) (effects)\n"
        f"    (return (const i64 {value}))))\n"
    )


def main_text(module_id, specs, body_call):
    imports = "".join(f'  (import "{spec}")\n' for spec in specs)
    return (
        f"(anl 1 (module {module_id})\n"
        f"{imports}"
        "  (fn main (params) (ret i64) (effects)\n"
        f"    (return {body_call})))\n"
    )


def text_result(result, label):
    if result.returncode != 0:
        fail(f"{label}: expected exit 0, got {result.returncode}",
             result.stdout, result.stderr)
    if result.stderr:
        fail(f"{label}: unexpected stderr", result.stderr)
    return result.stdout.decode("utf-8", "replace")


with tempfile.TemporaryDirectory(prefix="anlmanifest-cli-") as td:
    base = Path(td)

    # --- --manifest override skips upward discovery ---------------------
    override = base / "override"
    parent = override / "parent"
    proj = parent / "proj"
    write(parent / "anlang.toml",
          '[package]\n'
          'name = "decoy"\n'
          'include = ["decoy_inc"]\n')
    (parent / "decoy_inc").mkdir(parents=True)
    write(parent / "pick.anl", module_text("t.pick", 1))
    write(proj / "alt.toml",
          '[package]\n'
          'name = "proj"\n'
          'version = "0.2.0"\n'
          'include = ["src"]\n'
          '\n'
          '[dependencies]\n'
          'dep = { path = "../depdir" }\n')
    write(proj / "src" / "pick.anl", module_text("t.pick", 2))
    write(proj / "src" / "main.anl",
          main_text("t.main", ["pick.anl"], "(call t.pick.f)"))
    write(parent / "depdir" / "depmod.anl", module_text("t.dep", 5))
    write(proj / "src" / "depmain.anl",
          main_text("t.depmain", ["depmod.anl"], "(const i64 0)"))

    r = run(["run", "src/main.anl"], proj)
    check("decoy parent manifest is discovered without override",
          r.returncode == 0 and r.stdout == b"1\n" and not r.stderr,
          r.stdout, r.stderr)

    for label, args in [
        ("--manifest PATH overrides upward discovery",
         ["--manifest", "alt.toml", "run", "src/main.anl"]),
        ("--manifest=PATH matches --manifest PATH",
         ["--manifest=alt.toml", "run", "src/main.anl"]),
        ("--manifest after command and file is stripped",
         ["run", "src/main.anl", "--manifest", "alt.toml"]),
    ]:
        r = run(args, proj)
        if r.returncode != 0 or r.stdout != b"2\n" or r.stderr:
            fail(label, r.stdout, r.stderr)
        ok(label)

    r = run(["--manifest", "alt.toml", "check", "src/depmain.anl"], proj)
    check("explicit manifest dependency root resolves imports",
          r.returncode == 0 and b"check ok: t.depmain" in r.stdout and
          not r.stderr, r.stdout, r.stderr)

    ov_bin = proj / "override_bin"
    r = run(["build", "src/main.anl", "-o", str(ov_bin),
             "--manifest", "alt.toml", "--force"], proj)
    if r.returncode != 0 or r.stderr:
        fail("build -o routing with --manifest", r.stdout, r.stderr)
    p = subprocess.run([str(ov_bin)], cwd=str(proj),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=30)
    check("build -o uses manifest override",
          p.returncode == 2 and p.stdout == b"" and not p.stderr,
          p.returncode, p.stdout, p.stderr)

    r = run(["check", "src/depmain.anl"], proj)
    check("decoy manifest lacks dependency so resolution fails",
          r.returncode == 1 and "IO [IMPORT]" in r.stderr.decode(),
          r.stdout, r.stderr)

    r = run(["--manifest", "alt.toml", "manifest", "src/depmain.anl"], proj)
    data = json.loads(r.stdout)
    check("manifest query with override lists dependency resolution",
          r.returncode == 0 and not r.stderr and
          data["manifest"] == str((proj / "alt.toml").resolve()) and
          data["root"] == str(proj.resolve()) and
          data["package"] == "proj" and data["version"] == "0.2.0" and
          data["includes"] == [str((proj / "src").resolve())] and
          data["dependencies"] == [
              {"name": "dep",
               "path": str((parent / "depdir").resolve())}] and
          data["imports"] == [{
              "from": str((proj / "src" / "depmain.anl").resolve()),
              "spec": "depmod.anl",
              "resolved": str((parent / "depdir" / "depmod.anl").resolve()),
          }],
          r.stdout, r.stderr)

    # --- missing and malformed manifests --------------------------------
    missing = "missing-manifest.toml"
    r = run(["--manifest", missing, "check", "src/main.anl"], proj)
    err = r.stderr.decode("utf-8", "replace")
    check("missing --manifest file reports IO [MANIFEST]",
          r.returncode == 1 and r.stdout == b"" and
          "IO [MANIFEST]" in err and missing in err, r.stdout, r.stderr)

    r = run(["--json", "--manifest", missing, "check", "src/main.anl"], proj)
    lines = [ln for ln in r.stderr.decode("utf-8", "replace").splitlines()
             if ln.startswith("{")]
    check("missing --manifest JSON diagnostic fields",
          r.returncode == 1 and r.stdout == b"" and len(lines) == 1,
          r.stdout, r.stderr)
    diag = json.loads(lines[0])
    check("missing --manifest JSON code/rule/file/line/column",
          diag["code"] == "IO" and diag["rule"] == "MANIFEST" and
          diag["file"] == missing and diag["line"] == 0 and
          diag["column"] == 0 and missing in diag["message"],
          lines[0])

    bad_toml = proj / "bad.toml"
    write(bad_toml, '[package]\nname = "x"\ninclude = ["src"\n')
    r = run(["--manifest", "bad.toml", "check", "src/main.anl"], proj)
    err = r.stderr.decode("utf-8", "replace")
    canonical_bad = str(bad_toml.resolve())
    check("malformed --manifest reports 13(a) FORMAT diagnostic",
          r.returncode == 1 and r.stdout == b"" and
          "FORMAT [MANIFEST]" in err and canonical_bad in err and
          ":3:" in err, r.stdout, r.stderr)

    bad_sem = proj / "bad_sem.toml"
    write(bad_sem, '[package]\nname = "x"\nunknown = "y"\n')
    r = run(["--manifest", "bad_sem.toml", "check", "src/main.anl"], proj)
    err = r.stderr.decode("utf-8", "replace")
    check("invalid --manifest reports E_TYPE_INVALID diagnostic",
          r.returncode == 1 and r.stdout == b"" and
          "E_TYPE_INVALID [MANIFEST]" in err and
          str(bad_sem.resolve()) in err, r.stdout, r.stderr)

    # --- option usage errors -------------------------------------------
    for label, args in [
        ("duplicate --manifest PATH PATH",
         ["--manifest", "alt.toml", "--manifest", "alt.toml",
          "check", "src/main.anl"]),
        ("duplicate --manifest=PATH PATH",
         ["--manifest=alt.toml", "check", "--manifest", "alt.toml",
          "src/main.anl"]),
        ("duplicate --manifest=PATH --manifest=PATH",
         ["--manifest=alt.toml", "--manifest=alt.toml",
          "check", "src/main.anl"]),
        ("--manifest without value",
         ["check", "src/main.anl", "--manifest"]),
        ("--manifest empty value",
         ["--manifest=", "check", "src/main.anl"]),
        ("--manifest empty argument",
         ["--manifest", "", "check", "src/main.anl"]),
        ("fmt rejects --manifest",
         ["fmt", "--manifest", "alt.toml", "src/main.anl"]),
        ("fmt positional rejects --manifest",
         ["--manifest=alt.toml", "fmt", "src/main.anl"]),
        ("--help rejects --manifest",
         ["--manifest", "alt.toml", "--help"]),
        ("--version rejects --manifest",
         ["--version", "--manifest=alt.toml"]),
    ]:
        r = run(args, proj)
        check(label,
              r.returncode == 2 and r.stdout == b"" and bool(r.stderr),
              r.returncode, r.stdout, r.stderr)

    # --- anlangc manifest JSON output ----------------------------------
    rich = base / "rich"
    pkg = rich / "pkg"
    write(pkg / "anlang.toml",
          '[package]\n'
          'name = "pkg"\n'
          'version = "1.2.3"\n'
          'include = ["inc"]\n'
          '\n'
          '[dependencies]\n'
          'zeta = { path = "../dep_zeta" }\n'
          'alpha = { path = "../dep_alpha" }\n')
    write(pkg / "src" / "main.anl",
          main_text("t.main",
                    ["a.anl", "incmod.anl", "zeta.anl", "alpha.anl"],
                    "(call t.a.f)"))
    write(pkg / "src" / "a.anl",
          "(anl 1 (module t.a)\n"
          '  (import "b.anl")\n'
          "  (fn f (params) (ret i64) (effects)\n"
          "    (return (const i64 1))))\n")
    write(pkg / "src" / "b.anl", module_text("t.b", 2))
    write(pkg / "inc" / "incmod.anl", module_text("t.inc", 3))
    write(rich / "dep_alpha" / "alpha.anl", module_text("t.alpha", 4))
    write(rich / "dep_zeta" / "zeta.anl", module_text("t.zeta", 5))

    main_path = str((pkg / "src" / "main.anl").resolve())
    a_path = str((pkg / "src" / "a.anl").resolve())
    b_path = str((pkg / "src" / "b.anl").resolve())
    inc_path = str((pkg / "inc").resolve())
    expected = {
        "manifest": str((pkg / "anlang.toml").resolve()),
        "root": str(pkg.resolve()),
        "package": "pkg",
        "version": "1.2.3",
        "includes": [inc_path],
        "dependencies": [
            {"name": "alpha",
             "path": str((rich / "dep_alpha").resolve())},
            {"name": "zeta",
             "path": str((rich / "dep_zeta").resolve())},
        ],
        "imports": [
            {"from": main_path, "spec": "a.anl", "resolved": a_path},
            {"from": a_path, "spec": "b.anl", "resolved": b_path},
            {"from": main_path, "spec": "incmod.anl",
             "resolved": str((pkg / "inc" / "incmod.anl").resolve())},
            {"from": main_path, "spec": "zeta.anl",
             "resolved": str((rich / "dep_zeta" / "zeta.anl").resolve())},
            {"from": main_path, "spec": "alpha.anl",
             "resolved": str((rich / "dep_alpha" / "alpha.anl").resolve())},
        ],
    }
    expected_line = json.dumps(expected, separators=(",", ":"),
                               ensure_ascii=False) + "\n"

    r1 = run(["manifest", "src/main.anl"], pkg)
    if r1.returncode != 0 or r1.stderr:
        fail("manifest JSON query succeeds",
             r1.returncode, r1.stdout, r1.stderr)
    text = r1.stdout.decode("utf-8", "replace")
    data = json.loads(text)
    check("manifest JSON key order",
          list(data.keys()) == ["manifest", "root", "package", "version",
                                "includes", "dependencies", "imports"],
          text)
    check("manifest JSON dependency key order",
          all(list(d.keys()) == ["name", "path"]
              for d in data["dependencies"]), text)
    check("manifest JSON import key order",
          all(list(i.keys()) == ["from", "spec", "resolved"]
              for i in data["imports"]), text)
    check("manifest JSON values and deterministic ordering",
          text == expected_line, text, expected_line)
    ok("manifest JSON keys/values/order")

    r2 = run(["manifest", "src/main.anl"], pkg)
    check("manifest JSON is byte-identical on repeat",
          r2.returncode == 0 and r2.stdout == r1.stdout and not r2.stderr,
          r1.stdout, r2.stdout)

    r3 = run(["manifest", "pkg/src/main.anl"], rich)
    check("manifest JSON independent of cwd entry form",
          r3.returncode == 0 and r3.stdout == r1.stdout and not r3.stderr,
          r1.stdout, r3.stdout)

    r4 = run(["--manifest", "pkg/anlang.toml", "manifest",
              "pkg/src/main.anl"], rich)
    check("manifest query with --manifest matches discovery",
          r4.returncode == 0 and r4.stdout == r1.stdout and not r4.stderr,
          r1.stdout, r4.stderr)

    r5 = run(["--json", "manifest", "src/main.anl"], pkg)
    check("manifest success output is not wrapped by --json",
          r5.returncode == 0 and r5.stdout == r1.stdout and not r5.stderr,
          r1.stdout, r5.stderr)

    # --- no-manifest projects ------------------------------------------
    nomani = base / "nomani"
    write(nomani / "src" / "main.anl", module_text("t.only", 0))
    r = run(["manifest", "src/main.anl"], nomani)
    data = json.loads(r.stdout)
    expected_empty = json.dumps(
        {"manifest": None, "root": None, "package": None, "version": None,
         "includes": [], "dependencies": [], "imports": []},
        separators=(",", ":")) + "\n"
    check("no-manifest JSON has null metadata and empty lists",
          r.returncode == 0 and not r.stderr and
          r.stdout.decode() == expected_empty,
          r.stdout, r.stderr)

    write(nomani / "src" / "util.anl", module_text("t.util", 1))
    write(nomani / "inc" / "lib.anl", module_text("t.lib", 2))
    write(nomani / "src" / "withimp.anl",
          main_text("t.withimp", ["util.anl", "lib.anl"], "(const i64 0)"))
    r = run(["manifest", "src/withimp.anl"], nomani,
            env=make_env({"ANLANG_INCLUDE_PATH": str(nomani / "inc")}))
    data = json.loads(r.stdout)
    check("no-manifest imports list legacy relative/ANLANG_INCLUDE_PATH",
          r.returncode == 0 and not r.stderr and
          data["manifest"] is None and data["root"] is None and
          data["includes"] == [] and data["dependencies"] == [] and
          data["imports"] == [
              {"from": str((nomani / "src" / "withimp.anl").resolve()),
               "spec": "util.anl",
               "resolved": str((nomani / "src" / "util.anl").resolve())},
              {"from": str((nomani / "src" / "withimp.anl").resolve()),
               "spec": "lib.anl",
               "resolved": str((nomani / "inc" / "lib.anl").resolve())},
          ],
          r.stdout, r.stderr)

    write(nomani / "src" / "broken.anl",
          '(anl 1 (module t.broken) (import "nowhere.anl"))\n')
    r = run(["manifest", "src/broken.anl"], nomani)
    check("no-manifest unresolvable import keeps legacy error",
          r.returncode == 1 and r.stdout == b"" and
          "cannot read imported file" in r.stderr.decode(),
          r.stdout, r.stderr)

    # --- manifest-mode import failures ---------------------------------
    badimp = base / "badimp"
    write(badimp / "anlang.toml",
          '[package]\nname = "badimp"\ninclude = ["inc"]\n')
    (badimp / "inc").mkdir(parents=True)
    write(badimp / "src" / "main.anl",
          '(anl 1 (module t.badimp) (import "missing.anl"))\n')
    r = run(["--manifest", "anlang.toml", "check", "src/main.anl"], badimp)
    err = r.stderr.decode("utf-8", "replace")
    check("--manifest missing import reports IO [IMPORT]",
          r.returncode == 1 and r.stdout == b"" and
          "IO [IMPORT]" in err and "missing.anl" in err,
          r.stdout, r.stderr)

    r = run(["--manifest", "anlang.toml", "manifest", "src/main.anl"], badimp)
    check("manifest query missing import fails without partial JSON",
          r.returncode == 1 and r.stdout == b"" and
          "IO [IMPORT]" in r.stderr.decode(),
          r.stdout, r.stderr)

    r = run(["--json", "--manifest", "anlang.toml", "manifest",
             "src/main.anl"], badimp)
    lines = [ln for ln in r.stderr.decode("utf-8", "replace").splitlines()
             if ln.startswith("{")]
    check("manifest query import error --json diagnostic",
          r.returncode == 1 and r.stdout == b"" and len(lines) == 1 and
          json.loads(lines[0])["code"] == "IO" and
          json.loads(lines[0])["rule"] == "IMPORT",
          r.stdout, r.stderr)

    esc = base / "esc"
    write(esc / "anlang.toml",
          '[package]\nname = "esc"\ninclude = ["src"]\n')
    write(esc / "src" / "main.anl",
          '(anl 1 (module t.esc) (import "../../outside.anl"))\n')
    write(base / "outside.anl", module_text("t.out", 0))
    r = run(["--manifest", "anlang.toml", "manifest", "src/main.anl"], esc)
    err = r.stderr.decode("utf-8", "replace")
    check("manifest query escaping import reports E_TYPE_INVALID",
          r.returncode == 1 and r.stdout == b"" and
          "E_TYPE_INVALID [MANIFEST]" in err, r.stdout, r.stderr)

    # --- deps output byte-identical with and without manifest ----------
    depsproj = base / "depsproj"
    write(depsproj / "src" / "main.anl",
          '(anl 1 (module t.d) (import "util.anl"))\n')
    write(depsproj / "src" / "util.anl", module_text("t.util", 3))
    expected_deps = b'{"module":"t.d","imports":["util.anl"]}\n'
    r = run(["deps", "src/main.anl"], depsproj)
    check("deps output without manifest unchanged",
          r.returncode == 0 and r.stdout == expected_deps and not r.stderr,
          r.stdout, r.stderr)
    write(depsproj / "anlang.toml",
          '[package]\nname = "depsproj"\ninclude = ["src"]\n')
    r = run(["deps", "src/main.anl"], depsproj)
    check("deps output with manifest unchanged",
          r.returncode == 0 and r.stdout == expected_deps and not r.stderr,
          r.stdout, r.stderr)
    r = run(["--manifest", "anlang.toml", "deps", "src/main.anl"], depsproj)
    check("deps output with --manifest unchanged",
          r.returncode == 0 and r.stdout == expected_deps and not r.stderr,
          r.stdout, r.stderr)
    r = run(["--manifest=anlang.toml", "deps", "src/main.anl"], depsproj)
    check("deps output with --manifest= unchanged",
          r.returncode == 0 and r.stdout == expected_deps and not r.stderr,
          r.stdout, r.stderr)

    # --- legacy no-manifest parse/check/run/build unchanged ------------
    legacy = base / "legacy"
    write(legacy / "src" / "main.anl",
          "(anl 1 (module t.legacy)\n"
          '  (import "util.anl")\n'
          "  (fn main (params) (ret i64) (effects)\n"
          "    (return (call t.util.f))))\n")
    write(legacy / "src" / "util.anl", module_text("t.util", 9))

    r = run(["parse", "src/main.anl"], legacy)
    check("legacy parse output unchanged",
          r.returncode == 0 and r.stdout == b"parse ok: t.legacy\n" and
          not r.stderr, r.stdout, r.stderr)
    r = run(["check", "src/main.anl"], legacy)
    check("legacy check output unchanged",
          r.returncode == 0 and r.stdout == b"check ok: t.legacy\n" and
          not r.stderr, r.stdout, r.stderr)
    r = run(["run", "src/main.anl"], legacy)
    check("legacy run output unchanged",
          r.returncode == 0 and r.stdout == b"9\n" and not r.stderr,
          r.stdout, r.stderr)
    out_bin = legacy / "legacy_bin"
    r = run(["build", "src/main.anl", "-o", str(out_bin), "--force"], legacy)
    check("legacy build succeeds",
          r.returncode == 0 and not r.stderr, r.stdout, r.stderr)
    p = subprocess.run([str(out_bin)], cwd=str(legacy),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=30)
    check("legacy built executable result unchanged",
          p.returncode == 9 and p.stdout == b"" and not p.stderr,
          p.returncode, p.stdout, p.stderr)

print("manifest cli smoke ok")
