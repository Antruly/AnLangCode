#!/usr/bin/env python3
"""Verify interpreter semantics for monomorphized generic instances (phase 12(d)).

The parity fixtures in tests/cases/generics_interp_*.anl each have a matching
`.stdout` file containing the program-emitted lines only. Phase 12(e) native
parity compares the native executable stdout to that file byte-for-byte; the
interpreter CLI additionally prints `main`'s returned u32 value (all fixtures
return 0), so the interpreter expectation is `.stdout` plus `0\n`.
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
    """Like expect_diag for instance-chain diagnostics with a fixed suffix."""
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


# Positive parity fixtures: exact interpreter stdout = program lines + return.
parity_fixtures = [
    ("option_pair", "generics_interp_option_pair.anl",
     "example.generics_interp_option_pair"),
    ("cross_instances", "generics_interp_cross.anl",
     "example.generics_interp_cross"),
    ("borrow_region", "generics_interp_borrow_region.anl",
     "example.generics_interp_borrow_region"),
    ("layout_folding", "generics_interp_layout.anl",
     "example.generics_interp_layout"),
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
    print(f"positive {label}: {len(expected.splitlines())} lines exact")

# Non-generic control fixture for the native boundary.
plain = CASES / "generics_interp_plain.anl"
plain_expected = (CASES / "generics_interp_plain.stdout").read_bytes()
r = run("run", plain)
if r.returncode != 0 or r.stderr or r.stdout != plain_expected + b"0\n":
    fail("positive plain interpreter", repr(r.stdout), r.stderr)
print("positive plain interpreter: exact")

# Core generic fixtures exercising explicit `(regions r)` templates and
# mutable field-place writes.
for label, filename, expected in [
    ("core_regions", "generics_interp_core_regions.anlir", b"50\n"),
    ("core_field_write", "generics_interp_core_field.anlir", b"11\n"),
]:
    path = CASES / filename
    checked = run("check", path)
    if checked.returncode != 0 or checked.stderr:
        fail(f"positive {label}: check failed", checked.stderr)
    r = run("run", path)
    if r.returncode != 0 or r.stderr or r.stdout != expected:
        fail(f"positive {label}: expected stdout {expected!r}, got "
             f"{r.stdout!r}", r.stderr)
    print(f"positive {label}: {expected.decode().strip()}")

# Deterministic instance symbols: resolve generated `anl_mono_` names through
# the interpreter entry lookup, twice per symbol. `anlangc lower` remains the
# intermediate Core per GENERICS.md 5.1/12(c), so symbol names are observed
# through the compiled instance table rather than the lowered text.
cross = CASES / "generics_interp_cross.anl"
cross_module = "example.generics_interp_cross"
symbol_cases = [
    (instance_symbol(cross_module, "tag", ["u8"]), b"2\n", "tag<u8>"),
    (instance_symbol(cross_module, "tag", ["u64"]), b"16\n", "tag<u64>"),
    (instance_symbol(cross_module, "tag", ["i32"]), b"8\n", "tag<i32>"),
    (instance_symbol(cross_module, "tag", ["(Pair u64 u64)"]), b"24\n",
     "tag<(Pair u64 u64)>"),
]
seen_symbols = set()
for symbol, expected, label in symbol_cases:
    if symbol in seen_symbols:
        fail(f"symbol {label}: duplicate symbol {symbol}")
    seen_symbols.add(symbol)
    for attempt in range(2):
        r = run("run", cross, symbol)
        if r.returncode != 0 or r.stderr or r.stdout != expected:
            fail(f"symbol {label} run {attempt + 1}: failed",
                 f"symbol: {symbol}", repr(r.stdout), r.stderr)
    print(f"deterministic symbol {label}: {symbol}")

regions_symbol = instance_symbol(
    "example.generics_interp_core_regions", "tag_reg", ["u64"],
    regions="(regions r)")
for attempt in range(2):
    r = run("run", CASES / "generics_interp_core_regions.anlir", regions_symbol)
    if r.returncode != 0 or r.stderr or r.stdout != b"8\n":
        fail(f"region symbol run {attempt + 1}: failed", regions_symbol,
             repr(r.stdout), r.stderr)
print(f"deterministic region symbol tag_reg<u64>: {regions_symbol}")

missing_symbol = instance_symbol(cross_module, "tag", ["u32"])
r = run("run", cross, missing_symbol)
if r.returncode == 0:
    fail("missing symbol: expected failure", repr(r.stdout))
code, message, raw = first_diag(r.stderr)
if code != "E_UNKNOWN_NAME" or message != "unknown eval function":
    fail("missing symbol: unexpected diagnostic", raw)
print(f"negative missing instance symbol: E_UNKNOWN_NAME ({message})")

# Repeated compilation is deterministic; lower still emits intermediate Core.
lower1 = run("lower", cross)
lower2 = run("lower", cross)
if lower1.returncode != 0 or lower1.stderr or lower1.stdout != lower2.stdout:
    fail("lower determinism failed", lower1.stderr, lower2.stderr)
for needle in [b"(type-params (T))", b"(call (inst tag u64))",
               b"(Pair u64 u64)"]:
    if needle not in lower1.stdout:
        fail(f"lower missing intermediate form {needle!r}",
             lower1.stdout)
print("deterministic intermediate lower output across two runs")

# Concrete-instance diagnostics only visible after monomorphization.
negative_cases = [
    ("effect mismatch in instance", "check",
     [CASES / "generics_check_effect.anl"], "E_EFFECT_MISMATCH",
     "in instance example.generics_check_effect.bad<u64>: operation effect "
     "is not allowed by function declaration"),
    ("ownership error in instance", "check",
     [CASES / "generics_check_ownership.anl"], "E_INIT_READ",
     "in instance example.generics_check_ownership.dup2<S>: use of moved "
     "local"),
    ("borrow conflict in instance", "check",
     [CASES / "generics_interp_borrow_conflict.anl"], "E_LOAN_CONFLICT",
     "in instance example.generics_interp_borrow_conflict.bad<S>: place "
     "conflicts with an active loan"),
    ("region escape in instance", "check",
     [CASES / "generics_interp_region_escape.anl"], "E_REGION_ESCAPE",
     "in instance example.generics_interp_region_escape.leak<u64>: reference "
     "to frame or dynamic region escapes by return"),
    ("opaque sizeof in instance", "check",
     [CASES / "generics_interp_opaque_size.anl"], "E_TYPE_INVALID",
     "in instance example.generics_interp_opaque_size.size_of<O>: sizeof "
     "requires a sized type"),
    ("opaque alignof in instance", "check",
     [CASES / "generics_interp_opaque_align.anl"], "E_TYPE_INVALID",
     "in instance example.generics_interp_opaque_align.align_of<O>: alignof "
     "requires a sized type"),
    ("infinite function instantiation", "check",
     [CASES / "generics_check_infinite.anl"], "E_TYPE_INVALID",
     "infinite generic instantiation: loop_forever<u64> -> "
     "loop_forever<(Box u64)>"),
    ("infinite type instantiation", "check",
     [CASES / "generics_check_infinite_type.anl"], "E_TYPE_INVALID",
     "infinite generic instantiation: Nest<u64> -> Nest<(Box u64)>"),
]
for label, command, args, code, message in negative_cases:
    expect_diag(label, [command, *args], code, message)

# Instantiation budget diagnostics (depth 32 and 1024 unique instances).
with tempfile.TemporaryDirectory(prefix="anl-generics-interp-") as tmp:
    tmpdir = Path(tmp)
    depth = ["(anl 1", "  (module example.generics_interp_depth_limit)"]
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
    expect_diag_with_context(
        "instantiation depth budget", ["check", depth_path], "E_UNSUPPORTED",
        "in instance example.generics_interp_depth_limit.f31<u64> "
        "(from ",
        "): generic instantiation depth limit (32) exceeded")

    budget = ["(anl 1", "  (module example.generics_interp_budget_limit)"]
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
    expect_diag("instantiation instance budget", ["check", budget_path],
                "E_UNSUPPORTED", "generic instance limit (1024) exceeded")

    # Native path (phase 12(e1)): generic programs compile and run on the
    # concrete Core; a non-generic program still builds and runs identically.
    option_pair = CASES / "generics_interp_option_pair.anl"
    option_expected = (CASES / "generics_interp_option_pair.stdout").read_bytes()
    out_exe = tmpdir / "generic-out"
    generic_build = run("build", option_pair, "-o", out_exe)
    if generic_build.returncode != 0 or generic_build.stderr:
        fail("generic build failed", generic_build.stdout, generic_build.stderr)
    if not out_exe.exists():
        fail("generic build produced no executable")
    generic_native = subprocess.run([str(out_exe)], cwd=str(ROOT),
                                    stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE)
    if generic_native.returncode != 0 or generic_native.stderr:
        fail("generic native executable failed", repr(generic_native.stdout),
             generic_native.stderr)
    if generic_native.stdout != option_expected:
        fail(f"generic native stdout mismatch: expected "
             f"{option_expected!r}, got {generic_native.stdout!r}")
    cross_expected = (CASES / "generics_interp_cross.stdout").read_bytes()
    generic_native_run = run("native-run", CASES / "generics_interp_cross.anl")
    if generic_native_run.returncode != 0 or generic_native_run.stderr:
        fail("generic native-run failed", generic_native_run.stdout,
             generic_native_run.stderr)
    if generic_native_run.stdout != cross_expected:
        fail(f"generic native-run stdout mismatch: expected "
             f"{cross_expected!r}, got {generic_native_run.stdout!r}")
    for label, filename in [
        ("generic emit-llvm", "generics_interp_option_pair.anl"),
        ("generic core emit-llvm", "generics_interp_core_field.anlir"),
    ]:
        emitted = run("emit-llvm", CASES / filename)
        if emitted.returncode != 0 or emitted.stderr:
            fail(f"{label} failed", emitted.stdout, emitted.stderr)
        if b"anl_mono_" not in emitted.stdout:
            fail(f"{label} missing monomorphized symbol")
    print("positive generic build/native-run/emit-llvm")

    plain_exe = tmpdir / "plain-out"
    built = run("build", plain, "-o", plain_exe)
    if built.returncode != 0 or built.stderr:
        fail("non-generic build failed", built.stdout, built.stderr)
    if not plain_exe.exists():
        fail("non-generic build produced no executable")
    native = subprocess.run([str(plain_exe)], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if native.returncode != 0 or native.stderr:
        fail("non-generic native executable failed", repr(native.stdout),
             native.stderr)
    if native.stdout != plain_expected:
        fail(f"non-generic native stdout mismatch: expected "
             f"{plain_expected!r}, got {native.stdout!r}")
    native_run = run("native-run", plain)
    if native_run.returncode != 0 or native_run.stderr:
        fail("non-generic native-run failed", native_run.stdout,
             native_run.stderr)
    if native_run.stdout != plain_expected:
        fail(f"non-generic native-run stdout mismatch: expected "
             f"{plain_expected!r}, got {native_run.stdout!r}")
    print("positive non-generic build/native-run: "
          f"{plain_expected.decode().strip()}")

print("generics interpreter semantics ok")
