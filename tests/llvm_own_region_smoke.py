#!/usr/bin/env python3
"""LLVM backend ownership/lifetime smoke test.

Covers region/own/shared/reborrow semantics on both the reference interpreter
and the LLVM native backend: positive parity cases (including nested drop,
partial moves, shared refcounts, dynamic regions, arrays/enums and loops),
negative compile-time rejection cases (shared immutability, borrow conflicts,
region relations/lifetimes, consumed handles), runtime check.cond failure on
both backends, IR policy checks, and ASan/LSAN plus sanitized IR builds.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = Path(os.environ.get("ANLANG") or (ROOT / "build" / "anlangc"))
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

CLANG = shutil.which("clang")
CC = shutil.which("cc") or shutil.which("gcc")
if not CLANG:
    raise SystemExit("clang missing; LLVM backend smoke requires clang")


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd, **kwargs):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **kwargs)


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


def no_core():
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except Exception:
        pass


def compiler_supports_sanitizers(workdir):
    if not CC:
        return False
    probe_c = workdir / "_san_probe.c"
    probe_o = workdir / "_san_probe"
    try:
        probe_c.write_text("int main(void) { return 0; }\n")
        p = run([CC, "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                 str(probe_c), "-o", str(probe_o)])
        return p.returncode == 0
    finally:
        probe_c.unlink(missing_ok=True)
        probe_o.unlink(missing_ok=True)


BANNED_IR = ("noalias", "nonnull", "dereferenceable", "!tbaa", "!noalias",
             "getelementptr inbounds i8", "llvm.assume")


def check_ir_policy(name, ll):
    for banned in BANNED_IR:
        if banned in ll:
            fail(f"{name}: emitted LLVM IR contains forbidden token {banned!r}")


OWN_BASIC = r'''(anlir 1 (module smoke.own_basic)
  (types (type struct pair (field left u32) (field right u32)))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (locals (p pair))
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (let %1 (const u32 9))
          (let %2 (make.struct pair (field left %0) (field right %1)))
          (let %3 (own.new %2))
          (let %4 (borrow.shared !a frame (field (deref %3) left)))
          (let %5 (copy (deref %4)))
          (print %5)
          (print " ")
          (loan.end !a)
          (let %6 (own.take %3))
          (store $p %6)
          (let %7 (copy (field $p right)))
          (print %7)
          (print "\n")
          (drop $p)
          (let %8 (const i32 0))
          (return %8))))))
'''

SHARED_REFCOUNT = r'''(anlir 1 (module smoke.shared_refcount)
  (types (type struct box (field h (own u32)) (field n u32)))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (const u32 5))
          (let %1 (own.new %0))
          (let %2 (const u32 7))
          (let %3 (make.struct box (field h %1) (field n %2)))
          (let %4 (shared.new %3))
          (let %5 (shared.clone %4))
          (let %6 (shared.clone %5))
          (let %7 (shared.clone %6))
          (let %8 (shared.borrow !a frame %7))
          (let %9 (copy (field (deref %8) n)))
          (print %9)
          (loan.end !a)
          (shared.drop %4)
          (shared.drop %5)
          (let %10 (shared.borrow !b frame %6))
          (let %11 (copy (field (deref %10) n)))
          (print " ")
          (print %11)
          (print "\n")
          (loan.end !b)
          (shared.drop %6)
          (shared.drop %7)
          (let %12 (const i32 0))
          (return %12))))))
'''

REGION_NESTED = r'''(anlir 1 (module smoke.region_nested)
  (types (type struct box (field h (own u32)) (field n u32)))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (const u32 3))
          (let %1 (own.new %0))
          (let %2 (const u32 4))
          (let %3 (make.struct box (field h %1) (field n %2)))
          (let %4 (region.open d0))
          (let %5 (region.alloc d0 %3))
          (let %6 (borrow.shared !a d0 (field (deref %5) n)))
          (let %7 (copy (deref %6)))
          (print %7)
          (loan.end !a)
          (let %8 (const u32 9))
          (let %9 (region.alloc d0 %8))
          (let %10 (borrow.shared !b d0 (deref %9)))
          (let %11 (copy (deref %10)))
          (print " ")
          (print %11)
          (loan.end !b)
          (region.close %4)
          (let %12 (region.open d1))
          (let %13 (const u32 11))
          (let %14 (region.alloc d1 %13))
          (let %15 (borrow.shared !c d1 (deref %14)))
          (let %16 (copy (deref %15)))
          (print " ")
          (print %16)
          (loan.end !c)
          (region.close %12)
          (print "\n")
          (let %17 (const i32 0))
          (return %17))))))
'''

PARTIAL_MOVE_DROP = r'''(anlir 1 (module smoke.partial_move_drop)
  (types (type struct pair (field left (own u32)) (field right (own u32))))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (locals (s pair))
      (blocks
        (block @entry
          (let %0 (const u32 11))
          (let %1 (own.new %0))
          (let %2 (const u32 22))
          (let %3 (own.new %2))
          (let %4 (make.struct pair (field left %1) (field right %3)))
          (store $s %4)
          (let %5 (move (field $s left)))
          (let %6 (own.take %5))
          (print %6)
          (print " ")
          (drop $s)
          (print "ok\n")
          (let %7 (const i32 0))
          (return %7))))))
'''

ARRAY_ENUM_DROP = r'''(anlir 1 (module smoke.array_enum_drop)
  (types (type enum box (variant one (field h (own u32))) (variant two (field n u32))))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (let %1 (own.new %0))
          (let %2 (const u32 2))
          (let %3 (own.new %2))
          (let %4 (const u32 3))
          (let %5 (own.new %4))
          (let %6 (make.array (array (own u32) 3) %1 %3 %5))
          (drop %6)
          (let %7 (const u32 44))
          (let %8 (own.new %7))
          (let %9 (make.enum box one (field h %8)))
          (drop %9)
          (let %10 (const u32 55))
          (let %11 (make.enum box two (field n %10)))
          (drop %11)
          (print "ok\n")
          (let %12 (const i32 0))
          (return %12))))))
'''

REBORROW_BORROW = r'''(anlir 1 (module smoke.reborrow_borrow)
  (functions
    (fn main
      (params)
      (ret i32)
      (effects io)
      (locals (x u32))
      (blocks
        (block @entry
          (let %0 (const u32 5))
          (store $x %0)
          (let %1 (borrow.mut !a frame $x))
          (let %2 (reborrow.mut !b frame %1))
          (let %3 (const u32 9))
          (store (deref %2) %3)
          (loan.end !b)
          (loan.end !a)
          (let %4 (borrow.shared !c frame $x))
          (let %5 (reborrow.shared !d frame %4))
          (let %6 (copy (deref %5)))
          (print %6)
          (print "\n")
          (loan.end !d)
          (loan.end !c)
          (let %7 (const i32 0))
          (return %7))))))
'''

CROSS_FUNCTION = r'''(anlir 1 (module smoke.cross_function)
  (functions
    (fn make_own
      (params)
      (ret (own u32))
      (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u32 21))
          (let %1 (own.new %0))
          (return %1))))
    (fn take_own
      (params (h (own u32)))
      (ret u32)
      (effects)
      (blocks
        (block @entry
          (let %0 (move $h))
          (let %1 (own.take %0))
          (return %1))))
    (fn read_shared
      (params (h (shared u32)))
      (ret u32)
      (effects)
      (blocks
        (block @entry
          (let %0 (move $h))
          (let %1 (shared.borrow !a frame %0))
          (let %2 (copy (deref %1)))
          (loan.end !a)
          (shared.drop %0)
          (return %2))))
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (call make_own))
          (let %1 (call take_own %0))
          (print %1)
          (print " ")
          (let %2 (const u32 34))
          (let %3 (shared.new %2))
          (let %4 (shared.clone %3))
          (let %5 (call read_shared %4))
          (print %5)
          (print "\n")
          (shared.drop %3)
          (let %6 (const i32 0))
          (return %6))))))
'''

CHECK_COND_TRUE = r'''(anlir 1 (module smoke.check_cond_true)
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io abort)
      (blocks
        (block @entry
          (let %0 (const u32 5))
          (let %1 (own.new %0))
          (let %2 (const bool true))
          (check.cond %2)
          (let %3 (own.take %1))
          (print %3)
          (print "\n")
          (let %4 (const i32 0))
          (return %4))))))
'''

LOOP_LIFECYCLE = r'''(anlir 1 (module smoke.loop_lifecycle)
  (types (type struct box (field h (own u32)) (field n u32)))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (locals (i u32) (acc u32))
      (blocks
        (block @entry
          (let %0 (const u32 0))
          (store $i %0)
          (store $acc %0)
          (let %1 (region.open d0))
          (br @loop))
        (block @loop
          (let %2 (copy $i))
          (let %3 (const u32 16))
          (let %4 (cmp lt u32 %2 %3))
          (switch %4 (case true @body) (case false @done)))
        (block @body
          (let %5 (const u32 3))
          (let %6 (own.new %5))
          (let %7 (const u32 4))
          (let %8 (make.struct box (field h %6) (field n %7)))
          (let %9 (region.alloc d0 %8))
          (let %10 (copy (field (deref %9) n)))
          (let %11 (copy $acc))
          (let %12 (arith wrap add u32 %11 %10))
          (let %13 (move $acc))
          (store $acc %12)
          (let %14 (const u32 7))
          (let %15 (shared.new %14))
          (let %16 (shared.clone %15))
          (let %17 (shared.borrow !a frame %16))
          (let %18 (copy (deref %17)))
          (let %19 (copy $acc))
          (let %20 (arith wrap add u32 %19 %18))
          (let %21 (move $acc))
          (store $acc %20)
          (loan.end !a)
          (shared.drop %16)
          (shared.drop %15)
          (let %22 (move $i))
          (let %23 (const u32 1))
          (let %24 (arith wrap add u32 %22 %23))
          (store $i %24)
          (br @loop))
        (block @done
          (region.close %1)
          (let %25 (copy $acc))
          (print %25)
          (print "\n")
          (let %26 (const i32 0))
          (return %26))))))
'''

GENERIC_DROP = r'''(anlir 1 (module smoke.generic_drop)
  (types (type struct box (field h (own u32)) (field n u32)))
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (let %1 (own.new %0))
          (let %2 (own.new %1))
          (drop %2)
          (let %3 (const u32 2))
          (let %4 (own.new %3))
          (let %5 (const u32 3))
          (let %6 (make.struct box (field h %4) (field n %5)))
          (let %7 (shared.new %6))
          (let %8 (shared.clone %7))
          (drop %8)
          (drop %7)
          (print "dropped\n")
          (let %9 (const i32 0))
          (return %9))))))
'''

VECTOR_HANDLE = r"""(anlir 1 (module smoke.vector_handle)
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io)
      (blocks
        (block @entry
          (let %0 (const u32 65))
          (let %1 (simd.splat_u8_32 %0))
          (let %2 (own.new %1))
          (let %3 (shared.new %1))
          (let %4 (shared.clone %3))
          (let %5 (own.new %4))
          (drop %5)
          (shared.drop %3)
          (let %6 (own.take %2))
          (drop %6)
          (print "vec ok\n")
          (let %7 (const i32 0))
          (return %7))))))
"""

POSITIVE = [
    ("own_basic", OWN_BASIC, "7 9\n",
     ["anl_obj_alloc_align", "anl_obj_free"]),
    ("shared_refcount", SHARED_REFCOUNT, "7 7\n",
     ["anl_shared_alloc", "anl_drop_", "atomicrmw add", "atomicrmw sub"]),
    ("region_nested", REGION_NESTED, "4 9 11\n",
     ["anl_region_open", "anl_region_push", "anl_region_close",
      "anl_drop_", "anl_obj_free"]),
    ("partial_move_drop", PARTIAL_MOVE_DROP, "11 ok\n",
     ["anl_obj_alloc_align", "anl_drop_"]),
    ("array_enum_drop", ARRAY_ENUM_DROP, "ok\n",
     ["anl_drop_", "switch i32"]),
    ("reborrow_borrow", REBORROW_BORROW, "9\n", []),
    ("cross_function", CROSS_FUNCTION, "21 34\n",
     ["anl_shared_alloc", "anl_drop_"]),
    ("check_cond_true", CHECK_COND_TRUE, "5\n",
     ["anl_obj_alloc_align", "anl_obj_free"]),
    ("loop_lifecycle", LOOP_LIFECYCLE, "176\n",
     ["atomicrmw add", "atomicrmw sub", "anl_region_push",
      "anl_region_close", "anl_drop_", "anl_shared_alloc"]),
    ("generic_drop", GENERIC_DROP, "dropped\n",
     ["anl_drop_", "atomicrmw sub"]),
    ("vector_handle", VECTOR_HANDLE, "vec ok\n",
     ["anl_obj_alloc_align(i64 32, i64 32)",
      "anl_shared_alloc(i64 32, i64 32)"]),
]

NEGATIVE = {
    "shared_store": (
        r'''(anlir 1 (module neg.shared_store)
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (const u32 1)) (let %1 (shared.new %0))
      (let %2 (const u32 2)) (store (deref %1) %2)
      (shared.drop %1) (return))))))''',
        "E_TYPE_INVALID", "shared payload is immutable"),
    "shared_field_borrow_mut": (
        r'''(anlir 1 (module neg.shared_field)
  (types (type struct box (field h u32)))
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (const u32 1)) (let %1 (make.struct box (field h %0)))
      (let %2 (shared.new %1))
      (let %3 (borrow.mut !a frame (field (deref %2) h)))
      (loan.end !a) (shared.drop %2) (return))))))''',
        "E_TYPE_INVALID", "shared payload is immutable"),
    "shared_move_payload": (
        r'''(anlir 1 (module neg.shared_move)
  (types (type struct box (field h (own u32))))
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (const u32 1)) (let %1 (own.new %0))
      (let %2 (make.struct box (field h %1))) (let %3 (shared.new %2))
      (let %4 (move (deref %3)))
      (own.drop %4) (shared.drop %3) (return))))))''',
        "E_TYPE_INVALID", "cannot move out of shared payload"),
    "shared_drop_while_borrowed": (
        r'''(anlir 1 (module neg.shared_drop_borrow)
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (const u32 1)) (let %1 (shared.new %0))
      (let %2 (shared.borrow !a frame %1))
      (let %3 (copy (deref %2)))
      (shared.drop %1) (loan.end !a) (return))))))''',
        "E_LOAN_CONFLICT", "handle cannot be consumed"),
    "own_drop_while_borrowed": (
        r'''(anlir 1 (module neg.own_drop_borrow)
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (const u32 1)) (let %1 (own.new %0))
      (let %2 (borrow.shared !a frame (deref %1)))
      (let %3 (copy (deref %2)))
      (own.drop %1) (loan.end !a) (return))))))''',
        "E_LOAN_CONFLICT", "handle cannot be consumed"),
    "own_take_while_borrowed": (
        r'''(anlir 1 (module neg.own_take_borrow)
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (const u32 1)) (let %1 (own.new %0))
      (let %2 (borrow.shared !a frame (deref %1)))
      (let %3 (copy (deref %2)))
      (let %4 (own.take %1))
      (loan.end !a) (drop %4) (return))))))''',
        "E_LOAN_CONFLICT", "handle cannot be consumed"),
    "immutable_ref_store": (
        r'''(anlir 1 (module neg.immut_store)
  (functions (fn f (params (x u32)) (ret unit) (effects)
    (blocks (block @entry
      (let %0 (borrow.shared !a frame $x))
      (let %1 (const u32 2)) (store (deref %0) %1)
      (loan.end !a) (return))))))''',
        "E_TYPE_INVALID", "immutable reference"),
    "immutable_ref_borrow_mut": (
        r'''(anlir 1 (module neg.immut_borrow)
  (functions (fn f (params (x u32)) (ret unit) (effects)
    (blocks (block @entry
      (let %0 (borrow.shared !a frame $x))
      (let %1 (borrow.mut !b frame (deref %0)))
      (loan.end !b) (loan.end !a) (return))))))''',
        "E_TYPE_INVALID", "immutable reference"),
    "shared_borrow_after_drop": (
        r'''(anlir 1 (module neg.shared_borrow_after_drop)
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (const u32 1)) (let %1 (shared.new %0))
      (shared.drop %1)
      (let %2 (shared.borrow !a frame %1))
      (loan.end !a) (return))))))''',
        "E_INIT_READ", "already consumed"),
    "shared_clone_after_drop": (
        r'''(anlir 1 (module neg.shared_clone_after_drop)
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (const u32 1)) (let %1 (shared.new %0))
      (shared.drop %1)
      (let %2 (shared.clone %1)) (shared.drop %2) (return))))))''',
        "E_INIT_READ", "already consumed"),
    "reborrow_longer_region": (
        r'''(anlir 1 (module neg.reborrow_region)
  (functions (fn f (regions r0) (params (v u32)) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (region.open d0))
      (let %1 (borrow.shared !a d0 $v))
      (let %2 (reborrow.shared !b r0 %1))
      (loan.end !b) (loan.end !a) (region.close %0) (return))))))''',
        "E_REGION_RELATION", "reborrow region is not shorter"),
    "borrow_local_into_formal": (
        r'''(anlir 1 (module neg.borrow_escape)
  (functions (fn f (regions r0) (params (v u32)) (ret unit) (effects)
    (blocks (block @entry
      (let %0 (borrow.shared !a r0 $v))
      (loan.end !a) (return))))))''',
        "E_LOAN_OUTLIVES_REGION", "borrow region outlives"),
    "region_close_while_loan": (
        r'''(anlir 1 (module neg.region_close_loan)
  (functions (fn f (params (x u32)) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (region.open d0))
      (let %1 (borrow.shared !a d0 $x))
      (region.close %0) (loan.end !a) (return))))))''',
        "E_REGION_CLOSE_LIVE", "loan is still active"),
    "region_close_live_ref": (
        r'''(anlir 1 (module neg.region_close_ref)
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (const u32 1)) (let %1 (region.open d0))
      (let %2 (region.alloc d0 %0)) (region.close %1)
      (drop %2) (return))))))''',
        "E_REGION_CLOSE_LIVE", "region closes while a reference"),
    "unconsumed_own": (
        r'''(anlir 1 (module neg.unconsumed_own)
  (functions (fn f (params) (ret unit) (effects alloc)
    (locals (x (own u32)))
    (blocks (block @entry
      (let %0 (const u32 1)) (let %1 (own.new %0))
      (store $x %1) (return))))))''',
        "E_UNCONSUMED_VALUE", "not consumed"),
    "region_not_closed": (
        r'''(anlir 1 (module neg.region_open)
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (region.open d0)) (return))))))''',
        "E_UNCONSUMED_VALUE", "region is not closed"),
    "missing_alloc_effect": (
        r'''(anlir 1 (module neg.effect)
  (functions (fn f (params) (ret unit) (effects)
    (blocks (block @entry
      (let %0 (const u32 1)) (let %1 (own.new %0))
      (drop %1) (return))))))''',
        "E_EFFECT_MISMATCH", "effect is not allowed"),
    "double_close_region": (
        r'''(anlir 1 (module neg.double_close)
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (region.open d0)) (region.close %0) (region.close %0)
      (return))))))''',
        "E_REGION_CLOSE_LIVE", "region is not open"),
    "shared_non_shareable_param": (
        r'''(anlir 1 (module neg.shared_bad_type)
  (functions (fn f (params (h (shared (ref frame u32)))) (ret unit) (effects)
    (blocks (block @entry (drop $h) (return))))))''',
        "E_TYPE_INVALID", "shared payload cannot contain references"),
    "undefined_temp": (
        r'''(anlir 1 (module neg.undefined_temp)
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry (let %0 (own.take %99)) (drop %0) (return))))))''',
        "E_UNKNOWN_NAME", "unknown temporary"),
}

CHECK_FAIL_FALSE = r'''(anlir 1 (module neg.check_cond_false)
  (functions
    (fn main
      (params)
      (ret i32)
      (effects alloc io abort)
      (blocks
        (block @entry
          (let %0 (const u32 5))
          (let %1 (own.new %0))
          (let %2 (const bool false))
          (check.cond %2)
          (own.drop %1)
          (let %3 (const i32 0))
          (return %3))))))
'''


def test_positive(tmp, name, src, expected, needles, do_sanitized):
    path = tmp / f"{name}.anlir"
    path.write_text(src)
    checked = run([str(ANLANG), "check", str(path)])
    if checked.returncode != 0 or checked.stderr:
        fail(f"{name}: check failed", checked.stdout, checked.stderr)

    interp = run([str(ANLANG), "run", str(path)])
    want = expected.encode("utf-8")
    if interp.returncode != 0 or interp.stderr:
        fail(f"{name}: interpreter failed", interp.stdout, interp.stderr)
    if interp.stdout != want + b"0\n":
        fail(f"{name}: interpreter output mismatch",
             f"got={interp.stdout!r} want={want + b'0\\n'!r}")

    ll_path = tmp / f"{name}.ll"
    emitted = run([str(ANLANG), "emit-llvm", str(path), str(ll_path)])
    if emitted.returncode != 0 or emitted.stderr:
        fail(f"{name}: emit-llvm failed", emitted.stdout, emitted.stderr)
    ll = ll_path.read_text(encoding="utf-8")
    check_ir_policy(name, ll)
    for needle in needles:
        if needle not in ll:
            fail(f"{name}: emitted IR missing {needle!r}")

    exe = tmp / name
    built = run([CLANG, "-O2", "-g", str(ll_path), "-o", str(exe)])
    if built.returncode != 0:
        fail(f"{name}: clang build failed", built.stdout, built.stderr)

    native = run([str(exe)])
    if native.returncode != 0 or native.stderr:
        fail(f"{name}: native run failed", f"rc={native.returncode}",
             native.stdout, native.stderr)
    if native.stdout != want:
        fail(f"{name}: native output mismatch",
             f"got={native.stdout!r} want={want!r}")

    leaked = run([str(exe)], env=asan_env())
    if leaked.returncode != 0 or leaked.stdout != want:
        fail(f"{name}: ASan/LSAN run mismatch", f"rc={leaked.returncode}",
             leaked.stdout, leaked.stderr)
    check_sanitizer(f"{name} ASan/LSAN", leaked.stderr)

    if do_sanitized:
        san_obj = tmp / f"{name}.san.o"
        san_exe = tmp / f"{name}.san"
        cobj = run([CLANG, "-O1", "-g", "-fsanitize=address,undefined",
                    "-fno-omit-frame-pointer", "-c", "-x", "ir",
                    str(ll_path), "-o", str(san_obj)])
        if cobj.returncode != 0:
            fail(f"{name}: sanitized IR compile failed", cobj.stdout, cobj.stderr)
        linked = run([CC, "-fsanitize=address,undefined",
                      "-fno-omit-frame-pointer", str(san_obj),
                      "-lz", "-ldl", "-lm", "-lpthread", "-o", str(san_exe)])
        if linked.returncode != 0:
            fail(f"{name}: sanitized link failed", linked.stdout, linked.stderr)
        san = run([str(san_exe)])
        if san.returncode != 0 or san.stdout != want:
            fail(f"{name}: sanitized run mismatch", f"rc={san.returncode}",
                 san.stdout, san.stderr)
        check_sanitizer(f"{name} sanitized", san.stderr)


def test_negative(tmp, name, src, code, message):
    path = tmp / f"{name}.anlir"
    path.write_text(src)
    checked = run([str(ANLANG), "check", str(path)])
    out = (checked.stdout + checked.stderr).decode("utf-8", "replace")
    if checked.returncode == 0:
        fail(f"{name}: expected compile-time rejection", out)
    if code not in out or message not in out:
        fail(f"{name}: missing expected diagnostic",
             f"want code={code!r} message={message!r}", out)

    ll_path = tmp / f"{name}.ll"
    emitted = run([str(ANLANG), "emit-llvm", str(path), str(ll_path)])
    if emitted.returncode == 0:
        fail(f"{name}: emit-llvm accepted rejected program")
    if ll_path.exists():
        fail(f"{name}: emit-llvm produced output for rejected program")


def test_runtime_check_false(tmp):
    path = tmp / "check_cond_false.anlir"
    path.write_text(CHECK_FAIL_FALSE)
    checked = run([str(ANLANG), "check", str(path)])
    if checked.returncode != 0 or checked.stderr:
        fail("check_cond_false: check failed", checked.stdout, checked.stderr)

    interp = run([str(ANLANG), "run", str(path)])
    ierr = interp.stderr.decode("utf-8", "replace")
    if interp.returncode == 0 or "contract check failed" not in ierr:
        fail("check_cond_false: interpreter did not fail contract check",
             f"rc={interp.returncode}", interp.stdout, interp.stderr)
    if interp.stdout:
        fail("check_cond_false: interpreter produced stdout before failure",
             interp.stdout)

    ll_path = tmp / "check_cond_false.ll"
    emitted = run([str(ANLANG), "emit-llvm", str(path), str(ll_path)])
    if emitted.returncode != 0 or emitted.stderr:
        fail("check_cond_false: emit-llvm failed", emitted.stdout, emitted.stderr)
    check_ir_policy("check_cond_false", ll_path.read_text(encoding="utf-8"))

    exe = tmp / "check_cond_false"
    built = run([CLANG, "-O2", str(ll_path), "-o", str(exe)])
    if built.returncode != 0:
        fail("check_cond_false: clang build failed", built.stdout, built.stderr)
    native = run([str(exe)], preexec_fn=no_core)
    if native.returncode == 0:
        fail("check_cond_false: native check.cond did not fail",
             native.stdout, native.stderr)
    if native.stdout:
        fail("check_cond_false: native produced stdout before failing",
             native.stdout)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="anl-own-region-"))
    try:
        do_sanitized = compiler_supports_sanitizers(tmp)
        if not do_sanitized:
            fail("no working C compiler sanitizer runtime for ASan/UBSan")
        for name, src, expected, needles in POSITIVE:
            test_positive(tmp, name, src, expected, needles, do_sanitized)
        for name, (src, code, message) in NEGATIVE.items():
            test_negative(tmp, name, src, code, message)
        test_runtime_check_false(tmp)
        print(f"llvm own region smoke ok: {len(POSITIVE)} positive "
              f"(interpreter/native/ASan/UBSan), {len(NEGATIVE)} negative, "
              f"1 runtime check.cond failure")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
