#!/usr/bin/env python3
"""Deterministic security/robustness fuzz gate for pure-function entry points.

Covers the lexer/syntax frontend (anlangc check/fmt) and the pure AnLang
entry points in std.utf8, std.path and std.json with fixed-seed random and
boundary inputs.  Generated AnLang programs run on both the reference
interpreter and native ASan/LSan-preloaded builds, compared against independent
Python references, with per-input timeouts and log/exit-code bounds.

See docs/SECURITY_TESTING.md for scope, seeds, budgets and runtime.
"""
import json
import math
import os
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

# Fixed seeds.  Keep these in sync with docs/SECURITY_TESTING.md.
PARSER_SEED = 0x5EED0004
UTF8_SEED = 0x5EED0F08
PATH_SEED = 0x5EED0F09
JSON_SEED = 0x5EED0F0A
STRESS_SEED = 0x5EED0F0B

MAX_U64 = (1 << 64) - 1
REPLACEMENT = 0xFFFD
PARSER_TIMEOUT = 3.0
PARSER_OUTPUT_CAP = 256 * 1024
CHUNK_TIMEOUT = 90.0
NATIVE_TIMEOUT = 90.0
BUILD_TIMEOUT = 180.0
# Per-chunk bound for the interpreter stress run. Shared 2-core CI runners
# can be 2-3x slower than a developer box on the large interpolation
# chunks; keep a hard bound well below CHUNK_TIMEOUT while tolerating
# runner jitter so scheduling spikes do not look like a resource
# exhaustion regression.
STRESS_TIME_LIMIT = 60.0


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd, timeout, **kwargs):
    try:
        return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired:
        fail("fuzz gate timeout", f"command: {' '.join(str(c) for c in cmd)}",
             f"timeout: {timeout}s")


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
                   "SUMMARY: AddressSanitizer",
                   "AddressSanitizer:DEADLYSIGNAL", "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


# ---------------------------------------------------------------------------
# Independent Python references
# ---------------------------------------------------------------------------

def utf8_valid(data):
    try:
        data.decode("utf-8", "strict")
        return True
    except UnicodeDecodeError:
        return False


def utf8_cp_at(data, pos):
    n = len(data)
    if pos >= n:
        return REPLACEMENT
    b = data[pos]
    if b < 0x80:
        return b
    if 0xC2 <= b <= 0xDF:
        if pos + 1 < n and 0x80 <= data[pos + 1] <= 0xBF:
            return ((b & 0x1F) << 6) | (data[pos + 1] & 0x3F)
        return REPLACEMENT
    if 0xE0 <= b <= 0xEF:
        if pos + 2 < n:
            b1, b2 = data[pos + 1], data[pos + 2]
            if 0x80 <= b2 <= 0xBF:
                if b == 0xE0:
                    ok1 = 0xA0 <= b1 <= 0xBF
                elif b == 0xED:
                    ok1 = 0x80 <= b1 <= 0x9F
                else:
                    ok1 = 0x80 <= b1 <= 0xBF
                if ok1:
                    cp = ((b & 0x0F) << 12) | ((b1 & 0x3F) << 6) | (b2 & 0x3F)
                    if cp >= 0x800 and not (0xD800 <= cp <= 0xDFFF):
                        return cp
        return REPLACEMENT
    if 0xF0 <= b <= 0xF4:
        if pos + 3 < n:
            b1, b2, b3 = data[pos + 1], data[pos + 2], data[pos + 3]
            if 0x80 <= b2 <= 0xBF and 0x80 <= b3 <= 0xBF:
                if b == 0xF0:
                    ok1 = 0x90 <= b1 <= 0xBF
                elif b == 0xF4:
                    ok1 = 0x80 <= b1 <= 0x8F
                else:
                    ok1 = 0x80 <= b1 <= 0xBF
                if ok1:
                    cp = ((b & 7) << 18) | ((b1 & 0x3F) << 12) | \
                         ((b2 & 0x3F) << 6) | (b3 & 0x3F)
                    if 0x10000 <= cp <= 0x10FFFF:
                        return cp
        return REPLACEMENT
    return REPLACEMENT


def utf8_next_index(data, pos):
    n = len(data)
    if pos >= n:
        return n
    i = pos + 1
    while i < n and 0x80 <= data[i] <= 0xBF:
        i += 1
    return i


def utf8_char_offset(data, idx):
    i = 0
    k = 0
    n = len(data)
    while i < n and k < idx:
        i = utf8_next_index(data, i)
        k += 1
    return i


def utf8_char_slice(data, start, count):
    n = len(data)
    a = utf8_char_offset(data, start)
    if a >= n:
        return b""
    b = a
    k = 0
    while b < n and k < count:
        b = utf8_next_index(data, b)
        k += 1
    return data[a:b]


def utf8_truncate_bytes(data, max_bytes):
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        width = 1
        if b < 0x80:
            width = 1
        elif 0xC2 <= b <= 0xDF:
            if i + 1 < n and 0x80 <= data[i + 1] <= 0xBF:
                width = 2
        elif 0xE0 <= b <= 0xEF:
            if i + 2 < n:
                b1, b2 = data[i + 1], data[i + 2]
                if b == 0xE0:
                    ok1 = 0xA0 <= b1 <= 0xBF
                elif b == 0xED:
                    ok1 = 0x80 <= b1 <= 0x9F
                else:
                    ok1 = 0x80 <= b1 <= 0xBF
                if ok1 and 0x80 <= b2 <= 0xBF:
                    width = 3
        elif 0xF0 <= b <= 0xF4:
            if i + 3 < n:
                b1, b2, b3 = data[i + 1], data[i + 2], data[i + 3]
                if b == 0xF0:
                    ok1 = 0x90 <= b1 <= 0xBF
                elif b == 0xF4:
                    ok1 = 0x80 <= b1 <= 0x8F
                else:
                    ok1 = 0x80 <= b1 <= 0xBF
                if ok1 and 0x80 <= b2 <= 0xBF and 0x80 <= b3 <= 0xBF:
                    width = 4
        if i + width > max_bytes:
            break
        i += width
    return data[:i]


def utf8_sanitize(data):
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        cp = utf8_cp_at(data, i)
        if cp == REPLACEMENT:
            out += b"\xef\xbf\xbd"
            i += 1
        else:
            if cp < 0x80:
                width = 1
            elif cp < 0x800:
                width = 2
            elif cp < 0x10000:
                width = 3
            else:
                width = 4
            out += data[i:i + width]
            i += width
    return bytes(out)


def utf8_encode_cp(cp):
    if cp > 0x10FFFF or 0xD800 <= cp <= 0xDFFF:
        cp = REPLACEMENT
    return chr(cp).encode("utf-8")


def utf8_encode_utf16(data, big_endian):
    order = "big" if big_endian else "little"
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        cp = utf8_cp_at(data, i)
        if cp < 0x10000:
            out += int(cp).to_bytes(2, order)
        else:
            v = cp - 0x10000
            out += int(0xD800 + (v >> 10)).to_bytes(2, order)
            out += int(0xDC00 + (v & 0x3FF)).to_bytes(2, order)
        i = utf8_next_index(data, i)
    return bytes(out)


def utf8_encode_utf32(data, big_endian):
    order = "big" if big_endian else "little"
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        cp = utf8_cp_at(data, i)
        out += int(cp).to_bytes(4, order)
        i = utf8_next_index(data, i)
    return bytes(out)


def utf8_decode_utf16(data, big_endian, fallback):
    if len(data) % 2:
        return fallback
    order = "big" if big_endian else "little"
    units = [int.from_bytes(data[i:i + 2], order)
             for i in range(0, len(data), 2)]
    out = bytearray()
    i = 0
    while i < len(units):
        u = units[i]
        if 0xD800 <= u <= 0xDBFF:
            if i + 1 >= len(units):
                return fallback
            u2 = units[i + 1]
            if not (0xDC00 <= u2 <= 0xDFFF):
                return fallback
            cp = 0x10000 + ((u - 0xD800) << 10) + (u2 - 0xDC00)
            out += utf8_encode_cp(cp)
            i += 2
        elif 0xDC00 <= u <= 0xDFFF:
            return fallback
        else:
            out += utf8_encode_cp(u)
            i += 1
    return bytes(out)


def utf8_decode_utf32(data, big_endian, fallback):
    if len(data) % 4:
        return fallback
    order = "big" if big_endian else "little"
    out = bytearray()
    for i in range(0, len(data), 4):
        cp = int.from_bytes(data[i:i + 4], order)
        if cp > 0x10FFFF or 0xD800 <= cp <= 0xDFFF:
            return fallback
        out += utf8_encode_cp(cp)
    return bytes(out)


def path_normalize(p, fallback=b""):
    if p == b"" or b"\x00" in p:
        return fallback
    absolute = p.startswith(b"/")
    out = []
    for seg in p.split(b"/"):
        if seg == b"" or seg == b".":
            continue
        if seg == b"..":
            if out and out[-1] != b"..":
                out.pop()
            elif not absolute:
                out.append(b"..")
        else:
            out.append(seg)
    if absolute:
        return b"/" + b"/".join(out) if out else b"/"
    return b"/".join(out) if out else b"."


def path_basename(p):
    n = len(p)
    if n == 0:
        return p
    i = p.rfind(b"/")
    if i == -1:
        return p
    if i == n - 1:
        return b""
    return p[i + 1:]


def path_dirname(p):
    if len(p) == 0:
        return b"."
    i = p.rfind(b"/")
    if i == -1:
        return b"."
    if i == 0:
        return b"/"
    return p[:i]


def path_extension(p):
    if len(p) == 0:
        return b""
    dot = p.rfind(b".")
    if dot == -1:
        return b""
    slash = p.rfind(b"/")
    if slash != -1 and dot < slash:
        return b""
    return p[dot + 1:]


def path_join(a, b):
    if len(a) == 0:
        return b
    if a[-1:] == b"/":
        return a + b
    return a + b"/" + b


def path_is_abs(p):
    return len(p) > 0 and p[0:1] == b"/"


def path_is_normalized(p):
    if p == b"" or b"\x00" in p:
        return False
    return p == path_normalize(p, b"")


def path_glob_match(pattern, name):
    if b"\x00" in pattern or b"\x00" in name:
        return False
    pn, nn = len(pattern), len(name)
    pi = ni = 0
    star = None
    star_ni = 0
    cont = True
    while cont and ni < nn:
        if pi < pn:
            pc = pattern[pi]
            if pc == 42:
                star = pi
                star_ni = ni
                pi += 1
            else:
                nc = name[ni]
                ok = nc != 47 if pc == 63 else pc == nc
                if ok:
                    pi += 1
                    ni += 1
                else:
                    if star is None:
                        cont = False
                    elif name[star_ni] == 47:
                        cont = False
                    else:
                        star_ni += 1
                        ni = star_ni
                        pi = star + 1
        else:
            if star is None:
                cont = False
            elif name[star_ni] == 47:
                cont = False
            else:
                star_ni += 1
                ni = star_ni
                pi = star + 1
    if not cont:
        return False
    while pi < pn and pattern[pi] == 42:
        pi += 1
    return pi == pn


def path_has_dotdot(np):
    return (np == b".." or np.startswith(b"../") or
            b"/../" in np or np.endswith(b"/.."))


def path_relative(frm, to, fallback):
    if frm == b"" or to == b"" or b"\x00" in frm or b"\x00" in to:
        return fallback
    if path_is_abs(frm) != path_is_abs(to):
        return fallback
    nf = path_normalize(frm, fallback)
    nt = path_normalize(to, fallback)
    if path_has_dotdot(nf) or path_has_dotdot(nt):
        return fallback
    nfl, ntl = len(nf), len(nt)
    absolute = path_is_abs(frm)
    pf = 1 if absolute else 0
    pt = pf
    if not absolute and nf == b".":
        pf = nfl
    if not absolute and nt == b".":
        pt = ntl
    while pf < nfl and pt < ntl:
        sf = nf.find(b"/", pf)
        ef = nfl if sf == -1 else sf
        st = nt.find(b"/", pt)
        et = ntl if st == -1 else st
        lf = ef - pf
        lt = et - pt
        if lf == lt and nf[pf:ef] == nt[pt:et]:
            pf = ef + 1 if ef < nfl else nfl
            pt = et + 1 if et < ntl else ntl
        else:
            break
    up = 0
    p = pf
    while p < nfl:
        up += 1
        sl = nf.find(b"/", p)
        p = nfl if sl == -1 else sl + 1
    rem = nt[pt:] if pt < ntl else b""
    out = b""
    for _ in range(up):
        out = b".." if len(out) == 0 else out + b"/.."
    if len(out) == 0:
        out = rem
    elif len(rem) > 0:
        out = out + b"/" + rem
    if len(out) == 0:
        return b"."
    return out


def path_stem(p, fallback):
    if p == b"" or b"\x00" in p:
        return fallback
    base = path_basename(p)
    ext = path_extension(p)
    if ext == b"":
        return base
    return base[:len(base) - len(ext) - 1]


def path_valid_ext(ext):
    if ext == b"":
        return True
    if not (1 <= len(ext) <= 16):
        return False
    return all(48 <= b <= 57 or 65 <= b <= 90 or 97 <= b <= 122 for b in ext)


def path_with_extension(p, ext, fallback):
    if p == b"" or b"\x00" in p:
        return fallback
    if not path_valid_ext(ext):
        return fallback
    base = path_basename(p)
    if base == b"":
        return fallback
    directory = p[:len(p) - len(base)]
    pext = path_extension(p)
    stem = base if pext == b"" else base[:len(base) - len(pext) - 1]
    if ext == b"":
        newbase = stem
    elif stem == b"":
        newbase = b"." + ext
    else:
        newbase = stem + b"." + ext
    return directory + newbase


def path_with_stem(p, stem, fallback):
    if p == b"" or b"\x00" in p:
        return fallback
    if stem == b"" or stem in (b".", b"..") or b"\x00" in stem or b"/" in stem:
        return fallback
    base = path_basename(p)
    if base == b"":
        return fallback
    directory = p[:len(p) - len(base)]
    pext = path_extension(p)
    newbase = stem if pext == b"" else stem + b"." + pext
    return directory + newbase


def path_paths_equal(a, b):
    na = path_normalize(a, b"")
    nb = path_normalize(b, b"")
    if na == b"" or nb == b"":
        return False
    return na == nb


def path_is_subpath(parent, child):
    np = path_normalize(parent, b"")
    nc = path_normalize(child, b"")
    if np == b"" or nc == b"":
        return False
    if np == nc:
        return True
    pa, ca = path_is_abs(np), path_is_abs(nc)
    if pa != ca:
        return False
    if pa and np == b"/":
        return True
    if (not pa) and np == b".":
        return not (nc == b".." or nc.startswith(b"../"))
    return (len(nc) > len(np) and nc[:len(np)] == np and
            nc[len(np):len(np) + 1] == b"/")


def path_components(p):
    np = path_normalize(p, b"")
    if np == b"" or np in (b"/", b"."):
        return []
    parts = np.split(b"/")
    if np.startswith(b"/"):
        parts = parts[1:]
    return parts


def path_component_count(p):
    np = path_normalize(p, b"")
    if np == b"" or np in (b"/", b"."):
        return 0
    return len(path_components(p))


def path_component_part(p, index):
    comps = path_components(p)
    return comps[index] if index < len(comps) else b""


def path_common_prefix_components(a, b):
    na = path_normalize(a, b"")
    nb = path_normalize(b, b"")
    if na == b"" or nb == b"":
        return 0
    if path_is_abs(na) != path_is_abs(nb):
        return 0
    ca, cb = path_components(na), path_components(nb)
    k = 0
    while k < len(ca) and k < len(cb) and ca[k] == cb[k]:
        k += 1
    return k


def path_common_prefix(a, b, fallback):
    na = path_normalize(a, b"")
    nb = path_normalize(b, b"")
    if na == b"" or nb == b"":
        return fallback
    if path_is_abs(na) != path_is_abs(nb):
        return fallback
    k = path_common_prefix_components(a, b)
    if k == 0:
        return b"/" if path_is_abs(na) else b"."
    out = b"/".join(path_components(na)[:k])
    return b"/" + out if path_is_abs(na) else out


def path_join_normalized(a, b, fallback):
    if (a == b"" or b == b"" or b"\x00" in a or b"\x00" in b or
            b.startswith(b"/")):
        return fallback
    return path_normalize(path_join(a, b), fallback)


def path_is_confined(p):
    if p == b"" or b"\x00" in p or p.startswith(b"/"):
        return False
    np = path_normalize(p, b"")
    if np == b"":
        return False
    if np == b".." or np.startswith(b"../"):
        return False
    return True


def path_join_confined(base, rel, fallback):
    if base == b"" or b"\x00" in base:
        return fallback
    if not path_is_confined(rel):
        return fallback
    nb = path_normalize(base, b"")
    if nb == b"":
        return fallback
    nj = path_normalize(path_join(base, rel), b"")
    if nj == b"":
        return fallback
    if not path_is_subpath(nb, nj):
        return fallback
    return nj


def path_cls_end(pat, start):
    n = len(pat)
    j = start + 1
    if j < n and pat[j] in (33, 94):
        j += 1
    if j < n and pat[j] == 93:
        j += 1
    k = j
    done = False
    while not done and k < n:
        if pat[k] == 93:
            done = True
        else:
            k += 1
    return k + 1 if done else None


def path_cls_match(pat, start, end, c):
    close = end - 1
    j = start + 1
    neg = False
    if j < close and pat[j] in (33, 94):
        neg = True
        j += 1
    hit = False
    if j < close and pat[j] == 93:
        if c == 93:
            hit = True
        j += 1
    while j < close:
        if pat[j] == 92 and j + 1 < close:
            if c == pat[j + 1]:
                hit = True
            j += 2
        elif j + 2 < close and pat[j + 1] == 45:
            lo, hi = pat[j], pat[j + 2]
            if lo <= hi and lo <= c <= hi:
                hit = True
            j += 3
        else:
            if c == pat[j]:
                hit = True
            j += 1
    return (not hit) if neg else hit


def path_seg_match(pat, name):
    pn, nn = len(pat), len(name)
    pi = ni = 0
    star = None
    star_ni = 0
    cont = True
    while cont and ni < nn:
        if pi < pn:
            pc = pat[pi]
            if pc == 42:
                star = pi
                star_ni = ni
                pi += 1
            else:
                nc = name[ni]
                ok = False
                npi = pi + 1
                if pc == 63:
                    ok = True
                elif pc == 91:
                    ce = path_cls_end(pat, pi)
                    if ce is None:
                        if nc == 91:
                            ok = True
                    elif path_cls_match(pat, pi, ce, nc):
                        ok = True
                        npi = ce
                elif pc == 92:
                    if pi + 1 < pn:
                        npi = pi + 2
                        if nc == pat[pi + 1]:
                            ok = True
                    elif nc == 92:
                        ok = True
                elif nc == pc:
                    ok = True
                if ok:
                    pi = npi
                    ni += 1
                else:
                    if star is None:
                        cont = False
                    else:
                        star_ni += 1
                        ni = star_ni
                        pi = star + 1
        else:
            if star is None:
                cont = False
            else:
                star_ni += 1
                ni = star_ni
                pi = star + 1
    if not cont:
        return False
    while pi < pn and pat[pi] == 42:
        pi += 1
    return pi == pn


def path_seg_count(s):
    return 1 if len(s) == 0 else s.count(b"/") + 1


def path_seg_at(s, index):
    if len(s) == 0:
        return b""
    parts = s.split(b"/")
    return parts[index] if index < len(parts) else b""


def path_glob_match_path(pattern, path):
    if b"\x00" in pattern or b"\x00" in path:
        return False
    pcount = path_seg_count(pattern)
    scount = path_seg_count(path)
    pi = si = 0
    star_pi = None
    star_si = 0
    cont = True
    while cont and si < scount:
        if pi < pcount:
            pseg = path_seg_at(pattern, pi)
            if pseg == b"**":
                star_pi = pi
                star_si = si
                pi += 1
            else:
                sseg = path_seg_at(path, si)
                if path_seg_match(pseg, sseg):
                    pi += 1
                    si += 1
                elif star_pi is None:
                    cont = False
                else:
                    star_si += 1
                    si = star_si
                    pi = star_pi + 1
        elif star_pi is None:
            cont = False
        else:
            star_si += 1
            si = star_si
            pi = star_pi + 1
    if not cont:
        return False
    while pi < pcount and path_seg_at(pattern, pi) == b"**":
        pi += 1
    return pi == pcount


def json_valid(data):
    try:
        text = data.decode("utf-8", "strict")
    except UnicodeDecodeError:
        return False
    if text.startswith("﻿"):
        return False
    try:
        value = json.loads(
            text, parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
    except Exception:
        return False
    try:
        def check(x):
            if isinstance(x, str):
                x.encode("utf-8", "strict")
            elif isinstance(x, bool):
                return
            elif isinstance(x, (int, float)):
                if not math.isfinite(float(x)):
                    raise ValueError("non-finite number")
            elif isinstance(x, list):
                for v in x:
                    check(v)
            elif isinstance(x, dict):
                for k, v in x.items():
                    k.encode("utf-8", "strict")
                    check(v)
        check(value)
    except (ValueError, OverflowError):
        return False
    return True


def json_minify(data, fallback):
    if not json_valid(data):
        return fallback
    out = bytearray()
    i = 0
    n = len(data)
    in_str = False
    while i < n:
        b = data[i]
        if in_str:
            out.append(b)
            if b == 92 and i + 1 < n:
                i += 1
                out.append(data[i])
            elif b == 34:
                in_str = False
        elif b == 34:
            in_str = True
            out.append(b)
        elif b in (32, 9, 10, 13):
            pass
        else:
            out.append(b)
        i += 1
    return bytes(out)


def json_pretty(data, indent, fallback):
    if indent > 8 or not json_valid(data):
        return fallback
    n = len(data)
    out = bytearray()
    i = 0
    depth = 0
    while i < n:
        b = data[i]
        if b == 34:
            j = i + 1
            while j < n:
                if data[j] == 34:
                    j += 1
                    break
                if data[j] == 92:
                    j = j + 2 if j + 1 < n else n
                else:
                    j += 1
            out += data[i:j]
            i = j
        elif b <= 32:
            i += 1
        elif b in (123, 91):
            j = i + 1
            while j < n and data[j] <= 32:
                j += 1
            close = 125 if b == 123 else 93
            if j < n and data[j] == close:
                out.append(b)
                out.append(close)
                i = j + 1
            else:
                depth += 1
                out.append(b)
                out.append(10)
                out += b" " * indent * depth
                i += 1
        elif b in (125, 93):
            if depth > 0:
                depth -= 1
            out.append(10)
            out += b" " * indent * depth
            out.append(b)
            i += 1
        elif b == 44:
            out.append(44)
            out.append(10)
            out += b" " * indent * depth
            i += 1
        elif b == 58:
            out.append(58)
            out.append(32)
            i += 1
        else:
            j = i
            while j < n and data[j] > 32 and data[j] not in (44, 93, 125):
                j += 1
            out += data[i:j]
            i = j
    return bytes(out)


# ---------------------------------------------------------------------------
# Lexer / syntax parser fuzz gate
# ---------------------------------------------------------------------------

ANL_SEED = """(anl 1 (module fuzzgate.seed)
  (fn main (params) (ret u32) (effects io)
    (let x (const u32 7))
    (if (eq x (const u32 7)) (do (println x)) (do))
    (return (const u32 0))))
"""

ANLIR_SEED = """(anlir 1 (module fuzzgate.irseed)
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks
        (block @entry
          (let %0 (const u32 7))
          (return %0))))))
"""


def parser_corpus():
    rng = random.Random(PARSER_SEED)
    cases = []

    def add(name, ext, data, expect):
        if isinstance(data, str):
            data = data.encode("utf-8")
        cases.append((name, ext, data, expect))

    # Positive controls (must parse/check cleanly).
    add("valid_anl", ".anl", ANL_SEED, "valid")
    add("valid_anl_crlf", ".anl", ANL_SEED.replace("\n", "\r\n"), "valid")
    add("valid_anlir", ".anlir", ANLIR_SEED, "valid")

    # Negative controls (must be rejected, not crash).
    negative = {
        "empty": "",
        "whitespace": " \n\t\r\n",
        "open_paren": "(",
        "close_paren": ")",
        "unterminated_string": '(anl 1 (module t) (fn main (params) (ret u32) (effects) (return "x',
        "unterminated_block_comment": "(anl 1 (module t) #| never closed",
        "bad_head": "(nope 1)",
        "bad_ir_opcode": "(anlir 1 (module t.ir) (functions (fn f (params) (ret unit) (effects) (blocks (block @entry (println) (return))))))",
        "nul_bytes": b"a\x00b",
        "invalid_utf8": b"\xff\xfe",
        "control_char": b"\x01\x02",
    }
    for name, text in negative.items():
        ext = ".anlir" if name == "bad_ir_opcode" else ".anl"
        add("neg_" + name, ext, text, "invalid")

    # Boundary inputs (must return 0/1, never crash or hang).
    add("deep_parens", ".anl", b"(" * 2000 + b")" * 2000, "invalid")
    add("long_atom", ".anl", b"(anl 1 (module " + b"a" * 8192 + b"))", "either")
    add("long_string", ".anl",
        b'(anl 1 (module t) (fn main (params) (ret u32) (effects) '
        b'(let s "' + b"x" * 16384 + b'") (return (const u32 0))))', "either")
    add("huge_int", ".anl",
        b"(anl 1 (module t) (fn main (params) (ret u32) (effects) "
        + b"(return (const u32 " + b"9" * 4096 + b"))))", "either")
    add("many_tokens", ".anl",
        b"(anl 1 (module t) (fn main (params) (ret u32) (effects) (do "
        + b"(drop (const u32 1)) " * 2000 + b") (return (const u32 0))))",
        "either")
    add("bom", ".anl", b"\xef\xbb\xbf" + ANL_SEED.encode(), "invalid")
    add("nul_in_ir", ".anlir", ANLIR_SEED.encode() + b"\x00", "either")

    # Raw byte corpus with mixed distributions.
    for i in range(36):
        mode = i % 3
        length = rng.randrange(0, 192)
        if mode == 0:
            data = bytes(rng.randrange(256) for _ in range(length))
        elif mode == 1:
            alphabet = b"()[]\"'\\#|abcdefxyz0123456789_ .:,+-\n\t\r\x00\xff"
            data = bytes(rng.choice(alphabet) for _ in range(length))
        else:
            base = rng.choice([ANL_SEED.encode(), ANLIR_SEED.encode()])
            data = bytearray(base)
            for _ in range(rng.randrange(1, 6)):
                op = rng.randrange(4)
                if op == 0 and data:
                    del data[rng.randrange(len(data))]
                elif op == 1:
                    pos = rng.randrange(len(data) + 1)
                    data[pos:pos] = bytes([rng.randrange(256)])
                elif op == 2 and data:
                    pos = rng.randrange(len(data))
                    data[pos] = rng.randrange(256)
                else:
                    data = data[:rng.randrange(len(data) + 1)]
            data = bytes(data)
        ext = ".anlir" if rng.randrange(4) == 0 else ".anl"
        add(f"raw_{i}", ext, data, "either")

    # Grammar-token sequences (balanced and unbalanced forms).
    tokens = ["(", ")", "()", "(do)", "(const", "u32", "1", "0", "let", "x",
              "fn", "main", "params", "ret", "effects", "return", "if", "eq",
              "match", "abort", "unsafe", "store", "drop", "string", "result",
              "anl", "1", "module", "t", "import", "only", "%0", "$x", "!a",
              "#|", "|#", '"unterminated', "\\", "\n", " ", "999999999999999999999999"]
    for i in range(36):
        count = rng.randrange(1, 48)
        text = " ".join(rng.choice(tokens) for _ in range(count))
        ext = ".anlir" if rng.randrange(3) == 0 else ".anl"
        add(f"tokens_{i}", ext, text, "either")

    # Structured mutations of both seeds.
    mutation_tokens = ["(", ")", "()", "let", "%9999", "$missing", "u32",
                       "string", "match", "abort", "unsafe", "store", "drop",
                       "return", "(const u32 999999999999999999999)", "#|",
                       "|#", '"unterminated', "\\", "\x00"]
    for i in range(36):
        seed = rng.choice([ANL_SEED.encode(), ANLIR_SEED.encode()])
        src = seed
        mode = rng.randrange(4)
        if mode == 0:
            pos = rng.randrange(len(src) + 1)
            src = src[:pos] + rng.choice(mutation_tokens).encode() + src[pos:]
        elif mode == 1 and src:
            pos = rng.randrange(len(src))
            end = min(len(src), pos + rng.randrange(1, 16))
            src = src[:pos] + src[end:]
        elif mode == 2 and src:
            pos = rng.randrange(len(src))
            src = src[:pos] + rng.choice(mutation_tokens).encode() + src[pos + 1:]
        else:
            src = src[:rng.randrange(len(src) + 1)]
        ext = ".anlir" if seed.startswith(b"(anlir") else ".anl"
        add(f"mut_{i}", ext, src, "either")

    return cases


def run_parser_fuzz(tmp):
    t0 = time.monotonic()
    cases = parser_corpus()
    fmt_cases = 0
    for idx, (name, ext, data, expect) in enumerate(cases):
        path = tmp / f"parser_{idx}_{name}{ext}"
        path.write_bytes(data)
        r = run([str(ANLANG), "check", str(path)], PARSER_TIMEOUT)
        if r.returncode not in (0, 1):
            fail("fuzz gate parser crash/abnormal exit",
                 f"case={name} index={idx} seed=0x{PARSER_SEED:x} rc={r.returncode}",
                 f"input={data[:200]!r}", r.stderr[:1000])
        if len(r.stdout) > PARSER_OUTPUT_CAP or len(r.stderr) > PARSER_OUTPUT_CAP:
            fail("fuzz gate parser output bound exceeded", f"case={name} index={idx}",
                 f"stdout={len(r.stdout)} stderr={len(r.stderr)}")
        check_sanitizer(f"parser check {name}", r.stderr)
        if expect == "valid" and r.returncode != 0:
            fail("fuzz gate parser positive rejected", f"case={name}",
                 r.stdout[:500], r.stderr[:500])
        if expect == "invalid" and r.returncode == 0:
            fail("fuzz gate parser negative accepted", f"case={name}", data[:500])

        # Formatter is a second syntax-only entry point on a deterministic
        # subset (all fixed cases and every fourth random case).
        if idx < 20 or idx % 4 == 0:
            fr = run([str(ANLANG), "fmt", str(path)], PARSER_TIMEOUT)
            if fr.returncode not in (0, 1):
                fail("fuzz gate formatter crash/abnormal exit",
                     f"case={name} index={idx} rc={fr.returncode}", fr.stderr[:1000])
            if (len(fr.stdout) > PARSER_OUTPUT_CAP or
                    len(fr.stderr) > PARSER_OUTPUT_CAP):
                fail("fuzz gate formatter output bound exceeded", f"case={name}",
                     f"stdout={len(fr.stdout)} stderr={len(fr.stderr)}")
            check_sanitizer(f"parser fmt {name}", fr.stderr)
            if fr.returncode == 0:
                out_path = tmp / f"fmt_out_{idx}{ext}"
                out_path.write_bytes(fr.stdout)
                cr = run([str(ANLANG), "check", str(out_path)], PARSER_TIMEOUT)
                if cr.returncode not in (0, 1):
                    fail("fuzz gate formatted output crash", f"case={name}",
                         cr.stderr[:500])
                if expect == "valid" and cr.returncode != 0:
                    fail("fuzz gate formatter broke valid program", f"case={name}",
                         cr.stdout[:500], cr.stderr[:500])
            fmt_cases += 1

    elapsed = time.monotonic() - t0
    print(f"fuzz gate parser ok: {len(cases)} check cases, {fmt_cases} fmt cases "
          f"seed=0x{PARSER_SEED:x} elapsed={elapsed:.2f}s")
    return len(cases), elapsed


# ---------------------------------------------------------------------------
# Pure function differential program generation
# ---------------------------------------------------------------------------

HEX_HELPER = r"""
  (fn fg_hexval (params (c u8)) (ret u32) (effects alloc)
    (let v (const u32 255))
    (if (and (ge c (const u8 48)) (le c (const u8 57)))
      (do (set v (cast wrap u32 (sub c (const u8 48)))))
      (do))
    (if (and (ge c (const u8 97)) (le c (const u8 102)))
      (do (set v (add (cast wrap u32 (sub c (const u8 97))) (const u32 10))))
      (do))
    (if (and (ge c (const u8 65)) (le c (const u8 70)))
      (do (set v (add (cast wrap u32 (sub c (const u8 65))) (const u32 10))))
      (do))
    (return v))

  (fn fg_hex_decode (params (s string)) (ret string) (effects alloc)
    (let n (str.len s))
    (if (ne (band n (const u64 1)) (const u64 0))
      (do (return "<HEXERR>"))
      (do))
    (let h (bytes.new (add (shr n (const u64 1)) (const u64 8))))
    (let i (const u64 0))
    (let hi (const u32 0))
    (let lo (const u32 0))
    (let b (const u32 0))
    (let ok (const bool true))
    (while (and ok (lt i n)) (do
      (set hi (call fg_hexval (str.byte_at s i)))
      (set lo (call fg_hexval (str.byte_at s (add i (const u64 1)))))
      (if (or (eq hi (const u32 255)) (eq lo (const u32 255)))
        (do (set ok (const bool false)))
        (do
          (set b (bor (shl hi (const u32 4)) lo))
          (set ok (bytes.append_u8 h b))))
      (set i (add i (const u64 2)))))
    (if (not ok) (do (bytes.free h) (return "<HEXERR>")) (do))
    (let out (bytes.to_string h))
    (bytes.free h)
    (return out))

  (fn fg_hexchar (params (v u32)) (ret u32) (effects alloc)
    (let n (band v (const u32 15)))
    (if (lt n (const u32 10))
      (do (return (add (const u32 48) n)))
      (do))
    (return (add (const u32 87) n)))

  (fn fg_hex (params (s string)) (ret string) (effects alloc)
    (let n (str.len s))
    (let h (bytes.new (add (add n n) (const u64 8))))
    (let i (const u64 0))
    (let b (const u32 0))
    (let ok (const bool true))
    (while (and ok (lt i n)) (do
      (set b (cast wrap u32 (str.byte_at s i)))
      (set ok (bytes.append_u8 h (call fg_hexchar (shr b (const u32 4)))))
      (if ok
        (do (set ok (bytes.append_u8 h (call fg_hexchar b))))
        (do))
      (set i (add i (const u64 1)))))
    (let out (bytes.to_string h))
    (bytes.free h)
    (return out))
"""

HELPER_UTF8 = r"""
  (fn emit_utf8 (params (s string)) (ret unit) (effects io alloc)
    (call println_bool (call u_valid s))
    (call println_u64 (call char_count s))
    (call println_u32 (call codepoint_at s (const u64 0)))
    (call println_u32 (call codepoint_at s (const u64 1)))
    (call println_u32 (call codepoint_at s (str.len s)))
    (call println_u32 (call codepoint_at s (const u64 18446744073709551615)))
    (call println_u64 (call char_offset s (const u64 1)))
    (call println_u64 (call char_offset s (const u64 18446744073709551615)))
    (call println_u32 (call char_at s (const u64 1)))
    (call println_string (call fg_hex (call char_slice s (const u64 0) (const u64 0))))
    (call println_string (call fg_hex (call char_slice s (const u64 0) (const u64 18446744073709551615))))
    (call println_string (call fg_hex (call char_slice s (const u64 1) (const u64 1))))
    (call println_string (call fg_hex (call char_slice s (const u64 1) (const u64 18446744073709551615))))
    (call println_string (call fg_hex (call char_slice s (const u64 18446744073709551615) (const u64 2))))
    (call println_string (call fg_hex (call char_slice s (const u64 18446744073709551614) (const u64 3))))
    (call println_string (call fg_hex (call sanitize s)))
    (call println_string (call fg_hex (call truncate_bytes s (const u64 0))))
    (call println_string (call fg_hex (call truncate_bytes s (const u64 1))))
    (call println_string (call fg_hex (call truncate_bytes s (const u64 3))))
    (call println_string (call fg_hex (call truncate_bytes s (const u64 18446744073709551615))))
    (call println_string (call fg_hex (call truncate_chars s (const u64 0))))
    (call println_string (call fg_hex (call truncate_chars s (const u64 18446744073709551615))))
    (call println_string (call fg_hex (call utf16le_encode s)))
    (call println_string (call fg_hex (call utf16be_encode s)))
    (call println_string (call fg_hex (call utf32le_encode s)))
    (call println_string (call fg_hex (call utf32be_encode s)))
    (call println_string (call fg_hex (call utf16le_decode_or s "FB")))
    (call println_string (call fg_hex (call utf16be_decode_or s "FB")))
    (call println_string (call fg_hex (call utf32le_decode_or s "FB")))
    (call println_string (call fg_hex (call utf32be_decode_or s "FB")))
    (return (const unit)))

  (fn emit_encode_cp (params (cp u32)) (ret unit) (effects io alloc)
    (call println_string (call fg_hex (call encode_codepoint cp)))
    (return (const unit)))

  (fn emit_unicode_invariants (params (s string)) (ret unit) (effects io alloc)
    (call println_bool (call u_valid (call sanitize s)))
    (let gc (call grapheme_count s))
    (call println_bool (str.eq (call grapheme_slice s (const u64 0) gc) s))
    (call println_bool (str.eq (call reverse_graphemes (call reverse_graphemes s)) s))
    (call println_bool (eq (call grapheme_count (call reverse_graphemes s)) gc))
    (let wc (call word_count s))
    (call println_bool (str.eq (call word_slice s (const u64 0) wc) s))
    (let lc (call line_count s))
    (call println_bool (str.eq (call line_slice s (const u64 0) lc) s))
    (let nfc (call normalize_nfc s))
    (call println_bool (call is_normalized_nfc nfc))
    (call println_bool (str.eq (call normalize_nfc nfc) nfc))
    (let nfd (call normalize_nfd s))
    (call println_bool (call is_normalized_nfd nfd))
    (call println_bool (str.eq (call normalize_nfd nfd) nfd))
    (return (const unit)))

  (fn emit_utf8_stress (params (s string)) (ret unit) (effects io alloc)
    (call println_bool (call u_valid s))
    (call println_u64 (call char_count s))
    (call println_string (call fg_hex (call sanitize s)))
    (call println_string (call fg_hex (call truncate_bytes s (const u64 512))))
    (return (const unit)))
"""

HELPER_PATH = r"""
  (fn emit_path (params (s string)) (ret unit) (effects io alloc)
    (call println_string (call fg_hex (call basename s)))
    (call println_string (call fg_hex (call dirname s)))
    (call println_string (call fg_hex (call extension s)))
    (call println_bool (call is_absolute s))
    (call println_string (call fg_hex (call normalize_or s "FB")))
    (call println_string (call fg_hex (call normalize s)))
    (call println_bool (call is_normalized s))
    (call println_string (call fg_hex (call stem_or s "FB")))
    (call println_string (call fg_hex (call with_extension_or s "md" "FB")))
    (call println_string (call fg_hex (call with_extension_or s "" "FB")))
    (call println_string (call fg_hex (call with_stem_or s "stem" "FB")))
    (call println_string (call fg_hex (call with_stem_or s ".." "FB")))
    (call println_bool (call is_confined_relative s))
    (call println_u64 (call component_count s))
    (call println_string (call fg_hex (call component_part s (const u64 0))))
    (call println_string (call fg_hex (call component_part s (const u64 1))))
    (call println_string (call fg_hex (call component_part s (const u64 2))))
    (call println_string (call fg_hex (call component_part s (const u64 18446744073709551615))))
    (return (const unit)))

  (fn emit_path_pair (params (a string) (b string)) (ret unit) (effects io alloc)
    (call println_string (call fg_hex (call join a b)))
    (call println_string (call fg_hex (call relative_or a b "FB")))
    (call println_bool (call paths_equal a b))
    (call println_bool (call is_subpath a b))
    (call println_u64 (call common_prefix_components a b))
    (call println_string (call fg_hex (call common_prefix_or a b "FB")))
    (call println_string (call fg_hex (call join_normalized_or a b "FB")))
    (call println_string (call fg_hex (call join_confined_or a b "FB")))
    (call println_bool (call glob_match a b))
    (call println_bool (call glob_match_path a b))
    (return (const unit)))

  (fn emit_path_stress (params (s string)) (ret unit) (effects io alloc)
    (call println_string (call fg_hex (call normalize_or s "FB")))
    (call println_bool (call is_normalized s))
    (call println_u64 (call component_count s))
    (call println_bool (call glob_match "*a*a*a*a*a*a*a*a*a*a*b" "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaac"))
    (call println_bool (call glob_match_path "**/a*/?[a-z]" "x/y/abc/z"))
    (return (const unit)))
"""

HELPER_JSON = r"""
  (fn emit_json (params (s string)) (ret unit) (effects io alloc)
    (call println_bool (call valid s))
    (let v (call validate s))
    (call println_bool (eq (eq v (const i64 0)) (call valid s)))
    (call println_bool (or (eq v (const i64 0))
      (and (ge v (const i64 1))
           (le v (add (cast wrap i64 (str.len s)) (const i64 1))))))
    (call println_string (call fg_hex (call minify_or s "MIN_FB")))
    (match (call parse_result s)
      (ok h) (do (call println_string "OK") (call free_handle h) (const unit))
      (err o) (do (call println_string "ERR") (call println_bool (eq o v)) (const unit)))
    (return (const unit)))

  (fn emit_json_pretty (params (s string)) (ret unit) (effects io alloc)
    (call println_string (call fg_hex (call pretty_or s (const u32 0) "PRT_FB")))
    (call println_string (call fg_hex (call pretty_or s (const u32 2) "PRT_FB")))
    (call println_string (call fg_hex (call pretty_or s (const u32 8) "PRT_FB")))
    (call println_string (call fg_hex (call pretty_or s (const u32 9) "PRT_FB")))
    (return (const unit)))

  (fn emit_json_deep (params (s string)) (ret unit) (effects io alloc)
    (call println_bool (call valid s))
    (call println_i64 (call validate s))
    (call println_u64 (str.len (call minify_or s "MIN_FB")))
    (match (call parse_result s)
      (ok h) (do (call println_string "OK") (call free_handle h) (const unit))
      (err o) (do (call println_string "ERR") (call println_i64 o) (const unit)))
    (return (const unit)))

  (fn emit_json_big (params (s string)) (ret unit) (effects io alloc)
    (call println_bool (call valid s))
    (call println_u64 (str.len (call minify_or s "MIN_FB")))
    (match (call parse_result s)
      (ok h) (do (call println_string "OK") (call free_handle h) (const unit))
      (err o) (do (call println_string "ERR") (call println_i64 o) (const unit)))
    (return (const unit)))
"""

IMPORT_UTF8 = f'''  (import "{ROOT}/lib/std/utf8.anl"
    (only (valid u_valid) char_count codepoint_at encode_codepoint next_index
          char_offset char_at char_slice sanitize truncate_bytes truncate_chars
          utf16le_encode utf16be_encode utf32le_encode utf32be_encode
          utf16le_decode_or utf16be_decode_or utf32le_decode_or utf32be_decode_or
          grapheme_count grapheme_slice reverse_graphemes word_count word_slice
          line_count line_slice normalize_nfc normalize_nfd is_normalized_nfc
          is_normalized_nfd))
'''

IMPORT_PATH = f'''  (import "{ROOT}/lib/std/path.anl"
    (only basename dirname extension join is_absolute normalize_or normalize
          is_normalized glob_match relative_or stem_or with_extension_or
          with_stem_or paths_equal is_subpath component_count component_part
          common_prefix_components common_prefix_or join_normalized_or
          is_confined_relative join_confined_or glob_match_path))
'''

IMPORT_JSON = f'''  (import "{ROOT}/lib/std/json.anl"
    (only valid validate minify_or pretty_or parse_result free_handle))
'''

COMMON_IMPORTS = f'''  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/io.anl"
    (only println_bool println_u32 println_u64 println_i64))
'''

HELPERS_UTF8_ALL = HEX_HELPER + HELPER_UTF8
HELPERS_PATH_ALL = HEX_HELPER + HELPER_PATH
HELPERS_JSON_ALL = HEX_HELPER + HELPER_JSON
HELPERS_ALL = HEX_HELPER + HELPER_UTF8 + HELPER_PATH + HELPER_JSON


def render_program(module, imports, helpers, calls):
    body = "\n".join(f"    {call}" for call in calls)
    return (
        f"(anl 1 (module {module})\n"
        f"{imports}{COMMON_IMPORTS}"
        f"{helpers}\n"
        f"  (fn main (params) (ret u32) (effects io alloc)\n"
        f"{body}\n"
        f"    (return (const u32 0))))\n"
    )


def hex_expr(data):
    return f'(call fg_hex_decode "{data.hex()}")'


class Part:
    __slots__ = ("calls", "expected")

    def __init__(self, calls, expected):
        self.calls = calls
        self.expected = expected


def utf8_expected(data):
    lines = ["true" if utf8_valid(data) else "false"]
    non_cont = sum(1 for b in data if not (0x80 <= b <= 0xBF))
    lines.append(str(non_cont))
    for pos in [0, 1, len(data), MAX_U64]:
        lines.append(str(utf8_cp_at(data, pos)))
    for k in [1, MAX_U64]:
        lines.append(str(utf8_char_offset(data, k)))
    lines.append(str(utf8_cp_at(data, utf8_char_offset(data, 1))))
    for start, count in [(0, 0), (0, MAX_U64), (1, 1), (1, MAX_U64),
                         (MAX_U64, 2), (MAX_U64 - 1, 3)]:
        lines.append(utf8_char_slice(data, start, count).hex())
    lines.append(utf8_sanitize(data).hex())
    for m in [0, 1, 3, MAX_U64]:
        lines.append(utf8_truncate_bytes(data, m).hex())
    for m in [0, MAX_U64]:
        lines.append(utf8_char_slice(data, 0, m).hex())
    lines.append(utf8_encode_utf16(data, False).hex())
    lines.append(utf8_encode_utf16(data, True).hex())
    lines.append(utf8_encode_utf32(data, False).hex())
    lines.append(utf8_encode_utf32(data, True).hex())
    lines.append(utf8_decode_utf16(data, False, b"FB").hex())
    lines.append(utf8_decode_utf16(data, True, b"FB").hex())
    lines.append(utf8_decode_utf32(data, False, b"FB").hex())
    lines.append(utf8_decode_utf32(data, True, b"FB").hex())
    return lines


def path_expected(data):
    return [
        path_basename(data).hex(),
        path_dirname(data).hex(),
        path_extension(data).hex(),
        "true" if path_is_abs(data) else "false",
        path_normalize(data, b"FB").hex(),
        path_normalize(data, b"").hex(),
        "true" if path_is_normalized(data) else "false",
        path_stem(data, b"FB").hex(),
        path_with_extension(data, b"md", b"FB").hex(),
        path_with_extension(data, b"", b"FB").hex(),
        path_with_stem(data, b"stem", b"FB").hex(),
        path_with_stem(data, b"..", b"FB").hex(),
        "true" if path_is_confined(data) else "false",
        str(path_component_count(data)),
        path_component_part(data, 0).hex(),
        path_component_part(data, 1).hex(),
        path_component_part(data, 2).hex(),
        path_component_part(data, MAX_U64).hex(),
    ]


def path_pair_expected(a, b):
    return [
        path_join(a, b).hex(),
        path_relative(a, b, b"FB").hex(),
        "true" if path_paths_equal(a, b) else "false",
        "true" if path_is_subpath(a, b) else "false",
        str(path_common_prefix_components(a, b)),
        path_common_prefix(a, b, b"FB").hex(),
        path_join_normalized(a, b, b"FB").hex(),
        path_join_confined(a, b, b"FB").hex(),
        "true" if path_glob_match(a, b) else "false",
        "true" if path_glob_match_path(a, b) else "false",
    ]


def json_expected(data):
    valid = json_valid(data)
    lines = [
        "true" if valid else "false",
        "true",
        "true",
        json_minify(data, b"MIN_FB").hex(),
    ]
    if valid:
        lines.append("OK")
    else:
        lines.append("ERR")
        lines.append("true")
    return lines


def json_pretty_expected(data):
    return [json_pretty(data, indent, b"PRT_FB").hex()
            for indent in [0, 2, 8, 9]]


def build_parts():
    parts = []
    groups = []  # (label, [Part], chunk_size)

    # ---- UTF-8 vectors -------------------------------------------------
    utf8_fixed = [
        b"", b"a", b"hello", "héllo".encode(), "😀".encode(),
        "日本語".encode(), b"a\x00b", b"\xc2\xa9", b"\xe2\x82\xac",
        b"\xf0\x9f\x98\x80", b"\xef\xbb\xbf", b"\x7f", b"\xc2\x80",
        b"\xdf\xbf", b"\xe0\xa0\x80", b"\xed\x9f\xbf", b"\xef\xbf\xbf",
        b"\xf0\x90\x80\x80", b"\xf4\x8f\xbf\xbf",
        b"\x80", b"\xc0\xaf", b"\xe0\x80\x80", b"\xed\xa0\x80",
        b"\xf4\x90\x80\x80", b"\xf5\x80\x80\x80", b"\xff", b"\xc3",
        b"a\x80b", b"\xe2\x82", b"\xf8\x88\x80\x80\x80",
    ]
    rng = random.Random(UTF8_SEED)
    utf8_random = []
    for i in range(8):
        n = rng.randrange(0, 48)
        raw = bytearray()
        for _ in range(n):
            pick = rng.randrange(100)
            if pick < 30:
                raw.append(rng.randrange(0x00, 0x80))
            elif pick < 55:
                raw.append(rng.randrange(0x80, 0xC0))
            elif pick < 80:
                raw.append(rng.randrange(0xC0, 0xF6))
            else:
                raw.append(rng.randrange(0x00, 0x100))
        utf8_random.append(bytes(raw))
    utf8_inputs = utf8_fixed + utf8_random

    utf8_parts = []
    for data in utf8_inputs:
        utf8_parts.append(Part(
            [f"(call emit_utf8 {hex_expr(data)})"], utf8_expected(data)))
    groups.append(("utf8", utf8_parts, 22))

    cps = [0, 0x7F, 0x80, 0x7FF, 0x800, 0xD7FF, 0xD800, 0xDFFF,
           0xE000, 0xFFFF, 0x10000, 0x10FFFF, 0x110000, 0xFFFFFFFF]
    cp_parts = []
    for cp in cps:
        cp_parts.append(Part(
            [f"(call emit_encode_cp (const u32 {cp}))"],
            [utf8_encode_cp(cp).hex()]))
    groups.append(("utf8_codepoints", cp_parts, len(cp_parts)))

    inv_inputs = [b"\xff", b"a\x80b", b"\xed\xa0\x80", b"\xff\x80"]
    inv_parts = []
    for data in inv_inputs:
        inv_parts.append(Part(
            [f"(call emit_unicode_invariants {hex_expr(data)})"],
            ["true"] * 10))
    groups.append(("unicode_invariants", inv_parts, 4))

    # ---- Path vectors --------------------------------------------------
    path_fixed = [
        b"", b"/", b".", b"..", b"a", b"/a/b", b"a/b/c", b"a//b/./c/",
        b"\x00", b"a\x00b", b"/\x00", b"a/../b", b"../a", b"a/b/",
        b"file.tar.gz", b".bashrc", b"a*b", b"a?b", b"[a-z]", b"**",
        b"a/**/b", b"sub/**", b"\\", b"\xff\x80", b"\xc3\xa9/a",
        b"../" * 32 + b"a",
    ]
    rng = random.Random(PATH_SEED)
    path_alphabet = [b"a", b"b", b".", b"..", b"/", b"//", b"*", b"?",
                     b"[", b"]", b"!", b"^", b"-", b"\\", b" ", b"\x00",
                     b"\xff", b"\x80", b"\xc3\xa9", b"@", b"z", b"1", b""]
    path_random = []
    for _ in range(10):
        k = rng.randrange(0, 12)
        path_random.append(b"".join(rng.choice(path_alphabet) for _ in range(k)))
    path_inputs = path_fixed + path_random
    path_parts = []
    for data in path_inputs:
        path_parts.append(Part(
            [f"(call emit_path {hex_expr(data)})"], path_expected(data)))
    groups.append(("path", path_parts, 18))

    pair_fixed = [
        (b"", b""), (b"/a/b", b"/a/b/c"), (b"/a", b"/b"), (b"a", b"/a"),
        (b"a/./b/", b"a/c/../b/d//"), (b"..", b"../a"),
        (b"\x00", b"a"), (b"a\x00b", b"/a"), (b"a/**/b", b"a/x/y/b"),
        (b"*a*a*a*a*a*a*a*a*a*b", b"a" * 33 + b"c"),
        (b"**/a*/?[a-z]", b"x/y/abc/z"),
    ]
    pair_random = []
    for _ in range(12):
        pair_random.append((rng.choice(path_inputs), rng.choice(path_inputs)))
    pair_parts = []
    for a, b in pair_fixed + pair_random:
        pair_parts.append(Part(
            [f"(call emit_path_pair {hex_expr(a)} {hex_expr(b)})"],
            path_pair_expected(a, b)))
    groups.append(("path_pairs", pair_parts, 18))

    # ---- JSON vectors --------------------------------------------------
    json_fixed = [
        b"", b" ", b"null", b"true", b"false",
        b"0", b"-0", b"1", b"-1", b"1e2",
        b"18446744073709551615", b"18446744073709551616",
        b"-9223372036854775808", b"-9223372036854775809",
        b"1e999", b"-1e999", b"1e308", b"1e309",
        b"[1,2]", b"{}", b"[]", b' {"a":1} ', b'{"a":1} x', b"[1,]",
        b'{"a":1,}', b"01", b"1.",
        b'"a"', b'"a\\u0041"', b'"\\ud83d\\ude00"',
        b'"\\ud800"', b'"\\udc00"', b'"\\ud800x"',
        b'"\\u0000a"', b'"a\nb"', b'"\\x"', b'"\\/"',
        b"NaN", b"Infinity", b"-Infinity",
        b"\xef\xbb\xbf{}", b'"\xc0\x80"', b'"\xed\xa0\x80"',
        b'"\xf4\x90\x80\x80"', b'"\xff"', b'"\x00"', b"\x00",
        b'{"a":1,"a":2,"arr":[10,20,{"k":"v"}],"":7}',
        b'{"a\\u0062":4,"ab":5}', b'{"x\\u0000y":1,"x":2}',
        b'{"a":1e2,"b":-0,"c":9223372036854775808,'
        b'"d":18446744073709551615}',
        b'{"s":"hi","t":true,"f":false,"n":null,"i":-5,"r":1.25}',
        b'{"s":"{}[]:,\\"\\\\\\n\\u0041"}',
        b'{"u":"caf\xc3\xa9 \xe4\xb8\xad"}',
        b"[" * 16 + b"]" * 16,
        b'{"a":' * 10 + b"1" + b"}" * 10,
    ]
    rng = random.Random(JSON_SEED)

    def gen_doc(depth=0):
        if depth > 2 or rng.random() < 0.35:
            k = rng.randrange(6)
            if k == 0:
                return rng.randrange(-100000, 100000)
            if k == 1:
                return round(rng.uniform(-1000, 1000), 4)
            if k == 2:
                return rng.choice([True, False])
            if k == 3:
                return None
            if k == 4:
                chars = "abcXYZ019 _-\"\\/\b\f\n\r\té中\U0001f600"
                return "".join(rng.choice(chars)
                               for _ in range(rng.randrange(0, 8)))
            return "".join(rng.choice("abcdef")
                           for _ in range(rng.randrange(0, 5)))
        if rng.random() < 0.5:
            return [gen_doc(depth + 1) for _ in range(rng.randrange(0, 3))]
        return {
            "".join(rng.choice("abcxyz0123")
                    for _ in range(rng.randrange(1, 5))): gen_doc(depth + 1)
            for _ in range(rng.randrange(0, 3))
        }

    valid_docs = []
    for idx in range(6):
        doc = gen_doc()
        text = json.dumps(doc, ensure_ascii=(idx % 2 == 0),
                          separators=(",", ":")).encode("utf-8")
        valid_docs.append(text)
    json_random = list(valid_docs)
    for _ in range(8):
        n = rng.randrange(0, 48)
        mode = rng.randrange(3)
        if mode == 0:
            data = bytes(rng.randrange(256) for _ in range(n))
        elif mode == 1:
            alphabet = b'{}[],:"\\0123456789.eE+-truefalsnul \t\r\nabc/\x00\xff'
            data = bytes(rng.choice(alphabet) for _ in range(n))
        else:
            src = bytearray(rng.choice(valid_docs))
            for _ in range(rng.randrange(1, 4)):
                if src and rng.randrange(2) == 0:
                    del src[rng.randrange(len(src))]
                else:
                    pos = rng.randrange(len(src) + 1)
                    src[pos:pos] = bytes([rng.choice(
                        b'{}[],:"\\0129eE+- \x00\xff')])
            data = bytes(src)
        json_random.append(data)
    json_inputs = json_fixed + json_random

    json_parts = []
    for data in json_inputs:
        json_parts.append(Part(
            [f"(call emit_json {hex_expr(data)})"], json_expected(data)))
    groups.append(("json", json_parts, 30))

    pretty_inputs = [
        b"", b" ", b"[1,2]", b"{}", b' {"a":1} ', b'{"a":1} x',
        b"[1,]", b'{"a":1,}', b'{"k":1}',
        b'{"s":"{}[]:,' + b'\\"' + b"\\\\" + b"\\n" + b"\\u0041}",
        b"[" * 16 + b"]" * 16,
        b'{"u":"caf\xc3\xa9 \xe4\xb8\xad"}',
    ]
    pretty_parts = []
    for data in pretty_inputs:
        pretty_parts.append(Part(
            [f"(call emit_json_pretty {hex_expr(data)})"],
            json_pretty_expected(data)))
    groups.append(("json_pretty", pretty_parts, 12))

    # ---- Deep/big JSON and resource-bound stress ----------------------
    deep_arrays = b"[" * 96 + b"]" * 96
    deep_obj = b'{"a":' * 32 + b"1" + b"}" * 32
    for label, data in [("json_deep_arrays", deep_arrays),
                        ("json_deep_objects", deep_obj)]:
        exp = ["true", "0", str(len(json_minify(data, b"MIN_FB"))), "OK"]
        parts.append((label, Part(
            [f"(call emit_json_deep {hex_expr(data)})"], exp)))

    rng = random.Random(STRESS_SEED)
    big_doc = {f"k{i}": [i, -i, i * 0.5, "s" + "x" * (i % 17),
                         {"n": i % 2 == 0, "z": None}]
               for i in range(8)}
    big_text = json.dumps(big_doc, ensure_ascii=False).encode("utf-8")
    if not json_valid(big_text):
        fail("internal error: synthesized big JSON is invalid")
    exp_big = [
        "true",
        str(len(json_minify(big_text, b"MIN_FB"))),
        "OK",
    ]
    parts.append(("json_big", Part(
        [f"(call emit_json_big {hex_expr(big_text)})"], exp_big)))

    stress_path = (b"/" + b"/".join(
        rng.choice([b"a", b"b", b"..", b".", b"x" * 12, b""])
        for _ in range(160))).replace(b"\n", b"")
    exp_path_stress = [
        path_normalize(stress_path, b"FB").hex(),
        "true" if path_is_normalized(stress_path) else "false",
        str(path_component_count(stress_path)),
        "false",
        "true" if path_glob_match_path(b"**/a*/?[a-z]", b"x/y/abc/z") else "false",
    ]
    parts.append(("path_stress", Part(
        [f"(call emit_path_stress {hex_expr(stress_path)})"], exp_path_stress)))

    raw_stress = bytearray()
    for _ in range(640):
        pick = rng.randrange(100)
        if pick < 30:
            raw_stress.append(rng.randrange(0x00, 0x80))
        elif pick < 55:
            raw_stress.append(rng.randrange(0x80, 0xC0))
        elif pick < 80:
            raw_stress.append(rng.randrange(0xC0, 0xF6))
        else:
            raw_stress.append(rng.randrange(0x00, 0x100))
    raw_stress = bytes(raw_stress)
    exp_utf8_stress = [
        "true" if utf8_valid(raw_stress) else "false",
        str(sum(1 for b in raw_stress if not (0x80 <= b <= 0xBF))),
        utf8_sanitize(raw_stress).hex(),
        utf8_truncate_bytes(raw_stress, 512).hex(),
    ]
    parts.append(("utf8_stress", Part(
        [f"(call emit_utf8_stress {hex_expr(raw_stress)})"], exp_utf8_stress)))
    # emit_utf8_stress is defined in the JSON helper tail below? Keep it in
    # HELPER_UTF8 for completeness.
    return groups, parts


def run_pure_fuzz(tmp):
    groups, extra_parts = build_parts()
    t0 = time.monotonic()

    # Interpreter: run in bounded chunks under the 1M-step limit; concatenate
    # output and compare against the same expected lines as native.
    interp_output = bytearray()
    interp_elapsed = 0.0
    chunk_count = 0

    def domain_of(label):
        if label.startswith("utf8") or label.startswith("unicode"):
            return "utf8"
        if label.startswith("path"):
            return "path"
        return "json"

    def domain_imports(domain):
        if domain == "utf8":
            return IMPORT_UTF8, HELPERS_UTF8_ALL
        if domain == "path":
            return IMPORT_PATH, HELPERS_PATH_ALL
        return IMPORT_JSON, HELPERS_JSON_ALL

    def run_interp_chunk(module, domain, parts_list):
        nonlocal interp_elapsed, chunk_count
        calls = []
        expected_lines = []
        for p in parts_list:
            calls.extend(p.calls)
            expected_lines.extend(p.expected)
        imports, helpers = domain_imports(domain)
        src_text = render_program(module, imports, helpers, calls)
        src = tmp / f"{module}.anl"
        src.write_text(src_text, encoding="utf-8")
        t = time.monotonic()
        r = run([str(ANLANG), "run", str(src)], CHUNK_TIMEOUT)
        dt = time.monotonic() - t
        interp_elapsed += dt
        chunk_count += 1
        if dt > STRESS_TIME_LIMIT:
            fail("fuzz gate interpreter resource bound exceeded", module,
                 f"elapsed={dt:.2f}s limit={STRESS_TIME_LIMIT}s")
        if r.returncode != 0:
            fail("fuzz gate interpreter failed", module,
                 f"rc={r.returncode} elapsed={dt:.2f}s",
                 r.stdout[-1000:], r.stderr[:1000])
        exp_bytes = ("\n".join(expected_lines) + "\n").encode("utf-8")
        out = r.stdout
        if out == exp_bytes + b"0\n":
            out = exp_bytes
        if out != exp_bytes:
            fail("fuzz gate interpreter output mismatch", module,
                 f"expected_lines={len(expected_lines)} out_len={len(out)}",
                 f"expected_head={exp_bytes[:500]!r}",
                 f"actual_head={out[:500]!r}")
        interp_output.extend(out)

    for label, group_parts, chunk_size in groups:
        dom = domain_of(label)
        for start in range(0, len(group_parts), chunk_size):
            sub = group_parts[start:start + chunk_size]
            run_interp_chunk(f"fg_{label}_{start}", dom, sub)
    all_extra_parts = list(extra_parts)
    for label, part in all_extra_parts:
        run_interp_chunk(f"fg_{label}", domain_of(label), [part])

    full_expected = bytearray()
    full_calls = []
    for _, group_parts, _ in groups:
        for p in group_parts:
            full_calls.extend(p.calls)
            full_expected.extend(("\n".join(p.expected) + "\n").encode("utf-8"))
    for _, p in all_extra_parts:
        full_calls.extend(p.calls)
        full_expected.extend(("\n".join(p.expected) + "\n").encode("utf-8"))

    if bytes(interp_output) != bytes(full_expected):
        fail("fuzz gate interpreter total mismatch",
             f"expected={len(full_expected)} got={len(interp_output)}")
    pure_checks = sum(len(p.expected) for _, g, _ in groups for p in g) + \
        sum(len(p.expected) for _, p in all_extra_parts)

    # Native: one full program, ASan/LSan preloaded, exact expected output.
    native_src = render_program(
        "fuzz_gate_native", IMPORT_UTF8 + IMPORT_PATH + IMPORT_JSON,
        HELPERS_ALL, full_calls)
    src = tmp / "fuzz_gate_native.anl"
    src.write_text(native_src, encoding="utf-8")
    exe = tmp / "fuzz_gate_native"
    t = time.monotonic()
    rb = run([str(ANLANG), "build", str(src), "-o", str(exe)], BUILD_TIMEOUT)
    build_elapsed = time.monotonic() - t
    if rb.returncode != 0:
        fail("fuzz gate native build failed", rb.stdout[:1000], rb.stderr[:2000])
    t = time.monotonic()
    rn = run([str(exe)], NATIVE_TIMEOUT, env=asan_env())
    native_elapsed = time.monotonic() - t
    check_sanitizer("fuzz gate native", rn.stderr)
    if rn.returncode != 0:
        fail("fuzz gate native failed", f"rc={rn.returncode}",
             rn.stdout[-1000:], rn.stderr[:1000])
    if rn.stderr:
        fail("fuzz gate native stderr not clean", rn.stderr[:1000])
    if rn.stdout != bytes(full_expected):
        fail("fuzz gate native output mismatch",
             f"expected={len(full_expected)} got={len(rn.stdout)}",
             f"expected_head={bytes(full_expected)[:500]!r}",
             f"actual_head={rn.stdout[:500]!r}")
    if native_elapsed > STRESS_TIME_LIMIT:
        fail("fuzz gate native resource bound exceeded",
             f"elapsed={native_elapsed:.2f}s limit={STRESS_TIME_LIMIT}s")

    total_elapsed = time.monotonic() - t0
    print(f"fuzz gate pure ok: {pure_checks} checks, {len(full_calls)} calls, "
          f"{chunk_count} interpreter chunks, native build={build_elapsed:.2f}s, "
          f"interp={interp_elapsed:.2f}s, native={native_elapsed:.2f}s, "
          f"seeds=0x{UTF8_SEED:x}/0x{PATH_SEED:x}/0x{JSON_SEED:x}/"
          f"0x{STRESS_SEED:x}, elapsed={total_elapsed:.2f}s")
    return pure_checks, total_elapsed


def main():
    started = time.monotonic()
    sys.setrecursionlimit(10000)
    tmp = Path(tempfile.mkdtemp(prefix="anlfuzzgate-"))
    parser_cases, parser_elapsed = run_parser_fuzz(tmp)
    pure_checks, pure_elapsed = run_pure_fuzz(tmp)
    total = time.monotonic() - started
    print(f"fuzz gate ok: parser_cases={parser_cases} pure_checks={pure_checks} "
          f"seeds=0x{PARSER_SEED:x},0x{UTF8_SEED:x},0x{PATH_SEED:x},"
          f"0x{JSON_SEED:x},0x{STRESS_SEED:x} "
          f"parser_elapsed={parser_elapsed:.2f}s "
          f"pure_elapsed={pure_elapsed:.2f}s total_elapsed={total:.2f}s")


if __name__ == "__main__":
    main()
