#!/usr/bin/env python3
"""Import expansion limit and stack regression gate.

Covers LANG-04 / D-012 / BA-007: the inline import expander in
src/text/anl_imports.c must not enforce fixed 64-module, 32-import-per-module
or 1024-symbol-per-category limits, must keep dynamic tables off large stack
frames, and must produce deterministic results under a low stack limit.
"""
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

CHECKS = 0


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def clean_env():
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE",
                "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE"):
        env.pop(key, None)
    return env


def run(args, stack_kb=None, timeout=120):
    env = clean_env()
    if stack_kb is None:
        cmd = [str(x) for x in args]
    else:
        command = "ulimit -s %d && exec " % stack_kb + " ".join(
            shlex.quote(str(x)) for x in args)
        cmd = ["bash", "-c", command]
    return subprocess.run(cmd, cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout)


def write_project(proj, files, entry="main.anl"):
    proj.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        path = proj / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return proj / entry


def expect_check_ok(label, src, module_id, stack_kb=None):
    global CHECKS
    r = run([ANLANG, "check", src], stack_kb=stack_kb)
    expected = ("check ok: %s\n" % module_id).encode()
    if r.returncode != 0 or r.stdout != expected or r.stderr:
        fail(label + ": check failed", r.stdout, r.stderr)
    CHECKS += 1


def expect_run(label, src, expected_stdout, stack_kb=None):
    global CHECKS
    r = run([ANLANG, "run", src], stack_kb=stack_kb)
    expected = expected_stdout + b"0\n"
    if r.returncode != 0 or r.stdout != expected or r.stderr:
        fail(label + ": run mismatch",
             "rc=%d" % r.returncode,
             "stdout=" + repr(r.stdout),
             "expected=" + repr(expected),
             "stderr=" + repr(r.stderr))
    CHECKS += 1
    return r.stdout


def expect_lower_deterministic(label, src, stack_kb=None):
    global CHECKS
    r1 = run([ANLANG, "lower", src], stack_kb=stack_kb)
    r2 = run([ANLANG, "lower", src], stack_kb=stack_kb)
    if r1.returncode != 0 or r2.returncode != 0 or r1.stderr or r2.stderr:
        fail(label + ": lower failed", r1.stdout, r1.stderr, r2.stderr)
    if not r1.stdout or r1.stdout != r2.stdout:
        fail(label + ": lower output is not deterministic",
             hashlib.sha256(r1.stdout).hexdigest(),
             hashlib.sha256(r2.stdout).hexdigest())
    CHECKS += 1
    return r1.stdout


def test_many_modules(proj):
    files = {}
    for i in range(70):
        files["m%d.anl" % i] = (
            "(anl 1 (module limits.m%d)\n"
            "  (fn val (params) (ret u32) (effects)\n"
            "    (return (const u32 %d))))\n" % (i, i))
    imports = "\n".join('  (import "m%d.anl")' % i for i in range(70))
    acc = "(const u32 0)"
    for i in range(70):
        acc = "(add %s (call limits.m%d.val))" % (acc, i)
    files["main.anl"] = (
        "(anl 1 (module limits.many_modules)\n"
        + imports +
        "\n  (fn main (params) (ret u32) (effects io)\n"
        "    (println %s)\n"
        "    (return (const u32 0))))\n" % acc)
    src = write_project(proj, files)
    expected = b"2415\n0\n"
    expect_check_ok("70 modules", src, "limits.many_modules")
    first = expect_run("70 modules run", src, b"2415\n")
    second = expect_run("70 modules run repeat", src, b"2415\n")
    if first != second or first != expected:
        fail("70 modules non-deterministic run", first, second)
    lowered = expect_lower_deterministic("70 modules", src)
    for marker in (b"m0", b"m69", b"val"):
        if marker not in lowered:
            fail("70 modules lower missing marker %r" % marker)
    expect_run("70 modules low stack", src, b"2415\n", stack_kb=1024)
    expect_lower_deterministic("70 modules low stack lower", src, stack_kb=1024)


def test_many_imports(proj):
    global CHECKS
    files = {}
    for i in range(40):
        files["imp%d.anl" % i] = (
            "(anl 1 (module limits.imp%d)\n"
            "  (fn val (params) (ret u32) (effects)\n"
            "    (return (const u32 %d))))\n" % (i, i))
    imports = "\n".join('  (import "imp%d.anl")' % i for i in range(40))
    acc = "(const u32 0)"
    for i in range(40):
        acc = "(add %s (call limits.imp%d.val))" % (acc, i)
    files["main.anl"] = (
        "(anl 1 (module limits.many_imports)\n"
        + imports +
        "\n  (fn main (params) (ret u32) (effects io)\n"
        "    (println %s)\n"
        "    (return (const u32 0))))\n" % acc)
    src = write_project(proj, files)
    expect_check_ok("40 imports", src, "limits.many_imports")
    first = expect_run("40 imports run", src, b"780\n")
    second = expect_run("40 imports run repeat", src, b"780\n")
    if first != second:
        fail("40 imports non-deterministic run", first, second)
    expect_lower_deterministic("40 imports", src)
    report = proj / "many_imports.graph.json"
    exe = proj / "many_imports.bin"
    r = run([ANLANG, "build", src, "-o", exe,
             "--module-graph-json", report])
    if r.returncode != 0 or r.stderr:
        fail("40 imports build failed", r.stdout, r.stderr)
    try:
        graph = json.loads(report.read_text())
    except (OSError, ValueError) as exc:
        fail("40 imports module graph JSON invalid", str(exc))
    root_mod = next((m for m in graph.get("modules", [])
                     if m.get("module") == "limits.many_imports"), None)
    if root_mod is None or len(root_mod.get("dependencies", [])) != 40:
        fail("40 imports module graph lost dependencies", root_mod)
    rn = run([exe])
    if rn.returncode != 0 or rn.stdout != b"780\n" or rn.stderr:
        fail("40 imports native output mismatch", rn.stdout, rn.stderr)
    CHECKS += 1
    expect_run("40 imports low stack", src, b"780\n", stack_kb=1024)


def test_many_functions(proj):
    fns = "\n".join(
        "  (fn f%d (params) (ret u32) (effects)\n"
        "    (return (const u32 %d)))" % (i, i) for i in range(1100))
    files = {
        "bigfn.anl": "(anl 1 (module limits.bigfn)\n" + fns + ")\n",
        "main.anl": (
            "(anl 1 (module limits.many_functions)\n"
            '  (import "bigfn.anl")\n'
            "  (fn main (params) (ret u32) (effects io)\n"
            "    (println (add (add (call limits.bigfn.f0)\n"
            "                       (call limits.bigfn.f1024))\n"
            "                  (call limits.bigfn.f1099)))\n"
            "    (return (const u32 0))))\n"),
    }
    src = write_project(proj, files)
    expect_check_ok("1100 functions", src, "limits.many_functions")
    first = expect_run("1100 functions run", src, b"2123\n")
    second = expect_run("1100 functions run repeat", src, b"2123\n")
    if first != second:
        fail("1100 functions non-deterministic run", first, second)
    lowered = expect_lower_deterministic("1100 functions", src)
    if b"f1099" not in lowered:
        fail("1100 functions lower missing f1099")
    expect_run("1100 functions low stack", src, b"2123\n", stack_kb=1024)


def test_many_types(proj):
    types = "\n".join(
        "  (type struct T%d (field x u32))" % i for i in range(1100))
    files = {
        "bigty.anl": (
            "(anl 1 (module limits.bigty)\n" + types +
            "\n  (fn f (params) (ret u32) (effects)\n"
            "    (return (const u32 9))))\n"),
        "main.anl": (
            "(anl 1 (module limits.many_types)\n"
            '  (import "bigty.anl" (only T1099 f))\n'
            "  (fn main (params) (ret u32) (effects io)\n"
            "    (println (call f))\n"
            "    (return (const u32 0))))\n"),
    }
    src = write_project(proj, files)
    expect_check_ok("1100 types", src, "limits.many_types")
    expect_run("1100 types run", src, b"9\n")
    expect_lower_deterministic("1100 types", src)
    expect_run("1100 types low stack", src, b"9\n", stack_kb=1024)


def test_many_consts(proj):
    consts = "\n".join(
        "  (const C%d u32 (const u32 %d))" % (i, i) for i in range(1100))
    files = {
        "bigc.anl": "(anl 1 (module limits.bigc)\n" + consts + ")\n",
        "main.anl": (
            "(anl 1 (module limits.many_consts)\n"
            '  (import "bigc.anl" (only (C1099 late) C1024))\n'
            "  (fn main (params) (ret u32) (effects io)\n"
            "    (println (add late C1024))\n"
            "    (return (const u32 0))))\n"),
    }
    src = write_project(proj, files)
    expect_check_ok("1100 consts", src, "limits.many_consts")
    expect_run("1100 consts run", src, b"2123\n")
    expect_lower_deterministic("1100 consts", src)
    expect_run("1100 consts low stack", src, b"2123\n", stack_kb=1024)


def test_negative_invariants(proj):
    global CHECKS
    files = {
        "a.anl": (
            '(anl 1 (module limits.cyc_a) (import "b.anl")\n'
            "  (fn a (params) (ret u32) (effects) (return (const u32 1))))\n"),
        "b.anl": (
            '(anl 1 (module limits.cyc_b) (import "a.anl")\n'
            "  (fn b (params) (ret u32) (effects) (return (const u32 2))))\n"),
    }
    write_project(proj / "cycle", files)
    r = run([ANLANG, "check", proj / "cycle" / "a.anl"])
    if r.returncode == 0 or b"cyclic module import" not in (r.stdout + r.stderr):
        fail("cyclic import invariant broken", r.stdout, r.stderr)
    CHECKS += 1
    missing = write_project(proj / "missing", {
        "lib.anl": (
            "(anl 1 (module limits.lib)\n"
            "  (fn present (params) (ret u32) (effects) (return (const u32 1))))\n"),
        "main.anl": (
            "(anl 1 (module limits.missing)\n"
            '  (import "lib.anl" (only absent))\n'
            "  (fn main (params) (ret u32) (effects) (return (const u32 0))))\n"),
    })
    r = run([ANLANG, "check", missing])
    if r.returncode == 0 or b"not exported" not in (r.stdout + r.stderr):
        fail("missing export invariant broken", r.stdout, r.stderr)
    CHECKS += 1


def main():
    with tempfile.TemporaryDirectory(prefix="anl-import-limits-") as td:
        proj = Path(td)
        test_many_modules(proj / "many_modules")
        test_many_imports(proj / "many_imports")
        test_many_functions(proj / "many_functions")
        test_many_types(proj / "many_types")
        test_many_consts(proj / "many_consts")
        test_negative_invariants(proj)
    print("IMPORT_LIMITS_OK (%d checks)" % CHECKS)


if __name__ == "__main__":
    main()
