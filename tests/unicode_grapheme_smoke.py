#!/usr/bin/env python3
"""Verify std.utf8 extended grapheme clusters (UAX #29) and NFC/NFD normalization.

Grapheme expected results come from the vendored Unicode 16.0.0 UCD files
(GraphemeBreakProperty, emoji-data, DerivedCoreProperties InCB and the official
GraphemeBreakTest), with a Python reference implementation of UAX #29 that is
itself checked against every official test case.  Normalization expected
results are computed from the vendored Unicode 16.0.0
UnicodeData/CompositionExclusions files with a standalone NFC/NFD reference
implementation, so the gate is independent of the host Python
`unicodedata` version (Python 3.12 ships UCD 15.0, Python 3.14 ships 16.0),
including preservation semantics for malformed UTF-8 bytes.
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

UCD_DIR = ROOT / "anlang" / "scripts" / "ucd"
UCD_VERSION = "16.0.0"

# Unicode normalization and decomposition references are derived from the
# vendored Unicode 16.0.0 UnicodeData/CompositionExclusions files rather than
# the host Python `unicodedata` module, whose bundled Unicode version differs
# between supported Python releases (3.12 ships UCD 15.0, 3.14 ships UCD
# 16.0).  This keeps the expected vectors identical on both.
UCD_CCC = bytearray(0x110000)
UCD_DECOMP = {}
_ud_lines = (UCD_DIR / f"UnicodeData-{UCD_VERSION}.txt").read_text(
    encoding="utf-8").splitlines()
_i = 0
while _i < len(_ud_lines):
    _f = _ud_lines[_i].split(";")
    _cp = int(_f[0], 16)
    _name = _f[1]
    _ccc = int(_f[3])
    _dec = _f[5]
    if _name.endswith(", First>"):
        _f2 = _ud_lines[_i + 1].split(";")
        _end = int(_f2[0], 16)
        if _ccc:
            UCD_CCC[_cp:_end + 1] = bytes([_ccc]) * (_end - _cp + 1)
        _i += 2
        continue
    if _ccc:
        UCD_CCC[_cp] = _ccc
    if _dec and not _dec.startswith("<"):
        UCD_DECOMP[_cp] = tuple(int(x, 16) for x in _dec.split())
    _i += 1
assert len(UCD_DECOMP) == 2081, len(UCD_DECOMP)
assert sum(1 for v in UCD_CCC if v) == 934

_COMP_EXCLUSIONS = set()
for _line in (UCD_DIR / f"CompositionExclusions-{UCD_VERSION}.txt").read_text(
        encoding="utf-8").splitlines():
    _line = _line.split("#", 1)[0].strip()
    if not _line:
        continue
    if ".." in _line:
        _a, _b = _line.split("..")
        _COMP_EXCLUSIONS.update(range(int(_a, 16), int(_b, 16) + 1))
    else:
        _COMP_EXCLUSIONS.add(int(_line, 16))
# Full composition exclusions also exclude non-starter decompositions
# (UCD CompositionExclusions section 4); build the composition table directly
# with the starter rule instead of calling host unicodedata.normalize().
UCD_COMPOSE = {}
for _cp, _parts in UCD_DECOMP.items():
    if len(_parts) == 2 and _cp not in _COMP_EXCLUSIONS and UCD_CCC[_parts[0]] == 0:
        UCD_COMPOSE[_parts] = _cp

_SBASE = 0xAC00
_LBASE = 0x1100
_VBASE = 0x1161
_TBASE = 0x11A7
_LCOUNT = 19
_VCOUNT = 21
_TCOUNT = 28
_NCOUNT = _VCOUNT * _TCOUNT
_SCOUNT = _LCOUNT * _NCOUNT

_DECOMP_CACHE = {}


def _ucd_decompose_cp(cp):
    cached = _DECOMP_CACHE.get(cp)
    if cached is not None:
        return cached
    if _SBASE <= cp < _SBASE + _SCOUNT:
        idx = cp - _SBASE
        lpart = _LBASE + idx // _NCOUNT
        vpart = _VBASE + (idx % _NCOUNT) // _TCOUNT
        tpart = _TBASE + idx % _TCOUNT
        out = [lpart, vpart] if tpart == _TBASE else [lpart, vpart, tpart]
    else:
        parts = UCD_DECOMP.get(cp)
        if not parts:
            out = [cp]
        else:
            out = []
            for p in parts:
                out.extend(_ucd_decompose_cp(p))
    _DECOMP_CACHE[cp] = tuple(out)
    return _DECOMP_CACHE[cp]


def _ucd_nfd_cps(cps):
    seq = []
    for cp in cps:
        seq.extend(_ucd_decompose_cp(cp))
    for i in range(1, len(seq)):
        cc = UCD_CCC[seq[i]]
        if cc == 0:
            continue
        j = i
        while j > 0 and UCD_CCC[seq[j - 1]] > cc:
            seq[j], seq[j - 1] = seq[j - 1], seq[j]
            j -= 1
    return seq


def _ucd_compose_pair(a, b):
    if _LBASE <= a < _LBASE + _LCOUNT and _VBASE <= b < _VBASE + _VCOUNT:
        return _SBASE + ((a - _LBASE) * _VCOUNT + (b - _VBASE)) * _TCOUNT
    if (_SBASE <= a < _SBASE + _SCOUNT and (a - _SBASE) % _TCOUNT == 0
            and _TBASE < b < _TBASE + _TCOUNT):
        return a + (b - _TBASE)
    return UCD_COMPOSE.get((a, b))


def _ucd_nfc_cps(cps):
    seq = _ucd_nfd_cps(cps)
    if not seq:
        return []
    out = [seq[0]]
    starter_idx = 0 if UCD_CCC[seq[0]] == 0 else -1
    last_cc = 0 if starter_idx == 0 else UCD_CCC[seq[0]]
    for ch in seq[1:]:
        cc = UCD_CCC[ch]
        if starter_idx >= 0 and (last_cc == 0 or last_cc < cc):
            comp = _ucd_compose_pair(out[starter_idx], ch)
            if comp is not None:
                out[starter_idx] = comp
                continue
        out.append(ch)
        if cc == 0:
            starter_idx = len(out) - 1
            last_cc = 0
        else:
            last_cc = cc
    return out

GCB = bytearray(0x110000)
INCB = bytearray(0x110000)
EP = bytearray(0x110000)

GCB_NAMES = {
    "Other": 0, "CR": 1, "LF": 2, "Control": 3, "Extend": 4, "ZWJ": 5,
    "Regional_Indicator": 6, "Prepend": 7, "SpacingMark": 8, "L": 9,
    "V": 10, "T": 11, "LV": 12, "LVT": 13,
}
INCB_NAMES = {"None": 0, "Linker": 1, "Consonant": 2, "Extend": 3}


def parse_ucd_ranges(path, predicate=None):
    entries = []
    for line in open(path, encoding="utf-8"):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = [part.strip() for part in line.split(";")]
        if len(parts) < 2:
            continue
        if predicate is not None and not predicate(parts):
            continue
        rng = parts[0]
        if ".." in rng:
            lo_s, hi_s = rng.split("..")
            lo, hi = int(lo_s, 16), int(hi_s, 16)
        else:
            lo = hi = int(rng, 16)
        entries.append((lo, hi, parts[1:]))
    return entries


for lo, hi, rest in parse_ucd_ranges(
    UCD_DIR / f"GraphemeBreakProperty-{UCD_VERSION}.txt"
):
    val = GCB_NAMES[rest[0]]
    GCB[lo:hi + 1] = bytes([val]) * (hi - lo + 1)
for lo, hi, rest in parse_ucd_ranges(
    UCD_DIR / f"emoji-data-{UCD_VERSION}.txt",
    lambda p: len(p) > 1 and p[1] == "Extended_Pictographic",
):
    EP[lo:hi + 1] = b"\x01" * (hi - lo + 1)
for lo, hi, rest in parse_ucd_ranges(
    UCD_DIR / f"DerivedCoreProperties-InCB-{UCD_VERSION}.txt",
    lambda p: len(p) > 2 and p[1] == "InCB",
):
    val = INCB_NAMES[rest[1]]
    INCB[lo:hi + 1] = bytes([val]) * (hi - lo + 1)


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
        cp = ((b & 0x07) << 18) | ((b1 & 0x3F) << 12) | ((b2 & 0x3F) << 6) | (b3 & 0x3F)
        if cp < 0x10000 or cp > 0x10FFFF:
            return None
        return cp, 4
    return None


def decode_tokens(data):
    """Split bytes into (cp_or_None, byte_start, byte_end) tokens.

    Malformed bytes become single-byte tokens with cp None and are treated as
    GCB Control in the reference segmenter and as starters in normalization.
    """
    toks = []
    i = 0
    n = len(data)
    while i < n:
        dec = decode_strict(data, i)
        if dec is None:
            toks.append((None, i, i + 1))
            i += 1
        else:
            cp, width = dec
            toks.append((cp, i, i + width))
            i += width
    return toks


def segment_tokens(tokens):
    n = len(tokens)
    if n == 0:
        return []
    g = []
    ic = []
    e = []
    for cp, _, _ in tokens:
        if cp is None:
            g.append(3)
            ic.append(0)
            e.append(0)
        else:
            g.append(GCB[cp])
            ic.append(INCB[cp])
            e.append(EP[cp])

    bounds = [0]
    ri = 1 if g[0] == 6 else 0
    eps = 1 if e[0] else 0
    ina = ic[0] == 2
    inl = False
    for i in range(1, n):
        pg = g[i - 1]
        cg = g[i]
        ci = ic[i]
        ce = e[i]
        if pg == 1 and cg == 2:
            brk = False
        elif pg in (1, 2, 3):
            brk = True
        elif cg in (1, 2, 3):
            brk = True
        elif cg in (4, 5):
            brk = False
        elif cg == 8:
            brk = False
        elif pg == 7:
            brk = False
        elif ci == 2 and ina and inl:
            brk = False
        elif eps == 2 and ce:
            brk = False
        elif pg == 6 and cg == 6 and ri % 2 == 1:
            brk = False
        elif pg == 9 and cg in (9, 10, 12, 13):
            brk = False
        elif pg in (10, 12) and cg in (10, 11):
            brk = False
        elif pg in (11, 13) and cg == 11:
            brk = False
        else:
            brk = True
        if brk:
            bounds.append(i)
            ri = 1 if cg == 6 else 0
            eps = 1 if ce else 0
            ina = ci == 2
            inl = False
        else:
            if cg == 6:
                ri += 1
            else:
                ri = 0
            if cg == 4:
                if eps != 1:
                    eps = 0
            elif cg == 5:
                eps = 2 if eps == 1 else 0
            elif ce:
                eps = 1
            else:
                eps = 0
            if ci == 2:
                ina = True
                inl = False
            elif ci == 1:
                if ina:
                    inl = True
                else:
                    ina = False
                    inl = False
            elif ci == 3:
                if not ina:
                    inl = False
            else:
                ina = False
                inl = False
    bounds.append(n)
    return list(zip(bounds, bounds[1:]))


def ref_clusters(data):
    toks = decode_tokens(data)
    if not toks:
        return []
    out = []
    for a, b in segment_tokens(toks):
        out.append(data[toks[a][1]:toks[b - 1][2]])
    return out


def _ucd_normalize_run(run, form):
    cps = [ord(ch) for ch in run]
    out = _ucd_nfd_cps(cps) if form == "NFD" else _ucd_nfc_cps(cps)
    return "".join(chr(c) for c in out)


def ref_norm_bytes(data, form):
    """Normalize maximal valid UTF-8 runs; malformed bytes are preserved."""
    out = bytearray()
    n = len(data)
    i = 0
    run_start = 0
    while i < n:
        dec = decode_strict(data, i)
        if dec is None:
            if i > run_start:
                run = data[run_start:i].decode("utf-8")
                out.extend(_ucd_normalize_run(run, form).encode("utf-8"))
            out.append(data[i])
            i += 1
            run_start = i
        else:
            _, width = dec
            i += width
    if i > run_start:
        run = data[run_start:i].decode("utf-8")
        out.extend(_ucd_normalize_run(run, form).encode("utf-8"))
    return bytes(out)


def canonical_decomposition(cp):
    parts = UCD_DECOMP.get(cp)
    return list(parts) if parts is not None else None


# Parse official GraphemeBreakTest and verify the Python reference against it.
def parse_grapheme_break_test(path):
    cases = []
    for line in open(path, encoding="utf-8"):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        toks = line.split()
        assert toks[0] == "÷", toks
        cps = []
        marks = []
        i = 1
        while i < len(toks):
            cps.append(int(toks[i], 16))
            i += 1
            marks.append(toks[i])
            i += 1
        clusters = []
        cur = []
        for cp, mark in zip(cps, marks):
            cur.append(cp)
            if mark == "÷":
                clusters.append("".join(chr(c) for c in cur).encode("utf-8"))
                cur = []
        assert not cur
        data = b"".join(clusters)
        cases.append((data, clusters))
    return cases


OFFICIAL_CASES = parse_grapheme_break_test(
    UCD_DIR / f"GraphemeBreakTest-{UCD_VERSION}.txt"
)
assert len(OFFICIAL_CASES) == 1093, len(OFFICIAL_CASES)
for _data, _clusters in OFFICIAL_CASES:
    assert ref_clusters(_data) == _clusters

FIXED_GRAPHEME = [
    b"",
    b"a",
    b"abc",
    b"Hello, World! 123",
    b"\r\n",
    b"\n\r",
    b"\r",
    b"\n",
    b"a\r\nb",
    b"\r\r\n\n",
    b"\x00",
    "é".encode(),
    "é".encode(),
    "ä̧".encode(),
    "ä̧́".encode(),
    "x⃝".encode(),
    "कि".encode(),
    "कष".encode(),
    "क्ष".encode(),
    "क्‍ष".encode(),
    "؀abc".encode(),
    "각".encode(),
    "가".encode(),
    "각".encode(),
    "각가".encode(),
    "한글".encode(),
    "👨‍👩‍👧‍👦".encode(),
    "👍🏽".encode(),
    "👩🏽‍⚕️".encode(),
    "🏳️‍🌈".encode(),
    "🇨🇳".encode(),
    "🇨🇳🇺🇸".encode(),
    "🇦🇧🇨🇩🇪".encode(),
    "🇦🇧🇨".encode(),
    "1️⃣".encode(),
    "❤️".encode(),
    "👨́‍👩".encode(),
    "😀😃😄".encode(),
    "🇦́🇧".encode(),
    "a‍b".encode(),
    "Hello, 世界! 👨‍👩‍👧‍👦 🇨🇳 é CRLF\r\nDone".encode(),
    # Malformed UTF-8 bytes become isolated single-byte clusters.
    b"a\xffb",
    b"\xff",
    b"\xc3\x28",
    b"\xe2\x82",
    b"\xed\xa0\x80",
    b"\xf4\x90\x80\x80",
    b"\x80ABC",
    b"\xff" + "́".encode(),
    "é".encode() + b"\xff",
]
# Sanity check key grapheme expectations (emoji ZWJ, flags, skin tones, CRLF).
assert len(ref_clusters("👨‍👩‍👧‍👦".encode())) == 1
assert len(ref_clusters("👍🏽".encode())) == 1
assert len(ref_clusters("🇨🇳".encode())) == 1
assert len(ref_clusters("🇨🇳🇺🇸".encode())) == 2
assert len(ref_clusters("🇦🇧🇨🇩🇪".encode())) == 3
assert len(ref_clusters(b"a\r\nb")) == 3
assert len(ref_clusters("é".encode())) == 1
assert len(ref_clusters("क्ष".encode())) == 1
assert len(ref_clusters(b"a\xffb")) == 3

EDGE_GRAPHEME = [
    b"",
    b"abc",
    "éx".encode(),
    "👨‍👩‍👧‍👦a🇨🇳🇺🇸".encode(),
    b"a\r\nb",
    b"a\xffb",
]

# Normalization fixed vectors: composed/decomposed scripts, combining order and
# blocking, composition exclusions, Hangul, compatibility ideographs,
# supplementary canonical decompositions, and malformed UTF-8 preservation.
DECOMP_CPS = [
    cp for cp in range(0x110000)
    if not (0xAC00 <= cp <= 0xD7A3) and canonical_decomposition(cp) is not None
]
assert len(DECOMP_CPS) == 2081
SUPP_DECOMP_CPS = [cp for cp in DECOMP_CPS if cp > 0xFFFF]
assert SUPP_DECOMP_CPS

NORM_FIXED = [
    b"",
    b"ASCII text 123!",
    "café".encode(),
    "café".encode(),
    "Café naïve résumé".encode(),
    "ȩ́".encode(),
    "ȩ́".encode(),
    "ä́".encode(),
    "Ấ".encode(),
    "ṩ".encode(),
    "ṩ".encode(),
    "ᾂ".encode(),
    "Å".encode(),
    "Ω".encode(),
    "̀".encode(),
    "́".encode(),
    "क़".encode(),
    "ড়".encode(),
    "ཱི".encode(),
    "ά".encode(),
    "ά".encode(),
    "ΐ".encode(),
    "ϊ".encode(),
    "ῒ".encode(),
    "й".encode(),
    "й".encode(),
    "ё".encode(),
    "가".encode(),
    "가".encode(),
    "각".encode(),
    "각".encode(),
    "각".encode(),
    "한국어".encode(),
    "豈".encode(),
    "⾀0".encode(),
    "👍️".encode(),
    "e️́".encode(),
    "́̈́".encode(),
    "가́".encode(),
    ("a" + "̴̧̣̀́̈́̈ͅ").encode(),
    "".join(chr(cp) for cp in SUPP_DECOMP_CPS[:12]).encode(),
    b"a\xffe\xcc\x81",
    b"\xff",
    b"e\xcc\x81\xc3",
    b"\xc3\x28",
    b"\x80ABC",
    b"\xf0\x9f\x98\x80\x80",
    b"a\x00e\xcc\x81",
]

# Concatenated canonical-decomposition and Hangul coverage vectors (native
# only): one normalization pair exercises every canonical decomposition source
# and every Hangul syllable.
NORM_BULK = [
    "|".join(chr(cp) for cp in DECOMP_CPS).encode("utf-8"),
    "".join(chr(cp) for cp in range(0xAC00, 0xD7A4)).encode("utf-8"),
]

rng = random.Random(20261221)
CCC_CPS = [cp for cp in range(0x110000) if UCD_CCC[cp] != 0]
assert len(CCC_CPS) == 934
NORM_POOL = (
    [0x41, 0x61, 0x62, 0x45, 0x65, 0x73, 0x20, 0x30, 0x7c, 0x0a]
    + DECOMP_CPS
    + CCC_CPS
    + [0x1100, 0x1101, 0x1112, 0x1161, 0x1162, 0x1175, 0x11A8, 0x11A9, 0x11C2]
    + [0xAC00, 0xAC01, 0xD7A3]
)
NORM_RANDOM = []
for _ in range(160):
    length = rng.randint(1, 8)
    cps = [rng.choice(NORM_POOL) for _ in range(length)]
    NORM_RANDOM.append("".join(chr(cp) for cp in cps).encode("utf-8"))
for _ in range(90):
    base = chr(rng.choice([0x41, 0x61, 0x45, 0x65, 0x391, 0x3B1, 0x413, 0x438, 0x1100, 0xAC00]))
    marks = "".join(chr(rng.choice(CCC_CPS)) for _ in range(rng.randint(1, 4)))
    NORM_RANDOM.append((base + marks).encode("utf-8"))
for _ in range(24):
    data = bytearray()
    for _ in range(rng.randint(1, 10)):
        choice = rng.randrange(5)
        if choice == 0:
            data.append(rng.choice([0x80, 0xBF, 0xC0, 0xC1, 0xF5, 0xFF]))
        elif choice == 1:
            data.extend(rng.choice([b"\xc3\x28", b"\xe2\x82", b"\xed\xa0\x80"]))
        else:
            cp = rng.choice(NORM_POOL)
            data.extend(chr(cp).encode("utf-8"))
    NORM_RANDOM.append(bytes(data))


def render_program(grapheme_vecs, norm_vecs, edge_vecs, bulk_vecs, mod_name):
    lines = [
        f'(anl 1 (module {mod_name})',
        f'  (import "{ROOT}/lib/std/utf8.anl" (only grapheme_count grapheme_next grapheme_at grapheme_slice reverse_graphemes normalize_nfc normalize_nfd is_normalized_nfc is_normalized_nfd))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_bool println_u64))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
        f'  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or))',
        '''  (fn emit_one
    (params (s string)) (ret unit) (effects io alloc)
    (let c (call grapheme_count s))
    (call println_u64 c)
    (let i (const u64 0))
    (while (lt i c) (do
      (call println_string (call hex_encode (call grapheme_at s i)))
      (set i (add i (const u64 1)))))
    (call println_string (call hex_encode (call reverse_graphemes s)))
    (return (const unit)))''',
        '''  (fn emit_edges
    (params (s string)) (ret unit) (effects io alloc)
    (let c (call grapheme_count s))
    (call println_u64 c)
    (call println_u64 (call grapheme_next s (str.len s)))
    (call println_u64 (call grapheme_next s (const u64 0)))
    (call println_string (call hex_encode (call grapheme_at s c)))
    (call println_string (call hex_encode (call grapheme_at s (const u64 999))))
    (call println_string (call hex_encode (call grapheme_slice s (const u64 0) (const u64 0))))
    (call println_string (call hex_encode (call grapheme_slice s (const u64 0) (const u64 1))))
    (call println_string (call hex_encode (call grapheme_slice s (const u64 0) (const u64 2))))
    (call println_string (call hex_encode (call grapheme_slice s (const u64 0) (const u64 100))))
    (call println_string (call hex_encode (call grapheme_slice s (const u64 1) (const u64 0))))
    (call println_string (call hex_encode (call grapheme_slice s (const u64 1) (const u64 1))))
    (call println_string (call hex_encode (call grapheme_slice s (const u64 1) (const u64 2))))
    (call println_string (call hex_encode (call grapheme_slice s (const u64 1) (const u64 100))))
    (call println_string (call hex_encode (call grapheme_slice s (const u64 2) (const u64 1))))
    (call println_string (call hex_encode (call grapheme_slice s (const u64 2) (const u64 100))))
    (call println_string (call hex_encode (call grapheme_slice s (const u64 100) (const u64 1))))
    (return (const unit)))''',
        '''  (fn emit_norm
    (params (s string)) (ret unit) (effects io alloc)
    (let nfc (call normalize_nfc s))
    (let nfd (call normalize_nfd s))
    (call println_string (call hex_encode nfc))
    (call println_string (call hex_encode nfd))
    (call println_bool (call is_normalized_nfc s))
    (call println_bool (call is_normalized_nfd s))
    (call println_bool (call is_normalized_nfc nfc))
    (call println_bool (call is_normalized_nfd nfd))
    (call println_bool (str.eq (call normalize_nfc nfd) nfc))
    (call println_bool (str.eq (call normalize_nfd nfc) nfd))
    (return (const unit)))''',
    ]
    group_names = []

    def emit_calls(fn_name, vecs):
        for gi in range(0, len(vecs), 24):
            chunk = vecs[gi:gi + 24]
            gname = f"{fn_name}{gi // 24}"
            group_names.append(gname)
            lines.append(f"  (fn {gname} (params) (ret unit) (effects io alloc)")
            for data in chunk:
                lines.append(
                    f'    (call {fn_name} (call hex_decode_or "{data.hex()}" ""))'
                )
            lines.append("    (return (const unit)))")

    emit_calls("emit_one", grapheme_vecs)
    emit_calls("emit_edges", edge_vecs)
    emit_calls("emit_norm", norm_vecs + bulk_vecs)
    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for gname in group_names:
        lines.append(f"    (call {gname})")
    lines.append("    (return (const u32 0)))")
    lines.append(")")
    return "\n".join(lines) + "\n"


def expected_one(data):
    clusters = ref_clusters(data)
    lines = [str(len(clusters)).encode()]
    for cl in clusters:
        lines.append(cl.hex().encode())
    rev = b"".join(reversed(clusters))
    lines.append(rev.hex().encode())
    return b"\n".join(lines) + b"\n"


def expected_edges(data):
    clusters = ref_clusters(data)
    n = len(data)
    next0 = 0 if not clusters else len(clusters[0])
    lines = [
        str(len(clusters)).encode(),
        str(n).encode(),
        str(next0).encode(),
        b"",
        b"",
    ]

    def sl(start, count):
        if start >= len(clusters):
            return b""
        return b"".join(clusters[start:start + count])

    for start, count in [
        (0, 0), (0, 1), (0, 2), (0, 100), (1, 0), (1, 1),
        (1, 2), (1, 100), (2, 1), (2, 100), (100, 1),
    ]:
        lines.append(sl(start, count).hex().encode())
    return b"\n".join(lines) + b"\n"


def expected_norm(data):
    nfc = ref_norm_bytes(data, "NFC")
    nfd = ref_norm_bytes(data, "NFD")
    lines = [nfc.hex().encode(), nfd.hex().encode()]
    for val in (
        nfc == data,
        nfd == data,
        ref_norm_bytes(nfc, "NFC") == nfc,
        ref_norm_bytes(nfd, "NFD") == nfd,
        ref_norm_bytes(nfd, "NFC") == nfc,
        ref_norm_bytes(nfc, "NFD") == nfd,
    ):
        lines.append(b"true" if val else b"false")
    return b"\n".join(lines) + b"\n"


def run_cmd(cmd, timeout=240):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout)


tmp = Path(tempfile.mkdtemp(prefix="unicode-grapheme-"))

# Interpreter: representative subsets in chunks to stay under the step limit
# and keep interpreter runtime bounded; native runs the full vector set.
INTERP_GRAPHEME = [
    b"",
    b"\r\n",
    "é".encode(),
    "क्ष".encode(),
    "각".encode(),
    "👨‍👩‍👧‍👦".encode(),
    "👍🏽".encode(),
    "🇦🇧🇨🇩🇪".encode(),
    b"a\xffb",
] + [data for data, _ in OFFICIAL_CASES[:4]]
INTERP_EDGE = ["👨‍👩‍👧‍👦".encode(), b"a\xffb"]
INTERP_NORM = [
    "café".encode(),
    "각".encode(),
    "Ấ".encode(),
    b"a\xffe\xcc\x81",
]

interp_chunks = []
for i in range(0, len(INTERP_GRAPHEME), 4):
    interp_chunks.append((INTERP_GRAPHEME[i:i + 4], [], [], []))
for i in range(0, len(INTERP_EDGE), 1):
    interp_chunks.append(([], [], INTERP_EDGE[i:i + 1], []))
for i in range(0, len(INTERP_NORM), 1):
    interp_chunks.append(([], INTERP_NORM[i:i + 1], [], []))

for idx, (gv, nv, ev, bv) in enumerate(interp_chunks):
    chunk_src = tmp / f"grapheme_interp_{idx}.anl"
    chunk_src.write_text(render_program(gv, nv, ev, bv, f"unicodegraptest{idx}"))
    chunk_expected = b"".join(expected_one(d) for d in gv)
    chunk_expected += b"".join(expected_edges(d) for d in ev)
    chunk_expected += b"".join(expected_norm(d) for d in nv)
    ri = run_cmd([str(ANLANG), "run", str(chunk_src)])
    if ri.returncode != 0:
        print(f"interpreter chunk {idx} failed")
        print(ri.stderr.decode())
        sys.exit(1)
    out = ri.stdout
    if out == chunk_expected + b"0\n":
        out = chunk_expected
    if out != chunk_expected:
        print(f"interpreter chunk {idx} mismatch")
        gl = out.splitlines()
        el = chunk_expected.splitlines()
        for i, (a, b) in enumerate(zip(gl, el)):
            if a != b:
                print("line", i, "got:", a, "expected:", b)
                break
        else:
            print("line count got", len(gl), "expected", len(el))
        sys.exit(1)

# Native: full grapheme + normalization vector set in one binary.
ALL_GRAPHEME = FIXED_GRAPHEME + [data for data, _ in OFFICIAL_CASES]
ALL_NORM = NORM_FIXED + NORM_RANDOM
src = tmp / "grapheme.anl"
src.write_text(render_program(ALL_GRAPHEME, ALL_NORM, EDGE_GRAPHEME,
                              NORM_BULK, "unicodegraptest"))
expected = b"".join(expected_one(d) for d in ALL_GRAPHEME)
expected += b"".join(expected_edges(d) for d in EDGE_GRAPHEME)
expected += b"".join(expected_norm(d) for d in ALL_NORM + NORM_BULK)
exe = tmp / "grapheme"
rb = run_cmd([str(ANLANG), "build", str(src), "-o", str(exe)])
if rb.returncode != 0:
    print("native build failed")
    print(rb.stderr.decode())
    sys.exit(1)
rn = run_cmd([str(exe)])
if rn.returncode != 0 or rn.stdout != expected:
    print("native mismatch")
    print("stderr:", rn.stderr.decode())
    gl = rn.stdout.splitlines()
    el = expected.splitlines()
    for i, (a, b) in enumerate(zip(gl, el)):
        if a != b:
            print("line", i, "got:", a, "expected:", b)
            break
    else:
        print("line count got", len(gl), "expected", len(el))
    sys.exit(1)

# Performance sanity (native): grapheme counting and normalization are linear
# in input size; no per-character rescans of the table or previous clusters.
PERF_TEXT = "Straße é 世界 👨‍👩‍👧‍👦 🇨🇳 👍🏽 각\r\n"
PERF_NORM = "éäîõü Âa̧ṩ"
perf_src = tmp / "perf.anl"
perf_src.write_text(
    f'''(anl 1 (module unicodegraperf)
  (import "{ROOT}/lib/std/utf8.anl" (only grapheme_count normalize_nfc normalize_nfd))
  (import "{ROOT}/lib/std/string.anl" (only repeat))
  (import "{ROOT}/lib/std/codec.anl" (only hex_decode_or))
  (import "{ROOT}/lib/std/io.anl" (only println_u64))
  (import "{ROOT}/lib/std/time.anl" (only monotonic_ns))
  (fn timed_count
    (params (s string) (iters u64)) (ret u64) (effects io alloc)
    (let t0 (call monotonic_ns))
    (let acc (const u64 0))
    (let k (const u64 0))
    (while (lt k iters) (do
      (set acc (add acc (call grapheme_count s)))
      (set k (add k (const u64 1)))))
    (let t1 (call monotonic_ns))
    (call println_u64 (sub t1 t0))
    (return acc))
  (fn timed_nfd
    (params (s string) (iters u64)) (ret u64) (effects io alloc)
    (let t0 (call monotonic_ns))
    (let acc (const u64 0))
    (let k (const u64 0))
    (while (lt k iters) (do
      (set acc (add acc (str.len (call normalize_nfd s))))
      (set k (add k (const u64 1)))))
    (let t1 (call monotonic_ns))
    (call println_u64 (sub t1 t0))
    (return acc))
  (fn timed_nfc
    (params (s string) (iters u64)) (ret u64) (effects io alloc)
    (let t0 (call monotonic_ns))
    (let acc (const u64 0))
    (let k (const u64 0))
    (while (lt k iters) (do
      (set acc (add acc (str.len (call normalize_nfc s))))
      (set k (add k (const u64 1)))))
    (let t1 (call monotonic_ns))
    (call println_u64 (sub t1 t0))
    (return acc))
  (fn main (params) (ret u32) (effects io alloc)
    (let base (call hex_decode_or "{PERF_TEXT.encode().hex()}" ""))
    (let nbase (call hex_decode_or "{PERF_NORM.encode().hex()}" ""))
    (let small (call repeat base (const u64 300)))
    (let large (call repeat base (const u64 1200)))
    (let big (call repeat base (const u64 3000)))
    (let nsmall (call repeat nbase (const u64 100)))
    (let nlarge (call repeat nbase (const u64 400)))
    (call println_u64 (call grapheme_count small))
    (call println_u64 (call grapheme_count large))
    (call println_u64 (call grapheme_count big))
    (call println_u64 (call timed_count small (const u64 3)))
    (call println_u64 (call timed_count large (const u64 3)))
    (call println_u64 (call timed_count big (const u64 1)))
    (call println_u64 (call timed_nfd nsmall (const u64 2)))
    (call println_u64 (call timed_nfd nlarge (const u64 2)))
    (call println_u64 (call timed_nfc nsmall (const u64 2)))
    (call println_u64 (call timed_nfc nlarge (const u64 2)))
    (return (const u32 0)))
)
'''
)
perf_exe = tmp / "perf"
rb = run_cmd([str(ANLANG), "build", str(perf_src), "-o", str(perf_exe)])
if rb.returncode != 0:
    print("perf build failed")
    print(rb.stderr.decode())
    sys.exit(1)
t_wall = time.monotonic()
rp = run_cmd([str(perf_exe)])
if rp.returncode != 0:
    print("perf run failed")
    print(rp.stderr.decode())
    sys.exit(1)
wall = time.monotonic() - t_wall
nums = [int(x) for x in rp.stdout.decode().splitlines()]
if len(nums) != 17:
    print("unexpected perf output:", rp.stdout.decode())
    sys.exit(1)
small_count, large_count, big_count = nums[0], nums[1], nums[2]
small_ns, large_ns, big_ns = nums[3], nums[5], nums[7]
nfd_small_ns, nfd_large_ns = nums[9], nums[11]
nfc_small_ns, nfc_large_ns = nums[13], nums[15]
assert large_count == small_count * 4
assert big_count == small_count * 10
assert nums[4] == small_count * 3
assert nums[6] == large_count * 3
assert nums[8] == big_count
perf_nfd_small_len = len(ref_norm_bytes(PERF_NORM.encode() * 100, "NFD"))
perf_nfd_large_len = len(ref_norm_bytes(PERF_NORM.encode() * 400, "NFD"))
perf_nfc_small_len = len(ref_norm_bytes(PERF_NORM.encode() * 100, "NFC"))
perf_nfc_large_len = len(ref_norm_bytes(PERF_NORM.encode() * 400, "NFC"))
assert nums[10] == perf_nfd_small_len * 2
assert nums[12] == perf_nfd_large_len * 2
assert nums[14] == perf_nfc_small_len * 2
assert nums[16] == perf_nfc_large_len * 2
if big_ns >= 1_500_000_000:
    print(f"grapheme count too slow: {big_ns} ns for {big_count} clusters")
    sys.exit(1)
if large_ns > small_ns * 12 + 5_000_000:
    print(f"grapheme count not linear: small={small_ns} ns large={large_ns} ns")
    sys.exit(1)
if nfd_large_ns > nfd_small_ns * 12 + 20_000_000:
    print(f"NFD not linear: small={nfd_small_ns} ns large={nfd_large_ns} ns")
    sys.exit(1)
if nfc_large_ns > nfc_small_ns * 12 + 20_000_000:
    print(f"NFC not linear: small={nfc_small_ns} ns large={nfc_large_ns} ns")
    sys.exit(1)
print(
    f"performance sanity ok: count {big_count} clusters in {big_ns} ns, "
    f"linearity {small_ns}->{large_ns} ns, NFD/NFC "
    f"{nfd_small_ns}->{nfd_large_ns}/{nfc_small_ns}->{nfc_large_ns} ns, "
    f"wall {wall:.3f} s"
)
print("unicode grapheme smoke ok")
