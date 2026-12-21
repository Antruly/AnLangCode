#!/usr/bin/env python3
"""Typed coroutine float scalar slots gate.

Covers `(coro ...)` f32/f64 support on both the reference interpreter and the
LLVM/native backend:

- f32/f64 as params, return values, yields and locals (let/set, branch locals
  in if/while/loop/for/match preserved across yield);
- IEEE-754 bit-pattern round-trip through typed params/locals/slots without
  numeric i64 conversion (NaN payloads, signaling NaN, Inf, -0.0, subnormal,
  max finite) with width/alignment f32=4/4 and f64=8/8;
- `coro.new_typed` descriptor characters 'f'/'d' and `coro.slot_type` codes
  10/11, shared runtime/LLVM `%anl.coro.state`/`%anl.coro.slot` layout and
  bitcast lowering;
- imported-module float coroutines and call-return type inference;
- stable negatives (ret/yield f32!=f64 and f32!=i32, yield/return/set value
  type mismatches, string/aggregate/pointer/ref E_UNSUPPORTED);
- interpreter/native line-by-line parity, sanitized compiler and native
  ASan/LSan checks, LLVM IR layout/signature checks and docs/Makefile/CI/sync.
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
ANLANG_SAN = ROOT / "build-san" / "anlangc"
MAKEFILE = ROOT / "Makefile"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
ANL_FORMAT = ROOT / "docs" / "ANL_FORMAT.md"
CONCURRENCY = ROOT / "docs" / "CONCURRENCY.md"
COROUTINES = ROOT / "docs" / "COROUTINES.md"
COMPILER = ROOT / "docs" / "COMPILER.md"
COMPLETION = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"
CHANGELOG = ROOT / "CHANGELOG.md"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make coro-float-test")

TMP = Path(tempfile.mkdtemp(prefix="anl-coro-float-"))
LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

SAN_ENV = dict(os.environ)
SAN_ENV["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1:abort_on_error=1"
SAN_ENV["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
SAN_ENV.pop("LD_PRELOAD", None)

NATIVE_ENV = dict(os.environ)
if LIBASAN:
    NATIVE_ENV["LD_PRELOAD"] = LIBASAN
NATIVE_ENV["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"

POSITIVE = 0
BOUNDARY = 0
NEGATIVE = 0
SANITIZED = 0


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)


def clean_env(extra=None):
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE",
                "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE", "LD_PRELOAD", "ASAN_OPTIONS",
                "UBSAN_OPTIONS"):
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def run(args, exe=ANLANG, env=None, timeout=180):
    return subprocess.run([str(a) for a in ([exe] + list(args))],
                          cwd=str(ROOT),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def no_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "UndefinedBehaviorSanitizer",
                   "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def write_source(name, source, extra_files=None):
    for rel, text in (extra_files or {}).items():
        path = TMP / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    path = TMP / f"{name}.anl"
    path.write_text(source, encoding="utf-8")
    return path


def run_pair(name, source, expected_stdout, ret=0, boundary=False,
             extra_files=None):
    """Run interpreter, sanitized compiler and native; compare output."""
    global POSITIVE, BOUNDARY, SANITIZED
    path = write_source(name, source, extra_files)
    ri = run(["run", path])
    interp_expected = expected_stdout + f"{ret}\n".encode()
    if ri.returncode != 0 or ri.stdout != interp_expected or ri.stderr:
        fail(f"{name}: interpreter mismatch",
             f"rc={ri.returncode}",
             f"stdout={ri.stdout!r}",
             f"expected={interp_expected!r}",
             f"stderr={ri.stderr!r}")

    exe = TMP / f"{name}.bin"
    rb = run(["build", path, "-o", exe])
    if rb.returncode != 0 or rb.stderr or not exe.exists():
        fail(f"{name}: native build failed",
             f"rc={rb.returncode}",
             f"stdout={rb.stdout!r}",
             f"stderr={rb.stderr!r}")
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=NATIVE_ENV,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=120)
    no_sanitizer(f"{name}/native", rn.stderr)
    if rn.returncode != ret or rn.stdout != expected_stdout:
        fail(f"{name}: native mismatch",
             f"rc={rn.returncode} (expected {ret})",
             f"stdout={rn.stdout!r}",
             f"expected={expected_stdout!r}",
             f"stderr={rn.stderr!r}")

    sc = run(["check", path], exe=ANLANG_SAN, env=SAN_ENV)
    no_sanitizer(f"{name}/sanitized-check", sc.stderr)
    if sc.returncode != 0 or sc.stderr:
        fail(f"{name}: sanitized check failed", sc.stderr)
    sp = run(["run", path], exe=ANLANG_SAN, env=SAN_ENV)
    no_sanitizer(f"{name}/sanitized-run", sp.stderr)
    if sp.returncode != 0 or sp.stdout != interp_expected or sp.stderr:
        fail(f"{name}: sanitized interpreter mismatch",
             f"rc={sp.returncode}",
             f"stdout={sp.stdout!r}",
             f"expected={interp_expected!r}",
             f"stderr={sp.stderr!r}")
    sl = run(["emit-llvm", path, TMP / f"{name}.san.ll"],
             exe=ANLANG_SAN, env=SAN_ENV)
    no_sanitizer(f"{name}/sanitized-emit-llvm", sl.stderr)
    if sl.returncode != 0:
        fail(f"{name}: sanitized emit-llvm failed", sl.stderr)
    SANITIZED += 1
    if boundary:
        BOUNDARY += 1
    else:
        POSITIVE += 1
    return path


def expect_reject(name, source, code, *needles, sanitized=True):
    global NEGATIVE, SANITIZED
    path = write_source(name, source)
    r = run(["check", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"{name}: expected rejection", text)
    if code not in text:
        fail(f"{name}: expected diagnostic code {code}", text)
    for needle in needles:
        if needle not in text:
            fail(f"{name}: expected message substring {needle!r}", text)
    if sanitized:
        sr = run(["check", path], exe=ANLANG_SAN, env=SAN_ENV)
        no_sanitizer(f"{name}/sanitized-check", sr.stderr)
        stext = (sr.stdout + sr.stderr).decode("utf-8", "replace")
        if sr.returncode == 0 or code not in stext:
            fail(f"{name}: sanitized expected {code}", stext)
        for needle in needles:
            if needle not in stext:
                fail(f"{name}: sanitized expected message {needle!r}", stext)
        SANITIZED += 1
    NEGATIVE += 1


def test_docs_sync():
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    if not COROUTINES.is_file() or COROUTINES.stat().st_size == 0:
        fail("docs/COROUTINES.md missing or empty")
    checks = [
        ("Makefile", MAKEFILE, "coro-float-test"),
        ("Makefile", MAKEFILE, "tests/coro_float_smoke.py"),
        ("docs/AI_TOOLING.md", AI_DOC, "coro-float-test"),
        ("docs/AI_TOOLING.md", AI_DOC, "tests/coro_float_smoke.py"),
        (".github/workflows/ci.yml", CI, "make coro-float-test"),
        ("scripts/check_sync.py", SYNC, "coro-float-test"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "coro-float-test"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "tests/coro_float_smoke.py"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "COROUTINES.md"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "f32"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "f64"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "coro.new_typed"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "coro-float-test"),
        ("docs/CONCURRENCY.md", CONCURRENCY, "coro-float-test"),
        ("docs/COROUTINES.md", COROUTINES, "coro.new_typed"),
        ("docs/COROUTINES.md", COROUTINES, "anl.coro.state"),
        ("docs/COROUTINES.md", COROUTINES, "anl.coro.slot"),
        ("docs/COROUTINES.md", COROUTINES, "f32"),
        ("docs/COROUTINES.md", COROUTINES, "f64"),
        ("docs/COROUTINES.md", COROUTINES, "coro-float-test"),
        ("docs/COMPILER.md", COMPILER, "COROUTINES.md"),
        ("docs/STDLIB.md", STDLIB_DOC, "coro-float-test"),
        ("CHANGELOG.md", CHANGELOG, "coro-float-test"),
    ]
    for label, path, needle in checks:
        if needle not in path.read_text(encoding="utf-8"):
            fail(f"docs sync: {label} missing {needle!r}")


F32_BITS = [
    0x00000000,  # +0.0
    0x80000000,  # -0.0
    0x7f800000,  # +Inf
    0xff800000,  # -Inf
    0x7fc00000,  # canonical qNaN
    0x7fc00001,  # qNaN payload
    0x7f800001,  # signaling NaN
    0x7f7fffff,  # max finite
    0x00000001,  # min subnormal
    0x3f800000,  # 1.0
    0xbf800000,  # -1.0
    0x40490fdb,  # pi
]
F64_BITS = [
    0x0000000000000000,  # +0.0
    0x8000000000000000,  # -0.0
    0x7ff0000000000000,  # +Inf
    0xfff0000000000000,  # -Inf
    0x7ff8000000000000,  # canonical qNaN
    0x7ff8000000000001,  # qNaN payload
    0x7ff0000000000001,  # signaling NaN
    0x7fefffffffffffff,  # max finite
    0x0000000000000001,  # min subnormal
    0x3ff0000000000000,  # 1.0
    0xbff0000000000000,  # -1.0
    0x400921fb54442d18,  # pi
]


def build_roundtrip():
    lines = [
        "(anl 1 (module smoke.corofloatrt)",
        "  (coro e_f32 (params (x f32)) (ret f32) (yield f32) (effects io alloc)",
        "    (let local x)",
        "    (yield x)",
        "    (yield local)",
        "    (return local))",
        "  (coro e_f64 (params (x f64)) (ret f64) (yield f64) (effects io alloc)",
        "    (let local x)",
        "    (yield x)",
        "    (yield local)",
        "    (return local))",
        "  (coro mixf (params (a f32) (b f64) (flag bool)) (ret f64) (yield f64) (effects io alloc)",
        "    (let fa (fadd a (const f32 0.5)))",
        "    (let db (fadd b (const f64 0.25)))",
        "    (yield db)",
        "    (set fa (fmul fa (const f32 2.0)))",
        "    (if (eq (cast bits u32 fa) (const u32 1080033280))",
        "      (do (set db (fadd db (const f64 1.0)))) (do))",
        "    (if flag (do (yield (fadd db (const f64 10.0)))) (do (yield db)))",
        "    (return (fadd db (const f64 100.0))))",
        "  (fn main (params) (ret u32) (effects io alloc)",
    ]
    expected = []
    for idx, bits in enumerate(F32_BITS):
        h = f"hf32_{idx}"
        lines += [
            f"    (let {h} (call e_f32_new (cast bits f32 (const u32 {bits}))))",
            f"    (println (str.from_u64_hex (cast wrap u64 (cast bits u32 (call e_f32_next {h})))))",
            f"    (println (str.from_u64_hex (cast wrap u64 (cast bits u32 (call e_f32_next {h})))))",
            f"    (println (str.from_u64_hex (cast wrap u64 (cast bits u32 (call e_f32_next {h})))))",
            f"    (println (call e_f32_done {h}))",
            f"    (call e_f32_free {h})",
        ]
        hx = format(bits, "x")
        expected += [hx, hx, hx, "true"]
    for idx, bits in enumerate(F64_BITS):
        h = f"hf64_{idx}"
        lines += [
            f"    (let {h} (call e_f64_new (cast bits f64 (const u64 {bits}))))",
            f"    (println (str.from_u64_hex (cast bits u64 (call e_f64_next {h}))))",
            f"    (println (str.from_u64_hex (cast bits u64 (call e_f64_next {h}))))",
            f"    (println (str.from_u64_hex (cast bits u64 (call e_f64_next {h}))))",
            f"    (println (call e_f64_done {h}))",
            f"    (call e_f64_free {h})",
        ]
        hx = format(bits, "x")
        expected += [hx, hx, hx, "true"]
    lines += [
        "    (let hm (call mixf_new (const f32 1.25) (const f64 -0.5) (const bool true)))",
        "    (println (call mixf_next hm))",
        "    (println (call mixf_next hm))",
        "    (println (call mixf_next hm))",
        "    (println (call mixf_done hm))",
        "    (call mixf_free hm)",
        "    (let hm2 (call mixf_new (const f32 1.25) (const f64 -0.5) (const bool false)))",
        "    (println (call mixf_next hm2))",
        "    (println (call mixf_next hm2))",
        "    (println (call mixf_next hm2))",
        "    (println (call mixf_done hm2))",
        "    (call mixf_free hm2)",
        "    (return (const u32 0))))",
    ]
    expected += ["-0.25", "10.75", "100.75", "true",
                 "-0.25", "0.75", "100.75", "true"]
    return "\n".join(lines) + "\n", ("\n".join(expected) + "\n").encode()


def test_float_roundtrip():
    source, expected = build_roundtrip()
    run_pair("float_roundtrip", source, expected, boundary=True)


BRANCH_SOURCE = '''(anl 1 (module smoke.corofloatbranch)
  (coro ify (params (flag bool)) (ret f32) (yield f32) (effects io alloc)
    (if flag
      (do
        (let v (const f32 1.5))
        (yield v)
        (set v (fadd v (const f32 0.25)))
        (yield v)
        (return v))
      (do
        (let v (const f32 -2.0))
        (yield v)
        (set v (fmul v (const f32 2.0)))
        (yield v)
        (return v))))
  (coro whiley (params (n u8)) (ret f32) (yield f32) (effects io alloc)
    (let i (const u8 0))
    (let acc (const f32 0.0))
    (while (lt i n) (do
      (let step (const f32 0.5))
      (yield step)
      (set acc (fadd acc step))
      (set step (fadd step (const f32 0.25)))
      (yield step)
      (set acc (fadd acc step))
      (set i (add i (const u8 1)))))
    (return acc))
  (coro loopy (params (n u8)) (ret f64) (yield f64) (effects io alloc)
    (let i (const u8 0))
    (let acc (const f64 0.0))
    (loop (do
      (if (ge i n) (do (break)) (do))
      (let delta (const f64 1.25))
      (yield delta)
      (set acc (fadd acc delta))
      (set delta (fadd delta (const f64 0.5)))
      (yield delta)
      (set acc (fadd acc delta))
      (set i (add i (const u8 1)))))
    (return acc))
  (coro fory (params (n u32)) (ret f64) (yield f64) (effects io alloc)
    (let total (const f64 0.0))
    (for i (const u32 0) n (do
      (let term (const f64 1.5))
      (yield term)
      (set total (fadd total term))
      (set term (fadd term (const f64 0.5)))
      (yield term)
      (set total (fadd total term))))
    (return total))
  (coro matchf64 (params (n u8)) (ret f64) (yield f64) (effects io alloc)
    (match n
      (const u8 1) (do
        (let m (const f64 7.5))
        (yield m)
        (set m (fadd m (const f64 1.25)))
        (yield m))
      _ (do
        (let m (const f64 9.25))
        (yield m)
        (set m (fadd m (const f64 2.0)))
        (yield m)))
    (return (const f64 42.5)))
  (coro matchf32 (params (n u8)) (ret f32) (yield f32) (effects io alloc)
    (match n
      (const u8 1) (do
        (let m (const f32 7.5))
        (yield m)
        (set m (fadd m (const f32 1.25)))
        (yield m))
      _ (do
        (let m (const f32 9.25))
        (yield m)
        (set m (fadd m (const f32 2.0)))
        (yield m)))
    (return (const f32 42.5)))
  (fn main (params) (ret u32) (effects io alloc)
    (let hf (call ify_new (const bool true)))
    (while (not (call ify_done hf)) (do (println (call ify_next hf))))
    (call ify_free hf)
    (let hf2 (call ify_new (const bool false)))
    (while (not (call ify_done hf2)) (do (println (call ify_next hf2))))
    (call ify_free hf2)
    (let hw (call whiley_new (const u8 2)))
    (while (not (call whiley_done hw)) (do (println (call whiley_next hw))))
    (call whiley_free hw)
    (let hl (call loopy_new (const u8 2)))
    (while (not (call loopy_done hl)) (do (println (call loopy_next hl))))
    (call loopy_free hl)
    (let hfor (call fory_new (const u32 2)))
    (while (not (call fory_done hfor)) (do (println (call fory_next hfor))))
    (call fory_free hfor)
    (let hm (call matchf64_new (const u8 1)))
    (while (not (call matchf64_done hm)) (do (println (call matchf64_next hm))))
    (call matchf64_free hm)
    (let hm2 (call matchf64_new (const u8 2)))
    (while (not (call matchf64_done hm2)) (do (println (call matchf64_next hm2))))
    (call matchf64_free hm2)
    (let hm3 (call matchf32_new (const u8 1)))
    (while (not (call matchf32_done hm3)) (do (println (call matchf32_next hm3))))
    (call matchf32_free hm3)
    (let hm4 (call matchf32_new (const u8 2)))
    (while (not (call matchf32_done hm4)) (do (println (call matchf32_next hm4))))
    (call matchf32_free hm4)
    (return (const u32 0))))
'''


def test_branch_locals():
    expected = (
        b"1.5\n1.75\n1.75\n"
        b"-2\n-4\n-4\n"
        b"0.5\n0.75\n0.5\n0.75\n2.5\n"
        b"1.25\n1.75\n1.25\n1.75\n6\n"
        b"1.5\n2\n1.5\n2\n7\n"
        b"7.5\n8.75\n42.5\n"
        b"9.25\n11.25\n42.5\n"
        b"7.5\n8.75\n42.5\n"
        b"9.25\n11.25\n42.5\n"
    )
    run_pair("branch_locals", BRANCH_SOURCE, expected, boundary=True)


def build_slot_layout():
    lines = [
        "(anl 1 (module smoke.corofloatlayout)",
        "  (fn dump_slot (params (h i64) (idx u32)) (ret unit) (effects io alloc)",
        "    (println (coro.slot_type h idx))",
        "    (println (coro.slot_width h idx))",
        "    (println (coro.slot_align h idx))",
        "    (println (coro.slot_offset h idx)))",
        "  (fn main (params) (ret u32) (effects io alloc)",
        "    (let h (coro.new_typed (const i64 0) (const u32 5) \"cBdbf\"))",
        "    (call dump_slot h (const u32 0))",
        "    (call dump_slot h (const u32 1))",
        "    (call dump_slot h (const u32 2))",
        "    (call dump_slot h (const u32 3))",
        "    (call dump_slot h (const u32 4))",
        "    (println (coro.data_offset h))",
        "    (println (coro.data_size h))",
        "    (let h2 (coro.new_typed (const i64 0) (const u32 2) \"fd\"))",
        "    (call dump_slot h2 (const u32 0))",
        "    (call dump_slot h2 (const u32 1))",
        "    (println (coro.data_offset h2))",
        "    (println (coro.data_size h2))",
        "    (let h3 (coro.new_typed (const i64 0) (const u32 3) \"dfd\"))",
        "    (call dump_slot h3 (const u32 0))",
        "    (call dump_slot h3 (const u32 1))",
        "    (call dump_slot h3 (const u32 2))",
        "    (println (coro.data_offset h3))",
        "    (println (coro.data_size h3))",
    ]
    expected = [
        # c i8 1/1/1 off0; B u8 2/1/1 off1; d f64 11/8/8 off8;
        # b bool 3/1/1 off16; f f32 10/4/4 off20; data 88/24
        "1", "1", "1", "0", "2", "1", "1", "1", "11", "8", "8", "8",
        "3", "1", "1", "16", "10", "4", "4", "20", "88", "24",
        # fd: data 64/16; f off0; d off8
        "10", "4", "4", "0", "11", "8", "8", "8", "64", "16",
        # dfd: data 72/24; d off0; f off8; d off16
        "11", "8", "8", "0", "10", "4", "4", "8", "11", "8", "8", "16",
        "72", "24",
    ]
    for bits in F32_BITS:
        lines += [
            f"    (println (coro.slot_set_typed h (const u32 4) f32 (cast bits f32 (const u32 {bits}))))",
            "    (println (str.from_u64_hex (cast wrap u64 (cast bits u32 (coro.slot_get_typed h (const u32 4) f32)))))",
        ]
        expected += ["true", format(bits, "x")]
    for bits in F64_BITS:
        lines += [
            f"    (println (coro.slot_set_typed h2 (const u32 1) f64 (cast bits f64 (const u64 {bits}))))",
            "    (println (str.from_u64_hex (cast bits u64 (coro.slot_get_typed h2 (const u32 1) f64))))",
        ]
        expected += ["true", format(bits, "x")]
    lines += [
        # type mismatch: f64 set into f32 slot false, f32 get from f64 slot 0 bits
        "    (println (coro.slot_set_typed h (const u32 4) f64 (const f64 1.0)))",
        "    (println (coro.slot_set_typed h (const u32 2) f32 (const f32 1.0)))",
        "    (println (str.from_u64_hex (cast wrap u64 (cast bits u32 (coro.slot_get_typed h (const u32 2) f32)))))",
        "    (println (str.from_u64_hex (cast bits u64 (coro.slot_get_typed h (const u32 4) f64))))",
        # legacy i64 API on float slots reads/writes raw bit patterns
        "    (println (coro.slot_set h (const u32 4) (const i64 1065353216)))",
        "    (println (coro.slot_get h (const u32 4)))",
        "    (println (str.from_u64_hex (cast wrap u64 (cast bits u32 (coro.slot_get_typed h (const u32 4) f32)))))",
        "    (println (coro.slot_set h (const u32 4) (const i64 -1)))",
        "    (println (coro.slot_get h (const u32 4)))",
        "    (println (str.from_u64_hex (cast wrap u64 (cast bits u32 (coro.slot_get_typed h (const u32 4) f32)))))",
        "    (println (coro.slot_set h2 (const u32 1) (const i64 -9223372036854775808)))",
        "    (println (coro.slot_get h2 (const u32 1)))",
        "    (println (str.from_u64_hex (cast bits u64 (coro.slot_get_typed h2 (const u32 1) f64))))",
        # out of range and forged/freed handles
        "    (call dump_slot h (const u32 5))",
        "    (println (eq (coro.slot_offset h (const u32 5)) (const u64 18446744073709551615)))",
        "    (println (coro.slot_get_typed h (const u32 5) f32))",
        "    (println (coro.slot_set_typed h (const u32 5) f32 (const f32 1.0)))",
        # invalid descriptors
        "    (let bad (coro.new_typed (const i64 0) (const u32 2) \"fx\"))",
        "    (println (eq bad (const i64 0)))",
        "    (println (eq (coro.new_typed (const i64 0) (const u32 2) \"f\") (const i64 0)))",
        "    (println (coro.slot_width bad (const u32 0)))",
        "    (println (coro.data_offset bad))",
        "    (println (str.from_u64_hex (cast bits u64 (coro.slot_get_typed bad (const u32 0) f64))))",
        "    (println (coro.slot_set_typed bad (const u32 0) f32 (const f32 1.0)))",
        "    (coro.free h)",
        "    (coro.free h2)",
        "    (coro.free h3)",
        "    (coro.free h)",
        "    (call dump_slot h (const u32 4))",
        "    (println (coro.slot_width h (const u32 0)))",
        "    (println (coro.data_offset h))",
        "    (call dump_slot (const i64 12345) (const u32 0))",
        "    (println (coro.data_size (const i64 12345)))",
        "    (return (const u32 0))))",
    ]
    expected += [
        # mismatch set false/false; get f32 from f64 slot -> 0 bits; get f64 from f32 -> 0
        "false", "false", "0", "0",
        # legacy f32 slot
        "true", "1065353216", "3f800000",
        "true", "4294967295", "ffffffff",
        # legacy f64 slot
        "true", "-9223372036854775808", "8000000000000000",
        # out-of-range dump: type/width/align 0, slot_offset all-ones u64;
        # offset eq true; typed get f32 0.0 prints 0; typed set false
        "0", "0", "0", "18446744073709551615", "true", "0", "false",
        # invalid descriptor
        "true", "true", "0", "0", "0", "false",
        # freed h dump: 0/0/0/all-ones offset; width 0; data_offset 0;
        # forged dump: 0/0/0/all-ones offset; data_size 0
        "0", "0", "0", "18446744073709551615", "0", "0",
        "0", "0", "0", "18446744073709551615", "0",
    ]
    return "\n".join(lines) + "\n", ("\n".join(expected) + "\n").encode()


def test_slot_layout_and_api():
    source, expected = build_slot_layout()
    run_pair("slot_layout", source, expected, boundary=True)


IMPORT_LIB = '''(anl 1 (module smoke.corofloatlib)
  (fn scale_f32 (params (x f32)) (ret f32) (effects)
    (return (fmul x (const f32 2.0))))
  (fn make_f64 (params (x f64)) (ret f64) (effects)
    (return (fadd x (const f64 0.25))))
  (coro imported_f
    (params (x f32) (y f64))
    (ret f64) (yield f64) (effects io alloc)
    (let a (fadd x (const f32 1.5)))
    (let b (fadd y (const f64 0.5)))
    (yield (call make_f64 y))
    (set a (fadd a (const f32 0.5)))
    (set b (fadd b (const f64 1.0)))
    (yield b)
    (return (fadd y (const f64 -0.5))))
  (coro imported_bits (params (x f64)) (ret f64) (yield f64) (effects io alloc)
    (let copy x)
    (yield copy)
    (return x)))
'''


def test_imported_float_coro():
    main = '''(anl 1 (module smoke.corofloatmain)
  (import "coro_float_lib.anl" (only imported_f_new imported_f_next imported_f_done imported_f_free imported_bits_new imported_bits_next imported_bits_done imported_bits_free))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call imported_f_new (const f32 1.25) (const f64 -0.5)))
    (println (call imported_f_next h))
    (println (call imported_f_next h))
    (println (call imported_f_next h))
    (println (call imported_f_done h))
    (call imported_f_free h)
    (let hb (call imported_bits_new (cast bits f64 (const u64 9221120237041090561))))
    (println (str.from_u64_hex (cast bits u64 (call imported_bits_next hb))))
    (println (str.from_u64_hex (cast bits u64 (call imported_bits_next hb))))
    (println (call imported_bits_done hb))
    (call imported_bits_free hb)
    (return (const u32 0))))
'''
    run_pair("imported_float_coro", main,
             b"-0.25\n1\n-1\ntrue\n7ff8000000000001\n7ff8000000000001\ntrue\n",
             extra_files={"coro_float_lib.anl": IMPORT_LIB})


IR_SOURCE = '''(anl 1 (module smoke.corofloatir)
  (coro c_f32 (params (x f32)) (ret f32) (yield f32) (effects alloc)
    (yield x) (return x))
  (coro c_f64 (params (x f64)) (ret f64) (yield f64) (effects alloc)
    (yield x) (return x))
  (coro c_mix (params (a f32) (b f64)) (ret f64) (yield f64) (effects alloc)
    (let local (fadd b (const f64 1.0)))
    (yield local)
    (return b))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (coro.new_typed (const i64 0) (const u32 2) "fd"))
    (let ok (coro.slot_set_typed h (const u32 0) f32 (cast bits f32 (const u32 2139095041))))
    (println ok)
    (let v (coro.slot_get_typed h (const u32 0) f32))
    (println (str.from_u64_hex (cast wrap u64 (cast bits u32 v))))
    (let ok2 (coro.slot_set_typed h (const u32 1) f64 (cast bits f64 (const u64 9221120237041090561))))
    (println ok2)
    (let d (coro.slot_get_typed h (const u32 1) f64))
    (println (str.from_u64_hex (cast bits u64 d)))
    (coro.free h)
    (return (const u32 0))))
'''


def test_llvm_layout_and_types():
    global POSITIVE, SANITIZED
    path = write_source("ir_float_layout", IR_SOURCE)
    out = TMP / "ir_float_layout.ll"
    r = run(["emit-llvm", path, out])
    if r.returncode != 0:
        fail("ir_float_layout: emit-llvm failed", r.stderr)
    ir = out.read_text(encoding="utf-8")
    checks = [
        "%anl.coro.state = type { i32, i32, i64, i64, i64, i64, ptr }",
        "%anl.coro.slot = type { i8, i8, i8, i8, i32 }",
        "declare ptr @anl_coro_new_typed(i64, i64, ptr, i64)",
        "declare i64 @anl_coro_slot_get_typed(ptr, i64, i64)",
        "declare i64 @anl_coro_slot_set_typed(ptr, i64, i64, i64)",
        "declare i64 @anl_coro_slot_width(ptr, i64)",
        "declare i64 @anl_coro_data_offset(ptr)",
        "float @c_f32_next(i64 %arg0)",
        "double @c_f64_next(i64 %arg0)",
        "double @c_mix_next(i64 %arg0)",
        "i64 @c_f32_new(float %arg0)",
        "i64 @c_f64_new(double %arg0)",
        "i64 @c_mix_new(float %arg0, double %arg1)",
        "bitcast float ",
        "bitcast double ",
        "bitcast i32 ",
        "bitcast i64 ",
        "trunc i64 ",
        "zext i32 ",
        "call i64 @anl_coro_slot_get_typed",
        "call i64 @anl_coro_slot_set_typed",
    ]
    for needle in checks:
        if needle not in ir:
            fail(f"ir_float_layout: missing IR pattern {needle!r}", ir[:5000])
    ri = run(["run", path])
    expected_out = b"true\n7f800001\ntrue\n7ff8000000000001\n"
    if ri.returncode != 0 or ri.stdout != expected_out + b"0\n" or ri.stderr:
        fail("ir_float_layout: interpreter mismatch", ri.stdout, ri.stderr)
    exe = TMP / "ir_float_layout.bin"
    rb = run(["build", path, "-o", exe])
    if rb.returncode != 0:
        fail("ir_float_layout: native build failed", rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=NATIVE_ENV,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=120)
    no_sanitizer("ir_float_layout/native", rn.stderr)
    if rn.returncode != 0 or rn.stdout != expected_out:
        fail("ir_float_layout: native mismatch", rn.stdout, rn.stderr)
    sl = run(["emit-llvm", path, TMP / "ir_float_layout.san.ll"],
             exe=ANLANG_SAN, env=SAN_ENV)
    no_sanitizer("ir_float_layout/sanitized-emit-llvm", sl.stderr)
    if sl.returncode != 0:
        fail("ir_float_layout: sanitized emit-llvm failed", sl.stderr)
    SANITIZED += 1
    POSITIVE += 1


def test_negative_cases():
    expect_reject("ret_yield_f32_f64", '''(anl 1 (module smoke.floatneg1)
  (coro g (params) (ret f32) (yield f64) (effects alloc)
    (return (const f32 1.0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro ret and yield types must match")

    expect_reject("ret_yield_f32_i32", '''(anl 1 (module smoke.floatneg2)
  (coro g (params) (ret f32) (yield i32) (effects alloc)
    (return (const f32 1.0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro ret and yield types must match")

    expect_reject("ret_yield_i32_f64", '''(anl 1 (module smoke.floatneg3)
  (coro g (params) (ret i32) (yield f64) (effects alloc)
    (return (const i32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro ret and yield types must match")

    expect_reject("yield_value_f64_in_f32", '''(anl 1 (module smoke.floatneg4)
  (coro g (params) (ret f32) (yield f32) (effects alloc)
    (yield (const f64 1.0))
    (return (const f32 0.0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro yield value must have type f32")

    expect_reject("yield_value_f32_in_f64", '''(anl 1 (module smoke.floatneg5)
  (coro g (params) (ret f64) (yield f64) (effects alloc)
    (yield (const f32 1.0))
    (return (const f64 0.0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro yield value must have type f64")

    expect_reject("return_value_i32_in_f32", '''(anl 1 (module smoke.floatneg6)
  (coro g (params) (ret f32) (yield f32) (effects alloc)
    (yield (const f32 0.0))
    (return (const i32 1)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro return value must have type f32")

    expect_reject("return_value_f32_in_f64", '''(anl 1 (module smoke.floatneg7)
  (coro g (params) (ret f64) (yield f64) (effects alloc)
    (yield (const f64 0.0))
    (return (const f32 1.0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro return value must have type f64")

    expect_reject("set_value_f64_in_f32", '''(anl 1 (module smoke.floatneg8)
  (coro g (params) (ret f32) (yield f32) (effects alloc)
    (let x (const f32 1.0))
    (set x (const f64 2.0))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro set value must have type f32")

    expect_reject("set_value_f32_in_f64", '''(anl 1 (module smoke.floatneg9)
  (coro g (params) (ret f64) (yield f64) (effects alloc)
    (let x (const f64 1.0))
    (set x (const f32 2.0))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro set value must have type f64")

    expect_reject("unsupported_param_string", '''(anl 1 (module smoke.floatneg10)
  (coro g (params (s string)) (ret f32) (yield f32) (effects alloc)
    (return (const f32 0.0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "Copy scalar")

    expect_reject("unsupported_ret_string", '''(anl 1 (module smoke.floatneg11)
  (coro g (params) (ret string) (yield string) (effects alloc)
    (return "x"))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "Copy scalar")

    expect_reject("unsupported_yield_string", '''(anl 1 (module smoke.floatneg12)
  (coro g (params) (ret string) (yield string) (effects alloc)
    (yield "x")
    (return "y"))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "Copy scalar")

    expect_reject("unsupported_local_string", '''(anl 1 (module smoke.floatneg13)
  (coro g (params) (ret f32) (yield f32) (effects alloc)
    (let s "hello")
    (yield (const f32 0.0))
    (return (const f32 1.0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro local type must be a Copy scalar")

    expect_reject("unsupported_param_aggregate", '''(anl 1 (module smoke.floatneg14)
  (type struct point (field x i64))
  (coro g (params (p point)) (ret f32) (yield f32) (effects alloc)
    (return (const f32 0.0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "Copy scalar")

    expect_reject("unsupported_ret_pointer", '''(anl 1 (module smoke.floatneg15)
  (coro g (params) (ret (ptr u8)) (yield (ptr u8)) (effects alloc)
    (return (ptr.null u8)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "Copy scalar")

    expect_reject("unsupported_local_pointer", '''(anl 1 (module smoke.floatneg16)
  (coro g (params) (ret f32) (yield f32) (effects alloc)
    (let p (ptr.null u8))
    (yield (const f32 0.0))
    (return (const f32 1.0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro local type must be a Copy scalar")

    expect_reject("unsupported_local_aggregate", '''(anl 1 (module smoke.floatneg17)
  (type struct pairv (field a u32) (field b u32))
  (coro g (params) (ret f32) (yield f32) (effects alloc)
    (let p (make pairv (field a (const u32 1)) (field b (const u32 2))))
    (yield (const f32 0.0))
    (return (const f32 1.0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro local type must be a Copy scalar")

    expect_reject("unsupported_local_ref", '''(anl 1 (module smoke.floatneg18)
  (coro g (params) (ret f32) (yield f32) (effects alloc)
    (let r (borrow.shared region (const u8 1)))
    (yield (const f32 0.0))
    (return (const f32 1.0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro local type must be a Copy scalar")

    expect_reject("match_float_scrutinee", '''(anl 1 (module smoke.floatneg19)
  (coro g (params (x f32)) (ret f32) (yield f32) (effects alloc)
    (match x
      _ (do (yield x)))
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "bool and integer scrutinees")

    expect_reject("for_var_f32", '''(anl 1 (module smoke.floatneg20)
  (coro g (params) (ret f32) (yield f32) (effects alloc)
    (for i (const f32 0.0) (const f32 2.0) (do (yield i)))
    (return (const f32 0.0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "u32 or u64")


def main():
    try:
        test_docs_sync()
        test_float_roundtrip()
        test_branch_locals()
        test_slot_layout_and_api()
        test_imported_float_coro()
        test_llvm_layout_and_types()
        test_negative_cases()
        print(f"CORO FLOAT SMOKE OK: {POSITIVE} positive, {BOUNDARY} boundary, "
              f"{NEGATIVE} negative, {SANITIZED} sanitized checks")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
