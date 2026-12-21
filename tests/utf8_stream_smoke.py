#!/usr/bin/env python3
"""Verify std.utf8 streaming UTF-8 codec and fullwidth/halfwidth helpers.

Checks chunk-boundary retention of incomplete sequences, both replacement
strategies, strict error location/reason reporting, incremental statistics,
encoder validation, and fullwidth/halfwidth ASCII mapping against independent
Python references on both interpreter and native backends, plus native
performance linearity sanity.
"""
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="anlutf8stream-"))
REPLACEMENT = b"\xef\xbf\xbd"
U64_MAX = 18446744073709551615


def run_cmd(cmd, timeout=300):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout)


# ---------------------------------------------------------------------------
# Independent Python references for UTF-8 decoding
# ---------------------------------------------------------------------------
def decode_strict(data, i):
    n = len(data)
    b = data[i]
    if b < 0x80:
        return b, 1
    if 0xC2 <= b <= 0xDF:
        if i + 1 < n and 0x80 <= data[i + 1] <= 0xBF:
            return ((b & 0x1F) << 6) | (data[i + 1] & 0x3F), 2
        return None
    if 0xE0 <= b <= 0xEF:
        if i + 2 >= n:
            return None
        b1, b2 = data[i + 1], data[i + 2]
        if not (0x80 <= b2 <= 0xBF):
            return None
        if b == 0xE0:
            ok1 = 0xA0 <= b1 <= 0xBF
        elif b == 0xED:
            ok1 = 0x80 <= b1 <= 0x9F
        else:
            ok1 = 0x80 <= b1 <= 0xBF
        if not ok1:
            return None
        cp = ((b & 0x0F) << 12) | ((b1 & 0x3F) << 6) | (b2 & 0x3F)
        if cp < 0x800:
            return None
        return cp, 3
    if 0xF0 <= b <= 0xF4:
        if i + 3 >= n:
            return None
        b1, b2, b3 = data[i + 1], data[i + 2], data[i + 3]
        if not (0x80 <= b2 <= 0xBF and 0x80 <= b3 <= 0xBF):
            return None
        if b == 0xF0:
            ok1 = 0x90 <= b1 <= 0xBF
        elif b == 0xF4:
            ok1 = 0x80 <= b1 <= 0x8F
        else:
            ok1 = 0x80 <= b1 <= 0xBF
        if not ok1:
            return None
        cp = ((b & 0x07) << 18) | ((b1 & 0x3F) << 12) | \
             ((b2 & 0x3F) << 6) | (b3 & 0x3F)
        if cp < 0x10000 or cp > 0x10FFFF:
            return None
        return cp, 4
    return None


def ref_per_byte(data):
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        dec = decode_strict(data, i)
        if dec is None:
            out.extend(REPLACEMENT)
            i += 1
        else:
            cp, width = dec
            out.extend(data[i:i + width])
            i += width
    return bytes(out)


def ref_maximal(data):
    out = data.decode("utf-8", "replace").encode("utf-8")
    return out


def lead_width(b):
    if 0x00 <= b < 0x80:
        return 1
    if 0xC2 <= b <= 0xDF:
        return 2
    if 0xE0 <= b <= 0xEF:
        return 3
    if 0xF0 <= b <= 0xF4:
        return 4
    return 0


def cont_range(lead, pos):
    if pos == 1 and lead == 0xE0:
        return 0xA0, 0xBF
    if pos == 1 and lead == 0xED:
        return 0x80, 0x9F
    if pos == 1 and lead == 0xF0:
        return 0x90, 0xBF
    if pos == 1 and lead == 0xF4:
        return 0x80, 0x8F
    return 0x80, 0xBF


def cont_failure_reason(lead, pos, b):
    if not (0x80 <= b <= 0xBF):
        return 2
    lo, hi = cont_range(lead, pos)
    if b < lo or b > hi:
        if lead in (0xE0, 0xF0):
            return 3
        if lead == 0xED:
            return 4
        if lead == 0xF4:
            return 5
    return 2


def ref_scan_full(data):
    """Return stats and trailing incomplete-sequence pending length."""
    i = 0
    n = len(data)
    valid_cps = 0
    invalid_bytes = 0
    replace_max = 0
    feed_error = False
    while i < n:
        b = data[i]
        if b < 0x80:
            valid_cps += 1
            i += 1
            continue
        w = lead_width(b)
        if w == 0:
            invalid_bytes += 1
            replace_max += 1
            feed_error = True
            i += 1
            continue
        j = 1
        failed = False
        while j < w:
            if i + j >= n:
                return {
                    "valid_cps": valid_cps,
                    "invalid_bytes": invalid_bytes,
                    "replace_max": replace_max,
                    "feed_error": feed_error,
                    "tail_pending": n - i,
                }
            c = data[i + j]
            lo, hi = cont_range(b, j)
            if not (0x80 <= c <= 0xBF) or c < lo or c > hi:
                failed = True
                break
            j += 1
        if failed:
            invalid_bytes += j
            replace_max += 1
            feed_error = True
            i += j
        else:
            valid_cps += 1
            i += w
    return {
        "valid_cps": valid_cps,
        "invalid_bytes": invalid_bytes,
        "replace_max": replace_max,
        "feed_error": feed_error,
        "tail_pending": 0,
    }


def ref_first_error(data):
    """Return (offset, length, reason, detect_pos) or None.

    detect_pos is the failing byte index, or None when the only error is a
    truncated sequence detected at finish.
    """
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        if b < 0x80:
            i += 1
            continue
        w = lead_width(b)
        if w == 0:
            return i, 1, 1, i
        j = 1
        while j < w:
            if i + j >= n:
                return i, j, 6, None
            c = data[i + j]
            lo, hi = cont_range(b, j)
            if not (0x80 <= c <= 0xBF) or c < lo or c > hi:
                return i, j, cont_failure_reason(b, j, c), i + j
            j += 1
        i += w
    return None


# Cross-check the Python references themselves on fixed vectors.
_REF_VECTORS = [
    b"", b"a", b"\xff", b"a\x80b", b"\xc0\xaf", b"\xe0\x80\x80",
    b"\xe2\x82", b"\xe2\x82A", b"\xed\xa0\x80", b"\xf4\x90\x80\x80",
    b"\xf1\x80\x80", b"\xf5\x80\x80\x80", b"\xe2\x82\xc2\xa9",
    b"\xe2\xc2\xa9", b"\xf0\x90\x80A", b"\xe0\x80", b"\xff\xe2\x82",
]
assert ref_per_byte(b"\xe2\x82A") == REPLACEMENT * 2 + b"A"
assert ref_maximal(b"\xe2\x82A") == REPLACEMENT + b"A"
assert ref_maximal(b"\xe2\x82\xc2\xa9") == REPLACEMENT + b"\xc2\xa9"
assert ref_maximal(b"\xe0\x80\x80") == REPLACEMENT * 3
assert ref_maximal(b"\xf1\x80\x80") == REPLACEMENT
assert ref_first_error(b"\xe2\x82A") == (0, 2, 2, 2)
assert ref_first_error(b"\xe0\x80") == (0, 1, 3, 1)
assert ref_first_error(b"\xed\xa0\x80") == (0, 1, 4, 1)
assert ref_first_error(b"\xf4\x90\x80\x80") == (0, 1, 5, 1)
assert ref_first_error(b"\xf1\x80\x80") == (0, 3, 6, None)
def ref_final_scan(data):
    s = ref_scan_full(data)
    tail = s["tail_pending"]
    invalid = s["invalid_bytes"] + tail
    replace_max = s["replace_max"] + (1 if tail else 0)
    return {
        "valid_cps": s["valid_cps"],
        "invalid_bytes": invalid,
        "replace_max": replace_max,
        "feed_error": s["feed_error"] or tail > 0,
    }


for _v in _REF_VECTORS:
    _s = ref_final_scan(_v)
    assert len(ref_per_byte(_v)) == len(_v) - _s["invalid_bytes"] + \
        3 * _s["invalid_bytes"], _v
    assert len(ref_maximal(_v)) == len(_v) - _s["invalid_bytes"] + \
        3 * _s["replace_max"], _v


class Expected:
    def __init__(self):
        self.lines = []

    def add(self, *vals):
        for v in vals:
            if isinstance(v, bool):
                self.lines.append("true" if v else "false")
            elif isinstance(v, bytes):
                self.lines.append(v.hex())
            else:
                self.lines.append(str(v))


EXPECTED = Expected()


def expected_strict_bytes_in(chunks, err):
    if err is None or err[3] is None:
        return sum(len(c) for c in chunks)
    detect = err[3]
    total = 0
    for ch in chunks:
        total += len(ch)
        if detect < total:
            return total
    return total


def expected_pending(chunks, strict):
    res = []
    failed = False
    prefix = bytearray()
    for ch in chunks:
        prefix.extend(ch)
        if failed:
            res.append(0)
            continue
        if strict:
            err = ref_first_error(bytes(prefix))
            if err is not None and err[3] is not None:
                failed = True
                res.append(0)
            else:
                res.append(ref_scan_full(bytes(prefix))["tail_pending"])
        else:
            res.append(ref_scan_full(bytes(prefix))["tail_pending"])
    return res


ID_COUNTER = [0]
BLOCK_META = []
BLOCK_MARK = "    ; @@BLOCK"


def next_id():
    ID_COUNTER[0] += 1
    return ID_COUNTER[0]


def add_decoder_run(lines, strict, strategy, chunks, emit_pending=True):
    uid = next_id()
    data = b"".join(chunks)
    exp_start = len(EXPECTED.lines)
    lines.append(BLOCK_MARK)
    lines.append(f"    (let h{uid} (call stream_decoder_new "
                 f"(const bool {'true' if strict else 'false'}) "
                 f"(const u32 {strategy})))")
    lines.append(f"    (let acc{uid} \"\")")
    lines.append(f"    (let pen{uid} \"\")")
    for ch in chunks:
        lines.append(f"    (set acc{uid} (str.concat acc{uid} "
                     f"(call stream_decoder_feed h{uid} "
                     f"(call hex_decode_or \"{ch.hex()}\" \"\"))))")
        if emit_pending:
            lines.append(f"    (set pen{uid} (str.concat pen{uid} "
                         f"(str.concat (str.from_u64 "
                         f"(call stream_decoder_pending_bytes h{uid})) \",\")))")
    lines.append(f"    (set acc{uid} (str.concat acc{uid} "
                 f"(call stream_decoder_finish h{uid})))")
    lines.append(f"    (call println_string (call hex_encode acc{uid}))")
    if emit_pending:
        lines.append(f"    (call println_string pen{uid})")
    lines.append(f"    (call emit_dec_stats h{uid})")
    lines.append(f"    (call stream_decoder_free h{uid})")

    err = ref_first_error(data)
    scan = ref_final_scan(data)
    if strict:
        if err is None:
            out = data
            offset = U64_MAX
            elen = 0
            reason = 0
            failed = False
            invalid = 0
            cps = len(data.decode("utf-8"))
            bytes_in = len(data)
        else:
            off, elen, reason, _detect = err
            out = data[:off]
            offset = off
            failed = True
            invalid = elen
            cps = len(out.decode("utf-8"))
            bytes_in = expected_strict_bytes_in(chunks, err)
        repl = 0
    else:
        out = ref_per_byte(data) if strategy == 0 else ref_maximal(data)
        if err is None:
            offset = U64_MAX
            elen = 0
            reason = 0
            invalid = 0
        else:
            offset, elen, reason, _detect = err
            invalid = scan["invalid_bytes"]
        failed = False
        cps = scan["valid_cps"]
        repl = scan["invalid_bytes"] if strategy == 0 else scan["replace_max"]
        bytes_in = len(data)
    EXPECTED.add(out.hex())
    if emit_pending:
        EXPECTED.add(",".join(str(x) for x in expected_pending(chunks, strict)) + ("," if chunks else ""))
    EXPECTED.add(
        cps,
        bytes_in,
        len(out),
        invalid,
        repl,
        err is not None,
        offset,
        elen,
        reason,
        failed,
        True,  # finished
        0,     # pending after finish
        True,  # valid handle
    )
    BLOCK_META.append({
        "kind": "dec", "exp": (exp_start, len(EXPECTED.lines)), "data": data,
        "strict": strict, "strategy": strategy, "chunks": chunks,
    })


# ---------------------------------------------------------------------------
# Encoder and fullwidth Python references
# ---------------------------------------------------------------------------
def is_valid_cp(cp):
    return 0 <= cp <= 0x10FFFF and not (0xD800 <= cp <= 0xDFFF)


def encoder_expected(seq, strict):
    out = bytearray()
    cps_in = 0
    cps_out = 0
    invalid = 0
    repl = 0
    err_offset = U64_MAX
    err_reason = 0
    failed = False
    for idx, cp in enumerate(seq):
        if is_valid_cp(cp):
            cps_in += 1
            out.extend(chr(cp).encode("utf-8"))
            cps_out += 1
        else:
            cps_in += 1
            invalid += 1
            if err_offset == U64_MAX:
                err_offset = idx
                err_reason = 1 if 0xD800 <= cp <= 0xDFFF else 2
            if strict:
                failed = True
                break
            out.extend(REPLACEMENT)
            cps_out += 1
            repl += 1
    return bytes(out), (cps_in, cps_out, invalid, repl, len(out),
                        err_offset != U64_MAX, err_offset, err_reason,
                        failed, True, True)


def add_encoder_run(lines, strict, seq):
    uid = next_id()
    exp_start = len(EXPECTED.lines)
    lines.append(BLOCK_MARK)
    lines.append(f"    (let e{uid} (call stream_encoder_new "
                 f"(const bool {'true' if strict else 'false'})))")
    lines.append(f"    (let eacc{uid} \"\")")
    for cp in seq:
        lines.append(f"    (set eacc{uid} (str.concat eacc{uid} "
                     f"(call stream_encoder_push e{uid} (const u32 {cp}))))")
    lines.append(f"    (set eacc{uid} (str.concat eacc{uid} "
                 f"(call stream_encoder_finish e{uid})))")
    lines.append(f"    (call println_string (call hex_encode eacc{uid}))")
    lines.append(f"    (call emit_enc_stats e{uid})")
    lines.append(f"    (call stream_encoder_free e{uid})")
    out, stats = encoder_expected(seq, strict)
    EXPECTED.add(out.hex())
    EXPECTED.add(*stats)
    BLOCK_META.append({
        "kind": "enc", "exp": (exp_start, len(EXPECTED.lines)),
        "seq": list(seq), "strict": strict,
    })


def ref_fullwidth_cp(cp):
    if cp == 0x20:
        return 0x3000
    if 0x21 <= cp <= 0x7E:
        return cp + 0xFEE0
    return cp


def ref_halfwidth_cp(cp):
    if cp == 0x3000:
        return 0x20
    if 0xFF01 <= cp <= 0xFF5E:
        return cp - 0xFEE0
    return cp


def ref_transform(data, fn):
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        dec = decode_strict(data, i)
        if dec is None:
            out.append(data[i])
            i += 1
        else:
            cp, width = dec
            out.extend(chr(fn(cp)).encode("utf-8"))
            i += width
    return bytes(out)


def emit_dec_stats_helper():
    return '''  (fn emit_dec_stats
    (params (h i64)) (ret unit) (effects io alloc)
    (call println_u64 (call stream_decoder_codepoints h))
    (call println_u64 (call stream_decoder_bytes_in h))
    (call println_u64 (call stream_decoder_bytes_out h))
    (call println_u64 (call stream_decoder_invalid_bytes h))
    (call println_u64 (call stream_decoder_replacements h))
    (call println_bool (call stream_decoder_has_error h))
    (call println_u64 (call stream_decoder_error_offset h))
    (call println_u64 (call stream_decoder_error_length h))
    (call println_u32 (call stream_decoder_error_reason h))
    (call println_bool (call stream_decoder_failed h))
    (call println_bool (call stream_decoder_finished h))
    (call println_u64 (call stream_decoder_pending_bytes h))
    (call println_bool (call stream_decoder_valid h))
    (return (const unit)))'''

def emit_enc_stats_helper():
    return '''  (fn emit_enc_stats
    (params (h i64)) (ret unit) (effects io alloc)
    (call println_u64 (call stream_encoder_codepoints_in h))
    (call println_u64 (call stream_encoder_codepoints_out h))
    (call println_u64 (call stream_encoder_invalid_codepoints h))
    (call println_u64 (call stream_encoder_replacements h))
    (call println_u64 (call stream_encoder_bytes_out h))
    (call println_bool (call stream_encoder_has_error h))
    (call println_u64 (call stream_encoder_error_offset h))
    (call println_u32 (call stream_encoder_error_reason h))
    (call println_bool (call stream_encoder_failed h))
    (call println_bool (call stream_encoder_finished h))
    (call println_bool (call stream_encoder_valid h))
    (return (const unit)))'''


# ---------------------------------------------------------------------------
# Case construction
# ---------------------------------------------------------------------------
DEC_FIXED = [
    b"",
    b"a",
    b"abc",
    "héllo".encode(),
    "日本語".encode(),
    "😀".encode(),
    "aé€😀z".encode(),
    b"\x00\x7f",
    b"\xc2\x80",
    b"\xdf\xbf",
    b"\xe0\xa0\x80",
    b"\xed\x9f\xbf",
    b"\xee\x80\x80",
    b"\xf0\x90\x80\x80",
    b"\xf4\x8f\xbf\xbf",
    b"\xff",
    b"a\x80b",
    b"\xc0\xaf",
    b"\xe0\x80\x80",
    b"\xe2\x82",
    b"\xf1\x80\x80",
    b"\xf0\x90\x80",
    b"\xe2\x82A",
    b"\xe2\x82\xc2\xa9",
    b"\xe2\xc2\xa9",
    b"\xed\xa0\x80",
    b"\xf4\x90\x80\x80",
    b"\xf0\x80\x80\x80",
    b"\xf5\x80\x80\x80",
    b"\xff\xe2\x82",
    b"ok\xff\xfeend",
    "é".encode() + b"\x80",
    b"\xef\xbf\xbd",
]

SPLIT_SUBSET = [
    "aé€😀z".encode(),
    b"\xe2\x82A",
    b"\xe2\x82\xc2\xa9",
    b"\xed\xa0\x80",
    b"\xf4\x90\x80\x80",
    b"\xff\xe2\x82",
]

main_lines = []
EXPECTED = Expected()

# Required minimum-cover assertions: decoder references agree with spec.
for _v in DEC_FIXED:
    _per = ref_per_byte(_v)
    _max = ref_maximal(_v)
    _scan = ref_final_scan(_v)
    assert len(_per) == len(_v) - _scan["invalid_bytes"] + 3 * _scan["invalid_bytes"]
    assert len(_max) == len(_v) - _scan["invalid_bytes"] + 3 * _scan["replace_max"]
    err = ref_first_error(_v)
    if err is not None:
        off, elen, reason, _d = err
        assert 0 <= off < len(_v)
        assert 1 <= elen <= 4
        assert 1 <= reason <= 6

BOUNDARY_BBB = {
    "héllo".encode(), "日本語".encode(), "😀".encode(),
    "aé€😀z".encode(), b"\xc2\x80", b"\xe0\xa0\x80",
    b"\xf0\x90\x80\x80", b"\xff", b"a\x80b", b"\xc0\xaf",
    b"\xe0\x80\x80", b"\xe2\x82", b"\xf1\x80\x80",
    b"\xe2\x82A", b"\xe2\x82\xc2\xa9", b"\xed\xa0\x80",
    b"\xf4\x90\x80\x80", b"\xff\xe2\x82", b"\xef\xbf\xbd",
}
# Whole-chunk runs for every fixed vector; byte-by-byte boundary runs for a
# broad representative subset including all widths and malformed patterns.
for vec in DEC_FIXED:
    whole = [vec] if vec else []
    bbb = [vec[i:i + 1] for i in range(len(vec))]
    modes = [(False, 0), (False, 1), (True, 0)]
    for strict, strategy in modes:
        add_decoder_run(main_lines, strict, strategy, whole)
        if vec:
            if vec in BOUNDARY_BBB:
                add_decoder_run(main_lines, strict, strategy, bbb)
        else:
            add_decoder_run(main_lines, strict, strategy, [b""])

# Every 2-chunk split across a representative subset.
for vec in SPLIT_SUBSET:
    for pos in range(1, len(vec)):
        chunks = [vec[:pos], vec[pos:]]
        for strict, strategy in [(False, 0), (False, 1), (True, 0)]:
            add_decoder_run(main_lines, strict, strategy, chunks)

# Explicit multi-boundary cases.
for chunks in [
    [b"\xf0", b"\x90", b"\x80", b"\x80"],
    [b"\xe2", b"\x82", b"\xac"],
    [b"\xe2\x82", b"\xac"],
    [b"\xe2", b"\x82\xac"],
    [b"\xed", b"\xa0", b"\x80"],
    [b"\xe0", b"\x80"],
    [b"\xe2", b"\x82", b"A"],
    [b"\xf0\x90\x80", b"A"],
    [b"abc\xe2", b"\x82", b"\xacxyz"],
]:
    for strict, strategy in [(False, 0), (False, 1), (True, 0)]:
        add_decoder_run(main_lines, strict, strategy, chunks)

# Random malformed and mixed-valid cases with random chunk splits.
rng = random.Random(20261222)
random_data = []
for idx in range(24):
    length = rng.randrange(1, 22)
    raw = bytearray()
    for _ in range(length):
        pick = rng.randrange(100)
        if pick < 30:
            raw.append(rng.randrange(0x00, 0x80))
        elif pick < 55:
            raw.append(rng.randrange(0x80, 0xC0))
        elif pick < 75:
            raw.append(rng.randrange(0xC0, 0xF6))
        else:
            raw.append(rng.randrange(0x00, 0x100))
    random_data.append(bytes(raw))
for idx, data in enumerate(random_data):
    mode_idx = idx % 3
    strict = mode_idx == 2
    strategy = 0 if mode_idx == 0 else (1 if mode_idx == 1 else idx % 2)
    nparts = 1 + (idx % 4)
    if len(data) == 0:
        chunks = [b""]
    else:
        cuts = sorted(rng.sample(range(1, len(data)), min(nparts - 1, len(data) - 1)))
        chunks = []
        prev = 0
        for c in cuts:
            chunks.append(data[prev:c])
            prev = c
        chunks.append(data[prev:])
    add_decoder_run(main_lines, strict, strategy, chunks, emit_pending=False)

# Also run every random vector in strict mode with a deterministic 3-way split.
for idx, data in enumerate(random_data[:8]):
    chunks = []
    prev = 0
    for frac in (1, 2):
        cut = len(data) * frac // 3
        if prev <= cut <= len(data):
            chunks.append(data[prev:cut])
            prev = cut
    chunks.append(data[prev:])
    chunks = [c for c in chunks if c != b""] or [b""]
    add_decoder_run(main_lines, True, idx % 2, chunks, emit_pending=False)

# Encoder cases.
ENCODER_SEQS = [
    [],
    [ord("A"), ord("é"), ord("€"), ord("😀")],
    [0, 0x7F, 0x80, 0x7FF, 0x800, 0xFFFF, 0x10000, 0x10FFFF],
    [0xFFFD, 0x3000, 0xFF01, 0xFF5E],
    [0xD800],
    [0xDFFF],
    [0x110000],
    [0xFFFFFFFF],
    [ord("a"), 0xD800, ord("b")],
    [0xD83D, 0xDE00, ord("!")],
    [0x110000, 0xDFFF, 0x0000],
]
for seq in ENCODER_SEQS:
    add_encoder_run(main_lines, False, seq)
    add_encoder_run(main_lines, True, seq)

# Encoder reset/error/finish-after-failed lifecycle.
uid = next_id()
main_lines.append(BLOCK_MARK)
exp_start = len(EXPECTED.lines)
main_lines += [
    f"    (let el{uid} (call stream_encoder_new (const bool true)))",
    f"    (call println_bool (call stream_encoder_strict el{uid}))",
    f"    (call println_string (call hex_encode (call stream_encoder_push el{uid} (const u32 65))))",
    f"    (call println_string (call hex_encode (call stream_encoder_push el{uid} (const u32 55296))))",
    f"    (call println_string (call hex_encode (call stream_encoder_push el{uid} (const u32 66))))",
    f"    (call println_bool (call stream_encoder_failed el{uid}))",
    f"    (call println_string (call hex_encode (call stream_encoder_finish el{uid})))",
    f"    (call println_string (call hex_encode (call stream_encoder_push el{uid} (const u32 67))))",
    f"    (call println_bool (call stream_encoder_reset el{uid}))",
    f"    (call println_bool (call stream_encoder_has_error el{uid}))",
    f"    (call println_bool (call stream_encoder_strict el{uid}))",
    f"    (call println_string (call hex_encode (call stream_encoder_push el{uid} (const u32 233))))",
    f"    (call println_bool (call stream_encoder_finished el{uid}))",
    f"    (call stream_encoder_free el{uid})",
    f"    (call stream_encoder_free el{uid})",
    f"    (call println_bool (call stream_encoder_valid el{uid}))",
    f"    (call println_string (call hex_encode (call stream_encoder_push el{uid} (const u32 65))))",
    f"    (call println_u64 (call stream_encoder_bytes_out el{uid}))",
    f"    (call println_u64 (call stream_encoder_error_offset el{uid}))",
]
EXPECTED.add(True, "41", "", "", True, "", "", True, False, True, "c3a9",
             False, False, "", 0, U64_MAX)
BLOCK_META.append({"kind": "enc_life", "exp": (exp_start, len(EXPECTED.lines))})

# Decoder lifecycle: config getters, strict failure then reset, finish no-op.
uid = next_id()
main_lines.append(BLOCK_MARK)
exp_start = len(EXPECTED.lines)
main_lines += [
    f"    (let rd{uid} (call stream_decoder_new (const bool true) (const u32 1)))",
    f"    (call println_bool (call stream_decoder_strict rd{uid}))",
    f"    (call println_u32 (call stream_decoder_strategy rd{uid}))",
    f"    (call println_string (call hex_encode (call stream_decoder_feed rd{uid} (call hex_decode_or \"6f6bff\" \"\"))))",
    f"    (call println_bool (call stream_decoder_failed rd{uid}))",
    f"    (call println_u64 (call stream_decoder_error_offset rd{uid}))",
    f"    (call println_u64 (call stream_decoder_error_length rd{uid}))",
    f"    (call println_u32 (call stream_decoder_error_reason rd{uid}))",
    f"    (call println_bool (call stream_decoder_reset rd{uid}))",
    f"    (call println_bool (call stream_decoder_strict rd{uid}))",
    f"    (call println_u32 (call stream_decoder_strategy rd{uid}))",
    f"    (call println_bool (call stream_decoder_has_error rd{uid}))",
    f"    (call println_u64 (call stream_decoder_bytes_in rd{uid}))",
    f"    (call println_u64 (call stream_decoder_error_offset rd{uid}))",
    f"    (call println_bool (call stream_decoder_failed rd{uid}))",
    f"    (call println_bool (call stream_decoder_finished rd{uid}))",
    f"    (call println_bool (call stream_decoder_reset (const i64 0)))",
    f"    (call stream_decoder_free rd{uid})",
    f"    (let fd{uid} (call stream_decoder_new (const bool false) (const u32 0)))",
    f"    (call println_string (call hex_encode (call stream_decoder_feed fd{uid} \"A\")))",
    f"    (call println_string (call hex_encode (call stream_decoder_finish fd{uid})))",
    f"    (call println_bool (call stream_decoder_finished fd{uid}))",
    f"    (call println_string (call hex_encode (call stream_decoder_feed fd{uid} \"B\")))",
    f"    (call stream_decoder_free fd{uid})",
]
EXPECTED.add(
    True, 1, "6f6b", True, 2, 1, 1, True, True, 1, False, 0, U64_MAX,
    False, False, False, "41", "", True, "",
)
BLOCK_META.append({"kind": "dec_life", "exp": (exp_start, len(EXPECTED.lines))})

# Invalid / foreign / double-free handle safety.
uid = next_id()
main_lines.append(BLOCK_MARK)
exp_start = len(EXPECTED.lines)
main_lines += [
    "    (let bad0 (call stream_decoder_new (const bool false) (const u32 2)))",
    "    (call println_bool (eq bad0 (const i64 0)))",
    "    (call println_bool (call stream_decoder_valid (const i64 0)))",
    "    (call println_string (call hex_encode (call stream_decoder_feed (const i64 0) \"abc\")))",
    "    (call println_string (call hex_encode (call stream_decoder_finish (const i64 0))))",
    "    (call println_u64 (call stream_decoder_codepoints (const i64 0)))",
    "    (call println_u64 (call stream_decoder_error_offset (const i64 0)))",
    "    (call println_u32 (call stream_decoder_error_reason (const i64 0)))",
    "    (call stream_decoder_free (const i64 0))",
    "    (call stream_encoder_free (const i64 0))",
    "    (call println_string (call hex_encode (call stream_encoder_push (const i64 0) (const u32 65))))",
    "    (call println_u64 (call stream_encoder_error_offset (const i64 0)))",
    "    (let foreign (bytes.new (const u64 16)))",
    "    (let wf (bytes.set_len foreign (const u64 16)))",
    "    (call stream_decoder_free foreign)",
    "    (call stream_encoder_free foreign)",
    "    (call println_bool (bytes.is_live foreign))",
    "    (call println_bool (call stream_decoder_valid foreign))",
    "    (call println_string (call hex_encode (call stream_decoder_feed foreign \"x\")))",
    "    (let hi (call stream_decoder_new (const bool false) (const u32 0)))",
    "    (call stream_decoder_free hi)",
    "    (call stream_decoder_free hi)",
    "    (call println_bool (call stream_decoder_valid hi))",
    "    (call println_string (call hex_encode (call stream_decoder_feed hi \"abc\")))",
    "    (call println_string (call hex_encode (call stream_decoder_finish hi)))",
    "    (call println_u64 (call stream_decoder_bytes_in hi))",
    "    (let he (call stream_encoder_new (const bool false)))",
    "    (call stream_encoder_free he)",
    "    (call stream_encoder_free he)",
    "    (call println_bool (call stream_encoder_valid he))",
    "    (call println_u64 (call stream_encoder_codepoints_in he))",
    "    (bytes.free foreign)",
]
EXPECTED.add(
    True, False, "", "", 0, U64_MAX, 0, "", U64_MAX, True, False, "",
    False, "", "", 0, False, 0,
)
BLOCK_META.append({"kind": "handles", "exp": (exp_start, len(EXPECTED.lines))})

# Fullwidth / halfwidth cases.
FW_CP_SAMPLES = [
    0, 0x09, 0x1F, 0x20, 0x21, 0x2E, 0x30, 0x39, 0x41, 0x5A, 0x61, 0x7A,
    0x7B, 0x7E, 0x7F, 0x80, 0x3000, 0x3001, 0x4E00, 0xFF00, 0xFF01, 0xFF0F,
    0xFF10, 0xFF19, 0xFF21, 0xFF3A, 0xFF41, 0xFF5A, 0xFF5E, 0xFF5F,
    0xFF61, 0xFF71, 0xFF9F, 0xFFA0, 0xFFE0, 0xFFE6, 0xFFFD, 0xFFFF,
    0x10000, 0x10FFFF, 0x110000, 0xFFFFFFFF,
]
main_lines.append(BLOCK_MARK)
exp_start = len(EXPECTED.lines)
for cp in FW_CP_SAMPLES:
    main_lines.append(
        f"    (call println_u32 (call fullwidth_ascii_cp (const u32 {cp})))")
    EXPECTED.add(ref_fullwidth_cp(cp))
    main_lines.append(
        f"    (call println_u32 (call halfwidth_ascii_cp (const u32 {cp})))")
    EXPECTED.add(ref_halfwidth_cp(cp))
BLOCK_META.append({"kind": "fw_cp", "exp": (exp_start, len(EXPECTED.lines))})

FW_INPUTS = [
    b"",
    b"ASCII 0123456789 ABCXYZ abcxyz !\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~",
    bytes(range(0, 0x80)),
    "".join(chr(cp) for cp in range(0xFF00, 0x10000)).encode("utf-8"),
    "".join(chr(cp) for cp in range(0x3000, 0x3040)).encode("utf-8"),
    "混合 ＡＢＣ１２３！　日本語 😀 é ｱﾟ￠￦".encode("utf-8"),
    b"A\xff" + "é".encode() + b"\xe2\x82" + bytes(range(0x80, 0x90)),
]
rng_fw = random.Random(20261223)
for _ in range(30):
    length = rng_fw.randrange(0, 24)
    raw = bytearray()
    for _ in range(length):
        if rng_fw.randrange(3) == 0:
            raw.append(rng_fw.randrange(0, 256))
        else:
            cp = rng_fw.choice([
                rng_fw.randrange(0, 0x80),
                rng_fw.randrange(0xFF00, 0x10000),
                rng_fw.randrange(0, 0x110000),
            ])
            if 0xD800 <= cp <= 0xDFFF:
                cp = 0x20
            raw.extend(chr(cp).encode("utf-8"))
    FW_INPUTS.append(bytes(raw))

for data in FW_INPUTS:
    main_lines.append(BLOCK_MARK)
    exp_start = len(EXPECTED.lines)
    main_lines.append(
        f"    (let fw{next_id()} (call hex_decode_or \"{data.hex()}\" \"\"))")
    fwid = ID_COUNTER[0]
    main_lines.append(
        f"    (let fwo{fwid} (call to_fullwidth_ascii fw{fwid}))")
    main_lines.append(
        f"    (call println_string (call hex_encode fwo{fwid}))")
    main_lines.append(
        f"    (let fwh{fwid} (call to_halfwidth_ascii fw{fwid}))")
    main_lines.append(
        f"    (call println_string (call hex_encode fwh{fwid}))")
    main_lines.append(
        f"    (let fwr{fwid} (call to_halfwidth_ascii fwo{fwid}))")
    main_lines.append(
        f"    (call println_string (call hex_encode fwr{fwid}))")
    EXPECTED.add(
        ref_transform(data, ref_fullwidth_cp).hex(),
        ref_transform(data, ref_halfwidth_cp).hex(),
        ref_transform(ref_transform(data, ref_fullwidth_cp), ref_halfwidth_cp).hex(),
    )
    BLOCK_META.append({
        "kind": "fw", "exp": (exp_start, len(EXPECTED.lines)),
        "data": data, "index": len([m for m in BLOCK_META if m["kind"] == "fw"]),
    })

# Render correctness program.
DEC_NAMES = """stream_decoder_new stream_decoder_valid stream_decoder_free
stream_decoder_reset stream_decoder_strict stream_decoder_strategy
stream_decoder_finished stream_decoder_failed stream_decoder_has_error
stream_decoder_error_offset stream_decoder_error_length
stream_decoder_error_reason stream_decoder_bytes_in stream_decoder_bytes_out
stream_decoder_codepoints stream_decoder_invalid_bytes
stream_decoder_replacements stream_decoder_pending_bytes
stream_decoder_feed stream_decoder_finish
stream_encoder_new stream_encoder_valid stream_encoder_free
stream_encoder_reset stream_encoder_strict stream_encoder_finished
stream_encoder_failed stream_encoder_has_error stream_encoder_error_offset
stream_encoder_error_reason stream_encoder_codepoints_in
stream_encoder_codepoints_out stream_encoder_invalid_codepoints
stream_encoder_replacements stream_encoder_bytes_out stream_encoder_push
stream_encoder_finish fullwidth_ascii_cp halfwidth_ascii_cp
to_fullwidth_ascii to_halfwidth_ascii""".split()

blocks = []
cur_block = []
for line in main_lines:
    if line == BLOCK_MARK:
        if cur_block:
            blocks.append(cur_block)
            cur_block = []
    else:
        cur_block.append(line)
if cur_block:
    blocks.append(cur_block)
if len(blocks) != len(BLOCK_META):
    raise SystemExit(f"block/meta mismatch: {len(blocks)} vs {len(BLOCK_META)}")
BLOCKS = list(zip(blocks, BLOCK_META))
FULL_EXPECTED_LINES = list(EXPECTED.lines)


def render_program(selected, module_name):
    groups = []
    cur_group = []
    for blines, _meta in selected:
        if cur_group and len(cur_group) + len(blines) > 120:
            groups.append(cur_group)
            cur_group = []
        cur_group.extend(blines)
    if cur_group:
        groups.append(cur_group)
    group_defs = []
    for gi, glines in enumerate(groups):
        group_defs.append(
            f"  (fn run_group_{gi} (params) (ret unit) (effects io alloc)\n"
            + "\n".join(glines)
            + "\n    (return (const unit)))"
        )
    main_calls = "\n".join(
        f"    (call run_group_{gi})" for gi in range(len(groups))
    )
    return (
        f"(anl 1 (module {module_name})\n"
        f'  (import "{ROOT}/lib/std/utf8.anl" (only {" ".join(DEC_NAMES)}))\n'
        f'  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or))\n'
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))\n'
        f'  (import "{ROOT}/lib/std/io.anl" (only println_long println_u64 println_u32 println_bool))\n'
        .replace("println_long ", "")
        + emit_dec_stats_helper() + "\n" + emit_enc_stats_helper() + "\n"
        + "\n".join(group_defs) + "\n"
        + "  (fn main (params) (ret u32) (effects io alloc)\n"
        + main_calls
        + "\n    (return (const u32 0)))\n)\n"
    )


# Full native program uses every generated block.
src = TMP / "utf8_stream.anl"
src.write_text(render_program(BLOCKS, "utf8streamtest"))
expected_bytes = ("\n".join(FULL_EXPECTED_LINES) + "\n").encode("utf-8")


def normalize(stdout: bytes) -> bytes:
    if stdout.endswith(b"0\n"):
        stdout = stdout[:-2]
    return stdout


def compare_outputs(actual: bytes, expected: bytes, label: str, stderr: bytes):
    if actual != expected:
        print(f"{label} mismatch")
        if stderr:
            print(stderr.decode("utf-8", "replace"))
        alines = actual.splitlines()
        elines = expected.splitlines()
        for i, (a, e) in enumerate(zip(alines, elines)):
            if a != e:
                print(f"line {i + 1}: got {a!r} expected {e!r}")
                print("context got:", alines[max(0, i - 8):i + 3])
                print("context exp:", elines[max(0, i - 8):i + 3])
                break
        else:
            print(f"line count got {len(alines)} expected {len(elines)}")
        sys.exit(1)


# Interpreter subset: every mode across representative positive, negative,
# truncated, boundary-split, encoder, handle-safety and fullwidth cases.
INTERP_DEC = {
    b"", "héllo".encode(), "😀".encode(), b"\xff", b"\xe2\x82",
    b"\xe2\x82A", b"\xed\xa0\x80", b"\xff\xe2\x82",
}
INTERP_BBB = {
    "héllo".encode(), "😀".encode(), b"\xff", b"\xe2\x82",
    b"\xe2\x82A", b"\xed\xa0\x80", b"\xff\xe2\x82",
}
INTERP_EXPLICIT = {
    (b"\xf0", b"\x90", b"\x80", b"\x80"),
    (b"\xe2", b"\x82", b"A"),
    (b"\xed", b"\xa0", b"\x80"),
    (b"\xe2\x82", b"\xac"),
    (b"\xff", b"\xe2", b"\x82"),
}


def select_interp(meta):
    kind = meta["kind"]
    if kind == "dec":
        data = meta["data"]
        chunks = [bytes(c) for c in meta["chunks"]]
        strict = meta["strict"]
        strategy = meta["strategy"]
        whole = len(chunks) <= 1
        bbb = len(data) > 0 and len(chunks) == len(data) and \
            all(len(c) == 1 for c in chunks)
        if data == b"":
            return len(chunks) == 1 and not strict and strategy == 1
        if data == "héllo".encode():
            if whole and not strict and strategy == 1:
                return True
            if bbb and (strict or (not strict and strategy == 0)):
                return True
            return False
        if data == "😀".encode():
            return bbb and not strict and strategy == 1
        if data == b"\xe2\x82A":
            if whole:
                return True
            if chunks == [b"\xe2\x82", b"A"] and not strict and strategy == 1:
                return True
            if chunks == [b"\xe2", b"\x82", b"A"] and not strict and strategy == 1:
                return True
            return False
        if data == b"\xe2\x82":
            return whole
        if data == b"\xed\xa0\x80":
            return whole and (strict or strategy == 1)
        if data == b"\xf4\x90\x80\x80":
            return whole and not strict and strategy == 1
        if data == b"\xff\xe2\x82":
            return whole and (strict or strategy == 1)
        return False
    if kind == "enc":
        return True
    if kind in ("enc_life", "dec_life", "handles", "fw_cp"):
        return True
    if kind == "fw":
        return meta["index"] in {0, 1, 5, 6}
    return False


selected_interp = [bm for bm in BLOCKS if select_interp(bm[1])]
interp_expected_lines = []
for _blines, meta in selected_interp:
    a, b = meta["exp"]
    interp_expected_lines.extend(FULL_EXPECTED_LINES[a:b])
interp_src = TMP / "utf8_stream_interp.anl"
interp_src.write_text(render_program(selected_interp, "utf8streaminterptest"))
interp_expected = ("\n".join(interp_expected_lines) + "\n").encode("utf-8")

# Interpreter run.
ri = run_cmd([str(ANLANG), "run", str(interp_src)])
if ri.returncode != 0:
    print("interpreter failed")
    print(ri.stderr.decode("utf-8", "replace"))
    sys.exit(1)
compare_outputs(normalize(ri.stdout), interp_expected, "interpreter", ri.stderr)

# Native run (full vector set).
exe = TMP / "utf8_stream"
rb = run_cmd([str(ANLANG), "build", str(src), "-o", str(exe)])
if rb.returncode != 0:
    print("native build failed")
    print(rb.stderr.decode("utf-8", "replace"))
    sys.exit(1)
rn = run_cmd([str(exe)])
if rn.returncode != 0:
    print("native run failed")
    print(rn.stderr.decode("utf-8", "replace"))
    sys.exit(1)
compare_outputs(rn.stdout, expected_bytes, "native", rn.stderr)

# ---------------------------------------------------------------------------
# Native performance sanity
# ---------------------------------------------------------------------------
PERF_UNIT = "ASCII text — Ελληνικά 日本語 😀👨‍👩‍👧‍👦 Straße "
PERF_TEXT = (PERF_UNIT * 80).encode("utf-8")
PERF_SMALL = PERF_TEXT
PERF_LARGE = PERF_TEXT * 4
PERF_BIG = PERF_TEXT * 20
PERF_CP = len(PERF_TEXT.decode("utf-8"))

perf_src = TMP / "utf8_stream_perf.anl"
perf_src.write_text(
    f'''(anl 1 (module utf8streamperf)
  (import "{ROOT}/lib/std/utf8.anl" (only stream_decoder_new stream_decoder_feed stream_decoder_finish stream_decoder_free stream_decoder_codepoints stream_decoder_bytes_out stream_encoder_new stream_encoder_push stream_encoder_finish stream_encoder_free stream_encoder_bytes_out to_fullwidth_ascii to_halfwidth_ascii))
  (import "{ROOT}/lib/std/time.anl" (only monotonic_ns))
  (import "{ROOT}/lib/std/codec.anl" (only hex_decode_or))
  (import "{ROOT}/lib/std/string.anl" (only repeat))
  (import "{ROOT}/lib/std/io.anl" (only println_u64))

  (fn timed_decode
    (params (s string) (chunk u64) (iters u64)) (ret u64) (effects io alloc)
    (let t0 (call monotonic_ns))
    (let total (const u64 0))
    (let k (const u64 0))
    (while (lt k iters) (do
      (let h (call stream_decoder_new (const bool false) (const u32 1)))
      (let n (str.len s))
      (let pos (const u64 0))
      (let acc (const u64 0))
      (while (lt pos n) (do
        (let rem (sub n pos))
        (let take (select (gt rem chunk) chunk rem))
        (let piece (str.slice s pos take))
        (let out (call stream_decoder_feed h piece))
        (set acc (add acc (str.len out)))
        (set pos (add pos take))))
      (let tail (call stream_decoder_finish h))
      (set acc (add acc (str.len tail)))
      (set total (add total (add acc (mul (call stream_decoder_codepoints h) (const u64 1000000)))))
      (call stream_decoder_free h)
      (set k (add k (const u64 1)))))
    (let t1 (call monotonic_ns))
    (call println_u64 (sub t1 t0))
    (return total))

  (fn timed_encode
    (params (count u64) (iters u64)) (ret u64) (effects io alloc)
    (let t0 (call monotonic_ns))
    (let total (const u64 0))
    (let k (const u64 0))
    (while (lt k iters) (do
      (let h (call stream_encoder_new (const bool false)))
      (let i (const u64 0))
      (let acc (const u64 0))
      (while (lt i count) (do
        (let r (match (rem i (const u64 30000)) (ok rv) rv (err) (const u64 0)))
        (let cp (cast wrap u32 (add (const u64 19968) r)))
        (set acc (add acc (str.len (call stream_encoder_push h cp))))
        (set i (add i (const u64 1)))))
      (set total (add total (add acc (call stream_encoder_bytes_out h))))
      (call stream_encoder_free h)
      (set k (add k (const u64 1)))))
    (let t1 (call monotonic_ns))
    (call println_u64 (sub t1 t0))
    (return total))

  (fn timed_fullwidth
    (params (s string) (iters u64)) (ret u64) (effects io alloc)
    (let t0 (call monotonic_ns))
    (let total (const u64 0))
    (let k (const u64 0))
    (while (lt k iters) (do
      (let fw (call to_fullwidth_ascii s))
      (let hw (call to_halfwidth_ascii fw))
      (set total (add total (str.len hw)))
      (set k (add k (const u64 1)))))
    (let t1 (call monotonic_ns))
    (call println_u64 (sub t1 t0))
    (return total))

  (fn main (params) (ret u32) (effects io alloc)
    (let unit (call hex_decode_or "{PERF_UNIT.encode().hex()}" ""))
    (let small (call repeat unit (const u64 80)))
    (let large (call repeat unit (const u64 320)))
    (let big (call repeat unit (const u64 1600)))
    (let one (call repeat unit (const u64 2)))
    (let fwtext "AbCd0123456789!@#$%^&*()_+-=[]  ~")
    (let byte_chunks (call timed_decode one (const u64 1) (const u64 1)))
    (call println_u64 byte_chunks)
    (let d_small (call timed_decode small (const u64 7) (const u64 2)))
    (call println_u64 d_small)
    (let d_large (call timed_decode large (const u64 7) (const u64 2)))
    (call println_u64 d_large)
    (let d_big (call timed_decode big (const u64 4096) (const u64 1)))
    (call println_u64 d_big)
    (let e_small (call timed_encode (const u64 4000) (const u64 2)))
    (call println_u64 e_small)
    (let e_large (call timed_encode (const u64 16000) (const u64 2)))
    (call println_u64 e_large)
    (let fw_small (call timed_fullwidth fwtext (const u64 2000)))
    (call println_u64 fw_small)
    (let fw_large (call timed_fullwidth fwtext (const u64 8000)))
    (call println_u64 fw_large)
    (return (const u32 0)))
)
''')

perf_exe = TMP / "utf8_stream_perf"
rb = run_cmd([str(ANLANG), "build", str(perf_src), "-o", str(perf_exe)])
if rb.returncode != 0:
    print("perf build failed")
    print(rb.stderr.decode("utf-8", "replace"))
    sys.exit(1)
t_wall = time.monotonic()
rp = run_cmd([str(perf_exe)])
if rp.returncode != 0:
    print("perf run failed")
    print(rp.stderr.decode("utf-8", "replace"))
    sys.exit(1)
wall = time.monotonic() - t_wall
perf_lines = rp.stdout.decode().splitlines()
if len(perf_lines) != 16:
    print("unexpected perf output:", rp.stdout.decode())
    sys.exit(1)
pairs = [(int(perf_lines[i]), int(perf_lines[i + 1])) for i in range(0, 16, 2)]
(dec_one_ns, byte_chunks), (dec_small_ns, dec_small_chk), \
    (dec_large_ns, dec_large_chk), (dec_big_ns, dec_big_chk), \
    (enc_small_ns, enc_small_chk), (enc_large_ns, enc_large_chk), \
    (fw_small_ns, fw_small_chk), (fw_large_ns, fw_large_chk) = pairs
one_bytes = (PERF_UNIT * 2).encode("utf-8")
one_cp = len(PERF_UNIT * 2)
assert byte_chunks == len(one_bytes) + one_cp * 1_000_000, byte_chunks
assert dec_small_chk == 2 * (len(PERF_SMALL) + PERF_CP * 1_000_000)
assert dec_large_chk == 2 * (len(PERF_LARGE) + PERF_CP * 4 * 1_000_000)
assert dec_big_chk == len(PERF_BIG) + PERF_CP * 20 * 1_000_000
assert enc_small_chk == 2 * 2 * 3 * 4000, enc_small_chk
assert enc_large_chk == 2 * 2 * 3 * 16000, enc_large_chk
fwtext = b"AbCd0123456789!@#$%^&*()_+-=[]  ~"
assert fw_small_chk == 2000 * len(fwtext)
assert fw_large_chk == 8000 * len(fwtext)
if dec_big_ns >= 3_000_000_000:
    print(f"stream decode too slow: {dec_big_ns} ns for {len(PERF_BIG)} bytes")
    sys.exit(1)
if dec_large_ns > dec_small_ns * 12 + 5_000_000:
    print(f"stream decode not linear: small={dec_small_ns} large={dec_large_ns}")
    sys.exit(1)
if enc_large_ns > enc_small_ns * 12 + 5_000_000:
    print(f"stream encode not linear: small={enc_small_ns} large={enc_large_ns}")
    sys.exit(1)
if fw_large_ns > fw_small_ns * 12 + 5_000_000:
    print(f"fullwidth mapping not linear: small={fw_small_ns} large={fw_large_ns}")
    sys.exit(1)
print(
    f"performance sanity ok: decode {len(PERF_BIG)}B in {dec_big_ns} ns, "
    f"chunk7 {dec_small_ns}->{dec_large_ns} ns, encode {enc_small_ns}->{enc_large_ns} ns, "
    f"fullwidth {fw_small_ns}->{fw_large_ns} ns, wall {wall:.3f} s"
)
print("UTF8_STREAM_SMOKE_OK")
