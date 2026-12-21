#!/usr/bin/env python3
"""Verify std.gvec borrowed element accessors on interpreter and native backends.

Phase 12(f2b2)-4e-1: .anl (regions r)/(outlives r1 r2) signatures,
get_ref<T>/get_mut<T> pure-AnLang templates, the minimal Core primitive
bytes.borrow_elem.shared/mut, and the scoped .anl forms with-vec-ref /
with-vec-ref-mut. Both backends must produce identical stdout; emit-llvm and
.anlinstcache must be deterministic; .anh region templates must round-trip and
be consumable cross-module.
"""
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


def run(*args, cwd=ROOT, env=None, timeout=120):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(cwd),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=env, timeout=timeout)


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
                   "SUMMARY: AddressSanitizer", "runtime error:",
                   "UndefinedBehaviorSanitizer"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def expect_fail(label, path, codes, needles):
    r = run("check", path)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"{label}: expected nonzero exit", text)
    if not any(code in text for code in codes):
        fail(f"{label}: expected one of {codes}", text)
    for needle in needles:
        if needle not in text:
            fail(f"{label}: missing {needle!r}", text)
    first = text.strip().splitlines()[0]
    print(f"negative {label}: {first}")


expected_lines = [
    "u8",
    "10", "12", "12", "22", "1", "200", "200", "4", "3", "3",
    "u32",
    "1000", "1001", "1", "1", "4321", "123456", "123456", "4", "2",
    "u64",
    "100000", "100004", "1", "777777", "777777", "8", "5",
    "555", "666", "100001",
    "444", "333", "100000",
    "empty", "1234", "222", "0",
    "zero sentinel", "345", "456",
    "gvec borrow smoke ok",
]
expected = ("\n".join(expected_lines) + "\n").encode()

with tempfile.TemporaryDirectory(prefix="anl-borrow-") as td:
    tmp = Path(td)
    src = tmp / "borrow_smoke.anl"
    src.write_text(f'''(anl 1 (module gvec_borrow_smoke)
  (import "{ROOT}/lib/std/gvec.anl"
    (only Vec new push free get_ref get_mut get_or_h len_h))
  (import "{ROOT}/lib/std/io.anl" (only println_u64))

  (fn fill
    (type-params (T))
    (params (v (Vec T)) (n u64) (val u64)) (ret (Vec T)) (effects alloc)
    (if (eq n (const u64 0)) (do (return v)) (do))
    (let nv (call (inst push T) v (cast wrap T val)))
    (return
      (call (inst fill T) nv (sub n (const u64 1))
        (add val (const u64 1)))))

  (fn snap
    (type-params (T))
    (params (h i64) (n u64) (c u64)) (ret (Vec T)) (effects)
    (return
      (make (Vec T)
        (field buf h)
        (field len n)
        (field cap c))))

  (fn main (params) (ret u32) (effects alloc io)
    (println "u8")
    (let v8 (call (inst fill u8) (call (inst new u8))
               (const u64 3) (const u64 10)))
    (let f8 (with-vec-ref v8 (const u64 0) (r) (deref r) (const u8 0)))
    (println (cast wrap u64 f8))
    (let l8 (with-vec-ref v8 (const u64 2) (r) (deref r) (const u8 0)))
    (println (cast wrap u64 l8))
    (let d8 (with-borrow v8 b8
      (match (call (inst get_ref u8) b8 (const u64 2))
        (ok r) (cast wrap u64 (deref r))
        (err) (const u64 999))))
    (println d8)
    (let s8 (with-vec-ref v8 (const u64 0) (r1)
              (with-vec-ref v8 (const u64 2) (r2)
                (add (cast wrap u64 (deref r1))
                     (cast wrap u64 (deref r2)))
                (const u64 0))
              (const u64 0)))
    (println s8)
    (let m8 (with-vec-ref-mut v8 (const u64 2) (r)
              (do (write r (const u8 200)) (const u64 1))
              (const u64 0)))
    (println m8)
    (let h8 (get v8 buf))
    (println (cast wrap u64
               (call (inst get_or_h u8) h8 (const u64 2) (const u8 0))))
    (println (cast wrap u64
               (bytes.get_u8 h8 (const u64 18) (const u32 0))))
    (println (bytes.load_u64_le h8 (const u64 0) (const u64 999)))
    (println (bytes.load_u64_le h8 (const u64 8) (const u64 999)))
    (println (call (inst len_h u8) h8))
    (call (inst free u8) v8)

    (println "u32")
    (let v32 (call (inst fill u32) (call (inst new u32))
                (const u64 2) (const u64 1000)))
    (let f32 (with-vec-ref v32 (const u64 0) (r) (deref r) (const u32 0)))
    (println (cast wrap u64 f32))
    (let l32 (with-vec-ref v32 (const u64 1) (r) (deref r) (const u32 0)))
    (println (cast wrap u64 l32))
    (let d32 (with-borrow-mut v32 b32
      (match (call (inst get_mut u32) b32 (const u64 1))
        (ok r) (do (write r (const u32 123456)) (const u64 1))
        (err) (const u64 0))))
    (println d32)
    (let h32 (get v32 buf))
    (let wm32 (with-vec-ref-mut v32 (const u64 0) (r)
                (do (write r (const u32 4321)) (const u64 1))
                (const u64 0)))
    (println wm32)
    (println (cast wrap u64
               (call (inst get_or_h u32) h32 (const u64 0) (const u32 0))))
    (println (cast wrap u64
               (call (inst get_or_h u32) h32 (const u64 1) (const u32 0))))
    (println (bytes.load_u32_le h32 (const u64 20) (const u64 0)))
    (println (bytes.load_u64_le h32 (const u64 0) (const u64 999)))
    (println (bytes.load_u64_le h32 (const u64 8) (const u64 999)))
    (call (inst free u32) v32)

    (println "u64")
    (let v64 (call (inst fill u64) (call (inst new u64))
                (const u64 5) (const u64 100000)))
    (let f64 (with-vec-ref v64 (const u64 0) (r) (deref r) (const u64 0)))
    (println f64)
    (let l64 (with-vec-ref v64 (const u64 4) (r) (deref r) (const u64 0)))
    (println l64)
    (let m64 (with-vec-ref-mut v64 (const u64 4) (r)
               (do (write r (const u64 777777)) (const u64 1))
               (const u64 0)))
    (println m64)
    (let h64 (get v64 buf))
    (println (call (inst get_or_h u64) h64 (const u64 4) (const u64 0)))
    (println (bytes.load_u64_le h64 (const u64 48) (const u64 0)))
    (println (bytes.load_u64_le h64 (const u64 0) (const u64 999)))
    (println (bytes.load_u64_le h64 (const u64 8) (const u64 999)))
    (let oob (with-vec-ref v64 (const u64 5) (r) (deref r) (const u64 555)))
    (println oob)
    (let oobm (with-vec-ref-mut v64 (const u64 5) (r)
                (do (write r (const u64 999)) (const u64 111))
                (const u64 666)))
    (println oobm)
    (println (call (inst get_or_h u64) h64 (const u64 1) (const u64 0)))
    (let bad (call (inst snap u64) h64 (const u64 1) (const u64 8)))
    (let badf (with-vec-ref bad (const u64 0) (r)
                (deref r) (const u64 444)))
    (println badf)
    (let badm (with-vec-ref-mut bad (const u64 0) (r)
                (do (write r (const u64 1)) (const u64 111))
                (const u64 333)))
    (println badm)
    (println (call (inst get_or_h u64) h64 (const u64 0) (const u64 0)))
    (drop bad)
    (call (inst free u64) v64)

    (println "empty")
    (let e (call (inst new u64)))
    (let ef (with-vec-ref e (const u64 0) (r) (deref r) (const u64 1234)))
    (println ef)
    (let em (with-vec-ref-mut e (const u64 0) (r)
              (do (write r (const u64 9)) (const u64 111))
              (const u64 222)))
    (println em)
    (println (call (inst len_h u64) (get e buf)))
    (call (inst free u64) e)

    (println "zero sentinel")
    (let z (call (inst snap u64) (const i64 0) (const u64 0) (const u64 0)))
    (let zf (with-vec-ref z (const u64 0) (r) (deref r) (const u64 345)))
    (println zf)
    (let zm (with-vec-ref-mut z (const u64 0) (r)
              (do (write r (const u64 9)) (const u64 111))
              (const u64 456)))
    (println zm)
    (drop z)

    (println "gvec borrow smoke ok")
    (return (const u32 0))))
''')

    # Interpreter.
    ri = run("run", src)
    if ri.returncode != 0:
        fail("interpreter failed", f"rc={ri.returncode}", ri.stderr, ri.stdout)
    if ri.stderr:
        fail("interpreter wrote diagnostics", ri.stderr)
    if ri.stdout == expected + b"0\n":
        interp_lines = ri.stdout.splitlines()[:-1]
    elif ri.stdout == expected:
        interp_lines = ri.stdout.splitlines()
    else:
        fail("interpreter stdout mismatch",
             f"expected: {expected!r}", f"got: {ri.stdout!r}")

    # Native with ASan/LSan preloaded.
    exe1 = tmp / "borrow_smoke_1"
    rb = run("build", src, "-o", exe1)
    if rb.returncode != 0 or rb.stderr:
        fail("native build failed", rb.stderr)
    rn = subprocess.run([str(exe1)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=asan_env(), timeout=120)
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

    # emit-llvm determinism, instance symbols and helper presence.
    ll1 = run("emit-llvm", src)
    ll2 = run("emit-llvm", src)
    if ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0 or ll2.stderr:
        fail("emit-llvm failed", ll1.stderr, ll2.stderr)
    if ll1.stdout != ll2.stdout:
        fail("emit-llvm is not deterministic")
    for forbidden in (b"(type-params", b"(inst "):
        if forbidden in ll1.stdout:
            fail(f"emit-llvm leaked {forbidden!r}")
    ir = ll1.stdout.decode("utf-8", "replace")
    defines = {}
    for line in ir.splitlines():
        if line.startswith("define "):
            match = re.search(r"@([^\s(]+)\(", line)
            if match is not None:
                defines[match.group(1)] = defines.get(match.group(1), 0) + 1
    required = [
        "get_5Fref__1_2_u8", "get_5Fref__1_3_u32", "get_5Fref__1_3_u64",
        "get_5Fmut__1_3_u32", "get_5Fmut__1_3_u64",
    ]
    for needle in required:
        if not any(needle in sym and sym.startswith("anl_mono_")
                   for sym in defines):
            fail(f"emit-llvm missing anl_mono_ get_ref/get_mut instance {needle}")
        if not any(needle in sym and sym.startswith("anl_mono_") and "__r" in sym
                   for sym in defines):
            fail(f"emit-llvm missing region-shaped instance {needle}")
    if "anl_bytes_borrow_elem" not in ir:
        fail("emit-llvm missing bytes.borrow_elem helper")

    # Deterministic .anlinstcache with region-shaped borrow instances.
    exe2 = tmp / "borrow_smoke_2"
    rb2 = run("build", src, "-o", exe2)
    if rb2.returncode != 0 or rb2.stderr:
        fail("second native build failed", rb2.stderr)
    m1 = Path(str(exe1) + ".anlinstcache")
    m2 = Path(str(exe2) + ".anlinstcache")
    if not m1.exists() or not m2.exists():
        fail("missing .anlinstcache for generic borrow build")
    raw1 = m1.read_bytes()
    raw2 = m2.read_bytes()
    if raw1 != raw2:
        fail("borrow .anlinstcache is not deterministic across builds")
    text1 = raw1.decode("utf-8")
    for needle in ("get_5Fref__1_3_u64", "get_5Fmut__1_3_u64"):
        if needle not in text1 or "__r" not in text1:
            fail(f".anlinstcache missing region borrow instance {needle}",
                 text1)

    # .anh round-trip for a (regions r)/(outlives ...) template and
    # cross-module .anl (inst ...) consumption.
    lib = tmp / "region_lib.anl"
    lib.write_text('''(anl 1
  (module example.borrow_region_lib)
  (fn read_region
    (doc "read through a region reference")
    (type-params (T))
    (regions r)
    (params (x (ref r T)))
    (ret T)
    (effects)
    (return (deref x)))
  (fn read_region_short
    (doc "read through an outlives-constrained region")
    (type-params (T))
    (regions r)
    (outlives r frame)
    (params (x (ref r T)))
    (ret T)
    (effects)
    (return (deref x))))
''')
    anh1 = run("anh", lib)
    anh2 = run("anh", lib)
    if anh1.returncode != 0 or anh1.stderr or anh1.stdout != anh2.stdout:
        fail("region template .anh not deterministic", anh1.stderr)
    anh_text = anh1.stdout.decode("utf-8")
    if "(regions r)" not in anh_text or "(outlives r frame)" not in anh_text:
        fail("region template .anh missing regions/outlives", anh_text)
    anh_path = tmp / "region_lib.anh"
    anh_path.write_bytes(anh1.stdout)
    chk = run("anh", "--check", anh_path, lib)
    if chk.returncode != 0 or chk.stderr:
        fail("region template anh --check failed", chk.stderr)
    if b"anh check ok: example.borrow_region_lib" not in chk.stdout:
        fail("unexpected anh --check output", chk.stdout)

    consumer = tmp / "region_consumer.anl"
    consumer.write_text(f'''(anl 1
  (module example.borrow_region_consumer)
  (import "{lib}" (only read_region read_region_short))
  (fn main (params) (ret u32) (effects io)
    (let x (const u64 42))
    (let a (with-borrow x b1 (call (inst read_region u64) b1)))
    (let b (with-borrow x b2 (call (inst read_region_short u64) b2)))
    (println a)
    (println b)
    (return (const u32 0))))
''')
    cchk = run("check", consumer)
    if cchk.returncode != 0 or cchk.stderr:
        fail("cross-module region consumer check failed", cchk.stderr)
    crun = run("run", consumer)
    if crun.returncode != 0 or crun.stderr:
        fail("cross-module region consumer run failed", crun.stderr)
    if crun.stdout not in (b"42\n42\n0\n", b"42\n42\n"):
        fail("cross-module region consumer stdout mismatch", crun.stdout)
    print("region .anh roundtrip and cross-module consumer ok")

    # Negative .anl diagnostics.
    neg_cases = [
        ("undeclared region", f'''(anl 1 (module neg_unknown_region)
  (fn f (params (r (ref bogus u64))) (ret u64) (effects)
    (return (deref r)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', ["E_UNKNOWN_NAME"], ["unknown region"]),
        ("return frame ref escape", f'''(anl 1 (module neg_region_escape)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new get_ref))
  (fn leak (params (v (Vec u64)) (fb (ref frame u64)))
    (ret (ref frame u64)) (effects alloc)
    (return (with-vec-ref v (const u64 0) (r) r fb)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (drop v)
    (return (const u32 0))))
''', ["E_REGION_ESCAPE"], ["escapes by return"]),
        ("move Vec during loan", f'''(anl 1 (module neg_loan_conflict_move)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new len))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let x (with-vec-ref v (const u64 0) (r)
             (call (inst len u64) v) (const u64 0)))
    (drop x)
    (return (const u32 0))))
''', ["E_LOAN_CONFLICT"], ["active loan"]),
        ("ref used after loan end", f'''(anl 1 (module neg_after_end)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new get_ref))
  (fn peek (params (v (Vec u64)) (fb (ref frame u64))) (ret u64) (effects alloc)
    (let r1 (with-vec-ref v (const u64 0) (r) r fb))
    (return (deref r1)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (drop v)
    (return (const u32 0))))
''', ["E_LOAN_AFTER_END"], ["after its loan ended"]),
        ("write through shared ref", f'''(anl 1 (module neg_write_shared)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let x (with-vec-ref v (const u64 0) (r)
             (write r (const u64 5)) (const unit)))
    (drop x)
    (drop v)
    (return (const u32 0))))
''', ["E_TYPE_INVALID"], ["write requires a mutable reference"]),
        ("shared ref passed to get_mut", f'''(anl 1 (module neg_get_mut_shared)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new get_mut))
  (fn peek (params (v (Vec u64))) (ret (result (ref-mut frame u64)))
    (effects alloc)
    (let r (with-borrow v b (call (inst get_mut u64) b (const u64 0))))
    (return r))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (drop v)
    (return (const u32 0))))
''', ["E_TYPE_INVALID", "E_TYPE_MISMATCH"], ["type mismatch"]),
        ("mut ref passed to get_ref", f'''(anl 1 (module neg_get_ref_mut)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new get_ref))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let x (with-vec-ref-mut v (const u64 0) (r)
             (call (inst get_ref u64) r (const u64 0)) (const u64 0)))
    (drop x)
    (drop v)
    (return (const u32 0))))
''', ["E_TYPE_INVALID", "E_TYPE_MISMATCH"], ["type mismatch"]),
        ("get_ref on u16", f'''(anl 1 (module neg_get_ref_u16)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u16)))
    (let x (with-vec-ref v (const u64 0) (r) (deref r) (const u16 0)))
    (drop x)
    (drop v)
    (return (const u32 0))))
''', ["E_TYPE_INVALID", "E_TYPE_MISMATCH"],
         ["bytes.borrow_elem requires u8, u32 or u64 element type"]),
        ("with-vec-ref branch mismatch", f'''(anl 1 (module neg_branch_mismatch)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let x (with-vec-ref v (const u64 0) (r) (deref r) (const u32 0)))
    (drop x)
    (drop v)
    (return (const u32 0))))
''', ["E_TYPE_INVALID"], ["with-vec-ref branches have different types"]),
        ("bytes.borrow_elem without alloc", f'''(anl 1 (module neg_no_alloc)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new))
  (fn f (regions r) (params (v (ref r (Vec u64))) (i u64))
    (ret (result (ref r u64))) (effects)
    (return (bytes.borrow_elem.shared v i)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (drop v)
    (return (const u32 0))))
''', ["E_EFFECT_MISMATCH"], ["operation effect is not allowed"]),
    ]
    for name, text, codes, needles in neg_cases:
        path = tmp / (name.replace(" ", "_") + ".anl")
        path.write_text(text)
        expect_fail(name, path, codes, needles)

    # Core-level negative fixtures: live derived element ref at loan.end and
    # shared/mut kind mismatch for the primitive.
    end_live = tmp / "end_live.anlir"
    end_live.write_text('''(anlir 1
  (module n.end_live_core)
  (types
    (type struct Vec (field buf i64) (field len u64) (field cap u64)))
  (functions
    (fn f
      (params (v (ref frame Vec)) (idx u64))
      (ret unit)
      (effects)
      (blocks
        (block @entry
          (let %9 (copy $idx))
          (let %0 (bytes.borrow_elem.shared u64 frame !a $v %9))
          (let %1 (result.is-ok %0))
          (switch %1 (case true @ok) (case false @err)))
        (block @ok
          (let %2 (result.take-ok %0))
          (loan.end !a)
          (let %3 (copy (deref %2)))
          (drop %3)
          (return))
        (block @err
          (result.take-err %0)
          (loan.end !a)
          (return))))))
''')
    expect_fail("element ref live at loan end", end_live,
                ["E_LOAN_END_LIVE_REF"],
                ["loan ends while a derived reference is still live"])

    kind_mismatch = tmp / "kind_mismatch.anlir"
    kind_mismatch.write_text('''(anlir 1
  (module n.kind_mismatch_core)
  (types
    (type struct Vec (field buf i64) (field len u64) (field cap u64)))
  (functions
    (fn f
      (params (v (ref frame Vec)) (idx u64))
      (ret (result (ref-mut frame u64)))
      (effects alloc)
      (blocks
        (block @entry
          (let %9 (copy $idx))
          (let %0 (bytes.borrow_elem.mut u64 frame !a $v %9))
          (return %0))))))
''')
    expect_fail("shared source with mut primitive", kind_mismatch,
                ["E_TYPE_MISMATCH"],
                ["bytes.borrow_elem source reference kind does not match"])

print("gvec borrow smoke ok")
