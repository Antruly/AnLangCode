#!/usr/bin/env python3
"""Verify std.gres generic Res<T, E> module on interpreter and native backends."""
import hashlib
import os
import re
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


def run(*args, cwd=ROOT, env=None):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(cwd),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=env)


def asan_env():
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def split_interp(stdout, expected):
    if stdout == expected + b"0\n":
        return stdout.splitlines()[:-1]
    if stdout == expected:
        return stdout.splitlines()
    return None


ANLS = ROOT / "anlang" / "lib" / "std"
module_text = (ANLS / "gres.anl").read_text()
for forbidden in ("unsafe", "ptr."):
    if forbidden in module_text:
        fail(f"gres.anl contains forbidden token {forbidden!r}")
print("gres.anl source check: no unsafe/ptr.* tokens")

# ---------------------------------------------------------------------------
# Copy payload checks: one function per payload type (locals are immutable
# single-assignment, so each check gets its own function scope).
# ---------------------------------------------------------------------------
expected_lines = ["copy"]
numeric_checks = []
for label, ty, val, fb, errval, errfb in [
    ("u8", "u8", 17, 200, 23, 201),
    ("u32", "u32", 3000000000, 4000000000, 3000000001, 4000000001),
    ("u64", "u64", 9000000000000, 123456789, 9000000000001, 123456790),
]:
    expected_lines.extend([
        label,
        "true", "false", str(val), str(errfb),
        "false", "true", str(fb), str(errval),
        "true", "false", str(val), str(fb),
        "true", "false", str(errval), str(errfb),
    ])
    p = f"(const {ty} {val})"
    f = f"(const {ty} {fb})"
    ev = f"(const {ty} {errval})"
    ef = f"(const {ty} {errfb})"
    numeric_checks.append(f'''
  (fn check_{label}
    (params) (ret unit) (effects io alloc abort)
    (println "{label}")
    (let ok1 (call (inst res_ok {ty} {ty}) {p}))
    (call assert_true (call (inst is_ok {ty} {ty}) ok1))
    (call println_bool (call (inst is_ok {ty} {ty})
      (call (inst res_ok {ty} {ty}) {p})))
    (call assert_false (call (inst is_err {ty} {ty})
      (call (inst res_ok {ty} {ty}) {p})))
    (call println_bool (call (inst is_err {ty} {ty})
      (call (inst res_ok {ty} {ty}) {p})))
    (let ok2 (call (inst res_ok {ty} {ty}) {p}))
    (let uo (call (inst unwrap_or {ty} {ty}) ok2 {f}))
    (call assert_eq_u64 (cast wrap u64 uo) (const u64 {val}))
    (call println_{ty} uo)
    (let ok3 (call (inst res_ok {ty} {ty}) {p}))
    (let ueo (call (inst unwrap_err_or {ty} {ty}) ok3 {ef}))
    (call assert_eq_u64 (cast wrap u64 ueo) (const u64 {errfb}))
    (call println_{ty} ueo)
    (call assert_false (call (inst is_ok {ty} {ty})
      (call (inst res_err {ty} {ty}) {ev})))
    (call println_bool (call (inst is_ok {ty} {ty})
      (call (inst res_err {ty} {ty}) {ev})))
    (call assert_true (call (inst is_err {ty} {ty})
      (call (inst res_err {ty} {ty}) {ev})))
    (call println_bool (call (inst is_err {ty} {ty})
      (call (inst res_err {ty} {ty}) {ev})))
    (let er1 (call (inst res_err {ty} {ty}) {ev}))
    (let uo2 (call (inst unwrap_or {ty} {ty}) er1 {f}))
    (call assert_eq_u64 (cast wrap u64 uo2) (const u64 {fb}))
    (call println_{ty} uo2)
    (let er2 (call (inst res_err {ty} {ty}) {ev}))
    (let ueo2 (call (inst unwrap_err_or {ty} {ty}) er2 {ef}))
    (call assert_eq_u64 (cast wrap u64 ueo2) (const u64 {errval}))
    (call println_{ty} ueo2)
    (let sw1 (call (inst res_swap {ty} {ty})
              (call (inst res_ok {ty} {ty}) {p})))
    (call assert_true (call (inst is_err {ty} {ty}) sw1))
    (call println_bool (call (inst is_err {ty} {ty})
      (call (inst res_swap {ty} {ty})
        (call (inst res_ok {ty} {ty}) {p}))))
    (let sw2 (call (inst res_swap {ty} {ty})
              (call (inst res_ok {ty} {ty}) {p})))
    (call assert_false (call (inst is_ok {ty} {ty}) sw2))
    (call println_bool (call (inst is_ok {ty} {ty})
      (call (inst res_swap {ty} {ty})
        (call (inst res_ok {ty} {ty}) {p}))))
    (let sw3 (call (inst res_swap {ty} {ty})
              (call (inst res_ok {ty} {ty}) {p})))
    (let sv1 (call (inst unwrap_err_or {ty} {ty}) sw3 {ef}))
    (call assert_eq_u64 (cast wrap u64 sv1) (const u64 {val}))
    (call println_{ty} sv1)
    (let sw4 (call (inst res_swap {ty} {ty})
              (call (inst res_ok {ty} {ty}) {p})))
    (let sv2 (call (inst unwrap_or {ty} {ty}) sw4 {f}))
    (call assert_eq_u64 (cast wrap u64 sv2) (const u64 {fb}))
    (call println_{ty} sv2)
    (let se1 (call (inst res_swap {ty} {ty})
              (call (inst res_err {ty} {ty}) {ev})))
    (call assert_true (call (inst is_ok {ty} {ty}) se1))
    (call println_bool (call (inst is_ok {ty} {ty})
      (call (inst res_swap {ty} {ty})
        (call (inst res_err {ty} {ty}) {ev}))))
    (let se2 (call (inst res_swap {ty} {ty})
              (call (inst res_err {ty} {ty}) {ev})))
    (call assert_false (call (inst is_err {ty} {ty}) se2))
    (call println_bool (call (inst is_err {ty} {ty})
      (call (inst res_swap {ty} {ty})
        (call (inst res_err {ty} {ty}) {ev}))))
    (let se3 (call (inst res_swap {ty} {ty})
              (call (inst res_err {ty} {ty}) {ev})))
    (let ev1 (call (inst unwrap_or {ty} {ty}) se3 {f}))
    (call assert_eq_u64 (cast wrap u64 ev1) (const u64 {errval}))
    (call println_{ty} ev1)
    (let se4 (call (inst res_swap {ty} {ty})
              (call (inst res_err {ty} {ty}) {ev})))
    (let ev2 (call (inst unwrap_err_or {ty} {ty}) se4 {ef}))
    (call assert_eq_u64 (cast wrap u64 ev2) (const u64 {errfb}))
    (call println_{ty} ev2)
    (return (const unit)))''')
numeric_checks = "\n".join(numeric_checks)

expected_lines.extend([
    "mixed",
    "true", "42", "-7",
    "true", "99", "-3",
    "true", "9", "77",
    "true", "6", "1000",
    "true", "42",
    "true", "-3",
])
expected_lines.extend([
    "linear",
    "linear_t",
    "true", "11", "12", "21", "22",
    "linear_e",
    "true", "31", "32", "41", "42",
    "linear_swap",
    "true", "51", "52", "true", "61", "62",
    "linear_mixed",
    "71", "72", "75", "76", "81", "82",
    "gres smoke ok",
])
expected = ("\n".join(expected_lines) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlgres-"))
src = tmp / "gres_smoke.anl"
src.write_text(f'''(anl 1 (module gr)
  (import "{ANLS}/gres.anl"
    (only Res res_ok res_err is_ok is_err unwrap_or unwrap_err_or res_swap))
  (import "{ANLS}/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i32))
  (import "{ANLS}/io.anl"
    (only println_u8 println_u32 println_i32 println_u64 println_bool))

  (type struct Box2
    (field a u64)
    (field b u64))
{numeric_checks}

  (fn check_mixed
    (params) (ret unit) (effects io alloc abort)
    (println "mixed")
    (let r1 (call (inst res_ok u64 i32) (const u64 42)))
    (call assert_true (call (inst is_ok u64 i32) r1))
    (call println_bool (call (inst is_ok u64 i32)
      (call (inst res_ok u64 i32) (const u64 42))))
    (let r1b (call (inst res_ok u64 i32) (const u64 42)))
    (let v1 (call (inst unwrap_or u64 i32) r1b (const u64 99)))
    (call assert_eq_u64 v1 (const u64 42))
    (call println_u64 v1)
    (let r1c (call (inst res_ok u64 i32) (const u64 42)))
    (let e1 (call (inst unwrap_err_or u64 i32) r1c (const i32 -7)))
    (call assert_eq_i32 e1 (const i32 -7))
    (call println_i32 e1)
    (let r2 (call (inst res_err u64 i32) (const i32 -3)))
    (call assert_true (call (inst is_err u64 i32) r2))
    (call println_bool (call (inst is_err u64 i32)
      (call (inst res_err u64 i32) (const i32 -3))))
    (let r2b (call (inst res_err u64 i32) (const i32 -3)))
    (let v2 (call (inst unwrap_or u64 i32) r2b (const u64 99)))
    (call assert_eq_u64 v2 (const u64 99))
    (call println_u64 v2)
    (let r2c (call (inst res_err u64 i32) (const i32 -3)))
    (let e2 (call (inst unwrap_err_or u64 i32) r2c (const i32 -7)))
    (call assert_eq_i32 e2 (const i32 -3))
    (call println_i32 e2)
    (let r3 (call (inst res_err u8 u64) (const u64 77)))
    (call assert_true (call (inst is_err u8 u64) r3))
    (call println_bool (call (inst is_err u8 u64)
      (call (inst res_err u8 u64) (const u64 77))))
    (let r3b (call (inst res_err u8 u64) (const u64 77)))
    (let v3 (call (inst unwrap_or u8 u64) r3b (const u8 9)))
    (call assert_eq_u64 (cast wrap u64 v3) (const u64 9))
    (call println_u8 v3)
    (let r3c (call (inst res_err u8 u64) (const u64 77)))
    (let e3 (call (inst unwrap_err_or u8 u64) r3c (const u64 1000)))
    (call assert_eq_u64 e3 (const u64 77))
    (call println_u64 e3)
    (let r4 (call (inst res_ok u8 u64) (const u8 6)))
    (call assert_true (call (inst is_ok u8 u64) r4))
    (call println_bool (call (inst is_ok u8 u64)
      (call (inst res_ok u8 u64) (const u8 6))))
    (let r4b (call (inst res_ok u8 u64) (const u8 6)))
    (let v4 (call (inst unwrap_or u8 u64) r4b (const u8 9)))
    (call assert_eq_u64 (cast wrap u64 v4) (const u64 6))
    (call println_u8 v4)
    (let r4c (call (inst res_ok u8 u64) (const u8 6)))
    (let e4 (call (inst unwrap_err_or u8 u64) r4c (const u64 1000)))
    (call assert_eq_u64 e4 (const u64 1000))
    (call println_u64 e4)
    (let s1 (call (inst res_swap u64 i32)
              (call (inst res_ok u64 i32) (const u64 42))))
    (call assert_true (call (inst is_err i32 u64) s1))
    (call println_bool (call (inst is_err i32 u64)
      (call (inst res_swap u64 i32)
        (call (inst res_ok u64 i32) (const u64 42)))))
    (let s1b (call (inst res_swap u64 i32)
               (call (inst res_ok u64 i32) (const u64 42))))
    (let sv1 (call (inst unwrap_err_or i32 u64) s1b (const u64 0)))
    (call assert_eq_u64 sv1 (const u64 42))
    (call println_u64 sv1)
    (let s2 (call (inst res_swap u64 i32)
              (call (inst res_err u64 i32) (const i32 -3))))
    (call assert_true (call (inst is_ok i32 u64) s2))
    (call println_bool (call (inst is_ok i32 u64)
      (call (inst res_swap u64 i32)
        (call (inst res_err u64 i32) (const i32 -3)))))
    (let s2b (call (inst res_swap u64 i32)
               (call (inst res_err u64 i32) (const i32 -3))))
    (let sv2 (call (inst unwrap_or i32 u64) s2b (const i32 0)))
    (call assert_eq_i32 sv2 (const i32 -3))
    (call println_i32 sv2)
    (return (const unit)))

  (fn check_linear_t
    (params) (ret unit) (effects io alloc abort)
    (println "linear_t")
    (let d1 (make Box2 (field a (const u64 11)) (field b (const u64 12))))
    (let r (call (inst res_ok Box2 Box2) d1))
    (call assert_true (call (inst is_ok Box2 Box2) r))
    (call println_bool (call (inst is_ok Box2 Box2)
      (call (inst res_ok Box2 Box2)
        (make Box2 (field a (const u64 11)) (field b (const u64 12))))))
    (let d2 (make Box2 (field a (const u64 11)) (field b (const u64 12))))
    (let fb (make Box2 (field a (const u64 21)) (field b (const u64 22))))
    (let r2 (call (inst res_ok Box2 Box2) d2))
    (let got (call (inst unwrap_or Box2 Box2) r2 fb))
    (let ga (get got a))
    (let gb (get got b))
    (drop got)
    (call assert_eq_u64 ga (const u64 11))
    (call assert_eq_u64 gb (const u64 12))
    (call println_u64 ga)
    (call println_u64 gb)
    (let d3 (make Box2 (field a (const u64 11)) (field b (const u64 12))))
    (let fb2 (make Box2 (field a (const u64 21)) (field b (const u64 22))))
    (let r3 (call (inst res_ok Box2 Box2) d3))
    (let got2 (call (inst unwrap_err_or Box2 Box2) r3 fb2))
    (let ga2 (get got2 a))
    (let gb2 (get got2 b))
    (drop got2)
    (call assert_eq_u64 ga2 (const u64 21))
    (call assert_eq_u64 gb2 (const u64 22))
    (call println_u64 ga2)
    (call println_u64 gb2)
    (return (const unit)))

  (fn check_linear_e
    (params) (ret unit) (effects io alloc abort)
    (println "linear_e")
    (let d1 (make Box2 (field a (const u64 31)) (field b (const u64 32))))
    (let r (call (inst res_err Box2 Box2) d1))
    (call assert_true (call (inst is_err Box2 Box2) r))
    (call println_bool (call (inst is_err Box2 Box2)
      (call (inst res_err Box2 Box2)
        (make Box2 (field a (const u64 31)) (field b (const u64 32))))))
    (let d2 (make Box2 (field a (const u64 31)) (field b (const u64 32))))
    (let fb (make Box2 (field a (const u64 41)) (field b (const u64 42))))
    (let r2 (call (inst res_err Box2 Box2) d2))
    (let got (call (inst unwrap_err_or Box2 Box2) r2 fb))
    (let ga (get got a))
    (let gb (get got b))
    (drop got)
    (call assert_eq_u64 ga (const u64 31))
    (call assert_eq_u64 gb (const u64 32))
    (call println_u64 ga)
    (call println_u64 gb)
    (let d3 (make Box2 (field a (const u64 31)) (field b (const u64 32))))
    (let fb2 (make Box2 (field a (const u64 41)) (field b (const u64 42))))
    (let r3 (call (inst res_err Box2 Box2) d3))
    (let got2 (call (inst unwrap_or Box2 Box2) r3 fb2))
    (let ga2 (get got2 a))
    (let gb2 (get got2 b))
    (drop got2)
    (call assert_eq_u64 ga2 (const u64 41))
    (call assert_eq_u64 gb2 (const u64 42))
    (call println_u64 ga2)
    (call println_u64 gb2)
    (return (const unit)))

  (fn check_linear_swap
    (params) (ret unit) (effects io alloc abort)
    (println "linear_swap")
    (let s1 (call (inst res_swap Box2 Box2)
              (call (inst res_ok Box2 Box2)
                (make Box2 (field a (const u64 51)) (field b (const u64 52))))))
    (call assert_true (call (inst is_err Box2 Box2) s1))
    (call println_bool (call (inst is_err Box2 Box2)
      (call (inst res_swap Box2 Box2)
        (call (inst res_ok Box2 Box2)
          (make Box2 (field a (const u64 51)) (field b (const u64 52)))))))
    (let s1b (call (inst res_swap Box2 Box2)
               (call (inst res_ok Box2 Box2)
                 (make Box2 (field a (const u64 51)) (field b (const u64 52))))))
    (let fb1 (make Box2 (field a (const u64 91)) (field b (const u64 92))))
    (let got1 (call (inst unwrap_err_or Box2 Box2) s1b fb1))
    (let ga1 (get got1 a))
    (let gb1 (get got1 b))
    (drop got1)
    (call assert_eq_u64 ga1 (const u64 51))
    (call assert_eq_u64 gb1 (const u64 52))
    (call println_u64 ga1)
    (call println_u64 gb1)
    (let s2 (call (inst res_swap Box2 Box2)
              (call (inst res_err Box2 Box2)
                (make Box2 (field a (const u64 61)) (field b (const u64 62))))))
    (call assert_true (call (inst is_ok Box2 Box2) s2))
    (call println_bool (call (inst is_ok Box2 Box2)
      (call (inst res_swap Box2 Box2)
        (call (inst res_err Box2 Box2)
          (make Box2 (field a (const u64 61)) (field b (const u64 62)))))))
    (let s2b (call (inst res_swap Box2 Box2)
               (call (inst res_err Box2 Box2)
                 (make Box2 (field a (const u64 61)) (field b (const u64 62))))))
    (let fb2 (make Box2 (field a (const u64 93)) (field b (const u64 94))))
    (let got2 (call (inst unwrap_or Box2 Box2) s2b fb2))
    (let ga2 (get got2 a))
    (let gb2 (get got2 b))
    (drop got2)
    (call assert_eq_u64 ga2 (const u64 61))
    (call assert_eq_u64 gb2 (const u64 62))
    (call println_u64 ga2)
    (call println_u64 gb2)
    (return (const unit)))

  (fn check_linear_mixed
    (params) (ret unit) (effects io alloc abort)
    (println "linear_mixed")
    (let d1 (make Box2 (field a (const u64 71)) (field b (const u64 72))))
    (let fb1 (make Box2 (field a (const u64 73)) (field b (const u64 74))))
    (let r1 (call (inst res_ok Box2 u64) d1))
    (let got1 (call (inst unwrap_or Box2 u64) r1 fb1))
    (let ga1 (get got1 a))
    (let gb1 (get got1 b))
    (drop got1)
    (call assert_eq_u64 ga1 (const u64 71))
    (call assert_eq_u64 gb1 (const u64 72))
    (call println_u64 ga1)
    (call println_u64 gb1)
    (let d2 (make Box2 (field a (const u64 75)) (field b (const u64 76))))
    (let fb2 (make Box2 (field a (const u64 77)) (field b (const u64 78))))
    (let r2 (call (inst res_err u64 Box2) d2))
    (let got2 (call (inst unwrap_err_or u64 Box2) r2 fb2))
    (let ga2 (get got2 a))
    (let gb2 (get got2 b))
    (drop got2)
    (call assert_eq_u64 ga2 (const u64 75))
    (call assert_eq_u64 gb2 (const u64 76))
    (call println_u64 ga2)
    (call println_u64 gb2)
    (let r3 (call (inst res_ok Box2 u64)
              (make Box2 (field a (const u64 81)) (field b (const u64 82)))))
    (let sw (call (inst res_swap Box2 u64) r3))
    (let fb3 (make Box2 (field a (const u64 83)) (field b (const u64 84))))
    (let got3 (call (inst unwrap_err_or u64 Box2) sw fb3))
    (let ga3 (get got3 a))
    (let gb3 (get got3 b))
    (drop got3)
    (call assert_eq_u64 ga3 (const u64 81))
    (call assert_eq_u64 gb3 (const u64 82))
    (call println_u64 ga3)
    (call println_u64 gb3)
    (return (const unit)))

  (fn main
    (params) (ret u32) (effects io alloc abort)
    (println "copy")
    (call check_u8)
    (call check_u32)
    (call check_u64)
    (call check_mixed)
    (println "linear")
    (call check_linear_t)
    (call check_linear_e)
    (call check_linear_swap)
    (call check_linear_mixed)
    (println "gres smoke ok")
    (return (const u32 0))))
''')

# Interpreter.
ri = run("run", src)
if ri.returncode != 0:
    fail("interpreter failed", f"rc={ri.returncode}", ri.stderr)
if ri.stderr:
    fail("interpreter wrote diagnostics", ri.stderr)
interp_lines = split_interp(ri.stdout, expected)
if interp_lines is None:
    fail("interpreter stdout mismatch",
         f"expected: {expected!r}", f"got: {ri.stdout!r}")
print("interpreter stdout:")
sys.stdout.write(ri.stdout.decode("utf-8"))

# Native with ASan/LSan.
exe = tmp / "gres_smoke"
rb = run("build", src, "-o", exe)
if rb.returncode != 0 or rb.stderr:
    fail("native build failed", rb.stderr)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, env=asan_env())
if rn.returncode != 0:
    fail("native executable failed", f"rc={rn.returncode}", rn.stderr)
check_sanitizer("native", rn.stderr)
if rn.stderr:
    fail("native executable wrote stderr", rn.stderr)
if rn.stdout != expected:
    fail("native stdout mismatch",
         f"expected: {expected!r}", f"got: {rn.stdout!r}")
if interp_lines != rn.stdout.splitlines():
    fail("interpreter/native stdout lines differ",
         interp_lines, rn.stdout.splitlines())
print("native stdout:")
sys.stdout.write(rn.stdout.decode("utf-8"))
print("native ASan/LSan: clean")

# emit-llvm determinism and monomorphized symbols.
ll1 = run("emit-llvm", src)
ll2 = run("emit-llvm", src)
if ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0 or ll2.stderr:
    fail("emit-llvm failed", ll1.stderr, ll2.stderr)
if ll1.stdout != ll2.stdout:
    fail("emit-llvm is not deterministic")
h1 = sha256(ll1.stdout)
h2 = sha256(ll2.stdout)
if b"anl_mono_" not in ll1.stdout:
    fail("emit-llvm missing monomorphized instances")
for forbidden in (b"(type-params", b"(inst "):
    if forbidden in ll1.stdout:
        fail(f"emit-llvm leaked {forbidden!r}")
syms = sorted(set(m.decode() for m in
                  re.findall(rb"anl_mono_[A-Za-z0-9_]+", ll1.stdout)))
print(f"emit-llvm sha256 run1={h1} run2={h2} identical=yes")
print(f"emit-llvm anl_mono symbols ({len(syms)}):",
      ", ".join(syms[:10]))

# Non-generic hello control: deterministic IR, no mono symbols, same output.
hello = ROOT / "examples" / "hello" / "hello.anl"
hl1 = run("emit-llvm", hello)
hl2 = run("emit-llvm", hello)
if hl1.returncode != 0 or hl1.stderr or hl2.returncode != 0 or hl2.stderr:
    fail("hello emit-llvm failed", hl1.stderr, hl2.stderr)
if hl1.stdout != hl2.stdout:
    fail("hello emit-llvm is not deterministic")
if b"anl_mono_" in hl1.stdout:
    fail("non-generic hello IR unexpectedly has anl_mono_ symbols")
for forbidden in (b"(type-params", b"(inst "):
    if forbidden in hl1.stdout:
        fail(f"non-generic hello IR leaked {forbidden!r}")
hello_exe = tmp / "hello"
hbuild = run("build", hello, "-o", hello_exe)
if hbuild.returncode != 0 or hbuild.stderr:
    fail("hello native build failed", hbuild.stderr)
hres = subprocess.run([str(hello_exe)], cwd=str(ROOT),
                      stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                      env=asan_env())
if hres.returncode != 0 or hres.stderr or hres.stdout != b"Hello, World!\n":
    fail("non-generic hello regression",
         f"rc={hres.returncode}", hres.stdout, hres.stderr)
print("non-generic hello unchanged: Hello, World!")

# Cross-module use: anh templates + consuming program with explicit inst.
cross = tmp / "cross"
cross.mkdir()
lib_src = cross / "gres_lib.anl"
lib_src.write_text(f'''(anl 1
  (module gres_cross_lib)
  (import "{ANLS}/gres.anl"
    (only Res res_ok res_err is_ok is_err unwrap_or unwrap_err_or res_swap))
  (fn ok_roundtrip_u64
    (params (x u64)) (ret u64) (effects)
    (let r (call (inst res_ok u64 u32) x))
    (return (call (inst unwrap_or u64 u32) r (const u64 0))))
  (fn err_roundtrip_i32
    (params (x i32)) (ret i32) (effects)
    (let r (call (inst res_err u64 i32) x))
    (return (call (inst unwrap_err_or u64 i32) r (const i32 0))))
  (fn swap_ok_u64
    (params (x u64)) (ret u64) (effects)
    (let r (call (inst res_ok u64 i32) x))
    (let s (call (inst res_swap u64 i32) r))
    (return (call (inst unwrap_err_or i32 u64) s (const u64 0)))))
''')
lib_anh = cross / "gres_lib.anh"
lib_anh2 = cross / "gres_lib2.anh"
r1 = run("anh", lib_src, "-o", lib_anh)
r2 = run("anh", lib_src, "-o", lib_anh2)
if r1.returncode != 0 or r1.stderr or r2.returncode != 0 or r2.stderr:
    fail("anh generation failed", r1.stderr, r2.stderr)
if not lib_anh.exists() or not lib_anh2.exists():
    fail("anh did not write interface files")
if lib_anh.read_bytes() != lib_anh2.read_bytes():
    fail("anh output is not deterministic")
anh_text = lib_anh.read_text()
anh_needles = [
    "(templates",
    "(type enum std__gres__Res (type-params (T E))",
    "(variant ok (field value T))",
    "(variant err (field error E))",
    "(fn std__gres__res_ok (type-params (T E))",
    "(fn std__gres__res_err (type-params (T E))",
    "(fn std__gres__is_ok (type-params (T E))",
    "(fn std__gres__is_err (type-params (T E))",
    "(fn std__gres__unwrap_or (type-params (T E))",
    "(fn std__gres__unwrap_err_or (type-params (T E))",
    "(fn std__gres__res_swap (type-params (T E))",
]
for needle in anh_needles:
    if needle not in anh_text:
        fail(f"cross-module .anh missing {needle!r}", anh_text)
print(f"cross-module .anh sha256={sha256(lib_anh.read_bytes())}")
for needle in anh_needles:
    print(f"  anh templates contains: {needle}")
rchk = run("anh", "--check", lib_anh, lib_src)
if (rchk.returncode != 0 or rchk.stderr or
        b"anh check ok: gres_cross_lib" not in rchk.stdout):
    fail("anh --check failed", rchk.stdout, rchk.stderr)
print("anh --check:", rchk.stdout.decode("utf-8").strip())

cross_src = cross / "gres_cross_main.anl"
cross_src.write_text(f'''(anl 1
  (module gres_cross_main)
  (import "{lib_src}" (only ok_roundtrip_u64 err_roundtrip_i32 swap_ok_u64))
  (import "{ANLS}/gres.anl"
    (only Res res_ok res_err is_ok is_err unwrap_or unwrap_err_or res_swap))
  (import "{ANLS}/io.anl" (only println_u64 println_i32 println_bool))
  (import "{ANLS}/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i32))
  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call println_u64 (call ok_roundtrip_u64 (const u64 456)))
    (call println_i32 (call err_roundtrip_i32 (const i32 -17)))
    (call println_u64 (call swap_ok_u64 (const u64 789)))
    (let r (call (inst res_ok u64 i32) (const u64 321)))
    (call println_u64 (call (inst unwrap_or u64 i32) r (const u64 0)))
    (let e (call (inst res_err u64 i32) (const i32 -5)))
    (let v (call (inst unwrap_err_or u64 i32) e (const i32 0)))
    (call assert_eq_i32 v (const i32 -5))
    (call println_i32 v)
    (let s (call (inst res_swap u64 i32)
              (call (inst res_err u64 i32) (const i32 66))))
    (call assert_true (call (inst is_ok i32 u64) s))
    (call println_bool (call (inst is_ok i32 u64)
      (call (inst res_swap u64 i32)
        (call (inst res_err u64 i32) (const i32 66)))))
    (call assert_false (call (inst is_err i32 u64)
      (call (inst res_swap u64 i32)
        (call (inst res_err u64 i32) (const i32 66)))))
    (call println_bool (call (inst is_err i32 u64)
      (call (inst res_swap u64 i32)
        (call (inst res_err u64 i32) (const i32 66)))))
    (return (const u32 0))))
''')
cross_expected = b"456\n-17\n789\n321\n-5\ntrue\nfalse\n"
rc = run("check", cross_src)
if (rc.returncode != 0 or rc.stderr or
        b"check ok: gres_cross_main" not in rc.stdout):
    fail("cross check failed", rc.stdout, rc.stderr)
print("cross check:", rc.stdout.decode("utf-8").strip())
rr = run("run", cross_src)
if rr.returncode != 0 or rr.stderr:
    fail("cross interpreter failed", f"rc={rr.returncode}", rr.stderr)
cross_interp_lines = split_interp(rr.stdout, cross_expected)
if cross_interp_lines is None:
    fail("cross interpreter stdout mismatch",
         f"expected: {cross_expected!r}", f"got: {rr.stdout!r}")
cross_exe = cross / "gres_cross_main"
rb2 = run("build", cross_src, "-o", cross_exe)
if rb2.returncode != 0 or rb2.stderr:
    fail("cross native build failed", rb2.stderr)
print("cross build with matching .anh: ok")
rxn = subprocess.run([str(cross_exe)], cwd=str(ROOT),
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                     env=asan_env())
if rxn.returncode != 0:
    fail("cross native executable failed", f"rc={rxn.returncode}", rxn.stderr)
check_sanitizer("cross native", rxn.stderr)
if rxn.stderr:
    fail("cross native executable wrote stderr", rxn.stderr)
if rxn.stdout != cross_expected:
    fail("cross native stdout mismatch",
         f"expected: {cross_expected!r}", f"got: {rxn.stdout!r}")
if cross_interp_lines != rxn.stdout.splitlines():
    fail("cross interpreter/native stdout lines differ",
         cross_interp_lines, rxn.stdout.splitlines())
print("cross program stdout:")
sys.stdout.write(rxn.stdout.decode("utf-8"))

# Negative probes: wrong fallback type, wrong payload type, omitted inst.
bad1 = tmp / "gres_bad_fallback.anl"
bad1.write_text(f'''(anl 1 (module gres_bad_fallback)
  (import "{ANLS}/gres.anl" (only res_ok unwrap_or))
  (fn main (params) (ret u64) (effects)
    (let r (call (inst res_ok u64 u32) (const u64 7)))
    (return (call (inst unwrap_or u64 u32) r (const u32 8)))))
''')
rbad1 = run("check", bad1)
bad1_err = rbad1.stderr.decode("utf-8", "replace")
if rbad1.returncode != 1:
    fail("wrong fallback type: expected rc=1", f"rc={rbad1.returncode}",
         bad1_err)
for needle in ("E_TYPE_INVALID", "call argument type mismatch"):
    if needle not in bad1_err:
        fail(f"wrong fallback type: missing {needle!r}", bad1_err)
print("unwrap_or wrong fallback:", f"rc={rbad1.returncode}",
      bad1_err.strip().splitlines()[0])

bad2 = tmp / "gres_bad_payload.anl"
bad2.write_text(f'''(anl 1 (module gres_bad_payload)
  (import "{ANLS}/gres.anl" (only res_ok))
  (fn main (params) (ret u32) (effects)
    (let r (call (inst res_ok u64 u32) (const u32 7)))
    (drop r)
    (return (const u32 0))))
''')
rbad2 = run("check", bad2)
bad2_err = rbad2.stderr.decode("utf-8", "replace")
if rbad2.returncode != 1:
    fail("wrong payload type: expected rc=1", f"rc={rbad2.returncode}",
         bad2_err)
for needle in ("E_TYPE_INVALID", "call argument type mismatch"):
    if needle not in bad2_err:
        fail(f"wrong payload type: missing {needle!r}", bad2_err)
print("res_ok wrong payload:", f"rc={rbad2.returncode}",
      bad2_err.strip().splitlines()[0])

bad3 = tmp / "gres_bad_omitted_inst.anl"
bad3.write_text(f'''(anl 1 (module gres_bad_omitted_inst)
  (import "{ANLS}/gres.anl" (only res_ok))
  (fn main (params) (ret u32) (effects)
    (let r (call res_ok (const u64 7)))
    (drop r)
    (return (const u32 0))))
''')
rbad3 = run("check", bad3)
bad3_err = rbad3.stderr.decode("utf-8", "replace")
if rbad3.returncode != 1:
    fail("omitted inst: expected rc=1", f"rc={rbad3.returncode}", bad3_err)
for needle in ("E_TYPE_INVALID", "has type parameters; use (call (inst"):
    if needle not in bad3_err:
        fail(f"omitted inst: missing {needle!r}", bad3_err)
print("res_ok omitted inst:", f"rc={rbad3.returncode}",
      bad3_err.strip().splitlines()[0])

print("gres smoke ok")
