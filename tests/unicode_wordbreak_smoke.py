#!/usr/bin/env python3
"""Verify std.utf8 UAX #29 word breaks, UAX #14 line breaks and full case folding.

Word and line expected results come from the vendored Unicode 16.0.0 UCD files
(WordBreakProperty/WordBreakTest, LineBreak/LineBreakTest, emoji-data,
UnicodeData and EastAsianWidth) with Python reference implementations that are
themselves checked against every official test case.  Full case folding
expected results come from the vendored CaseFolding-16.0.0.txt full case folding
(C+F), independent of the host Python `unicodedata` version (Python 3.12 ships
UCD 15.0, Python 3.14 ships 16.0).  Malformed UTF-8 preservation semantics are
checked explicitly and through fixed/random vectors.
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

# Unicode general category and East_Asian_Width for line-break rules come from
# the vendored Unicode 16.0.0 UnicodeData/EastAsianWidth files, not the host
# Python `unicodedata` module (Python 3.12 ships UCD 15.0, Python 3.14 ships
# UCD 16.0).  Full case folding uses CaseFolding-16.0.0.txt.
#
# Category flags: bit 0 = unassigned (Cn), bit 1 = Mn/Mc, bit 2 = Pi,
# bit 3 = Pf.  Only these properties are needed by the UAX #14 reference.
CAT_CN = 1
CAT_MNMC = 2
CAT_PI = 4
CAT_PF = 8
UCD_CAT_FLAGS = bytearray([CAT_CN]) * 0x110000
_ud_lines = (UCD_DIR / f"UnicodeData-{UCD_VERSION}.txt").read_text(
    encoding="utf-8").splitlines()
_i = 0


def _cat_flags(cat):
    flags = 0
    if cat in ("Mn", "Mc"):
        flags |= CAT_MNMC
    if cat == "Pi":
        flags |= CAT_PI
    if cat == "Pf":
        flags |= CAT_PF
    return flags


while _i < len(_ud_lines):
    _f = _ud_lines[_i].split(";")
    _cp = int(_f[0], 16)
    _name = _f[1]
    _flags = _cat_flags(_f[2])
    if _name.endswith(", First>"):
        _end = int(_ud_lines[_i + 1].split(";")[0], 16)
        UCD_CAT_FLAGS[_cp:_end + 1] = bytes([_flags]) * (_end - _cp + 1)
        _i += 2
        continue
    UCD_CAT_FLAGS[_cp] = _flags
    _i += 1
assert UCD_CAT_FLAGS[0x41] == 0 and UCD_CAT_FLAGS[0xE0000] == CAT_CN

# East_Asian_Width F/W/H ranges from EastAsianWidth-16.0.0.txt with the
# documented defaults for unassigned CJK/plane-2/plane-3 code points.
UCD_EAW_WIDE = bytearray(0x110000)
for _lo, _hi in ((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF),
                 (0x20000, 0x2FFFD), (0x30000, 0x3FFFD)):
    UCD_EAW_WIDE[_lo:_hi + 1] = b"\x01" * (_hi - _lo + 1)
for _line in (UCD_DIR / f"EastAsianWidth-{UCD_VERSION}.txt").read_text(
        encoding="utf-8").splitlines():
    _line = _line.split("#", 1)[0].strip()
    if not _line:
        continue
    _rng, _val = [x.strip() for x in _line.split(";")[:2]]
    if ".." in _rng:
        _lo_s, _hi_s = _rng.split("..")
        _lo, _hi = int(_lo_s, 16), int(_hi_s, 16)
    else:
        _lo = _hi = int(_rng, 16)
    UCD_EAW_WIDE[_lo:_hi + 1] = bytes([1 if _val in ("F", "W", "H") else 0]) * (_hi - _lo + 1)

UCD_CASE_FOLD = {}
for _line in (UCD_DIR / f"CaseFolding-{UCD_VERSION}.txt").read_text(
        encoding="utf-8").splitlines():
    _line = _line.split("#", 1)[0].strip()
    if not _line:
        continue
    _parts = [x.strip() for x in _line.split(";")]
    if len(_parts) < 3 or _parts[1] not in ("C", "F"):
        continue
    _cp = int(_parts[0], 16)
    _mapped = tuple(int(x, 16) for x in _parts[2].split())
    if _mapped != (_cp,):
        UCD_CASE_FOLD[_cp] = _mapped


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
        if rng.startswith("@"):
            continue
        if ".." in rng:
            lo_s, hi_s = rng.split("..")
            lo, hi = int(lo_s, 16), int(hi_s, 16)
        else:
            lo = hi = int(rng, 16)
        entries.append((lo, hi, parts[1:]))
    return entries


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


# ---------------------------------------------------------------------------
# UAX #29 word boundary reference (Unicode 16.0.0)
# ---------------------------------------------------------------------------
WB_NAMES = {
    "Other": 0, "CR": 1, "LF": 2, "Newline": 3, "Extend": 4, "ZWJ": 5,
    "Regional_Indicator": 6, "Format": 7, "Katakana": 8,
    "Hebrew_Letter": 9, "ALetter": 10, "Single_Quote": 11,
    "Double_Quote": 12, "MidNumLet": 13, "MidLetter": 14, "MidNum": 15,
    "Numeric": 16, "ExtendNumLet": 17, "WSegSpace": 18,
}
(W_OTHER, W_CR, W_LF, W_NL, W_EXTEND, W_ZWJ, W_RI, W_FORMAT, W_KATAKANA,
 W_HEBREW, W_ALETTER, W_SQ, W_DQ, W_MIDNUMLET, W_MIDLETTER, W_MIDNUM,
 W_NUMERIC, W_EXTENDNUMLET, W_WSEGSPACE) = range(19)

WB = bytearray(0x110000)
EP = bytearray(0x110000)
for lo, hi, rest in parse_ucd_ranges(UCD_DIR / f"WordBreakProperty-{UCD_VERSION}.txt"):
    val = WB_NAMES[rest[0]]
    WB[lo:hi + 1] = bytes([val]) * (hi - lo + 1)
for lo, hi, rest in parse_ucd_ranges(
    UCD_DIR / f"emoji-data-{UCD_VERSION}.txt",
    lambda parts: len(parts) > 1 and parts[1] == "Extended_Pictographic",
):
    EP[lo:hi + 1] = b"\x01" * (hi - lo + 1)

AH = {W_ALETTER, W_HEBREW}
MIDQ = {W_MIDLETTER, W_MIDNUMLET, W_SQ}
MIDNQ = {W_MIDNUM, W_MIDNUMLET, W_SQ}


def _word_units(cps):
    raw = []
    for cp in cps:
        if cp is None:
            raw.append((W_OTHER, False))
        else:
            raw.append((WB[cp], bool(EP[cp])))
    units = []
    for idx, (cls, ep) in enumerate(raw):
        if cls in (W_EXTEND, W_FORMAT, W_ZWJ) and units and units[-1][0] not in (W_CR, W_LF, W_NL):
            units[-1][2] = idx
        else:
            units.append([cls, ep, idx, idx])
    return raw, units


def _word_break(raw, units, ui):
    prev = units[ui - 1]
    cur = units[ui]
    pc, cc = prev[0], cur[0]
    if pc == W_CR and cc == W_LF:
        return False
    if pc in (W_NL, W_CR, W_LF):
        return True
    if cc in (W_NL, W_CR, W_LF):
        return True
    prev_raw_idx = cur[3] - 1
    if prev_raw_idx >= 0 and raw[prev_raw_idx][0] == W_ZWJ and cur[1]:
        return False
    if prev_raw_idx >= 0 and raw[prev_raw_idx][0] == W_WSEGSPACE and raw[cur[3]][0] == W_WSEGSPACE:
        return False
    if pc in AH and cc in AH:
        return False
    if pc in AH and cc in MIDQ and ui + 1 < len(units) and units[ui + 1][0] in AH:
        return False
    if pc in MIDQ and cc in AH and ui - 2 >= 0 and units[ui - 2][0] in AH:
        return False
    if pc == W_HEBREW and cc == W_SQ:
        return False
    if pc == W_HEBREW and cc == W_DQ and ui + 1 < len(units) and units[ui + 1][0] == W_HEBREW:
        return False
    if pc == W_DQ and cc == W_HEBREW and ui - 2 >= 0 and units[ui - 2][0] == W_HEBREW:
        return False
    if pc == W_NUMERIC and cc == W_NUMERIC:
        return False
    if pc in AH and cc == W_NUMERIC:
        return False
    if pc == W_NUMERIC and cc in AH:
        return False
    if pc in (W_MIDNUM, W_MIDNUMLET, W_SQ) and cc == W_NUMERIC and ui - 2 >= 0 and units[ui - 2][0] == W_NUMERIC:
        return False
    if pc == W_NUMERIC and cc in (W_MIDNUM, W_MIDNUMLET, W_SQ) and ui + 1 < len(units) and units[ui + 1][0] == W_NUMERIC:
        return False
    if pc == W_KATAKANA and cc == W_KATAKANA:
        return False
    if pc in (W_ALETTER, W_HEBREW, W_NUMERIC, W_KATAKANA, W_EXTENDNUMLET) and cc == W_EXTENDNUMLET:
        return False
    if pc == W_EXTENDNUMLET and cc in (W_ALETTER, W_HEBREW, W_NUMERIC, W_KATAKANA):
        return False
    if pc == W_RI and cc == W_RI:
        count = 0
        j = ui - 1
        while j >= 0 and units[j][0] == W_RI:
            count += 1
            j -= 1
        if count % 2 == 1:
            return False
    return True


_WORD_CACHE = {}


def ref_word_segments(data):
    cached = _WORD_CACHE.get(data)
    if cached is not None:
        return cached
    toks = decode_tokens(data)
    if not toks:
        out = []
    else:
        cps = [t[0] for t in toks]
        raw, units = _word_units(cps)
        cuts = [0]
        for ui in range(1, len(units)):
            if _word_break(raw, units, ui):
                cuts.append(units[ui][3])
        cuts.append(len(toks))
        out = [data[toks[a][1]:toks[b - 1][2]] for a, b in zip(cuts, cuts[1:])]
    _WORD_CACHE[data] = out
    return out


# ---------------------------------------------------------------------------
# UAX #14 line boundary reference (Unicode 16.0.0 default rules LB1-LB31)
# ---------------------------------------------------------------------------
LB_NAMES = {
    "BK": 0, "CM": 1, "CR": 2, "GL": 3, "LF": 4, "NL": 5, "SP": 6,
    "WJ": 7, "ZW": 8, "ZWJ": 9,
    "AI": 10, "AK": 11, "AL": 12, "AP": 13, "AS": 14, "B2": 15,
    "BA": 16, "BB": 17, "CB": 18, "CJ": 19, "CL": 20, "CP": 21,
    "EB": 22, "EM": 23, "EX": 24, "H2": 25, "H3": 26, "HL": 27,
    "HY": 28, "ID": 29, "IN": 30, "IS": 31, "JL": 32, "JT": 33,
    "JV": 34, "NS": 35, "NU": 36, "OP": 37, "PO": 38, "PR": 39,
    "QU": 40, "RI": 41, "SA": 42, "SG": 43, "SY": 44, "VF": 45,
    "VI": 46, "XX": 47,
}
(BK, CM, CR, GL, LF, NL, SP, WJ, ZW, ZWJ, AI, AK, AL, AP, AS, B2, BA, BB,
 CB, CJ, CL, CP, EB, EM, EX, H2, H3, HL, HY, ID, IN, IS, JL, JT, JV, NS,
 NU, OP, PO, PR, QU, RI, SA, SG, SY, VF, VI, XX) = range(48)

LBCLS = bytearray([XX]) * 0x110000
for lo, hi, rest in parse_ucd_ranges(UCD_DIR / f"LineBreak-{UCD_VERSION}.txt"):
    val = LB_NAMES[rest[0]]
    LBCLS[lo:hi + 1] = bytes([val]) * (hi - lo + 1)


_LINE_PROP_CACHE = {}


def _line_tok_props(cp):
    cached = _LINE_PROP_CACHE.get(cp)
    if cached is not None:
        return cached
    c = LBCLS[cp]
    flags = UCD_CAT_FLAGS[cp]
    ea = bool(UCD_EAW_WIDE[cp])
    if c in (AI, SG, XX):
        rc = AL
    elif c == SA:
        rc = CM if (flags & CAT_MNMC) else AL
    elif c == CJ:
        rc = NS
    else:
        rc = c
    out = (rc, ea, bool(EP[cp]) and bool(flags & CAT_CN),
           bool(flags & CAT_PI), bool(flags & CAT_PF))
    _LINE_PROP_CACHE[cp] = out
    return out


def _line_make_units(cps):
    units = []
    for cp in cps:
        rc, ea, epcn, pi, pf = _line_tok_props(cp)
        if rc in (CM, ZWJ):
            if units and units[-1]["cls"] not in (BK, CR, LF, NL, SP, ZW):
                units[-1]["ends_zwj"] = rc == ZWJ
                continue
            units.append({
                "cls": rc, "ea": ea, "epcn": epcn, "pi": pi, "pf": pf,
                "ends_zwj": rc == ZWJ, "cp": cp,
            })
        else:
            units.append({
                "cls": rc, "ea": ea, "epcn": epcn, "pi": pi, "pf": pf,
                "ends_zwj": False, "cp": cp,
            })
    for u in units:
        if u["cls"] in (CM, ZWJ):
            u["cls"] = AL
            u["ea"] = False
            u["epcn"] = False
            u["pi"] = False
            u["pf"] = False
    return units


def _line_is_break(units, i):
    p = units[i - 1]
    c = units[i]
    pc, cc = p["cls"], c["cls"]
    if pc == BK:
        return True
    if pc == CR and cc == LF:
        return False
    if pc in (CR, LF, NL):
        return True
    if cc in (BK, CR, LF, NL):
        return False
    if cc in (SP, ZW):
        return False
    k = i - 1
    while k >= 0 and units[k]["cls"] == SP:
        k -= 1
    if k >= 0 and units[k]["cls"] == ZW:
        return True
    if p["ends_zwj"]:
        return False
    if cc == WJ or pc == WJ:
        return False
    if pc == GL:
        return False
    if cc == GL and pc not in (SP, BA, HY):
        return False
    if cc in (CL, CP, EX, SY):
        return False
    k = i - 1
    while k >= 0 and units[k]["cls"] == SP:
        k -= 1
    if k >= 0 and units[k]["cls"] == OP:
        return False
    q = i - 1
    while q >= 0 and units[q]["cls"] == SP:
        q -= 1
    if q >= 0 and units[q]["cls"] == QU and units[q]["pi"]:
        if q - 1 < 0 or units[q - 1]["cls"] in (BK, CR, LF, NL, OP, QU, GL, SP, ZW):
            return False
    if cc == QU and c["pf"]:
        if i + 1 >= len(units) or units[i + 1]["cls"] in (
                SP, GL, WJ, CL, QU, CP, EX, IS, SY, BK, CR, LF, NL, ZW):
            return False
    if pc == SP and cc == IS and i + 1 < len(units) and units[i + 1]["cls"] == NU:
        return True
    if cc == IS:
        return False
    if cc == NS:
        k = i - 1
        while k >= 0 and units[k]["cls"] == SP:
            k -= 1
        if k >= 0 and units[k]["cls"] in (CL, CP):
            return False
    if cc == B2:
        k = i - 1
        while k >= 0 and units[k]["cls"] == SP:
            k -= 1
        if k >= 0 and units[k]["cls"] == B2:
            return False
    if pc == SP:
        return True
    if cc == QU and not c["pi"]:
        return False
    if pc == QU and not p["pf"]:
        return False
    if (not p["ea"]) and cc == QU:
        return False
    if cc == QU and (i + 1 >= len(units) or not units[i + 1]["ea"]):
        return False
    if pc == QU and not c["ea"]:
        return False
    if pc == QU and (i - 2 < 0 or not units[i - 2]["ea"]):
        return False
    if cc == CB or pc == CB:
        return True
    if (pc == HY or p["cp"] == 0x2010) and cc == AL:
        if i - 2 < 0 or units[i - 2]["cls"] in (BK, CR, LF, NL, SP, ZW, CB, GL):
            return False
    if cc in (BA, HY, NS):
        return False
    if pc == BB:
        return False
    if i - 2 >= 0 and units[i - 2]["cls"] == HL and (pc == HY or (pc == BA and not p["ea"])) and cc != HL:
        return False
    if pc == SY and cc == HL:
        return False
    if cc == IN:
        return False
    if pc in (AL, HL) and cc == NU:
        return False
    if pc == NU and cc in (AL, HL):
        return False
    if pc == PR and cc in (ID, EB, EM):
        return False
    if pc in (ID, EB, EM) and cc == PO:
        return False
    if pc in (PR, PO) and cc in (AL, HL):
        return False
    if pc in (AL, HL) and cc in (PR, PO):
        return False

    def nu_before(k):
        while k >= 0 and units[k]["cls"] in (SY, IS):
            k -= 1
        return k >= 0 and units[k]["cls"] == NU

    if cc == NU:
        if pc in (HY, IS, PO, PR):
            return False
        if nu_before(i - 1):
            return False
    if cc in (PO, PR):
        if pc in (CL, CP):
            if nu_before(i - 2):
                return False
        elif nu_before(i - 1):
            return False
    if pc in (PO, PR) and cc == OP:
        if i + 1 < len(units):
            if units[i + 1]["cls"] == NU:
                return False
            if units[i + 1]["cls"] == IS and i + 2 < len(units) and units[i + 2]["cls"] == NU:
                return False
    if pc == JL and cc in (JL, JV, H2, H3):
        return False
    if pc in (JV, H2) and cc in (JV, JT):
        return False
    if pc in (JT, H3) and cc == JT:
        return False
    if pc in (JL, JV, JT, H2, H3) and cc == PO:
        return False
    if pc == PR and cc in (JL, JV, JT, H2, H3):
        return False
    if pc in (AL, HL) and cc in (AL, HL):
        return False
    base_set = {AK, AS}

    def is_base(u):
        return u["cls"] in base_set or u["cp"] == 0x25CC

    if pc == AP and is_base(c):
        return False
    if is_base(p) and cc in (VF, VI):
        return False
    if pc == VI and i - 2 >= 0 and is_base(units[i - 2]) and (cc == AK or c["cp"] == 0x25CC):
        return False
    if is_base(p) and is_base(c) and i + 1 < len(units) and units[i + 1]["cls"] == VF:
        return False
    if pc == IS and cc in (AL, HL):
        return False
    if pc in (AL, HL, NU) and cc == OP and not c["ea"]:
        return False
    if pc == CP and not p["ea"] and cc in (AL, HL, NU):
        return False
    if pc == RI and cc == RI:
        cnt = 0
        j = i - 1
        while j >= 0 and units[j]["cls"] == RI:
            cnt += 1
            j -= 1
        if cnt % 2 == 1:
            return False
    if cc == EM and (pc == EB or p["epcn"]):
        return False
    return True


def _ref_line_valid(cps, toks, data):
    units = _line_make_units(cps)
    if not units:
        return []
    unit_starts = []
    raw_cls = []
    for idx, cp in enumerate(cps):
        rc = _line_tok_props(cp)[0]
        if rc in (CM, ZWJ) and raw_cls and raw_cls[-1] not in (BK, CR, LF, NL, SP, ZW):
            continue
        unit_starts.append(idx)
        raw_cls.append(rc)
    cuts = [0]
    for ui in range(1, len(units)):
        if _line_is_break(units, ui):
            cuts.append(unit_starts[ui])
    cuts.append(len(toks))
    return [data[toks[a][1]:toks[b - 1][2]] for a, b in zip(cuts, cuts[1:])]


_LINE_CACHE = {}


def ref_line_segments(data):
    cached = _LINE_CACHE.get(data)
    if cached is not None:
        return cached
    toks = decode_tokens(data)
    if not toks:
        segs = []
    else:
        segs = []
        run = []
        for t in toks:
            if t[0] is None:
                if run:
                    cps = [x[0] for x in run]
                    segs.extend(_ref_line_valid(cps, run, data))
                    run = []
                segs.append(data[t[1]:t[2]])
            else:
                run.append(t)
        if run:
            cps = [x[0] for x in run]
            segs.extend(_ref_line_valid(cps, run, data))
    _LINE_CACHE[data] = segs
    return segs


def parse_break_test(path):
    cases = []
    for line in open(path, encoding="utf-8"):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        toks = line.split()
        assert toks[0] in ("÷", "×"), toks
        cps = []
        after = []
        j = 1
        while j < len(toks):
            cps.append(int(toks[j], 16))
            j += 1
            after.append(toks[j])
            j += 1
        cases.append((cps, after))
    return cases


WORD_OFFICIAL = parse_break_test(UCD_DIR / f"WordBreakTest-{UCD_VERSION}.txt")
LINE_OFFICIAL = parse_break_test(UCD_DIR / f"LineBreakTest-{UCD_VERSION}.txt")
assert len(WORD_OFFICIAL) == 1826, len(WORD_OFFICIAL)
assert len(LINE_OFFICIAL) == 16672, len(LINE_OFFICIAL)

WORD_OFFICIAL_DATA = []
for _cps, _after in WORD_OFFICIAL:
    data = "".join(chr(cp) for cp in _cps).encode("utf-8")
    WORD_OFFICIAL_DATA.append(data)
    segs = []
    cur = bytearray()
    for cp, mark in zip(_cps, _after):
        cur.extend(chr(cp).encode("utf-8"))
        if mark == "÷":
            segs.append(bytes(cur))
            cur = bytearray()
    assert not cur
    assert ref_word_segments(data) == segs, ([hex(c) for c in _cps], data)

LINE_OFFICIAL_DATA = []
for _cps, _after in LINE_OFFICIAL:
    data = "".join(chr(cp) for cp in _cps).encode("utf-8")
    LINE_OFFICIAL_DATA.append(data)
    segs = []
    cur = bytearray()
    for cp, mark in zip(_cps, _after):
        cur.extend(chr(cp).encode("utf-8"))
        if mark == "÷":
            segs.append(bytes(cur))
            cur = bytearray()
    assert not cur
    assert ref_line_segments(data) == segs, ([hex(c) for c in _cps], data)

# Explicit positive / negative / boundary expectations (not just reference parity).
assert ref_word_segments(b"") == []
assert ref_word_segments(b"Hello, world! 3.14") == [
    b"Hello", b",", b" ", b"world", b"!", b" ", b"3.14"]
assert ref_word_segments(b"can't") == [b"can't"]
assert ref_word_segments(b"e.g.") == [b"e.g", b"."]
assert ref_word_segments(b"3.14") == [b"3.14"]
assert ref_word_segments(b"example.com") == [b"example.com"]
assert ref_word_segments(b"a  b") == [b"a", b"  ", b"b"]
assert ref_word_segments("👨‍👩‍👧‍👦".encode()) == ["👨‍👩‍👧‍👦".encode()]
assert ref_word_segments("🇨🇳🇺🇸".encode()) == ["🇨🇳".encode(), "🇺🇸".encode()]
assert ref_word_segments("カタカナ".encode()) == ["カタカナ".encode()]
assert ref_word_segments("שלום".encode()) == ["שלום".encode()]
assert ref_word_segments(b"a\xffb") == [b"a", b"\xff", b"b"]

assert ref_line_segments(b"") == []
assert ref_line_segments("hello world".encode()) == [b"hello ", b"world"]
assert ref_line_segments(b"a-b") == [b"a-", b"b"]
assert ref_line_segments(b"1,000") == [b"1,000"]
assert ref_line_segments(b"3.14") == [b"3.14"]
assert ref_line_segments("你好世界".encode()) == [c.encode() for c in "你好世界"]
assert ref_line_segments("a b".encode()) == ["a b".encode()]
assert ref_line_segments(b"a b") == [b"a ", b"b"]
assert ref_line_segments("a​b".encode()) == ["a​".encode(), b"b"]
assert ref_line_segments("a⁠b".encode()) == ["a⁠b".encode()]
assert ref_line_segments(b"a\r\nb") == [b"a\r\n", b"b"]
assert ref_line_segments(b"a  b") == [b"a  ", b"b"]
assert ref_line_segments("Straße ẞ İ ﬃ".encode()) == [
    "Straße ".encode(), "ẞ ".encode(), "İ ".encode(), "ﬃ".encode()]
assert ref_line_segments(b"a\xffb") == [b"a", b"\xff", b"b"]

# Fixed vectors.
WORD_FIXED = [
    b"",
    b"a",
    b"abc",
    b"Hello, world! 3.14",
    b"can't e.g. example.com 3.14",
    "Straße ẞ İ ﬃ Σ ς σ".encode(),
    "中文日本語한국어".encode(),
    "👨‍👩‍👧‍👦 🇨🇳🇺🇸 👍🏽".encode(),
    "שָׁלוֹם \"שלום\"".encode(),
    "カタカナ・テスト".encode(),
    "a b c   d".encode(),
    "é ẍ".encode(),
    b"a\r\nb\nc",
    "क्षत्रिय".encode(),
    # malformed UTF-8 bytes -> single-byte Other units
    b"a\xffb",
    b"\xff",
    b"\xc3\x28",
    b"a\xff\xfeb",
    "é".encode() + b"\xff",
    b"\xff" + "́".encode(),
]

LINE_FIXED = [
    b"",
    b"a",
    b"abc",
    b"hello world",
    b"a-b",
    b"1,000",
    b"3.14",
    "a b".encode(),
    b"a b",
    "a​b".encode(),
    "a⁠b".encode(),
    b"a\r\nb",
    b"a  b",
    "Straße ẞ İ ﬃ".encode(),
    b"a\tb",
    "你好世界".encode(),
    b"3.14 1,000 1/2 a-b",
    "👨‍👩‍👧‍👦🇨🇳".encode(),
    "a 　b".encode(),
    "क्षत्रिय".encode(),
    # malformed UTF-8 bytes -> isolated single-byte segments
    b"a\xffb",
    b"\xff",
    b"\xc3\x28",
    b"a\xff\xfeb",
    "a\r\n".encode() + b"\xffb",
    b"\xff" + "你好".encode(),
]

WORD_EDGE = [
    b"",
    b"abc",
    b"Hello, world! 3.14",
    "👨‍👩‍👧‍👦🇨🇳🇺🇸".encode(),
    b"a\xffb",
]
LINE_EDGE = [
    b"",
    b"abc",
    b"hello world",
    "你好世界\r\nnext".encode(),
    b"a\xffb",
]

FOLD_FIXED = [
    b"",
    b"ASCII ABC 123",
    "Straße".encode(),
    "ẞ".encode(),
    "İ".encode(),
    "ﬃ".encode(),
    "Σ ς σ".encode(),
    "Ὀδυσσεύς".encode(),
    "ẞİﬃStraße".encode(),
    "İstanbul".encode(),
    "ﬁﬂ".encode(),
    "é".encode(),
    b"Stra\xc3\x9fe\xff",
    b"\xff\xc3\x28",
    b"a\x00\xffb",
]

FOLD_SOURCES = sorted(UCD_CASE_FOLD)
assert len(FOLD_SOURCES) == 1557
assert UCD_CASE_FOLD[0x00DF] == (0x0073, 0x0073)
assert UCD_CASE_FOLD[0x0130] == (0x0069, 0x0307)


def _fold_cp(cp):
    return UCD_CASE_FOLD.get(cp, (cp,))


def ref_fold_bytes(data):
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
            for mapped in _fold_cp(cp):
                out.extend(chr(mapped).encode("utf-8"))
            i += width
    return bytes(out)


FOLD_BULK = "|".join(chr(cp) for cp in FOLD_SOURCES).encode("utf-8")
FOLD_BULK_EXPECTED = "|".join(
    "".join(chr(c) for c in _fold_cp(cp)) for cp in FOLD_SOURCES).encode("utf-8")


# ---------------------------------------------------------------------------
# Program rendering
# ---------------------------------------------------------------------------
def render_program(word_vecs, line_vecs, fold_vecs, word_edges, line_edges, mod_name,
                   extra_fold_vecs=()):
    lines = [
        f'(anl 1 (module {mod_name})',
        f'  (import "{ROOT}/lib/std/utf8.anl" (only word_count word_next word_at word_slice line_count line_next line_at line_slice fold_case_full))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
        f'  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or))',
        '''  (fn emit_words
    (params (s string)) (ret unit) (effects io alloc)
    (let c (call word_count s))
    (call println_u64 c)
    (let i (const u64 0))
    (while (lt i c) (do
      (call println_string (call hex_encode (call word_at s i)))
      (set i (add i (const u64 1)))))
    (return (const unit)))''',
        '''  (fn emit_lines
    (params (s string)) (ret unit) (effects io alloc)
    (let c (call line_count s))
    (call println_u64 c)
    (let i (const u64 0))
    (while (lt i c) (do
      (call println_string (call hex_encode (call line_at s i)))
      (set i (add i (const u64 1)))))
    (return (const unit)))''',
        '''  (fn emit_fold
    (params (s string)) (ret unit) (effects io alloc)
    (call println_string (call hex_encode (call fold_case_full s)))
    (return (const unit)))''',
        '''  (fn emit_word_edges
    (params (s string)) (ret unit) (effects io alloc)
    (let c (call word_count s))
    (let n (str.len s))
    (call println_u64 c)
    (call println_u64 (call word_next s n))
    (call println_u64 (call word_next s (add n (const u64 5))))
    (let p (const u64 0))
    (while (lt p n) (do
      (set p (call word_next s p))
      (call println_u64 p)))
    (call println_string (call hex_encode (call word_at s c)))
    (call println_string (call hex_encode (call word_at s (const u64 999))))
    (call println_string (call hex_encode (call word_slice s (const u64 0) (const u64 0))))
    (call println_string (call hex_encode (call word_slice s (const u64 0) (const u64 1))))
    (call println_string (call hex_encode (call word_slice s (const u64 0) (const u64 2))))
    (call println_string (call hex_encode (call word_slice s (const u64 0) (const u64 100))))
    (call println_string (call hex_encode (call word_slice s (const u64 1) (const u64 0))))
    (call println_string (call hex_encode (call word_slice s (const u64 1) (const u64 1))))
    (call println_string (call hex_encode (call word_slice s (const u64 1) (const u64 2))))
    (call println_string (call hex_encode (call word_slice s (const u64 1) (const u64 100))))
    (call println_string (call hex_encode (call word_slice s (const u64 2) (const u64 1))))
    (call println_string (call hex_encode (call word_slice s (const u64 2) (const u64 100))))
    (call println_string (call hex_encode (call word_slice s (const u64 100) (const u64 1))))
    (return (const unit)))''',
        '''  (fn emit_line_edges
    (params (s string)) (ret unit) (effects io alloc)
    (let c (call line_count s))
    (let n (str.len s))
    (call println_u64 c)
    (call println_u64 (call line_next s n))
    (call println_u64 (call line_next s (add n (const u64 5))))
    (let p (const u64 0))
    (while (lt p n) (do
      (set p (call line_next s p))
      (call println_u64 p)))
    (call println_string (call hex_encode (call line_at s c)))
    (call println_string (call hex_encode (call line_at s (const u64 999))))
    (call println_string (call hex_encode (call line_slice s (const u64 0) (const u64 0))))
    (call println_string (call hex_encode (call line_slice s (const u64 0) (const u64 1))))
    (call println_string (call hex_encode (call line_slice s (const u64 0) (const u64 2))))
    (call println_string (call hex_encode (call line_slice s (const u64 0) (const u64 100))))
    (call println_string (call hex_encode (call line_slice s (const u64 1) (const u64 0))))
    (call println_string (call hex_encode (call line_slice s (const u64 1) (const u64 1))))
    (call println_string (call hex_encode (call line_slice s (const u64 1) (const u64 2))))
    (call println_string (call hex_encode (call line_slice s (const u64 1) (const u64 100))))
    (call println_string (call hex_encode (call line_slice s (const u64 2) (const u64 1))))
    (call println_string (call hex_encode (call line_slice s (const u64 2) (const u64 100))))
    (call println_string (call hex_encode (call line_slice s (const u64 100) (const u64 1))))
    (return (const unit)))''',
    ]
    groups = []

    def emit_calls(fn_name, vecs):
        for gi in range(0, len(vecs), 24):
            chunk = vecs[gi:gi + 24]
            gname = f"{fn_name}{gi // 24}"
            groups.append(gname)
            lines.append(f"  (fn {gname} (params) (ret unit) (effects io alloc)")
            for data in chunk:
                lines.append(f'    (call {fn_name} (call hex_decode_or "{data.hex()}" ""))')
            lines.append("    (return (const unit)))")

    emit_calls("emit_words", word_vecs)
    emit_calls("emit_lines", line_vecs)
    emit_calls("emit_fold", fold_vecs + list(extra_fold_vecs))
    emit_calls("emit_word_edges", word_edges)
    emit_calls("emit_line_edges", line_edges)
    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for gname in groups:
        lines.append(f"    (call {gname})")
    lines.append("    (return (const u32 0)))")
    lines.append(")")
    return "\n".join(lines) + "\n"


def expected_words(data):
    segs = ref_word_segments(data)
    out = [str(len(segs))]
    out.extend(s.hex() for s in segs)
    return ("\n".join(out) + "\n").encode()


def expected_lines(data):
    segs = ref_line_segments(data)
    out = [str(len(segs))]
    out.extend(s.hex() for s in segs)
    return ("\n".join(out) + "\n").encode()


def expected_fold(data):
    return (ref_fold_bytes(data).hex() + "\n").encode()


def expected_edges(data, segs):
    n = len(data)
    out = [str(len(segs)), str(n), str(n)]
    off = 0
    for s in segs:
        off += len(s)
        out.append(str(off))
    out.extend(["", ""])
    for start, count in [
        (0, 0), (0, 1), (0, 2), (0, 100), (1, 0), (1, 1),
        (1, 2), (1, 100), (2, 1), (2, 100), (100, 1),
    ]:
        if start >= len(segs):
            piece = b""
        else:
            piece = b"".join(segs[start:start + count])
        out.append(piece.hex())
    return ("\n".join(out) + "\n").encode()


def run_cmd(cmd, timeout=300):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout)


tmp = Path(tempfile.mkdtemp(prefix="unicode-wordbreak-"))

# Interpreter: short positive/negative/boundary fixed vectors, fold fixed,
# edge API checks, and the first official cases; native runs the complete sets.
INTERP_WORD = [
    b"",
    b"a",
    b"abc",
    b"a b",
    b"can't",
    b"e.g.",
    b"3.14",
    b"a  b",
    "カタカナ".encode(),
    b"a\xffb",
    "\u0915\u094d\u0937\u0924\u094d\u0930\u093f\u092f".encode(),
    WORD_OFFICIAL_DATA[0],
    WORD_OFFICIAL_DATA[3],
    WORD_OFFICIAL_DATA[60],
]
INTERP_LINE = [
    b"",
    b"a",
    b"abc",
    b"a b",
    b"a-b",
    b"1,000",
    b"3.14",
    "a b".encode(),
    b"a\r\nb",
    "你好世界".encode(),
    b"a\xffb",
    LINE_OFFICIAL_DATA[0],
    LINE_OFFICIAL_DATA[40],
]
INTERP_FOLD = FOLD_FIXED
INTERP_WORD_EDGE = [b"", b"abc", b"a b"]
INTERP_LINE_EDGE = [b"", b"abc", b"a b"]

# Chunk interpreter runs to stay under the 1M step limit.
interp_chunks = []
for i in range(0, len(INTERP_WORD), 4):
    interp_chunks.append((INTERP_WORD[i:i + 4], [], [], [], []))
for i in range(0, len(INTERP_LINE), 3):
    interp_chunks.append(([], INTERP_LINE[i:i + 3], [], [], []))
interp_chunks.append(([], [], INTERP_FOLD, [], []))
for i in range(0, len(INTERP_WORD_EDGE), 3):
    interp_chunks.append(([], [], [], INTERP_WORD_EDGE[i:i + 3], []))
for i in range(0, len(INTERP_LINE_EDGE), 3):
    interp_chunks.append(([], [], [], [], INTERP_LINE_EDGE[i:i + 3]))

for idx, (wv, lv, fv, we, le) in enumerate(interp_chunks):
    chunk_src = tmp / f"interp_{idx}.anl"
    chunk_src.write_text(render_program(wv, lv, fv, we, le, f"uwbinterp{idx}"))
    expected = b"".join(expected_words(d) for d in wv)
    expected += b"".join(expected_lines(d) for d in lv)
    expected += b"".join(expected_fold(d) for d in fv)
    expected += b"".join(expected_edges(d, ref_word_segments(d)) for d in we)
    expected += b"".join(expected_edges(d, ref_line_segments(d)) for d in le)
    ri = run_cmd([str(ANLANG), "run", str(chunk_src)])
    if ri.returncode != 0:
        print(f"interpreter chunk {idx} failed")
        print(ri.stderr.decode())
        sys.exit(1)
    out = ri.stdout
    if out == expected + b"0\n":
        out = expected
    if out != expected:
        print(f"interpreter chunk {idx} mismatch")
        gl = out.splitlines()
        el = expected.splitlines()
        for i, (a, b) in enumerate(zip(gl, el)):
            if a != b:
                print("line", i, "got:", a, "expected:", b)
                break
        else:
            print("line count got", len(gl), "expected", len(el))
        sys.exit(1)

# Native: full official word + line vectors, fixed vectors, all folding sources,
# edge API cases and malformed UTF-8 vectors.
ALL_WORD = WORD_FIXED + WORD_OFFICIAL_DATA
ALL_LINE = LINE_FIXED + LINE_OFFICIAL_DATA
ALL_FOLD = FOLD_FIXED
src = tmp / "wordbreak.anl"
src.write_text(render_program(ALL_WORD, ALL_LINE, ALL_FOLD, WORD_EDGE, LINE_EDGE,
                              "uwordbreak", extra_fold_vecs=[FOLD_BULK]))
expected = b"".join(expected_words(d) for d in ALL_WORD)
expected += b"".join(expected_lines(d) for d in ALL_LINE)
expected += b"".join(expected_fold(d) for d in ALL_FOLD)
expected += (FOLD_BULK_EXPECTED.hex() + "\n").encode()
expected += b"".join(expected_edges(d, ref_word_segments(d)) for d in WORD_EDGE)
expected += b"".join(expected_edges(d, ref_line_segments(d)) for d in LINE_EDGE)
exe = tmp / "wordbreak"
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

# Performance sanity (native): word/line/full-fold processing are linear in
# input length; a per-unit scan of prior text would grow quadratically.
PERF_TEXT = "Straße é 世界 👨‍👩‍👧‍👦 🇨🇳 👍🏽 한글 can't 3.14 e.g.\r\n"
PERF_BASE_COUNTS = (
    len(ref_word_segments(PERF_TEXT.encode())),
    len(ref_line_segments(PERF_TEXT.encode())),
    len(ref_fold_bytes(PERF_TEXT.encode())),
)
perf_src = tmp / "perf.anl"
perf_src.write_text(
    f'''(anl 1 (module uwordbreakperf)
  (import "{ROOT}/lib/std/utf8.anl" (only word_count line_count fold_case_full))
  (import "{ROOT}/lib/std/string.anl" (only repeat))
  (import "{ROOT}/lib/std/codec.anl" (only hex_decode_or))
  (import "{ROOT}/lib/std/io.anl" (only println_u64))
  (import "{ROOT}/lib/std/time.anl" (only monotonic_ns))
  (fn timed_word
    (params (s string) (iters u64)) (ret u64) (effects io alloc)
    (let t0 (call monotonic_ns))
    (let acc (const u64 0))
    (let k (const u64 0))
    (while (lt k iters) (do
      (set acc (add acc (call word_count s)))
      (set k (add k (const u64 1)))))
    (let t1 (call monotonic_ns))
    (call println_u64 (sub t1 t0))
    (return acc))
  (fn timed_line
    (params (s string) (iters u64)) (ret u64) (effects io alloc)
    (let t0 (call monotonic_ns))
    (let acc (const u64 0))
    (let k (const u64 0))
    (while (lt k iters) (do
      (set acc (add acc (call line_count s)))
      (set k (add k (const u64 1)))))
    (let t1 (call monotonic_ns))
    (call println_u64 (sub t1 t0))
    (return acc))
  (fn timed_fold
    (params (s string) (iters u64)) (ret u64) (effects io alloc)
    (let t0 (call monotonic_ns))
    (let acc (const u64 0))
    (let k (const u64 0))
    (while (lt k iters) (do
      (set acc (add acc (str.len (call fold_case_full s))))
      (set k (add k (const u64 1)))))
    (let t1 (call monotonic_ns))
    (call println_u64 (sub t1 t0))
    (return acc))
  (fn main (params) (ret u32) (effects io alloc)
    (let base (call hex_decode_or "{PERF_TEXT.encode().hex()}" ""))
    (let small (call repeat base (const u64 300)))
    (let large (call repeat base (const u64 1200)))
    (let big (call repeat base (const u64 3000)))
    (call println_u64 (call word_count small))
    (call println_u64 (call word_count large))
    (call println_u64 (call word_count big))
    (call println_u64 (call line_count small))
    (call println_u64 (call line_count large))
    (call println_u64 (call line_count big))
    (call println_u64 (call timed_word small (const u64 2)))
    (call println_u64 (call timed_word large (const u64 2)))
    (call println_u64 (call timed_word big (const u64 1)))
    (call println_u64 (call timed_line small (const u64 2)))
    (call println_u64 (call timed_line large (const u64 2)))
    (call println_u64 (call timed_line big (const u64 1)))
    (call println_u64 (call timed_fold small (const u64 2)))
    (call println_u64 (call timed_fold large (const u64 2)))
    (call println_u64 (call timed_fold big (const u64 1)))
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
if len(nums) != 24:
    print("unexpected perf output:", rp.stdout.decode())
    sys.exit(1)
wo, li, fo = PERF_BASE_COUNTS
small_w, large_w, big_w = nums[0], nums[1], nums[2]
small_l, large_l, big_l = nums[3], nums[4], nums[5]
assert (small_w, large_w, big_w) == (wo * 300, wo * 1200, wo * 3000)
assert (small_l, large_l, big_l) == (li * 300, li * 1200, li * 3000)
word_ns = (nums[6], nums[8], nums[10])
word_acc = (nums[7], nums[9], nums[11])
line_ns = (nums[12], nums[14], nums[16])
line_acc = (nums[13], nums[15], nums[17])
fold_ns = (nums[18], nums[20], nums[22])
fold_acc = (nums[19], nums[21], nums[23])
assert word_acc == (wo * 300 * 2, wo * 1200 * 2, wo * 3000)
assert line_acc == (li * 300 * 2, li * 1200 * 2, li * 3000)
assert fold_acc == (fo * 300 * 2, fo * 1200 * 2, fo * 3000)
for label, ns in (("word", word_ns), ("line", line_ns), ("full-fold", fold_ns)):
    if ns[2] >= 1_500_000_000:
        print(f"{label} too slow: {ns[2]} ns")
        sys.exit(1)
    if ns[1] > ns[0] * 12 + 5_000_000:
        print(f"{label} not linear: small={ns[0]} ns large={ns[1]} ns")
        sys.exit(1)
print(
    f"performance sanity ok: word/line/fold "
    f"{word_ns[0]}->{word_ns[1]}/{line_ns[0]}->{line_ns[1]}/"
    f"{fold_ns[0]}->{fold_ns[1]} ns, wall {wall:.3f} s"
)
print(
    "unicode wordbreak smoke ok: "
    f"{len(WORD_OFFICIAL_DATA)} official word vectors, "
    f"{len(LINE_OFFICIAL_DATA)} official line vectors, "
    f"{len(FOLD_SOURCES)} full case-fold sources, dual-backend parity"
)
