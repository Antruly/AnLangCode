#!/usr/bin/env python3
"""Dual-backend parity for monomorphized generic instances (phase 12(e1)).

For each parity fixture the interpreter CLI (`anlangc run`) and the native
executable (`anlangc build` then execute) must produce the same program
stdout, line by line, matching the fixed `.stdout` expectation recorded in
phase 12(d). The interpreter CLI additionally prints `main`'s returned u32
value (all fixtures return 0), so its expectation is `.stdout` plus `0\\n`.
"""
import re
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
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(*args, cwd=ROOT):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(cwd),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def first_diag(stderr):
    text = stderr.decode("utf-8", "replace")
    line = text.splitlines()[0] if text else ""
    match = re.match(r"^(\S+) \[[^\]]+\] at \d+:\d+: (.*)$", line)
    if not match:
        fail("unparseable diagnostic", text)
    return match.group(1), match.group(2), text


# Generic fixtures plus the non-generic control fixture, each paired with the
# fixed `.stdout` file written for the interpreter parity tests (phase 12(d)).
# `container` adds an explicit generic struct container, generic functions and
# Copy-vs-move specializations (u64 vs string) on one template.
parity_fixtures = [
    ("option_pair", "generics_interp_option_pair.anl", True),
    ("cross_instances", "generics_interp_cross.anl", True),
    ("borrow_region", "generics_interp_borrow_region.anl", True),
    ("layout_folding", "generics_interp_layout.anl", True),
    ("container_copy_move", "generics_parity_container.anl", True),
    ("callbacks_basic", "generics_callbacks_interp_basic.anl", True),
    ("callbacks_types", "generics_callbacks_interp_types.anl", True),
    ("callbacks_import", "generics_callbacks_interp_import_main.anl", True),
    ("plain_control", "generics_interp_plain.anl", False),
]

with tempfile.TemporaryDirectory(prefix="anl-generics-parity-") as tmp:
    tmpdir = Path(tmp)
    for label, filename, is_generic in parity_fixtures:
        path = CASES / filename
        expected_path = CASES / (path.stem + ".stdout")
        if not expected_path.exists():
            fail(f"missing expected stdout for {label}", str(expected_path))
        expected = expected_path.read_bytes()
        expected_lines = expected.splitlines()

        # Interpreter backend.
        checked = run("check", path)
        if checked.returncode != 0 or checked.stderr:
            fail(f"{label}: check failed", checked.stderr)
        interp = run("run", path)
        if interp.returncode != 0:
            fail(f"{label}: interpreter run failed", interp.stderr)
        if interp.stderr:
            fail(f"{label}: interpreter wrote stderr", interp.stderr)
        interp_expected = expected + b"0\n"
        if interp.stdout != interp_expected:
            fail(f"{label}: interpreter stdout mismatch",
                 f"expected: {interp_expected!r}",
                 f"got:      {interp.stdout!r}")
        interp_lines = interp.stdout.splitlines()
        if interp_lines[:-1] != expected_lines:
            fail(f"{label}: interpreter lines differ from fixed expectation",
                 expected_lines, interp_lines)
        if interp_lines[-1:] != [b"0"]:
            fail(f"{label}: interpreter missing return value line",
                 interp_lines[-1:])

        # Native backend: build executable, execute, compare line-by-line.
        out_exe = tmpdir / (path.stem + "-native")
        built = run("build", path, "-o", out_exe)
        if built.returncode != 0 or built.stderr:
            fail(f"{label}: native build failed", built.stdout, built.stderr)
        if not out_exe.exists():
            fail(f"{label}: native build produced no executable")
        native = subprocess.run([str(out_exe)], cwd=str(ROOT),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if native.returncode != 0:
            fail(f"{label}: native executable failed",
                 f"exit {native.returncode}", native.stderr)
        if native.stderr:
            fail(f"{label}: native executable wrote stderr", native.stderr)
        if native.stdout != expected:
            fail(f"{label}: native stdout mismatch",
                 f"expected: {expected!r}",
                 f"got:      {native.stdout!r}")
        native_lines = native.stdout.splitlines()
        if native_lines != expected_lines:
            fail(f"{label}: native lines differ from fixed expectation",
                 expected_lines, native_lines)
        if native_lines != interp_lines[:-1]:
            fail(f"{label}: native/interpreter stdout lines differ",
                 native_lines, interp_lines[:-1])

        # emit-llvm consumes the concrete module, is deterministic, and does
        # not leak template or instantiation forms.
        ll1 = run("emit-llvm", path)
        ll2 = run("emit-llvm", path)
        if ll1.returncode != 0 or ll1.stderr:
            fail(f"{label}: emit-llvm failed", ll1.stderr)
        if ll2.returncode != 0 or ll2.stderr:
            fail(f"{label}: second emit-llvm failed", ll2.stderr)
        if not ll1.stdout:
            fail(f"{label}: emit-llvm produced no output")
        if ll1.stdout != ll2.stdout:
            fail(f"{label}: emit-llvm output is not deterministic")
        for forbidden in (b"(type-params", b"(inst "):
            if forbidden in ll1.stdout:
                fail(f"{label}: template form {forbidden!r} leaked into IR")
        if is_generic and b"anl_mono_" not in ll1.stdout:
            fail(f"{label}: generic IR missing anl_mono_ instance symbols")
        if not is_generic and b"anl_mono_" in ll1.stdout:
            fail(f"{label}: non-generic IR unexpectedly has anl_mono_ symbols")

        print(f"parity {label}: interpreter and native exact "
              f"({len(expected_lines)} lines), emit-llvm deterministic")

    # Core generic fixtures also compile natively from `.anlir` and emit
    # deterministic concrete IR without template forms.
    for filename in ["generics_interp_core_regions.anlir",
                     "generics_interp_core_field.anlir",
                     "generics_callbacks_interp_core.anlir"]:
        path = CASES / filename
        ll1 = run("emit-llvm", path)
        ll2 = run("emit-llvm", path)
        if ll1.returncode != 0 or ll1.stderr:
            fail(f"{filename}: emit-llvm failed", ll1.stderr)
        if ll1.returncode != 0 or ll1.stdout != ll2.stdout:
            fail(f"{filename}: emit-llvm output is not deterministic")
        for forbidden in (b"(type-params", b"(inst "):
            if forbidden in ll1.stdout:
                fail(f"{filename}: template form {forbidden!r} leaked into IR")
        if b"anl_mono_" not in ll1.stdout:
            fail(f"{filename}: generic IR missing anl_mono_ instance symbols")
        out_exe = tmpdir / (path.stem + "-native")
        built = run("build", path, "-o", out_exe)
        if built.returncode != 0 or built.stderr:
            fail(f"{filename}: native build failed", built.stdout, built.stderr)
        if not out_exe.exists():
            fail(f"{filename}: native build produced no executable")
        print(f"parity core {filename}: native build ok, emit-llvm deterministic")

    # Non-generic control: examples/hello still builds and runs.
    hello = ROOT / "examples" / "hello" / "hello.anl"
    hello_exe = tmpdir / "hello"
    built = run("build", hello, "-o", hello_exe)
    if built.returncode != 0 or built.stderr:
        fail("hello: native build failed", built.stdout, built.stderr)
    hello_run = subprocess.run([str(hello_exe)], cwd=str(ROOT),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if hello_run.returncode != 0 or hello_run.stderr:
        fail("hello: native executable failed", hello_run.stderr)
    if hello_run.stdout != b"Hello, World!\n":
        fail("hello: unexpected stdout", repr(hello_run.stdout))
    print("parity non-generic hello: Hello, World!")

    # Negative cases: generic check errors keep their original diagnostic
    # codes on check, build and emit-llvm paths.
    negative_cases = [
        ("type error in instance", "generics_check_type_error.anl",
         "E_TYPE_INVALID", "numeric operation requires an integer type"),
        ("effect error in instance", "generics_check_effect.anl",
         "E_EFFECT_MISMATCH",
         "operation effect is not allowed by function declaration"),
        ("ownership error in instance", "generics_check_ownership.anl",
         "E_INIT_READ", "use of moved local"),
        ("infinite instantiation", "generics_check_infinite.anl",
         "E_TYPE_INVALID", "infinite generic instantiation"),
    ]
    for label, filename, code, message in negative_cases:
        path = CASES / filename
        for command in ["check", "emit-llvm"]:
            r = run(command, path)
            if r.returncode == 0:
                fail(f"negative {label} ({command}): expected failure",
                     repr(r.stdout))
            got_code, got_message, raw = first_diag(r.stderr)
            if got_code != code or message not in got_message:
                fail(f"negative {label} ({command}): expected {code} "
                     f"containing {message!r}, got {got_code} "
                     f"{got_message!r}", raw)
        out_exe = tmpdir / (path.stem + "-bad")
        r = run("build", path, "-o", out_exe)
        if r.returncode == 0:
            fail(f"negative {label} (build): expected failure", repr(r.stdout))
        got_code, got_message, raw = first_diag(r.stderr)
        if got_code != code or message not in got_message:
            fail(f"negative {label} (build): expected {code} containing "
                 f"{message!r}, got {got_code} {got_message!r}", raw)
        if out_exe.exists():
            fail(f"negative {label} (build): output file was created")
        print(f"negative {label}: {code} ({got_message})")

    # native-run on a generic fixture exits 0 with the expected value.
    cross_expected = (CASES / "generics_interp_cross.stdout").read_bytes()
    native_run = run("native-run", CASES / "generics_interp_cross.anl")
    if native_run.returncode != 0 or native_run.stderr:
        fail("generic native-run failed", native_run.stdout, native_run.stderr)
    if native_run.stdout != cross_expected:
        fail("generic native-run stdout mismatch",
             f"expected: {cross_expected!r}",
             f"got:      {native_run.stdout!r}")
    print("positive generic native-run: exact")

print("generics native parity ok")
