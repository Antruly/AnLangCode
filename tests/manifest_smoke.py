#!/usr/bin/env python3
"""Verify anlang.toml manifest parsing, root discovery and diagnostics."""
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

PROGRAM = (
    "(anl 1 (module t.main) (fn main (params) (ret i64) (effects) "
    "(return (const i64 7))))\n"
)


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(args, cwd):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(cwd),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=20)


def make_project(base, name="proj", manifest=None, entry_subdir="src"):
    proj = base / name
    (proj / entry_subdir).mkdir(parents=True)
    entry = proj / entry_subdir / "main.anl"
    entry.write_text(PROGRAM)
    if manifest is not None:
        (proj / "anlang.toml").write_text(manifest)
    return proj


def expect_ok(label, result, stdout_contains=None):
    if result.returncode != 0:
        fail(f"{label}: expected success, got exit {result.returncode}",
             result.stdout, result.stderr)
    if stdout_contains is not None:
        text = result.stdout.decode("utf-8", "replace")
        if stdout_contains not in text:
            fail(f"{label}: missing stdout {stdout_contains!r}", result.stdout)
        if "MANIFEST" in result.stderr.decode("utf-8", "replace"):
            fail(f"{label}: unexpected manifest diagnostic", result.stderr)


def expect_error(label, proj, toml, code, line, message_part=None,
                 cmd=("check", "src/main.anl")):
    manifest = proj / "anlang.toml"
    manifest.write_text(toml)
    result = run(list(cmd), proj)
    if result.returncode != 1:
        fail(f"{label}: expected exit 1, got {result.returncode}",
             result.stdout, result.stderr)
    stderr = result.stderr.decode("utf-8", "replace")
    marker = f"{code} [MANIFEST] at {manifest}:{line}:"
    if marker not in stderr:
        fail(f"{label}: missing diagnostic marker {marker!r}", stderr)
    if message_part is not None and message_part not in stderr:
        fail(f"{label}: message missing {message_part!r}", stderr)
    jresult = run(["--json", *cmd], proj)
    if jresult.returncode != 1:
        fail(f"{label}: json expected exit 1, got {jresult.returncode}",
             jresult.stdout, jresult.stderr)
    lines = [ln for ln in jresult.stderr.decode("utf-8", "replace").splitlines()
             if ln.startswith("{")]
    if not lines:
        fail(f"{label}: no JSON diagnostic", jresult.stderr)
    data = json.loads(lines[0])
    for key in ("code", "rule", "file", "line", "column", "message"):
        if key not in data:
            fail(f"{label}: JSON diagnostic missing {key}", lines[0])
    if (data["code"] != code or data["rule"] != "MANIFEST" or
            data["file"] != str(manifest) or data["line"] != line or
            data["column"] < 1):
        fail(f"{label}: unexpected JSON diagnostic", lines[0])
    if message_part is not None and message_part not in data["message"]:
        fail(f"{label}: JSON message missing {message_part!r}", lines[0])


with tempfile.TemporaryDirectory(prefix="anlmanifest-") as tmp:
    base = Path(tmp)

    # --- accepted manifests ---------------------------------------------
    canonical = make_project(
        base, "canonical",
        '[package]\n'
        'name = "myapp"\n'
        'version = "0.2.0"\n'
        '\n'
        'include = ["src", "vendor"]\n'
        '\n'
        '[dependencies]\n'
        'anlang = { path = "../shared_dep" }\n')
    (base / "shared_dep").mkdir()
    (canonical / "vendor").mkdir()
    expect_ok("canonical check", run(["check", "src/main.anl"], canonical),
              "check ok: t.main")
    expect_ok("canonical run", run(["run", "src/main.anl"], canonical), "7")
    deps_out = run(["deps", "src/main.anl"], canonical)
    expect_ok("canonical deps", deps_out,
              '{"module":"t.main","imports":[]}')

    scaffold = make_project(
        base, "scaffold",
        'name = "myproject"\n'
        'entry = "src/main.anl"\n'
        '\n'
        '[build]\n'
        'out = "build/myproject"\n')
    expect_ok("editor scaffold", run(["check", "src/main.anl"], scaffold),
              "check ok: t.main")

    commented = make_project(
        base, "commented",
        '# leading comment\r\n'
        '[package]   # table comment\r\n'
        'name = "crlf_app"  # trailing\r\n'
        'version = "0.2.0"\r\n'
        '\r\n'
        'include = [ "src" ]   # one entry\r\n')
    expect_ok("comments and CRLF", run(["check", "src/main.anl"], commented),
              "check ok: t.main")

    # --- syntax / format errors -----------------------------------------
    proj = make_project(base, "err_unclosed")
    expect_error("unclosed string", proj, 'name = "abc\n',
                 "FORMAT", 1, "unclosed string literal")

    proj = make_project(base, "err_escape")
    expect_error("bad escape", proj, 'name = "a\\q"\n',
                 "FORMAT", 1, "escape")

    proj = make_project(base, "err_array_table")
    expect_error("array table", proj, 'name = "x"\n[[include]]\n',
                 "FORMAT", 2, "array tables")

    proj = make_project(base, "err_multiline")
    expect_error("multi-line array", proj,
                 'name = "x"\ninclude = [\n  "src"\n]\n',
                 "FORMAT", 2, "multi-line arrays")

    proj = make_project(base, "err_badkey")
    expect_error("invalid key", proj, 'name = "x"\n1bad = "y"\n',
                 "FORMAT", 2, "invalid key")

    proj = make_project(base, "err_quoted_key")
    expect_error("quoted key", proj, 'name = "x"\n"key" = "y"\n',
                 "FORMAT", 2, "quoted keys")

    proj = make_project(base, "err_dotted_key")
    expect_error("dotted key", proj, 'name = "x"\nfoo.bar = "y"\n',
                 "FORMAT", 2, "dotted keys")

    proj = make_project(base, "err_oversize")
    expect_error("oversize", proj, 'name = "x"\n#' + ("a" * 1048576),
                 "FORMAT", 1, "1 MiB")

    proj = make_project(base, "err_256")
    items = ",".join('"src"' for _ in range(257))
    expect_error("array limit", proj,
                 'name = "x"\ninclude = [' + items + ']\n',
                 "FORMAT", 2, "256")

    # --- duplicates / mutex conflicts -----------------------------------
    proj = make_project(base, "err_dupkey")
    expect_error("duplicate key", proj,
                 '[package]\nname = "a"\nname = "b"\n',
                 "E_DUPLICATE_NAME", 3, "duplicate key")

    proj = make_project(base, "err_dupheader")
    expect_error("duplicate header", proj,
                 '[package]\nname = "a"\n[package]\n',
                 "E_DUPLICATE_NAME", 3, "duplicate table header")

    proj = make_project(base, "err_dupdep")
    expect_error("duplicate dependency", proj,
                 'name = "a"\n[dependencies]\nfoo = { path = "src" }\n'
                 'foo = { path = "src" }\n',
                 "E_DUPLICATE_NAME", 4, "duplicate key 'foo'")

    proj = make_project(base, "err_bothnames")
    expect_error("package and top name", proj,
                 'name = "a"\n[package]\nname = "b"\n',
                 "E_DUPLICATE_NAME", 3, "declared both")

    proj = make_project(base, "err_out_conflict")
    expect_error("out conflict", proj,
                 'name = "a"\nout = "x"\n[build]\nout = "y"\n',
                 "E_DUPLICATE_NAME", 4, "mutually exclusive")

    proj = make_project(base, "err_output_conflict")
    expect_error("output conflict", proj,
                 'name = "a"\noutput = "x"\nout = "y"\n',
                 "E_DUPLICATE_NAME", 3, "mutually exclusive")

    # --- schema / semantic errors ---------------------------------------
    proj = make_project(base, "err_unknown_table")
    expect_error("unknown table", proj, 'name = "a"\n[extra]\n',
                 "E_TYPE_INVALID", 2, "unknown table")

    proj = make_project(base, "err_unknown_key")
    expect_error("unknown key", proj, 'name = "a"\nfoo = "b"\n',
                 "E_TYPE_INVALID", 2, "unknown key 'foo'")

    proj = make_project(base, "err_include_type")
    expect_error("include type", proj, 'name = "a"\ninclude = "src"\n',
                 "E_TYPE_INVALID", 2, "array of strings")

    proj = make_project(base, "err_empty_manifest")
    expect_error("missing name", proj, '',
                 "E_TYPE_INVALID", 1, "package name")

    proj = make_project(base, "err_package_no_name")
    expect_error("package requires name", proj,
                 '[package]\nversion = "1.0.0"\n',
                 "E_TYPE_INVALID", 1, "requires 'name'")

    proj = make_project(base, "err_reserved_pkg")
    expect_error("reserved package std", proj,
                 '[package]\nname = "std"\n',
                 "E_TYPE_INVALID", 2, "reserved package name 'std'")

    proj = make_project(base, "err_reserved_pkg_dot")
    expect_error("reserved package std.x", proj,
                 '[package]\nname = "std.io"\n',
                 "E_TYPE_INVALID", 2, "reserved package name 'std.io'")

    proj = make_project(base, "err_reserved_dep")
    expect_error("reserved dependency", proj,
                 'name = "a"\n[dependencies]\nstd = { path = "src" }\n',
                 "E_TYPE_INVALID", 3, "reserved dependency name 'std'")

    proj = make_project(base, "err_bad_pkg_name")
    expect_error("bad package name", proj, 'name = "1bad"\n',
                 "E_TYPE_INVALID", 1, "invalid package name")

    proj = make_project(base, "err_abs_entry")
    expect_error("absolute path", proj,
                 'name = "a"\nentry = "/absolute/path.anl"\n',
                 "E_TYPE_INVALID", 2, "absolute paths are not allowed")

    proj = make_project(base, "err_abs_include")
    expect_error("absolute include", proj,
                 'name = "a"\ninclude = ["/absolute/dir"]\n',
                 "E_TYPE_INVALID", 2, "absolute paths are not allowed")

    proj = make_project(base, "err_backslash")
    expect_error("backslash path", proj,
                 'name = "a"\nentry = "src\\\\main.anl"\n',
                 "E_TYPE_INVALID", 2, "forbidden character")

    proj = make_project(base, "err_wildcard")
    expect_error("wildcard path", proj,
                 'name = "a"\nentry = "src/*.anl"\n',
                 "E_TYPE_INVALID", 2, "forbidden character")

    proj = make_project(base, "err_escape_lexical")
    expect_error("include lexical escape", proj,
                 'name = "a"\ninclude = ["../x"]\n',
                 "E_TYPE_INVALID", 2, "escapes the package root")

    proj = make_project(base, "err_out_escape")
    expect_error("out lexical escape", proj,
                 'name = "a"\nout = "../build"\n',
                 "E_TYPE_INVALID", 2, "escapes the package root")

    proj = make_project(base, "err_missing_include")
    expect_error("missing include dir", proj,
                 'name = "a"\ninclude = ["vendor"]\n',
                 "E_TYPE_INVALID", 2, "cannot resolve path")

    proj = make_project(base, "err_include_file")
    (proj / "notadir").write_text("x")
    expect_error("include not a directory", proj,
                 'name = "a"\ninclude = ["notadir"]\n',
                 "E_TYPE_INVALID", 2, "not a directory")

    proj = make_project(base, "err_dup_include")
    (proj / "vendor").mkdir()
    expect_error("duplicate include", proj,
                 'name = "a"\ninclude = ["src", "vendor", "src"]\n',
                 "E_TYPE_INVALID", 2, "duplicate 'include'")

    proj = make_project(base, "err_include_dot")
    expect_error("include dot", proj,
                 'name = "a"\ninclude = ["."]\n',
                 "E_TYPE_INVALID", 2, "resolves to the package root")

    proj = make_project(base, "err_symlink_include")
    outside = base / "outside_dir"
    outside.mkdir()
    os.symlink(outside, proj / "escape_link")
    expect_error("include symlink escape", proj,
                 'name = "a"\ninclude = ["escape_link"]\n',
                 "E_TYPE_INVALID", 2, "resolves outside the package root")

    proj = make_project(base, "err_dep_missing")
    expect_error("missing dependency dir", proj,
                 'name = "a"\n[dependencies]\nfoo = { path = "../no_such" }\n',
                 "E_TYPE_INVALID", 3, "cannot resolve path")

    proj = make_project(base, "err_dep_self")
    expect_error("self dependency", proj,
                 'name = "a"\n[dependencies]\nself = { path = "." }\n',
                 "E_TYPE_INVALID", 3, "package root")

    proj = make_project(base, "err_dep_include_conflict")
    expect_error("dependency equals include", proj,
                 'name = "a"\ninclude = ["src"]\n[dependencies]\n'
                 'foo = { path = "src" }\n',
                 "E_TYPE_INVALID", 4, "same directory as an 'include'")

    proj = make_project(base, "err_dep_dup_root")
    shared = base / "dep_shared"
    shared.mkdir()
    expect_error("duplicate dependency root", proj,
                 'name = "a"\n[dependencies]\nfoo = { path = "../dep_shared" }\n'
                 'bar = { path = "../dep_shared" }\n',
                 "E_TYPE_INVALID", 4, "same directory as dependency")

    proj = make_project(base, "err_dep_type")
    expect_error("dependency not inline table", proj,
                 'name = "a"\n[dependencies]\nfoo = "src"\n',
                 "E_TYPE_INVALID", 3, "inline table")

    proj = make_project(base, "err_dep_extra_key")
    expect_error("dependency unknown key", proj,
                 'name = "a"\n[dependencies]\nfoo = { path = "src", version = "1" }\n',
                 "E_TYPE_INVALID", 3, "unknown key 'version'")

    proj = make_project(base, "err_dep_no_path")
    expect_error("dependency missing path", proj,
                 'name = "a"\n[dependencies]\nfoo = {}\n',
                 "E_TYPE_INVALID", 3, "missing 'path'")

    proj = make_project(base, "err_dep_backslash")
    expect_error("dependency backslash", proj,
                 'name = "a"\n[dependencies]\nfoo = { path = "..\\\\dep" }\n',
                 "E_TYPE_INVALID", 3, "forbidden character")

    # --- root discovery --------------------------------------------------
    disc = base / "discovery"
    (disc / "a" / "b" / "src").mkdir(parents=True)
    nested_entry = disc / "a" / "b" / "src" / "main.anl"
    nested_entry.write_text(PROGRAM)
    (disc / "anlang.toml").write_text('name = "parentpkg"\n')
    expect_ok("parent manifest found from nested entry",
              run(["check", "a/b/src/main.anl"], disc), "check ok: t.main")

    (disc / "a" / "anlang.toml").write_text('name = "nearestpkg"\n')
    expect_ok("nearest manifest wins",
              run(["check", "a/b/src/main.anl"], disc), "check ok: t.main")
    (disc / "a" / "anlang.toml").write_text('name = "nearestpkg"\nbroken = 1\n')
    result = run(["check", "a/b/src/main.anl"], disc)
    if result.returncode != 1 or b"FORMAT [MANIFEST]" not in result.stderr or \
            str(disc / "a" / "anlang.toml").encode() not in result.stderr:
        fail("nearest invalid manifest wins", result.stdout, result.stderr)
    if str(disc / "anlang.toml").encode() in result.stderr:
        fail("outer manifest used instead of nearest", result.stderr)

    # --- legacy mode without any manifest --------------------------------
    legacy = base / "legacy"
    (legacy / "src").mkdir(parents=True)
    (legacy / "src" / "main.anl").write_text(PROGRAM)
    for args, expected in [(["parse", "src/main.anl"], b"parse ok: t.main\n"),
                           (["check", "src/main.anl"], b"check ok: t.main\n"),
                           (["run", "src/main.anl"], b"7\n")]:
        result = run(args, legacy)
        if result.returncode != 0 or result.stdout != expected or \
                result.stderr != b"":
            fail(f"legacy {args[0]} changed", result.stdout, result.stderr)

    # --- manifest does not alter import resolution in 13(a) --------------
    imp_dir = base / "import_case"
    (imp_dir / "sub").mkdir(parents=True)
    (imp_dir / "lib.anl").write_text(
        "(anl 1 (module t.lib) (fn answer (params) (ret i64) (effects) "
        "(return (const i64 9))))\n")
    (imp_dir / "sub" / "main.anl").write_text(
        '(anl 1 (module t.main) (import "../lib.anl") '
        '(fn main (params) (ret i64) (effects) '
        '(return (call t.lib.answer))))\n')
    (imp_dir / "anlang.toml").write_text(
        '[package]\nname = "importpkg"\ninclude = ["sub"]\n')
    result = run(["run", "sub/main.anl"], imp_dir)
    expect_ok("valid manifest keeps relative import resolution", result, "9")
    (imp_dir / "anlang.toml").unlink()
    legacy_import = run(["run", "sub/main.anl"], imp_dir)
    expect_ok("legacy relative import", legacy_import, "9")
    if result.stdout != legacy_import.stdout:
        fail("manifest changed import output", result.stdout, legacy_import.stdout)

print("manifest smoke ok")
