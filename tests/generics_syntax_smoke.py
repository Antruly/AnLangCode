#!/usr/bin/env python3
"""Verify generics syntax parsing and structural checks (phase 12(b))."""
import subprocess
import sys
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


def run(*args):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(ROOT),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def expect_ok(label, *args, stdout_contains=b"", stdout_absent=b"",
              stderr_empty=True):
    r = run(*args)
    if r.returncode != 0:
        fail(f"{label}: expected success",
             "stdout: " + repr(r.stdout),
             "stderr: " + r.stderr.decode("utf-8", "replace"))
    if stdout_contains and stdout_contains not in r.stdout:
        fail(f"{label}: missing stdout substring {stdout_contains!r}",
             r.stdout.decode("utf-8", "replace"))
    if stdout_absent and stdout_absent in r.stdout:
        fail(f"{label}: unexpected stdout substring {stdout_absent!r}",
             r.stdout.decode("utf-8", "replace"))
    if stderr_empty and r.stderr:
        fail(f"{label}: unexpected diagnostics",
             r.stderr.decode("utf-8", "replace"))
    return r


def expect_error(label, path, code, message, prefix=None):
    cmd = (prefix + [path]) if prefix else ["check", path]
    r = run(*cmd)
    out = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"{label}: expected nonzero exit", "stdout: " + repr(r.stdout))
    if code not in out:
        fail(f"{label}: expected code {code}", out)
    if message not in out:
        fail(f"{label}: expected message substring {message!r}", out)
    print(f"negative {label}: {code} ({message})")


positive_decl = ROOT / "tests/cases/generics_positive.anl"
positive_body = ROOT / "tests/cases/generics_positive_body.anl"
positive_core = ROOT / "tests/cases/generics_positive_core.anlir"
positive_use = ROOT / "tests/cases/generics_positive_use.anl"
positive_inst_use = ROOT / "tests/cases/generics_positive_inst_use.anl"

expect_ok("positive parse", "parse", positive_decl, stdout_contains=b"parse ok: example.generics_positive")
expect_ok("positive check", "check", positive_decl, stdout_contains=b"check ok: example.generics_positive")
expect_ok("positive body check", "check", positive_body,
          stdout_contains=b"check ok: example.generics_positive_body")
lower = expect_ok("positive lower", "lower", positive_decl,
                  stdout_contains=b"(type-params (T))")
for needle in [b"(type struct Box (type-params (T))", b"(Box T)", b"(Option T)"]:
    if needle not in lower.stdout:
        fail("positive lower missing", needle, lower.stdout.decode("utf-8", "replace"))
expect_ok("positive use parse", "parse", positive_use,
          stdout_contains=b"parse ok: example.generics_positive_use")
lower_use = expect_ok("positive use lower", "lower", positive_use,
                      stdout_contains=b"(type-params (T U))")
for needle in [b"(Pair T U)", b"(Pair U T)", b"(call (inst pair_swap u64 i32)"]:
    if needle not in lower_use.stdout:
        fail("positive use lower missing", needle,
             lower_use.stdout.decode("utf-8", "replace"))
expect_ok("use check", "check", positive_use,
          stdout_contains=b"check ok: example.generics_positive_use")
expect_ok("positive core check", "check", positive_core,
          stdout_contains=b"check ok: example.generics_positive_core")
expect_ok("positive inst use parse", "parse", positive_inst_use,
          stdout_contains=b"parse ok: example.generics_positive_inst_use")
expect_ok("inst use check", "check", positive_inst_use,
          stdout_contains=b"check ok: example.generics_positive_inst_use")
expect_ok("scoped type param in function type", "check",
          ROOT / "tests/cases/generics_bad_fn_type_param.anl",
          stdout_contains=b"check ok: example.generics_bad_fn_type_param")
expect_ok("fnref inst structural check", "check",
          ROOT / "tests/cases/generics_bad_inst_fnref.anl",
          stdout_contains=b"check ok: example.generics_bad_inst_fnref")

negative_anl = [
    ("bad arity", "generics_bad_arity.anl", "E_TYPE_MISMATCH",
     "type Box expects 1 type argument, got 2"),
    ("missing type arg", "generics_bad_missing_arg.anl", "E_TYPE_MISMATCH",
     "type Box expects 1 type argument, got 0"),
    ("duplicate type param", "generics_bad_duplicate_param.anl",
     "E_DUPLICATE_NAME", "duplicate type parameter T"),
    ("empty type params", "generics_bad_empty_params.anl", "E_TYPE_INVALID",
     "type-params must not be empty"),
    ("malformed type params", "generics_bad_malformed_params.anl",
     "E_TYPE_INVALID", "type-params must be (type-params"),
    ("misplaced type params", "generics_bad_misplaced_params.anl",
     "E_TYPE_INVALID", "type-params must appear immediately after"),
    ("unbound signature type param", "generics_bad_unbound_sig.anl",
     "E_UNKNOWN_NAME", "unknown type U"),
    ("unbound body type param", "generics_bad_unbound_body.anl",
     "E_UNKNOWN_NAME", "unknown type U"),
    ("non-generic type application", "generics_bad_nongeneric_app.anl",
     "E_TYPE_INVALID", "type Point is not generic"),
    ("apply type param", "generics_bad_apply_param.anl", "E_TYPE_INVALID",
     "type parameter T cannot be applied"),
    ("opaque type params", "generics_bad_opaque_param.anl", "E_TYPE_INVALID",
     "opaque type O cannot have type parameters"),
    ("primitive type param name", "generics_bad_primary_param.anl",
     "E_TYPE_INVALID", "type parameter name u64 collides"),
    ("generic export c", "generics_bad_export.anl", "E_TYPE_INVALID",
     "generic function f cannot be exported with (export c)"),
    ("omitted inst", "generics_bad_omit_inst.anl", "E_TYPE_INVALID",
     "function f has type parameters; use (call (inst f T...) ...)"),
    ("inst non-generic", "generics_bad_inst_nongeneric.anl", "E_TYPE_INVALID",
     "function f is not generic"),
    ("inst arity", "generics_bad_inst_arity.anl", "E_TYPE_MISMATCH",
     "function f expects 1 type argument, got 2"),
    ("inst unknown", "generics_bad_inst_unknown.anl", "E_UNKNOWN_NAME",
     "unknown function nope"),
    ("inst forbidden position", "generics_bad_inst_position.anl",
     "E_TYPE_INVALID", "(inst ...) is only allowed as a call target"),
    ("generic fnref", "generics_bad_generic_fnref.anl", "E_TYPE_INVALID",
     "generic function f cannot be used as a function value"),
    ("inst unbound type arg", "generics_bad_inst_unbound.anl",
     "E_TYPE_INVALID", "type argument contains unbound type parameter U"),
    ("reserved trait", "generics_bad_trait.anl", "E_UNSUPPORTED",
     "trait declarations are not supported in this version"),
    ("reserved impl", "generics_bad_impl.anl", "E_UNSUPPORTED",
     "impl blocks are not supported in this version"),
    ("reserved bounds", "generics_bad_bounds.anl", "E_UNSUPPORTED",
     "trait bounds are not supported in this version"),
    ("reserved prefix", "generics_bad_reserved.anl", "E_DUPLICATE_NAME",
     "reserved prefix anl_mono_"),
]

negative_core = [
    ("core missing type arg", "generics_bad_core_arity.anlir",
     "E_TYPE_MISMATCH", "type Box expects 1 type argument, got 0"),
    ("core unbound body type param", "generics_bad_core_unbound_body.anlir",
     "E_UNKNOWN_NAME", "unknown type U"),
    ("core inst arity", "generics_bad_core_inst_arity.anlir",
     "E_TYPE_MISMATCH", "function f expects 1 type argument, got 2"),
    ("core reserved trait", "generics_bad_core_trait.anlir", "E_UNSUPPORTED",
     "trait declarations are not supported in this version"),
    ("core generic fnref", "generics_bad_core_fnref.anlir", "E_TYPE_INVALID",
     "generic function f cannot be used as a function value"),
]

for label, name, code, message in negative_anl:
    expect_error(label, ROOT / "tests/cases" / name, code, message)
for label, name, code, message in negative_core:
    expect_error(label, ROOT / "tests/cases" / name, code, message)

print("generics syntax smoke ok")
