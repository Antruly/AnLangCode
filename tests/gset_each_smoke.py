#!/usr/bin/env python3
"""Verify std.gset pure-callback each<K>/fold<K, A> on both backends.

Covers empty/single/u8/u32/u64/tombstone/growth/compaction/wrap layouts against
a Python reference model of gset slot placement and callback order, trap
callbacks on invalid/corrupted/forged/u16-sentinel paths with byte-identical
buffer checks, non-reentrant/effect/type/ownership negatives, .anh template
round-trips with (inst ...), emit-llvm determinism + anl_mono_ symbols, and
interpreter/native (ASan/LSan) line-by-line parity.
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
ANLS = ROOT / "anlang" / "lib" / "std"
MAGIC = 7454413357118914561
MASK64 = (1 << 64) - 1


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


def mix64(x):
    x &= MASK64
    x1 = (x ^ (x >> 33)) & MASK64
    x2 = (x1 * 18397679294719823053) & MASK64
    x3 = (x2 ^ (x2 >> 33)) & MASK64
    x4 = (x3 * 14181476777654086739) & MASK64
    x5 = (x4 ^ (x4 >> 33)) & MASK64
    return x5


class GSetModel:
    """Reference model mirroring std.gset layout/probing/growth/compaction."""

    def __init__(self, hash_fn=None):
        self.hash_fn = hash_fn or (lambda k: k & MASK64)
        self.cap = 8
        self.slots = [None] * 8
        self.length = 0
        self.tombs = 0

    def _probe_start(self, key, cap):
        return mix64(self.hash_fn(key)) & (cap - 1)

    def _rehash(self, new_cap):
        newslots = [None] * new_cap
        for cur in self.slots:
            if cur is not None and cur[0] == "live":
                key = cur[1]
                slot = self._probe_start(key, new_cap)
                while newslots[slot] is not None:
                    slot = (slot + 1) % new_cap
                newslots[slot] = cur
        self.slots = newslots
        self.cap = new_cap
        self.tombs = 0

    def insert(self, key):
        if (self.length + self.tombs) * 10 >= self.cap * 7:
            if self.length * 10 >= self.cap * 7:
                if self.cap >= 1048576:
                    raise RuntimeError("max capacity")
                self._rehash(self.cap * 2)
            else:
                self._rehash(self.cap)
        mask = self.cap - 1
        slot = self._probe_start(key, self.cap)
        first_tomb = None
        res = None
        existed = False
        for _ in range(self.cap):
            cur = self.slots[slot]
            if cur is None:
                res = first_tomb if first_tomb is not None else slot
                break
            if cur[0] == "live" and cur[1] == key:
                res = slot
                existed = True
                break
            if cur[0] == "tomb" and first_tomb is None:
                first_tomb = slot
            slot = (slot + 1) & mask
        if res is None:
            res = first_tomb
        if existed:
            return
        if self.slots[res] is not None and self.slots[res][0] == "tomb":
            self.tombs -= 1
        self.slots[res] = ("live", key)
        self.length += 1

    def remove(self, key):
        mask = self.cap - 1
        slot = self._probe_start(key, self.cap)
        for _ in range(self.cap):
            cur = self.slots[slot]
            if cur is None:
                return
            if cur[0] == "live" and cur[1] == key:
                self.slots[slot] = ("tomb",)
                self.length = max(self.length - 1, 0)
                self.tombs = min(self.tombs + 1, self.cap)
                return
            slot = (slot + 1) & mask

    def members(self):
        return [s[1] for s in self.slots
                if s is not None and s[0] == "live"]


def apply_ops(ops, hash_fn=None):
    model = GSetModel(hash_fn)
    for op in ops:
        if op[0] == "put":
            model.insert(op[1])
        else:
            model.remove(op[1])
    return model


def fold_hash(members):
    acc = 0
    for key in members:
        acc = (acc * 1000003 + key * 1009 + 1) & MASK64
    return acc


SCENARIOS = {
    "single": [("put", 7)],
    "tomb": [("put", 1), ("put", 2), ("put", 3), ("put", 4), ("put", 5),
             ("remove", 3)],
    "grow": [("put", k) for k in range(10)],
    "compact": [("put", 10), ("put", 11), ("put", 12), ("put", 13),
                ("put", 14), ("put", 15), ("remove", 10), ("remove", 12),
                ("put", 16)],
    "wrap": [("put", 2), ("put", 8), ("put", 22)],
}
MATRIX_OPS = [("put", 2), ("put", 8), ("put", 3)]
MATRIX_TYPES = ["u8", "u32", "u64"]

_compact = apply_ops(SCENARIOS["compact"])
if not (_compact.cap == 8 and _compact.tombs == 0 and _compact.length == 5):
    fail("compact scenario did not exercise same-cap tombstone compaction",
         f"cap={_compact.cap} tombs={_compact.tombs} len={_compact.length}")
_wrap = apply_ops(SCENARIOS["wrap"])
if _wrap.members() != [8, 22, 2]:
    fail("wrap scenario model mismatch", _wrap.members())

module_text = (ANLS / "gset.anl").read_text()
for forbidden in ("unsafe", "ptr."):
    if forbidden in module_text:
        fail(f"gset.anl contains forbidden token {forbidden!r}")
print("gset.anl source check: no unsafe/ptr.* tokens")

STATIC_HELPERS = r'''  (fn hash_any
    (type-params (T))
    (params (k T)) (ret u64) (effects)
    (return (cast wrap u64 k)))

  (fn eq_any
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (eq a b)))

  (fn hash_zero
    (type-params (T))
    (params (k T)) (ret u64) (effects)
    (drop k)
    (return (const u64 0)))

  (fn each_unit
    (type-params (K))
    (params (k K)) (ret unit) (effects)
    (drop k)
    (return (const unit)))

  (fn fold_mix
    (type-params (K))
    (params (acc u64) (k K)) (ret u64) (effects)
    (let ku (cast wrap u64 k))
    (return
      (add (add (mul acc (const u64 1000003))
                (mul ku (const u64 1009)))
           (const u64 1))))

  (fn put_k
    (type-params (K))
    (params (s (GSet K)) (k K))
    (ret (GSet K)) (effects alloc)
    (let r (call (inst insert K) s k
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let ok (get r ok))
    (let ins (get r inserted))
    (let s1 (get r set))
    (drop r)
    (drop ok)
    (drop ins)
    (return s1))

  (fn put_k_zero
    (type-params (K))
    (params (s (GSet K)) (k K))
    (ret (GSet K)) (effects alloc)
    (let r (call (inst insert K) s k
      (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let ok (get r ok))
    (let ins (get r inserted))
    (let s1 (get r set))
    (drop r)
    (drop ok)
    (drop ins)
    (return s1))

  (fn del_k
    (type-params (K))
    (params (s (GSet K)) (k K))
    (ret (GSet K)) (effects alloc)
    (let r (call (inst remove K) s k
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let ok (get r ok))
    (let rem (get r removed))
    (let s1 (get r set))
    (drop r)
    (drop ok)
    (drop rem)
    (return s1))

  (fn del_k_zero
    (type-params (K))
    (params (s (GSet K)) (k K))
    (ret (GSet K)) (effects alloc)
    (let r (call (inst remove K) s k
      (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let ok (get r ok))
    (let rem (get r removed))
    (let s1 (get r set))
    (drop r)
    (drop ok)
    (drop rem)
    (return s1))

  (fn snap
    (type-params (K))
    (params (h i64) (n u64) (c u64) (st u32) (fl u32))
    (ret (GSet K)) (effects)
    (return
      (make (GSet K)
        (field buf h)
        (field len n)
        (field cap c)
        (field stride st)
        (field flags fl))))

  (fn trap_each_u64
    (params (k u64)) (ret unit) (effects)
    (call trap_each_u64 (add k (const u64 1)))
    (return (const unit)))

  (fn trap_fold_u64
    (params (acc u64) (k u64)) (ret u64) (effects)
    (let r (call trap_fold_u64 acc (add k (const u64 1))))
    (drop r)
    (return acc))

  (fn trap_each_u16
    (params (k u16)) (ret unit) (effects)
    (call trap_each_u16 (add k (const u16 1)))
    (return (const unit)))

  (fn trap_fold_u16
    (params (acc u64) (k u16)) (ret u64) (effects)
    (let r (call trap_fold_u16 acc (add k (const u16 1))))
    (drop r)
    (return acc))

  (fn record_each_gset_u64
    (params (k u64)) (ret unit) (effects)
    (let base (band k (const u64 18446744073709551360)))
    (let caddr (add base (const u64 128)))
    (let cp (unsafe (ptr.from_u64 u64 caddr)))
    (let c (unsafe (ptr.load cp)))
    (let rec (add base (add (const u64 136) (mul c (const u64 8)))))
    (let rel (sub k base))
    (let rp (unsafe (ptr.from_u64 u64 rec)))
    (unsafe (ptr.store rp rel))
    (let cp2 (unsafe (ptr.from_u64 u64 caddr)))
    (unsafe (ptr.store cp2 (add c (const u64 1))))
    (return (const unit)))

  (fn print_records
    (params (side i64) (off u64))
    (ret unit) (effects io alloc abort)
    (let cnt (bytes.load_u64_le side (add off (const u64 128))
                                (const u64 0)))
    (call println_u64 cnt)
    (let i (const u64 0))
    (while (lt i cnt) (do
      (let roff (add off (add (const u64 136)
        (mul i (const u64 8)))))
      (let rel (bytes.load_u64_le side roff (const u64 0)))
      (call println_u64 rel)
      (set i (add i (const u64 1)))))
    (return (const unit)))
'''

sections = {}
current_section = ["run_empty_types"]


def emit(line):
    sections.setdefault(current_section[0], []).append("    " + line)


def section(name):
    current_section[0] = name


expected_lines = []


def expect(line):
    expected_lines.append(str(line))


def lit(ty, value):
    return f"(const {ty} {value})"


def emit_build(k_ty, ops, prefix, mode="normal"):
    count = 0
    emit(f"(let {prefix}0 (call (inst new {k_ty})))")
    cur = f"{prefix}0"
    for op in ops:
        count += 1
        nxt = f"{prefix}{count}"
        if op[0] == "put":
            key = op[1]
            if mode == "each":
                kval = f"(add p {lit('u64', key)})"
                emit(f"(let {nxt} (call (inst put_k_zero u64) "
                     f"{cur} {kval}))")
            else:
                emit(f"(let {nxt} (call (inst put_k {k_ty}) "
                     f"{cur} {lit(k_ty, key)}))")
        else:
            key = op[1]
            if mode == "each":
                kval = f"(add p {lit('u64', key)})"
                emit(f"(let {nxt} (call (inst del_k_zero u64) "
                     f"{cur} {kval}))")
            else:
                emit(f"(let {nxt} (call (inst del_k {k_ty}) "
                     f"{cur} {lit(k_ty, key)}))")
        cur = nxt
    return cur


# Empty map paths.
emit('(println "each empty")')
expect("each empty")
emit('(call (inst each u64) (call (inst new u64)) (fnref trap_each_u64))')
emit('(call assert_eq_u64 (call (inst fold u64 u64) '
     '(call (inst new u64)) (const u64 55) (fnref trap_fold_u64)) '
     '(const u64 55))')
emit('(println "each empty ok")')
expect("each empty ok")

# Type matrix: each for u8/u32/u64.
for k_ty in MATRIX_TYPES:
    label = f"each-{k_ty}"
    emit(f'(println "{label}")')
    expect(label)
    var = emit_build(k_ty, MATRIX_OPS, f"e_{k_ty}_")
    emit(f"(call (inst each {k_ty}) {var} "
         f"(fnref (inst each_unit {k_ty})))")
    emit(f'(println "{label} ok")')
    expect(f"{label} ok")

# Recorded each invocation sequence for layout scenarios using a constant
# hash so slot order is independent of the runtime pointer key base.
section("run_each_layout")
emit('(let side (bytes.new (const u64 1024)))')
emit('(let slen (bytes.set_len side (const u64 1024)))')
emit('(drop slen)')
emit('(let raw (bytes.data_addr side))')
emit('(let p (band (add raw (const u64 255)) '
     '(const u64 18446744073709551360)))')
emit('(let off (sub p raw))')

for name in ("single", "tomb", "grow", "compact", "wrap"):
    ops = SCENARIOS[name]
    model = apply_ops(ops, hash_fn=lambda k: 0)
    members = model.members()
    label = f"each {name}"
    emit(f'(println "{label}")')
    expect(label)
    emit(f'(let rcnt_{name} (bytes.store_u64_le side '
         '(add off (const u64 128)) (const u64 0)))')
    emit(f'(drop rcnt_{name})')
    var = emit_build("u64", ops, f"r_{name}_", mode="each")
    emit(f"(call (inst each u64) {var} "
         "(fnref record_each_gset_u64))")
    emit('(call print_records side off)')
    expect(len(members))
    for key in members:
        expect(key)
    emit(f'(println "{label} ok")')
    expect(f"{label} ok")
emit('(bytes.free side)')

# Fold order/reference-model checks for layout scenarios.
section("run_fold_layout")
for name in ("single", "tomb", "grow", "compact", "wrap"):
    ops = SCENARIOS[name]
    model = apply_ops(ops)
    members = model.members()
    label = f"fold {name}"
    emit(f'(println "{label}")')
    expect(label)
    var = emit_build("u64", ops, f"f_{name}_")
    emit(f"(call println_u64 (call (inst fold u64 u64) {var} "
         f"(const u64 0) (fnref (inst fold_mix u64))))")
    expect(fold_hash(members))
    emit(f'(println "{label} ok")')
    expect(f"{label} ok")

# Fold type matrix against the same reference model.
section("run_fold_types")
matrix_members = apply_ops(MATRIX_OPS).members()
for k_ty in MATRIX_TYPES:
    label = f"fold-{k_ty}"
    emit(f'(println "{label}")')
    expect(label)
    var = emit_build(k_ty, MATRIX_OPS, f"fm_{k_ty}_")
    emit(f"(call println_u64 (call (inst fold {k_ty} u64) {var} "
         f"(const u64 0) (fnref (inst fold_mix {k_ty}))))")
    expect(fold_hash(matrix_members))
    emit(f'(println "{label} ok")')
    expect(f"{label} ok")

# Invalid sentinels: zero, negative buf, unsupported u16 stride.
section("run_invalid_sentinels")
emit('(println "invalid sentinels")')
expect("invalid sentinels")
emit('(let z1 (make (GSet u64) '
     '(field buf (const i64 0)) (field len (const u64 0)) '
     '(field cap (const u64 0)) (field stride (const u32 0)) '
     '(field flags (const u32 0))))')
emit('(call (inst each u64) z1 (fnref trap_each_u64))')
emit('(let z2 (make (GSet u64) '
     '(field buf (const i64 0)) (field len (const u64 0)) '
     '(field cap (const u64 0)) (field stride (const u32 0)) '
     '(field flags (const u32 0))))')
emit('(call assert_eq_u64 (call (inst fold u64 u64) z2 '
     '(const u64 55) (fnref trap_fold_u64)) (const u64 55))')
emit('(let z3 (make (GSet u64) '
     '(field buf (const i64 -1)) (field len (const u64 0)) '
     '(field cap (const u64 0)) (field stride (const u32 0)) '
     '(field flags (const u32 0))))')
emit('(call (inst each u64) z3 (fnref trap_each_u64))')
emit('(let z4 (make (GSet u64) '
     '(field buf (const i64 -1)) (field len (const u64 0)) '
     '(field cap (const u64 0)) (field stride (const u32 0)) '
     '(field flags (const u32 0))))')
emit('(call assert_eq_u64 (call (inst fold u64 u64) z4 '
     '(const u64 33) (fnref trap_fold_u64)) (const u64 33))')
emit('(let u16a (call (inst new u16)))')
emit('(call (inst each u16) u16a (fnref trap_each_u16))')
emit('(let u16b (call (inst new u16)))')
emit('(call assert_eq_u64 (call (inst fold u16 u64) u16b '
     '(const u64 66) (fnref trap_fold_u16)) (const u64 66))')
emit('(println "invalid sentinels ok")')
expect("invalid sentinels ok")

# Field mismatch on a valid buffer: trap callbacks not called, buffer
# byte-identical and never freed.
section("run_invalid_headers")
emit('(println "field mismatch")')
expect("field mismatch")
emit('(let hm0 (call (inst new u64)))')
emit('(let hm1 (call (inst put_k u64) hm0 (const u64 5)))')
emit('(let hm2 (call (inst put_k u64) hm1 (const u64 6)))')
emit('(let hh (get hm2 buf))')
emit('(drop hm2)')
emit('(let blen (bytes.len hh))')
mismatch_cases = [
    ("lenm", (1, 8, 8, 0), 81),
    ("capm", (2, 7, 8, 0), 82),
    ("stm", (2, 8, 4, 0), 83),
    ("flm", (2, 8, 8, 1), 84),
]
for tag, (n, c, st, fl), init in mismatch_cases:
    emit(f'(let b_{tag} (bytes.as_string hh (const u64 0) blen))')
    emit(f'(let e_{tag} (call (inst snap u64) hh '
         f'(const u64 {n}) (const u64 {c}) (const u32 {st}) '
         f'(const u32 {fl})))')
    emit(f'(call (inst each u64) e_{tag} (fnref trap_each_u64))')
    emit(f'(let f_{tag} (call (inst snap u64) hh '
         f'(const u64 {n}) (const u64 {c}) (const u32 {st}) '
         f'(const u32 {fl})))')
    emit(f'(call assert_eq_u64 (call (inst fold u64 u64) f_{tag} '
         f'(const u64 {init}) (fnref trap_fold_u64)) (const u64 {init}))')
    emit(f'(let a_{tag} (bytes.as_string hh (const u64 0) blen))')
    emit(f'(call assert_true (str.eq b_{tag} a_{tag}))')
emit('(println "field mismatch ok")')
expect("field mismatch ok")

emit('(println "corrupted header")')
expect("corrupted header")
store_counter = [0]


def emit_store(kind, off, value):
    store_counter[0] += 1
    tag = store_counter[0]
    cty = "u32" if kind.endswith("u32_le") else "u64"
    emit(f'(let st{tag} (bytes.{kind} hh (const u64 {off}) '
         f'(const {cty} {value})))')
    emit(f'(drop st{tag})')


def emit_corrupt(tag, mutate_kind, mutate_off, mutate_value,
                 restore_kind, restore_off, restore_value,
                 fields, init):
    n, c, st, fl = fields
    emit_store(mutate_kind, mutate_off, mutate_value)
    emit(f'(let cb_{tag} (bytes.as_string hh (const u64 0) blen))')
    emit(f'(let ce_{tag} (call (inst snap u64) hh '
         f'(const u64 {n}) (const u64 {c}) (const u32 {st}) '
         f'(const u32 {fl})))')
    emit(f'(call (inst each u64) ce_{tag} (fnref trap_each_u64))')
    emit(f'(let cf_{tag} (call (inst snap u64) hh '
         f'(const u64 {n}) (const u64 {c}) (const u32 {st}) '
         f'(const u32 {fl})))')
    emit(f'(call assert_eq_u64 (call (inst fold u64 u64) cf_{tag} '
         f'(const u64 {init}) (fnref trap_fold_u64)) (const u64 {init}))')
    emit(f'(let ca_{tag} (bytes.as_string hh (const u64 0) blen))')
    emit(f'(call assert_true (str.eq cb_{tag} ca_{tag}))')
    emit_store(restore_kind, restore_off, restore_value)


emit_corrupt("magic", "store_u64_le", 0, MAGIC ^ 1,
             "store_u64_le", 0, MAGIC, (2, 8, 8, 0), 61)
emit_corrupt("reserved", "store_u64_le", 40, 1,
             "store_u64_le", 40, 0, (2, 8, 8, 0), 62)
emit_corrupt("lenbig", "store_u64_le", 16, 9,
             "store_u64_le", 16, 2, (9, 8, 8, 0), 63)
emit_corrupt("cappow", "store_u64_le", 8, 3,
             "store_u64_le", 8, 8, (2, 3, 8, 0), 64)
emit_corrupt("stride", "store_u32_le", 32, 4,
             "store_u32_le", 32, 8, (2, 8, 4, 0), 65)
emit_corrupt("flagshdr", "store_u32_le", 36, 1,
             "store_u32_le", 36, 0, (2, 8, 8, 1), 66)
emit('(bytes.free hh)')
emit('(println "corrupted header ok")')
expect("corrupted header ok")

emit('(println "forged header")')
expect("forged header")
emit('(let forged (bytes.new (const u64 24)))')
emit('(let fs (bytes.set_len forged (const u64 24)))')
emit('(drop fs)')
emit('(let fb (bytes.as_string forged (const u64 0) (const u64 24)))')
emit('(let fv1 (call (inst snap u64) forged (const u64 1) '
     '(const u64 8) (const u32 8) (const u32 0)))')
emit('(call (inst each u64) fv1 (fnref trap_each_u64))')
emit('(let fv2 (call (inst snap u64) forged (const u64 1) '
     '(const u64 8) (const u32 8) (const u32 0)))')
emit('(call assert_eq_u64 (call (inst fold u64 u64) fv2 '
     '(const u64 44) (fnref trap_fold_u64)) (const u64 44))')
emit('(let fa (bytes.as_string forged (const u64 0) (const u64 24)))')
emit('(call assert_true (str.eq fb fa))')
emit('(bytes.free forged)')
emit('(println "forged header ok")')
expect("forged header ok")

expect("GSET_EACH_OK")
expected = ("\n".join(expected_lines) + "\n").encode()

section_order = [
    "run_empty_types", "run_each_layout", "run_fold_layout", "run_fold_types",
    "run_invalid_sentinels", "run_invalid_headers",
]
fn_blocks = []
for name in section_order:
    body = "\n".join(sections.get(name, []))
    fn_blocks.append(
        f"  (fn {name}\n"
        f"    (params) (ret unit) (effects io alloc abort)\n"
        f"{body}\n"
        f"    (return (const unit)))")
fn_blocks = "\n\n".join(fn_blocks)

tmp = Path(tempfile.mkdtemp(prefix="anlgseteach-"))
src = tmp / "gset_each_smoke.anl"
src.write_text(f'''(anl 1 (module gset_each_smoke_test)
  (import "{ANLS}/gset.anl"
    (only GSet new insert remove each fold))
  (import "{ANLS}/testing.anl"
    (only assert_true assert_eq_u64))
  (import "{ANLS}/io.anl" (only println_u64))

{STATIC_HELPERS}
{fn_blocks}

  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call run_empty_types)
    (call run_each_layout)
    (call run_fold_layout)
    (call run_fold_types)
    (call run_invalid_sentinels)
    (call run_invalid_headers)
    (println "GSET_EACH_OK")
    (return (const u32 0))))
''')

# Interpreter.
try:
    ri = run("run", src)
except subprocess.TimeoutExpired:
    fail("interpreter timed out (a trap callback may have been invoked)")
if ri.returncode != 0:
    fail("interpreter failed", f"rc={ri.returncode}", ri.stderr)
if ri.stderr:
    fail("interpreter wrote diagnostics", ri.stderr)
if ri.stdout == expected + b"0\n":
    interp_lines = ri.stdout.splitlines()[:-1]
elif ri.stdout == expected:
    interp_lines = ri.stdout.splitlines()
else:
    fail("interpreter stdout mismatch",
         f"expected: {expected!r}", f"got: {ri.stdout!r}")
print("interpreter stdout matches reference model")

# Native with ASan/LSan.
exe = tmp / "gset_each_smoke"
rb = run("build", src, "-o", exe)
if rb.returncode != 0 or rb.stderr:
    fail("native build failed", rb.stderr)
try:
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=asan_env(), timeout=180)
except subprocess.TimeoutExpired:
    fail("native run timed out (a trap callback may have been invoked)")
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
print("native ASan/LSan clean; interpreter/native stdout lines match")

# emit-llvm determinism, SHA-256 and monomorphized instance symbols.
ll1 = run("emit-llvm", src)
ll2 = run("emit-llvm", src)
if ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0 or ll2.stderr:
    fail("emit-llvm failed", ll1.stderr, ll2.stderr)
if ll1.stdout != ll2.stdout:
    fail("emit-llvm is not deterministic")
h1 = sha256(ll1.stdout)
h2 = sha256(ll2.stdout)
if h1 != h2:
    fail("emit-llvm SHA-256 differs between runs", h1, h2)
print("emit-llvm sha256:", h1)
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
required_instances = [
    "std_5F_5Fgset_5F_5Feach__1_2_u8",
    "std_5F_5Fgset_5F_5Feach__1_3_u32",
    "std_5F_5Fgset_5F_5Feach__1_3_u64",
    "std_5F_5Fgset_5F_5Feach__1_3_u16",
    "std_5F_5Fgset_5F_5Ffold__2_2_u8_3_u64",
    "std_5F_5Fgset_5F_5Ffold__2_3_u32_3_u64",
    "std_5F_5Fgset_5F_5Ffold__2_3_u64_3_u64",
    "std_5F_5Fgset_5F_5Ffold__2_3_u16_3_u64",
]
for needle in required_instances:
    if not any(needle in sym for sym in defines):
        fail(f"emit-llvm missing each/fold instance symbol containing {needle}")
print("emit-llvm each/fold instance symbols present")

# Cross-module .anh template round-trip and consumption.
cross = tmp / "cross"
cross.mkdir()
lib_src = cross / "gset_each_lib.anl"
lib_src.write_text(f'''(anl 1
  (module gset_each_cross_lib)
  (import "{ANLS}/gset.anl"
    (only GSet new insert each fold))
  (fn hash_any
    (type-params (T))
    (params (k T)) (ret u64) (effects)
    (return (cast wrap u64 k)))
  (fn eq_any
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (eq a b)))
  (fn each_unit
    (type-params (K))
    (params (k K)) (ret unit) (effects)
    (drop k)
    (return (const unit)))
  (fn fold_mix
    (type-params (K))
    (params (acc u64) (k K)) (ret u64) (effects)
    (let ku (cast wrap u64 k))
    (return
      (add (add (mul acc (const u64 1000003))
                (mul ku (const u64 1009)))
           (const u64 1))))
  (fn fold_one
    (type-params (K))
    (params (k K)) (ret u64) (effects alloc)
    (let m0 (call (inst new K)))
    (let r (call (inst insert K) m0 k
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let ok (get r ok))
    (let ins (get r inserted))
    (let m1 (get r set))
    (drop r)
    (drop ok)
    (drop ins)
    (return (call (inst fold K u64) m1 (const u64 0)
              (fnref (inst fold_mix K)))))
  (fn each_one
    (type-params (K))
    (params (k K)) (ret u64) (effects alloc)
    (let em0 (call (inst new K)))
    (let er (call (inst insert K) em0 k
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let eok (get er ok))
    (let eins (get er inserted))
    (let em1 (get er set))
    (drop er)
    (drop eok)
    (drop eins)
    (call (inst each K) em1 (fnref (inst each_unit K)))
    (return (const u64 1))))
''')
lib_anh = cross / "gset_each_lib.anh"
lib_anh2 = cross / "gset_each_lib2.anh"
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
    "(fn std__gset__each (type-params (K)) "
    "(params (v (std__gset__GSet K)) "
    "(f (fn (params K) (ret unit) (effects)))) (ret unit) (effects alloc)",
    "(fn std__gset__fold (type-params (K A)) "
    "(params (v (std__gset__GSet K)) (init A) "
    "(f (fn (params A K) (ret A) (effects)))) (ret A) (effects alloc)",
    "(call (inst std__gset__each K)",
    "(call (inst std__gset__fold K u64)",
    "(fn fold_one (type-params (K))",
    "(fn each_one (type-params (K))",
]
for needle in anh_needles:
    if needle not in anh_text:
        fail(f"cross-module .anh missing {needle!r}", anh_text)
print(f"cross-module callback .anh sha256={sha256(lib_anh.read_bytes())}")
rchk = run("anh", "--check", lib_anh, lib_src)
if (rchk.returncode != 0 or rchk.stderr or
        b"anh check ok: gset_each_cross_lib" not in rchk.stdout):
    fail("anh --check failed", rchk.stdout, rchk.stderr)
print("anh --check:", rchk.stdout.decode("utf-8").strip())

lib_main = cross / "gset_each_main.anl"
lib_main.write_text(f'''(anl 1
  (module gset_each_cross_main)
  (import "{lib_src}" (only fold_one each_one))
  (import "{ANLS}/gset.anl"
    (only GSet new insert each fold))
  (import "{ANLS}/io.anl" (only println_u64))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64
    (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn each_cb (params (k u64)) (ret unit) (effects)
    (drop k)
    (return (const unit)))
  (fn fold_cb
    (params (acc u64) (k u64)) (ret u64) (effects)
    (return
      (add (add (mul acc (const u64 1000003))
                (mul k (const u64 1009)))
           (const u64 1))))
  (fn main
    (params) (ret u32) (effects io alloc)
    (call println_u64 (call (inst fold_one u64) (const u64 7)))
    (call println_u64 (call (inst each_one u8) (const u8 3)))
    (let m0 (call (inst new u64)))
    (let r (call (inst insert u64) m0 (const u64 5)
      (fnref hash_u64) (fnref eq_u64)))
    (let ok (get r ok))
    (let ins (get r inserted))
    (let m1 (get r set))
    (drop r)
    (drop ok)
    (drop ins)
    (call (inst each u64) m1 (fnref each_cb))
    (let n0 (call (inst new u64)))
    (let r2 (call (inst insert u64) n0 (const u64 8)
      (fnref hash_u64) (fnref eq_u64)))
    (let n1 (get r2 set))
    (drop r2)
    (call println_u64 (call (inst fold u64 u64) n1 (const u64 0)
      (fnref fold_cb)))
    (return (const u32 0))))
''')
cross_expected = b"7064\n1\n8073\n"
rc = run("check", lib_main)
if (rc.returncode != 0 or rc.stderr or
        b"check ok: gset_each_cross_main" not in rc.stdout):
    fail("callback cross check failed", rc.stdout, rc.stderr)
print("callback cross check:", rc.stdout.decode("utf-8").strip())
rr = run("run", lib_main)
if rr.returncode != 0 or rr.stderr:
    fail("callback cross interpreter failed", f"rc={rr.returncode}", rr.stderr)
if rr.stdout not in (cross_expected + b"0\n", cross_expected):
    fail("callback cross interpreter stdout mismatch",
         f"expected: {cross_expected!r}", f"got: {rr.stdout!r}")
cross_exe = cross / "gset_each_main"
rb2 = run("build", lib_main, "-o", cross_exe)
if rb2.returncode != 0 or rb2.stderr:
    fail("callback cross native build failed", rb2.stderr)
rxn = subprocess.run([str(cross_exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                     stderr=subprocess.PIPE, env=asan_env(), timeout=180)
if rxn.returncode != 0:
    fail("callback cross native failed", f"rc={rxn.returncode}", rxn.stderr)
check_sanitizer("callback cross native", rxn.stderr)
if rxn.stderr:
    fail("callback cross native wrote stderr", rxn.stderr)
if rxn.stdout != cross_expected:
    fail("callback cross native stdout mismatch",
         f"expected: {cross_expected!r}", f"got: {rxn.stdout!r}")
print("callback cross interpreter/native stdout lines match")

# Negative diagnostics: effects, types, reentrancy, ownership.
negatives = [
    ("each io callback", f'''(anl 1 (module neg_gset_each_io)
  (import "{ANLS}/gset.anl" (only GSet new each))
  (fn cb (params (k u64)) (ret unit) (effects io)
    (drop k) (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (fnref cb))
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH", "E_EFFECT_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("each alloc callback", f'''(anl 1 (module neg_gset_each_alloc)
  (import "{ANLS}/gset.anl" (only GSet new each))
  (fn cb (params (k u64)) (ret unit) (effects alloc)
    (drop k) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (fnref cb))
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH", "E_EFFECT_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("fold io callback", f'''(anl 1 (module neg_gset_fold_io)
  (import "{ANLS}/gset.anl" (only GSet new fold))
  (fn cb (params (acc u64) (k u64)) (ret u64) (effects io)
    (return (add acc k)))
  (fn main (params) (ret u32) (effects io alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u64 0) (fnref cb)))
    (drop r)
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH", "E_EFFECT_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("fold alloc callback", f'''(anl 1 (module neg_gset_fold_alloc)
  (import "{ANLS}/gset.anl" (only GSet new fold))
  (fn cb (params (acc u64) (k u64)) (ret u64) (effects alloc)
    (return (add acc k)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u64 0) (fnref cb)))
    (drop r)
    (return (cast wrap u32 r))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH", "E_EFFECT_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("each wrong arity callback", f'''(anl 1 (module neg_gset_each_arity)
  (import "{ANLS}/gset.anl" (only GSet new each))
  (fn cb (params (a u64) (b u64)) (ret unit) (effects)
    (drop a) (drop b) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (fnref cb))
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("each wrong param callback", f'''(anl 1 (module neg_gset_each_param)
  (import "{ANLS}/gset.anl" (only GSet new each))
  (fn cb (params (k u32)) (ret unit) (effects)
    (drop k) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (fnref cb))
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("fold wrong param callback", f'''(anl 1 (module neg_gset_fold_param)
  (import "{ANLS}/gset.anl" (only GSet new fold))
  (fn cb (params (acc u64) (k u32)) (ret u64) (effects)
    (return (add acc (cast wrap u64 k))))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u64 0) (fnref cb)))
    (drop r)
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("each wrong return callback", f'''(anl 1 (module neg_gset_each_ret)
  (import "{ANLS}/gset.anl" (only GSet new each))
  (fn cb (params (k u64)) (ret u64) (effects) (return k))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (fnref cb))
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("fold wrong return callback", f'''(anl 1 (module neg_gset_fold_ret)
  (import "{ANLS}/gset.anl" (only GSet new fold))
  (fn cb (params (acc u64) (k u64)) (ret u32) (effects)
    (drop acc) (drop k) (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u64 0) (fnref cb)))
    (drop r)
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("fold wrong init type", f'''(anl 1 (module neg_gset_fold_init)
  (import "{ANLS}/gset.anl" (only GSet new fold))
  (fn cb (params (acc u64) (k u64)) (ret u64) (effects)
    (return (add acc k)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u32 0) (fnref cb)))
    (drop r)
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
]
for name, text, codes, messages in negatives:
    path = tmp / (name.replace(" ", "_") + ".anl")
    path.write_text(text)
    r = run("check", path)
    combined = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1:
        fail(f"{name}: expected rc=1", f"rc={r.returncode}", combined)
    if not any(code in combined for code in codes):
        fail(f"{name}: missing documented type/effect diagnostic", combined)
    if not any(msg in combined for msg in messages):
        fail(f"{name}: missing signature mismatch message", combined)
    print(f"{name}:", combined.strip().splitlines()[0])

effect_negatives = [
    ("pure caller each", f'''(anl 1 (module neg_gset_pure_each)
  (import "{ANLS}/gset.anl" (only GSet each))
  (fn cb (params (k u64)) (ret unit) (effects)
    (drop k) (return (const unit)))
  (fn helper (params (s (GSet u64))) (ret unit) (effects)
    (call (inst each u64) s (fnref cb))
    (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
'''),
    ("pure caller fold", f'''(anl 1 (module neg_gset_pure_fold)
  (import "{ANLS}/gset.anl" (only GSet fold))
  (fn cb (params (acc u64) (k u64)) (ret u64) (effects)
    (return (add acc k)))
  (fn helper (params (s (GSet u64))) (ret u64) (effects)
    (return (call (inst fold u64 u64) s (const u64 0) (fnref cb))))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
'''),
    ("callback reentry fold", f'''(anl 1 (module neg_gset_reenter_fold)
  (import "{ANLS}/gset.anl" (only GSet fold))
  (fn fold_cb (params (acc u64) (k u64)) (ret u64) (effects)
    (return (add acc k)))
  (fn reenter (params (k u64)) (ret unit) (effects)
    (let fake
      (make (GSet u64)
        (field buf (const i64 0))
        (field len (const u64 0))
        (field cap (const u64 0))
        (field stride (const u32 0))
        (field flags (const u32 0))))
    (let x (call (inst fold u64 u64) fake (const u64 0)
              (fnref fold_cb)))
    (drop x)
    (drop k)
    (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
'''),
]
for name, text in effect_negatives:
    path = tmp / (name.replace(" ", "_") + ".anl")
    path.write_text(text)
    r = run("check", path)
    combined = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1:
        fail(f"{name}: expected rc=1", f"rc={r.returncode}", combined)
    if "E_EFFECT_MISMATCH" not in combined:
        fail(f"{name}: missing E_EFFECT_MISMATCH", combined)
    print(f"{name}:", combined.strip().splitlines()[0])

missing_inst_negatives = [
    ("each missing inst", f'''(anl 1 (module neg_gset_each_noinst)
  (import "{ANLS}/gset.anl" (only GSet new each))
  (fn cb (params (k u64)) (ret unit) (effects)
    (drop k) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call each v (fnref cb))
    (return (const u32 0))))
'''),
    ("fold missing inst", f'''(anl 1 (module neg_gset_fold_noinst)
  (import "{ANLS}/gset.anl" (only GSet new fold))
  (fn cb (params (acc u64) (k u64)) (ret u64) (effects)
    (return (add acc k)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let r (call fold u64 u64 v (const u64 0) (fnref cb)))
    (drop r)
    (return (const u32 0))))
'''),
]
for name, text in missing_inst_negatives:
    path = tmp / (name.replace(" ", "_") + ".anl")
    path.write_text(text)
    r = run("check", path)
    combined = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1:
        fail(f"{name}: expected rc=1", f"rc={r.returncode}", combined)
    if "E_TYPE_INVALID" not in combined:
        fail(f"{name}: missing E_TYPE_INVALID", combined)
    if "has type parameters; use (call (inst" not in combined:
        fail(f"{name}: missing missing-inst diagnostic", combined)
    print(f"{name}:", combined.strip().splitlines()[0])

ownership_negatives = [
    ("each consumes v", f'''(anl 1 (module neg_gset_each_consume)
  (import "{ANLS}/gset.anl" (only GSet new each len))
  (fn cb (params (k u64)) (ret unit) (effects)
    (drop k) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (fnref cb))
    (let n (call (inst len u64) v))
    (drop n)
    (return (const u32 0))))
'''),
    ("fold consumes v", f'''(anl 1 (module neg_gset_fold_consume)
  (import "{ANLS}/gset.anl" (only GSet new fold len))
  (fn cb (params (acc u64) (k u64)) (ret u64) (effects)
    (return (add acc k)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u64 0) (fnref cb)))
    (let n (call (inst len u64) v))
    (drop n)
    (return (cast wrap u32 r))))
'''),
]
for name, text in ownership_negatives:
    path = tmp / (name.replace(" ", "_") + ".anl")
    path.write_text(text)
    r = run("check", path)
    combined = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1:
        fail(f"{name}: expected rc=1", f"rc={r.returncode}", combined)
    if "E_INIT_READ" not in combined or "moved" not in combined:
        fail(f"{name}: expected use-of-moved diagnostic", combined)
    print(f"{name}:", combined.strip().splitlines()[0])

print("GSET_EACH_OK")
