#!/usr/bin/env python3
"""Verify the std.mem arena sub-surface on interpreter and native backends."""
import os, subprocess, sys, tempfile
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
                   "SUMMARY: AddressSanitizer", "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


tmp = Path(tempfile.mkdtemp(prefix="anlmemarena-"))
src = tmp / "mem_arena.anl"
src.write_text(f'''(anl 1 (module mem_arena_test)
  (import "{ROOT}/anlang/lib/std/mem.anl"
    (only arena_new arena_alloc arena_reset arena_used arena_checkpoint arena_restore arena_free))
  (import "{ROOT}/anlang/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i64))
  (import "{ROOT}/anlang/lib/std/string.anl" (only print_string println_string))
  (import "{ROOT}/anlang/lib/std/io.anl" (only println_u64))
  (fn main (params) (ret u32) (effects io alloc abort)
    ; default arena: offsets, usage, checkpoint/restore, space reuse
    (let a (call arena_new (const u64 0)))
    (call assert_true (gt a (const i64 0)))
    (call assert_eq_u64 (call arena_used a) (const u64 0))
    (call assert_eq_u64 (call arena_checkpoint a) (const u64 32))
    (call println_string "arena_new ok")

    (let p1 (call arena_alloc a (const u64 24) (const u64 8)))
    (call assert_eq_u64 p1 (const u64 32))
    (call assert_eq_u64 (call arena_used a) (const u64 24))
    (let p2 (call arena_alloc a (const u64 5) (const u64 1)))
    (call assert_eq_u64 p2 (const u64 56))
    (call assert_eq_u64 (call arena_used a) (const u64 29))
    (call assert_true (gt p2 p1))
    (let mark (call arena_checkpoint a))
    (call assert_eq_u64 mark (const u64 61))
    (let p3 (call arena_alloc a (const u64 16) (const u64 16)))
    (call assert_eq_u64 p3 (const u64 64))
    (call assert_eq_u64 (call arena_used a) (const u64 48))
    (call assert_true (gt p3 p2))
    (call assert_true (call arena_restore a mark))
    (call assert_eq_u64 (call arena_used a) (const u64 29))
    (let p4 (call arena_alloc a (const u64 1) (const u64 8)))
    (call assert_eq_u64 p4 (const u64 64))
    (call assert_eq_u64 (call arena_used a) (const u64 33))
    (call print_string "p1=") (call println_u64 p1)
    (call print_string "p2=") (call println_u64 p2)
    (call print_string "p3=") (call println_u64 p3)
    (call print_string "p4=") (call println_u64 p4)
    (call print_string "used_after_restore=") (call println_u64 (call arena_used a))
    (call println_string "arena_basic ok")

    ; alignment values 1, 2, 4, 8, 16
    (let b (call arena_new (const u64 0)))
    (call assert_true (gt b (const i64 0)))
    (let a1 (call arena_alloc b (const u64 1) (const u64 1)))
    (call assert_eq_u64 a1 (const u64 32))
    (call assert_eq_u64 (band a1 (const u64 0)) (const u64 0))
    (let a2 (call arena_alloc b (const u64 1) (const u64 2)))
    (call assert_eq_u64 a2 (const u64 34))
    (call assert_eq_u64 (band a2 (const u64 1)) (const u64 0))
    (let a4 (call arena_alloc b (const u64 1) (const u64 4)))
    (call assert_eq_u64 a4 (const u64 36))
    (call assert_eq_u64 (band a4 (const u64 3)) (const u64 0))
    (let a8 (call arena_alloc b (const u64 1) (const u64 8)))
    (call assert_eq_u64 a8 (const u64 40))
    (call assert_eq_u64 (band a8 (const u64 7)) (const u64 0))
    (let a16 (call arena_alloc b (const u64 1) (const u64 16)))
    (call assert_eq_u64 a16 (const u64 48))
    (call assert_eq_u64 (band a16 (const u64 15)) (const u64 0))
    (call assert_eq_u64 (call arena_used b) (const u64 17))
    (call print_string "align1=") (call println_u64 a1)
    (call print_string "align2=") (call println_u64 a2)
    (call print_string "align4=") (call println_u64 a4)
    (call print_string "align8=") (call println_u64 a8)
    (call print_string "align16=") (call println_u64 a16)
    (call print_string "used_align=") (call println_u64 (call arena_used b))
    (call println_string "arena_align ok")

    ; reset keeps capacity and old bytes; reallocation reuses offset 32
    (call assert_true (bytes.store_u64_le b a1 (const u64 42)))
    (call assert_true (call arena_reset b))
    (call assert_eq_u64 (call arena_used b) (const u64 0))
    (call assert_eq_u64 (call arena_checkpoint b) (const u64 32))
    (let r1 (call arena_alloc b (const u64 8) (const u64 8)))
    (call assert_eq_u64 r1 (const u64 32))
    (call assert_eq_u64 (bytes.load_u64_le b r1 (const u64 0)) (const u64 42))
    (call println_string "arena_reset ok")

    ; nested checkpoint/restore in LIFO order and bogus marks
    (let mark1 (call arena_checkpoint b))
    (call assert_eq_u64 mark1 (const u64 40))
    (let c1 (call arena_alloc b (const u64 16) (const u64 16)))
    (call assert_eq_u64 c1 (const u64 48))
    (let mark2 (call arena_checkpoint b))
    (call assert_eq_u64 mark2 (const u64 64))
    (let c2 (call arena_alloc b (const u64 1) (const u64 1)))
    (call assert_eq_u64 c2 (const u64 64))
    (call assert_eq_u64 (call arena_used b) (const u64 33))
    (call assert_true (call arena_restore b mark2))
    (call assert_eq_u64 (call arena_used b) (const u64 32))
    (call assert_true (call arena_restore b mark1))
    (call assert_eq_u64 (call arena_used b) (const u64 8))
    (call assert_true (call arena_restore b mark1))
    (call assert_false (call arena_restore b (const u64 0)))
    (call assert_false (call arena_restore b (const u64 31)))
    (call assert_false (call arena_restore b (const u64 41)))
    (call assert_eq_u64 (call arena_used b) (const u64 8))
    (let r2 (call arena_alloc b (const u64 1) (const u64 16)))
    (call assert_eq_u64 r2 (const u64 48))
    (call assert_eq_u64 (call arena_used b) (const u64 17))
    (call println_string "arena_nested_restore ok")

    ; capacity doubling at 256 -> 512 -> 1024
    (let g (call arena_new (const u64 256)))
    (call assert_true (gt g (const i64 0)))
    (let g1 (call arena_alloc g (const u64 200) (const u64 1)))
    (call assert_eq_u64 g1 (const u64 32))
    (let g2 (call arena_alloc g (const u64 100) (const u64 1)))
    (call assert_eq_u64 g2 (const u64 232))
    (call assert_eq_u64 (call arena_used g) (const u64 300))
    (let g3 (call arena_alloc g (const u64 300) (const u64 1)))
    (call assert_eq_u64 g3 (const u64 332))
    (call assert_eq_u64 (call arena_used g) (const u64 600))
    (call println_string "arena_growth ok")

    ; negative and boundary cases leave state untouched
    (call assert_eq_u64 (call arena_alloc g (const u64 8) (const u64 0)) (const u64 0))
    (call assert_eq_u64 (call arena_alloc g (const u64 8) (const u64 3)) (const u64 0))
    (call assert_eq_u64 (call arena_alloc g (const u64 8) (const u64 7)) (const u64 0))
    (call assert_eq_u64 (call arena_alloc g (const u64 8) (const u64 32)) (const u64 0))
    (call assert_eq_u64 (call arena_alloc g (const u64 8) (const u64 64)) (const u64 0))
    (call assert_eq_u64 (call arena_alloc g (const u64 0) (const u64 8)) (const u64 0))
    (call assert_eq_u64 (call arena_alloc g (const u64 16777217) (const u64 1)) (const u64 0))
    (call assert_eq_u64 (call arena_alloc g (const u64 18446744073709551615) (const u64 16)) (const u64 0))
    (call assert_eq_i64 (call arena_new (const u64 16777217)) (const i64 0))
    (call assert_eq_u64 (call arena_used g) (const u64 600))
    (call assert_false (call arena_restore g (const u64 0)))
    (call assert_false (call arena_restore g (const u64 31)))
    (call assert_false (call arena_restore g (const u64 633)))
    (call assert_eq_u64 (call arena_used g) (const u64 600))
    (call println_string "arena_negatives ok")

    ; forged, zero and negative handles fail without touching memory
    (let fake (bytes.new (const u64 64)))
    (call assert_true (gt fake (const i64 0)))
    (call assert_eq_u64 (call arena_used fake) (const u64 0))
    (call assert_eq_u64 (call arena_checkpoint fake) (const u64 0))
    (call assert_eq_u64 (call arena_alloc fake (const u64 8) (const u64 8)) (const u64 0))
    (call assert_false (call arena_reset fake))
    (call assert_false (call arena_restore fake (const u64 32)))
    (call assert_false (call arena_free fake))
    (bytes.free fake)
    (call assert_eq_u64 (call arena_used (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call arena_checkpoint (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call arena_alloc (const i64 0) (const u64 1) (const u64 1)) (const u64 0))
    (call assert_false (call arena_reset (const i64 0)))
    (call assert_false (call arena_restore (const i64 0) (const u64 32)))
    (call assert_false (call arena_free (const i64 0)))
    (call assert_eq_u64 (call arena_used (const i64 -1)) (const u64 0))
    (call assert_eq_u64 (call arena_checkpoint (const i64 -1)) (const u64 0))
    (call assert_eq_u64 (call arena_alloc (const i64 -1) (const u64 1) (const u64 1)) (const u64 0))
    (call assert_false (call arena_reset (const i64 -1)))
    (call assert_false (call arena_restore (const i64 -1) (const u64 32)))
    (call assert_false (call arena_free (const i64 -1)))
    (call println_string "arena_invalid ok")

    ; free invalidates stored handles and rejects double free
    (call assert_true (call arena_free g))
    (call assert_eq_u64 (call arena_used g) (const u64 0))
    (call assert_eq_u64 (call arena_checkpoint g) (const u64 0))
    (call assert_eq_u64 (call arena_alloc g (const u64 8) (const u64 8)) (const u64 0))
    (call assert_false (call arena_reset g))
    (call assert_false (call arena_restore g (const u64 32)))
    (call assert_false (call arena_free g))
    (call assert_true (call arena_free b))
    (call assert_eq_u64 (call arena_used b) (const u64 0))
    (call assert_false (call arena_free b))
    (call assert_true (call arena_free a))
    (call assert_false (call arena_free a))
    (call println_string "arena_free_stale ok")

    (call println_string "mem arena smoke ok")
    (return (const u32 0))))
''')

expected = b"""arena_new ok
p1=32
p2=56
p3=64
p4=64
used_after_restore=33
arena_basic ok
align1=32
align2=34
align4=36
align8=40
align16=48
used_align=17
arena_align ok
arena_reset ok
arena_nested_restore ok
arena_growth ok
arena_negatives ok
arena_invalid ok
arena_free_stale ok
mem arena smoke ok
"""

checked = run([str(ANLANG), "check", str(src)])
if checked.returncode != 0 or checked.stderr.strip():
    fail("mem arena: check failed", checked.stdout, checked.stderr)

interp = run([str(ANLANG), "run", str(src)])
iout = interp.stdout
if iout == expected + b"0\n":
    iout = expected
if interp.returncode != 0 or interp.stderr.strip():
    fail("mem arena: interpreter failed",
         f"rc={interp.returncode}", f"stdout={iout!r}", f"stderr={interp.stderr!r}")
if iout != expected:
    fail("mem arena: interpreter output mismatch",
         f"stdout={iout!r}", f"expected={expected!r}")

exe = tmp / "mem_arena"
built = run([str(ANLANG), "build", str(src), "-o", str(exe)])
if built.returncode != 0 or built.stderr.strip():
    fail("mem arena: native build failed", built.stdout, built.stderr)

native = run([str(exe)], env=asan_env())
check_sanitizer("mem arena", native.stderr)
nout = native.stdout
if nout == expected + b"0\n":
    nout = expected
if native.returncode != 0 or native.stderr.strip():
    fail("mem arena: native failed",
         f"rc={native.returncode}", f"stdout={nout!r}", f"stderr={native.stderr!r}")
if nout != iout:
    fail("mem arena: interpreter/native stdout mismatch",
         f"interpreter={iout!r}", f"native={nout!r}")

print("mem arena smoke ok")
