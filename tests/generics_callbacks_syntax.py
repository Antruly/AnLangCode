#!/usr/bin/env python3
"""Verify generic callback function types and fnref (inst ...) structural checks."""
import json
import subprocess
import sys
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


def run(*args):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(ROOT),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def expect_ok(label, *args, stdout_contains=b""):
    r = run(*args)
    if r.returncode != 0:
        fail(f"{label}: expected success",
             "stdout: " + repr(r.stdout),
             "stderr: " + r.stderr.decode("utf-8", "replace"))
    if stdout_contains and stdout_contains not in r.stdout:
        fail(f"{label}: missing stdout substring {stdout_contains!r}",
             r.stdout.decode("utf-8", "replace"))
    if r.stderr:
        fail(f"{label}: unexpected diagnostics",
             r.stderr.decode("utf-8", "replace"))
    print(f"positive {label}")
    return r


def expect_error(label, path, code, message):
    r = run("check", path)
    out = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"{label}: expected nonzero exit", "stdout: " + repr(r.stdout))
    if code not in out:
        fail(f"{label}: expected code {code}", out)
    if message not in out:
        fail(f"{label}: expected message substring {message!r}", out)
    print(f"negative {label}: {code} ({message})")


expect_ok(".anl callbacks", "check",
          CASES / "generics_callback_positive.anl",
          stdout_contains=b"check ok: example.generics_callback_positive")
expect_ok("core callbacks", "check",
          CASES / "generics_callback_core_positive.anlir",
          stdout_contains=b"check ok: example.generics_callback_core_positive")
expect_ok("cross-module import", "check",
          CASES / "generics_callback_import_main.anl",
          stdout_contains=b"check ok: example.generics_callback_import_main")
lower_import = expect_ok("lower cross-module import", "lower",
                         CASES / "generics_callback_import_main.anl")
needle = b"(fnref (inst example__generics_callback_import_lib__id u64))"
if lower_import.stdout.count(needle) != 2:
    fail("import rewrite missing fnref (inst ...) qualification",
         lower_import.stdout.decode("utf-8", "replace"))

negatives = [
    ("fn type declares type params",
     "generics_callback_bad_fn_type_params.anl", "E_TYPE_INVALID",
     "function types cannot declare type parameters"),
    ("core fn type declares type params",
     "generics_callback_bad_core_fn_type_params.anlir", "E_TYPE_INVALID",
     "function types cannot declare type parameters"),
    ("unbound type in fn type",
     "generics_callback_bad_unbound_fn_type.anl", "E_UNKNOWN_NAME",
     "unknown type T"),
    ("bare generic fnref",
     "generics_bad_generic_fnref.anl", "E_TYPE_INVALID",
     "generic function f cannot be used as a function value"),
    ("core bare generic fnref",
     "generics_bad_core_fnref.anlir", "E_TYPE_INVALID",
     "generic function f cannot be used as a function value"),
    ("fnref inst nongeneric",
     "generics_callback_bad_inst_nongeneric.anl", "E_TYPE_INVALID",
     "function nongeneric is not generic"),
    ("fnref inst arity zero",
     "generics_callback_bad_inst_arity0.anl", "E_TYPE_MISMATCH",
     "function id_generic expects 1 type argument, got 0"),
    ("fnref inst arity two",
     "generics_callback_bad_inst_arity2.anl", "E_TYPE_MISMATCH",
     "function id_generic expects 1 type argument, got 2"),
    ("fnref inst unknown",
     "generics_callback_bad_inst_unknown.anl", "E_UNKNOWN_NAME",
     "unknown function nope"),
    ("fnref inst unsafe",
     "generics_callback_bad_inst_unsafe.anl", "E_UNSUPPORTED",
     "fnref of an unsafe function is not supported"),
    ("fnref inst regions",
     "generics_callback_bad_inst_regions.anlir", "E_UNSUPPORTED",
     "fnref of a function with region parameters is not supported"),
    ("core template fnref arity",
     "generics_callback_bad_core_fnref_arity.anlir", "E_TYPE_MISMATCH",
     "function id_t expects 1 type argument, got 0"),
    ("core template fnref unsafe",
     "generics_callback_bad_core_unsafe_fnref.anlir", "E_UNSUPPORTED",
     "fnref of an unsafe function is not supported"),
    ("inst in let",
     "generics_callback_bad_inst_let.anl", "E_TYPE_INVALID",
     "(inst ...) is only allowed as a call target or fnref target"),
    ("inst in parameter type",
     "generics_callback_bad_inst_param_type.anl", "E_TYPE_INVALID",
     "(inst ...) is only allowed as a call target or fnref target"),
    ("inst in return type",
     "generics_callback_bad_inst_return_type.anl", "E_TYPE_INVALID",
     "(inst ...) is only allowed as a call target or fnref target"),
    ("inst call.fn target",
     "generics_callback_bad_inst_callfn.anl", "E_TYPE_INVALID",
     "(inst ...) is only allowed as a call target or fnref target"),
    ("raw pointer in template fn type",
     "generics_callback_bad_rawptr_fn_type.anl", "E_TYPE_INVALID",
     "raw pointer types are not allowed in function types"),
]
for label, name, code, message in negatives:
    expect_error(label, CASES / name, code, message)

json_path = CASES / "generics_callback_bad_inst_arity0.anl"
r = run("check", "--json", json_path)
if r.returncode == 0:
    fail("json diagnostic: expected nonzero exit")
raw = r.stderr.decode("utf-8", "replace").strip()
if not raw:
    fail("json diagnostic: missing stderr", repr(r.stdout))
try:
    obj = json.loads(raw.splitlines()[0])
except json.JSONDecodeError as exc:
    fail("json diagnostic: invalid json", str(exc), raw)
for key in ("code", "rule", "file", "line", "column", "message"):
    if key not in obj:
        fail(f"json diagnostic: missing key {key}", raw)
if obj["code"] != "E_TYPE_MISMATCH" or obj["rule"] != "TYPE":
    fail("json diagnostic: wrong code/rule", raw)
if not str(obj["file"]).endswith("generics_callback_bad_inst_arity0.anl"):
    fail("json diagnostic: wrong file", raw)
if not isinstance(obj["line"], int) or obj["line"] <= 0 or \
        not isinstance(obj["column"], int) or obj["column"] <= 0:
    fail("json diagnostic: invalid line/column", raw)
if "function id_generic expects 1 type argument, got 0" not in obj["message"]:
    fail("json diagnostic: wrong message", raw)
print("json diagnostic shape")

print("generics callbacks syntax ok")
