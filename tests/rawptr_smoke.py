#!/usr/bin/env python3
"""Consolidated smoke test for the raw pointer surface (docs/RAW_MEMORY.md §10)."""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)


def decode(data):
    return data.decode("utf-8", "replace")


def check_positives():
    # (rel, interpreter stdout, native exit status)
    cases = [
        ("tests/cases/rawptr_ops.anl", "11\n", 11),
        ("tests/cases/rawptr_eval_pos.anl", "0\n", 0),
        ("tests/cases/rawptr_native_pos.anl", "0\n", 0),
    ]
    for rel, expected_stdout, native_rc in cases:
        fixture = ROOT / rel
        interp = run([str(ANLANG), "run", str(fixture)])
        if interp.returncode != 0 or interp.stderr:
            fail(f"{rel}: interpreter run failed",
                 "rc: " + str(interp.returncode),
                 interp.stdout, interp.stderr)
        if decode(interp.stdout) != expected_stdout:
            fail(f"{rel}: interpreter stdout {decode(interp.stdout)!r}, "
                 f"expected {expected_stdout!r}", interp.stderr)

        native = run([str(ANLANG), "native-run", str(fixture)])
        if native.returncode != native_rc:
            fail(f"{rel}: native-run exit status {native.returncode}, "
                 f"expected {native_rc}",
                 native.stdout, native.stderr)
        if native.stdout or native.stderr:
            fail(f"{rel}: native-run emitted unexpected output",
                 native.stdout, native.stderr)


def emit_llvm(tmp, name, rel):
    fixture = ROOT / rel
    out = tmp / f"{name}.ll"
    emitted = run([str(ANLANG), "emit-llvm", str(fixture), str(out)])
    if emitted.returncode != 0 or emitted.stdout or emitted.stderr:
        fail(f"{rel}: emit-llvm failed",
             "rc: " + str(emitted.returncode),
             emitted.stdout, emitted.stderr)
    return out.read_text(encoding="utf-8")


def check_ir_policy(rel, ll, expect_ptrtoint):
    for needed in ("getelementptr", "inttoptr"):
        if needed not in ll:
            fail(f"{rel}: emitted IR is missing {needed!r}")
    if expect_ptrtoint and "ptrtoint " not in ll:
        fail(f"{rel}: emitted IR is missing ptrtoint")
    if not any(re.search(r"=\s*load\b.*\balign\b", line)
               for line in ll.splitlines()):
        fail(f"{rel}: emitted IR has no aligned load")
    if not any(re.search(r"^\s*store\b.*\balign\b", line)
               for line in ll.splitlines()):
        fail(f"{rel}: emitted IR has no aligned store")
    for banned in ("freeze ", "nonnull", "dereferenceable", "!tbaa", "!noalias"):
        if banned in ll:
            fail(f"{rel}: emitted IR contains forbidden {banned!r}")
    if "getelementptr inbounds i8" in ll:
        fail(f"{rel}: ptr.offset emitted inbounds i8 GEP")


def check_traps():
    traps = [
        ("tests/cases/rawptr_trap_oob.anl",
         "raw memory error: out-of-bounds access"),
        ("tests/cases/rawptr_trap_misaligned.anl",
         "raw memory error: misaligned access"),
        ("tests/cases/rawptr_trap_null.anl",
         "raw memory error: null dereference"),
        ("tests/cases/rawptr_trap_uninit.anl",
         "raw memory error: read of uninitialized memory"),
        ("tests/cases/rawptr_trap_external.anl",
         "raw memory error: unknown external allocation"),
        ("tests/cases/rawptr_trap_uaf.anlir",
         "raw memory error: use after free"),
    ]
    for rel, category in traps:
        result = run([str(ANLANG), "run", str(ROOT / rel)])
        if result.returncode != 1:
            fail(f"{rel}: expected exit 1, got {result.returncode}",
                 result.stdout, result.stderr)
        if result.stdout:
            fail(f"{rel}: trap should not write stdout", result.stdout)
        text = decode(result.stderr)
        if category not in text or "raw memory error:" not in text:
            fail(f"{rel}: expected stderr containing {category!r}", result.stderr)
        if "0x" in text.lower():
            fail(f"{rel}: stderr contains host-address-like 0x data", result.stderr)
        if str(ROOT) in text or str(ANLANG) in text or re.search(r"(^|\s)/", text):
            fail(f"{rel}: stderr contains an absolute path", result.stderr)


def check_negatives():
    expected = {
        "tests/cases/rawptr_bad_core_unsafe.anlir": "E_UNSAFE_CONTEXT",
        "tests/cases/rawptr_bad_escape.anl": "E_REGION_ESCAPE",
        "tests/cases/rawptr_bad_offset_ty.anl": "E_TYPE_MISMATCH",
        "tests/cases/rawptr_bad_place.anl": "E_PLACE_INVALID",
        "tests/cases/rawptr_bad_store_const.anl": "E_TYPE_MISMATCH",
        "tests/cases/rawptr_bad_unsafe.anl": "E_UNSAFE_CONTEXT",
        "tests/cases/rawptr_bad_weaken.anl": "E_TYPE_MISMATCH",
        "tests/cases/rawptr_layout_bad_offsetof_field.anl": "E_UNKNOWN_NAME",
        "tests/cases/rawptr_layout_bad_plain_field.anl": "E_TYPE_INVALID",
        "tests/cases/rawptr_layout_bad_ptr_const.anlir": "E_TYPE_INVALID",
        "tests/cases/rawptr_layout_bad_repr_enum.anl": "E_TYPE_INVALID",
        "tests/cases/rawptr_layout_bad_repr_packed_extra.anl": "E_TYPE_INVALID",
        "tests/cases/rawptr_layout_bad_repr_unknown.anl": "E_TYPE_INVALID",
        "tests/cases/rawptr_layout_bad_safe_ret.anl": "E_TYPE_INVALID",
        "tests/cases/rawptr_layout_bad_safe_sig.anl": "E_TYPE_INVALID",
        "tests/cases/rawptr_layout_bad_sizeof_plain.anl": "E_TYPE_INVALID",
        "tests/cases/rawptr_layout_bad_target_string.anl": "E_TYPE_INVALID",
    }
    discovered = set()
    for pattern in ("rawptr_bad_*.anl", "rawptr_bad_core_unsafe.anlir",
                    "rawptr_layout_bad_*"):
        for path in sorted((ROOT / "tests" / "cases").glob(pattern)):
            discovered.add(path.relative_to(ROOT).as_posix())
    missing = discovered - set(expected)
    if missing:
        fail("undeclared raw pointer negative fixture(s): " + ", ".join(sorted(missing)))

    for rel, code in sorted(expected.items()):
        result = run([str(ANLANG), "check", str(ROOT / rel)])
        if result.returncode == 0:
            fail(f"{rel}: check unexpectedly succeeded",
                 result.stdout, result.stderr)
        text = decode(result.stderr)
        if code not in text:
            fail(f"{rel}: expected diagnostic {code} on stderr",
                 "rc: " + str(result.returncode), result.stdout, result.stderr)


def check_legacy_fixtures():
    for rel in ("tests/cases/rawptr_layout.anl", "tests/cases/rawptr_ops.anl"):
        result = run([str(ANLANG), "check", str(ROOT / rel)])
        if result.returncode != 0 or result.stderr:
            fail(f"{rel}: check failed",
                 "rc: " + str(result.returncode),
                 result.stdout, result.stderr)


tmp = Path(tempfile.mkdtemp(prefix="anlrawptrsmoke-"))
try:
    check_positives()
    check_legacy_fixtures()
    ops_ll = emit_llvm(tmp, "rawptr_ops", "tests/cases/rawptr_ops.anl")
    check_ir_policy("tests/cases/rawptr_ops.anl", ops_ll, expect_ptrtoint=False)
    native_ll = emit_llvm(tmp, "rawptr_native_pos",
                          "tests/cases/rawptr_native_pos.anl")
    check_ir_policy("tests/cases/rawptr_native_pos.anl", native_ll,
                    expect_ptrtoint=True)
    check_traps()
    check_negatives()
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("rawptr smoke ok")
