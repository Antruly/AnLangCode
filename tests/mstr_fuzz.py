#!/usr/bin/env python3
"""Deterministic fixed-seed fuzz test for std.mstr on interpreter and native backends.

The seed is hard-coded. A Python reference model produces the expected line for
every generated operation; the generated AnLang program prints the same line per
step, and interpreter and native outputs must match both the model and each other.
"""
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

SEED = 0x5EED154C
POOL_CAP = 8
DEFAULT_CAP = 64
MIN_DATA_CAP = 8
MAX_CAP = 16777216
MAX_U64 = 18446744073709551615
STEPS = 240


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


def anl_lit(s):
    out = '"'
    for ch in s:
        code = ord(ch)
        if ch == "\\":
            out += "\\\\"
        elif ch == '"':
            out += '\\"'
        elif ch == "\n":
            out += "\\n"
        elif ch == "\r":
            out += "\\r"
        elif ch == "\t":
            out += "\\t"
        elif 32 <= code < 127:
            out += ch
        else:
            out += f"\\u{{{code:x}}}"
    return out + '"'


def fnv1a(data):
    h = 2166136261
    for b in data:
        h ^= b
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def grow_cap(cap, need):
    if need <= cap:
        return cap
    if need > MAX_CAP:
        return None
    target = need
    if cap <= MAX_CAP // 2:
        dbl = cap * 2
        if dbl > need and dbl <= MAX_CAP:
            target = dbl
    if target > MAX_CAP:
        return None
    return target


class Handle:
    __slots__ = ("live", "data", "cap")

    def __init__(self, live=False, data=b"", cap=0):
        self.live = live
        self.data = data
        self.cap = cap


def m_append(h, src):
    if not h.live:
        return False
    if len(src) == 0:
        return True
    oldlen = len(h.data)
    if oldlen > MAX_CAP - len(src):
        return False
    need = oldlen + len(src)
    if need > MAX_CAP:
        return False
    newcap = grow_cap(h.cap, need)
    if newcap is None:
        return False
    h.cap = newcap
    h.data = h.data + src
    return True


def m_append_slice(h, src, start, end):
    if not h.live:
        return False
    n = len(src)
    if start >= n or start >= end:
        return True
    stop = min(end, n)
    return m_append(h, src[start:stop])


def m_append_range(h, start, end):
    if not h.live:
        return False
    oldlen = len(h.data)
    if start >= oldlen or start >= end:
        return True
    stop = min(end, oldlen)
    addn = stop - start
    if addn == 0:
        return True
    snap = h.data[start:stop]
    old = h.data
    if oldlen > MAX_CAP - addn:
        return False
    need = oldlen + addn
    if need > MAX_CAP:
        return False
    newcap = grow_cap(h.cap, need)
    if newcap is None:
        return False
    h.cap = newcap
    h.data = old + snap
    return True


def m_replace(h, from_s, to_s):
    if not h.live:
        return False
    fb = from_s.encode("utf-8")
    tb = to_s.encode("utf-8")
    if len(fb) == 0:
        return True
    old = h.data
    if fb not in old:
        return True
    out = old.replace(fb, tb)
    if len(out) > MAX_CAP:
        return False
    h.data = out
    h.cap = max(len(out), MIN_DATA_CAP)
    return True


def m_trim(h):
    if not h.live:
        return False
    data = h.data
    start = 0
    while start < len(data) and data[start] <= 0x20:
        start += 1
    end = len(data)
    while end > start and data[end - 1] <= 0x20:
        end -= 1
    h.data = data[start:end]
    return True


def m_trim_end(h):
    if not h.live:
        return False
    data = h.data
    end = len(data)
    while end > 0 and data[end - 1] <= 0x20:
        end -= 1
    h.data = data[:end]
    return True


def m_clear(h):
    if not h.live:
        return False
    h.data = b""
    return True


def m_free(h):
    if not h.live:
        return False
    h.live = False
    h.data = b""
    h.cap = 0
    return True


def format_line(idx, ok, h):
    flag = 1 if ok else 0
    if h.live:
        return (f"i={idx} ok={flag} len={len(h.data)} cap={h.cap} "
                f"live=1 hash={fnv1a(h.data)}")
    return f"i={idx} ok={flag} len=0 cap=0 live=0 hash=0"


APPEND_LITS = ["", "a", "b", "c", " ", "\t", "\n", "é", "λ", "aa", "ab",
               "abc", "a b", "  ", "\t\n", "éλ", "x y", "a\tb"]
FROM_LITS = ["", "a", "aa", "ab", "ba", " ", "\t", "\n", "é", "λ", "a ",
             "aaa", "b", "abc", "éλ"]
TO_LITS = ["", "x", "aa", "b", "bb", "  ", "é", "λ", "xy", "a", "z z",
           "\t", "abc"]
BYTE_CHOICES = [0, 9, 10, 32, 65, 97, 127, 128, 200, 255, 256, 321, 9731]
CAP_CHOICES = [0, 1, 3, 8, 16, 32, 64, 100, 256, MAX_CAP + 1]


def rand_range(rng, n):
    mode = rng.randrange(10)
    if mode == 0:
        return 0, n
    if mode == 1:
        return 0, 0
    if mode == 2:
        return n, n
    if mode == 3:
        return n + 1, n + 2
    if mode == 4:
        return n, n + 5
    if mode == 5:
        return max(0, n - 1), n
    if mode == 6:
        start = rng.randint(0, n) if n > 0 else 0
        return start, start + rng.randint(0, 4)
    if mode == 7:
        return rng.choice([0, 1, 2]), max(2, n + 1)
    if mode == 8:
        return rng.randint(0, n + 2), rng.randint(0, n + 2)
    return rng.choice([MAX_U64, MAX_U64 - 1]), rng.choice([MAX_U64, 0, 1])


def main():
    rng = random.Random(SEED)
    handles = []
    expected = []
    body = []

    def live_count():
        return sum(1 for h in handles if h.live)

    def pick_handle():
        if not handles:
            return None, None
        live_idxs = [i for i, h in enumerate(handles) if h.live]
        if live_idxs and rng.random() < 0.8:
            idx = rng.choice(live_idxs)
        else:
            idx = rng.randrange(len(handles))
        return idx, handles[idx]

    ops = ["new", "with_cap", "append", "append_byte", "append_slice",
           "append_range", "replace", "trim", "trim_end", "clear", "reset",
           "reuse", "free"]
    weights = [5, 5, 7, 5, 6, 10, 14, 7, 7, 3, 3, 3, 7]

    for step in range(STEPS):
        op = rng.choices(ops, weights=weights, k=1)[0]
        if op in ("new", "with_cap"):
            var = f"h{len(handles)}"
            h = Handle()
            if op == "new":
                ok = live_count() < POOL_CAP
                if ok:
                    h.live = True
                    h.data = b""
                    h.cap = DEFAULT_CAP
                handles.append(h)
                body.append(f"(let {var} (call new p0))")
            else:
                cap_arg = rng.choice(CAP_CHOICES)
                ok = cap_arg <= MAX_CAP and live_count() < POOL_CAP
                if ok:
                    h.live = True
                    h.data = b""
                    h.cap = DEFAULT_CAP if cap_arg == 0 else max(cap_arg, MIN_DATA_CAP)
                handles.append(h)
                body.append(f"(let {var} (call with_cap p0 (const u64 {cap_arg})))")
            body.append(
                f"(call report (const u64 {step}) (ne {var} (const u64 0)) p0 {var})")
            expected.append(format_line(step, ok, h))
            continue

        idx, h = pick_handle()
        if h is None:
            op = "new"
            var = f"h{len(handles)}"
            h = Handle()
            ok = live_count() < POOL_CAP
            if ok:
                h.live = True
                h.data = b""
                h.cap = DEFAULT_CAP
            handles.append(h)
            body.append(f"(let {var} (call new p0))")
            body.append(
                f"(call report (const u64 {step}) (ne {var} (const u64 0)) p0 {var})")
            expected.append(format_line(step, ok, h))
            continue

        var = f"h{idx}"
        if op == "append":
            lit = rng.choice(APPEND_LITS)
            ok = m_append(h, lit.encode("utf-8"))
            body.append(
                f"(call report (const u64 {step}) "
                f"(call append p0 {var} {anl_lit(lit)}) p0 {var})")
        elif op == "append_byte":
            b = rng.choice(BYTE_CHOICES)
            byte = b & 0xFF
            if not h.live:
                ok = False
            elif len(h.data) >= MAX_CAP:
                ok = False
            else:
                ok = m_append(h, bytes([byte]))
            body.append(
                f"(call report (const u64 {step}) "
                f"(call append_byte p0 {var} (const u32 {b})) p0 {var})")
        elif op == "append_slice":
            lit = rng.choice(APPEND_LITS)
            src = lit.encode("utf-8")
            start, end = rand_range(rng, len(src))
            ok = m_append_slice(h, src, start, end)
            body.append(
                f"(call report (const u64 {step}) "
                f"(call append_slice p0 {var} {anl_lit(lit)} "
                f"(const u64 {start}) (const u64 {end})) p0 {var})")
        elif op == "append_range":
            oldlen = len(h.data) if h.live else 0
            start, end = rand_range(rng, oldlen)
            ok = m_append_range(h, start, end)
            body.append(
                f"(call report (const u64 {step}) "
                f"(call append_range p0 {var} "
                f"(const u64 {start}) (const u64 {end})) p0 {var})")
        elif op == "replace":
            chosen = None
            for _ in range(30):
                from_s = rng.choice(FROM_LITS)
                to_s = rng.choice(TO_LITS)
                if h.live:
                    fb = from_s.encode("utf-8")
                    tb = to_s.encode("utf-8")
                    if len(fb) == 0 or len(h.data.replace(fb, tb)) <= 1024:
                        chosen = (from_s, to_s)
                        break
                else:
                    chosen = (from_s, to_s)
                    break
            if chosen is None:
                chosen = ("a", "b")
            from_s, to_s = chosen
            ok = m_replace(h, from_s, to_s)
            body.append(
                f"(call report (const u64 {step}) "
                f"(call replace p0 {var} {anl_lit(from_s)} {anl_lit(to_s)}) "
                f"p0 {var})")
        elif op == "trim":
            ok = m_trim(h)
            body.append(
                f"(call report (const u64 {step}) "
                f"(call trim p0 {var}) p0 {var})")
        elif op == "trim_end":
            ok = m_trim_end(h)
            body.append(
                f"(call report (const u64 {step}) "
                f"(call trim_end p0 {var}) p0 {var})")
        elif op == "clear":
            ok = m_clear(h)
            body.append(
                f"(call report (const u64 {step}) "
                f"(call clear p0 {var}) p0 {var})")
        elif op == "reset":
            ok = m_clear(h)
            body.append(
                f"(call report (const u64 {step}) "
                f"(call reset p0 {var}) p0 {var})")
        elif op == "reuse":
            ok = m_clear(h)
            body.append(
                f"(call report (const u64 {step}) "
                f"(call reuse p0 {var}) p0 {var})")
        else:
            ok = m_free(h)
            body.append(
                f"(call report (const u64 {step}) "
                f"(call free p0 {var}) p0 {var})")
        expected.append(format_line(step, ok, h))

    chunk_a = "a" * 1200
    to_b = "b" * 16384

    body_text = "\n    ".join(body)

    source = f'''(anl 1 (module mstr_fuzz_test)
  (import "{ROOT}/anlang/lib/std/mstr.anl"
    (only pool_new pool_destroy pool_live is_live new with_cap len capacity
          append append_byte append_slice append_range replace trim trim_end
          clear reset reuse free))
  (import "{ROOT}/anlang/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_string))
  (import "{ROOT}/anlang/lib/std/string.anl" (only print_string println_string))
  (import "{ROOT}/anlang/lib/std/io.anl" (only print_u64))

  (fn content_of
    (params (pool i64) (h u64)) (ret string) (effects alloc)
    (if (not (call is_live pool h)) (do (return "")) (do))
    (let low (band h (const u64 4294967295)))
    (let slot (sub low (const u64 1)))
    (let so (add (const u64 64) (mul slot (const u64 32))))
    (let data (cast wrap i64
      (bytes.load_u64_le pool (add so (const u64 8)) (const u64 0))))
    (if (le data (const i64 0)) (do (return "")) (do))
    (return (bytes.to_string data)))

  (fn content_hash
    (params (pool i64) (h u64)) (ret u64) (effects alloc)
    (if (not (call is_live pool h)) (do (return (const u64 0))) (do))
    (let low (band h (const u64 4294967295)))
    (let slot (sub low (const u64 1)))
    (let so (add (const u64 64) (mul slot (const u64 32))))
    (let data (cast wrap i64
      (bytes.load_u64_le pool (add so (const u64 8)) (const u64 0))))
    (if (le data (const i64 0)) (do (return (const u64 0))) (do))
    (let n (bytes.load_u64_le pool (add so (const u64 16)) (const u64 0)))
    (let hash (const u64 2166136261))
    (let i (const u64 0))
    (while (lt i n) (do
      (let b (cast wrap u64 (bytes.get_u8 data i (const u32 0))))
      (set hash (band (mul (bxor hash b) (const u64 16777619))
        (const u64 4294967295)))
      (set i (add i (const u64 1)))))
    (return hash))

  (fn report
    (params (idx u64) (ok bool) (pool i64) (h u64)) (ret unit)
    (effects io alloc)
    (call print_string "i=")
    (call print_u64 idx)
    (call print_string " ok=")
    (call print_u64 (select ok (const u64 1) (const u64 0)))
    (call print_string " len=")
    (call print_u64 (call len pool h))
    (call print_string " cap=")
    (call print_u64 (call capacity pool h))
    (call print_string " live=")
    (call print_u64 (select (call is_live pool h) (const u64 1) (const u64 0)))
    (call print_string " hash=")
    (call print_u64 (call content_hash pool h))
    (call println_string "")
    (return (const unit)))

  (fn check_bad_new
    (params (pool i64) (h u64)) (ret unit) (effects alloc abort)
    (call assert_false (call replace pool h "a" "b"))
    (call assert_false (call trim pool h))
    (call assert_false (call trim_end pool h))
    (call assert_false (call append_range pool h (const u64 0) (const u64 1)))
    (call assert_eq_u64 (call len pool h) (const u64 0))
    (call assert_eq_u64 (call capacity pool h) (const u64 0))
    (return (const unit)))

  (fn run_negatives
    (params) (ret unit) (effects io alloc abort)
    ; stale and forged handles fail all four new operations and leave live data untouched
    (let pn (call pool_new (const u64 4)))
    (call assert_true (gt pn (const i64 0)))
    (let good (call new pn))
    (call assert_true (ne good (const u64 0)))
    (call assert_true (call append pn good "keep"))
    (let good_len (call len pn good))
    (let good_cap (call capacity pn good))
    (let good_hash (call content_hash pn good))
    (let stale (call new pn))
    (call assert_true (call append pn stale "gone"))
    (call assert_true (call free pn stale))
    (call check_bad_new pn stale)
    (call assert_eq_u64 (call len pn good) good_len)
    (call assert_eq_u64 (call capacity pn good) good_cap)
    (call assert_eq_u64 (call content_hash pn good) good_hash)
    (call assert_eq_string (call content_of pn good) "keep")
    (let good_low (band good (const u64 4294967295)))
    (let good_gen (shr good (const u64 32)))
    (let wrong_gen (bor (shl (add good_gen (const u64 1)) (const u64 32)) good_low))
    (let bad_slot (bor (shl good_gen (const u64 32)) (const u64 9)))
    (let bad_low (bor (shl good_gen (const u64 32)) (const u64 0)))
    (let bad_gen0 (bor (shl (const u64 0) (const u64 32)) (const u64 1)))
    (call check_bad_new pn (const u64 0))
    (call check_bad_new pn wrong_gen)
    (call check_bad_new pn bad_slot)
    (call check_bad_new pn bad_low)
    (call check_bad_new pn bad_gen0)
    (call assert_eq_u64 (call len pn good) good_len)
    (call assert_eq_u64 (call capacity pn good) good_cap)
    (call assert_eq_u64 (call content_hash pn good) good_hash)
    (call assert_eq_string (call content_of pn good) "keep")
    (call assert_true (call pool_destroy pn))

    ; invalid pool_destroy calls return false
    (call assert_false (call pool_destroy (const i64 0)))
    (call assert_false (call pool_destroy (const i64 -1)))
    (let fake (bytes.new (const u64 64)))
    (call assert_true (gt fake (const i64 0)))
    (call assert_false (call pool_destroy fake))
    (bytes.free fake)

    ; append_range out-of-range no-ops, clamping and self-overlap growth
    (let pr (call pool_new (const u64 2)))
    (let hr (call new pr))
    (call assert_true (call append pr hr "abc"))
    (let rlen0 (call len pr hr))
    (let rhash0 (call content_hash pr hr))
    (call assert_true (call append_range pr hr (const u64 3) (const u64 3)))
    (call assert_true (call append_range pr hr (const u64 5) (const u64 2)))
    (call assert_true (call append_range pr hr (const u64 0) (const u64 0)))
    (call assert_true (call append_range pr hr
      (const u64 18446744073709551615) (const u64 18446744073709551615)))
    (call assert_eq_u64 (call len pr hr) rlen0)
    (call assert_eq_u64 (call content_hash pr hr) rhash0)
    (call assert_eq_string (call content_of pr hr) "abc")
    (call assert_true (call append_range pr hr (const u64 1) (const u64 99)))
    (call assert_eq_string (call content_of pr hr) "abcbc")
    (call assert_true (call free pr hr))
    (let hr2 (call with_cap pr (const u64 8)))
    (call assert_true (call append pr hr2 "abcd"))
    (call assert_true (call append_range pr hr2 (const u64 0) (const u64 4)))
    (call assert_eq_string (call content_of pr hr2) "abcdabcd")
    (call assert_eq_u64 (call capacity pr hr2) (const u64 8))
    (call assert_true (call append_range pr hr2 (const u64 1) (const u64 3)))
    (call assert_eq_string (call content_of pr hr2) "abcdabcdbc")
    (call assert_eq_u64 (call capacity pr hr2) (const u64 16))
    (call assert_true (call pool_destroy pr))

    ; replace empty from, overlapping matches, no-match and fresh buffer capacity
    (let prep (call pool_new (const u64 2)))
    (let hrep (call new prep))
    (call assert_true (call append prep hrep "aaaa"))
    (call assert_true (call replace prep hrep "" "Z"))
    (call assert_eq_string (call content_of prep hrep) "aaaa")
    (call assert_true (call replace prep hrep "aa" "X"))
    (call assert_eq_string (call content_of prep hrep) "XX")
    (call assert_eq_u64 (call len prep hrep) (const u64 2))
    (call assert_eq_u64 (call capacity prep hrep) (const u64 8))
    (call assert_true (call replace prep hrep "q" "QQ"))
    (call assert_eq_string (call content_of prep hrep) "XX")
    (call assert_eq_u64 (call capacity prep hrep) (const u64 8))
    (call assert_true (call pool_destroy prep))

    ; trim and trim_end on empty, all-whitespace and mixed content
    (let pt (call pool_new (const u64 4)))
    (let he (call new pt))
    (let ecap (call capacity pt he))
    (call assert_true (call trim pt he))
    (call assert_eq_u64 (call len pt he) (const u64 0))
    (call assert_eq_u64 (call capacity pt he) ecap)
    (call assert_true (call trim_end pt he))
    (call assert_eq_u64 (call len pt he) (const u64 0))
    (call assert_eq_u64 (call capacity pt he) ecap)
    (call assert_true (call append pt he " \\t\\n\\r\\u{{1f}}"))
    (call assert_true (call trim pt he))
    (call assert_eq_u64 (call len pt he) (const u64 0))
    (call assert_eq_string (call content_of pt he) "")
    (call assert_eq_u64 (call capacity pt he) ecap)
    (call assert_true (call append pt he " \\t\\n"))
    (call assert_true (call trim_end pt he))
    (call assert_eq_u64 (call len pt he) (const u64 0))
    (call assert_true (call is_live pt he))
    (call assert_true (call append pt he " \\t hi \\n "))
    (call assert_true (call trim pt he))
    (call assert_eq_string (call content_of pt he) "hi")
    (call assert_eq_u64 (call capacity pt he) ecap)
    (call assert_true (call clear pt he))
    (call assert_true (call append pt he " \\u{{e9}} "))
    (call assert_true (call trim pt he))
    (call assert_eq_string (call content_of pt he) "\\u{{e9}}")
    (call assert_true (call append pt he " \\t"))
    (call assert_true (call trim_end pt he))
    (call assert_eq_string (call content_of pt he) "\\u{{e9}}")
    (call assert_true (call pool_destroy pt))

    ; replace over-cap failure leaves length, capacity and content unchanged
    (let pc (call pool_new (const u64 2)))
    (let hc (call with_cap pc (const u64 8)))
    (let chunk "{chunk_a}")
    (let to_big "{to_b}")
    (call assert_true (call append pc hc chunk))
    (let clen (call len pc hc))
    (let ccap (call capacity pc hc))
    (let chash (call content_hash pc hc))
    (call assert_eq_u64 clen (const u64 1200))
    (call assert_false (call replace pc hc "a" to_big))
    (call assert_eq_u64 (call len pc hc) clen)
    (call assert_eq_u64 (call capacity pc hc) ccap)
    (call assert_eq_u64 (call content_hash pc hc) chash)
    (call assert_true (call pool_destroy pc))
    (call println_string "negatives ok")
    (return (const unit)))

  (fn main (params) (ret u32) (effects io alloc abort)
    (let p0 (call pool_new (const u64 {POOL_CAP})))
    (call assert_true (gt p0 (const i64 0)))
    {body_text}
    (call run_negatives)
    (call assert_true (call pool_destroy p0))
    (call println_string "mstr fuzz ok")
    (return (const u32 0))))
'''

    tmp = Path(tempfile.mkdtemp(prefix="anlmstrfuzz-"))
    src = tmp / "mstr_fuzz.anl"
    src.write_text(source)

    checked = run([str(ANLANG), "check", str(src)])
    if checked.returncode != 0 or checked.stderr.strip():
        fail("mstr fuzz: check failed", checked.stdout, checked.stderr)

    interp = run([str(ANLANG), "run", str(src)])
    if interp.returncode != 0 or interp.stderr.strip():
        fail("mstr fuzz: interpreter failed",
             f"rc={interp.returncode}", f"stdout={interp.stdout!r}",
             f"stderr={interp.stderr!r}")
    iout = interp.stdout
    if iout.endswith(b"0\n"):
        iout = iout[:-2]
    ilines = iout.decode("utf-8", "replace").splitlines()

    exe = tmp / "mstr_fuzz"
    built = run([str(ANLANG), "build", str(src), "-o", str(exe)])
    if built.returncode != 0 or built.stderr.strip():
        fail("mstr fuzz: native build failed", built.stdout, built.stderr)

    native = run([str(exe)], env=asan_env())
    check_sanitizer("mstr fuzz", native.stderr)
    if native.returncode != 0 or native.stderr.strip():
        fail("mstr fuzz: native failed",
             f"rc={native.returncode}", f"stdout={native.stdout!r}",
             f"stderr={native.stderr!r}")
    nout = native.stdout
    if nout.endswith(b"0\n"):
        nout = nout[:-2]
    nlines = nout.decode("utf-8", "replace").splitlines()

    all_expected = expected + ["negatives ok", "mstr fuzz ok"]
    total = max(len(all_expected), len(ilines), len(nlines))
    for idx in range(total):
        exp = all_expected[idx] if idx < len(all_expected) else "<missing>"
        got_i = ilines[idx] if idx < len(ilines) else "<missing>"
        got_n = nlines[idx] if idx < len(nlines) else "<missing>"
        if exp != got_i or exp != got_n:
            details = [
                f"mismatch at step index {idx}",
                f"expected: {exp}",
                f"interp:   {got_i}",
                f"native:   {got_n}",
            ]
            if idx < len(expected):
                details.append(f"operation step: {idx}")
            fail("mstr fuzz: output mismatch", *details)

    if iout != nout:
        fail("mstr fuzz: interpreter/native output mismatch",
             f"interpreter={iout!r}", f"native={nout!r}")

    print("mstr fuzz ok")


if __name__ == "__main__":
    main()
