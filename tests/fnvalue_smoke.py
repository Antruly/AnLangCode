#!/usr/bin/env python3
"""Verify first-class static function values on interpreter and native backends."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

tmp = Path(tempfile.mkdtemp(prefix="anlfnvalue-"))
libasan = next(
    (p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                 "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
     if Path(p).exists()),
    None,
)
native_env = dict(os.environ)
if libasan:
    native_env["LD_PRELOAD"] = libasan
    native_env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def check_case(name, source, expected_return, expected_stdout=b""):
    src = tmp / f"{name}.anl"
    if isinstance(source, Path):
        src = source
    else:
        src.write_text(source)
    exe = tmp / name
    ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if ri.returncode != 0 or rb.returncode != 0:
        fail(f"{name}: interpreter or build failed (interp rc={ri.returncode}, "
             f"build rc={rb.returncode})",
             "interp stdout: " + repr(ri.stdout),
             "interp stderr: " + ri.stderr.decode("utf-8", "replace"),
             "build stdout: " + repr(rb.stdout),
             "build stderr: " + rb.stderr.decode("utf-8", "replace"))
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=native_env)
    nerr = rn.stderr.decode("utf-8", "replace")
    expected_interp = expected_stdout + f"{expected_return}\n".encode()
    if (ri.stdout != expected_interp or rn.stdout != expected_stdout
            or rn.returncode != expected_return
            or "LeakSanitizer" in nerr or "ERROR: AddressSanitizer" in nerr):
        fail(f"{name}: mismatch (native rc={rn.returncode})",
             "expected interp stdout: " + repr(expected_interp),
             "expected native stdout: " + repr(expected_stdout),
             "expected native rc: " + str(expected_return),
             "interp stdout: " + repr(ri.stdout),
             "native stdout: " + repr(rn.stdout),
             "native stderr: " + nerr,
             "interp stderr: " + ri.stderr.decode("utf-8", "replace"))
    if ri.stderr:
        fail(f"{name}: interpreter diagnostics",
             ri.stderr.decode("utf-8", "replace"))


check_case("fnvalues_apply", ROOT / "tests/cases/fnvalues_apply.anl", 11)
check_case("fnvalues_fold", ROOT / "tests/cases/fnvalues_fold.anl", 20)

check_case("fnvalues_struct_field", '''(anl 1
  (module example.fnvalues_smoke_struct)
  (type struct stepper
    (field op (fn (params u32) (ret u32) (effects))))
  (fn add1
    (params (x u32))
    (ret u32)
    (effects)
    (return (add x (const u32 1))))
  (fn main
    (params)
    (ret u32)
    (effects)
    (let s (make stepper (field op (fnref add1))))
    (let a (call.fn (get s op) (const u32 4)))
    (let b (call.fn (get s op) (const u32 6)))
    (return (add a b))))
''', 12)

check_case("fnvalues_return_fn", '''(anl 1
  (module example.fnvalues_smoke_return)
  (fn add1
    (params (x u32))
    (ret u32)
    (effects)
    (return (add x (const u32 1))))
  (fn pick
    (params)
    (ret (fn (params u32) (ret u32) (effects)))
    (effects)
    (return (fnref add1)))
  (fn main
    (params)
    (ret u32)
    (effects)
    (let r (call pick))
    (return (call.fn r (const u32 5)))))
''', 6)

check_case("fnvalues_io_unit", '''(anl 1
  (module example.fnvalues_smoke_io)
  (fn say
    (params (x u32))
    (ret unit)
    (effects io)
    (println "fnvalue io"))
  (fn invoke
    (params (f (fn (params u32) (ret unit) (effects io))) (x u32))
    (ret unit)
    (effects io)
    (call.fn f x))
  (fn main
    (params)
    (ret u32)
    (effects io)
    (let f (fnref say))
    (call.fn f (const u32 1))
    (call invoke (fnref say) (const u32 2))
    (return (const u32 0))))
''', 0, b"fnvalue io\nfnvalue io\n")

negative = [
    ("tests/cases/fnvalues_bad_effect.anl", "E_EFFECT_MISMATCH"),
    ("tests/cases/fnvalues_bad_arity.anl", "E_TYPE_MISMATCH"),
    ("tests/cases/fnvalues_bad_unknown.anl", "E_UNKNOWN_NAME"),
    ("tests/cases/fnvalues_bad_export.anl", "E_TYPE_INVALID"),
]
for rel, code in negative:
    path = ROOT / rel
    r = subprocess.run([str(ANLANG), "check", str(path)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    combined = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or code not in combined:
        fail(f"{rel}: expected non-zero check with {code}",
             "rc: " + str(r.returncode),
             "stdout: " + r.stdout.decode("utf-8", "replace"),
             "stderr: " + r.stderr.decode("utf-8", "replace"))

print("fnvalue smoke ok")
