#!/usr/bin/env python3
"""Verify generic monomorphization and checking (phase 12(c))."""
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


def run(*args):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(ROOT),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def expect_ok(label, *args, stdout_contains=b"", stderr_empty=True):
    r = run(*args)
    if r.returncode != 0:
        fail(f"{label}: expected success",
             "stdout: " + repr(r.stdout),
             "stderr: " + r.stderr.decode("utf-8", "replace"))
    if stdout_contains and stdout_contains not in r.stdout:
        fail(f"{label}: missing stdout substring {stdout_contains!r}",
             r.stdout.decode("utf-8", "replace"))
    if stderr_empty and r.stderr:
        fail(f"{label}: unexpected diagnostics",
             r.stderr.decode("utf-8", "replace"))
    print(f"positive {label}")
    return r


def expect_error(label, path, code, messages, prefix=None):
    cmd = (prefix + [path]) if prefix else ["check", path]
    r = run(*cmd)
    out = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"{label}: expected nonzero exit", "stdout: " + repr(r.stdout))
    first = out.splitlines()[0].split(" ", 1)[0] if out else ""
    if first != code:
        fail(f"{label}: expected top-level code {code}, got {first!r}", out)
    if isinstance(messages, str):
        messages = [messages]
    for message in messages:
        if message not in out:
            fail(f"{label}: expected message substring {message!r}", out)
    print(f"negative {label}: {code} ({messages[0]})")
    return out


positive = [
    ("generic fn", "generics_check_fn.anl",
     b"check ok: example.generics_check_fn"),
    ("generic type", "generics_check_type.anl",
     b"check ok: example.generics_check_type"),
    ("nested type args", "generics_check_nested.anl",
     b"check ok: example.generics_check_nested"),
    ("core generic check", "generics_check_core.anlir",
     b"check ok: example.generics_check_core"),
    ("generic sizeof/offsetof", "generics_check_sizeof.anl",
     b"check ok: example.generics_check_sizeof"),
]
for label, name, needle in positive:
    expect_ok(label, "check", ROOT / "tests/cases" / name,
              stdout_contains=needle)

# Repeated compilations must produce identical diagnostics.
first = run("check", ROOT / "tests/cases/generics_check_infinite.anl")
second = run("check", ROOT / "tests/cases/generics_check_infinite.anl")
if first.returncode == 0 or second.returncode == 0:
    fail("determinism: expected infinite instantiation failure")
if first.stdout != second.stdout or first.stderr != second.stderr:
    fail("determinism: repeated check output differs",
         first.stderr.decode("utf-8", "replace"),
         second.stderr.decode("utf-8", "replace"))
print("positive deterministic diagnostics")

expect_error("unbound type var", ROOT / "tests/cases/generics_check_unbound.anl",
             "E_TYPE_INVALID", "type argument contains unbound type parameter U")
expect_error("type arity mismatch", ROOT / "tests/cases/generics_check_arity.anl",
             "E_TYPE_MISMATCH", "type Box expects 1 type argument, got 2")
expect_error("inst arity mismatch",
             ROOT / "tests/cases/generics_check_inst_arity.anl",
             "E_TYPE_MISMATCH", "function id expects 1 type argument, got 2")
expect_error("unknown instantiation target",
             ROOT / "tests/cases/generics_check_unknown_inst.anl",
             "E_UNKNOWN_NAME", "unknown function missing")
# Cross-module .anh missing-template diagnostics are phase 12(e); the unknown
# template-name case above covers the current name-resolution contract.
expect_error("infinite function instantiation",
             ROOT / "tests/cases/generics_check_infinite.anl",
             "E_TYPE_INVALID",
             ["infinite generic instantiation",
              "loop_forever<u64> -> loop_forever<(Box u64)>"])
expect_error("infinite type instantiation",
             ROOT / "tests/cases/generics_check_infinite_type.anl",
             "E_TYPE_INVALID",
             ["infinite generic instantiation",
              "Nest<u64> -> Nest<(Box u64)>"])
expect_error("type error in instance",
             ROOT / "tests/cases/generics_check_type_error.anl",
             "E_TYPE_INVALID",
             ["in instance example.generics_check_type_error.bad<bool>",
              "numeric operation requires an integer type"])
expect_error("effect error in instance",
             ROOT / "tests/cases/generics_check_effect.anl",
             "E_EFFECT_MISMATCH",
             ["in instance example.generics_check_effect.bad<u64>",
              "operation effect is not allowed by function declaration"])
expect_error("chained instance error",
             ROOT / "tests/cases/generics_check_chain.anl",
             "E_EFFECT_MISMATCH",
             ["in instance example.generics_check_chain.inner<u64> "
              "(from outer<u64>)",
              "operation effect is not allowed by function declaration"])
expect_error("ownership error in instance",
             ROOT / "tests/cases/generics_check_ownership.anl",
             "E_INIT_READ",
             ["in instance example.generics_check_ownership.dup2<S>",
              "use of moved local"])
expect_error("layout error in instance",
             ROOT / "tests/cases/generics_check_size_error.anl",
             "E_TYPE_INVALID",
             ["in instance example.generics_check_size_error.size_of<Plain>",
              "sizeof requires a sized type"])

# Native code generation for generic instances stays rejected until 12(e).
expect_error("generic native rejection",
             ROOT / "tests/cases/generics_check_fn.anl",
             "E_UNSUPPORTED",
             "native code generation for generic instances is not supported",
             prefix=["emit-llvm"])

with tempfile.TemporaryDirectory(prefix="anl-generics-") as tmp:
    tmpdir = Path(tmp)
    depth = ["(anl 1", "  (module example.generics_depth_limit)"]
    for i in range(34):
        depth.append(f"  (fn f{i} (type-params (T)) (params (x T)) (ret T) "
                     "(effects)")
        if i < 33:
            depth.append(f"    (return (call (inst f{i + 1} T) x)))")
        else:
            depth.append("    (return x))")
    depth.append("  (fn main (params) (ret u64) (effects)")
    depth.append("    (return (call (inst f0 u64) (const u64 1)))))")
    depth_path = tmpdir / "depth.anl"
    depth_path.write_text("\n".join(depth) + "\n")
    expect_error("instantiation depth limit", depth_path, "E_UNSUPPORTED",
                 "generic instantiation depth limit (32) exceeded")

    budget = ["(anl 1", "  (module example.generics_budget_limit)"]
    for i in range(1025):
        budget.append(f"  (type struct T{i} (field x u64))")
    budget.append("  (fn sink (type-params (T)) (params (x T)) (ret unit) "
                  "(effects) (drop x) (return))")
    budget.append("  (fn main (params) (ret u64) (effects)")
    for i in range(1025):
        budget.append(
            f"    (call (inst sink T{i}) "
            f"(make T{i} (field x (const u64 {i}))))")
    budget.append("    (return (const u64 0))))")
    budget_path = tmpdir / "budget.anl"
    budget_path.write_text("\n".join(budget) + "\n")
    expect_error("instantiation instance budget", budget_path, "E_UNSUPPORTED",
                 "generic instance limit (1024) exceeded")

print("generics check ok")
