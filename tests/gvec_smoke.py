#!/usr/bin/env python3
"""Verify std.gvec generic Vec<T> container on interpreter and native backends."""
import os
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


def run(*args, cwd=ROOT):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(cwd),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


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


# Expected program output: for each element type the vector grows from the
# initial capacity 4 through 8, 16 to 32 while filling 20 elements, reports
# len/capacity/get_or hit+miss, then clear keeps capacity and push after
# clear appends one element.
expected_lines = []
for label, base, last, fallback in [
    ("u8", 10, 29, 200),
    ("u32", 1000, 1019, 3000000000),
    ("u64", 100000, 100019, 9000000000000),
]:
    expected_lines.extend([
        label,
        "20",
        "32",
        str(base),
        str(last),
        str(fallback),
        "cleared",
        "0",
        "32",
        "1",
        str(fallback),
    ])
expected_lines.extend(["sentinel ok", "bounds ok", "gvec smoke ok"])
expected = ("\n".join(expected_lines) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlgvec-"))
src = tmp / "gvec_smoke.anl"
src.write_text(f'''(anl 1 (module gvec_smoke_test)
  (import "{ROOT}/lib/std/gvec.anl"
    (only Vec new push len capacity get_or clear free
          len_h capacity_h get_or_h max_cap initial_cap))
  (import "{ROOT}/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i64))
  (import "{ROOT}/lib/std/io.anl" (only println_u64))

  ; Build a header-only Vec value from Copy scalar fields so the Vec-taking
  ; read functions can be exercised without consuming the live vector.
  (fn snap
    (type-params (T))
    (params (h i64) (n u64) (c u64)) (ret (Vec T)) (effects)
    (return
      (make (Vec T)
        (field buf h)
        (field len n)
        (field cap c))))

  ; Thread push<T> through recursion because Vec<T> is a linear struct.
  (fn fill
    (type-params (T))
    (params (v (Vec T)) (n u64) (val u64)) (ret (Vec T)) (effects alloc)
    (if (eq n (const u64 0)) (do (return v)) (do))
    (let nv (call (inst push T) v (cast wrap T val)))
    (return
      (call (inst fill T) nv (sub n (const u64 1))
        (add val (const u64 1)))))

  (fn check_vec
    (type-params (T))
    (params (base u64) (count u64) (fallback T))
    (ret unit) (effects io alloc abort)
    (let v1 (call (inst new T)))
    (call assert_eq_u64 (get v1 len) (const u64 0))
    (call assert_eq_u64 (get v1 cap) (const u64 4))
    (let h1 (get v1 buf))
    (call assert_true (gt h1 (const i64 0)))
    (call assert_eq_u64 (call (inst len_h T) h1) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h T) h1) (const u64 4))

    (let v2 (call (inst fill T) v1 count base))
    (let h (get v2 buf))
    (let n (call (inst len_h T) h))
    (let cap (call (inst capacity_h T) h))
    (call assert_eq_u64 n count)
    (call assert_eq_u64 cap (const u64 32))
    (call assert_eq_u64 (get v2 len) count)
    (call assert_eq_u64 (get v2 cap) (const u64 32))
    (call println_u64 n)
    (call println_u64 cap)

    ; Vec-taking len/capacity/get_or via snapshots of the live header.
    (call assert_eq_u64
      (call (inst len T)
        (call (inst snap T) h (get v2 len) (get v2 cap)))
      count)
    (call assert_eq_u64
      (call (inst capacity T)
        (call (inst snap T) h (get v2 len) (get v2 cap)))
      cap)
    (let first
      (cast wrap u64
        (call (inst get_or T)
          (call (inst snap T) h (get v2 len) (get v2 cap))
          (const u64 0) fallback)))
    (let last
      (cast wrap u64
        (call (inst get_or T)
          (call (inst snap T) h (get v2 len) (get v2 cap))
          (sub count (const u64 1)) fallback)))
    (let miss
      (cast wrap u64
        (call (inst get_or T)
          (call (inst snap T) h (get v2 len) (get v2 cap))
          count fallback)))
    (call assert_eq_u64 first base)
    (call assert_eq_u64 last (add base (sub count (const u64 1))))
    (call assert_eq_u64 miss (cast wrap u64 fallback))
    (call println_u64 first)
    (call println_u64 last)
    (call println_u64 miss)

    ; Handle-based hits, misses and index overflow.
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h T) h (const u64 7) fallback))
      (add base (const u64 7)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h count fallback))
      (cast wrap u64 fallback))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h T) h (const u64 18446744073709551615)
          fallback))
      (cast wrap u64 fallback))
    (let i (const u64 0))
    (while (lt i count) (do
      (call assert_eq_u64
        (cast wrap u64 (call (inst get_or_h T) h i fallback))
        (add base i))
      (set i (add i (const u64 1)))))

    ; clear keeps capacity and resets length; push reuses the cleared vector.
    (let vc (call (inst clear T) v2))
    (let hc (get vc buf))
    (call assert_true (eq hc h))
    (call assert_eq_u64 (get vc len) (const u64 0))
    (call assert_eq_u64 (get vc cap) cap)
    (call assert_eq_u64 (call (inst len_h T) hc) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h T) hc) cap)
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) hc (const u64 0) fallback))
      (cast wrap u64 fallback))
    (println "cleared")
    (call println_u64 (get vc len))
    (call println_u64 (get vc cap))

    (let v3 (call (inst push T) vc fallback))
    (let h3 (get v3 buf))
    (call assert_eq_u64 (call (inst len_h T) h3) (const u64 1))
    (call assert_eq_u64 (call (inst capacity_h T) h3) cap)
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h3 (const u64 0) fallback))
      (cast wrap u64 fallback))
    (call println_u64 (call (inst len_h T) h3))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h T) h3 (const u64 0) fallback)))
    (call (inst free T) v3)
    (return (const unit)))

  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call assert_eq_u64 (call max_cap) (const u64 1048576))
    (call assert_eq_u64 (call initial_cap) (const u64 4))
    (println "u8")
    (call (inst check_vec u8) (const u64 10) (const u64 20) (const u8 200))
    (println "u32")
    (call (inst check_vec u32) (const u64 1000) (const u64 20)
      (const u32 3000000000))
    (println "u64")
    (call (inst check_vec u64) (const u64 100000) (const u64 20)
      (const u64 9000000000000))

    ; Unsupported element stride: sentinel vector and no-op operations.
    (let inv (call (inst new u16)))
    (call assert_eq_i64 (get inv buf) (const i64 0))
    (call assert_eq_u64 (get inv len) (const u64 0))
    (call assert_eq_u64 (get inv cap) (const u64 0))
    (call assert_eq_u64 (call (inst len_h u16) (get inv buf)) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u16) (get inv buf))
      (const u64 0))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u16) (get inv buf) (const u64 0)
          (const u16 77)))
      (const u64 77))
    (let inv2 (call (inst push u16) inv (const u16 5)))
    (call assert_eq_i64 (get inv2 buf) (const i64 0))
    (call assert_eq_u64 (get inv2 len) (const u64 0))
    (call assert_eq_u64 (get inv2 cap) (const u64 0))
    (let inv3 (call (inst clear u16) inv2))
    (call assert_eq_i64 (get inv3 buf) (const i64 0))
    (call (inst free u16) inv3)

    ; Invalid handles and invalid Vec sentinels.
    (call assert_eq_u64 (call (inst len_h u64) (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call (inst len_h u64) (const i64 -1)) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64) (const i64 0))
      (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64) (const i64 -1))
      (const u64 0))
    (call assert_eq_u64
      (call (inst get_or_h u64) (const i64 0) (const u64 0)
        (const u64 4321))
      (const u64 4321))
    (call assert_eq_u64
      (call (inst get_or_h u64) (const i64 -1) (const u64 0)
        (const u64 4322))
      (const u64 4322))
    (let bad
      (make (Vec u64)
        (field buf (const i64 0))
        (field len (const u64 0))
        (field cap (const u64 0))))
    (call assert_eq_u64
      (call (inst len u64)
        (call (inst snap u64) (get bad buf) (get bad len) (get bad cap)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity u64)
        (call (inst snap u64) (get bad buf) (get bad len) (get bad cap)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst get_or u64)
        (call (inst snap u64) (get bad buf) (get bad len) (get bad cap))
        (const u64 0) (const u64 55))
      (const u64 55))
    (let bad2
      (call (inst push u64)
        (call (inst snap u64) (get bad buf) (get bad len) (get bad cap))
        (const u64 1)))
    (call assert_eq_i64 (get bad2 buf) (const i64 0))
    (call assert_eq_u64 (get bad2 len) (const u64 0))
    (call assert_eq_u64 (get bad2 cap) (const u64 0))
    (let bad3 (call (inst clear u64) bad2))
    (call assert_eq_i64 (get bad3 buf) (const i64 0))
    (call (inst free u64) bad3)
    (call (inst free u64)
      (call (inst snap u64) (const i64 0) (const u64 0) (const u64 0)))
    (drop bad)

    ; Forged bytes headers are rejected by validation.
    (let over (bytes.new (const u64 16)))
    (let s1 (bytes.set_len over (const u64 16)))
    (let s2 (bytes.store_u64_le over (const u64 0) (const u64 1048577)))
    (let s3 (bytes.store_u64_le over (const u64 8) (const u64 0)))
    (call assert_eq_u64 (call (inst len_h u8) over) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u8) over) (const u64 0))
    (let s4 (bytes.store_u64_le over (const u64 0) (const u64 4)))
    (let s5 (bytes.store_u64_le over (const u64 8) (const u64 5)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h u8) over (const u64 0) (const u8 9)))
      (const u64 9))
    (bytes.free over)

    (let badlen (bytes.new (const u64 20)))
    (let q1 (bytes.set_len badlen (const u64 20)))
    (let q2 (bytes.store_u64_le badlen (const u64 0) (const u64 4)))
    (let q3 (bytes.store_u64_le badlen (const u64 8) (const u64 5)))
    (call assert_eq_u64 (call (inst len_h u8) badlen) (const u64 0))
    (bytes.free badlen)

    ; Corrupted Vec header mirror leaves push/clear unchanged.
    (let vv1 (call (inst new u8)))
    (let vv2 (call (inst push u8) vv1 (const u8 3)))
    (let hh (get vv2 buf))
    (let corrupt
      (make (Vec u8)
        (field buf hh)
        (field len (get vv2 len))
        (field cap (add (get vv2 cap) (const u64 1)))))
    (let cor2 (call (inst push u8) corrupt (const u8 4)))
    (call assert_eq_i64 (get cor2 buf) hh)
    (call assert_eq_u64 (get cor2 len) (const u64 1))
    (call assert_eq_u64 (get cor2 cap) (const u64 5))
    (call assert_eq_u64 (call (inst capacity_h u8) hh) (const u64 4))
    (call assert_eq_u64 (call (inst len_h u8) hh) (const u64 1))
    (drop cor2)
    (call (inst free u8) vv2)
    (println "sentinel ok")

    ; Exact max capacity is valid and push returns it unchanged.
    (let hmax (bytes.new (const u64 1048592)))
    (let m1 (bytes.set_len hmax (const u64 1048592)))
    (let m2 (bytes.store_u64_le hmax (const u64 0) (const u64 1048576)))
    (let m3 (bytes.store_u64_le hmax (const u64 8) (const u64 1048576)))
    (call assert_eq_u64 (call (inst len_h u8) hmax) (const u64 1048576))
    (call assert_eq_u64 (call (inst capacity_h u8) hmax)
      (const u64 1048576))
    (let vmax
      (call (inst snap u8) hmax (const u64 1048576) (const u64 1048576)))
    (let vmax2 (call (inst push u8) vmax (const u8 9)))
    (call assert_eq_i64 (get vmax2 buf) hmax)
    (call assert_eq_u64 (get vmax2 len) (const u64 1048576))
    (call assert_eq_u64 (get vmax2 cap) (const u64 1048576))
    (call assert_eq_u64 (call (inst len_h u8) (get vmax2 buf))
      (const u64 1048576))
    (call (inst free u8) vmax2)
    (println "bounds ok")

    (println "gvec smoke ok")
    (return (const u32 0))))
''')

# Interpreter.
ri = run("run", src)
if ri.returncode != 0:
    fail("interpreter failed", f"rc={ri.returncode}", ri.stderr)
if ri.stderr:
    fail("interpreter wrote diagnostics", ri.stderr)
interp_out = ri.stdout
if interp_out == expected + b"0\n":
    interp_out_lines = interp_out.splitlines()[:-1]
else:
    interp_out_lines = interp_out.splitlines()
if interp_out not in (expected, expected + b"0\n"):
    fail("interpreter stdout mismatch",
         f"expected: {expected!r}", f"got: {ri.stdout!r}")

# Native.
exe = tmp / "gvec_smoke"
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
if interp_out_lines != rn.stdout.splitlines():
    fail("interpreter/native stdout lines differ",
         interp_out_lines, rn.stdout.splitlines())

# emit-llvm determinism and no template forms.
ll1 = run("emit-llvm", src)
ll2 = run("emit-llvm", src)
if ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0 or ll2.stderr:
    fail("emit-llvm failed", ll1.stderr, ll2.stderr)
if ll1.stdout != ll2.stdout:
    fail("emit-llvm is not deterministic")
if b"anl_mono_" not in ll1.stdout:
    fail("emit-llvm missing monomorphized instances")
for forbidden in (b"(type-params", b"(inst "):
    if forbidden in ll1.stdout:
        fail(f"emit-llvm leaked {forbidden!r}")

# Type misuse diagnostics (wrong element type and wrong fallback type).
bad = tmp / "gvec_bad_type.anl"
bad.write_text(f'''(anl 1 (module gvec_bad_type)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new push))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let v2 (call (inst push u32) v (const u32 1)))
    (return (const u32 0))))
''')
rbad = run("check", bad)
bad_err = rbad.stderr.decode("utf-8", "replace")
if rbad.returncode == 0:
    fail("wrong element type: expected failure")
for needle in ("E_TYPE_INVALID", "call argument type mismatch"):
    if needle not in bad_err:
        fail(f"wrong element type: missing {needle!r}", bad_err)
print("type misuse diagnostic:", bad_err.strip().splitlines()[0])

bad2 = tmp / "gvec_bad_fallback.anl"
bad2.write_text(f'''(anl 1 (module gvec_bad_fallback)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new get_or))
  (fn main (params) (ret u64) (effects alloc)
    (let v (call (inst new u64)))
    (return (call (inst get_or u64) v (const u64 0) (const u32 7)))))
''')
rbad2 = run("check", bad2)
bad2_err = rbad2.stderr.decode("utf-8", "replace")
if rbad2.returncode == 0:
    fail("wrong fallback type: expected failure")
for needle in ("E_TYPE_INVALID", "call argument type mismatch"):
    if needle not in bad2_err:
        fail(f"wrong fallback type: missing {needle!r}", bad2_err)
print("fallback misuse diagnostic:", bad2_err.strip().splitlines()[0])

# Tiny program importing std.gvec directly from lib/std.
tiny = tmp / "gvec_tiny.anl"
tiny.write_text(f'''(anl 1 (module gvec_tiny)
  (import "{ROOT}/lib/std/gvec.anl"
    (only Vec new push get_or_h free len_h))
  (fn main (params) (ret u32) (effects alloc)
    (let v1 (call (inst new u64)))
    (let v2 (call (inst push u64) v1 (const u64 7)))
    (let n (call (inst len_h u64) (get v2 buf)))
    (let x (call (inst get_or_h u64) (get v2 buf) (const u64 0) (const u64 0)))
    (if (and (eq n (const u64 1)) (eq x (const u64 7)))
      (call (inst free u64) v2)
      (call (inst free u64) v2))
    (return (const u32 0))))
''')
rcheck = run("check", tiny)
if rcheck.returncode != 0 or rcheck.stderr:
    fail("tiny check failed", rcheck.stderr)
if b"check ok: gvec_tiny" not in rcheck.stdout:
    fail("tiny check output mismatch", rcheck.stdout)
tiny_exe = tmp / "gvec_tiny"
rb2 = run("build", tiny, "-o", tiny_exe)
if rb2.returncode != 0 or rb2.stderr:
    fail("tiny build failed", rb2.stderr)
rt = subprocess.run([str(tiny_exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, env=asan_env())
if rt.returncode != 0 or rt.stdout or rt.stderr:
    fail("tiny native run failed", rt.stdout, rt.stderr)
rrun = run("run", tiny)
if rrun.returncode != 0 or rrun.stderr or rrun.stdout != b"0\n":
    fail("tiny interpreter run failed", rrun.stdout, rrun.stderr)

print("gvec smoke ok")
