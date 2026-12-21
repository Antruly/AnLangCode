#!/usr/bin/env python3
"""Verify buffer loan alignment and i64 handle provenance (phase 12(f2b2)-4e-2).

The validator tracks buffer loans created by bytes.borrow_elem.* and by
borrowing a Vec/Iter place, plus a conservative provenance lattice for i64
bytes handles (FRESH / ALIAS(key) / UNKNOWN).  While a buffer loan is live,
alias-handle writes/reallocs/frees and unknown-provenance writes/frees are
rejected with E_LOAN_CONFLICT [V5]; shared loans allow read-only alias
access, exclusive loans reject alias reads, and FRESH buffers stay writable
and freeable.  Positive programs are checked on the interpreter and native
ASan/LSan backends with identical stdout; emit-llvm must be deterministic.
"""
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


def first_line(blob):
    lines = blob.decode("utf-8", "replace").strip().splitlines()
    return lines[0] if lines else ""


def expect_conflict(label, path):
    for cmd in ("check", "run"):
        r = run(cmd, path)
        text = r.stdout + r.stderr
        if r.returncode == 0:
            fail(f"{label} ({cmd}): expected nonzero exit",
                 text.decode("utf-8", "replace"))
        line = first_line(text)
        if "E_LOAN_CONFLICT" not in line or "V5" not in line:
            fail(f"{label} ({cmd}): expected E_LOAN_CONFLICT [V5]",
                 text.decode("utf-8", "replace"))
        if "FORMAT" in line or "E_TYPE_INVALID" in line:
            fail(f"{label} ({cmd}): generic parse/type error", line)
        if cmd == "check":
            print(f"negative {label}: {line}")


expected_lines = [
    "shared",
    "true", "true", "9",
    "48", "10", "20", "3", "4", "20", "20",
    "true", "true",
    "111", "222", "30", "3",
    "exclusive",
    "60",
    "true", "true", "300", "400",
    "gvec borrow alias smoke ok",
]
expected = ("\n".join(expected_lines) + "\n").encode()

positive_src = f'''(anl 1 (module gvec_borrow_alias_smoke)
  (import "{ROOT}/lib/std/gvec.anl"
    (only Vec new push free get_ref get_mut get_or_h len_h capacity_h set_h pop_h))
  (import "{ROOT}/lib/std/io.anl"
    (only println_u64 println_bool))

  (fn main (params) (ret u32) (effects alloc io)
    (println "shared")
    (let v (call (inst new u64)))
    (let v1 (call (inst push u64) v (const u64 10)))
    (let v2 (call (inst push u64) v1 (const u64 20)))
    (let v3 (call (inst push u64) v2 (const u64 30)))
    (let shared (with-vec-ref v3 (const u64 1) (r)
      (do
        (let fw (bytes.new (const u64 16)))
        (let setl (bytes.set_len fw (const u64 16)))
        (call println_bool setl)
        (let fs (bytes.store_u64_le fw (const u64 0) (const u64 9)))
        (call println_bool fs)
        (call println_u64 (bytes.load_u64_le fw (const u64 0) (const u64 0)))
        (bytes.free fw)
        (let h (get v3 buf))
        (call println_u64 (bytes.len h))
        (call println_u64 (cast wrap u64 (bytes.get_u8 h (const u64 16) (const u32 0))))
        (call println_u64 (bytes.load_u64_le h (const u64 24) (const u64 0)))
        (call println_u64 (call (inst len_h u64) h))
        (call println_u64 (call (inst capacity_h u64) h))
        (call println_u64 (call (inst get_or_h u64) h (const u64 1) (const u64 0)))
        (deref r))
      (const u64 0)))
    (call println_u64 shared)
    (let h3 (get v3 buf))
    (let w1 (bytes.store_u64_le h3 (const u64 16) (const u64 111)))
    (call println_bool w1)
    (let w2 (call (inst set_h u64) h3 (const u64 1) (const u64 222)))
    (call println_bool w2)
    (call println_u64 (call (inst get_or_h u64) h3 (const u64 0) (const u64 0)))
    (call println_u64 (call (inst get_or_h u64) h3 (const u64 1) (const u64 0)))
    (call println_u64 (call (inst get_or_h u64) h3 (const u64 2) (const u64 0)))
    (call println_u64 (bytes.load_u64_le h3 (const u64 8) (const u64 0)))
    (bytes.free h3)
    (drop v3)

    (println "exclusive")
    (let w (call (inst new u64)))
    (let w1v (call (inst push u64) w (const u64 50)))
    (let ex (with-vec-ref-mut w1v (const u64 0) (r)
      (do
        (let fresh2 (bytes.new (const u64 16)))
        (bytes.free fresh2)
        (write r (const u64 60))
        (deref r))
      (const u64 0)))
    (call println_u64 ex)
    (let hw (get w1v buf))
    (let w3 (bytes.store_u64_le hw (const u64 24) (const u64 300)))
    (call println_bool w3)
    (let w4 (call (inst set_h u64) hw (const u64 0) (const u64 400)))
    (call println_bool w4)
    (call println_u64 (bytes.load_u64_le hw (const u64 24) (const u64 0)))
    (call println_u64 (call (inst get_or_h u64) hw (const u64 0) (const u64 0)))
    (bytes.free hw)
    (drop w1v)
    (println "gvec borrow alias smoke ok")
    (return (const u32 0))))
'''

with tempfile.TemporaryDirectory(prefix="anl-borrow-alias-") as td:
    tmp = Path(td)
    src = tmp / "borrow_alias_smoke.anl"
    src.write_text(positive_src)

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
    exe = tmp / "borrow_alias_smoke"
    rb = run("build", src, "-o", exe)
    if rb.returncode != 0 or rb.stderr:
        fail("native build failed", rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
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

    # emit-llvm determinism for the positive fixture.
    ll1 = run("emit-llvm", src)
    ll2 = run("emit-llvm", src)
    if ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0 or ll2.stderr:
        fail("emit-llvm failed", ll1.stderr, ll2.stderr)
    if ll1.stdout != ll2.stdout:
        fail("emit-llvm is not deterministic")
    print("positive interpreter/native/emit-llvm ok")

    # Shared-loan alias mutation negatives on .anl.
    shared_ops = [
        ("store_u64_le", "(bytes.store_u64_le h (const u64 8) (const u64 1))", True),
        ("store_u32_le", "(bytes.store_u32_le h (const u64 0) (const u32 3))", True),
        ("set_u8", "(bytes.set_u8 h (const u64 16) (const u32 65))", True),
        ("reserve", "(bytes.reserve h (const u64 64))", True),
        ("set_len", "(bytes.set_len h (const u64 16))", True),
        ("truncate", "(bytes.truncate h (const u64 8))", True),
        ("free", "(bytes.free h)", False),
        ("append_u8", "(bytes.append_u8 h (const u32 65))", True),
        ("copy_from_str",
         '(bytes.copy_from_str h (const u64 16) "ab" (const u64 0) (const u64 2))',
         True),
        ("take_string", "(bytes.take_string h)", True),
    ]
    for name, op, returns_value in shared_ops:
        if returns_value:
            stmt = f"(let r1 {op})\n        (drop r1)"
        else:
            stmt = "(do (bytes.free h))"
        path = tmp / f"neg_shared_{name}.anl"
        path.write_text(f'''(anl 1 (module neg_shared_{name})
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new push get_ref))
  (fn main (params) (ret u32) (effects alloc io)
    (let v (call (inst new u64)))
    (let v1 (call (inst push u64) v (const u64 11)))
    (let x (with-vec-ref v1 (const u64 0) (r)
      (do
        (let h (get v1 buf))
        {stmt}
        (deref r))
      (const u64 0)))
    (drop x) (drop v1)
    (return (const u32 0))))
''')
        expect_conflict(f"shared alias {name}", path)

    # Direct Core path: borrow.shared + bytes.borrow_elem.shared + result.
    direct_ops = [
        ("store_u64_le",
         ['(let %5 (const u64 8))', '(let %7 (const u64 1))'],
         "bytes.store_u64_le %3 %5 %7", True),
        ("store_u32_le",
         ['(let %5 (const u64 0))', '(let %7 (const u32 1))'],
         "bytes.store_u32_le %3 %5 %7", True),
        ("set_u8",
         ['(let %5 (const u64 16))', '(let %7 (const u32 65))'],
         "bytes.set_u8 %3 %5 %7", True),
        ("reserve", ['(let %5 (const u64 64))'], "bytes.reserve %3 %5", True),
        ("set_len", ['(let %5 (const u64 16))'], "bytes.set_len %3 %5", True),
        ("truncate", ['(let %5 (const u64 8))'], "bytes.truncate %3 %5", True),
        ("free", [], "bytes.free %3", False),
        ("append_u8", ['(let %5 (const u32 65))'], "bytes.append_u8 %3 %5", True),
        ("copy_from_str",
         ['(let %5 (const u64 16))', '(let %7 (string "ab"))',
          '(let %8 (const u64 0))', '(let %9 (const u64 2))'],
         "bytes.copy_from_str %3 %5 %7 %8 %9", True),
        ("take_string", [], "bytes.take_string %3", True),
    ]
    for name, extras, op, returns_value in direct_ops:
        extra_text = "\n          ".join(extras)
        if returns_value:
            op_block = f"(let %90 ({op}))\n          (drop %90)"
        else:
            op_block = f"({op})"
        path = tmp / f"neg_direct_{name}.anlir"
        path.write_text(f'''(anlir 1
  (module direct_{name})
  (types
    (type struct Vec (field buf i64) (field len u64) (field cap u64)))
  (functions
    (fn f
      (params (v Vec))
      (ret i64)
      (effects alloc)
      (blocks
        (block @entry
          (let %10 (const u64 0))
          (let %11 (borrow.shared !l frame $v))
          (let %0 (bytes.borrow_elem.shared u64 frame !a %11 %10))
          (let %1 (result.is-ok %0))
          (switch %1 (case true @ok) (case false @err)))
        (block @ok
          (let %2 (result.take-ok %0))
          (let %3 (copy (field $v buf)))
          {extra_text}
          {op_block}
          (loan.end !a)
          (loan.end !l)
          (let %91 (const i64 0))
          (return %91))
        (block @err
          (result.take-err %0)
          (loan.end !a)
          (loan.end !l)
          (let %92 (const i64 0))
          (return %92))))
    (fn main (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 0))
          (return %0))))))
''')
        expect_conflict(f"direct core alias {name}", path)

    # Unknown-provenance i64 parameter writes/frees while a loan is live.
    for label, op in [
        ("unknown_param_write", "(bytes.store_u64_le h (const u64 8) (const u64 1))"),
        ("unknown_param_free", "(bytes.free h)"),
    ]:
        if label.endswith("write"):
            body = f"(let ok {op})\n        (drop ok)"
        else:
            body = "(do (bytes.free h))"
        path = tmp / f"neg_{label}.anl"
        path.write_text(f'''(anl 1 (module neg_{label})
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new push get_ref))
  (fn sneaky (params (h i64)) (ret u64) (effects alloc)
    (let v (call (inst new u64)))
    (let v1 (call (inst push u64) v (const u64 11)))
    (let x (with-vec-ref v1 (const u64 0) (r)
      (do
        {body}
        (deref r))
      (const u64 0)))
    (drop x) (drop v1)
    (return (const u64 0)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''')
        expect_conflict(label, path)

    # Unknown argument passed to a mutating helper while a loan is live.
    unk_call = tmp / "neg_unknown_call_arg.anl"
    unk_call.write_text(f'''(anl 1 (module neg_unknown_call_arg)
  (import "{ROOT}/lib/std/gvec.anl"
    (only Vec new push get_ref set_h))
  (fn sneaky (params (h i64)) (ret bool) (effects alloc)
    (return (call (inst set_h u64) h (const u64 0) (const u64 3))))
  (fn main (params) (ret u32) (effects alloc io)
    (let v (call (inst new u64)))
    (let v1 (call (inst push u64) v (const u64 11)))
    (let x (with-vec-ref v1 (const u64 0) (r)
      (do
        (let h (const i64 0))
        (let b (call sneaky h))
        (drop b)
        (deref r))
      (const u64 0)))
    (drop x) (drop v1)
    (return (const u32 0))))
''')
    expect_conflict("unknown call argument", unk_call)

    # gvec.set_h / pop_h called with an alias handle while a loan is live.
    for label, op, returns_value in [
        ("set_h_alias",
         "(call (inst set_h u64) (get v1 buf) (const u64 0) (const u64 7))",
         True),
        ("pop_h_alias",
         "(call (inst pop_h u64) (get v1 buf) (const u64 0))",
         True),
    ]:
        path = tmp / f"neg_{label}.anl"
        stmt = f"(let r1 {op})\n        (drop r1)" if returns_value else op
        path.write_text(f'''(anl 1 (module neg_{label})
  (import "{ROOT}/lib/std/gvec.anl"
    (only Vec new push get_ref set_h pop_h))
  (fn main (params) (ret u32) (effects alloc io)
    (let v (call (inst new u64)))
    (let v1 (call (inst push u64) v (const u64 11)))
    (let x (with-vec-ref v1 (const u64 0) (r)
      (do
        {stmt}
        (deref r))
      (const u64 0)))
    (drop x) (drop v1)
    (return (const u32 0))))
''')
        expect_conflict(label, path)

    # Exclusive (with-vec-ref-mut) loan: alias reads and writes are rejected.
    exclusive_ops = [
        ("len", "(bytes.len h)"),
        ("get_u8", "(bytes.get_u8 h (const u64 16) (const u32 0))"),
        ("load_u64_le", "(bytes.load_u64_le h (const u64 8) (const u64 0))"),
        ("store_u64_le",
         "(bytes.store_u64_le h (const u64 8) (const u64 1))"),
    ]
    for name, op in exclusive_ops:
        path = tmp / f"neg_exclusive_{name}.anl"
        path.write_text(f'''(anl 1 (module neg_exclusive_{name})
  (import "{ROOT}/lib/std/gvec.anl"
    (only Vec new push get_ref get_mut))
  (fn main (params) (ret u32) (effects alloc io)
    (let v (call (inst new u64)))
    (let v1 (call (inst push u64) v (const u64 11)))
    (let h (get v1 buf))
    (let x (with-vec-ref-mut v1 (const u64 0) (r)
      (do
        (let q {op})
        (drop q)
        (write r (const u64 5))
        (deref r))
      (const u64 0)))
    (drop x) (drop v1)
    (return (const u32 0))))
''')
        expect_conflict(f"exclusive alias {name}", path)

    # Consuming std.gvec operations still reject the borrowed Vec.
    consuming = [
        ("set", "(let r2 (call (inst set u64) v1 (const u64 0) (const u64 7)))\n        (drop r2)",
         "Vec new push get_ref set", ""),
        ("push", "(let r2 (call (inst push u64) v1 (const u64 7)))\n        (drop r2)",
         "Vec new push get_ref", ""),
        ("pop", "(let r2 (call (inst pop u64) v1 (const u64 0)))\n        (drop r2)",
         "Vec new push get_ref pop", ""),
        ("clear", "(let r2 (call (inst clear u64) v1))\n        (drop r2)",
         "Vec new push get_ref clear", ""),
        ("free", "(call (inst free u64) v1)",
         "Vec new push get_ref free", ""),
        ("iter", "(let r2 (call (inst iter u64) v1))\n        (drop r2)",
         "Vec new push get_ref iter", ""),
        ("each", "(call (inst each u64) v1 (const u64 0) (fnref cb_unit))",
         "Vec new push get_ref each",
         """  (fn cb_unit (params (x u64)) (ret unit) (effects)
    (drop x)
    (return (const unit)))
"""),
        ("fold",
         "(let r2 (call (inst fold u64 u64) v1 (const u64 0) (const u64 0) (fnref cb_fold)))\n        (drop r2)",
         "Vec new push get_ref fold",
         """  (fn cb_fold (params (acc u64) (x u64)) (ret u64) (effects)
    (return (add acc x)))
"""),
    ]
    for name, stmt, imports, extra_fns in consuming:
        path = tmp / f"neg_consume_{name}.anl"
        path.write_text(f'''(anl 1 (module neg_consume_{name})
  (import "{ROOT}/lib/std/gvec.anl" (only {imports}))
{extra_fns}  (fn main (params) (ret u32) (effects alloc io)
    (let v (call (inst new u64)))
    (let v1 (call (inst push u64) v (const u64 11)))
    (let x (with-vec-ref v1 (const u64 0) (r)
      (do
        {stmt}
        (deref r))
      (const u64 0)))
    (drop x)
    (return (const u32 0))))
''')
        expect_conflict(f"consuming {name}", path)

    # Provenance through control-flow joins (Core): merged alias/fresh is
    # rejected; a local that only ever holds the fresh handle is allowed.
    core_template = '''(anlir 1
  (module {module})
  (types
    (type struct Vec (field buf i64) (field len u64) (field cap u64)))
  (functions
    (fn f
      (params (v Vec) (c bool))
      (ret i64)
      (effects alloc)
      (locals (w i64) (h i64))
      (blocks
        (block @entry
          (let %10 (const u64 0))
          (let %11 (borrow.shared !l frame $v))
          (let %0 (bytes.borrow_elem.shared u64 frame !a %11 %10))
          (let %2 (result.is-ok %0))
          (switch %2 (case true @ok) (case false @err)))
        (block @ok
          (let %3 (result.take-ok %0))
          (let %4 (copy (field $v buf)))
          (store $h %4)
          (let %17 (const u64 16))
          (let %5 (bytes.new %17))
          (let %13 (copy $c))
          (switch %13 (case true @t) (case false @e)))
        (block @t
{branch_t}
          (br @join))
        (block @e
          (store $w %5)
          (br @join))
        (block @join
          (let %7 (copy $w))
          (let %8 (const u64 8))
          (let %9 (const u64 1))
          (let %14 (bytes.store_u64_le %7 %8 %9))
          (drop %14)
          (loan.end !a)
          (loan.end !l)
          (drop $v)
          (let %15 (const i64 0))
          (return %15))
        (block @err
          (result.take-err %0)
          (loan.end !a)
          (loan.end !l)
          (drop $v)
          (let %16 (const i64 0))
          (return %16))))
    (fn main (params) (ret u32) (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 0))
          (return %0))))))
'''
    merged = tmp / "neg_merge_prov.anlir"
    merged.write_text(core_template.format(
        module="neg_merge_prov_core",
        branch_t="          (let %6 (copy $h))\n          (store $w %6)"))
    expect_conflict("control-flow merged provenance", merged)

    fresh_only = tmp / "pos_fresh_only_core.anlir"
    fresh_only.write_text(core_template.format(
        module="pos_fresh_only_core",
        branch_t="          (store $w %5)"))
    rf = run("check", fresh_only)
    if rf.returncode != 0 or rf.stderr:
        fail("fresh-only control flow check failed", rf.stderr, rf.stdout)
    rfr = run("run", fresh_only)
    if rfr.returncode != 0:
        fail("fresh-only control flow run failed", rfr.stderr, rfr.stdout)
    print("control-flow provenance ok")

print("gvec borrow alias smoke ok")
