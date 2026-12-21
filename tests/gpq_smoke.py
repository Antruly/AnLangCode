#!/usr/bin/env python3
"""Verify std.gpq generic GPQ<T> module (stage A) on interpreter and native."""
import hashlib
import heapq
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
ANLS = ROOT / "anlang" / "lib" / "std"


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(*args, cwd=ROOT, env=None, timeout=180):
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


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def split_interp(stdout, expected):
    if stdout == expected + b"0\n":
        return stdout.splitlines()[:-1]
    if stdout == expected:
        return stdout.splitlines()
    return None


module_text = (ANLS / "gpq.anl").read_text()
for forbidden in ("unsafe", "ptr."):
    if forbidden in module_text:
        fail(f"gpq.anl contains forbidden token {forbidden!r}")
print("gpq.anl source check: no unsafe/ptr.* tokens")

# ---------------------------------------------------------------------------
# Heap model mirroring docs/GENERIC_PQ.md section 4.2 and 5.1.
# ---------------------------------------------------------------------------
PARAMS_MIN = [5, 3, 8, 1, 4, 3, 9, 2]
PARAMS_MAX = [5, 3, 8, 1, 4, 3, 9, 2, 7, 3]
PARAMS_GROWTH = [
    7, 2, 9, 4, 1, 8, 3, 6, 5, 2,
    9, 0, 4, 7, 1, 3, 8, 6, 2, 5,
    0, 9, 2, 4, 7, 1, 8, 6, 3, 5,
    4, 0, 7, 2, 9, 1, 8, 5, 3, 6,
]


def cmp_lt(a, b):
    return a < b


def cmp_gt(a, b):
    return a > b


def before(a, sa, b, sb, cmp):
    return cmp(a, b) or ((not cmp(b, a)) and sa < sb)


def heap_model(values, cmp):
    slots = []
    cap = 8
    seq = 0
    caps = {}
    for k, val in enumerate(values, 1):
        if len(slots) == cap:
            cap *= 2
        s = seq
        seq += 1
        i = len(slots)
        slots.append(None)
        while i > 0:
            p = (i - 1) >> 1
            pv, ps = slots[p]
            if before(val, s, pv, ps, cmp):
                slots[i] = (pv, ps)
                i = p
            else:
                break
        slots[i] = (val, s)
        caps[k] = cap
    return slots, caps, seq


def slot_lines(slots, base):
    out = []
    for v, s in slots:
        out.append(str(base + v))
        out.append(str(s))
    return out


PUSH_TMPL = ("    (let {nv} (call (inst push {T}) {pv} "
             "(cast wrap {T} {vexpr}) (fnref (inst {cmp} {T}))))")


def gen_type_func():
    lines = []
    expected = []

    # static wrapper around the generic function body generated below.
    return "\n".join(lines), expected


def build_check_type():
    body = []
    exp = []
    body.append('''  (fn check_type
    (type-params (T))
    (params (label string) (base u64))
    (ret unit) (effects io alloc abort)
    (println label)
    (let q0 (call (inst new T)))
    (let h0 (get q0 buf))
    (call assert_true (gt h0 (const i64 0)))
    (call assert_eq_u64 (bytes.len h0) (const u64 160))
    (call assert_true (call (inst valid T) h0))
    (call assert_eq_u64 (get q0 len) (const u64 0))
    (call assert_eq_u64 (get q0 cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get q0 stride)) (sizeof T))
    (call assert_eq_u64 (cast wrap u64 (get q0 flags)) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le h0 (const u64 0) (const u64 0))
      (const u64 8))
    (call assert_eq_u64 (bytes.load_u64_le h0 (const u64 8) (const u64 0))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le h0 (const u64 16) (const u64 0))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u32_le h0 (const u64 24) (const u64 0))
      (sizeof T))
    (call assert_eq_u64 (bytes.load_u32_le h0 (const u64 28) (const u64 0))
      (const u64 0))
    (let sz (sizeof T))
    (call assert_eq_u64 (call (inst len_h T) h0) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h T) h0) (const u64 8))
    (call assert_eq_u64
      (call (inst len T)
        (call (inst snap T) h0 (const u64 3) (const u64 9)
          (cast wrap u32 (sizeof T)) (const u32 0)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity T)
        (call (inst snap T) h0 (const u64 3) (const u64 9)
          (cast wrap u32 (sizeof T)) (const u32 0)))
      (const u64 8))
    (println "init")
    (call println_u64 (call (inst len_h T) h0))
    (call println_u64 (call (inst capacity_h T) h0))
    (call println_u64 (bytes.len h0))
    (call assert_true
      (call (inst store_elem T) h0 (call slot_off (const u64 0))
        (cast wrap T (const u64 165))))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst load_elem T) h0 (call slot_off (const u64 0))))
      (const u64 165))
    (call check_pad h0 (const u64 1) sz)
    (call assert_eq_u64
      (cast wrap u64 (call (inst load_elem T) h0 (bytes.len h0)))
      (const u64 0))
    (println "direct")
    (call println_u64
      (cast wrap u64
        (call (inst load_elem T) h0 (call slot_off (const u64 0)))))
    (call println_u64
      (cast wrap u64 (call (inst load_elem T) h0 (bytes.len h0))))
''')
    exp.extend(["init", "0", "8", "160", "direct", "165", "0"])
    # min heap pushes
    names = [f"qm{i}" for i in range(len(PARAMS_MIN) + 1)]
    body.append(f"    (let {names[0]} (call (inst new T)))")
    for i, p in enumerate(PARAMS_MIN, 1):
        body.append(PUSH_TMPL.format(
            nv=names[i], T="T", pv=names[i - 1],
            vexpr=f"(add base (const u64 {p}))", cmp="cmp_lt"))
    q = names[-1]
    body.append(f'''    (let minh (get {q} buf))
    (call assert_eq_u64 (get {q} len) (const u64 8))
    (call assert_eq_u64 (get {q} cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get {q} stride)) (sizeof T))
    (call assert_eq_u64 (cast wrap u64 (get {q} flags)) (const u64 0))
    (call assert_eq_u64 (bytes.len minh) (const u64 160))
    (call assert_eq_u64 (bytes.load_u64_le minh (const u64 0) (const u64 0))
      (const u64 8))
    (call assert_eq_u64 (bytes.load_u64_le minh (const u64 8) (const u64 0))
      (const u64 8))
    (call assert_eq_u64 (bytes.load_u64_le minh (const u64 16) (const u64 0))
      (const u64 8))
    (call assert_eq_u64 (bytes.load_u32_le minh (const u64 24) (const u64 0))
      (sizeof T))
    (call assert_eq_u64 (bytes.load_u32_le minh (const u64 28) (const u64 0))
      (const u64 0))
    (call assert_true (call (inst valid T) minh))
    (call assert_eq_u64 (call (inst len_h T) minh) (const u64 8))
    (call assert_eq_u64 (call (inst capacity_h T) minh) (const u64 8))
    (call assert_eq_u64
      (call (inst len T)
        (call (inst snap T) minh (const u64 0) (const u64 0)
          (cast wrap u32 (sizeof T)) (const u32 0)))
      (const u64 8))
    (call assert_eq_u64
      (call (inst capacity T)
        (call (inst snap T) minh (const u64 0) (const u64 0)
          (cast wrap u32 (sizeof T)) (const u32 0)))
      (const u64 8))
    (println "min")
    (call println_u64 (call (inst len_h T) minh))
    (call println_u64 (call (inst capacity_h T) minh))
    (call println_u64 (bytes.load_u64_le minh (const u64 16) (const u64 0)))
    (call (inst print_slots T) minh (const u64 8))
    (call check_pad minh (const u64 8) sz)
    (call (inst free T) {q})
''')
    exp.extend(["min", "8", "8", "8"])
    slots_min, _, _ = heap_model(PARAMS_MIN, cmp_lt)
    # expected slot values are base+value; base is per-call unknown in text,
    # so placeholder tokens are replaced per type when assembling expected.
    exp.extend([f"MINVAL:{v}:{s}" for v, s in slots_min])
    # max heap pushes (10 values, growth to 16)
    mnames = [f"qx{i}" for i in range(len(PARAMS_MAX) + 1)]
    body.append(f"    (let {mnames[0]} (call (inst new T)))")
    for i, p in enumerate(PARAMS_MAX, 1):
        body.append(PUSH_TMPL.format(
            nv=mnames[i], T="T", pv=mnames[i - 1],
            vexpr=f"(add base (const u64 {p}))", cmp="cmp_gt"))
    mq = mnames[-1]
    body.append(f'''    (let maxh (get {mq} buf))
    (call assert_eq_u64 (get {mq} len) (const u64 10))
    (call assert_eq_u64 (get {mq} cap) (const u64 16))
    (call assert_eq_u64 (cast wrap u64 (get {mq} stride)) (sizeof T))
    (call assert_eq_u64 (cast wrap u64 (get {mq} flags)) (const u64 0))
    (call assert_eq_u64 (bytes.len maxh) (const u64 288))
    (call assert_eq_u64 (bytes.load_u64_le maxh (const u64 0) (const u64 0))
      (const u64 16))
    (call assert_eq_u64 (bytes.load_u64_le maxh (const u64 8) (const u64 0))
      (const u64 10))
    (call assert_eq_u64 (bytes.load_u64_le maxh (const u64 16) (const u64 0))
      (const u64 10))
    (call assert_eq_u64 (bytes.load_u32_le maxh (const u64 24) (const u64 0))
      (sizeof T))
    (call assert_eq_u64 (bytes.load_u32_le maxh (const u64 28) (const u64 0))
      (const u64 0))
    (call assert_true (call (inst valid T) maxh))
    (call assert_eq_u64 (call (inst len_h T) maxh) (const u64 10))
    (call assert_eq_u64 (call (inst capacity_h T) maxh) (const u64 16))
    (call assert_eq_u64
      (call (inst len T)
        (call (inst snap T) maxh (const u64 0) (const u64 0)
          (cast wrap u32 (sizeof T)) (const u32 0)))
      (const u64 10))
    (call assert_eq_u64
      (call (inst capacity T)
        (call (inst snap T) maxh (const u64 0) (const u64 0)
          (cast wrap u32 (sizeof T)) (const u32 0)))
      (const u64 16))
    (println "max")
    (call println_u64 (call (inst len_h T) maxh))
    (call println_u64 (call (inst capacity_h T) maxh))
    (call println_u64 (bytes.load_u64_le maxh (const u64 16) (const u64 0)))
    (call (inst print_slots T) maxh (const u64 10))
    (call check_pad maxh (const u64 10) sz)
    (call check_zero_range maxh (call slot_off (const u64 10)) (const u64 288))
    (call (inst free T) {mq})
    (println "basic ok")
    (return (const unit)))
''')
    exp.extend(["max", "10", "16", "10"])
    slots_max, _, _ = heap_model(PARAMS_MAX, cmp_gt)
    exp.extend([f"MAXVAL:{v}:{s}" for v, s in slots_max])
    exp.append("basic ok")
    return "\n".join(body), exp


def build_check_growth():
    checkpoints = [8, 9, 16, 17, 32, 40]
    slots, caps, _ = heap_model(PARAMS_GROWTH, cmp_lt)
    body = []
    body.append('''  (fn check_growth
    (type-params (T))
    (params (label string) (base u64))
    (ret unit) (effects io alloc abort)
    (println label)
    (println "growth")
    (let q0 (call (inst new T)))
''')
    exp = ["growth"]
    cur = 0
    for idx, p in enumerate(PARAMS_GROWTH, 1):
        nxt = idx
        body.append(PUSH_TMPL.format(
            nv=f"q{nxt}", T="T", pv=f"q{cur}",
            vexpr=f"(add base (const u64 {p}))", cmp="cmp_lt") + "\n")
        cur = nxt
        if idx in checkpoints:
            cap = caps[idx]
            body.append(f'''    (let gh{idx} (get q{cur} buf))
    (call assert_pow2 (call (inst capacity_h T) gh{idx}))
    (call assert_eq_u64 (call (inst len_h T) gh{idx}) (const u64 {idx}))
    (call assert_eq_u64 (call (inst capacity_h T) gh{idx})
      (const u64 {cap}))
    (call assert_eq_u64 (get q{cur} len) (const u64 {idx}))
    (call assert_eq_u64 (get q{cur} cap) (const u64 {cap}))
    (call assert_eq_u64 (cast wrap u64 (get q{cur} stride)) (sizeof T))
    (call assert_eq_u64 (cast wrap u64 (get q{cur} flags)) (const u64 0))
    (call assert_eq_u64 (bytes.len gh{idx})
      (const u64 {32 + cap * 16}))
    (call assert_eq_u64
      (bytes.load_u64_le gh{idx} (const u64 16) (const u64 0))
      (const u64 {idx}))
    (call println_u64 (call (inst len_h T) gh{idx}))
    (call println_u64 (call (inst capacity_h T) gh{idx}))
    (call println_u64 (bytes.len gh{idx}))
''')
            exp.extend([str(idx), str(cap), str(32 + cap * 16)])
    body.append(f'''    (let gf (get q{cur} buf))
    (let sz (sizeof T))
    (println "growth slots")
    (call (inst print_slots T) gf (const u64 40))
    (call check_pad gf (const u64 40) sz)
    (call check_zero_range gf (call slot_off (const u64 40))
      (const u64 {32 + caps[40] * 16}))
    (call (inst free T) q{cur})
    (println "growth ok")
    (return (const unit)))
''')
    exp.append("growth slots")
    exp.extend([f"GROWVAL:{v}:{s}" for v, s in slots])
    exp.append("growth ok")
    return "\n".join(body), exp


CHECK_TYPE_SRC, CHECK_TYPE_EXP = build_check_type()
CHECK_GROWTH_SRC, CHECK_GROWTH_EXP = build_check_growth()

STATIC_HELPERS = '''  (fn cmp_lt
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (lt a b)))

  (fn cmp_gt
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (lt b a)))

  (fn snap
    (type-params (T))
    (params (h i64) (n u64) (c u64) (st u32) (fl u32))
    (ret (GPQ T)) (effects)
    (return
      (make (GPQ T)
        (field buf h)
        (field len n)
        (field cap c)
        (field stride st)
        (field flags fl))))

  (fn copy_bytes
    (params (src i64) (off u64) (end u64) (dst i64)) (ret unit) (effects alloc)
    (let i off)
    (while (lt i end) (do
      (let b (bytes.get_u8 src i (const u32 0)))
      (let s (bytes.set_u8 dst i b))
      (drop s)
      (set i (add i (const u64 1)))))
    (return (const unit)))

  (fn same_bytes
    (params (a i64) (b i64) (off u64) (end u64)) (ret bool) (effects alloc)
    (let i off)
    (let same (const bool true))
    (while (and same (lt i end)) (do
      (let x (cast wrap u64 (bytes.get_u8 a i (const u32 0))))
      (let y (cast wrap u64 (bytes.get_u8 b i (const u32 0))))
      (if (ne x y) (do (set same (const bool false))) (do))
      (set i (add i (const u64 1)))))
    (return same))

  (fn snapshot_bytes
    (params (h i64) (n u64)) (ret i64) (effects alloc)
    (let dst (bytes.new n))
    (if (le dst (const i64 0)) (do (return dst)) (do))
    (let t (bytes.set_len dst n))
    (if (not t) (do (bytes.free dst) (return (const i64 0))) (do))
    (call copy_bytes h (const u64 0) n dst)
    (return dst))

  (fn check_zero_range
    (params (h i64) (off u64) (end u64)) (ret unit) (effects alloc abort)
    (let j off)
    (while (lt j end) (do
      (call assert_eq_u64
        (cast wrap u64 (bytes.get_u8 h j (const u32 0)))
        (const u64 0))
      (set j (add j (const u64 1)))))
    (return (const unit)))

  (fn check_pad
    (params (h i64) (n u64) (sz u64)) (ret unit) (effects alloc abort)
    (let i (const u64 0))
    (while (lt i n) (do
      (let base (call slot_off i))
      (call check_zero_range h (add base sz) (add base (const u64 8)))
      (set i (add i (const u64 1)))))
    (return (const unit)))

  (fn assert_pow2
    (params (c u64)) (ret unit) (effects alloc abort)
    (call assert_true (ge c (const u64 1)))
    (call assert_true (le c (call max_cap)))
    (call assert_eq_u64 (band c (sub c (const u64 1))) (const u64 0))
    (return (const unit)))

  (fn print_slots
    (type-params (T))
    (params (h i64) (n u64)) (ret unit) (effects io alloc)
    (let i (const u64 0))
    (while (lt i n) (do
      (let off (call slot_off i))
      (call println_u64
        (cast wrap u64 (call (inst load_elem T) h off)))
      (call println_u64
        (bytes.load_u64_le h (add off (const u64 8)) (const u64 0)))
      (set i (add i (const u64 1)))))
    (return (const unit)))

  (fn forged_header
    (params (blen u64) (cap u64) (n u64) (seq u64) (stride u64)
      (flags u64))
    (ret i64) (effects alloc)
    (let h (bytes.new blen))
    (if (le h (const i64 0)) (do (return (const i64 0))) (do))
    (if (not (bytes.set_len h blen))
      (do (bytes.free h) (return (const i64 0)))
      (do))
    (let s1 (bytes.store_u64_le h (const u64 0) cap))
    (let s2 (bytes.store_u64_le h (const u64 8) n))
    (let s3 (bytes.store_u64_le h (const u64 16) seq))
    (let s4 (bytes.store_u32_le h (const u64 24) (cast wrap u32 stride)))
    (let s5 (bytes.store_u32_le h (const u64 28) (cast wrap u32 flags)))
    (if (not (and (and s1 s2) (and s3 (and s4 s5))))
      (do (bytes.free h) (return (const i64 0)))
      (do))
    (return h))

  (fn check_helpers
    (params) (ret unit) (effects io alloc abort)
    (println "helpers")
    (call assert_eq_u64 (call max_cap) (const u64 1048576))
    (call assert_eq_u64 (call initial_cap) (const u64 8))
    (call assert_eq_u64 (call header_len) (const u64 32))
    (call assert_eq_u64 (call slot_size) (const u64 16))
    (call assert_eq_u64 (call slot_off (const u64 0)) (const u64 32))
    (call assert_eq_u64 (call slot_off (const u64 3)) (const u64 80))
    (call assert_true (call (inst supported u8)))
    (call assert_true (call (inst supported u32)))
    (call assert_true (call (inst supported u64)))
    (call assert_false (call (inst supported u16)))
    (println "before")
    (call assert_true
      (call (inst before u64) (const u64 1) (const u64 0)
        (const u64 2) (const u64 1) (fnref (inst cmp_lt u64))))
    (call assert_false
      (call (inst before u64) (const u64 2) (const u64 0)
        (const u64 1) (const u64 1) (fnref (inst cmp_lt u64))))
    (call assert_true
      (call (inst before u64) (const u64 5) (const u64 1)
        (const u64 5) (const u64 2) (fnref (inst cmp_lt u64))))
    (call assert_false
      (call (inst before u64) (const u64 5) (const u64 2)
        (const u64 5) (const u64 1) (fnref (inst cmp_lt u64))))
    (call assert_true
      (call (inst before u64) (const u64 5) (const u64 1)
        (const u64 5) (const u64 2) (fnref (inst cmp_gt u64))))
    (call assert_false
      (call (inst before u64) (const u64 5) (const u64 1)
        (const u64 5) (const u64 1) (fnref (inst cmp_gt u64))))
    (println "helpers ok")
    (return (const unit)))
'''

STATIC_OPS = '''  (fn guard_invalid
    (type-params (T))
    (params (h i64) (n u64) (vlen u64) (vcap u64) (vstride u32)
      (vflags u32))
    (ret unit) (effects alloc abort)
    (let snap (call snapshot_bytes h n))
    (call assert_false (call (inst valid T) h))
    (call assert_eq_u64 (call (inst len_h T) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h T) h) (const u64 0))
    (call assert_eq_u64
      (call (inst len T)
        (call (inst snap T) h (const u64 0) (const u64 0)
          vstride vflags))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity T)
        (call (inst snap T) h (const u64 0) (const u64 0)
          vstride vflags))
      (const u64 0))
    (let r
      (call (inst push T)
        (call (inst snap T) h vlen vcap vstride vflags)
        (cast wrap T (const u64 7))
        (fnref (inst cmp_lt T))))
    (call assert_eq_i64 (get r buf) h)
    (call assert_eq_u64 (get r len) vlen)
    (call assert_eq_u64 (get r cap) vcap)
    (call assert_eq_u64 (cast wrap u64 (get r stride))
      (cast wrap u64 vstride))
    (call assert_eq_u64 (cast wrap u64 (get r flags))
      (cast wrap u64 vflags))
    (call (inst free T) r)
    (let pko
      (call (inst peek_or T)
        (call (inst snap T) h vlen vcap vstride vflags)
        (cast wrap T (const u64 42))
        (fnref (inst cmp_gt T))))
    (let pkoq (get pko queue))
    (let pkov (get pko value))
    (drop pko)
    (call assert_eq_i64 (get pkoq buf) h)
    (call assert_eq_u64 (get pkoq len) vlen)
    (call assert_eq_u64 (get pkoq cap) vcap)
    (call assert_eq_u64 (cast wrap u64 (get pkoq stride))
      (cast wrap u64 vstride))
    (call assert_eq_u64 (cast wrap u64 (get pkoq flags))
      (cast wrap u64 vflags))
    (call assert_eq_u64 (cast wrap u64 pkov) (const u64 42))
    (call (inst free T) pkoq)
    (let ppo
      (call (inst pop T)
        (call (inst snap T) h vlen vcap vstride vflags)
        (cast wrap T (const u64 43))
        (fnref (inst cmp_lt T))))
    (let ppoq (get ppo queue))
    (let ppov (get ppo value))
    (drop ppo)
    (call assert_eq_i64 (get ppoq buf) h)
    (call assert_eq_u64 (get ppoq len) vlen)
    (call assert_eq_u64 (get ppoq cap) vcap)
    (call assert_eq_u64 (cast wrap u64 (get ppoq stride))
      (cast wrap u64 vstride))
    (call assert_eq_u64 (cast wrap u64 (get ppoq flags))
      (cast wrap u64 vflags))
    (call assert_eq_u64 (cast wrap u64 ppov) (const u64 43))
    (call (inst free T) ppoq)
    (let clo
      (call (inst clear T)
        (call (inst snap T) h vlen vcap vstride vflags)))
    (call assert_eq_i64 (get clo buf) h)
    (call assert_eq_u64 (get clo len) vlen)
    (call assert_eq_u64 (get clo cap) vcap)
    (call assert_eq_u64 (cast wrap u64 (get clo stride))
      (cast wrap u64 vstride))
    (call assert_eq_u64 (cast wrap u64 (get clo flags))
      (cast wrap u64 vflags))
    (call (inst free T) clo)
    (call assert_true (call same_bytes h snap (const u64 0) n))
    (bytes.free snap)
    (return (const unit)))

  (fn check_u16
    (params) (ret unit) (effects io alloc abort)
    (println "u16")
    (let q (call (inst new u16)))
    (call assert_eq_i64 (get q buf) (const i64 0))
    (call assert_eq_u64 (get q len) (const u64 0))
    (call assert_eq_u64 (get q cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get q stride)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get q flags)) (const u64 0))
    (call assert_false (call (inst valid u16) (const i64 0)))
    (call assert_eq_u64 (call (inst len_h u16) (const i64 0))
      (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u16) (const i64 0))
      (const u64 0))
    (call assert_eq_u64
      (call (inst len u16)
        (call (inst snap u16) (const i64 0) (const u64 0)
          (const u64 0) (const u32 0) (const u32 0)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity u16)
        (call (inst snap u16) (const i64 0) (const u64 0)
          (const u64 0) (const u32 0) (const u32 0)))
      (const u64 0))
    (let q2
      (call (inst push u16)
        (call (inst snap u16) (const i64 0) (const u64 0)
          (const u64 0) (const u32 0) (const u32 0))
        (const u16 7)
        (fnref (inst cmp_lt u16))))
    (call assert_eq_i64 (get q2 buf) (const i64 0))
    (call assert_eq_u64 (get q2 len) (const u64 0))
    (call assert_eq_u64 (get q2 cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get q2 stride)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get q2 flags)) (const u64 0))
    (call (inst free u16) q2)
    (call (inst free u16) q)
    (let s16
      (call (inst snap u16) (const i64 0) (const u64 0)
        (const u64 0) (const u32 0) (const u32 0)))
    (let s16pk
      (call (inst peek_or u16) s16 (const u16 33)
        (fnref (inst cmp_gt u16))))
    (let s16pkq (get s16pk queue))
    (let s16pkv (get s16pk value))
    (drop s16pk)
    (call assert_eq_i64 (get s16pkq buf) (const i64 0))
    (call assert_eq_u64 (get s16pkq len) (const u64 0))
    (call assert_eq_u64 (get s16pkq cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get s16pkq stride))
      (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get s16pkq flags))
      (const u64 0))
    (call assert_eq_u64 (cast wrap u64 s16pkv) (const u64 33))
    (call (inst free u16) s16pkq)
    (let s16po
      (call (inst pop u16)
        (call (inst snap u16) (const i64 0) (const u64 0)
          (const u64 0) (const u32 0) (const u32 0))
        (const u16 34) (fnref (inst cmp_lt u16))))
    (let s16poq (get s16po queue))
    (let s16pov (get s16po value))
    (drop s16po)
    (call assert_eq_i64 (get s16poq buf) (const i64 0))
    (call assert_eq_u64 (get s16poq len) (const u64 0))
    (call assert_eq_u64 (get s16poq cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get s16poq stride))
      (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get s16poq flags))
      (const u64 0))
    (call assert_eq_u64 (cast wrap u64 s16pov) (const u64 34))
    (call (inst free u16) s16poq)
    (let s16cl
      (call (inst clear u16)
        (call (inst snap u16) (const i64 0) (const u64 0)
          (const u64 0) (const u32 0) (const u32 0))))
    (call assert_eq_i64 (get s16cl buf) (const i64 0))
    (call assert_eq_u64 (get s16cl len) (const u64 0))
    (call assert_eq_u64 (get s16cl cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get s16cl stride))
      (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get s16cl flags))
      (const u64 0))
    (call (inst free u16) s16cl)
    (let fh
      (call forged_header (const u64 160) (const u64 8) (const u64 0)
        (const u64 0) (const u64 2) (const u64 0)))
    (call assert_true (gt fh (const i64 0)))
    (call assert_false (call (inst valid u16) fh))
    (call (inst guard_invalid u16) fh (const u64 160) (const u64 0)
      (const u64 8) (const u32 2) (const u32 0))
    (bytes.free fh)
    (println "u16 ok")
    (return (const unit)))

  (fn check_negative
    (params) (ret unit) (effects io alloc abort)
    (println "negative")
    (call assert_false (call (inst valid u64) (const i64 0)))
    (call assert_false (call (inst valid u64) (const i64 -1)))
    (call assert_eq_u64 (call (inst len_h u64) (const i64 0))
      (const u64 0))
    (call assert_eq_u64 (call (inst len_h u64) (const i64 -1))
      (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64) (const i64 0))
      (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64) (const i64 -1))
      (const u64 0))
    (call assert_eq_u64
      (call (inst len u64)
        (call (inst snap u64) (const i64 0) (const u64 0)
          (const u64 0) (const u32 8) (const u32 0)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity u64)
        (call (inst snap u64) (const i64 0) (const u64 0)
          (const u64 0) (const u32 8) (const u32 0)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst len u64)
        (call (inst snap u64) (const i64 -1) (const u64 0)
          (const u64 0) (const u32 8) (const u32 0)))
      (const u64 0))
    (let r0
      (call (inst push u64)
        (call (inst snap u64) (const i64 0) (const u64 0)
          (const u64 0) (const u32 8) (const u32 0))
        (const u64 5)
        (fnref (inst cmp_lt u64))))
    (call assert_eq_i64 (get r0 buf) (const i64 0))
    (call assert_eq_u64 (get r0 len) (const u64 0))
    (call assert_eq_u64 (get r0 cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get r0 stride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get r0 flags)) (const u64 0))
    (call (inst free u64) r0)
    (let r1
      (call (inst push u64)
        (call (inst snap u64) (const i64 -1) (const u64 0)
          (const u64 0) (const u32 8) (const u32 0))
        (const u64 5)
        (fnref (inst cmp_lt u64))))
    (call assert_eq_i64 (get r1 buf) (const i64 -1))
    (call (inst free u64) r1)
    (let nb (call (inst new u8)))
    (call assert_true (gt (get nb buf) (const i64 0)))
    (call (inst free u8) nb)
    (let nzp
      (call (inst peek_or u64)
        (call (inst snap u64) (const i64 0) (const u64 0)
          (const u64 0) (const u32 8) (const u32 0))
        (const u64 71) (fnref (inst cmp_gt u64))))
    (let nzpq (get nzp queue))
    (let nzpv (get nzp value))
    (drop nzp)
    (call assert_eq_i64 (get nzpq buf) (const i64 0))
    (call assert_eq_u64 (get nzpq len) (const u64 0))
    (call assert_eq_u64 (get nzpq cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get nzpq stride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get nzpq flags)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 nzpv) (const u64 71))
    (call (inst free u64) nzpq)
    (let nzo
      (call (inst pop u64)
        (call (inst snap u64) (const i64 -1) (const u64 0)
          (const u64 0) (const u32 8) (const u32 0))
        (const u64 72) (fnref (inst cmp_lt u64))))
    (let nzoq (get nzo queue))
    (let nzov (get nzo value))
    (drop nzo)
    (call assert_eq_i64 (get nzoq buf) (const i64 -1))
    (call assert_eq_u64 (get nzoq len) (const u64 0))
    (call assert_eq_u64 (get nzoq cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get nzoq stride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get nzoq flags)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 nzov) (const u64 72))
    (call (inst free u64) nzoq)
    (let nzc
      (call (inst clear u64)
        (call (inst snap u64) (const i64 -1) (const u64 0)
          (const u64 0) (const u32 8) (const u32 0))))
    (call assert_eq_i64 (get nzc buf) (const i64 -1))
    (call assert_eq_u64 (get nzc len) (const u64 0))
    (call assert_eq_u64 (get nzc cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get nzc stride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get nzc flags)) (const u64 0))
    (call (inst free u64) nzc)
    (println "negative ok")
    (return (const unit)))

  (fn check_mismatch
    (params) (ret unit) (effects io alloc abort)
    (println "mismatch")
    (let q0 (call (inst new u64)))
    (let q1
      (call (inst push u64) q0 (const u64 42)
        (fnref (inst cmp_lt u64))))
    (let h (get q1 buf))
    (let snapb (call snapshot_bytes h (const u64 160)))
    (let mcap
      (call (inst push u64)
        (call (inst snap u64) h (const u64 1) (const u64 9)
          (const u32 8) (const u32 0))
        (const u64 7)
        (fnref (inst cmp_lt u64))))
    (call assert_eq_i64 (get mcap buf) h)
    (call assert_eq_u64 (get mcap len) (const u64 1))
    (call assert_eq_u64 (get mcap cap) (const u64 9))
    (call assert_eq_u64 (cast wrap u64 (get mcap stride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get mcap flags)) (const u64 0))
    (drop mcap)
    (let mlen
      (call (inst push u64)
        (call (inst snap u64) h (const u64 2) (const u64 8)
          (const u32 8) (const u32 0))
        (const u64 7)
        (fnref (inst cmp_lt u64))))
    (call assert_eq_i64 (get mlen buf) h)
    (call assert_eq_u64 (get mlen len) (const u64 2))
    (call assert_eq_u64 (get mlen cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get mlen stride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get mlen flags)) (const u64 0))
    (drop mlen)
    (let mstride
      (call (inst push u64)
        (call (inst snap u64) h (const u64 1) (const u64 8)
          (const u32 4) (const u32 0))
        (const u64 7)
        (fnref (inst cmp_lt u64))))
    (call assert_eq_i64 (get mstride buf) h)
    (call assert_eq_u64 (get mstride len) (const u64 1))
    (call assert_eq_u64 (get mstride cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get mstride stride))
      (const u64 4))
    (call assert_eq_u64 (cast wrap u64 (get mstride flags))
      (const u64 0))
    (drop mstride)
    (let mflags
      (call (inst push u64)
        (call (inst snap u64) h (const u64 1) (const u64 8)
          (const u32 8) (const u32 1))
        (const u64 7)
        (fnref (inst cmp_lt u64))))
    (call assert_eq_i64 (get mflags buf) h)
    (call assert_eq_u64 (get mflags len) (const u64 1))
    (call assert_eq_u64 (get mflags cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get mflags stride))
      (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get mflags flags))
      (const u64 1))
    (drop mflags)
    (call assert_true (call same_bytes h snapb (const u64 0)
      (const u64 160)))
    (call assert_eq_u64 (call (inst len_h u64) h) (const u64 1))
    (call assert_eq_u64 (call (inst capacity_h u64) h) (const u64 8))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 8) (const u64 0))
      (const u64 1))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 16) (const u64 0))
      (const u64 1))
    (call assert_eq_u64
      (call (inst len u64)
        (call (inst snap u64) h (const u64 9) (const u64 99)
          (const u32 4) (const u32 1)))
      (const u64 1))
    (call assert_eq_u64
      (call (inst capacity u64)
        (call (inst snap u64) h (const u64 9) (const u64 99)
          (const u32 4) (const u32 1)))
      (const u64 8))
    (bytes.free snapb)
    (call (inst free u64) q1)
    (println "mismatch ok")
    (return (const unit)))

  (fn check_grow_direct
    (params) (ret unit) (effects io alloc abort)
    (println "grow_direct")
    (let q0 (call (inst new u64)))
    (let q1
      (call (inst push u64) q0 (const u64 5)
        (fnref (inst cmp_lt u64))))
    (let q2
      (call (inst push u64) q1 (const u64 3)
        (fnref (inst cmp_lt u64))))
    (let q3
      (call (inst push u64) q2 (const u64 8)
        (fnref (inst cmp_lt u64))))
    (let q4
      (call (inst push u64) q3 (const u64 1)
        (fnref (inst cmp_lt u64))))
    (let h (get q4 buf))
    (let snapb (call snapshot_bytes h (const u64 160)))
    (call assert_true (call (inst grow_h u64) h))
    (call assert_eq_u64 (call (inst capacity_h u64) h) (const u64 16))
    (call assert_eq_u64 (call (inst len_h u64) h) (const u64 4))
    (call assert_eq_u64 (bytes.len h) (const u64 288))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 8) (const u64 0))
      (const u64 4))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 16) (const u64 0))
      (const u64 4))
    (call assert_eq_u64 (bytes.load_u32_le h (const u64 24) (const u64 0))
      (const u64 8))
    (call assert_eq_u64 (bytes.load_u32_le h (const u64 28) (const u64 0))
      (const u64 0))
    (call assert_true (call same_bytes h snapb (const u64 32)
      (const u64 96)))
    (call check_zero_range h (const u64 96) (const u64 288))
    (bytes.free snapb)
    (call (inst free u64) q4)
    (let bad
      (call forged_header (const u64 160) (const u64 3) (const u64 0)
        (const u64 0) (const u64 8) (const u64 0)))
    (let bsnap (call snapshot_bytes bad (const u64 160)))
    (call assert_false (call (inst grow_h u64) bad))
    (call assert_true (call same_bytes bad bsnap (const u64 0)
      (const u64 160)))
    (bytes.free bsnap)
    (bytes.free bad)
    (println "grow_direct ok")
    (return (const unit)))

  (fn check_maxcap
    (params) (ret unit) (effects io alloc abort)
    (println "maxcap")
    (let cap (call max_cap))
    (let total (add (call header_len)
      (mul cap (call slot_size))))
    (let h
      (call forged_header total cap cap (const u64 123456789)
        (const u64 8) (const u64 0)))
    (call assert_true (gt h (const i64 0)))
    (call assert_eq_u64 (bytes.len h) total)
    (call assert_true
      (bytes.store_u64_le h (const u64 32) (const u64 99)))
    (call assert_true
      (bytes.store_u64_le h (const u64 40) (const u64 77)))
    (let last (sub total (const u64 16)))
    (call assert_true
      (bytes.store_u64_le h last (const u64 88)))
    (call assert_true
      (bytes.store_u64_le h (add last (const u64 8)) (const u64 66)))
    (let hsnap (call snapshot_bytes h (const u64 32)))
    (let r
      (call (inst push u64)
        (call (inst snap u64) h cap cap (const u32 8) (const u32 0))
        (const u64 5)
        (fnref (inst cmp_lt u64))))
    (call assert_eq_i64 (get r buf) h)
    (call assert_eq_u64 (get r len) cap)
    (call assert_eq_u64 (get r cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get r stride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get r flags)) (const u64 0))
    (call assert_true (call same_bytes h hsnap (const u64 0)
      (const u64 32)))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 32) (const u64 0))
      (const u64 99))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 40) (const u64 0))
      (const u64 77))
    (call assert_eq_u64 (bytes.load_u64_le h last (const u64 0))
      (const u64 88))
    (call assert_eq_u64
      (bytes.load_u64_le h (add last (const u64 8)) (const u64 0))
      (const u64 66))
    (call assert_eq_u64 (bytes.len h) total)
    (call assert_false (call (inst grow_h u64) h))
    (call assert_true (call same_bytes h hsnap (const u64 0)
      (const u64 32)))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 32) (const u64 0))
      (const u64 99))
    (call assert_eq_u64 (bytes.load_u64_le h last (const u64 0))
      (const u64 88))
    (call assert_eq_u64 (bytes.len h) total)
    (bytes.free hsnap)
    (call (inst free u64) r)
    (println "maxcap ok")
    (return (const unit)))
'''


def build_check_invalid():
    cases = [
        ("bad total length 161", 161, 8, 0, 0, 8, 0),
        ("bad total length 159", 159, 8, 0, 0, 8, 0),
        ("bad total length 32", 32, 8, 0, 0, 8, 0),
        ("bad total length 288", 288, 8, 0, 0, 8, 0),
        ("cap zero", 32, 0, 0, 0, 8, 0),
        ("cap three", 80, 3, 0, 0, 8, 0),
        ("cap over max 1048577", 32, 1048577, 0, 0, 8, 0),
        ("cap over max 2097152", 32, 2097152, 0, 0, 8, 0),
        ("len exceeds cap 8", 160, 8, 9, 0, 8, 0),
        ("len exceeds cap 1", 48, 1, 2, 0, 8, 0),
        ("stride zero", 160, 8, 0, 0, 0, 0),
        ("stride one", 160, 8, 0, 0, 1, 0),
        ("stride two", 160, 8, 0, 0, 2, 0),
        ("stride four for u64", 160, 8, 0, 0, 4, 0),
        ("flags one", 160, 8, 0, 0, 8, 1),
        ("flags high bit", 160, 8, 0, 0, 8, 2147483648),
        ("flags all ones", 160, 8, 0, 0, 8, 4294967295),
    ]
    lines = []
    lines.append('''  (fn check_invalid
    (params) (ret unit) (effects io alloc abort)
    (println "invalid")
    (let short (bytes.new (const u64 16)))
    (call assert_true (gt short (const i64 0)))
    (call assert_true (bytes.set_len short (const u64 16)))
    (call (inst guard_invalid u64) short (const u64 16)
      (const u64 0) (const u64 0) (const u32 8) (const u32 0))
    (bytes.free short)
''')
    for idx, (name, blen, cap, n, seq, stride, flags) in enumerate(cases, 1):
        lines.append(f'''    ; {name}
    (let iv{idx} (call forged_header (const u64 {blen})
      (const u64 {cap}) (const u64 {n}) (const u64 {seq})
      (const u64 {stride}) (const u64 {flags})))
    (call assert_true (gt iv{idx} (const i64 0)))
    (call (inst guard_invalid u64) iv{idx} (const u64 {blen})
      (const u64 {n}) (const u64 {cap})
      (cast wrap u32 (const u64 {stride}))
      (cast wrap u32 (const u64 {flags})))
    (bytes.free iv{idx})
''')
    lines.append('''    ; u64 header with u32 stride is rejected for u64 and accepted for u32
    (let bm (call forged_header (const u64 160) (const u64 8)
      (const u64 0) (const u64 0) (const u64 4) (const u64 0)))
    (call assert_false (call (inst valid u64) bm))
    (call (inst guard_invalid u64) bm (const u64 160) (const u64 0)
      (const u64 8) (const u32 4) (const u32 0))
    (call assert_true (call (inst valid u32) bm))
    (bytes.free bm)
    ; u64 stride header is rejected for u32
    (let bw (call forged_header (const u64 160) (const u64 8)
      (const u64 0) (const u64 0) (const u64 8) (const u64 0)))
    (call assert_true (call (inst valid u64) bw))
    (call (inst guard_invalid u32) bw (const u64 160) (const u64 0)
      (const u64 8) (const u32 8) (const u32 0))
    (bytes.free bw)
    ; valid forged header is accepted; len/capacity ignore GPQ fields
    (let bf (call forged_header (const u64 160) (const u64 8)
      (const u64 3) (const u64 5) (const u64 8) (const u64 0)))
    (call assert_true (call (inst valid u64) bf))
    (call assert_eq_u64 (call (inst len_h u64) bf) (const u64 3))
    (call assert_eq_u64 (call (inst capacity_h u64) bf) (const u64 8))
    (call assert_eq_u64 (bytes.load_u64_le bf (const u64 16) (const u64 0))
      (const u64 5))
    (call assert_eq_u64
      (call (inst len u64)
        (call (inst snap u64) bf (const u64 0) (const u64 16)
          (const u32 4) (const u32 1)))
      (const u64 3))
    (call assert_eq_u64
      (call (inst capacity u64)
        (call (inst snap u64) bf (const u64 0) (const u64 16)
          (const u32 4) (const u32 1)))
      (const u64 8))
    (bytes.free bf)
    (println "invalid ok")
    (return (const unit)))
''')
    return "\n".join(lines)


CHECK_INVALID_SRC = build_check_invalid()

# ---------------------------------------------------------------------------
# Stage B: GPQPop/GPQPeek, pop/peek_or/clear, stability, models and fuzz.
# ---------------------------------------------------------------------------
STATIC_B_HELPERS = r"""  (fn cmp_key_lt
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (let ka (shr (cast wrap u64 a) (const u64 4)))
    (let kb (shr (cast wrap u64 b) (const u64 4)))
    (return (lt ka kb)))

  (fn cmp_key_gt
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (let ka (shr (cast wrap u64 a) (const u64 4)))
    (let kb (shr (cast wrap u64 b) (const u64 4)))
    (return (gt ka kb)))

  (fn check_basic_b
    (type-params (T))
    (params (label string) (base u64) (fbv u64))
    (ret unit) (effects io alloc abort)
    (println label)
    (println "empty")
    (let q0 (call (inst new T)))
    (let h0 (get q0 buf))
    (let s0 (call snapshot_bytes h0 (const u64 160)))
    (let pk0
      (call (inst peek_or T) q0 (cast wrap T fbv)
        (fnref (inst cmp_gt T))))
    (let qa (get pk0 queue))
    (let va (get pk0 value))
    (drop pk0)
    (call assert_eq_i64 (get qa buf) h0)
    (call assert_eq_u64 (get qa len) (const u64 0))
    (call assert_eq_u64 (get qa cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get qa stride)) (sizeof T))
    (call assert_eq_u64 (cast wrap u64 (get qa flags)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 va) fbv)
    (call assert_true
      (call same_bytes h0 s0 (const u64 0) (const u64 160)))
    (call println_u64 (cast wrap u64 va))
    (call println_u64 (call (inst len_h T) (get qa buf)))
    (call println_u64 (call (inst capacity_h T) (get qa buf)))
    (let po0
      (call (inst pop T) qa (cast wrap T fbv)
        (fnref (inst cmp_lt T))))
    (let qb (get po0 queue))
    (let vb (get po0 value))
    (drop po0)
    (call assert_eq_i64 (get qb buf) h0)
    (call assert_eq_u64 (get qb len) (const u64 0))
    (call assert_eq_u64 (get qb cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get qb stride)) (sizeof T))
    (call assert_eq_u64 (cast wrap u64 (get qb flags)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 vb) fbv)
    (call assert_true
      (call same_bytes h0 s0 (const u64 0) (const u64 160)))
    (call println_u64 (cast wrap u64 vb))
    (call println_u64 (call (inst len_h T) (get qb buf)))
    (call println_u64 (call (inst capacity_h T) (get qb buf)))
    (call println_u64
      (bytes.load_u64_le h0 (const u64 16) (const u64 0)))
    (call (inst free T) qb)
    (bytes.free s0)
    (println "single")
    (let x (add base (const u64 7)))
    (let n0 (call (inst new T)))
    (let n1
      (call (inst push T) n0 (cast wrap T x)
        (fnref (inst cmp_lt T))))
    (let h1 (get n1 buf))
    (let s1 (call snapshot_bytes h1 (const u64 160)))
    (let pk1
      (call (inst peek_or T) n1 (cast wrap T fbv)
        (fnref (inst cmp_gt T))))
    (let qpk (get pk1 queue))
    (let vpk (get pk1 value))
    (drop pk1)
    (call assert_eq_i64 (get qpk buf) h1)
    (call assert_eq_u64 (get qpk len) (const u64 1))
    (call assert_eq_u64 (get qpk cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get qpk stride)) (sizeof T))
    (call assert_eq_u64 (cast wrap u64 (get qpk flags)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 vpk) x)
    (call assert_eq_u64
      (call (inst len T)
        (call (inst snap T) h1 (const u64 1) (const u64 8)
          (cast wrap u32 (sizeof T)) (const u32 0)))
      (const u64 1))
    (call assert_eq_u64
      (call (inst capacity T)
        (call (inst snap T) h1 (const u64 1) (const u64 8)
          (cast wrap u32 (sizeof T)) (const u32 0)))
      (const u64 8))
    (call assert_true
      (call same_bytes h1 s1 (const u64 0) (const u64 160)))
    (call println_u64 (cast wrap u64 vpk))
    (call println_u64 (call (inst len_h T) (get qpk buf)))
    (call println_u64 (call (inst capacity_h T) (get qpk buf)))
    (let rp1
      (call (inst pop T) qpk (cast wrap T fbv)
        (fnref (inst cmp_lt T))))
    (let q2 (get rp1 queue))
    (let v2 (get rp1 value))
    (drop rp1)
    (call assert_eq_i64 (get q2 buf) h1)
    (call assert_eq_u64 (get q2 len) (const u64 0))
    (call assert_eq_u64 (get q2 cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get q2 stride)) (sizeof T))
    (call assert_eq_u64 (cast wrap u64 (get q2 flags)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 v2) x)
    (call assert_eq_u64 (call (inst len_h T) h1) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h T) h1)
      (const u64 8))
    (call assert_eq_u64
      (call (inst len T)
        (call (inst snap T) h1 (const u64 0) (const u64 8)
          (cast wrap u32 (sizeof T)) (const u32 0)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity T)
        (call (inst snap T) h1 (const u64 0) (const u64 8)
          (cast wrap u32 (sizeof T)) (const u32 0)))
      (const u64 8))
    (call assert_eq_u64 (bytes.load_u64_le h1 (const u64 0)
      (const u64 0)) (const u64 8))
    (call assert_eq_u64 (bytes.load_u64_le h1 (const u64 8)
      (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le h1 (const u64 16)
      (const u64 0)) (const u64 1))
    (call assert_eq_u64 (bytes.load_u32_le h1 (const u64 24)
      (const u64 0)) (sizeof T))
    (call assert_eq_u64 (bytes.load_u32_le h1 (const u64 28)
      (const u64 0)) (const u64 0))
    (call assert_true
      (call same_bytes h1 s1 (const u64 32) (const u64 160)))
    (call println_u64 (cast wrap u64 v2))
    (call println_u64 (call (inst len_h T) h1))
    (call println_u64 (call (inst capacity_h T) h1))
    (call println_u64
      (bytes.load_u64_le h1 (const u64 16) (const u64 0)))
    (call println_u64 (get q2 len))
    (call println_u64 (get q2 cap))
    (let s2 (call snapshot_bytes h1 (const u64 160)))
    (let rp2
      (call (inst pop T) q2 (cast wrap T fbv)
        (fnref (inst cmp_lt T))))
    (let q3 (get rp2 queue))
    (let v3 (get rp2 value))
    (drop rp2)
    (call assert_eq_i64 (get q3 buf) h1)
    (call assert_eq_u64 (get q3 len) (const u64 0))
    (call assert_eq_u64 (get q3 cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get q3 stride)) (sizeof T))
    (call assert_eq_u64 (cast wrap u64 (get q3 flags)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 v3) fbv)
    (call assert_true
      (call same_bytes h1 s2 (const u64 0) (const u64 160)))
    (call println_u64 (cast wrap u64 v3))
    (call println_u64 (call (inst len_h T) h1))
    (call println_u64 (call (inst capacity_h T) h1))
    (call println_u64
      (bytes.load_u64_le h1 (const u64 16) (const u64 0)))
    (call (inst free T) q3)
    (bytes.free s1)
    (bytes.free s2)
    (println "basic-b ok")
    (return (const unit)))

  (fn check_clear_b
    (type-params (T))
    (params (label string) (base u64) (bias u64))
    (ret unit) (effects io alloc abort)
    (println label)
    (println "emptyclear")
    (let e0 (call (inst new T)))
    (let eh (get e0 buf))
    (let es (call snapshot_bytes eh (const u64 160)))
    (let e1 (call (inst clear T) e0))
    (call assert_eq_i64 (get e1 buf) eh)
    (call assert_eq_u64 (get e1 len) (const u64 0))
    (call assert_eq_u64 (get e1 cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get e1 stride)) (sizeof T))
    (call assert_eq_u64 (cast wrap u64 (get e1 flags)) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le eh (const u64 0)
      (const u64 0)) (const u64 8))
    (call assert_eq_u64 (bytes.load_u64_le eh (const u64 8)
      (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le eh (const u64 16)
      (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.load_u32_le eh (const u64 24)
      (const u64 0)) (sizeof T))
    (call assert_eq_u64 (bytes.load_u32_le eh (const u64 28)
      (const u64 0)) (const u64 0))
    (call assert_true
      (call same_bytes eh es (const u64 0) (const u64 160)))
    (call println_u64 (call (inst len_h T) eh))
    (call println_u64 (call (inst capacity_h T) eh))
    (call println_u64 (bytes.load_u64_le eh (const u64 8)
      (const u64 0)))
    (call println_u64 (bytes.load_u64_le eh (const u64 16)
      (const u64 0)))
    (call (inst free T) e1)
    (bytes.free es)
    (println "clearreset")
    (let q0 (call (inst new T)))
    (let q1
      (call (inst push T) q0
        (cast wrap T (add base (const u64 1)))
        (fnref (inst cmp_lt T))))
    (let q2
      (call (inst push T) q1
        (cast wrap T (add base (const u64 2)))
        (fnref (inst cmp_lt T))))
    (let q3
      (call (inst push T) q2
        (cast wrap T (add base (const u64 3)))
        (fnref (inst cmp_lt T))))
    (let q4
      (call (inst push T) q3
        (cast wrap T (add base (const u64 4)))
        (fnref (inst cmp_lt T))))
    (let q5
      (call (inst push T) q4
        (cast wrap T (add base (const u64 5)))
        (fnref (inst cmp_lt T))))
    (let q6
      (call (inst push T) q5
        (cast wrap T (add base (const u64 6)))
        (fnref (inst cmp_lt T))))
    (let q7
      (call (inst push T) q6
        (cast wrap T (add base (const u64 7)))
        (fnref (inst cmp_lt T))))
    (let q8
      (call (inst push T) q7
        (cast wrap T (add base (const u64 8)))
        (fnref (inst cmp_lt T))))
    (let q9
      (call (inst push T) q8
        (cast wrap T (add base (const u64 9)))
        (fnref (inst cmp_lt T))))
    (let h (get q9 buf))
    (call assert_eq_u64 (bytes.len h) (const u64 288))
    (call assert_eq_u64 (call (inst capacity_h T) h)
      (const u64 16))
    (call assert_eq_u64 (call (inst len_h T) h) (const u64 9))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 16)
      (const u64 0)) (const u64 9))
    (let sb (call snapshot_bytes h (const u64 288)))
    (let q10 (call (inst clear T) q9))
    (call assert_eq_i64 (get q10 buf) h)
    (call assert_eq_u64 (get q10 len) (const u64 0))
    (call assert_eq_u64 (get q10 cap) (const u64 16))
    (call assert_eq_u64 (cast wrap u64 (get q10 stride))
      (sizeof T))
    (call assert_eq_u64 (cast wrap u64 (get q10 flags))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 0)
      (const u64 0)) (const u64 16))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 8)
      (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 16)
      (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.load_u32_le h (const u64 24)
      (const u64 0)) (sizeof T))
    (call assert_eq_u64 (bytes.load_u32_le h (const u64 28)
      (const u64 0)) (const u64 0))
    (call assert_true
      (call same_bytes h sb (const u64 32) (const u64 288)))
    (call println_u64 (call (inst len_h T) h))
    (call println_u64 (call (inst capacity_h T) h))
    (call println_u64 (get q10 len))
    (call println_u64 (get q10 cap))
    (call println_u64 (bytes.load_u64_le h (const u64 8)
      (const u64 0)))
    (call println_u64 (bytes.load_u64_le h (const u64 16)
      (const u64 0)))
    (let p1
      (call (inst push T) q10
        (cast wrap T (add bias (const u64 55)))
        (fnref (inst cmp_key_lt T))))
    (let p2
      (call (inst push T) p1
        (cast wrap T (add bias (const u64 49)))
        (fnref (inst cmp_key_lt T))))
    (call println_u64
      (bytes.load_u64_le (get p2 buf) (const u64 16) (const u64 0)))
    (let r1
      (call (inst pop T) p2
        (cast wrap T (add bias (const u64 200)))
        (fnref (inst cmp_key_lt T))))
    (let pq1 (get r1 queue))
    (let pv1 (get r1 value))
    (drop r1)
    (call println_u64 (cast wrap u64 pv1))
    (call println_u64 (call (inst len_h T) (get pq1 buf)))
    (let r2
      (call (inst pop T) pq1
        (cast wrap T (add bias (const u64 200)))
        (fnref (inst cmp_key_lt T))))
    (let pq2 (get r2 queue))
    (let pv2 (get r2 value))
    (drop r2)
    (call println_u64 (cast wrap u64 pv2))
    (call println_u64 (call (inst len_h T) (get pq2 buf)))
    (call (inst free T) pq2)
    (bytes.free sb)
    (println "clear-b ok")
    (return (const unit)))

  (fn mismatch_one_b
    (type-params (T))
    (params (h i64) (vlen u64) (vcap u64) (vstride u32) (vflags u32)
      (fb u64))
    (ret unit) (effects alloc abort)
    (let pko
      (call (inst peek_or T)
        (call (inst snap T) h vlen vcap vstride vflags)
        (cast wrap T fb) (fnref (inst cmp_gt T))))
    (let pkoq (get pko queue))
    (let pkov (get pko value))
    (drop pko)
    (call assert_eq_i64 (get pkoq buf) h)
    (call assert_eq_u64 (get pkoq len) vlen)
    (call assert_eq_u64 (get pkoq cap) vcap)
    (call assert_eq_u64 (cast wrap u64 (get pkoq stride))
      (cast wrap u64 vstride))
    (call assert_eq_u64 (cast wrap u64 (get pkoq flags))
      (cast wrap u64 vflags))
    (call assert_eq_u64 (cast wrap u64 pkov) fb)
    (drop pkoq)
    (let ppo
      (call (inst pop T)
        (call (inst snap T) h vlen vcap vstride vflags)
        (cast wrap T fb) (fnref (inst cmp_lt T))))
    (let ppoq (get ppo queue))
    (let ppov (get ppo value))
    (drop ppo)
    (call assert_eq_i64 (get ppoq buf) h)
    (call assert_eq_u64 (get ppoq len) vlen)
    (call assert_eq_u64 (get ppoq cap) vcap)
    (call assert_eq_u64 (cast wrap u64 (get ppoq stride))
      (cast wrap u64 vstride))
    (call assert_eq_u64 (cast wrap u64 (get ppoq flags))
      (cast wrap u64 vflags))
    (call assert_eq_u64 (cast wrap u64 ppov) fb)
    (drop ppoq)
    (let clo
      (call (inst clear T)
        (call (inst snap T) h vlen vcap vstride vflags)))
    (call assert_eq_i64 (get clo buf) h)
    (call assert_eq_u64 (get clo len) vlen)
    (call assert_eq_u64 (get clo cap) vcap)
    (call assert_eq_u64 (cast wrap u64 (get clo stride))
      (cast wrap u64 vstride))
    (call assert_eq_u64 (cast wrap u64 (get clo flags))
      (cast wrap u64 vflags))
    (drop clo)
    (return (const unit)))

  (fn check_mismatch_b
    (type-params (T))
    (params (label string) (base u64))
    (ret unit) (effects io alloc abort)
    (println label)
    (let q0 (call (inst new T)))
    (let q1
      (call (inst push T) q0
        (cast wrap T (add base (const u64 1)))
        (fnref (inst cmp_lt T))))
    (let q2
      (call (inst push T) q1
        (cast wrap T (add base (const u64 2)))
        (fnref (inst cmp_lt T))))
    (let h (get q2 buf))
    (let sb (call snapshot_bytes h (const u64 160)))
    (let fb (add base (const u64 170)))
    (let st (sizeof T))
    (let badstride (if (eq st (const u64 4)) (const u32 8)
      (const u32 4)))
    (call (inst mismatch_one_b T) h (const u64 1) (const u64 8)
      (cast wrap u32 st) (const u32 0) fb)
    (call (inst mismatch_one_b T) h (const u64 0) (const u64 8)
      (cast wrap u32 st) (const u32 0) fb)
    (call (inst mismatch_one_b T) h (const u64 3) (const u64 8)
      (cast wrap u32 st) (const u32 0) fb)
    (call (inst mismatch_one_b T) h (const u64 2) (const u64 9)
      (cast wrap u32 st) (const u32 0) fb)
    (call (inst mismatch_one_b T) h (const u64 2) (const u64 8)
      badstride (const u32 0) fb)
    (call (inst mismatch_one_b T) h (const u64 2) (const u64 8)
      (cast wrap u32 st) (const u32 1) fb)
    (call (inst mismatch_one_b T) h (const u64 2) (const u64 8)
      (cast wrap u32 st) (const u32 2147483648) fb)
    (call assert_true (call (inst valid T) h))
    (call assert_eq_u64 (call (inst len_h T) h) (const u64 2))
    (call assert_eq_u64 (call (inst capacity_h T) h)
      (const u64 8))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 8)
      (const u64 0)) (const u64 2))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 16)
      (const u64 0)) (const u64 2))
    (call assert_true
      (call same_bytes h sb (const u64 0) (const u64 160)))
    (bytes.free sb)
    (call (inst free T) q2)
    (println "mismatch-b ok")
    (return (const unit)))

  (fn check_maxcap_b
    (params) (ret unit) (effects io alloc abort)
    (println "maxcap-b")
    (let cap (call max_cap))
    (let total (add (call header_len)
      (mul cap (call slot_size))))
    (let h
      (call forged_header total cap cap (const u64 4242)
        (const u64 8) (const u64 0)))
    (call assert_true (gt h (const i64 0)))
    (let last (sub total (const u64 16)))
    (call assert_true
      (bytes.store_u64_le h (const u64 32) (const u64 42)))
    (call assert_true
      (bytes.store_u64_le h (const u64 40) (const u64 0)))
    (call assert_true
      (bytes.store_u64_le h last (const u64 99)))
    (call assert_true
      (bytes.store_u64_le h (add last (const u64 8)) (const u64 7)))
    (let hsnap (call snapshot_bytes h (const u64 32)))
    (println "peek")
    (let pk
      (call (inst peek_or u64)
        (call (inst snap u64) h cap cap (const u32 8) (const u32 0))
        (const u64 77) (fnref (inst cmp_lt u64))))
    (let pkq (get pk queue))
    (let pv (get pk value))
    (drop pk)
    (call assert_eq_i64 (get pkq buf) h)
    (call assert_eq_u64 (get pkq len) cap)
    (call assert_eq_u64 (get pkq cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get pkq stride))
      (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get pkq flags))
      (const u64 0))
    (call assert_eq_u64 pv (const u64 42))
    (drop pkq)
    (call assert_true
      (call same_bytes h hsnap (const u64 0) (const u64 32)))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 32)
      (const u64 0)) (const u64 42))
    (call assert_eq_u64 (bytes.load_u64_le h last (const u64 0))
      (const u64 99))
    (call println_u64 pv)
    (call println_u64
      (bytes.load_u64_le h (const u64 8) (const u64 0)))
    (call println_u64
      (bytes.load_u64_le h (const u64 16) (const u64 0)))
    (println "clear")
    (let cl
      (call (inst clear u64)
        (call (inst snap u64) h cap cap (const u32 8) (const u32 0))))
    (call assert_eq_i64 (get cl buf) h)
    (call assert_eq_u64 (get cl len) (const u64 0))
    (call assert_eq_u64 (get cl cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get cl stride))
      (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get cl flags))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 0)
      (const u64 0)) cap)
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 8)
      (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 16)
      (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.load_u32_le h (const u64 24)
      (const u64 0)) (const u64 8))
    (call assert_eq_u64 (bytes.load_u32_le h (const u64 28)
      (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 32)
      (const u64 0)) (const u64 42))
    (call assert_eq_u64 (bytes.load_u64_le h last (const u64 0))
      (const u64 99))
    (call println_u64 (get cl len))
    (call println_u64 (get cl cap))
    (call println_u64
      (bytes.load_u64_le h (const u64 8) (const u64 0)))
    (call println_u64
      (bytes.load_u64_le h (const u64 16) (const u64 0)))
    (call println_u64
      (bytes.load_u64_le h (const u64 0) (const u64 0)))
    (drop cl)
    (call assert_true
      (bytes.store_u64_le h (const u64 8) cap))
    (call assert_true
      (bytes.store_u64_le h (const u64 16) (const u64 4242)))
    (println "pop")
    (let rp
      (call (inst pop u64)
        (call (inst snap u64) h cap cap (const u32 8) (const u32 0))
        (const u64 55) (fnref (inst cmp_lt u64))))
    (let rpq (get rp queue))
    (let rpv (get rp value))
    (drop rp)
    (call assert_eq_i64 (get rpq buf) h)
    (call assert_eq_u64 (get rpq len) (sub cap (const u64 1)))
    (call assert_eq_u64 (get rpq cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get rpq stride))
      (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get rpq flags))
      (const u64 0))
    (call assert_eq_u64 rpv (const u64 42))
    (call assert_eq_u64 (call (inst len_h u64) h)
      (sub cap (const u64 1)))
    (call assert_eq_u64 (call (inst capacity_h u64) h) cap)
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 8)
      (const u64 0)) (sub cap (const u64 1)))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 16)
      (const u64 0)) (const u64 4242))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 0)
      (const u64 0)) cap)
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 32)
      (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 40)
      (const u64 0)) (const u64 0))
    (call println_u64 rpv)
    (call println_u64 (get rpq len))
    (call println_u64 (call (inst len_h u64) h))
    (call println_u64 (call (inst capacity_h u64) h))
    (call println_u64
      (bytes.load_u64_le h (const u64 16) (const u64 0)))
    (call (inst free u64) rpq)
    (bytes.free hsnap)
    (println "maxcap-b ok")
    (return (const unit)))
"""

MUL64 = 6364136223846793005
INC64 = 1442695040888963407
MASK64 = (1 << 64) - 1
BIAS = {"u8": 0, "u32": 65536, "u64": 4294967296}
TYPES3 = ("u8", "u32", "u64")


class HeapModel:
    def __init__(self, max_heap):
        self.heap = []
        self.cap = 8
        self.seq = 0
        self.max_heap = max_heap

    def push(self, value):
        if len(self.heap) == self.cap:
            self.cap *= 2
        key = value >> 4
        heapq.heappush(self.heap, (-key if self.max_heap else key,
                                   self.seq, value))
        self.seq += 1

    def pop(self, fallback):
        if not self.heap:
            return fallback
        return heapq.heappop(self.heap)[2]

    def peek(self, fallback):
        if not self.heap:
            return fallback
        return self.heap[0][2]

    def clear(self):
        self.heap.clear()
        self.seq = 0


def model_expected(ops, bias, max_heap):
    m = HeapModel(max_heap)
    out = []
    for kind, arg in ops:
        if kind == "push":
            m.push(bias + arg)
            out.extend([str(len(m.heap)), str(m.cap)])
        elif kind == "pop":
            out.extend([str(m.pop(bias + 200)), str(len(m.heap)),
                        str(m.cap), str(m.seq)])
        elif kind == "peek":
            out.extend([str(m.peek(bias + 200)), str(len(m.heap)),
                        str(m.cap)])
        else:
            m.clear()
            out.extend(["0", str(m.cap), "0"])
    return out


def emit_ops_fn(name, ops, cmp_name, max_heap):
    lines = [
        f"  (fn {name}",
        "    (type-params (T))",
        "    (params (label string) (bias u64))",
        "    (ret unit) (effects io alloc abort)",
        "    (println label)",
        "    (let q0 (call (inst new T)))",
    ]
    qvar = "q0"
    for idx, (kind, arg) in enumerate(ops, 1):
        if kind == "push":
            lines.append(
                f"    (let q{idx} (call (inst push T) {qvar} "
                f"(cast wrap T (add bias (const u64 {arg}))) "
                f"(fnref (inst {cmp_name} T))))")
            qvar = f"q{idx}"
            lines.append(f"    (call println_u64 "
                         f"(call (inst len_h T) (get {qvar} buf)))")
            lines.append(f"    (call println_u64 "
                         f"(call (inst capacity_h T) (get {qvar} buf)))")
        elif kind == "pop":
            lines.append(
                f"    (let r{idx} (call (inst pop T) {qvar} "
                f"(cast wrap T (add bias (const u64 200))) "
                f"(fnref (inst {cmp_name} T))))")
            lines.append(f"    (let q{idx} (get r{idx} queue))")
            lines.append(f"    (let v{idx} (get r{idx} value))")
            lines.append(f"    (drop r{idx})")
            qvar = f"q{idx}"
            lines.append(f"    (call println_u64 (cast wrap u64 v{idx}))")
            lines.append(f"    (call println_u64 "
                         f"(call (inst len_h T) (get {qvar} buf)))")
            lines.append(f"    (call println_u64 "
                         f"(call (inst capacity_h T) (get {qvar} buf)))")
            lines.append(
                f"    (call println_u64 (bytes.load_u64_le "
                f"(get {qvar} buf) (const u64 16) (const u64 0)))")
        elif kind == "peek":
            lines.append(
                f"    (let r{idx} (call (inst peek_or T) {qvar} "
                f"(cast wrap T (add bias (const u64 200))) "
                f"(fnref (inst cmp_key_gt T))))")
            lines.append(f"    (let q{idx} (get r{idx} queue))")
            lines.append(f"    (let v{idx} (get r{idx} value))")
            lines.append(f"    (drop r{idx})")
            qvar = f"q{idx}"
            lines.append(f"    (call println_u64 (cast wrap u64 v{idx}))")
            lines.append(f"    (call println_u64 "
                         f"(call (inst len_h T) (get {qvar} buf)))")
            lines.append(f"    (call println_u64 "
                         f"(call (inst capacity_h T) (get {qvar} buf)))")
        else:
            lines.append(f"    (let q{idx} (call (inst clear T) {qvar}))")
            qvar = f"q{idx}"
            lines.append(f"    (call println_u64 "
                         f"(call (inst len_h T) (get {qvar} buf)))")
            lines.append(f"    (call println_u64 "
                         f"(call (inst capacity_h T) (get {qvar} buf)))")
            lines.append(
                f"    (call println_u64 (bytes.load_u64_le "
                f"(get {qvar} buf) (const u64 16) (const u64 0)))")
    lines.append(f"    (call (inst free T) {qvar})")
    lines.append(f'    (println "{name} ok")')
    lines.append("    (return (const unit)))")
    return "\n".join(lines)


STAB_VALS = [55, 18, 49, 52, 25, 5, 48]
STAB_OPS = ([("push", v) for v in STAB_VALS] +
            [("pop", 0) for _ in STAB_VALS])
STAB_MIN_SRC = emit_ops_fn("check_stab_min", STAB_OPS, "cmp_key_lt", False)
STAB_MAX_SRC = emit_ops_fn("check_stab_max", STAB_OPS, "cmp_key_gt", True)

MODEL_OPS = [
    ("push", 0x05), ("push", 0x12), ("push", 0x37), ("push", 0x05),
    ("push", 0x31), ("peek", 0), ("pop", 0), ("push", 0x11), ("pop", 0),
    ("clear", 0), ("peek", 0), ("pop", 0),
    ("push", 0x22), ("push", 0x20), ("push", 0x27), ("push", 0x03),
    ("push", 0x04), ("push", 0x05), ("push", 0x26), ("push", 0x17),
    ("push", 0x08), ("peek", 0), ("pop", 0), ("pop", 0), ("clear", 0),
    ("push", 0x11), ("push", 0x10), ("pop", 0), ("pop", 0), ("peek", 0),
]
MODEL_SRC = emit_ops_fn("check_model_b", MODEL_OPS, "cmp_key_lt", False)

FUZZ_B_SEED = 0x67707101
FUZZ_B_STEPS = 48
fuzz_x = FUZZ_B_SEED
FUZZ_OPS = []
for _ in range(FUZZ_B_STEPS):
    fuzz_x = (fuzz_x * MUL64 + INC64) & MASK64
    op = (fuzz_x >> 59) & 7
    ek = (fuzz_x >> 4) & 7
    ep = (fuzz_x >> 12) & 15
    val = (ek << 4) | ep
    if op < 4:
        FUZZ_OPS.append(("push", val))
    elif op in (4, 7):
        FUZZ_OPS.append(("pop", 0))
    elif op == 5:
        FUZZ_OPS.append(("peek", 0))
    else:
        FUZZ_OPS.append(("clear", 0))
FUZZ_SRC = emit_ops_fn("check_fuzz_b", FUZZ_OPS, "cmp_key_lt", False)


def gpq_valid(blen, cap, n, stride, flags, ty_size):
    if stride != ty_size or flags != 0:
        return False
    if blen < 32 or cap < 1 or cap > 1048576:
        return False
    if (cap & (cap - 1)) != 0:
        return False
    if blen != 32 + cap * 16 or n > cap:
        return False
    return True


FORGED_B_SEED = 0x67707102
frng = FORGED_B_SEED
forged_cases = []
blens = [32, 48, 64, 80, 96, 144]
caps = [0, 1, 2, 3, 4, 5, 7, 8, 16, 1048576, 1048577]
strides = [0, 1, 2, 4, 8]
flags_vals = [0, 1, 2, 3, 0x80000000, 0xffffffff]
while len(forged_cases) < 12:
    frng = (frng * MUL64 + INC64) & MASK64
    frng2 = (frng * MUL64 + INC64) & MASK64
    ty_idx = len(forged_cases) % 3
    ty = TYPES3[ty_idx]
    ty_size = {"u8": 1, "u32": 4, "u64": 8}[ty]
    blen = blens[frng % len(blens)]
    cap = caps[(frng >> 8) % len(caps)]
    n = (frng >> 16) % 20
    seq = frng2
    stride = strides[(frng >> 24) % len(strides)]
    flags = flags_vals[(frng >> 32) % len(flags_vals)]
    if gpq_valid(blen, cap, n, stride, flags, ty_size):
        flags = 1
        if gpq_valid(blen, cap, n, stride, flags, ty_size):
            continue
    forged_cases.append((ty, blen, cap, n, seq, stride, flags))

forged_lines = [
    "  (fn check_forged_fuzz",
    "    (params) (ret unit) (effects io alloc abort)",
    '    (println "forged-fuzz")',
]
for i, (ty, blen, cap, n, seq, stride, flags) in enumerate(forged_cases):
    forged_lines.extend([
        f"    (let ff{i} (call forged_header (const u64 {blen})",
        f"      (const u64 {cap}) (const u64 {n}) (const u64 {seq})",
        f"      (const u64 {stride}) (const u64 {flags})))",
        f"    (call assert_true (gt ff{i} (const i64 0)))",
        f"    (call (inst guard_invalid {ty}) ff{i} "
        f"(const u64 {blen}) (const u64 {n})",
        f"      (const u64 {cap}) (cast wrap u32 (const u64 {stride}))",
        f"      (cast wrap u32 (const u64 {flags})))",
        f"    (bytes.free ff{i})",
    ])
forged_lines.extend([
    '    (println "forged-fuzz ok")',
    "    (return (const unit)))",
])
FORGED_FUZZ_SRC = "\n".join(forged_lines)

# Ordered calls of stage B generic checks in main plus expected stdout.
STAGE_B_CALLS = []
STAGE_B_EXPECTED = []


def add_generic_call(fn_name, kind, ops, cmp_name, max_heap):
    for ty in TYPES3:
        label = f"{kind} {ty}"
        bias = BIAS[ty]
        STAGE_B_CALLS.append(
            f'    (call (inst {fn_name} {ty}) "{label}" '
            f'(const u64 {bias}))')
        STAGE_B_EXPECTED.append(label)
        STAGE_B_EXPECTED.extend(model_expected(ops, bias, max_heap))
        STAGE_B_EXPECTED.append(f"{fn_name} ok")


add_generic_call("check_stab_min", "stab-min", STAB_OPS,
                 "cmp_key_lt", False)
add_generic_call("check_stab_max", "stab-max", STAB_OPS,
                 "cmp_key_gt", True)
# basic-b, clear-b and mismatch-b have fixed output computed below.
for ty in TYPES3:
    base = {"u8": 10, "u32": 1000, "u64": 100000}[ty]
    label = f"basic-b {ty}"
    fb = base + 170
    STAGE_B_CALLS.append(
        f'    (call (inst check_basic_b {ty}) "{label}" '
        f'(const u64 {base}) (const u64 {fb}))')
    STAGE_B_EXPECTED.extend([
        label, "empty",
        str(fb), "0", "8",
        str(fb), "0", "8", "0",
        "single",
        str(base + 7), "1", "8",
        str(base + 7), "0", "8", "1", "0", "8",
        str(fb), "0", "8", "1",
        "basic-b ok",
    ])
for ty in TYPES3:
    base = {"u8": 10, "u32": 1000, "u64": 100000}[ty]
    bias = BIAS[ty]
    label = f"clear-b {ty}"
    STAGE_B_CALLS.append(
        f'    (call (inst check_clear_b {ty}) "{label}" '
        f'(const u64 {base}) (const u64 {bias}))')
    STAGE_B_EXPECTED.extend([
        label, "emptyclear",
        "0", "8", "0", "0",
        "clearreset",
        "0", "16", "0", "16", "0", "0",
        "2",
        str(bias + 55), "1",
        str(bias + 49), "0",
        "clear-b ok",
    ])
add_generic_call("check_model_b", "model-b", MODEL_OPS,
                 "cmp_key_lt", False)
add_generic_call("check_fuzz_b", "fuzz-b", FUZZ_OPS,
                 "cmp_key_lt", False)
for ty in TYPES3:
    base = {"u8": 10, "u32": 1000, "u64": 100000}[ty]
    label = f"mismatch-b {ty}"
    STAGE_B_CALLS.append(
        f'    (call (inst check_mismatch_b {ty}) "{label}" '
        f'(const u64 {base}))')
    STAGE_B_EXPECTED.extend([label, "mismatch-b ok"])
STAGE_B_CALLS.append("    (call check_maxcap_b)")
STAGE_B_EXPECTED.extend([
    "maxcap-b", "peek", "42", "1048576", "4242",
    "clear", "0", "1048576", "0", "0", "1048576",
    "pop", "42", "1048575", "1048575", "1048576", "4242",
    "maxcap-b ok",
])
STAGE_B_CALLS.append("    (call check_forged_fuzz)")
STAGE_B_EXPECTED.extend(["forged-fuzz", "forged-fuzz ok"])

STAGE_B_SOURCE = "\n".join([
    STATIC_B_HELPERS,
    STAB_MIN_SRC,
    STAB_MAX_SRC,
    MODEL_SRC,
    FUZZ_SRC,
    FORGED_FUZZ_SRC,
])

# ---------------------------------------------------------------------------
# Expected stdout and main smoke program.
# ---------------------------------------------------------------------------
expected_lines = ["helpers", "before", "helpers ok"]


def resolve_exp(exp, base):
    out = []
    for entry in exp:
        if entry.startswith("MINVAL:") or entry.startswith("MAXVAL:") \
                or entry.startswith("GROWVAL:"):
            _, v, s = entry.split(":")
            out.extend([str(base + int(v)), s])
        else:
            out.append(entry)
    return out


for label, base in (("u8", 10), ("u32", 1000), ("u64", 100000)):
    expected_lines.append(label)
    expected_lines.extend(resolve_exp(CHECK_TYPE_EXP, base))
for label, base in (("growth u8", 10), ("growth u32", 1000),
                    ("growth u64", 100000)):
    expected_lines.append(label)
    expected_lines.extend(resolve_exp(CHECK_GROWTH_EXP, base))
expected_lines.extend([
    "u16", "u16 ok",
    "negative", "negative ok",
    "invalid", "invalid ok",
    "mismatch", "mismatch ok",
    "grow_direct", "grow_direct ok",
    "maxcap", "maxcap ok",
])
expected_lines.extend(STAGE_B_EXPECTED)
expected_lines.append("gpq smoke ok")
expected = ("\n".join(expected_lines) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlgpq-"))
src = tmp / "gpq_smoke.anl"
src.write_text(f'''(anl 1 (module gpq_smoke_test)
  (import "{ANLS}/gpq.anl"
    (only GPQ GPQPop GPQPeek new len_h capacity_h len capacity push pop
          peek_or clear free max_cap initial_cap
          header_len slot_size slot_off supported valid load_elem store_elem
          before grow_h invalid))
  (import "{ANLS}/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i64))
  (import "{ANLS}/io.anl" (only println_u64))

{STATIC_HELPERS}
{STATIC_OPS}
{CHECK_INVALID_SRC}
{CHECK_TYPE_SRC}
{CHECK_GROWTH_SRC}
{STAGE_B_SOURCE}
  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call check_helpers)
    (call (inst check_type u8) "u8" (const u64 10))
    (call (inst check_type u32) "u32" (const u64 1000))
    (call (inst check_type u64) "u64" (const u64 100000))
    (call (inst check_growth u8) "growth u8" (const u64 10))
    (call (inst check_growth u32) "growth u32" (const u64 1000))
    (call (inst check_growth u64) "growth u64" (const u64 100000))
    (call check_u16)
    (call check_negative)
    (call check_invalid)
    (call check_mismatch)
    (call check_grow_direct)
    (call check_maxcap)
  ''' + "\n".join(STAGE_B_CALLS) + f'''
    (println "gpq smoke ok")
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
exe = tmp / "gpq_smoke"
rb = run("build", src, "-o", exe)
if rb.returncode != 0 or rb.stderr:
    fail("native build failed", rb.stderr)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, env=asan_env(), timeout=180)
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
for needle in ("gpq_5F_5Fnew__", "gpq_5F_5Fpush__", "gpq_5F_5Ffree__",
               "gpq_5F_5Flen_5Fh__", "gpq_5F_5Fcapacity_5Fh__",
               "gpq_5F_5Fvalid__", "gpq_5F_5Fload_5Felem__",
               "gpq_5F_5Fstore_5Felem__", "gpq_5F_5Fbefore__",
               "gpq_5F_5Fgrow_5Fh__", "gpq_5F_5Fsupported__",
               "gpq_5F_5Finvalid__", "gpq_5F_5Fpop__",
               "gpq_5F_5Fpeek_5For__", "gpq_5F_5Fclear__"):
    if not any(needle in sym for sym in syms):
        fail(f"emit-llvm missing monomorphized instance for {needle}")
for suffix in ("u8", "u32", "u64"):
    for fn_needle in ("gpq_5F_5Fpush__", "gpq_5F_5Fpop__",
                      "gpq_5F_5Fpeek_5For__", "gpq_5F_5Fclear__"):
        if not any(fn_needle in sym and sym.endswith(suffix)
                   for sym in syms):
            fail(f"emit-llvm missing {fn_needle} instance for {suffix}")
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
                      env=asan_env(), timeout=180)
if hres.returncode != 0 or hres.stderr or hres.stdout != b"Hello, World!\n":
    fail("non-generic hello regression",
         f"rc={hres.returncode}", hres.stdout, hres.stderr)
print("non-generic hello unchanged: Hello, World!")

# Cross-module .anh template round-trip and consumption.
cross = tmp / "cross"
cross.mkdir()
lib_src = cross / "gpq_lib.anl"
lib_src.write_text(f'''(anl 1
  (module gpq_cross_lib)
  (import "{ANLS}/gpq.anl"
    (only GPQ new push load_elem len_h slot_off free))
  (fn cmp_lt
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (lt a b)))
  (fn push_generic
    (type-params (T))
    (params (x T) (y T)) (ret T) (effects alloc)
    (let q0 (call (inst new T)))
    (let q1 (call (inst push T) q0 x (fnref (inst cmp_lt T))))
    (let q2 (call (inst push T) q1 y (fnref (inst cmp_lt T))))
    (let h (get q2 buf))
    (let v (call (inst load_elem T) h (call slot_off (const u64 0))))
    (call (inst free T) q2)
    (return v)))
''')
lib_anh = cross / "gpq_lib.anh"
lib_anh2 = cross / "gpq_lib2.anh"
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
    "(type struct std__gpq__GPQ (type-params (T)) (field buf i64) "
    "(field len u64) (field cap u64) (field stride u32) "
    "(field flags u32))",
    "(fn std__gpq__max_cap",
    "(fn std__gpq__initial_cap",
    "(fn std__gpq__header_len",
    "(fn std__gpq__slot_size",
    "(fn std__gpq__slot_off",
    "(fn std__gpq__supported (type-params (T))",
    "(fn std__gpq__valid (type-params (T))",
    "(fn std__gpq__load_elem (type-params (T))",
    "(fn std__gpq__store_elem (type-params (T))",
    "(fn std__gpq__before (type-params (T)) (params (a T) (sa u64) "
    "(b T) (sb u64) (cmp (fn (params T T) (ret bool) (effects))))",
    "(fn std__gpq__invalid (type-params (T))",
    "(fn std__gpq__grow_h (type-params (T))",
    "(fn std__gpq__new (type-params (T))",
    "(fn std__gpq__len_h (type-params (T))",
    "(fn std__gpq__capacity_h (type-params (T))",
    "(fn std__gpq__len (type-params (T))",
    "(fn std__gpq__capacity (type-params (T))",
    "(fn std__gpq__push (type-params (T)) (params (v (std__gpq__GPQ T)) "
    "(x T) (cmp (fn (params T T) (ret bool) (effects)))) "
    "(ret (std__gpq__GPQ T)) (effects alloc)",
    "(fn std__gpq__free (type-params (T))",
    "(fn cmp_lt (type-params (T))",
    "(fn push_generic (type-params (T))",
    "(call (inst std__gpq__push T)",
    "(fnref (inst cmp_lt T))",
]
for needle in anh_needles:
    if needle not in anh_text:
        fail(f"cross-module .anh missing {needle!r}", anh_text)
print(f"cross-module .anh sha256={sha256(lib_anh.read_bytes())}")
for needle in anh_needles:
    print(f"  anh templates contains: {needle}")
rchk = run("anh", "--check", lib_anh, lib_src)
if (rchk.returncode != 0 or rchk.stderr or
        b"anh check ok: gpq_cross_lib" not in rchk.stdout):
    fail("anh --check failed", rchk.stdout, rchk.stderr)
print("anh --check:", rchk.stdout.decode("utf-8").strip())

cross_src = cross / "gpq_cross_main.anl"
cross_src.write_text(f'''(anl 1
  (module gpq_cross_main)
  (import "{lib_src}" (only push_generic cmp_lt))
  (import "{ANLS}/gpq.anl"
    (only GPQ new push load_elem slot_off capacity_h len_h free))
  (import "{ANLS}/io.anl" (only println_u64))
  (fn main
    (params) (ret u32) (effects io alloc)
    (call println_u64
      (call (inst push_generic u64) (const u64 9) (const u64 4)))
    (call println_u64
      (cast wrap u64
        (call (inst push_generic u8) (const u8 9) (const u8 4))))
    (call println_u64
      (cast wrap u64
        (call (inst push_generic u32) (const u32 9) (const u32 4))))
    (let q0 (call (inst new u64)))
    (let q1 (call (inst push u64) q0 (const u64 8)
      (fnref (inst cmp_lt u64))))
    (let q2 (call (inst push u64) q1 (const u64 2)
      (fnref (inst cmp_lt u64))))
    (let h (get q2 buf))
    (call println_u64
      (call (inst load_elem u64) h (call slot_off (const u64 0))))
    (call println_u64 (call (inst capacity_h u64) h))
    (call println_u64 (call (inst len_h u64) h))
    (call (inst free u64) q2)
    (return (const u32 0))))
''')
cross_expected = b"4\n4\n4\n2\n8\n2\n"
rc = run("check", cross_src)
if (rc.returncode != 0 or rc.stderr or
        b"check ok: gpq_cross_main" not in rc.stdout):
    fail("cross check failed", rc.stdout, rc.stderr)
print("cross check:", rc.stdout.decode("utf-8").strip())
rr = run("run", cross_src)
if rr.returncode != 0 or rr.stderr:
    fail("cross interpreter failed", f"rc={rr.returncode}", rr.stderr)
cross_interp_lines = split_interp(rr.stdout, cross_expected)
if cross_interp_lines is None:
    fail("cross interpreter stdout mismatch",
         f"expected: {cross_expected!r}", f"got: {rr.stdout!r}")
cross_exe = cross / "gpq_cross_main"
rb2 = run("build", cross_src, "-o", cross_exe)
if rb2.returncode != 0 or rb2.stderr:
    fail("cross native build failed", rb2.stderr)
print("cross build with matching .anh: ok")
rxn = subprocess.run([str(cross_exe)], cwd=str(ROOT),
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                     env=asan_env(), timeout=180)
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

# Template body change detection in the library template.
lib_text = lib_src.read_text()
body_mut_text = lib_text.replace(
    "    (call (inst free T) q2)\n    (return v))",
    "    (let extra (call (inst len_h T) h))\n"
    "    (drop extra)\n"
    "    (call (inst free T) q2)\n    (return v))", 1)
if body_mut_text == lib_text:
    fail("failed to construct generic template body edit")
lib_body = cross / "gpq_lib_body.anl"
lib_body.write_text(body_mut_text)
rbody = run("check", lib_body)
if (rbody.returncode != 0 or rbody.stderr or
        b"check ok: gpq_cross_lib" not in rbody.stdout):
    fail("template body edit check failed", rbody.stdout, rbody.stderr)
rbody_chk = run("anh", "--check", lib_anh, lib_body)
body_err = rbody_chk.stderr.decode("utf-8", "replace")
if rbody_chk.returncode != 1:
    fail("template body edit --check expected rc=1",
         f"rc={rbody_chk.returncode}", body_err)
for needle in ("anh check failed:", "template function push_generic:"):
    if needle not in body_err:
        fail(f"template body edit --check missing {needle!r}", body_err)
print("anh template body change: detected")

# Mutating the imported std.gpq template body in a temp copy is detected.
gpq_src_text = (ANLS / "gpq.anl").read_text()
push_marker = ("    (ret (GPQ T))\n    (effects alloc)\n"
               "    (let h (get v buf))")
if push_marker not in gpq_src_text:
    fail("gpq push template signature marker not found")
dep_mut_text = gpq_src_text.replace(
    push_marker,
    "    (ret (GPQ T))\n    (effects alloc)\n"
    "    (let fuzz_noop (const u64 0))\n"
    "    (drop fuzz_noop)\n"
    "    (let h (get v buf))", 1)
dep_mut = cross / "gpq_dep_mut.anl"
dep_mut.write_text(dep_mut_text)
lib_dep = cross / "gpq_lib_depmut.anl"
lib_dep.write_text(lib_text.replace(f"{ANLS}/gpq.anl",
                                    str(dep_mut), 1))
rdep = run("check", lib_dep)
if (rdep.returncode != 0 or rdep.stderr or
        b"check ok: gpq_cross_lib" not in rdep.stdout):
    fail("std.gpq template mutation check failed", rdep.stdout, rdep.stderr)
rdep_chk = run("anh", "--check", lib_anh, lib_dep)
dep_err = rdep_chk.stderr.decode("utf-8", "replace")
if rdep_chk.returncode != 1:
    fail("std.gpq template change --check expected rc=1",
         f"rc={rdep_chk.returncode}", dep_err)
for needle in ("anh check failed:", "template function std__gpq__push:",
               "(fuzz_noop u64)"):
    if needle not in dep_err:
        fail(f"std.gpq template change --check missing {needle!r}", dep_err)
print("anh std.gpq template change: detected")

# Deleting the std.gpq push template entry from .anh triggers
# E_TYPE_INVALID [INTERFACE] missing-template diagnostic.
anh_lines = lib_anh.read_text().splitlines(keepends=True)
kept_lines = [ln for ln in anh_lines
              if "(fn std__gpq__push (type-params (T))" not in ln]
if len(kept_lines) != len(anh_lines) - 1:
    fail("failed to delete std__gpq__push template entry",
         f"before={len(anh_lines)} after={len(kept_lines)}")
missing_anh = cross / "gpq_lib_missing.anh"
missing_anh.write_text("".join(kept_lines))
rmiss = run("anh", "--check", missing_anh, lib_src)
miss_err = rmiss.stderr.decode("utf-8", "replace")
if rmiss.returncode != 1:
    fail("missing template --check expected rc=1",
         f"rc={rmiss.returncode}", miss_err)
miss_needles = (
    "anh check failed:",
    "template function std__gpq__push: missing in interface",
    "E_TYPE_INVALID [INTERFACE] generic template for "
    "gpq_cross_lib.std__gpq__push<T> is missing from interface",
)
for needle in miss_needles:
    if needle not in miss_err:
        fail(f"missing template --check missing {needle!r}", miss_err)
print("anh missing std.gpq template: E_TYPE_INVALID detected")

# Tampering with the checked .anh rejects the consumer build without
# leaving artifacts or cache entries.
orig_anh_bytes = lib_anh.read_bytes()
lib_anh.write_text("".join(kept_lines))
tampered_exe = cross / "gpq_cross_tampered"
rtamp = run("build", cross_src, "-o", tampered_exe)
tamp_err = rtamp.stderr.decode("utf-8", "replace")
if rtamp.returncode != 1:
    fail("tampered .anh build expected rc=1",
         f"rc={rtamp.returncode}", tamp_err)
for needle in ("interface mismatch:", "gpq_lib.anh") + miss_needles[1:]:
    if needle not in tamp_err:
        fail(f"tampered .anh build missing {needle!r}", tamp_err)
if (tampered_exe.exists() or
        Path(str(tampered_exe) + ".anlcache").exists()):
    fail("tampered .anh build left output or cache")
lib_anh.write_bytes(orig_anh_bytes)
print("consumer build with tampered .anh: interface mismatch detected")

# Cross-module emit-llvm determinism and instance symbols.
cll1 = run("emit-llvm", cross_src)
cll2 = run("emit-llvm", cross_src)
if (cll1.returncode != 0 or cll1.stderr or
        cll2.returncode != 0 or cll2.stderr):
    fail("cross emit-llvm failed", cll1.stderr, cll2.stderr)
if cll1.stdout != cll2.stdout:
    fail("cross emit-llvm is not deterministic")
ch1 = sha256(cll1.stdout)
ch2 = sha256(cll2.stdout)
if b"anl_mono_" not in cll1.stdout:
    fail("cross emit-llvm missing monomorphized instances")
for forbidden in (b"(type-params", b"(inst "):
    if forbidden in cll1.stdout:
        fail(f"cross emit-llvm leaked {forbidden!r}")
csyms = sorted(set(m.decode() for m in
                   re.findall(rb"anl_mono_[A-Za-z0-9_]+", cll1.stdout)))
for needle in ("push_5Fgeneric__", "gpq_5F_5Fpush__",
               "cmp_5Flt__"):
    if not any(needle in sym for sym in csyms):
        fail(f"cross emit-llvm missing symbol {needle}")
print(f"cross emit-llvm sha256 run1={ch1} run2={ch2} identical=yes")

# Cross-module stage B .anh round-trip, pop/peek_or consumption and
# emit-llvm determinism.
blib_src = cross / "gpq_b_lib.anl"
blib_src.write_text(f"""(anl 1
  (module gpq_b_cross_lib)
  (import "{ANLS}/gpq.anl"
    (only GPQ GPQPop GPQPeek new push pop peek_or clear free))
  (fn cmp
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (lt a b)))
  (fn push_one
    (type-params (T))
    (params (q (GPQ T)) (x T)) (ret (GPQ T)) (effects alloc)
    (return (call (inst push T) q x (fnref (inst cmp T)))))
  (fn pop_one
    (type-params (T))
    (params (q (GPQ T)) (fallback T)) (ret (GPQPop T)) (effects alloc)
    (return (call (inst pop T) q fallback (fnref (inst cmp T)))))
  (fn peek_one
    (type-params (T))
    (params (q (GPQ T)) (fallback T)) (ret (GPQPeek T))
    (effects alloc)
    (return (call (inst peek_or T) q fallback (fnref (inst cmp T)))))
  (fn clear_one
    (type-params (T))
    (params (q (GPQ T))) (ret (GPQ T)) (effects alloc)
    (return (call (inst clear T) q))))
""")
blib_anh = cross / "gpq_b_lib.anh"
blib_anh2 = cross / "gpq_b_lib2.anh"
br1 = run("anh", blib_src, "-o", blib_anh)
br2 = run("anh", blib_src, "-o", blib_anh2)
if br1.returncode != 0 or br1.stderr or br2.returncode != 0 or br2.stderr:
    fail("stage B anh generation failed", br1.stderr, br2.stderr)
if blib_anh.read_bytes() != blib_anh2.read_bytes():
    fail("stage B anh output is not deterministic")
banh_text = blib_anh.read_text()
b_anh_needles = [
    "(type struct std__gpq__GPQPop (type-params (T)) "
    "(field queue (std__gpq__GPQ T)) (field value T))",
    "(type struct std__gpq__GPQPeek (type-params (T)) "
    "(field queue (std__gpq__GPQ T)) (field value T))",
    "(fn std__gpq__pop (type-params (T))",
    "(fn std__gpq__peek_or (type-params (T))",
    "(fn std__gpq__clear (type-params (T))",
    "(fn cmp (type-params (T))",
    "(call (inst std__gpq__pop T)",
    "(call (inst std__gpq__peek_or T)",
    "(call (inst std__gpq__clear T)",
]
for needle in b_anh_needles:
    if needle not in banh_text:
        fail(f"stage B .anh missing {needle!r}", banh_text)
print(f"cross stage B .anh sha256={sha256(blib_anh.read_bytes())}")

bcross_src = cross / "gpq_b_cross_main.anl"
bcross_src.write_text(f"""(anl 1
  (module gpq_b_cross_main)
  (import "{blib_src}" (only cmp push_one pop_one peek_one))
  (import "{ANLS}/gpq.anl"
    (only GPQ GPQPop GPQPeek new push pop peek_or clear free
          capacity_h len_h))
  (import "{ANLS}/io.anl" (only println_u64))
  (fn main
    (params) (ret u32) (effects io alloc)
    (let q0 (call (inst new u64)))
    (let q1 (call (inst push u64) q0 (const u64 9)
      (fnref (inst cmp u64))))
    (let q2 (call (inst push u64) q1 (const u64 4)
      (fnref (inst cmp u64))))
    (let pk (call (inst peek_or u64) q2 (const u64 77)
      (fnref (inst cmp u64))))
    (let pkq (get pk queue))
    (let pkv (get pk value))
    (drop pk)
    (call println_u64 pkv)
    (let r1 (call (inst pop u64) pkq (const u64 55)
      (fnref (inst cmp u64))))
    (let q3 (get r1 queue))
    (let v1 (get r1 value))
    (drop r1)
    (call println_u64 v1)
    (let r2 (call (inst pop_one u64) q3 (const u64 66)))
    (let q4 (get r2 queue))
    (let v2 (get r2 value))
    (drop r2)
    (call println_u64 v2)
    (let r3 (call (inst pop_one u64) q4 (const u64 66)))
    (let q5 (get r3 queue))
    (let v3 (get r3 value))
    (drop r3)
    (call println_u64 v3)
    (let pk2 (call (inst peek_one u64) q5 (const u64 88)))
    (let q6 (get pk2 queue))
    (let v4 (get pk2 value))
    (drop pk2)
    (call println_u64 v4)
    (let q7 (call (inst push_one u64) q6 (const u64 3)))
    (let q8 (call (inst clear u64) q7))
    (call println_u64 (get q8 len))
    (call println_u64 (call (inst capacity_h u64) (get q8 buf)))
    (call println_u64 (call (inst len_h u64) (get q8 buf)))
    (call (inst free u64) q8)
    (return (const u32 0))))
""")
bcross_expected = b"4\n4\n9\n66\n88\n0\n8\n0\n"
brc = run("check", bcross_src)
if (brc.returncode != 0 or brc.stderr or
        b"check ok: gpq_b_cross_main" not in brc.stdout):
    fail("stage B cross check failed", brc.stdout, brc.stderr)
print("cross stage B check:", brc.stdout.decode("utf-8").strip())
brr = run("run", bcross_src)
if brr.returncode != 0 or brr.stderr:
    fail("stage B cross interpreter failed", f"rc={brr.returncode}",
         brr.stderr)
bcross_interp_lines = split_interp(brr.stdout, bcross_expected)
if bcross_interp_lines is None:
    fail("stage B cross interpreter stdout mismatch",
         f"expected: {bcross_expected!r}", f"got: {brr.stdout!r}")
bcross_exe = cross / "gpq_b_cross_main"
brb = run("build", bcross_src, "-o", bcross_exe)
if brb.returncode != 0 or brb.stderr:
    fail("stage B cross native build failed", brb.stderr)
brxn = subprocess.run([str(bcross_exe)], cwd=str(ROOT),
                      stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                      env=asan_env(), timeout=180)
if brxn.returncode != 0:
    fail("stage B cross native executable failed",
         f"rc={brxn.returncode}", brxn.stderr)
check_sanitizer("stage B cross native", brxn.stderr)
if brxn.stderr:
    fail("stage B cross native executable wrote stderr", brxn.stderr)
if brxn.stdout != bcross_expected:
    fail("stage B cross native stdout mismatch",
         f"expected: {bcross_expected!r}", f"got: {brxn.stdout!r}")
if bcross_interp_lines != brxn.stdout.splitlines():
    fail("stage B cross interpreter/native stdout lines differ",
         bcross_interp_lines, brxn.stdout.splitlines())
print("cross stage B program stdout:")
sys.stdout.write(brxn.stdout.decode("utf-8"))
bll1 = run("emit-llvm", bcross_src)
bll2 = run("emit-llvm", bcross_src)
if (bll1.returncode != 0 or bll1.stderr or
        bll2.returncode != 0 or bll2.stderr):
    fail("stage B cross emit-llvm failed", bll1.stderr, bll2.stderr)
if bll1.stdout != bll2.stdout:
    fail("stage B cross emit-llvm is not deterministic")
bh1 = sha256(bll1.stdout)
bh2 = sha256(bll2.stdout)
if b"anl_mono_" not in bll1.stdout:
    fail("stage B cross emit-llvm missing monomorphized instances")
for forbidden in (b"(type-params", b"(inst "):
    if forbidden in bll1.stdout:
        fail(f"stage B cross emit-llvm leaked {forbidden!r}")
bsyms = sorted(set(m.decode() for m in
                   re.findall(rb"anl_mono_[A-Za-z0-9_]+", bll1.stdout)))
for needle in ("gpq_5F_5Fpop__", "gpq_5F_5Fpeek_5For__",
               "gpq_5F_5Fclear__", "pop_5Fone__", "peek_5Fone__",
               "cmp__"):
    if not any(needle in sym for sym in bsyms):
        fail(f"stage B cross emit-llvm missing symbol {needle}")
print(f"cross stage B emit-llvm sha256 run1={bh1} run2={bh2} identical=yes")

# Negative probes.
probes = [
    ("omitted inst push",
     f'''(anl 1 (module gpq_bad_inst)
  (import "{ANLS}/gpq.anl" (only GPQ new push free))
  (fn cmp_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call push q (const u64 1) (fnref cmp_u64)))
    (call (inst free u64) q1)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "has type parameters; use (call (inst", "push")),
    ("io comparator",
     f'''(anl 1 (module gpq_bad_cmp_io)
  (import "{ANLS}/gpq.anl" (only GPQ new push free))
  (fn cmp_io (params (a u64) (b u64)) (ret bool) (effects io)
    (println "x")
    (return (lt a b)))
  (fn main (params) (ret u32) (effects io alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u64 1) (fnref cmp_io)))
    (call (inst free u64) q1)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("alloc comparator",
     f'''(anl 1 (module gpq_bad_cmp_alloc)
  (import "{ANLS}/gpq.anl" (only GPQ new push free))
  (fn cmp_alloc (params (a u64) (b u64)) (ret bool) (effects alloc)
    (drop a)
    (drop b)
    (return (const bool false)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u64 1)
      (fnref cmp_alloc)))
    (call (inst free u64) q1)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("one-param comparator",
     f'''(anl 1 (module gpq_bad_cmp1)
  (import "{ANLS}/gpq.anl" (only GPQ new push free))
  (fn cmp1 (params (a u64)) (ret bool) (effects)
    (return (lt a a)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u64 1) (fnref cmp1)))
    (call (inst free u64) q1)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("three-param comparator",
     f'''(anl 1 (module gpq_bad_cmp3)
  (import "{ANLS}/gpq.anl" (only GPQ new push free))
  (fn cmp3 (params (a u64) (b u64) (c u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u64 1) (fnref cmp3)))
    (call (inst free u64) q1)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("wrong comparator param type",
     f'''(anl 1 (module gpq_bad_cmp_pt)
  (import "{ANLS}/gpq.anl" (only GPQ new push free))
  (fn cmp_pt (params (a u32) (b u64)) (ret bool) (effects)
    (drop a)
    (drop b)
    (return (const bool false)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u64 1) (fnref cmp_pt)))
    (call (inst free u64) q1)
    (return (const u32 0))))
''',
     ("call argument type mismatch",)),
    ("wrong comparator return u64",
     f'''(anl 1 (module gpq_bad_cmp_ret64)
  (import "{ANLS}/gpq.anl" (only GPQ new push free))
  (fn cmp_r (params (a u64) (b u64)) (ret u64) (effects)
    (return a))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u64 1) (fnref cmp_r)))
    (call (inst free u64) q1)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("wrong comparator return unit",
     f'''(anl 1 (module gpq_bad_cmp_retunit)
  (import "{ANLS}/gpq.anl" (only GPQ new push free))
  (fn cmp_u (params (a u64) (b u64)) (ret unit) (effects)
    (drop a)
    (drop b)
    (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u64 1) (fnref cmp_u)))
    (call (inst free u64) q1)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("non-function comparator argument",
     f'''(anl 1 (module gpq_bad_cmp_value)
  (import "{ANLS}/gpq.anl" (only GPQ new push free))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u64 1)
      (const u64 0)))
    (call (inst free u64) q1)
    (return (const u32 0))))
''',
     ("call argument type mismatch",)),
    ("bare generic function comparator",
     f'''(anl 1 (module gpq_bad_cmp_generic)
  (import "{ANLS}/gpq.anl" (only GPQ new push free))
  (fn cmp_generic
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (lt a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u64 1)
      (fnref cmp_generic)))
    (call (inst free u64) q1)
    (return (const u32 0))))
''',
     ("generic function cmp_generic cannot be used as a function value",)),
    ("wrong x type",
     f'''(anl 1 (module gpq_bad_x)
  (import "{ANLS}/gpq.anl" (only GPQ new push free))
  (fn cmp_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u32 1)
      (fnref cmp_u64)))
    (call (inst free u64) q1)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("consumed queue after push",
     f'''(anl 1 (module gpq_bad_moved)
  (import "{ANLS}/gpq.anl" (only GPQ new push free))
  (fn cmp_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u64 1)
      (fnref cmp_u64)))
    (let h (get q buf))
    (call (inst free u64) q1)
    (drop h)
    (return (const u32 0))))
''',
     ("E_INIT_READ", "use of moved local")),
    ("consumed queue after free",
     f'''(anl 1 (module gpq_bad_moved_free)
  (import "{ANLS}/gpq.anl" (only GPQ new push free len))
  (fn cmp_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u64 1)
      (fnref cmp_u64)))
    (call (inst free u64) q1)
    (let n (call (inst len u64) q1))
    (drop n)
    (return (const u32 0))))
''',
     ("E_INIT_READ", "use of moved local")),
    ("wrong type-arg arity push",
     f'''(anl 1 (module gpq_bad_targs)
  (import "{ANLS}/gpq.anl" (only GPQ new push free))
  (fn cmp_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64 u32) q (const u64 1)
      (fnref cmp_u64)))
    (call (inst free u64) q1)
    (return (const u32 0))))
''',
     ("E_TYPE_MISMATCH", "expects 1 type argument")),
    ("missing type-arg new",
     f'''(anl 1 (module gpq_bad_targs_new)
  (import "{ANLS}/gpq.anl" (only GPQ new))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new)))
    (drop q)
    (return (const u32 0))))
''',
     ("E_TYPE_MISMATCH", "expects 1 type argument")),
    ("pure caller new effect mismatch",
     f'''(anl 1 (module gpq_bad_effect_new)
  (import "{ANLS}/gpq.anl" (only GPQ new))
  (fn pure_new (params) (ret (GPQ u64)) (effects)
    (return (call (inst new u64))))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call pure_new))
    (drop q)
    (return (const u32 0))))
''',
     ("E_EFFECT_MISMATCH",
      "operation effect is not allowed by function declaration")),
    ("pure caller push effect mismatch",
     f'''(anl 1 (module gpq_bad_effect_push)
  (import "{ANLS}/gpq.anl" (only GPQ new push free))
  (fn cmp_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn pure_push
    (params (v (GPQ u64)) (x u64)
      (cmp (fn (params u64 u64) (ret bool) (effects))))
    (ret (GPQ u64)) (effects)
    (return (call (inst push u64) v x cmp)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call pure_push q (const u64 1) (fnref cmp_u64)))
    (call (inst free u64) q1)
    (return (const u32 0))))
''',
     ("E_EFFECT_MISMATCH",
      "operation effect is not allowed by function declaration")),
    ("wrong fallback type pop",
     f'''(anl 1 (module gpq_bad_fb_pop)
  (import "{ANLS}/gpq.anl" (only GPQ new pop))
  (fn cmp_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let r (call (inst pop u64) q (const u32 0) (fnref cmp_u64)))
    (drop r)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("wrong fallback type peek_or",
     f'''(anl 1 (module gpq_bad_fb_peek)
  (import "{ANLS}/gpq.anl" (only GPQ new peek_or))
  (fn cmp_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let r (call (inst peek_or u64) q (const u32 0) (fnref cmp_u64)))
    (drop r)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("consumed queue after pop",
     f'''(anl 1 (module gpq_bad_moved_pop)
  (import "{ANLS}/gpq.anl" (only GPQ new push pop len))
  (fn cmp_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u64 1) (fnref cmp_u64)))
    (let r (call (inst pop u64) q1 (const u64 0) (fnref cmp_u64)))
    (drop r)
    (let n (call (inst len u64) q1))
    (drop n)
    (return (const u32 0))))
''',
     ("E_INIT_READ", "use of moved local")),
    ("consumed queue after peek_or",
     f'''(anl 1 (module gpq_bad_moved_peek)
  (import "{ANLS}/gpq.anl" (only GPQ new push peek_or len))
  (fn cmp_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u64 1) (fnref cmp_u64)))
    (let r (call (inst peek_or u64) q1 (const u64 0) (fnref cmp_u64)))
    (drop r)
    (let n (call (inst len u64) q1))
    (drop n)
    (return (const u32 0))))
''',
     ("E_INIT_READ", "use of moved local")),
    ("consumed queue after clear",
     f'''(anl 1 (module gpq_bad_moved_clear)
  (import "{ANLS}/gpq.anl" (only GPQ new push clear len))
  (fn cmp_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call (inst push u64) q (const u64 1) (fnref cmp_u64)))
    (let q2 (call (inst clear u64) q1))
    (drop q2)
    (let n (call (inst len u64) q1))
    (drop n)
    (return (const u32 0))))
''',
     ("E_INIT_READ", "use of moved local")),
    ("omitted inst pop",
     f'''(anl 1 (module gpq_bad_inst_pop)
  (import "{ANLS}/gpq.anl" (only GPQ new pop))
  (fn cmp_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let r (call pop q (const u64 0) (fnref cmp_u64)))
    (drop r)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "has type parameters; use (call (inst", "pop")),
    ("omitted inst peek_or",
     f'''(anl 1 (module gpq_bad_inst_peek)
  (import "{ANLS}/gpq.anl" (only GPQ new peek_or))
  (fn cmp_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let r (call peek_or q (const u64 0) (fnref cmp_u64)))
    (drop r)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "has type parameters; use (call (inst",
      "peek_or")),
    ("omitted inst clear",
     f'''(anl 1 (module gpq_bad_inst_clear)
  (import "{ANLS}/gpq.anl" (only GPQ new clear))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let q1 (call clear q))
    (drop q1)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "has type parameters; use (call (inst",
      "clear")),
    ("pure caller pop effect mismatch",
     f'''(anl 1 (module gpq_bad_effect_pop)
  (import "{ANLS}/gpq.anl" (only GPQ GPQPop new pop))
  (fn cmp_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b)))
  (fn pure_pop
    (params (v (GPQ u64)) (fallback u64)
      (cmp (fn (params u64 u64) (ret bool) (effects))))
    (ret (GPQPop u64)) (effects)
    (return (call (inst pop u64) v fallback cmp)))
  (fn main (params) (ret u32) (effects alloc)
    (let q (call (inst new u64)))
    (let r (call pure_pop q (const u64 0) (fnref cmp_u64)))
    (drop r)
    (return (const u32 0))))
''',
     ("E_EFFECT_MISMATCH",
      "operation effect is not allowed by function declaration")),
]
for idx, (label, text, needles) in enumerate(probes):
    probe = tmp / f"gpq_probe_{idx}.anl"
    probe.write_text(text)
    rp = run("check", probe)
    perr = (rp.stdout + rp.stderr).decode("utf-8", "replace")
    if rp.returncode != 1:
        fail(f"{label}: expected rc=1", f"rc={rp.returncode}", perr)
    for needle in needles:
        if needle not in perr:
            fail(f"{label}: missing {needle!r}", perr)
    print(f"{label}:", f"rc={rp.returncode}",
          perr.strip().splitlines()[0])

# Sync gate: docs/STDLIB.md copies are byte-identical and module count is 54.
stdlib_doc = ROOT / "docs" / "STDLIB.md"
sub_doc = ROOT / "anlang" / "docs" / "STDLIB.md"
if stdlib_doc.read_bytes() != sub_doc.read_bytes():
    fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
if "## `std.gpq`" not in stdlib_doc.read_text():
    fail("docs/STDLIB.md missing std.gpq section")
print("STDLIB docs identical and std.gpq documented")

mods = sorted(f.name for f in ANLS.glob("*.anl"))
if len(mods) != 54:
    fail("expected 54 stdlib modules", f"got {len(mods)}: {mods}")
readme_text = (ROOT / "README.md").read_text()
readme_cn_text = (ROOT / "README.zh-CN.md").read_text()
if "7 resources, 54 stdlib modules" not in readme_text:
    fail("README.md sync-test sample not updated to 54")
if "7 resources, 54 stdlib modules" not in readme_cn_text:
    fail("README.zh-CN.md sync-test sample not updated to 54")
mcp_text = (ROOT / "mcp" / "anlang_mcp.py").read_text()
if "List 54 standard library modules" not in mcp_text or "std.gpq" not in mcp_text:
    fail("mcp/anlang_mcp.py module count/listing not updated")
skill_text = (ROOT / ".claude" / "skills" / "anlang" / "SKILL.md").read_text()
if "std.gpq" not in skill_text:
    fail(".claude/skills/anlang/SKILL.md missing std.gpq")
sync_res = subprocess.run(
    [sys.executable, str(ROOT / "scripts" / "check_sync.py")],
    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if (sync_res.returncode != 0 or
        b"54 stdlib modules" not in sync_res.stdout):
    fail("sync check failed", sync_res.stdout, sync_res.stderr)
print("sync check ok: 18 MCP tools, 7 resources, 54 stdlib modules")

print("gpq smoke ok")

