#!/usr/bin/env python3
"""Verify std.gopt generic Option<T> module on interpreter and native backends."""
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


def build_expected():
    lines = []
    for label, _ty, val, fb in [
        ("u8", "u8", 17, 200),
        ("u32", "u32", 3000000000, 4000000000),
        ("u64", "u64", 9000000000000, 123456789),
    ]:
        lines.extend([label, "true", "false", "true", "false",
                      str(val), str(fb)])
    lines.extend(["flatten", "true", "77", "true", "88", "true", "123"])
    lines.extend(["box2", "true", "false", "false", "true",
                  "21", "22", "31", "32", "41", "42", "true"])
    lines.append("gopt smoke ok")
    return ("\n".join(lines) + "\n").encode()


copy_fns = []
for label, ty, val, fb in [
    ("u8", "u8", 17, 200),
    ("u32", "u32", 3000000000, 4000000000),
    ("u64", "u64", 9000000000000, 123456789),
]:
    copy_fns.append(f'''
  (fn check_{label}
    (params) (ret unit) (effects io alloc abort)
    (println "{label}")
    (let r1 (call (inst is_none {ty}) (call (inst opt_none {ty}))))
    (call assert_true r1)
    (call println_bool r1)
    (let r2 (call (inst is_some {ty}) (call (inst opt_none {ty}))))
    (call assert_false r2)
    (call println_bool r2)
    (let r3
      (call (inst is_some {ty}) (call (inst opt_some {ty})
        (const {ty} {val}))))
    (call assert_true r3)
    (call println_bool r3)
    (let r4
      (call (inst is_none {ty}) (call (inst opt_some {ty})
        (const {ty} {val}))))
    (call assert_false r4)
    (call println_bool r4)
    (let r5
      (call (inst unwrap_or {ty})
        (call (inst opt_some {ty}) (const {ty} {val}))
        (const {ty} {fb})))
    (call assert_eq_u64 (cast wrap u64 r5) (const u64 {val}))
    (call println_u64 (cast wrap u64 r5))
    (let r6
      (call (inst unwrap_or {ty})
        (call (inst opt_none {ty}))
        (const {ty} {fb})))
    (call assert_eq_u64 (cast wrap u64 r6) (const u64 {fb}))
    (call println_u64 (cast wrap u64 r6))
    (return (const unit)))''')
copy_fns = "\n".join(copy_fns)

expected = build_expected()

tmp = Path(tempfile.mkdtemp(prefix="anlgopt-"))
src = tmp / "gopt_smoke.anl"
src.write_text(f'''(anl 1 (module gopt_smoke_test)
  (import "{ROOT}/lib/std/gopt.anl"
    (only Option opt_none opt_some is_some is_none unwrap_or flatten))
  (import "{ROOT}/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_u64))
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_bool))

  (type struct Box2
    (field a u64)
    (field b u64))
{copy_fns}

  (fn check_flatten
    (params) (ret unit) (effects io alloc abort)
    (println "flatten")
    (let f0 (call (inst flatten u64)
              (call (inst opt_none (Option u64)))))
    (let r0 (call (inst is_none u64) f0))
    (call assert_true r0)
    (call println_bool r0)
    (let g0 (call (inst flatten u64)
              (call (inst opt_none (Option u64)))))
    (let v0 (call (inst unwrap_or u64) g0 (const u64 77)))
    (call assert_eq_u64 v0 (const u64 77))
    (call println_u64 v0)
    (let f1 (call (inst flatten u64)
              (call (inst opt_some (Option u64))
                (call (inst opt_none u64)))))
    (let r1 (call (inst is_none u64) f1))
    (call assert_true r1)
    (call println_bool r1)
    (let g1 (call (inst flatten u64)
              (call (inst opt_some (Option u64))
                (call (inst opt_none u64)))))
    (let v1 (call (inst unwrap_or u64) g1 (const u64 88)))
    (call assert_eq_u64 v1 (const u64 88))
    (call println_u64 v1)
    (let f2 (call (inst flatten u64)
              (call (inst opt_some (Option u64))
                (call (inst opt_some u64) (const u64 123)))))
    (let r2 (call (inst is_some u64) f2))
    (call assert_true r2)
    (call println_bool r2)
    (let g2 (call (inst flatten u64)
              (call (inst opt_some (Option u64))
                (call (inst opt_some u64) (const u64 123)))))
    (let v2 (call (inst unwrap_or u64) g2 (const u64 0)))
    (call assert_eq_u64 v2 (const u64 123))
    (call println_u64 v2)
    (return (const unit)))

  (fn check_box
    (params) (ret unit) (effects io alloc abort)
    (println "box2")
    (let b1 (make Box2 (field a (const u64 11)) (field b (const u64 12))))
    (let s1 (call (inst is_some Box2) (call (inst opt_some Box2) b1)))
    (call assert_true s1)
    (call println_bool s1)
    (let s2 (call (inst is_some Box2) (call (inst opt_none Box2))))
    (call assert_false s2)
    (call println_bool s2)
    (let b3 (make Box2 (field a (const u64 13)) (field b (const u64 14))))
    (let n3 (call (inst is_none Box2) (call (inst opt_some Box2) b3)))
    (call assert_false n3)
    (call println_bool n3)
    (let n4 (call (inst is_none Box2) (call (inst opt_none Box2))))
    (call assert_true n4)
    (call println_bool n4)
    (let bp (make Box2 (field a (const u64 21)) (field b (const u64 22))))
    (let bf (make Box2 (field a (const u64 91)) (field b (const u64 92))))
    (let got (call (inst unwrap_or Box2)
               (call (inst opt_some Box2) bp) bf))
    (let ga (get got a))
    (let gb (get got b))
    (drop got)
    (call assert_eq_u64 ga (const u64 21))
    (call assert_eq_u64 gb (const u64 22))
    (call println_u64 ga)
    (call println_u64 gb)
    (let bf2 (make Box2 (field a (const u64 31)) (field b (const u64 32))))
    (let got2
      (call (inst unwrap_or Box2) (call (inst opt_none Box2)) bf2))
    (let ga2 (get got2 a))
    (let gb2 (get got2 b))
    (drop got2)
    (call assert_eq_u64 ga2 (const u64 31))
    (call assert_eq_u64 gb2 (const u64 32))
    (call println_u64 ga2)
    (call println_u64 gb2)
    (let bi (make Box2 (field a (const u64 41)) (field b (const u64 42))))
    (let outer
      (call (inst opt_some (Option Box2)) (call (inst opt_some Box2) bi)))
    (let flat (call (inst flatten Box2) outer))
    (let bf3 (make Box2 (field a (const u64 99)) (field b (const u64 98))))
    (let got3 (call (inst unwrap_or Box2) flat bf3))
    (let ga3 (get got3 a))
    (let gb3 (get got3 b))
    (drop got3)
    (call assert_eq_u64 ga3 (const u64 41))
    (call assert_eq_u64 gb3 (const u64 42))
    (call println_u64 ga3)
    (call println_u64 gb3)
    (let nf
      (call (inst flatten Box2)
        (call (inst opt_some (Option Box2)) (call (inst opt_none Box2)))))
    (let n5 (call (inst is_none Box2) nf))
    (call assert_true n5)
    (call println_bool n5)
    (return (const unit)))

  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call check_u8)
    (call check_u32)
    (call check_u64)
    (call check_flatten)
    (call check_box)
    (println "gopt smoke ok")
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
exe = tmp / "gopt_smoke"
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

# Cross-module use: anh templates + consuming program with explicit inst.
cross = tmp / "cross"
cross.mkdir()
lib_src = cross / "gopt_lib.anl"
lib_src.write_text(f'''(anl 1
  (module gopt_cross_lib)
  (import "{ROOT}/lib/std/gopt.anl"
    (only Option opt_none opt_some is_some is_none unwrap_or flatten))
  (fn roundtrip_u64
    (params (x u64)) (ret u64) (effects)
    (let o (call (inst opt_some u64) x))
    (return (call (inst unwrap_or u64) o (const u64 0)))))
''')
lib_anh = cross / "gopt_lib.anh"
lib_anh2 = cross / "gopt_lib2.anh"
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
    "(type enum std__gopt__Option (type-params (T))",
    "(variant none)",
    "(variant some (field value T))",
    "(fn std__gopt__opt_none (type-params (T))",
    "(fn std__gopt__opt_some (type-params (T))",
    "(fn std__gopt__is_some (type-params (T))",
    "(fn std__gopt__is_none (type-params (T))",
    "(fn std__gopt__unwrap_or (type-params (T))",
    "(fn std__gopt__flatten (type-params (T))",
]
for needle in anh_needles:
    if needle not in anh_text:
        fail(f"cross-module .anh missing {needle!r}", anh_text)
print(f"cross-module .anh sha256={sha256(lib_anh.read_bytes())}")
for needle in anh_needles:
    print(f"  anh templates contains: {needle}")
rchk = run("anh", "--check", lib_anh, lib_src)
if (rchk.returncode != 0 or rchk.stderr or
        b"anh check ok: gopt_cross_lib" not in rchk.stdout):
    fail("anh --check failed", rchk.stdout, rchk.stderr)
print("anh --check:", rchk.stdout.decode("utf-8").strip())

cross_src = cross / "gopt_cross_main.anl"
cross_src.write_text(f'''(anl 1
  (module gopt_cross_main)
  (import "{lib_src}" (only roundtrip_u64))
  (import "{ROOT}/lib/std/gopt.anl"
    (only Option opt_none opt_some is_some is_none unwrap_or flatten))
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_bool))
  (import "{ROOT}/lib/std/testing.anl" (only assert_true assert_eq_u64))
  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call println_u64 (call roundtrip_u64 (const u64 456)))
    (let o (call (inst opt_some u64) (const u64 321)))
    (call println_u64 (call (inst unwrap_or u64) o (const u64 0)))
    (let f
      (call (inst flatten u64)
        (call (inst opt_some (Option u64))
          (call (inst opt_some u64) (const u64 654)))))
    (let v (call (inst unwrap_or u64) f (const u64 0)))
    (call assert_eq_u64 v (const u64 654))
    (call println_u64 v)
    (let n (call (inst opt_none u64)))
    (let nn (call (inst is_none u64) n))
    (call assert_true nn)
    (call println_bool nn)
    (return (const u32 0))))
''')
cross_expected = b"456\n321\n654\ntrue\n"
rc = run("check", cross_src)
if (rc.returncode != 0 or rc.stderr or
        b"check ok: gopt_cross_main" not in rc.stdout):
    fail("cross check failed", rc.stdout, rc.stderr)
print("cross check:", rc.stdout.decode("utf-8").strip())
rr = run("run", cross_src)
if rr.returncode != 0 or rr.stderr:
    fail("cross interpreter failed", f"rc={rr.returncode}", rr.stderr)
cross_interp_lines = split_interp(rr.stdout, cross_expected)
if cross_interp_lines is None:
    fail("cross interpreter stdout mismatch",
         f"expected: {cross_expected!r}", f"got: {rr.stdout!r}")
cross_exe = cross / "gopt_cross_main"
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

# Negative probes: wrong fallback type, omitted inst and missing inst type arg.
bad1 = tmp / "gopt_bad_fallback.anl"
bad1.write_text(f'''(anl 1 (module gopt_bad_fallback)
  (import "{ROOT}/lib/std/gopt.anl" (only Option opt_none unwrap_or))
  (fn main (params) (ret u64) (effects)
    (let o (call (inst opt_none u64)))
    (return (call (inst unwrap_or u64) o (const u32 7)))))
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

bad2 = tmp / "gopt_bad_omitted_inst.anl"
bad2.write_text(f'''(anl 1 (module gopt_bad_omitted_inst)
  (import "{ROOT}/lib/std/gopt.anl" (only opt_some))
  (fn main (params) (ret u32) (effects)
    (let o (call opt_some (const u64 7)))
    (drop o)
    (return (const u32 0))))
''')
rbad2 = run("check", bad2)
bad2_err = rbad2.stderr.decode("utf-8", "replace")
if rbad2.returncode != 1:
    fail("omitted inst: expected rc=1", f"rc={rbad2.returncode}", bad2_err)
for needle in ("E_TYPE_INVALID", "has type parameters; use (call (inst"):
    if needle not in bad2_err:
        fail(f"omitted inst: missing {needle!r}", bad2_err)
print("opt_some omitted inst:", f"rc={rbad2.returncode}",
      bad2_err.strip().splitlines()[0])

bad3 = tmp / "gopt_bad_inst_arity.anl"
bad3.write_text(f'''(anl 1 (module gopt_bad_inst_arity)
  (import "{ROOT}/lib/std/gopt.anl" (only Option opt_some))
  (fn main (params) (ret u32) (effects)
    (let o (call (inst opt_some) (const u64 7)))
    (drop o)
    (return (const u32 0))))
''')
rbad3 = run("check", bad3)
bad3_err = rbad3.stderr.decode("utf-8", "replace")
if rbad3.returncode != 1:
    fail("missing inst type argument: expected rc=1",
         f"rc={rbad3.returncode}", bad3_err)
for needle in ("E_TYPE_MISMATCH", "expects 1 type argument, got 0"):
    if needle not in bad3_err:
        fail(f"missing inst type argument: missing {needle!r}", bad3_err)
print("opt_some missing inst type arg:", f"rc={rbad3.returncode}",
      bad3_err.strip().splitlines()[0])

print("gopt smoke ok")
