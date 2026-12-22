#!/usr/bin/env python3
"""Verify std.gmap pure-callback each<K, V>/fold<K, V, A> on both backends.

Covers empty/single/u8/u32/u64/tombstone/growth/compaction/wrap layouts against
a Python reference model of gmap slot placement and callback order, trap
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
MAGIC = 7452720092032270337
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


class GMapModel:
    """Reference model mirroring std.gmap layout/probing/growth/compaction."""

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
                _, key, value = cur
                slot = self._probe_start(key, new_cap)
                while newslots[slot] is not None:
                    slot = (slot + 1) % new_cap
                newslots[slot] = cur
        self.slots = newslots
        self.cap = new_cap
        self.tombs = 0

    def put(self, key, value):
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
            self.slots[res] = ("live", key, value)
            return
        if self.slots[res] is not None and self.slots[res][0] == "tomb":
            self.tombs -= 1
        self.slots[res] = ("live", key, value)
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

    def pairs(self):
        return [(s[1], s[2]) for s in self.slots
                if s is not None and s[0] == "live"]


def apply_ops(ops, hash_fn=None):
    model = GMapModel(hash_fn)
    for op in ops:
        if op[0] == "put":
            model.put(op[1], op[2])
        else:
            model.remove(op[1])
    return model


def fold_hash(pairs):
    acc = 0
    for key, value in pairs:
        acc = (acc * 1000003 + key * 1009 + value * 17 + 1) & MASK64
    return acc


SCENARIOS = {
    "single": [("put", 7, 0)],
    "tomb": [("put", 1, 0), ("put", 2, 8), ("put", 3, 16),
             ("put", 4, 24), ("put", 5, 32), ("remove", 3)],
    "grow": [("put", k, k * 8) for k in range(10)],
    "compact": [("put", 10, 0), ("put", 11, 8), ("put", 12, 16),
                ("put", 13, 24), ("put", 14, 32), ("put", 15, 40),
                ("remove", 10), ("remove", 12), ("put", 16, 48)],
    "wrap": [("put", 2, 0), ("put", 8, 8), ("put", 22, 16)],
}
MATRIX_OPS = [("put", 2, 5), ("put", 8, 9), ("put", 3, 7)]
MATRIX_TYPES = [("u8", "u8"), ("u8", "u32"), ("u8", "u64"),
                ("u32", "u8"), ("u32", "u32"), ("u32", "u64"),
                ("u64", "u8"), ("u64", "u32"), ("u64", "u64")]

# Sanity-check model scenario properties used by tests.
_compact = apply_ops(SCENARIOS["compact"])
if not (_compact.cap == 8 and _compact.tombs == 0 and _compact.length == 5):
    fail("compact scenario did not exercise same-cap tombstone compaction",
         f"cap={_compact.cap} tombs={_compact.tombs} len={_compact.length}")
_wrap = apply_ops(SCENARIOS["wrap"])
if _wrap.pairs() != [(8, 8), (22, 16), (2, 0)]:
    fail("wrap scenario model mismatch", _wrap.pairs())

module_text = (ANLS / "gmap.anl").read_text()
for forbidden in ("unsafe", "ptr."):
    if forbidden in module_text:
        fail(f"gmap.anl contains forbidden token {forbidden!r}")
print("gmap.anl source check: no unsafe/ptr.* tokens")

STATIC_HELPERS = r'''  (fn hash_any
    (type-params (T))
    (params (k T)) (ret u64) (effects)
    (return (cast wrap u64 k)))

  (fn eq_any
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (eq a b)))

  (fn each_unit
    (type-params (K V))
    (params (k K) (v V)) (ret unit) (effects)
    (drop k)
    (drop v)
    (return (const unit)))

  (fn fold_mix
    (type-params (K V))
    (params (acc u64) (k K) (v V)) (ret u64) (effects)
    (let ku (cast wrap u64 k))
    (let vu (cast wrap u64 v))
    (return
      (add (add (mul acc (const u64 1000003))
                (mul ku (const u64 1009)))
           (add (mul vu (const u64 17))
                (const u64 1)))))

  (fn put_kv
    (type-params (K V))
    (params (m (GMap K V)) (k K) (v V))
    (ret (GMap K V)) (effects alloc)
    (let r (call (inst put K V) m k v
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let ok (get r ok))
    (let had (get r had))
    (let old (get r old))
    (let m1 (get r map))
    (drop r)
    (drop ok)
    (drop had)
    (drop old)
    (return m1))

  (fn del_kv
    (type-params (K V))
    (params (m (GMap K V)) (k K))
    (ret (GMap K V)) (effects alloc)
    (let r (call (inst remove K V) m k
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let ok (get r ok))
    (let had (get r had))
    (let old (get r old))
    (let m1 (get r map))
    (drop r)
    (drop ok)
    (drop had)
    (drop old)
    (return m1))

  (fn snap
    (type-params (K V))
    (params (h i64) (n u64) (c u64) (ks u32) (vs u32) (fl u32))
    (ret (GMap K V)) (effects)
    (return
      (make (GMap K V)
        (field buf h)
        (field len n)
        (field cap c)
        (field kstride ks)
        (field vstride vs)
        (field flags fl))))

  (fn trap_each_uu64
    (params (k u64) (v u64)) (ret unit) (effects)
    (call trap_each_uu64 (add k (const u64 1)) v)
    (return (const unit)))

  (fn trap_fold_uu64
    (params (acc u64) (k u64) (v u64)) (ret u64) (effects)
    (let r (call trap_fold_uu64 acc (add k (const u64 1)) v))
    (drop r)
    (return acc))

  (fn trap_each_u16_u64
    (params (k u16) (v u64)) (ret unit) (effects)
    (call trap_each_u16_u64 (add k (const u16 1)) v)
    (return (const unit)))

  (fn trap_fold_u16_u64
    (params (acc u64) (k u16) (v u64)) (ret u64) (effects)
    (let r (call trap_fold_u16_u64 acc (add k (const u16 1)) v))
    (drop r)
    (return acc))

  (fn trap_each_u64_u16
    (params (k u64) (v u16)) (ret unit) (effects)
    (call trap_each_u64_u16 (add k (const u64 1)) v)
    (return (const unit)))

  (fn trap_fold_u64_u16
    (params (acc u64) (k u64) (v u16)) (ret u64) (effects)
    (let r (call trap_fold_u64_u16 acc (add k (const u64 1)) v))
    (drop r)
    (return acc))

  (fn record_each_u64
    (params (k u64) (v u64)) (ret unit) (effects)
    (let base (band v (const u64 18446744073709551360)))
    (let caddr (add base (const u64 128)))
    (let cp (unsafe (ptr.from_u64 u64 caddr)))
    (let c (unsafe (ptr.load cp)))
    (let rec (add base (add (const u64 136) (mul c (const u64 16)))))
    (let kp (unsafe (ptr.from_u64 u64 rec)))
    (unsafe (ptr.store kp k))
    (let rel (sub v base))
    (let rp (unsafe (ptr.from_u64 u64 (add rec (const u64 8)))))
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
      (let koff (add off (add (const u64 136)
        (mul i (const u64 16)))))
      (let roff (add off (add (const u64 144)
        (mul i (const u64 16)))))
      (let k (bytes.load_u64_le side koff (const u64 0)))
      (let rel (bytes.load_u64_le side roff (const u64 0)))
      (call println_u64 k)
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


def emit_build(k_ty, v_ty, ops, prefix, each_mode=False):
    count = 0
    emit(f"(let {prefix}0 (call (inst new {k_ty} {v_ty})))")
    cur = f"{prefix}0"
    for op in ops:
        count += 1
        nxt = f"{prefix}{count}"
        if op[0] == "put":
            _, key, value = op
            if each_mode:
                val = f"(add p {lit('u64', value)})"
            else:
                val = lit(v_ty, value)
            emit(f"(let {nxt} (call (inst put_kv {k_ty} {v_ty}) "
                 f"{cur} {lit(k_ty, key)} {val}))")
        else:
            _, key = op
            emit(f"(let {nxt} (call (inst del_kv {k_ty} {v_ty}) "
                 f"{cur} {lit(k_ty, key)}))")
        cur = nxt
    return cur


# Empty map paths.
emit('(println "each empty")')
expect("each empty")
emit('(call (inst each u64 u64) (call (inst new u64 u64)) '
     '(fnref trap_each_uu64))')
emit('(call assert_eq_u64 '
     '(call (inst fold u64 u64 u64) (call (inst new u64 u64)) '
     '(const u64 55) (fnref trap_fold_uu64)) (const u64 55))')
emit('(println "each empty ok")')
expect("each empty ok")

# Type matrix: each for all 9 key/value stride combinations.
for k_ty, v_ty in MATRIX_TYPES:
    label = f"each-{k_ty}-{v_ty}"
    emit(f'(println "{label}")')
    expect(label)
    var = emit_build(k_ty, v_ty, MATRIX_OPS, f"e_{k_ty}_{v_ty}_")
    emit(f"(call (inst each {k_ty} {v_ty}) {var} "
         f"(fnref (inst each_unit {k_ty} {v_ty})))")
    emit(f'(println "{label} ok")')
    expect(f"{label} ok")

# Recorded each invocation sequence for layout scenarios (u64 keys/values).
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
    model = apply_ops(ops)
    pairs = model.pairs()
    label = f"each {name}"
    emit(f'(println "{label}")')
    expect(label)
    emit(f'(let rcnt_{name} (bytes.store_u64_le side '
         '(add off (const u64 128)) (const u64 0)))')
    emit(f'(drop rcnt_{name})')
    var = emit_build("u64", "u64", ops, f"r_{name}_", each_mode=True)
    emit(f"(call (inst each u64 u64) {var} (fnref record_each_u64))")
    emit('(call print_records side off)')
    expect(len(pairs))
    for key, value in pairs:
        expect(key)
        expect(value)
    emit(f'(println "{label} ok")')
    expect(f"{label} ok")
emit('(bytes.free side)')

# Fold order/reference-model checks for layout scenarios.
section("run_fold_layout")
for name in ("single", "tomb", "grow", "compact", "wrap"):
    ops = SCENARIOS[name]
    model = apply_ops(ops)
    pairs = model.pairs()
    label = f"fold {name}"
    emit(f'(println "{label}")')
    expect(label)
    var = emit_build("u64", "u64", ops, f"f_{name}_")
    emit(f"(call println_u64 (call (inst fold u64 u64 u64) {var} "
         f"(const u64 0) (fnref (inst fold_mix u64 u64))))")
    expect(fold_hash(pairs))
    emit(f'(println "{label} ok")')
    expect(f"{label} ok")

# Fold type matrix against the same reference model.
section("run_fold_types")
matrix_pairs = apply_ops(MATRIX_OPS).pairs()
for k_ty, v_ty in MATRIX_TYPES:
    label = f"fold-{k_ty}-{v_ty}"
    emit(f'(println "{label}")')
    expect(label)
    var = emit_build(k_ty, v_ty, MATRIX_OPS, f"fm_{k_ty}_{v_ty}_")
    emit(f"(call println_u64 (call (inst fold {k_ty} {v_ty} u64) {var} "
         f"(const u64 0) (fnref (inst fold_mix {k_ty} {v_ty}))))")
    expect(fold_hash(matrix_pairs))
    emit(f'(println "{label} ok")')
    expect(f"{label} ok")

# Invalid sentinels: zero, negative buf, unsupported u16 key/value stride.
section("run_invalid_sentinels")
emit('(println "invalid sentinels")')
expect("invalid sentinels")
emit('(let z1 (make (GMap u64 u64) '
     '(field buf (const i64 0)) (field len (const u64 0)) '
     '(field cap (const u64 0)) (field kstride (const u32 0)) '
     '(field vstride (const u32 0)) (field flags (const u32 0))))')
emit('(call (inst each u64 u64) z1 (fnref trap_each_uu64))')
emit('(let z2 (make (GMap u64 u64) '
     '(field buf (const i64 0)) (field len (const u64 0)) '
     '(field cap (const u64 0)) (field kstride (const u32 0)) '
     '(field vstride (const u32 0)) (field flags (const u32 0))))')
emit('(call assert_eq_u64 (call (inst fold u64 u64 u64) z2 '
     '(const u64 55) (fnref trap_fold_uu64)) (const u64 55))')
emit('(let z3 (make (GMap u64 u64) '
     '(field buf (const i64 -1)) (field len (const u64 0)) '
     '(field cap (const u64 0)) (field kstride (const u32 0)) '
     '(field vstride (const u32 0)) (field flags (const u32 0))))')
emit('(call (inst each u64 u64) z3 (fnref trap_each_uu64))')
emit('(let z4 (make (GMap u64 u64) '
     '(field buf (const i64 -1)) (field len (const u64 0)) '
     '(field cap (const u64 0)) (field kstride (const u32 0)) '
     '(field vstride (const u32 0)) (field flags (const u32 0))))')
emit('(call assert_eq_u64 (call (inst fold u64 u64 u64) z4 '
     '(const u64 33) (fnref trap_fold_uu64)) (const u64 33))')
emit('(let u16a (call (inst new u16 u64)))')
emit('(call (inst each u16 u64) u16a (fnref trap_each_u16_u64))')
emit('(let u16b (call (inst new u16 u64)))')
emit('(call assert_eq_u64 (call (inst fold u16 u64 u64) u16b '
     '(const u64 66) (fnref trap_fold_u16_u64)) (const u64 66))')
emit('(let u16c (call (inst new u64 u16)))')
emit('(call (inst each u64 u16) u16c (fnref trap_each_u64_u16))')
emit('(let u16d (call (inst new u64 u16)))')
emit('(call assert_eq_u64 (call (inst fold u64 u16 u64) u16d '
     '(const u64 67) (fnref trap_fold_u64_u16)) (const u64 67))')
emit('(println "invalid sentinels ok")')
expect("invalid sentinels ok")

# Field mismatch on a valid buffer: trap callbacks not called, buffer
# byte-identical and never freed.
section("run_invalid_headers")
emit('(println "field mismatch")')
expect("field mismatch")
emit('(let hm0 (call (inst new u64 u64)))')
emit('(let hm1 (call (inst put_kv u64 u64) hm0 '
     '(const u64 5) (const u64 50)))')
emit('(let hm2 (call (inst put_kv u64 u64) hm1 '
     '(const u64 6) (const u64 60)))')
emit('(let hh (get hm2 buf))')
emit('(drop hm2)')
emit('(let blen (bytes.len hh))')
mismatch_cases = [
    ("lenm", (1, 8, 8, 8, 0), 81),
    ("capm", (2, 7, 8, 8, 0), 82),
    ("ksm", (2, 8, 4, 8, 0), 83),
    ("vsm", (2, 8, 8, 4, 0), 84),
    ("flm", (2, 8, 8, 8, 1), 85),
]
for tag, (n, c, ks, vs, fl), init in mismatch_cases:
    emit(f'(let b_{tag} (bytes.as_string hh (const u64 0) blen))')
    emit(f'(let e_{tag} (call (inst snap u64 u64) hh '
         f'(const u64 {n}) (const u64 {c}) (const u32 {ks}) '
         f'(const u32 {vs}) (const u32 {fl})))')
    emit(f'(call (inst each u64 u64) e_{tag} (fnref trap_each_uu64))')
    emit(f'(let f_{tag} (call (inst snap u64 u64) hh '
         f'(const u64 {n}) (const u64 {c}) (const u32 {ks}) '
         f'(const u32 {vs}) (const u32 {fl})))')
    emit(f'(call assert_eq_u64 (call (inst fold u64 u64 u64) f_{tag} '
         f'(const u64 {init}) (fnref trap_fold_uu64)) (const u64 {init}))')
    emit(f'(let a_{tag} (bytes.as_string hh (const u64 0) blen))')
    emit(f'(call assert_true (str.eq b_{tag} a_{tag}))')
emit('(println "field mismatch ok")')
expect("field mismatch ok")

# Corrupted/forged headers: every call must leave bytes byte-identical.
emit('(println "corrupted header")')
expect("corrupted header")
store_counter = [0]


def emit_store(kind, off, value):
    store_counter[0] += 1
    tag = store_counter[0]
    emit(f'(let st{tag} (bytes.{kind} hh (const u64 {off}) '
         f'(const {"u32" if kind.endswith("u32_le") else "u64"} {value})))')
    emit(f'(drop st{tag})')


def emit_corrupt(tag, mutate_kind, mutate_off, mutate_value,
                 restore_kind, restore_off, restore_value,
                 fields, init):
    n, c, ks, vs, fl = fields
    emit_store(mutate_kind, mutate_off, mutate_value)
    emit(f'(let cb_{tag} (bytes.as_string hh (const u64 0) blen))')
    emit(f'(let ce_{tag} (call (inst snap u64 u64) hh '
         f'(const u64 {n}) (const u64 {c}) (const u32 {ks}) '
         f'(const u32 {vs}) (const u32 {fl})))')
    emit(f'(call (inst each u64 u64) ce_{tag} (fnref trap_each_uu64))')
    emit(f'(let cf_{tag} (call (inst snap u64 u64) hh '
         f'(const u64 {n}) (const u64 {c}) (const u32 {ks}) '
         f'(const u32 {vs}) (const u32 {fl})))')
    emit(f'(call assert_eq_u64 (call (inst fold u64 u64 u64) cf_{tag} '
         f'(const u64 {init}) (fnref trap_fold_uu64)) (const u64 {init}))')
    emit(f'(let ca_{tag} (bytes.as_string hh (const u64 0) blen))')
    emit(f'(call assert_true (str.eq cb_{tag} ca_{tag}))')
    emit_store(restore_kind, restore_off, restore_value)


emit_corrupt("magic", "store_u64_le", 0, MAGIC ^ 1,
             "store_u64_le", 0, MAGIC, (2, 8, 8, 8, 0), 61)
emit_corrupt("reserved", "store_u64_le", 48, 1,
             "store_u64_le", 48, 0, (2, 8, 8, 8, 0), 62)
emit_corrupt("lenbig", "store_u64_le", 16, 9,
             "store_u64_le", 16, 2, (9, 8, 8, 8, 0), 63)
emit_corrupt("cappow", "store_u64_le", 8, 3,
             "store_u64_le", 8, 8, (2, 3, 8, 8, 0), 64)
emit_corrupt("kstride", "store_u32_le", 32, 4,
             "store_u32_le", 32, 8, (2, 8, 4, 8, 0), 65)
emit_corrupt("flagshdr", "store_u32_le", 40, 1,
             "store_u32_le", 40, 0, (2, 8, 8, 8, 1), 66)
emit('(bytes.free hh)')
emit('(println "corrupted header ok")')
expect("corrupted header ok")

emit('(println "forged header")')
expect("forged header")
emit('(let forged (bytes.new (const u64 24)))')
emit('(let fs (bytes.set_len forged (const u64 24)))')
emit('(drop fs)')
emit('(let fb (bytes.as_string forged (const u64 0) (const u64 24)))')
emit('(let fv1 (call (inst snap u64 u64) forged (const u64 1) '
     '(const u64 8) (const u32 8) (const u32 8) (const u32 0)))')
emit('(call (inst each u64 u64) fv1 (fnref trap_each_uu64))')
emit('(let fv2 (call (inst snap u64 u64) forged (const u64 1) '
     '(const u64 8) (const u32 8) (const u32 8) (const u32 0)))')
emit('(call assert_eq_u64 (call (inst fold u64 u64 u64) fv2 '
     '(const u64 44) (fnref trap_fold_uu64)) (const u64 44))')
emit('(let fa (bytes.as_string forged (const u64 0) (const u64 24)))')
emit('(call assert_true (str.eq fb fa))')
emit('(bytes.free forged)')
emit('(println "forged header ok")')
expect("forged header ok")

expect("GMAP_EACH_OK")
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

tmp = Path(tempfile.mkdtemp(prefix="anlgmapeach-"))
src = tmp / "gmap_each_smoke.anl"
src.write_text(f'''(anl 1 (module gmap_each_smoke_test)
  (import "{ANLS}/gmap.anl"
    (only GMap new put remove each fold))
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
    (println "GMAP_EACH_OK")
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
exe = tmp / "gmap_each_smoke"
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
    "std_5F_5Fgmap_5F_5Feach__2_2_u8_2_u8",
    "std_5F_5Fgmap_5F_5Feach__2_3_u32_3_u32",
    "std_5F_5Fgmap_5F_5Feach__2_3_u64_3_u64",
    "std_5F_5Fgmap_5F_5Feach__2_3_u16_3_u64",
    "std_5F_5Fgmap_5F_5Feach__2_3_u64_3_u16",
    "std_5F_5Fgmap_5F_5Ffold__3_2_u8_2_u8_3_u64",
    "std_5F_5Fgmap_5F_5Ffold__3_3_u32_3_u32_3_u64",
    "std_5F_5Fgmap_5F_5Ffold__3_3_u64_3_u64_3_u64",
    "std_5F_5Fgmap_5F_5Ffold__3_3_u16_3_u64_3_u64",
    "std_5F_5Fgmap_5F_5Ffold__3_3_u64_3_u16_3_u64",
]
for needle in required_instances:
    if not any(needle in sym for sym in defines):
        fail(f"emit-llvm missing each/fold instance symbol containing {needle}")
print("emit-llvm each/fold instance symbols present")

# Cross-module .anh template round-trip and consumption.
cross = tmp / "cross"
cross.mkdir()
lib_src = cross / "gmap_each_lib.anl"
lib_src.write_text(f'''(anl 1
  (module gmap_each_cross_lib)
  (import "{ANLS}/gmap.anl"
    (only GMap new put each fold free))
  (fn hash_any
    (type-params (T))
    (params (k T)) (ret u64) (effects)
    (return (cast wrap u64 k)))
  (fn eq_any
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (eq a b)))
  (fn each_unit
    (type-params (K V))
    (params (k K) (v V)) (ret unit) (effects)
    (drop k)
    (drop v)
    (return (const unit)))
  (fn fold_mix
    (type-params (K V))
    (params (acc u64) (k K) (v V)) (ret u64) (effects)
    (let ku (cast wrap u64 k))
    (let vu (cast wrap u64 v))
    (return
      (add (add (mul acc (const u64 1000003))
                (mul ku (const u64 1009)))
           (add (mul vu (const u64 17))
                (const u64 1)))))
  (fn fold_one
    (type-params (K V))
    (params (k K) (v V)) (ret u64) (effects alloc)
    (let m0 (call (inst new K V)))
    (let r (call (inst put K V) m0 k v
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let ok (get r ok))
    (let had (get r had))
    (let old (get r old))
    (let m1 (get r map))
    (drop r)
    (drop ok)
    (drop had)
    (drop old)
    (return (call (inst fold K V u64) m1 (const u64 0)
              (fnref (inst fold_mix K V)))))
  (fn each_one
    (type-params (K V))
    (params (k K) (v V)) (ret u64) (effects alloc)
    (let em0 (call (inst new K V)))
    (let er (call (inst put K V) em0 k v
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let eok (get er ok))
    (let ehad (get er had))
    (let eold (get er old))
    (let em1 (get er map))
    (drop er)
    (drop eok)
    (drop ehad)
    (drop eold)
    (call (inst each K V) em1 (fnref (inst each_unit K V)))
    (return (const u64 1))))
''')
lib_anh = cross / "gmap_each_lib.anh"
lib_anh2 = cross / "gmap_each_lib2.anh"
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
    "(fn std__gmap__each (type-params (K V)) "
    "(params (v (std__gmap__GMap K V)) "
    "(f (fn (params K V) (ret unit) (effects)))) (ret unit) (effects alloc)",
    "(fn std__gmap__fold (type-params (K V A)) "
    "(params (v (std__gmap__GMap K V)) (init A) "
    "(f (fn (params A K V) (ret A) (effects)))) (ret A) (effects alloc)",
    "(call (inst std__gmap__each K V)",
    "(call (inst std__gmap__fold K V u64)",
    "(fn fold_one (type-params (K V))",
    "(fn each_one (type-params (K V))",
]
for needle in anh_needles:
    if needle not in anh_text:
        fail(f"cross-module .anh missing {needle!r}", anh_text)
print(f"cross-module callback .anh sha256={sha256(lib_anh.read_bytes())}")
rchk = run("anh", "--check", lib_anh, lib_src)
if (rchk.returncode != 0 or rchk.stderr or
        b"anh check ok: gmap_each_cross_lib" not in rchk.stdout):
    fail("anh --check failed", rchk.stdout, rchk.stderr)
print("anh --check:", rchk.stdout.decode("utf-8").strip())

lib_main = cross / "gmap_each_main.anl"
lib_main.write_text(f'''(anl 1
  (module gmap_each_cross_main)
  (import "{lib_src}" (only fold_one each_one))
  (import "{ANLS}/gmap.anl"
    (only GMap new put each fold))
  (import "{ANLS}/io.anl" (only println_u64))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64
    (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn each_cb (params (k u64) (v u64)) (ret unit) (effects)
    (drop k)
    (drop v)
    (return (const unit)))
  (fn fold_cb
    (params (acc u64) (k u64) (v u64)) (ret u64) (effects)
    (return
      (add (add (mul acc (const u64 1000003))
                (mul k (const u64 1009)))
           (add (mul v (const u64 17))
                (const u64 1)))))
  (fn main
    (params) (ret u32) (effects io alloc)
    (call println_u64 (call (inst fold_one u64 u64)
      (const u64 7) (const u64 9)))
    (call println_u64 (call (inst each_one u8 u8)
      (const u8 3) (const u8 4)))
    (let m0 (call (inst new u64 u64)))
    (let r (call (inst put u64 u64) m0 (const u64 5) (const u64 6)
      (fnref hash_u64) (fnref eq_u64)))
    (let ok (get r ok))
    (let had (get r had))
    (let old (get r old))
    (let m1 (get r map))
    (drop r)
    (drop ok)
    (drop had)
    (drop old)
    (call (inst each u64 u64) m1 (fnref each_cb))
    (let n0 (call (inst new u64 u64)))
    (let r2 (call (inst put u64 u64) n0 (const u64 8) (const u64 9)
      (fnref hash_u64) (fnref eq_u64)))
    (let n1 (get r2 map))
    (drop r2)
    (call println_u64 (call (inst fold u64 u64 u64) n1 (const u64 0)
      (fnref fold_cb)))
    (return (const u32 0))))
''')
cross_expected = b"7217\n1\n8226\n"
rc = run("check", lib_main)
if (rc.returncode != 0 or rc.stderr or
        b"check ok: gmap_each_cross_main" not in rc.stdout):
    fail("callback cross check failed", rc.stdout, rc.stderr)
print("callback cross check:", rc.stdout.decode("utf-8").strip())
rr = run("run", lib_main)
if rr.returncode != 0 or rr.stderr:
    fail("callback cross interpreter failed", f"rc={rr.returncode}", rr.stderr)
if rr.stdout not in (cross_expected + b"0\n", cross_expected):
    fail("callback cross interpreter stdout mismatch",
         f"expected: {cross_expected!r}", f"got: {rr.stdout!r}")
cross_exe = cross / "gmap_each_main"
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
    ("each io callback", f'''(anl 1 (module neg_gmap_each_io)
  (import "{ANLS}/gmap.anl" (only GMap new each))
  (fn cb (params (k u64) (v u64)) (ret unit) (effects io)
    (drop k) (drop v) (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    (let v (call (inst new u64 u64)))
    (call (inst each u64 u64) v (fnref cb))
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH", "E_EFFECT_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("each alloc callback", f'''(anl 1 (module neg_gmap_each_alloc)
  (import "{ANLS}/gmap.anl" (only GMap new each))
  (fn cb (params (k u64) (v u64)) (ret unit) (effects alloc)
    (drop k) (drop v) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64 u64)))
    (call (inst each u64 u64) v (fnref cb))
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH", "E_EFFECT_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("fold io callback", f'''(anl 1 (module neg_gmap_fold_io)
  (import "{ANLS}/gmap.anl" (only GMap new fold))
  (fn cb (params (acc u64) (k u64) (v u64)) (ret u64) (effects io)
    (return (add acc (add k v))))
  (fn main (params) (ret u32) (effects io alloc)
    (let v (call (inst new u64 u64)))
    (let r (call (inst fold u64 u64 u64) v (const u64 0) (fnref cb)))
    (drop r)
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH", "E_EFFECT_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("fold alloc callback", f'''(anl 1 (module neg_gmap_fold_alloc)
  (import "{ANLS}/gmap.anl" (only GMap new fold))
  (fn cb (params (acc u64) (k u64) (v u64)) (ret u64) (effects alloc)
    (return (add acc (add k v))))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64 u64)))
    (let r (call (inst fold u64 u64 u64) v (const u64 0) (fnref cb)))
    (drop r)
    (return (cast wrap u32 r))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH", "E_EFFECT_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("each wrong arity callback", f'''(anl 1 (module neg_gmap_each_arity)
  (import "{ANLS}/gmap.anl" (only GMap new each))
  (fn cb (params (k u64)) (ret unit) (effects)
    (drop k) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64 u64)))
    (call (inst each u64 u64) v (fnref cb))
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("each wrong param callback", f'''(anl 1 (module neg_gmap_each_param)
  (import "{ANLS}/gmap.anl" (only GMap new each))
  (fn cb (params (k u64) (v u32)) (ret unit) (effects)
    (drop k) (drop v) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64 u64)))
    (call (inst each u64 u64) v (fnref cb))
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("fold wrong param callback", f'''(anl 1 (module neg_gmap_fold_param)
  (import "{ANLS}/gmap.anl" (only GMap new fold))
  (fn cb (params (acc u64) (k u64) (v u32)) (ret u64) (effects)
    (drop v) (return (add acc k)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64 u64)))
    (let r (call (inst fold u64 u64 u64) v (const u64 0) (fnref cb)))
    (drop r)
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("each wrong return callback", f'''(anl 1 (module neg_gmap_each_ret)
  (import "{ANLS}/gmap.anl" (only GMap new each))
  (fn cb (params (k u64) (v u64)) (ret u64) (effects)
    (return (add k v)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64 u64)))
    (call (inst each u64 u64) v (fnref cb))
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("fold wrong return callback", f'''(anl 1 (module neg_gmap_fold_ret)
  (import "{ANLS}/gmap.anl" (only GMap new fold))
  (fn cb (params (acc u64) (k u64) (v u64)) (ret u32) (effects)
    (drop acc) (drop k) (drop v) (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64 u64)))
    (let r (call (inst fold u64 u64 u64) v (const u64 0) (fnref cb)))
    (drop r)
    (return (const u32 0))))
''', ("E_TYPE_INVALID", "E_TYPE_MISMATCH"),
     ("call argument type mismatch", "function value signature mismatch")),
    ("fold wrong init type", f'''(anl 1 (module neg_gmap_fold_init)
  (import "{ANLS}/gmap.anl" (only GMap new fold))
  (fn cb (params (acc u64) (k u64) (v u64)) (ret u64) (effects)
    (return (add acc (add k v))))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64 u64)))
    (let r (call (inst fold u64 u64 u64) v (const u32 0) (fnref cb)))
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

# Effect mismatch: pure caller invoking alloc-requiring each/fold, and a pure
# callback attempting to re-enter fold (must be rejected by effect rules).
effect_negatives = [
    ("pure caller each", f'''(anl 1 (module neg_gmap_pure_each)
  (import "{ANLS}/gmap.anl" (only GMap each))
  (fn cb (params (k u64) (v u64)) (ret unit) (effects)
    (drop k) (drop v) (return (const unit)))
  (fn helper (params (m (GMap u64 u64))) (ret unit) (effects)
    (call (inst each u64 u64) m (fnref cb))
    (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
'''),
    ("pure caller fold", f'''(anl 1 (module neg_gmap_pure_fold)
  (import "{ANLS}/gmap.anl" (only GMap fold))
  (fn cb (params (acc u64) (k u64) (v u64)) (ret u64) (effects)
    (return (add acc (add k v))))
  (fn helper (params (m (GMap u64 u64))) (ret u64) (effects)
    (return (call (inst fold u64 u64 u64) m (const u64 0) (fnref cb))))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
'''),
    ("callback reentry fold", f'''(anl 1 (module neg_gmap_reenter_fold)
  (import "{ANLS}/gmap.anl" (only GMap new fold))
  (fn fold_cb (params (acc u64) (k u64) (v u64)) (ret u64) (effects)
    (return (add acc (add k v))))
  (fn reenter (params (k u64) (v u64)) (ret unit) (effects)
    (let fake
      (make (GMap u64 u64)
        (field buf (const i64 0))
        (field len (const u64 0))
        (field cap (const u64 0))
        (field kstride (const u32 0))
        (field vstride (const u32 0))
        (field flags (const u32 0))))
    (let x (call (inst fold u64 u64 u64) fake (const u64 0)
              (fnref fold_cb)))
    (drop x)
    (drop k)
    (drop v)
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
    ("each missing inst", f'''(anl 1 (module neg_gmap_each_noinst)
  (import "{ANLS}/gmap.anl" (only GMap new each))
  (fn cb (params (k u64) (v u64)) (ret unit) (effects)
    (drop k) (drop v) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64 u64)))
    (call each v (fnref cb))
    (return (const u32 0))))
'''),
    ("fold missing inst", f'''(anl 1 (module neg_gmap_fold_noinst)
  (import "{ANLS}/gmap.anl" (only GMap new fold))
  (fn cb (params (acc u64) (k u64) (v u64)) (ret u64) (effects)
    (return (add acc (add k v))))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64 u64)))
    (let r (call fold u64 u64 u64 v (const u64 0) (fnref cb)))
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
    ("each consumes v", f'''(anl 1 (module neg_gmap_each_consume)
  (import "{ANLS}/gmap.anl" (only GMap new each len))
  (fn cb (params (k u64) (v u64)) (ret unit) (effects)
    (drop k) (drop v) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64 u64)))
    (call (inst each u64 u64) v (fnref cb))
    (let n (call (inst len u64 u64) v))
    (drop n)
    (return (const u32 0))))
'''),
    ("fold consumes v", f'''(anl 1 (module neg_gmap_fold_consume)
  (import "{ANLS}/gmap.anl" (only GMap new fold len))
  (fn cb (params (acc u64) (k u64) (v u64)) (ret u64) (effects)
    (return (add acc (add k v))))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64 u64)))
    (let r (call (inst fold u64 u64 u64) v (const u64 0) (fnref cb)))
    (let n (call (inst len u64 u64) v))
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

print("GMAP_EACH_OK")
