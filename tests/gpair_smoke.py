#!/usr/bin/env python3
"""Verify std.gpair generic Pair<T, U> module on interpreter and native backends."""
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
module_text = (ANLS / "gpair.anl").read_text()
for forbidden in ("unsafe", "ptr."):
    if forbidden in module_text:
        fail(f"gpair.anl contains forbidden token {forbidden!r}")
print("gpair.anl source check: no unsafe/ptr.* tokens")

# ---------------------------------------------------------------------------
# Copy payload checks: one function per element type (locals are immutable
# single-assignment, so each check gets its own function scope).
# ---------------------------------------------------------------------------
expected_lines = ["copy"]
numeric_checks = []
for label, ty, v1, v2 in [
    ("u8", "u8", 17, 200),
    ("u32", "u32", 3000000000, 4000000000),
    ("u64", "u64", 9000000000000, 123456789),
]:
    expected_lines.extend([label, str(v1), str(v2), str(v2), str(v1)])
    numeric_checks.append(f'''
  (fn check_{label}
    (params) (ret unit) (effects io alloc abort)
    (println "{label}")
    (let p1 (call (inst pair_make {ty} {ty})
              (const {ty} {v1}) (const {ty} {v2})))
    (let a1 (call (inst pair_first {ty} {ty}) p1))
    (call assert_eq_u64 (cast wrap u64 a1) (const u64 {v1}))
    (call println_{ty} a1)
    (let p2 (call (inst pair_make {ty} {ty})
              (const {ty} {v1}) (const {ty} {v2})))
    (let b2 (call (inst pair_second {ty} {ty}) p2))
    (call assert_eq_u64 (cast wrap u64 b2) (const u64 {v2}))
    (call println_{ty} b2)
    (let p3 (call (inst pair_make {ty} {ty})
              (const {ty} {v1}) (const {ty} {v2})))
    (let q3 (call (inst pair_swap {ty} {ty}) p3))
    (let a3 (call (inst pair_first {ty} {ty}) q3))
    (call assert_eq_u64 (cast wrap u64 a3) (const u64 {v2}))
    (call println_{ty} a3)
    (let p4 (call (inst pair_make {ty} {ty})
              (const {ty} {v1}) (const {ty} {v2})))
    (let q4 (call (inst pair_swap {ty} {ty}) p4))
    (let b4 (call (inst pair_second {ty} {ty}) q4))
    (call assert_eq_u64 (cast wrap u64 b4) (const u64 {v1}))
    (call println_{ty} b4)
    (return (const unit)))''')
numeric_checks = "\n".join(numeric_checks)

expected_lines.extend(["bool", "true", "false", "false", "true"])
expected_lines.extend(["mixed", "42", "-3", "-3", "42"])
expected_lines.extend([
    "linear",
    "first", "11", "12",
    "second", "41", "42",
    "swap", "61", "62", "51", "52",
    "opt_first", "81",
    "opt_second", "93", "94",
    "opt_swap", "103", "101", "102",
    "gpair smoke ok",
])
expected = ("\n".join(expected_lines) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlgpair-"))
src = tmp / "gpair_smoke.anl"
src.write_text(f'''(anl 1 (module gp)
  (import "{ANLS}/gpair.anl"
    (only Pair pair_make pair_first pair_second pair_swap))
  (import "{ANLS}/gopt.anl"
    (only Option opt_none opt_some unwrap_or))
  (import "{ANLS}/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i32))
  (import "{ANLS}/io.anl"
    (only println_u8 println_u32 println_i32 println_u64 println_bool))

  (type struct Box2
    (field a u64)
    (field b u64))
{numeric_checks}

  (fn check_bool
    (params) (ret unit) (effects io alloc abort)
    (println "bool")
    (let p1 (call (inst pair_make bool bool)
              (const bool true) (const bool false)))
    (let a1 (call (inst pair_first bool bool) p1))
    (call assert_true a1)
    (call println_bool a1)
    (let p2 (call (inst pair_make bool bool)
              (const bool true) (const bool false)))
    (let b2 (call (inst pair_second bool bool) p2))
    (call assert_false b2)
    (call println_bool b2)
    (let p3 (call (inst pair_make bool bool)
              (const bool true) (const bool false)))
    (let q3 (call (inst pair_swap bool bool) p3))
    (let a3 (call (inst pair_first bool bool) q3))
    (call assert_false a3)
    (call println_bool a3)
    (let p4 (call (inst pair_make bool bool)
              (const bool true) (const bool false)))
    (let q4 (call (inst pair_swap bool bool) p4))
    (let b4 (call (inst pair_second bool bool) q4))
    (call assert_true b4)
    (call println_bool b4)
    (return (const unit)))

  (fn check_mixed
    (params) (ret unit) (effects io alloc abort)
    (println "mixed")
    (let p1 (call (inst pair_make u64 i32)
              (const u64 42) (const i32 -3)))
    (let a1 (call (inst pair_first u64 i32) p1))
    (call assert_eq_u64 a1 (const u64 42))
    (call println_u64 a1)
    (let p2 (call (inst pair_make u64 i32)
              (const u64 42) (const i32 -3)))
    (let b2 (call (inst pair_second u64 i32) p2))
    (call assert_eq_i32 b2 (const i32 -3))
    (call println_i32 b2)
    (let p3 (call (inst pair_make u64 i32)
              (const u64 42) (const i32 -3)))
    (let q3 (call (inst pair_swap u64 i32) p3))
    (let a3 (call (inst pair_first i32 u64) q3))
    (call assert_eq_i32 a3 (const i32 -3))
    (call println_i32 a3)
    (let p4 (call (inst pair_make u64 i32)
              (const u64 42) (const i32 -3)))
    (let q4 (call (inst pair_swap u64 i32) p4))
    (let b4 (call (inst pair_second i32 u64) q4))
    (call assert_eq_u64 b4 (const u64 42))
    (call println_u64 b4)
    (return (const unit)))

  (fn check_linear_first
    (params) (ret unit) (effects io alloc abort)
    (println "first")
    (let d1 (make Box2 (field a (const u64 11)) (field b (const u64 12))))
    (let d2 (make Box2 (field a (const u64 21)) (field b (const u64 22))))
    (let p (call (inst pair_make Box2 Box2) d1 d2))
    (let got (call (inst pair_first Box2 Box2) p))
    (let ga (get got a))
    (let gb (get got b))
    (drop got)
    (call assert_eq_u64 ga (const u64 11))
    (call assert_eq_u64 gb (const u64 12))
    (call println_u64 ga)
    (call println_u64 gb)
    (return (const unit)))

  (fn check_linear_second
    (params) (ret unit) (effects io alloc abort)
    (println "second")
    (let d1 (make Box2 (field a (const u64 31)) (field b (const u64 32))))
    (let d2 (make Box2 (field a (const u64 41)) (field b (const u64 42))))
    (let p (call (inst pair_make Box2 Box2) d1 d2))
    (let got (call (inst pair_second Box2 Box2) p))
    (let ga (get got a))
    (let gb (get got b))
    (drop got)
    (call assert_eq_u64 ga (const u64 41))
    (call assert_eq_u64 gb (const u64 42))
    (call println_u64 ga)
    (call println_u64 gb)
    (return (const unit)))

  (fn check_linear_swap
    (params) (ret unit) (effects io alloc abort)
    (println "swap")
    (let d1 (make Box2 (field a (const u64 51)) (field b (const u64 52))))
    (let d2 (make Box2 (field a (const u64 61)) (field b (const u64 62))))
    (let p (call (inst pair_make Box2 Box2) d1 d2))
    (let q (call (inst pair_swap Box2 Box2) p))
    (let qf (get q first))
    (let qs (get q second))
    (drop q)
    (let fa (get qf a))
    (let fb (get qf b))
    (let sa (get qs a))
    (let sb (get qs b))
    (drop qf)
    (drop qs)
    (call assert_eq_u64 fa (const u64 61))
    (call assert_eq_u64 fb (const u64 62))
    (call assert_eq_u64 sa (const u64 51))
    (call assert_eq_u64 sb (const u64 52))
    (call println_u64 fa)
    (call println_u64 fb)
    (call println_u64 sa)
    (call println_u64 sb)
    (return (const unit)))

  (fn check_opt_first
    (params) (ret unit) (effects io alloc abort)
    (println "opt_first")
    (let o (call (inst opt_some u64) (const u64 81)))
    (let n (call (inst opt_none Box2)))
    (let p (call (inst pair_make (Option u64) (Option Box2)) o n))
    (let got (call (inst pair_first (Option u64) (Option Box2)) p))
    (let v (call (inst unwrap_or u64) got (const u64 0)))
    (call assert_eq_u64 v (const u64 81))
    (call println_u64 v)
    (return (const unit)))

  (fn check_opt_second
    (params) (ret unit) (effects io alloc abort)
    (println "opt_second")
    (let d1 (make Box2 (field a (const u64 91)) (field b (const u64 92))))
    (let d2 (make Box2 (field a (const u64 93)) (field b (const u64 94))))
    (let o (call (inst opt_some Box2) d2))
    (let p (call (inst pair_make Box2 (Option Box2)) d1 o))
    (let got (call (inst pair_second Box2 (Option Box2)) p))
    (let fb (make Box2 (field a (const u64 7)) (field b (const u64 8))))
    (let v (call (inst unwrap_or Box2) got fb))
    (let va (get v a))
    (let vb (get v b))
    (drop v)
    (call assert_eq_u64 va (const u64 93))
    (call assert_eq_u64 vb (const u64 94))
    (call println_u64 va)
    (call println_u64 vb)
    (return (const unit)))

  (fn check_opt_swap
    (params) (ret unit) (effects io alloc abort)
    (println "opt_swap")
    (let d1 (make Box2 (field a (const u64 101)) (field b (const u64 102))))
    (let o (call (inst opt_some Box2) d1))
    (let p (call (inst pair_make (Option Box2) u64) o (const u64 103)))
    (let q (call (inst pair_swap (Option Box2) u64) p))
    (let qf (get q first))
    (let qs (get q second))
    (drop q)
    (let fb (make Box2 (field a (const u64 7)) (field b (const u64 8))))
    (let v (call (inst unwrap_or Box2) qs fb))
    (let va (get v a))
    (let vb (get v b))
    (drop v)
    (call assert_eq_u64 qf (const u64 103))
    (call assert_eq_u64 va (const u64 101))
    (call assert_eq_u64 vb (const u64 102))
    (call println_u64 qf)
    (call println_u64 va)
    (call println_u64 vb)
    (return (const unit)))

  (fn main
    (params) (ret u32) (effects io alloc abort)
    (println "copy")
    (call check_u8)
    (call check_u32)
    (call check_u64)
    (call check_bool)
    (call check_mixed)
    (println "linear")
    (call check_linear_first)
    (call check_linear_second)
    (call check_linear_swap)
    (call check_opt_first)
    (call check_opt_second)
    (call check_opt_swap)
    (println "gpair smoke ok")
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
exe = tmp / "gpair_smoke"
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
lib_src = cross / "gpair_lib.anl"
lib_src.write_text(f'''(anl 1
  (module gpair_cross_lib)
  (import "{ANLS}/gpair.anl"
    (only Pair pair_make pair_first pair_second pair_swap))
  (fn roundtrip_u64
    (params (x u64)) (ret u64) (effects)
    (let p (call (inst pair_make u64 u32) x (const u32 9)))
    (let s (call (inst pair_swap u64 u32) p))
    (return (call (inst pair_second u32 u64) s)))
  (fn first_u32
    (params (x u32)) (ret u32) (effects)
    (let p (call (inst pair_make u32 u64) x (const u64 11)))
    (return (call (inst pair_first u32 u64) p))))
''')
lib_anh = cross / "gpair_lib.anh"
lib_anh2 = cross / "gpair_lib2.anh"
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
    "(type struct std__gpair__Pair (type-params (T U))",
    "(field first T) (field second U)",
    "(fn std__gpair__pair_make (type-params (T U))",
    "(fn std__gpair__pair_first (type-params (T U))",
    "(fn std__gpair__pair_second (type-params (T U))",
    "(fn std__gpair__pair_swap (type-params (T U))",
]
for needle in anh_needles:
    if needle not in anh_text:
        fail(f"cross-module .anh missing {needle!r}", anh_text)
print(f"cross-module .anh sha256={sha256(lib_anh.read_bytes())}")
for needle in anh_needles:
    print(f"  anh templates contains: {needle}")
rchk = run("anh", "--check", lib_anh, lib_src)
if (rchk.returncode != 0 or rchk.stderr or
        b"anh check ok: gpair_cross_lib" not in rchk.stdout):
    fail("anh --check failed", rchk.stdout, rchk.stderr)
print("anh --check:", rchk.stdout.decode("utf-8").strip())

cross_src = cross / "gpair_cross_main.anl"
cross_src.write_text(f'''(anl 1
  (module gpair_cross_main)
  (import "{lib_src}" (only roundtrip_u64 first_u32))
  (import "{ANLS}/gpair.anl"
    (only Pair pair_make pair_first pair_second pair_swap))
  (import "{ANLS}/io.anl" (only println_u64))
  (import "{ANLS}/testing.anl" (only assert_eq_u64))
  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call println_u64 (call roundtrip_u64 (const u64 456)))
    (call println_u64 (cast wrap u64 (call first_u32 (const u32 12))))
    (let p (call (inst pair_make u64 u32)
              (const u64 321) (const u32 12)))
    (let q (call (inst pair_swap u64 u32) p))
    (let h (call (inst pair_first u32 u64) q))
    (call assert_eq_u64 (cast wrap u64 h) (const u64 12))
    (call println_u64 (cast wrap u64 h))
    (let p2 (call (inst pair_make u64 u32)
               (const u64 654) (const u32 76)))
    (let f (call (inst pair_first u64 u32) p2))
    (call assert_eq_u64 f (const u64 654))
    (call println_u64 f)
    (return (const u32 0))))
''')
cross_expected = b"456\n12\n12\n654\n"
rc = run("check", cross_src)
if (rc.returncode != 0 or rc.stderr or
        b"check ok: gpair_cross_main" not in rc.stdout):
    fail("cross check failed", rc.stdout, rc.stderr)
print("cross check:", rc.stdout.decode("utf-8").strip())
rr = run("run", cross_src)
if rr.returncode != 0 or rr.stderr:
    fail("cross interpreter failed", f"rc={rr.returncode}", rr.stderr)
cross_interp_lines = split_interp(rr.stdout, cross_expected)
if cross_interp_lines is None:
    fail("cross interpreter stdout mismatch",
         f"expected: {cross_expected!r}", f"got: {rr.stdout!r}")
cross_exe = cross / "gpair_cross_main"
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

# Negative probes: mismatched pair type, missing inst type argument, omitted inst.
bad1 = tmp / "gpair_bad_mismatch.anl"
bad1.write_text(f'''(anl 1 (module gpair_bad_mismatch)
  (import "{ANLS}/gpair.anl" (only Pair pair_make pair_first))
  (fn main (params) (ret u32) (effects)
    (let p (call (inst pair_make u64 u64)
              (const u64 1) (const u64 2)))
    (let v (call (inst pair_first u64 i32) p))
    (drop v)
    (return (const u32 0))))
''')
rbad1 = run("check", bad1)
bad1_err = rbad1.stderr.decode("utf-8", "replace")
if rbad1.returncode != 1:
    fail("mismatched pair type: expected rc=1", f"rc={rbad1.returncode}",
         bad1_err)
for needle in ("E_TYPE_INVALID", "call argument type mismatch"):
    if needle not in bad1_err:
        fail(f"mismatched pair type: missing {needle!r}", bad1_err)
print("pair_first mismatched pair:", f"rc={rbad1.returncode}",
      bad1_err.strip().splitlines()[0])

bad2 = tmp / "gpair_bad_inst_arity.anl"
bad2.write_text(f'''(anl 1 (module gpair_bad_inst_arity)
  (import "{ANLS}/gpair.anl" (only Pair pair_make))
  (fn main (params) (ret u32) (effects)
    (let p (call (inst pair_make u64) (const u64 7) (const u64 8)))
    (drop p)
    (return (const u32 0))))
''')
rbad2 = run("check", bad2)
bad2_err = rbad2.stderr.decode("utf-8", "replace")
if rbad2.returncode != 1:
    fail("wrong inst arity: expected rc=1", f"rc={rbad2.returncode}",
         bad2_err)
for needle in ("E_TYPE_MISMATCH", "expects 2 type arguments, got 1"):
    if needle not in bad2_err:
        fail(f"wrong inst arity: missing {needle!r}", bad2_err)
print("pair_make wrong inst arity:", f"rc={rbad2.returncode}",
      bad2_err.strip().splitlines()[0])

bad3 = tmp / "gpair_bad_omitted_inst.anl"
bad3.write_text(f'''(anl 1 (module gpair_bad_omitted_inst)
  (import "{ANLS}/gpair.anl" (only Pair pair_make))
  (fn main (params) (ret u32) (effects)
    (let p (call pair_make (const u64 7) (const u64 8)))
    (drop p)
    (return (const u32 0))))
''')
rbad3 = run("check", bad3)
bad3_err = rbad3.stderr.decode("utf-8", "replace")
if rbad3.returncode != 1:
    fail("omitted inst: expected rc=1", f"rc={rbad3.returncode}", bad3_err)
for needle in ("E_TYPE_INVALID", "has type parameters; use (call (inst"):
    if needle not in bad3_err:
        fail(f"omitted inst: missing {needle!r}", bad3_err)
print("pair_make omitted inst:", f"rc={rbad3.returncode}",
      bad3_err.strip().splitlines()[0])

print("gpair smoke ok")
