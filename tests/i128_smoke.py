#!/usr/bin/env python3
"""BA-002 128-bit integer decision gate.

Option (b): i128/u128 are rejected uniformly at the .anl frontend / Core
parser/checker stage with E_UNSUPPORTED before evaluation or LLVM lowering.
This gate verifies:

- positive and negative diagnostics for i128/u128 in constants (including
  boundary literals), arithmetic, parameters/returns, struct fields, arrays,
  casts, sizeof/layout, generic type arguments, export-C and FFI positions;
- check/parse/run/emit-llvm/build/native-run consistency for .anl and .anlir,
  including that emit-llvm/build never reach clang (no invalid i128 printf IR);
- supported 64-bit integer boundary semantics on the reference interpreter,
  the native backend and clang-compiled textual LLVM IR (dual-backend parity);
- docs/Makefile/CI/AI tooling sync for the i128-test gate.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
MAKEFILE = ROOT / "Makefile"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
ANL_FORMAT = ROOT / "docs" / "ANL_FORMAT.md"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"
MSG = "128-bit integer types (i128/u128) are not supported"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="anl-i128-smoke-"))
NEG_CHECKED = 0
COMMAND_CHECKS = 0
POSITIVE_CHECKS = 0


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)


def clean_env():
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE",
                "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE"):
        env.pop(key, None)
    return env


def run(args, cwd=ROOT, timeout=120):
    return subprocess.run([str(a) for a in args], cwd=str(cwd), env=clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def write_case(name, filename, source):
    path = TMP / filename
    path.write_text(source, encoding="utf-8")
    return path


def check_rejection(label, path, code, message=MSG, extra_needles=()):
    global NEG_CHECKED
    r = run([ANLANG, "check", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"{label}: expected rejection", text)
    if code not in text:
        fail(f"{label}: expected diagnostic code {code}", text)
    if message is not None and message not in text:
        fail(f"{label}: expected message {message!r}", text)
    for needle in extra_needles:
        if needle not in text:
            fail(f"{label}: expected diagnostic text {needle!r}", text)
    if "defined with type" in text or "error:" in text:
        fail(f"{label}: malformed compiler/clang diagnostic leaked", text)
    NEG_CHECKED += 1


def check_all_commands(label, path, artifact_stem):
    global COMMAND_CHECKS
    # check / parse / run must reject before evaluation.
    for cmd in ("check", "parse", "run"):
        r = run([ANLANG, cmd, path])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode == 0:
            fail(f"{label}/{cmd}: expected rejection", text)
        if "E_UNSUPPORTED" not in text or MSG not in text:
            fail(f"{label}/{cmd}: missing unified diagnostic",
                 "stdout: " + repr(r.stdout), "stderr: " + repr(r.stderr))
        if cmd == "run" and r.stdout:
            fail(f"{label}/run: unexpected stdout before rejection", r.stdout)
        COMMAND_CHECKS += 1

    ll = TMP / f"{artifact_stem}.ll"
    r = run([ANLANG, "emit-llvm", path, ll])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_UNSUPPORTED" not in text or MSG not in text:
        fail(f"{label}/emit-llvm: expected unified rejection", text)
    if ll.exists():
        fail(f"{label}/emit-llvm: wrote LLVM IR despite rejection")
    COMMAND_CHECKS += 1

    exe = TMP / f"{artifact_stem}.bin"
    r = run([ANLANG, "build", path, "-o", exe])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_UNSUPPORTED" not in text or MSG not in text:
        fail(f"{label}/build: expected unified rejection", text)
    if exe.exists():
        fail(f"{label}/build: produced native binary despite rejection")
    COMMAND_CHECKS += 1

    r = run([ANLANG, "native-run", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_UNSUPPORTED" not in text or MSG not in text:
        fail(f"{label}/native-run: expected unified rejection", text)
    if "defined with type" in text or "error:" in text:
        fail(f"{label}/native-run: malformed/clang diagnostic leaked", text)
    COMMAND_CHECKS += 1


def test_docs_and_ci_sync():
    checks = [
        ("Makefile", MAKEFILE, "i128-test"),
        ("docs/AI_TOOLING.md", AI_DOC, "i128-test"),
        (".github/workflows/ci.yml", CI, "i128-test"),
        ("scripts/check_sync.py", SYNC, "i128-test"),
    ]
    for label, path, needle in checks:
        if needle not in path.read_text(encoding="utf-8"):
            fail(f"sync: {label} missing {needle!r}")
    fmt = ANL_FORMAT.read_text(encoding="utf-8")
    for needle in ("i128", "u128", "E_UNSUPPORTED", MSG):
        if needle not in fmt:
            fail(f"sync: docs/ANL_FORMAT.md missing {needle!r}")
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("sync: docs/STDLIB.md and anlang/docs/STDLIB.md differ")


def test_negative_rejections():
    global COMMAND_CHECKS
    anl_cases = [
        ("anl_arith_i128", "arith_i128.anl", '''(anl 1
  (module smoke.i128arith)
  (fn main (params) (ret u32) (effects io)
    (let a (add (const i128 1) (const i128 2)))
    (println a)
    (return (const u32 0))))
'''),
        ("anl_arith_u128", "arith_u128.anl", '''(anl 1
  (module smoke.u128arith)
  (fn main (params) (ret u32) (effects io)
    (let a (add (const u128 1) (const u128 2)))
    (return (cast wrap u32 a))))
'''),
        ("anl_const_i128_max", "const_i128_max.anl", '''(anl 1
  (module smoke.i128max)
  (fn main (params) (ret u32) (effects)
    (let a (const i128 170141183460469231731687303715884105727))
    (return (const u32 0))))
'''),
        ("anl_const_i128_min", "const_i128_min.anl", '''(anl 1
  (module smoke.i128min)
  (fn main (params) (ret u32) (effects)
    (let a (const i128 -170141183460469231731687303715884105728))
    (return (const u32 0))))
'''),
        ("anl_const_u128_max", "const_u128_max.anl", '''(anl 1
  (module smoke.u128max)
  (fn main (params) (ret u32) (effects)
    (let a (const u128 340282366920938463463374607431768211455))
    (return (const u32 0))))
'''),
        ("anl_print_i128", "print_i128.anl", '''(anl 1
  (module smoke.i128print)
  (fn main (params) (ret u32) (effects io)
    (println (const i128 1))
    (return (const u32 0))))
'''),
        ("anl_param_i128", "param_i128.anl", '''(anl 1
  (module smoke.i128param)
  (fn f (params (x i128)) (ret i128) (effects) (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("anl_ret_u128", "ret_u128.anl", '''(anl 1
  (module smoke.u128ret)
  (fn main (params) (ret u128) (effects)
    (return (const u128 0))))
'''),
        ("anl_struct_i128", "struct_i128.anl", '''(anl 1
  (module smoke.i128field)
  (type struct s (field x i128))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("anl_array_u128", "array_u128.anl", '''(anl 1
  (module smoke.u128array)
  (fn main (params) (ret u32) (effects)
    (let a (array u128 (const u128 0)))
    (return (const u32 0))))
'''),
        ("anl_cast_i128", "cast_i128.anl", '''(anl 1
  (module smoke.i128cast)
  (fn main (params) (ret u32) (effects)
    (let a (cast wrap i128 (const i64 1)))
    (return (const u32 0))))
'''),
        ("anl_sizeof_u128", "sizeof_u128.anl", '''(anl 1
  (module smoke.u128size)
  (fn main (params) (ret u32) (effects)
    (let n (sizeof u128))
    (return (cast wrap u32 n))))
'''),
        ("anl_generic_u128", "generic_u128.anl", '''(anl 1
  (module smoke.u128generic)
  (fn id (type-params (T)) (params (x T)) (ret T) (effects) (return x))
  (fn main (params) (ret u32) (effects)
    (let a (call (inst id u128) (const u128 1)))
    (return (const u32 0))))
'''),
        ("anl_export_i128", "export_i128.anl", '''(anl 1
  (module smoke.i128export)
  (fn f (params (x i128)) (ret i128) (effects) (export c) (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
    ]
    anlir_cases = [
        ("anlir_print_i128", "print_i128.anlir", '''(anlir 1 (module smoke.i128print)
  (functions (fn main (params) (ret u32) (effects io)
    (blocks (block @entry
      (let %0 (const i128 1))
      (print %0)
      (let %1 (const u32 0))
      (return %1))))))
'''),
        ("anlir_arith_u128", "arith_u128.anlir", '''(anlir 1 (module smoke.u128arith)
  (functions (fn main (params) (ret u32) (effects)
    (blocks (block @entry
      (let %0 (const u128 1))
      (let %1 (const u128 2))
      (let %2 (arith wrap add u128 %0 %1))
      (let %3 (const u32 0))
      (return %3))))))
'''),
        ("anlir_param_i128", "param_i128.anlir", '''(anlir 1 (module smoke.i128param)
  (functions
    (fn f (params (x i128)) (ret i128) (effects)
      (blocks (block @entry (let %0 (copy $x)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
'''),
        ("anlir_field_i128", "field_i128.anlir", '''(anlir 1 (module smoke.i128field)
  (types (type struct s (field x i128)))
  (functions (fn main (params) (ret u32) (effects)
    (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
'''),
        ("anlir_array_u128", "array_u128.anlir", '''(anlir 1 (module smoke.u128array)
  (functions (fn main (params) (ret u32) (effects)
    (locals (a (array u128 2)))
    (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
'''),
        ("anlir_cast_i128", "cast_i128.anlir", '''(anlir 1 (module smoke.i128cast)
  (functions (fn main (params) (ret u32) (effects)
    (blocks (block @entry
      (let %0 (const i64 1))
      (let %1 (cast wrap i64 i128 %0))
      (let %2 (const u32 0))
      (return %2))))))
'''),
        ("anlir_cast_from_u128", "cast_from_u128.anlir", '''(anlir 1 (module smoke.u128cast)
  (functions (fn main (params) (ret u32) (effects)
    (blocks (block @entry
      (let %0 (const i64 1))
      (let %1 (cast wrap u128 i64 %0))
      (let %2 (const u32 0))
      (return %2))))))
'''),
        ("anlir_sizeof_u128", "sizeof_u128.anlir", '''(anlir 1 (module smoke.u128size)
  (functions (fn main (params) (ret u32) (effects)
    (blocks (block @entry
      (let %0 (sizeof u128))
      (let %1 (const u32 0))
      (return %1))))))
'''),
        ("anlir_locals_i128", "locals_i128.anlir", '''(anlir 1 (module smoke.i128local)
  (functions (fn main (params) (ret u32) (effects)
    (locals (x i128))
    (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
'''),
        ("anlir_export_u128", "export_u128.anlir", '''(anlir 1 (module smoke.u128export)
  (functions
    (fn f (params (x u128)) (ret u128) (effects) (safety unsafe) (export c)
      (blocks (block @entry (let %0 (copy $x)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
'''),
    ]
    paths = []
    for name, filename, src in anl_cases + anlir_cases:
        path = write_case(name, filename, src)
        paths.append((name, path))
        check_rejection(name, path, "E_UNSUPPORTED")

    # Full command matrix on representative .anl and .anlir programs.
    deep = {"anl_arith_i128", "anl_arith_u128", "anl_const_u128_max",
            "anl_param_i128", "anlir_print_i128", "anlir_arith_u128",
            "anlir_param_i128", "anlir_cast_i128"}
    for name, path in paths:
        if name in deep:
            check_all_commands(name, path, "neg_" + name)

    # A parser-only check on a few cases (parse must reject too).
    for name in ("anl_struct_i128", "anlir_field_i128", "anlir_locals_i128"):
        match = [p for n, p in paths if n == name]
        r = run([ANLANG, "parse", match[0]])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode == 0 or "E_UNSUPPORTED" not in text or MSG not in text:
            fail(f"{name}/parse: expected parser rejection", text)
        COMMAND_CHECKS += 1


def test_ffi_rejection():
    # A target ABI whose long long is 16 bytes represents a 128-bit C scalar;
    # FFI must reject it in both the .anl frontend and Core checker.
    abi = TMP / "big.anlabi"
    abi.write_text('''(target-abi 1 (target "x86_64-unknown-linux-gnu")
 (c-abi sysv-amd64-v1) (pointer (size 8) (align 8))
 (scalars (c-int (size 4) (align 4)) (c-uint (size 4) (align 4))
  (c-llong (size 16) (align 16)) (c-ulong (size 8) (align 8))
  (c-float (size 4) (align 4)) (c-double (size 8) (align 8))))
''', encoding="utf-8")
    bind = TMP / "big.anlbind"
    bind.write_text('''(anlbind 1 (id example.big) (target "x86_64-unknown-linux-gnu")
 (c-abi sysv-amd64-v1) (library (runtime-name "libc.so.6"))
 (functions
  (fn big (symbol "abs") (params (x c-llong)) (ret c-llong)
    (effects pure) (unwind none))))
''', encoding="utf-8")
    anl = write_case("ffi_big_anl", "ffi_big.anl", '''(anl 1 (module smoke.big)
  (fn main (params) (ret u32) (effects)
    (let x (const i64 1))
    (let y (unsafe (call.extern example.big big x)))
    (return (const u32 0))))
''')
    anlir = write_case("ffi_big_ir", "ffi_big.anlir", '''(anlir 1 (module smoke.big)
  (functions (fn main (params) (ret u32) (effects)
    (blocks (block @entry
      (let %0 (const i64 1))
      (let %1 (unsafe (call.extern example.big big %0)))
      (let %2 (const u32 0))
      (return %2))))))
''')
    global NEG_CHECKED
    r = run([ANLANG, "ffi-check", abi, bind, anl])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_TYPE_INVALID" not in text:
        fail("ffi big scalar (.anl): expected E_TYPE_INVALID", text)
    NEG_CHECKED += 1
    r = run([ANLANG, "ffi-run", abi, bind, anl])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_TYPE_INVALID" not in text:
        fail("ffi-run big scalar (.anl): expected E_TYPE_INVALID", text)
    NEG_CHECKED += 1
    r = run([ANLANG, "ffi-check", abi, bind, anlir])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_UNSUPPORTED" not in text:
        fail("ffi big scalar (.anlir): expected E_UNSUPPORTED", text)
    NEG_CHECKED += 1
    ll = TMP / "ffi_big.ll"
    r = run([ANLANG, "ffi-emit-llvm", abi, bind, anlir, ll])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_UNSUPPORTED" not in text or ll.exists():
        fail("ffi-emit-llvm big scalar: expected E_UNSUPPORTED", text)
    NEG_CHECKED += 1


def test_positive_64bit_parity():
    global POSITIVE_CHECKS
    src = '''(anl 1
  (module smoke.i128positive)
  (fn wrap_add_u64 (params (a u64) (b u64)) (ret u64) (effects)
    (return (add a b)))
  (fn wrap_sub_i64 (params (a i64) (b i64)) (ret i64) (effects)
    (return (sub a b)))
  (fn main (params) (ret u32) (effects io)
    (println (const i64 9223372036854775807))
    (println (const i64 -9223372036854775808))
    (println (const u64 18446744073709551615))
    (println (const u64 0))
    (println (call wrap_add_u64 (const u64 18446744073709551615) (const u64 1)))
    (println (call wrap_sub_i64 (const i64 -9223372036854775808) (const i64 1)))
    (println (mul.sat (const i64 9223372036854775807) (const i64 2)))
    (println (mul.sat (const i64 -9223372036854775808) (const i64 -1)))
    (println (match (add.checked (const i64 9223372036854775807) (const i64 1))
      (ok v) v (err) (const i64 -1)))
    (println (match (add.checked (const u64 18446744073709551615) (const u64 1))
      (ok v) (const bool true) (err) (const bool false)))
    (println (match (cast checked u64 (const i64 -1))
      (ok v) v (err) (const u64 0)))
    (println (match (cast checked i64 (const u64 18446744073709551615))
      (ok v) v (err) (const i64 0)))
    (println (match (cast checked u8 (const u32 255))
      (ok v) (cast wrap u32 v) (err) (const u32 999)))
    (println (match (cast checked u8 (const u32 256))
      (ok v) (cast wrap u32 v) (err) (const u32 999)))
    (println (shl (const u64 1) (const u64 63)))
    (println (shr (const i64 -9223372036854775808) (const i64 63)))
    (return (const u32 0))))
'''
    path = write_case("positive", "positive.anl", src)
    expected_lines = [
        "9223372036854775807",
        "-9223372036854775808",
        "18446744073709551615",
        "0",
        "0",
        "9223372036854775807",
        "9223372036854775807",
        "9223372036854775807",
        "-1",
        "false",
        "0",
        "0",
        "255",
        "999",
        "9223372036854775808",
        "-1",
    ]
    expected = ("\n".join(expected_lines) + "\n").encode()

    r = run([ANLANG, "check", path])
    if r.returncode != 0 or b"check ok: smoke.i128positive" not in r.stdout or r.stderr:
        fail("positive check failed", r.stdout, r.stderr)
    POSITIVE_CHECKS += 1

    r = run([ANLANG, "run", path])
    if r.returncode != 0 or r.stdout != expected + b"0\n" or r.stderr:
        fail("positive interpreter mismatch",
             "rc=" + str(r.returncode),
             "stdout=" + repr(r.stdout),
             "expected=" + repr(expected + b"0\n"),
             "stderr=" + repr(r.stderr))
    POSITIVE_CHECKS += 1

    exe = TMP / "positive.bin"
    r = run([ANLANG, "build", path, "-o", exe])
    if r.returncode != 0 or r.stdout or r.stderr:
        fail("positive native build failed", r.stdout, r.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=120)
    if rn.returncode != 0 or rn.stdout != expected or rn.stderr:
        fail("positive native mismatch",
             "rc=" + str(rn.returncode),
             "stdout=" + repr(rn.stdout),
             "expected=" + repr(expected),
             "stderr=" + repr(rn.stderr))
    POSITIVE_CHECKS += 1

    ll = TMP / "positive.ll"
    r = run([ANLANG, "emit-llvm", path, ll])
    if r.returncode != 0 or r.stdout or r.stderr or not ll.exists():
        fail("positive emit-llvm failed", r.stdout, r.stderr)
    clang = shutil.which("clang")
    if clang is None:
        fail("clang missing; cannot verify textual LLVM IR compilation")
    cc = run([clang, "-O2", ll, "-o", TMP / "positive_clang.bin"])
    if cc.returncode != 0 or cc.stdout or cc.stderr:
        fail("clang rejected emitted LLVM IR", cc.stdout, cc.stderr)
    rc = subprocess.run([str(TMP / "positive_clang.bin")], cwd=str(ROOT),
                        env=clean_env(), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, timeout=120)
    if rc.returncode != 0 or rc.stdout != expected or rc.stderr:
        fail("clang-compiled native mismatch",
             "rc=" + str(rc.returncode),
             "stdout=" + repr(rc.stdout),
             "expected=" + repr(expected),
             "stderr=" + repr(rc.stderr))
    POSITIVE_CHECKS += 1


def main():
    test_docs_and_ci_sync()
    test_negative_rejections()
    test_ffi_rejection()
    test_positive_64bit_parity()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"I128_SMOKE_OK: {NEG_CHECKED} negative rejections, "
          f"{COMMAND_CHECKS} command-consistency checks, "
          f"{POSITIVE_CHECKS} dual-backend/clang parity checks")
    print("i128 smoke ok")


if __name__ == "__main__":
    main()
