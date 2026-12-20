#!/usr/bin/env python3
"""Verify the std.mem generational handle-table sub-surface on both backends."""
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


tmp = Path(tempfile.mkdtemp(prefix="anlmemhandles-"))
src = tmp / "mem_handles.anl"
src.write_text(f'''(anl 1 (module mem_handles_test)
  (import "{ROOT}/anlang/lib/std/mem.anl"
    (only hslot_new hslot_alloc hslot_resolve hslot_free hslot_live_count hslot_destroy next_generation arena_new arena_free))
  (import "{ROOT}/anlang/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i64 assert_eq_u32 assert_eq_bool))
  (import "{ROOT}/anlang/lib/std/string.anl" (only print_string println_string))
  (import "{ROOT}/anlang/lib/std/io.anl" (only println_u64 println_bool))
  (fn main (params) (ret u32) (effects io alloc abort)
    ; default handle table: handle encoding, payload access, free, stale generation
    (let t (call hslot_new (const u64 0)))
    (call assert_true (gt t (const i64 0)))
    (call assert_eq_i64 (call hslot_new (const u64 1048577)) (const i64 0))
    (call assert_eq_u64 (call hslot_live_count t) (const u64 0))
    (call println_string "handles_new ok")
    (call print_string "cap_too_large=") (call println_u64 (const u64 0))

    (let h1 (call hslot_alloc t (const u64 16)))
    (call assert_true (ne h1 (const u64 0)))
    (call assert_eq_u64 (band h1 (const u64 4294967295)) (const u64 1))
    (call assert_eq_u64 (shr h1 (const u64 32)) (const u64 1))
    (let off1 (call hslot_resolve t h1))
    (call assert_eq_u64 off1 (const u64 320))
    (call assert_true (bytes.store_u64_le t off1 (const u64 42)))
    (call assert_true (bytes.store_u64_le t (add off1 (const u64 8)) (const u64 99)))
    (call assert_eq_u64 (bytes.load_u64_le t off1 (const u64 0)) (const u64 42))
    (call assert_eq_u64 (call hslot_live_count t) (const u64 1))
    (call print_string "h1_low=") (call println_u64 (band h1 (const u64 4294967295)))
    (call print_string "h1_gen=") (call println_u64 (shr h1 (const u64 32)))
    (call print_string "payload_off=") (call println_u64 off1)
    (call print_string "payload_value=") (call println_u64 (bytes.load_u64_le t off1 (const u64 0)))
    (call print_string "live_after_alloc=") (call println_u64 (call hslot_live_count t))

    (call assert_true (call hslot_free t h1))
    (call assert_eq_u64 (call hslot_live_count t) (const u64 0))
    (call assert_eq_u64 (call hslot_resolve t h1) (const u64 0))
    (call assert_false (call hslot_free t h1))
    (call print_string "stale_resolve=") (call println_u64 (call hslot_resolve t h1))
    (call print_string "double_free=") (call println_bool (call hslot_free t h1))
    (call print_string "live_after_free=") (call println_u64 (call hslot_live_count t))

    (let h2 (call hslot_alloc t (const u64 16)))
    (call assert_true (ne h2 (const u64 0)))
    (call assert_eq_u64 (band h2 (const u64 4294967295)) (const u64 1))
    (call assert_eq_u64 (shr h2 (const u64 32)) (const u64 2))
    (let off2 (call hslot_resolve t h2))
    (call assert_eq_u64 off2 (const u64 336))
    (call assert_eq_u64 (call hslot_resolve t h1) (const u64 0))
    (call assert_true (bytes.store_u64_le t off2 (const u64 99)))
    (call assert_eq_u64 (bytes.load_u64_le t off2 (const u64 0)) (const u64 99))
    (call assert_eq_u64 (call hslot_live_count t) (const u64 1))
    (call print_string "reuse_gen=") (call println_u64 (shr h2 (const u64 32)))
    (call print_string "reuse_off=") (call println_u64 off2)
    (call print_string "old_handle_after_reuse=") (call println_u64 (call hslot_resolve t h1))
    (call print_string "live_after_reuse=") (call println_u64 (call hslot_live_count t))
    (call assert_true (call hslot_free t h2))
    (call assert_true (call hslot_destroy t))
    (call println_string "handles_stale ok")

    ; bounded table: full at 8 slots, free one, reuse same slot with bumped generation
    (let tf (call hslot_new (const u64 0)))
    (call assert_true (gt tf (const i64 0)))
    (let f0 (call hslot_alloc tf (const u64 8)))
    (let f1 (call hslot_alloc tf (const u64 8)))
    (let f2 (call hslot_alloc tf (const u64 8)))
    (let f3 (call hslot_alloc tf (const u64 8)))
    (let f4 (call hslot_alloc tf (const u64 8)))
    (let f5 (call hslot_alloc tf (const u64 8)))
    (let f6 (call hslot_alloc tf (const u64 8)))
    (let f7 (call hslot_alloc tf (const u64 8)))
    (call assert_true (ne f0 (const u64 0)))
    (call assert_true (ne f1 (const u64 0)))
    (call assert_true (ne f2 (const u64 0)))
    (call assert_true (ne f3 (const u64 0)))
    (call assert_true (ne f4 (const u64 0)))
    (call assert_true (ne f5 (const u64 0)))
    (call assert_true (ne f6 (const u64 0)))
    (call assert_true (ne f7 (const u64 0)))
    (call assert_eq_u64 (call hslot_live_count tf) (const u64 8))
    (call print_string "live_full=") (call println_u64 (call hslot_live_count tf))
    (call assert_eq_u64 (call hslot_alloc tf (const u64 8)) (const u64 0))
    (call assert_eq_u64 (call hslot_live_count tf) (const u64 8))
    (call print_string "ninth_alloc=") (call println_u64 (call hslot_alloc tf (const u64 8)))
    (call assert_true (call hslot_free tf f3))
    (call assert_eq_u64 (call hslot_live_count tf) (const u64 7))
    (call print_string "live_seven=") (call println_u64 (call hslot_live_count tf))
    (let f3b (call hslot_alloc tf (const u64 8)))
    (call assert_true (ne f3b (const u64 0)))
    (call assert_eq_u64 (band f3b (const u64 4294967295)) (const u64 4))
    (call assert_eq_u64 (shr f3b (const u64 32)) (const u64 2))
    (call assert_eq_u64 (call hslot_resolve tf f3) (const u64 0))
    (call assert_true (ne (call hslot_resolve tf f3b) (const u64 0)))
    (call assert_eq_u64 (call hslot_live_count tf) (const u64 8))
    (call print_string "reused_low=") (call println_u64 (band f3b (const u64 4294967295)))
    (call print_string "refill_gen=") (call println_u64 (shr f3b (const u64 32)))
    (call print_string "refill_old_resolve=") (call println_u64 (call hslot_resolve tf f3))
    (call print_string "live_refilled=") (call println_u64 (call hslot_live_count tf))
    (call assert_true (call hslot_free tf f0))
    (call assert_true (call hslot_free tf f1))
    (call assert_true (call hslot_free tf f2))
    (call assert_true (call hslot_free tf f3b))
    (call assert_true (call hslot_free tf f4))
    (call assert_true (call hslot_free tf f5))
    (call assert_true (call hslot_free tf f6))
    (call assert_true (call hslot_free tf f7))
    (call assert_eq_u64 (call hslot_live_count tf) (const u64 0))
    (call assert_true (call hslot_destroy tf))
    (call println_string "handles_full ok")

    ; non-power-of-two capacity rounds up to 16 slots
    (let tr (call hslot_new (const u64 9)))
    (call assert_true (gt tr (const i64 0)))
    (let r0 (call hslot_alloc tr (const u64 8)))
    (let r1 (call hslot_alloc tr (const u64 8)))
    (let r2 (call hslot_alloc tr (const u64 8)))
    (let r3 (call hslot_alloc tr (const u64 8)))
    (let r4 (call hslot_alloc tr (const u64 8)))
    (let r5 (call hslot_alloc tr (const u64 8)))
    (let r6 (call hslot_alloc tr (const u64 8)))
    (let r7 (call hslot_alloc tr (const u64 8)))
    (let r8 (call hslot_alloc tr (const u64 8)))
    (let r9 (call hslot_alloc tr (const u64 8)))
    (let r10 (call hslot_alloc tr (const u64 8)))
    (let r11 (call hslot_alloc tr (const u64 8)))
    (let r12 (call hslot_alloc tr (const u64 8)))
    (let r13 (call hslot_alloc tr (const u64 8)))
    (let r14 (call hslot_alloc tr (const u64 8)))
    (let r15 (call hslot_alloc tr (const u64 8)))
    (call assert_true (ne r0 (const u64 0)))
    (call assert_true (ne r1 (const u64 0)))
    (call assert_true (ne r2 (const u64 0)))
    (call assert_true (ne r3 (const u64 0)))
    (call assert_true (ne r4 (const u64 0)))
    (call assert_true (ne r5 (const u64 0)))
    (call assert_true (ne r6 (const u64 0)))
    (call assert_true (ne r7 (const u64 0)))
    (call assert_true (ne r8 (const u64 0)))
    (call assert_true (ne r9 (const u64 0)))
    (call assert_true (ne r10 (const u64 0)))
    (call assert_true (ne r11 (const u64 0)))
    (call assert_true (ne r12 (const u64 0)))
    (call assert_true (ne r13 (const u64 0)))
    (call assert_true (ne r14 (const u64 0)))
    (call assert_true (ne r15 (const u64 0)))
    (call assert_eq_u64 (call hslot_live_count tr) (const u64 16))
    (call assert_eq_u64 (call hslot_alloc tr (const u64 8)) (const u64 0))
    (call print_string "rounded_live=") (call println_u64 (call hslot_live_count tr))
    (call print_string "rounded_seventeenth=") (call println_u64 (call hslot_alloc tr (const u64 8)))
    (call assert_true (call hslot_destroy tr))
    (call println_string "handles_round ok")

    ; bogus, tampered, out-of-range and cross-type handles fail without touching state
    (let tb (call hslot_new (const u64 8)))
    (call assert_true (gt tb (const i64 0)))
    (let hb (call hslot_alloc tb (const u64 8)))
    (call assert_true (ne hb (const u64 0)))
    (call assert_eq_u64 (call hslot_alloc tb (const u64 0)) (const u64 0))
    (call assert_eq_u64 (call hslot_resolve tb (const u64 0)) (const u64 0))
    (call assert_false (call hslot_free tb (const u64 0)))
    (let low_zero (shl (const u64 1) (const u64 32)))
    (let low_oob (bor (shl (const u64 1) (const u64 32)) (const u64 9)))
    (let low_far (bor (shl (const u64 1) (const u64 32)) (const u64 107)))
    (call assert_eq_u64 (call hslot_resolve tb low_zero) (const u64 0))
    (call assert_false (call hslot_free tb low_zero))
    (call assert_eq_u64 (call hslot_resolve tb low_oob) (const u64 0))
    (call assert_false (call hslot_free tb low_oob))
    (call assert_eq_u64 (call hslot_resolve tb low_far) (const u64 0))
    (call assert_false (call hslot_free tb low_far))
    (let tampered (bxor hb (shl (const u64 1) (const u64 32))))
    (call assert_eq_u64 (call hslot_resolve tb tampered) (const u64 0))
    (call assert_false (call hslot_free tb tampered))
    (call assert_eq_u64 (call hslot_live_count tb) (const u64 1))
    (call assert_true (ne (call hslot_resolve tb hb) (const u64 0)))
    (call print_string "bogus_resolve=") (call println_u64 (call hslot_resolve tb tampered))
    (call print_string "bogus_free=") (call println_bool (call hslot_free tb tampered))
    (call print_string "bogus_low_zero=") (call println_u64 (call hslot_resolve tb low_zero))
    (call print_string "bogus_low_oob=") (call println_u64 (call hslot_resolve tb low_oob))
    (call print_string "bogus_live=") (call println_u64 (call hslot_live_count tb))

    (let fake (bytes.new (const u64 64)))
    (call assert_true (gt fake (const i64 0)))
    (call assert_eq_u64 (call hslot_live_count fake) (const u64 0))
    (call assert_eq_u64 (call hslot_alloc fake (const u64 8)) (const u64 0))
    (call assert_eq_u64 (call hslot_resolve fake hb) (const u64 0))
    (call assert_false (call hslot_free fake hb))
    (call assert_false (call hslot_destroy fake))
    (let fake_live (call hslot_live_count fake))
    (bytes.free fake)
    (call assert_eq_u64 (call hslot_live_count (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call hslot_alloc (const i64 0) (const u64 8)) (const u64 0))
    (call assert_eq_u64 (call hslot_resolve (const i64 -1) hb) (const u64 0))
    (call assert_false (call hslot_free (const i64 -1) hb))
    (call assert_false (call hslot_destroy (const i64 -1)))
    (call print_string "fake_live=") (call println_u64 fake_live)

    (let ar (call arena_new (const u64 0)))
    (call assert_true (gt ar (const i64 0)))
    (call assert_eq_u64 (call hslot_live_count ar) (const u64 0))
    (call assert_eq_u64 (call hslot_alloc ar (const u64 8)) (const u64 0))
    (call assert_eq_u64 (call hslot_resolve ar hb) (const u64 0))
    (call assert_false (call hslot_free ar hb))
    (call assert_false (call hslot_destroy ar))
    (let cross_destroy (call hslot_destroy ar))
    (call assert_true (call arena_free ar))
    (call print_string "cross_type_destroy=") (call println_bool cross_destroy)
    (call assert_true (call hslot_free tb hb))
    (call assert_true (call hslot_destroy tb))
    (call println_string "handles_bogus ok")

    ; payload area growth, offsets, overflow checks leave state intact
    (let tp (call hslot_new (const u64 8)))
    (call assert_true (gt tp (const i64 0)))
    (let p1 (call hslot_alloc tp (const u64 200)))
    (call assert_true (ne p1 (const u64 0)))
    (let o1 (call hslot_resolve tp p1))
    (call assert_eq_u64 o1 (const u64 320))
    (let p2 (call hslot_alloc tp (const u64 100)))
    (call assert_true (ne p2 (const u64 0)))
    (let o2 (call hslot_resolve tp p2))
    (call assert_eq_u64 o2 (const u64 520))
    (let p3 (call hslot_alloc tp (const u64 300)))
    (call assert_true (ne p3 (const u64 0)))
    (let o3 (call hslot_resolve tp p3))
    (call assert_eq_u64 o3 (const u64 624))
    (call assert_true (bytes.store_u64_le tp o3 (const u64 123)))
    (call assert_eq_u64 (bytes.load_u64_le tp o3 (const u64 0)) (const u64 123))
    (call print_string "payload_off1=") (call println_u64 o1)
    (call print_string "payload_off2=") (call println_u64 o2)
    (call print_string "payload_off3=") (call println_u64 o3)
    (call print_string "payload_readback=") (call println_u64 (bytes.load_u64_le tp o3 (const u64 0)))

    (call assert_eq_u64 (call hslot_alloc tp (const u64 16777217)) (const u64 0))
    (call assert_eq_u64 (call hslot_live_count tp) (const u64 3))
    (call assert_eq_u64 (call hslot_alloc tp (const u64 18446744073709551615)) (const u64 0))
    (call assert_eq_u64 (call hslot_live_count tp) (const u64 3))
    (call assert_eq_u64 (call hslot_resolve tp p1) o1)
    (call print_string "oversize_alloc=") (call println_u64 (call hslot_alloc tp (const u64 16777217)))
    (call print_string "overflow_alloc=") (call println_u64 (call hslot_alloc tp (const u64 18446744073709551615)))
    (call print_string "live_after_failed_payload=") (call println_u64 (call hslot_live_count tp))
    (call assert_true (call hslot_destroy tp))
    (call println_string "handles_payload ok")

    ; payload capacity limit: one full 16 MiB allocation succeeds, the next fails
    (let tm (call hslot_new (const u64 8)))
    (call assert_true (gt tm (const i64 0)))
    (let hm (call hslot_alloc tm (const u64 16777216)))
    (call assert_true (ne hm (const u64 0)))
    (call assert_true (ne (call hslot_resolve tm hm) (const u64 0)))
    (call assert_eq_u64 (call hslot_live_count tm) (const u64 1))
    (call assert_eq_u64 (call hslot_alloc tm (const u64 1)) (const u64 0))
    (call assert_eq_u64 (call hslot_live_count tm) (const u64 1))
    (call print_string "max_full_ok=") (call println_bool (ne hm (const u64 0)))
    (call print_string "max_second_alloc=") (call println_u64 (call hslot_alloc tm (const u64 1)))
    (call print_string "max_live=") (call println_u64 (call hslot_live_count tm))
    (call assert_true (call hslot_free tm hm))
    (call assert_true (call hslot_destroy tm))
    (call println_string "handles_max ok")

    ; next_generation wrap rules and nonzero high generation on handles
    (call assert_eq_u32 (call next_generation (const u32 4294967295)) (const u32 1))
    (call assert_eq_u32 (call next_generation (const u32 0)) (const u32 1))
    (call assert_eq_u32 (call next_generation (const u32 7)) (const u32 8))
    (call print_string "nextgen_wrap=") (call println_u64 (cast wrap u64 (call next_generation (const u32 4294967295))))
    (call print_string "nextgen_zero=") (call println_u64 (cast wrap u64 (call next_generation (const u32 0))))
    (call print_string "nextgen_seven=") (call println_u64 (cast wrap u64 (call next_generation (const u32 7))))
    (call assert_true (ne (shr h1 (const u64 32)) (const u64 0)))
    (call assert_true (ne (shr h2 (const u64 32)) (const u64 0)))
    (call println_string "handles_nextgen ok")

    ; destroy invalidates table and rejects double destroy and stale handles
    (let td (call hslot_new (const u64 8)))
    (call assert_true (gt td (const i64 0)))
    (let hd (call hslot_alloc td (const u64 8)))
    (call assert_true (ne hd (const u64 0)))
    (call assert_true (call hslot_destroy td))
    (call assert_false (call hslot_destroy td))
    (call assert_eq_u64 (call hslot_live_count td) (const u64 0))
    (call assert_eq_u64 (call hslot_resolve td hd) (const u64 0))
    (call assert_false (call hslot_free td hd))
    (call assert_eq_u64 (call hslot_alloc td (const u64 8)) (const u64 0))
    (call print_string "destroy_twice=") (call println_bool (call hslot_destroy td))
    (call print_string "destroy_live=") (call println_u64 (call hslot_live_count td))
    (call print_string "destroy_resolve=") (call println_u64 (call hslot_resolve td hd))
    (call print_string "destroy_free=") (call println_bool (call hslot_free td hd))
    (call print_string "destroy_alloc=") (call println_u64 (call hslot_alloc td (const u64 8)))
    (call println_string "handles_destroy ok")

    (call println_string "mem handles smoke ok")
    (return (const u32 0))))
''')

expected = b"""handles_new ok
cap_too_large=0
h1_low=1
h1_gen=1
payload_off=320
payload_value=42
live_after_alloc=1
stale_resolve=0
double_free=false
live_after_free=0
reuse_gen=2
reuse_off=336
old_handle_after_reuse=0
live_after_reuse=1
handles_stale ok
live_full=8
ninth_alloc=0
live_seven=7
reused_low=4
refill_gen=2
refill_old_resolve=0
live_refilled=8
handles_full ok
rounded_live=16
rounded_seventeenth=0
handles_round ok
bogus_resolve=0
bogus_free=false
bogus_low_zero=0
bogus_low_oob=0
bogus_live=1
fake_live=0
cross_type_destroy=false
handles_bogus ok
payload_off1=320
payload_off2=520
payload_off3=624
payload_readback=123
oversize_alloc=0
overflow_alloc=0
live_after_failed_payload=3
handles_payload ok
max_full_ok=true
max_second_alloc=0
max_live=1
handles_max ok
nextgen_wrap=1
nextgen_zero=1
nextgen_seven=8
handles_nextgen ok
destroy_twice=false
destroy_live=0
destroy_resolve=0
destroy_free=false
destroy_alloc=0
handles_destroy ok
mem handles smoke ok
"""

checked = run([str(ANLANG), "check", str(src)])
if checked.returncode != 0 or checked.stderr.strip():
    fail("mem handles: check failed", checked.stdout, checked.stderr)

interp = run([str(ANLANG), "run", str(src)])
iout = interp.stdout
if iout == expected + b"0\n":
    iout = expected
if interp.returncode != 0 or interp.stderr.strip():
    fail("mem handles: interpreter failed",
         f"rc={interp.returncode}", f"stdout={iout!r}", f"stderr={interp.stderr!r}")
if iout != expected:
    fail("mem handles: interpreter output mismatch",
         f"stdout={iout!r}", f"expected={expected!r}")

exe = tmp / "mem_handles"
built = run([str(ANLANG), "build", str(src), "-o", str(exe)])
if built.returncode != 0 or built.stderr.strip():
    fail("mem handles: native build failed", built.stdout, built.stderr)

native = run([str(exe)], env=asan_env())
check_sanitizer("mem handles", native.stderr)
nout = native.stdout
if nout == expected + b"0\n":
    nout = expected
if native.returncode != 0 or native.stderr.strip():
    fail("mem handles: native failed",
         f"rc={native.returncode}", f"stdout={nout!r}", f"stderr={native.stderr!r}")
if nout != iout:
    fail("mem handles: interpreter/native stdout mismatch",
         f"interpreter={iout!r}", f"native={nout!r}")

print("mem handles smoke ok")
