#!/usr/bin/env python3
"""Linux gate for the Windows platform-independent stdlib suite.

Checks the manifest, the host driver script syntax/commands, generated batch
script structure, negative argument handling, and runs every suite program on
the host interpreter and native backend against its golden output.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "win_test_suite.sh"
MANIFEST = ROOT / "tests" / "win_suite" / "manifest.txt"
SUITE_DIR = ROOT / "tests" / "win_suite"
ANLANG = ROOT / "build" / "anlangc"

EXPECTED_CATEGORIES = {
    "containers", "strings", "json", "utf-8", "math", "regex",
    "fs", "process", "time", "os", "threads",
}


def fail(msg, proc=None):
    print("FAIL:", msg)
    if proc is not None:
        print("  rc:", proc.returncode)
        print("  stdout:", proc.stdout.decode("utf-8", "replace")[:4000])
        print("  stderr:", proc.stderr.decode("utf-8", "replace")[:4000])
    sys.exit(1)


def run(args, env=None):
    e = os.environ.copy()
    if env:
        e.update(env)
    return subprocess.run(args, cwd=str(ROOT), env=e,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def parse_manifest():
    rows = []
    seen = set()
    for lineno, raw in enumerate(MANIFEST.read_text().splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 3:
            fail(f"manifest line {lineno} malformed: {raw!r}")
        name, category, modes = parts
        if name in seen:
            fail(f"duplicate manifest test: {name}")
        seen.add(name)
        mode_set = set(modes.split(","))
        if mode_set != {"interpreter", "native"}:
            fail(f"manifest line {lineno} modes not interpreter+native: {modes!r}")
        rows.append((name, category, modes))
    return rows


def main():
    if not ANLANG.exists():
        fail("build/anlangc missing; run make first")
    if not SCRIPT.exists():
        fail("scripts/win_test_suite.sh missing")
    if not os.access(SCRIPT, os.X_OK):
        fail("scripts/win_test_suite.sh is not executable")

    # --- manifest and golden-output inventory --------------------------
    rows = parse_manifest()
    if not rows:
        fail("empty manifest")
    names = [r[0] for r in rows]
    categories = {r[1] for r in rows}
    missing_cat = EXPECTED_CATEGORIES - categories
    if missing_cat:
        fail(f"manifest missing required categories: {sorted(missing_cat)}")
    for name, category, _modes in rows:
        src = SUITE_DIR / f"{name}.anl"
        exp = SUITE_DIR / f"{name}.expected"
        if not src.is_file():
            fail(f"missing test source: {src}")
        if not exp.is_file():
            fail(f"missing expected output: {exp}")
        text = exp.read_text(encoding="utf-8")
        if not text.endswith("\n") or len(text.splitlines()) < 2:
            fail(f"expected output invalid for {name}")
        if not text.splitlines()[-1].endswith("-ok"):
            fail(f"expected output for {name} lacks final -ok marker")
        # Every test declares both entry points.
        source = src.read_text(encoding="utf-8")
        if "(fn main" not in source or "(module winsuite." not in source:
            fail(f"{name}.anl is not a self-contained winsuite module")
    host_exp = (SUITE_DIR / "regex_contract.expected").read_text(encoding="utf-8")
    win_exp = (SUITE_DIR / "regex_contract.expected.windows").read_text(encoding="utf-8")
    if "regex-supported" not in host_exp or "regex-enosys" in host_exp:
        fail("regex_contract host expected output wrong")
    if "regex-enosys" not in win_exp or "regex-supported" in win_exp:
        fail("regex_contract Windows expected output wrong")
    if host_exp == win_exp:
        fail("regex_contract platform expectations must differ")
    os_host = (SUITE_DIR / "os.expected").read_text(encoding="utf-8")
    os_win = (SUITE_DIR / "os.expected.windows").read_text(encoding="utf-8")
    if "epoll-supported" not in os_host or "epoll-enosys" in os_host:
        fail("os host expected output wrong")
    if "epoll-enosys" not in os_win or "epoll-supported" in os_win:
        fail("os Windows expected output wrong")
    # Boundary expectations exist for both platform-dependent branches.
    win_exp_lines = win_exp.splitlines()
    if win_exp_lines[-1] != "regex-contract-ok" or win_exp_lines[1] != "regex-enosys":
        fail("regex_contract Windows expectation malformed")
    print(f"ok: manifest ({len(rows)} tests, {len(categories)} categories)")

    # --- shell syntax + driver list/selection --------------------------
    p = run(["bash", "-n", str(SCRIPT)])
    if p.returncode != 0:
        fail("win_test_suite.sh bash syntax check failed", p)
    p = run([str(SCRIPT), "list"], env={"ANLANG": str(ANLANG)})
    if p.returncode != 0:
        fail("win_test_suite.sh list failed", p)
    listed = [line.split("\t") for line in
              p.stdout.decode("utf-8").splitlines() if line.strip()]
    if [r[0] for r in listed] != names:
        fail("win_test_suite.sh list does not match manifest", p)
    if any(len(r) != 3 for r in listed):
        fail("win_test_suite.sh list output malformed", p)
    p = run([str(SCRIPT), "list", "--only", "containers,math"])
    if p.returncode != 0:
        fail("win_test_suite.sh list --only failed", p)
    only_names = [line.split("\t")[0] for line in
                  p.stdout.decode("utf-8").splitlines() if line.strip()]
    if only_names != ["containers", "math"]:
        fail(f"win_test_suite.sh list --only wrong: {only_names}", p)
    p = run([str(SCRIPT), "list", "--only", "no_such_test"])
    if p.returncode != 0 or p.stdout.strip():
        fail("win_test_suite.sh list --only empty selection did not return empty", p)
    print("ok: script syntax, manifest listing and --only selection")

    # --- negative and boundary command-line handling -------------------
    for args, needle in [
        (["bogus-command"], b"unknown command"),
        (["emit-cmd"], b"emit-cmd requires an output file"),
        (["stage"], b"stage requires a directory"),
        (["linux", "--anlangc", "/nonexistent/anlangc"], b"anlangc not found"),
        (["linux", "--only", "no_such_test"], b"no tests selected"),
        (["list", "--bogus-option"], b"unknown argument"),
        (["build-windows", "--out"], b"--out requires a directory"),
    ]:
        p = run([str(SCRIPT)] + args)
        if p.returncode == 0:
            fail(f"negative case unexpectedly succeeded: {args}", p)
        if needle not in p.stderr:
            fail(f"negative case missing diagnostic {needle!r}: {args}", p)
    p = run([str(SCRIPT), "--help"])
    if p.returncode != 0 or b"vm-commands" not in p.stdout:
        fail("win_test_suite.sh --help failed", p)
    print("ok: negative and boundary argument handling")

    # --- generated guest batch script ----------------------------------
    with tempfile.TemporaryDirectory(prefix="anl-win-suite-gate-") as td:
        tmp = Path(td)
        batch = tmp / "run.cmd"
        p = run([str(SCRIPT), "emit-cmd", str(batch)])
        if p.returncode != 0:
            fail("emit-cmd failed", p)
        data = batch.read_bytes()
        if b"\r\n" not in data:
            fail("emit-cmd did not use CRLF line endings")
        stripped = data.replace(b"\r\n", b"")
        if b"\n" in stripped or b"\r" in stripped:
            fail("emit-cmd contains bare LF/CR")
        text = data.decode("utf-8")
        for needle in [
            "@echo off",
            "set OUT=\\\\host.lan\\Data\\win_suite_out.txt",
            "robocopy \\\\host.lan\\Data\\win_suite C:\\win_suite /MIR /NFL /NDL /NJH /NJS /NP >nul",
            "if errorlevel 8 (",
            "ROBOCOPY_FAILED",
            "anlangc.exe run tests\\win_suite\\containers.anl",
            "exe\\containers.exe",
            "echo == WIN_SUITE_DONE == >> \"%OUT%\"",
            "exit /b 0",
        ]:
            if needle not in text:
                fail(f"emit-cmd missing {needle!r}")
        for name in names:
            for needle in [
                f"anlangc.exe run tests\\win_suite\\{name}.anl",
                f"exe\\{name}.exe",
                f"{name}_INTERP_RC=%errorlevel%",
                f"{name}_NATIVE_RC=%errorlevel%",
            ]:
                if needle not in text:
                    fail(f"emit-cmd missing {needle!r} for {name}")
        custom = tmp / "custom.cmd"
        p = run([str(SCRIPT), "emit-cmd", str(custom),
                 "--out-file", "custom_out.txt",
                 "--staging-name", "custom_stage"])
        if p.returncode != 0:
            fail("emit-cmd custom options failed", p)
        ctext = custom.read_text(encoding="utf-8")
        if "custom_out.txt" not in ctext or "custom_stage" not in ctext:
            fail("emit-cmd custom options not applied")
        if "win_suite_out.txt" in ctext or "\\\\host.lan\\Data\\win_suite " in ctext:
            fail("emit-cmd custom options leaked default names")
        # Negative staging: a missing share/artifact path fails clearly.
        p = run([str(SCRIPT), "stage", str(tmp / "stage"),
                 "--win-anlangc", str(tmp / "missing.exe")])
        if p.returncode == 0 or b"missing Windows compiler" not in p.stderr:
            fail("stage did not reject missing Windows compiler", p)
        # vm-commands prints the host/guest procedure without touching the VM.
        p = run([str(SCRIPT), "vm-commands", "/tmp/win-suite-share"])
        if p.returncode != 0:
            fail("vm-commands failed", p)
        vtext = p.stdout.decode("utf-8")
        for needle in ["build-windows", "stage", "emit-cmd",
                       "win_suite_out.txt", "run.now"]:
            if needle not in vtext:
                fail(f"vm-commands missing {needle!r}")
        print("ok: generated guest batch, custom options and vm-commands")

    # --- positive interpreter + native runs through the driver ---------
    p = run([str(SCRIPT), "linux"], env={"ANLANG": str(ANLANG)})
    if p.returncode != 0:
        fail("win_test_suite.sh linux failed", p)
    out = p.stdout.decode("utf-8")
    for name, category, _modes in rows:
        line = f"ok: {name} [{category}] (interpreter,native)"
        if line not in out.splitlines():
            fail(f"win_test_suite.sh linux missing success line: {line}")
    expect_tail = f"win suite linux ok: {len(rows)} tests"
    if expect_tail not in out.splitlines():
        fail(f"win_test_suite.sh linux missing final marker: {expect_tail}")
    p = run([str(SCRIPT), "linux", "--only", "containers,math"],
            env={"ANLANG": str(ANLANG)})
    if p.returncode != 0 or b"win suite linux ok: 2 tests" not in p.stdout:
        fail("win_test_suite.sh linux --only subset failed", p)
    print("ok: linux interpreter/native suite execution (all tests + subset)")

    print("win suite smoke ok")


if __name__ == "__main__":
    main()
