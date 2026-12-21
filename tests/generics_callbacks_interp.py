#!/usr/bin/env python3
"""Verify monomorphized function-value instances (phase 12(f2b2)-4b).

Function-value instances `(fnref (inst NAME TYPE...))` are rewritten to
`(fnref anl_mono_...)` and executed by the interpreter (and the native path
consuming the same concrete Core). Each `.anl` fixture has a matching
`.stdout` containing program-emitted lines only; the interpreter CLI adds
`main`'s returned u32 value line (all `.anl` fixtures return 0).
"""
import json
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


def encode_component(text):
    raw = text.encode("utf-8")
    out = []
    for byte in raw:
        char = chr(byte)
        if char.isalnum():
            out.append(char)
        else:
            out.append("_%02X" % byte)
    return "%d_%s" % (len(raw), "".join(out))


def instance_symbol(module, name, args, regions=None):
    symbol = ("anl_mono_" + encode_component(module) + "__" +
              encode_component(name) + "__" + str(len(args)))
    for arg in args:
        symbol += "_" + encode_component(arg)
    if regions is not None:
        symbol += "__r" + encode_component(regions)
    return symbol


def count_defines(ir, symbol):
    needle = ("@" + symbol + "(").encode()
    return sum(1 for line in ir.splitlines()
               if line.startswith(b"define ") and needle in line)


def first_diag(stderr):
    text = stderr.decode("utf-8", "replace")
    line = text.splitlines()[0] if text else ""
    match = re.match(r"^(\S+) \[[^\]]+\] at \d+:\d+: (.*)$", line)
    if not match:
        fail("unparseable diagnostic", text)
    return match.group(1), match.group(2), text


def expect_diag(label, args, code, message):
    r = run(*args)
    if r.returncode == 0:
        fail(f"{label}: expected nonzero exit", repr(r.stdout))
    got_code, got_message, raw = first_diag(r.stderr)
    if got_code != code:
        fail(f"{label}: expected code {code}, got {got_code}", raw)
    if got_message != message:
        fail(f"{label}: expected message {message!r}, got {got_message!r}",
             raw)
    print(f"negative {label}: {code} ({message})")
    return raw


def expect_diag_with_context(label, args, code, context_prefix,
                             message_suffix):
    r = run(*args)
    if r.returncode == 0:
        fail(f"{label}: expected nonzero exit", repr(r.stdout))
    got_code, got_message, raw = first_diag(r.stderr)
    if got_code != code:
        fail(f"{label}: expected code {code}, got {got_code}", raw)
    if not got_message.startswith(context_prefix) or \
            not got_message.endswith(message_suffix):
        fail(f"{label}: expected context {context_prefix!r} and suffix "
             f"{message_suffix!r}, got {got_message!r}", raw)
    print(f"negative {label}: {code} ({got_message})")
    return raw


# Positive `.anl` fixtures: exact interpreter stdout = program lines + return.
parity_fixtures = [
    ("basic_callbacks", "generics_callbacks_interp_basic.anl",
     "example.generics_callbacks_interp_basic"),
    ("typed_callbacks", "generics_callbacks_interp_types.anl",
     "example.generics_callbacks_interp_types"),
    ("import_callbacks", "generics_callbacks_interp_import_main.anl",
     "example.generics_callbacks_interp_import_main"),
]
for label, filename, module in parity_fixtures:
    path = CASES / filename
    expected = (CASES / (path.stem + ".stdout")).read_bytes()
    checked = run("check", path)
    if checked.returncode != 0 or checked.stderr:
        fail(f"positive {label}: check failed", checked.stderr)
    if checked.stdout != f"check ok: {module}\n".encode():
        fail(f"positive {label}: unexpected check output", checked.stdout)
    r = run("run", path)
    if r.returncode != 0:
        fail(f"positive {label}: run failed", r.stderr)
    if r.stderr:
        fail(f"positive {label}: unexpected stderr", r.stderr)
    want = expected + b"0\n"
    if r.stdout != want:
        fail(f"positive {label}: expected stdout {want!r}, got {r.stdout!r}")
    ll1 = run("emit-llvm", path)
    ll2 = run("emit-llvm", path)
    if ll1.returncode != 0 or ll1.stderr:
        fail(f"positive {label}: emit-llvm failed", ll1.stderr)
    if ll2.returncode != 0 or ll2.stderr:
        fail(f"positive {label}: second emit-llvm failed", ll2.stderr)
    if not ll1.stdout or ll1.stdout != ll2.stdout:
        fail(f"positive {label}: emit-llvm is not deterministic")
    for forbidden in (b"(type-params", b"(inst ", b"(fnref (inst "):
        if forbidden in ll1.stdout:
            fail(f"positive {label}: template form {forbidden!r} leaked into IR")
    if b"anl_mono_" not in ll1.stdout:
        fail(f"positive {label}: generic IR missing anl_mono_ symbols")
    print(f"positive {label}: {len(expected.splitlines())} lines exact, "
          "emit-llvm deterministic")

basic_module = "example.generics_callbacks_interp_basic"
basic_ll = run("emit-llvm",
               CASES / "generics_callbacks_interp_basic.anl").stdout
shared_symbol = instance_symbol(basic_module, "id_generic", ["u64"])
if count_defines(basic_ll, shared_symbol) != 1:
    fail("shared call/fnref instance should have one definition",
         shared_symbol, basic_ll.decode("utf-8", "replace"))
print(f"shared call+fnref instance defined once: {shared_symbol}")

types_module = "example.generics_callbacks_interp_types"
types_ll = run("emit-llvm",
               CASES / "generics_callbacks_interp_types.anl").stdout
box_symbol = instance_symbol(types_module, "box_value", ["u64"])
if count_defines(types_ll, box_symbol) != 1:
    fail("box callback instance should have one definition", box_symbol,
         types_ll.decode("utf-8", "replace"))
if b"anl_mono_t_" not in types_ll:
    fail("generic type application instance missing from IR",
         types_ll.decode("utf-8", "replace"))
print(f"generic type application + callback instance: {box_symbol}")

# Concrete Core `.anlir` path: checker monomorphizes fnref instances too.
core = CASES / "generics_callbacks_interp_core.anlir"
core_module = "example.generics_callbacks_interp_core"
checked = run("check", core)
if checked.returncode != 0 or checked.stderr or \
        checked.stdout != f"check ok: {core_module}\n".encode():
    fail("core fixture: check failed", checked.stdout, checked.stderr)
r = run("run", core)
if r.returncode != 0 or r.stderr or r.stdout != b"61\n":
    fail("core fixture: unexpected run result", repr(r.stdout), r.stderr)
core_ll = run("emit-llvm", core)
core_ll2 = run("emit-llvm", core)
if core_ll.returncode != 0 or core_ll.stderr or \
        core_ll.stdout != core_ll2.stdout:
    fail("core fixture: emit-llvm failed or nondeterministic",
         core_ll.stderr)
for forbidden in (b"(type-params", b"(inst ", b"(fnref (inst "):
    if forbidden in core_ll.stdout:
        fail(f"core fixture: template form {forbidden!r} leaked into IR")
if count_defines(core_ll.stdout,
                 instance_symbol(core_module, "id_t", ["u64"])) != 1:
    fail("core fixture: id_t<u64> definition missing or duplicated",
         core_ll.stdout.decode("utf-8", "replace"))
with tempfile.TemporaryDirectory(prefix="anl-callbacks-interp-") as tmp:
    tmpdir = Path(tmp)
    out_exe = tmpdir / "callbacks-core"
    built = run("build", core, "-o", out_exe)
    if built.returncode != 0 or built.stderr:
        fail("core fixture: native build failed", built.stdout, built.stderr)
    native = subprocess.run([str(out_exe)], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if native.returncode != 61 or native.stderr:
        fail("core fixture: native executable failed",
             f"exit {native.returncode}", native.stderr)
    if native.stdout:
        fail("core fixture: unexpected native stdout", repr(native.stdout))
print("positive core fixture: interpreter 61, native 61, emit-llvm deterministic")

# Negative cases in concrete/template fnref programs.
negative_cases = [
    ("unbound fnref type arg", "generics_callbacks_interp_unbound.anl",
     "E_TYPE_INVALID", "type argument contains unbound type parameter U"),
    ("unbound core fnref type arg",
     "generics_callbacks_interp_unbound_core.anlir", "E_TYPE_INVALID",
     "type argument contains unbound type parameter T"),
    ("infinite fnref instantiation", "generics_callbacks_interp_infinite.anl",
     "E_TYPE_INVALID",
     "infinite generic instantiation: loop_fn<u64> -> loop_fn<(Box u64)>"),
    ("fnref inst nongeneric", "generics_callback_bad_inst_nongeneric.anl",
     "E_TYPE_INVALID", "function nongeneric is not generic"),
    ("fnref inst arity zero", "generics_callback_bad_inst_arity0.anl",
     "E_TYPE_MISMATCH", "function id_generic expects 1 type argument, got 0"),
    ("fnref inst arity two", "generics_callback_bad_inst_arity2.anl",
     "E_TYPE_MISMATCH", "function id_generic expects 1 type argument, got 2"),
    ("fnref inst unknown", "generics_callback_bad_inst_unknown.anl",
     "E_UNKNOWN_NAME", "unknown function nope"),
    ("unbound concrete fn type", "generics_callback_bad_unbound_fn_type.anl",
     "E_UNKNOWN_NAME", "unknown type T"),
]
for label, filename, code, message in negative_cases:
    path = CASES / filename
    for command in ["check", "emit-llvm"]:
        expect_diag(f"{label} ({command})", [command, path], code, message)

# JSON diagnostic shape stays intact for fnref instance errors.
json_path = CASES / "generics_callbacks_interp_unbound.anl"
r = run("check", "--json", json_path)
if r.returncode == 0:
    fail("json fnref diagnostic: expected nonzero exit")
raw = r.stderr.decode("utf-8", "replace").strip()
if not raw:
    fail("json fnref diagnostic: missing stderr", repr(r.stdout))
try:
    obj = json.loads(raw.splitlines()[0])
except json.JSONDecodeError as exc:
    fail("json fnref diagnostic: invalid json", str(exc), raw)
for key in ("code", "rule", "file", "line", "column", "message"):
    if key not in obj:
        fail(f"json fnref diagnostic: missing key {key}", raw)
if obj["code"] != "E_TYPE_INVALID" or obj["rule"] != "TYPE":
    fail("json fnref diagnostic: wrong code/rule", raw)
if not str(obj["file"]).endswith("generics_callbacks_interp_unbound.anl"):
    fail("json fnref diagnostic: wrong file", raw)
if "type argument contains unbound type parameter U" not in obj["message"]:
    fail("json fnref diagnostic: wrong message", raw)
print("json fnref diagnostic shape")

# Instantiation depth and budget limits through fnref request chains.
with tempfile.TemporaryDirectory(prefix="anl-callbacks-limits-") as tmp:
    tmpdir = Path(tmp)
    depth = ["(anl 1",
             "  (module example.generics_callbacks_interp_depth_limit)"]
    for i in range(34):
        depth.append(f"  (fn f{i} (type-params (T)) (params (x T)) "
                     "(ret T) (effects)")
        if i < 33:
            depth.append(f"    (let g (fnref (inst f{i + 1} T)))")
            depth.append("    (return (call.fn g x)))")
        else:
            depth.append("    (return x))")
    depth.append("  (fn main (params) (ret u64) (effects)")
    depth.append("    (return (call (inst f0 u64) (const u64 1)))))")
    depth_path = tmpdir / "depth.anl"
    depth_path.write_text("\n".join(depth) + "\n")
    expect_diag_with_context(
        "fnref depth budget", ["check", depth_path], "E_UNSUPPORTED",
        "in instance example.generics_callbacks_interp_depth_limit.f31<u64> "
        "(from ",
        "): generic instantiation depth limit (32) exceeded")

    budget = ["(anl 1",
              "  (module example.generics_callbacks_interp_budget_limit)"]
    for i in range(1025):
        budget.append(f"  (type struct T{i} (field x u64))")
    budget.append("  (fn sink (type-params (T)) (params (x T)) (ret T) "
                  "(effects) (return x))")
    for i in range(1025):
        budget.append(f"  (fn f{i} (params) (ret unit) (effects)")
        budget.append(f"    (let g (fnref (inst sink T{i})))")
        budget.append("    (return))")
    budget.append("  (fn main (params) (ret u64) (effects)")
    budget.append("    (return (const u64 0))))")
    budget_path = tmpdir / "budget.anl"
    budget_path.write_text("\n".join(budget) + "\n")
    expect_diag("fnref instance budget", ["check", budget_path],
                "E_UNSUPPORTED", "generic instance limit (1024) exceeded")

print("generics callbacks interp ok")
