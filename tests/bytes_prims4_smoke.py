#!/usr/bin/env python3
"""Verify bytes v4 primitives on interpreter and native backends:
unrolled 128B bytes.xor_pattern, bytes.xor_pattern_unchecked, bytes.set_len,
bytes.capacity, bytes.load_u32_le, bytes.store_u32_le."""
import platform
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
U64_MAX = (1 << 64) - 1
TMP = Path(tempfile.mkdtemp(prefix="anlbytesprims4-"))


def anl_lit(data):
    out = ['"']
    for b in data:
        if b == 34:
            out.append('\\"')
        elif b == 92:
            out.append("\\\\")
        elif b == 10:
            out.append("\\n")
        elif b == 13:
            out.append("\\r")
        elif b == 9:
            out.append("\\t")
        elif b < 0x20 or b == 0x7F:
            out.append("\\u{%x}" % b)
        else:
            out.append(chr(b))
    out.append('"')
    return "".join(out)


def fail(msg, extra=b""):
    print(msg)
    if extra:
        sys.stdout.buffer.write(extra)
        if not extra.endswith(b"\n"):
            print()
    sys.exit(1)


def run_interp(path):
    ri = subprocess.run([str(ANLANG), "run", str(path)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        fail(f"{path.name}: interpreter failed rc={ri.returncode}",
             ri.stderr + ri.stdout)
    out = ri.stdout
    if out.endswith(b"0\n"):
        out = out[:-2]
    return out


def build_and_run(path, name, cpu):
    exe = TMP / f"{name}_{cpu}.bin"
    rb = subprocess.run([str(ANLANG), "build", str(path), "-o", str(exe),
                         "--cpu", cpu],
                        cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if rb.returncode != 0:
        fail(f"{name}: {cpu} build failed rc={rb.returncode}",
             rb.stderr + rb.stdout)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if rn.returncode != 0:
        fail(f"{name}: {cpu} run failed rc={rn.returncode}", rn.stderr)
    return rn.stdout, exe


def run_all(name, source, expected):
    path = TMP / (name + ".anl")
    path.write_bytes(source.encode("latin-1"))
    interp = run_interp(path)
    if interp != expected:
        fail(f"{name}: interpreter output mismatch",
             b"got:\n" + interp[:4000] + b"\nexpected:\n" + expected[:4000])
    for cpu in ("baseline", "native"):
        out, _ = build_and_run(path, name, cpu)
        if out != expected:
            fail(f"{name}: {cpu} output mismatch",
                 b"got:\n" + out[:4000] + b"\nexpected:\n" + expected[:4000])
        if out != interp:
            fail(f"{name}: interpreter/{cpu} outputs differ")


def ref_xor(data, off, count, pat, unchecked=False):
    buf = bytearray(data)
    hlen = len(buf)
    if not unchecked and (off > hlen or count > hlen - off):
        return False, bytes(buf)
    if count and pat:
        plen = len(pat)
        for i in range(count):
            buf[off + i] ^= pat[i % plen]
    return True, bytes(buf)


def add_xor_case(cases, exp, idx, data, off, count, pat, unchecked=False):
    lines = []
    lines.append(f'    (let hx{idx} (bytes.new (const u64 1)))')
    lines.append(f'    (let ax{idx} (bytes.append_str hx{idx} {anl_lit(data)}))')
    op = "bytes.xor_pattern_unchecked" if unchecked else "bytes.xor_pattern"
    lines.append(
        f'    (call println_bool ({op} hx{idx} (const u64 {off}) '
        f'(const u64 {count}) {anl_lit(pat)}))')
    ok, out = ref_xor(data, off, count, pat, unchecked)
    exp.append(b"true\n" if ok else b"false\n")
    lines.append(f'    (call println_string (bytes.to_string hx{idx}))')
    exp.append(out + b"\n")
    lines.append(f'    (bytes.free hx{idx})')
    lines.append(f'    (drop ax{idx})')
    cases.append(lines)


def add_u32_load_case(cases, exp, idx, data, off, default):
    lines = []
    h = f"hl{idx}"
    a = f"al{idx}"
    lines.append(f'    (let {h} (bytes.new (const u64 1)))')
    lines.append(f'    (let {a} (bytes.append_str {h} {anl_lit(data)}))')
    lines.append(
        f'    (call println_u64 (bytes.load_u32_le {h} '
        f'(const u64 {off}) (const u64 {default})))')
    hlen = len(data)
    if off <= hlen and hlen - off >= 4:
        val = int.from_bytes(data[off:off + 4], "little")
    else:
        val = default
    exp.append(str(val).encode() + b"\n")
    lines.append(f'    (bytes.free {h})')
    lines.append(f'    (drop {a})')
    cases.append(lines)


def add_u32_store_case(cases, exp, idx, data, off, value):
    lines = []
    h = f"hs{idx}"
    a = f"as{idx}"
    lines.append(f'    (let {h} (bytes.new (const u64 1)))')
    lines.append(f'    (let {a} (bytes.append_str {h} {anl_lit(data)}))')
    lines.append(
        f'    (call println_bool (bytes.store_u32_le {h} '
        f'(const u64 {off}) (const u32 {value})))')
    hlen = len(data)
    ok = off <= hlen and hlen - off >= 4
    buf = bytearray(data)
    if ok:
        buf[off:off + 4] = (value & 0xFFFFFFFF).to_bytes(4, "little")
    exp.append(b"true\n" if ok else b"false\n")
    lines.append(f'    (call println_string (bytes.to_string {h}))')
    exp.append(bytes(buf) + b"\n")
    lines.append(f'    (bytes.free {h})')
    lines.append(f'    (drop {a})')
    cases.append(lines)


def build_source():
    rng = random.Random(0xB17E4)
    cases = []
    exp = []
    idx = 0

    # xor_pattern boundary cases (deterministic, including empty pattern and oob).
    xor_cases = [
        (b"", 0, 0, b""),
        (b"", 0, 0, b"a"),
        (b"", 0, 1, b"a"),
        (b"", 1, 0, b"a"),
        (b"abc", 0, 0, b""),
        (b"abc", 3, 0, b"K"),
        (b"abc", 3, 1, b"K"),
        (b"abc", 4, 0, b"K"),
        (b"abc", 2, 2, b"K"),
        (b"abcdef", 0, 6, b"\x00"),
        (b"abcdef", 0, 6, b"\xff"),
        (b"abcdef", 0, 6, b"ABCD"),
        (b"abcdef", 1, 5, b"ABCD"),
        (b"abcdef", 0, 6, b"0123456789abcdef"),
        (b"abcdef", 0, 6, b"0123456789abcdefg"),
        (b"abcdef", 0, 7, b"ABCD"),
        (b"abcdef", 7, 1, b"ABCD"),
        (b"abcdef", 1, U64_MAX, b"ABCD"),
        (b"abcdef", U64_MAX, 0, b"ABCD"),
        (b"abcdef", U64_MAX, 1, b"ABCD"),
    ]
    for data, off, count, pat in xor_cases:
        add_xor_case(cases, exp, idx, data, off, count, pat)
        idx += 1

    # Full pattern-length x boundary-length cross for the vector path sizes.
    pat_lens = [1, 2, 3, 4, 7, 16, 17, 33]
    lengths = [0, 1, 31, 32, 33, 127, 128, 129]
    for li, count in enumerate(lengths):
        if count == 0:
            data = bytes(rng.randrange(0, 256) for _ in range(5))
            off = li
        else:
            data = bytes((i * 37 + 11) & 0xFF for i in range(count + 5))
            off = 3
        for pi, plen in enumerate(pat_lens):
            pat = bytes((j * 53 + pi * 7 + 1) & 0xFF for j in range(plen))
            add_xor_case(cases, exp, idx, data, off, count, pat)
            idx += 1
    # Full-size 1024-byte cases for vector and scalar pattern paths.
    big = bytes((i * 29 + 7) & 0xFF for i in range(1029))
    for plen in (1, 4, 16, 33):
        pat = bytes((j * 97 + 3) & 0xFF for j in range(plen))
        add_xor_case(cases, exp, idx, big, 5, 1024, pat)
        idx += 1

    # Random offsets / lengths / patterns covering all pattern classes.
    pat_lens = [1, 2, 3, 4, 5, 7, 8, 15, 16, 17, 31, 32, 33]
    lengths = [0, 1, 2, 3, 4, 7, 15, 16, 17, 31, 32, 33, 47, 63, 64, 65, 96, 100, 127, 128, 129]
    for t in range(50):
        data = bytes(rng.randrange(0, 256) for _ in range(rng.choice(lengths)))
        plen = rng.choice(pat_lens)
        pat = bytes(rng.randrange(0, 256) for _ in range(plen))
        if t % 13 == 0:
            pat = b""
        hlen = len(data)
        mode = t % 7
        if mode == 0:
            off, count = 0, hlen
        elif mode == 1:
            off, count = hlen, 0
        elif mode == 2:
            off = rng.randrange(0, hlen + 1) if hlen else 0
            count = rng.randrange(0, hlen - off + 1)
        elif mode == 3:
            off = rng.randrange(0, hlen + 1) if hlen else 0
            count = min(32, hlen - off)
        elif mode == 4:
            off = rng.randrange(0, hlen + 1) if hlen else 0
            count = rng.randrange(0, min(8, hlen - off) + 1)
        elif mode == 5:
            off = hlen + rng.randrange(1, 4)
            count = rng.randrange(0, 4)
        else:
            off = rng.randrange(0, hlen + 1) if hlen else 0
            count = hlen - off + rng.randrange(1, 4)
        add_xor_case(cases, exp, idx, data, off, count, pat)
        idx += 1
    # Overflow-style off/len combinations.
    for off, count in ((U64_MAX, 0), (U64_MAX, 1), (U64_MAX - 3, 8), (1, U64_MAX)):
        add_xor_case(cases, exp, idx, b"0123456789", off, count, b"WXYZ")
        idx += 1

    # xor_pattern_unchecked valid-path cases (precondition off + len <= len(h)).
    unchecked_cases = [
        (b"", 0, 0, b"WXYZ"),
        (b"abc", 0, 0, b""),
        (b"abc", 3, 0, b"WXYZ"),
        (b"abc", 1, 2, b"WXYZ"),
        (bytes(range(32)), 0, 32, b"ABCD"),
        (bytes(range(33)), 1, 32, b"0123456789abcdef"),
        (bytes((i * 7) & 0xFF for i in range(129)), 1, 128, b"AB"),
        (bytes((i * 13 + 5) & 0xFF for i in range(1025)), 1, 1024, b"WXYZ"),
        (bytes((i * 13 + 5) & 0xFF for i in range(1025)), 1, 1024, b"0123456789abcdef"),
        (bytes((i * 17 + 3) & 0xFF for i in range(260)), 4, 256, b"z"),
    ]
    for data, off, count, pat in unchecked_cases:
        add_xor_case(cases, exp, idx, data, off, count, pat, unchecked=True)
        idx += 1
    for t in range(15):
        data = bytes(rng.randrange(0, 256) for _ in range(rng.choice(lengths)))
        hlen = len(data)
        off = rng.randrange(0, hlen + 1) if hlen else 0
        count = rng.randrange(0, hlen - off + 1)
        plen = rng.choice(pat_lens)
        pat = bytes(rng.randrange(0, 256) for _ in range(plen))
        add_xor_case(cases, exp, idx, data, off, count, pat, unchecked=True)
        idx += 1

    # set_len / capacity behavior.
    h = f"hsp{idx}"
    a = f"asp{idx}"
    lines = [
        f'    (let {h} (bytes.new (const u64 4)))',
        f'    (call println_u64 (bytes.capacity {h}))',
        f'    (call println_bool (bytes.set_len {h} (const u64 0)))',
        f'    (call println_bool (bytes.set_len {h} (const u64 4)))',
        f'    (call println_u64 (bytes.len {h}))',
        f'    (call println_string (bytes.to_string {h}))',
        f'    (call println_bool (bytes.set_len {h} (const u64 5)))',
        f'    (call println_u64 (bytes.len {h}))',
        f'    (call println_string (bytes.to_string {h}))',
        f'    (bytes.free {h})',
    ]
    exp.extend([b"4\n", b"true\n", b"true\n", b"4\n", b"\x00\x00\x00\x00\n",
                b"false\n", b"4\n", b"\x00\x00\x00\x00\n"])
    cases.append(lines)
    idx += 1

    h = f"hsz{idx}"
    a = f"asz{idx}"
    lines = [
        f'    (let {h} (bytes.new (const u64 16)))',
        f'    (let {a} (bytes.append_str {h} "abcdefgh"))',
        f'    (call println_bool (bytes.set_len {h} (const u64 4)))',
        f'    (call println_string (bytes.to_string {h}))',
        f'    (call println_bool (bytes.set_len {h} (const u64 8)))',
        f'    (call println_string (bytes.to_string {h}))',
        f'    (call println_u64 (bytes.len {h}))',
        f'    (call println_u64 (bytes.capacity {h}))',
        f'    (bytes.free {h})',
        f'    (drop {a})',
    ]
    exp.extend([b"true\n", b"abcd\n", b"true\n", b"abcd\x00\x00\x00\x00\n",
                b"8\n", b"16\n"])
    cases.append(lines)
    idx += 1

    h = f"hsr{idx}"
    lines = [
        f'    (let {h} (bytes.new (const u64 4)))',
        f'    (call println_u64 (bytes.capacity {h}))',
        f'    (call println_bool (bytes.reserve {h} (const u64 10)))',
        f'    (call println_u64 (bytes.capacity {h}))',
        f'    (call println_bool (bytes.reserve {h} (const u64 5)))',
        f'    (call println_u64 (bytes.capacity {h}))',
        f'    (call println_bool (bytes.set_len {h} (const u64 10)))',
        f'    (call println_u64 (bytes.len {h}))',
        f'    (call println_string (bytes.to_string {h}))',
        f'    (call println_bool (bytes.set_len {h} (const u64 11)))',
        f'    (call println_bool (bytes.set_len {h} (const u64 3)))',
        f'    (call println_string (bytes.to_string {h}))',
        f'    (bytes.free {h})',
    ]
    exp.extend([b"4\n", b"true\n", b"10\n", b"true\n", b"10\n", b"true\n",
                b"10\n", b"\x00" * 10 + b"\n", b"false\n", b"true\n",
                b"\x00\x00\x00\n"])
    cases.append(lines)
    idx += 1

    h = f"hsa{idx}"
    lines = [
        f'    (let {h} (bytes.new (const u64 8)))',
        f'    (call println_bool (bytes.set_len {h} (const u64 4)))',
        f'    (call println_bool (bytes.append_u8 {h} (const u32 65)))',
        f'    (call println_u64 (bytes.len {h}))',
        f'    (call println_string (bytes.to_string {h}))',
        f'    (bytes.free {h})',
    ]
    exp.extend([b"true\n", b"true\n", b"5\n", b"\x00\x00\x00\x00A\n"])
    cases.append(lines)
    idx += 1

    # Invalid handles for set_len / capacity.
    lines = [
        '    (call println_u64 (bytes.capacity (const i64 0)))',
        '    (call println_u64 (bytes.capacity (const i64 -1)))',
        '    (call println_bool (bytes.set_len (const i64 0) (const u64 1)))',
        '    (call println_bool (bytes.set_len (const i64 -1) (const u64 0)))',
    ]
    exp.extend([b"0\n", b"0\n", b"false\n", b"false\n"])
    cases.append(lines)

    # load_u32_le / store_u32_le boundary, unaligned and default cases.
    lb_lens = [0, 1, 3, 4, 5, 7, 8, 9, 16, 17, 33]
    vals = [0, 1, 0x01020304, 0xFFFFFFFF, 0x80000000]
    defaults = [0, 42, 0xFFFFFFFF, U64_MAX]
    for t, n in enumerate(lb_lens):
        data = bytes(rng.randrange(0, 256) for _ in range(n))
        hlen = len(data)
        if hlen >= 4:
            offs = sorted({0, 1, hlen - 4, hlen - 3, hlen, hlen + 1, U64_MAX})
        else:
            offs = sorted({0, 1, hlen, hlen + 1, U64_MAX})
        for k, off in enumerate(offs):
            add_u32_load_case(cases, exp, idx, data, off,
                              defaults[(t + k) % len(defaults)])
            idx += 1
            val = vals[(t + k) % len(vals)] if (t + k) % 3 else rng.getrandbits(32)
            add_u32_store_case(cases, exp, idx, data, off, val)
            idx += 1
        if hlen >= 4:
            val = rng.getrandbits(32)
            off = rng.randrange(0, hlen - 3)
            h = f"hr{idx}"
            a = f"ar{idx}"
            lines = [
                f'    (let {h} (bytes.new (const u64 1)))',
                f'    (let {a} (bytes.append_str {h} {anl_lit(data)}))',
                f'    (call println_bool (bytes.store_u32_le {h} (const u64 {off}) (const u32 {val})))',
                f'    (call println_u64 (bytes.load_u32_le {h} (const u64 {off}) (const u64 12345)))',
                f'    (call println_u64 (bytes.load_u32_le {h} (const u64 {off}) (const u64 0)))',
                f'    (call println_string (bytes.to_string {h}))',
                f'    (bytes.free {h})',
                f'    (drop {a})',
            ]
            buf = bytearray(data)
            buf[off:off + 4] = val.to_bytes(4, "little")
            exp.extend([b"true\n", str(val).encode() + b"\n",
                        str(val).encode() + b"\n", bytes(buf) + b"\n"])
            cases.append(lines)
            idx += 1

    # Invalid handles for u32 accessors and unchecked xor_pattern.
    lines = [
        '    (call println_u64 (bytes.load_u32_le (const i64 0) (const u64 0) (const u64 777)))',
        '    (call println_u64 (bytes.load_u32_le (const i64 -1) (const u64 0) (const u64 888)))',
        '    (call println_bool (bytes.store_u32_le (const i64 0) (const u64 0) (const u32 7)))',
        '    (call println_bool (bytes.store_u32_le (const i64 -1) (const u64 0) (const u32 7)))',
        '    (call println_bool (bytes.xor_pattern (const i64 0) (const u64 0) (const u64 0) ""))',
        '    (call println_bool (bytes.xor_pattern_unchecked (const i64 0) (const u64 0) (const u64 0) "WXYZ"))',
    ]
    exp.extend([b"777\n", b"888\n", b"false\n", b"false\n", b"false\n", b"false\n"])
    cases.append(lines)

    # Group cases into small functions to stay below the frontend variable cap.
    chunks = []
    cur = []
    lets = 0
    ncases = 0
    for case in cases:
        nlet = sum(1 for ln in case if ln.startswith('    (let '))
        if cur and (lets + nlet > 12 or ncases >= 6):
            chunks.append(cur)
            cur = []
            lets = 0
            ncases = 0
        cur.extend(case)
        lets += nlet
        ncases += 1
    if cur:
        chunks.append(cur)

    lines = [
        '(anl 1 (module bytesprims4)',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_bool))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
    ]
    for k, chunk in enumerate(chunks):
        lines.append(f'  (fn case{k} (params) (ret unit) (effects io alloc)')
        lines.extend(chunk)
        lines.append('    (return (const unit)))')
    lines.append('  (fn main (params) (ret u32) (effects io alloc)')
    for k in range(len(chunks)):
        lines.append(f'    (call case{k})')
    lines.append('    (return (const u32 0))))')
    src = "\n".join(lines) + "\n"
    return src, b"".join(exp)


def check_negative():
    cases = [
        ("neg_set_len_type", '''(anl 1 (module negsetlen)
  (fn main (params) (ret u32) (effects alloc)
    (let h (bytes.new (const u64 4)))
    (let r (bytes.set_len h (const u32 1)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_capacity_type", '''(anl 1 (module negcap)
  (fn main (params) (ret u32) (effects alloc)
    (let h (const u32 0))
    (let r (bytes.capacity h))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_store32_value_type", '''(anl 1 (module negstore32)
  (fn main (params) (ret u32) (effects alloc)
    (let h (bytes.new (const u64 4)))
    (let r (bytes.store_u32_le h (const u64 0) (const u64 1)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_load32_default_type", '''(anl 1 (module negload32)
  (fn main (params) (ret u32) (effects alloc)
    (let h (bytes.new (const u64 4)))
    (let r (bytes.load_u32_le h (const u64 0) (const u32 0)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_xor_unchecked_off_type", '''(anl 1 (module negxorunchecked)
  (fn main (params) (ret u32) (effects alloc)
    (let h (bytes.new (const u64 4)))
    (let r (bytes.xor_pattern_unchecked h (const u32 0) (const u64 1) "k"))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_set_len_effect", '''(anl 1 (module negeffect1)
  (fn main (params) (ret u32) (effects)
    (let h (const i64 0))
    (let r (bytes.set_len h (const u64 0)))
    (return (const u32 0))))
''', b"effect"),
        ("neg_capacity_effect", '''(anl 1 (module negeffect2)
  (fn main (params) (ret u32) (effects)
    (let h (const i64 0))
    (let r (bytes.capacity h))
    (return (const u32 0))))
''', b"effect"),
        ("neg_store32_effect", '''(anl 1 (module negeffect3)
  (fn main (params) (ret u32) (effects)
    (let h (const i64 0))
    (let r (bytes.store_u32_le h (const u64 0) (const u32 1)))
    (return (const u32 0))))
''', b"effect"),
        ("neg_load32_effect", '''(anl 1 (module negeffect4)
  (fn main (params) (ret u32) (effects)
    (let h (const i64 0))
    (let r (bytes.load_u32_le h (const u64 0) (const u64 1)))
    (return (const u32 0))))
''', b"effect"),
        ("neg_xor_unchecked_effect", '''(anl 1 (module negeffect5)
  (fn main (params) (ret u32) (effects)
    (let h (const i64 0))
    (let r (bytes.xor_pattern_unchecked h (const u64 0) (const u64 0) "ab"))
    (return (const u32 0))))
''', b"effect"),
    ]
    for name, source, needle in cases:
        path = TMP / (name + ".anl")
        path.write_bytes(source.encode("latin-1"))
        r = subprocess.run([str(ANLANG), "check", str(path)], cwd=str(ROOT),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        diag = r.stdout + r.stderr
        if r.returncode == 0 or needle.lower() not in diag.lower():
            fail(f"{name}: expected check failure containing {needle!r}", diag)


def evidence_source():
    return f'''(anl 1 (module bytesprims4evidence)
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn kernel_xor (params (p string) (n u64)) (ret bool) (effects io alloc)
    (let b (bytes.new (const u64 8)))
    (let a (bytes.append_str b p))
    (let r (bytes.xor_pattern b (const u64 0) n "WXYZ"))
    (call println_string (bytes.to_string b))
    (bytes.free b)
    (drop a)
    (return r))
  (fn main (params) (ret u32) (effects io alloc)
    (let s (args.get (const u64 0)))
    (let ok (call kernel_xor s (str.len s)))
    (call println_bool ok)
    (return (const u32 0))))
'''


def check_evidence():
    src = evidence_source()
    path = TMP / "evidence.anl"
    path.write_bytes(src.encode("latin-1"))
    ll = TMP / "evidence.ll"
    r = subprocess.run([str(ANLANG), "emit-llvm", str(path), str(ll)],
                       cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0 or not ll.exists():
        fail("evidence: emit-llvm failed", r.stderr + r.stdout)
    ir = ll.read_text()
    for needle in ("load <32 x i8>", "xor <32 x i8>", "store <32 x i8>",
                   "shufflevector <4 x i8>", "anl_bytes_xor_pattern_impl",
                   "anl_bytes_xor_pattern_unchecked", "alwaysinline"):
        if needle not in ir:
            fail(f"evidence: IR missing {needle!r}", ir.encode())

    exes = {}
    for cpu in ("baseline", "native"):
        exes[cpu] = TMP / f"evidence_{cpu}.bin"
        rb = subprocess.run([str(ANLANG), "build", str(path), "-o", str(exes[cpu]),
                             "--cpu", cpu],
                            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode != 0:
            fail(f"evidence: {cpu} build failed", rb.stderr + rb.stdout)
        arg = ("0123456789abcdefghijklmnopqrstuvwxyz" * 3)
        rr = subprocess.run([str(exes[cpu]), arg], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rr.returncode != 0:
            fail(f"evidence: {cpu} run failed", rr.stderr)
        out = rr.stdout
        expect = bytes(a ^ b"WXYZ"[i % 4] for i, a in enumerate(arg.encode()))
        if out != expect + b"\ntrue\n":
            fail(f"evidence: {cpu} output mismatch", out)

    if platform.machine().lower() in ("x86_64", "amd64") and shutil.which("objdump"):
        dis = {}
        for cpu in ("baseline", "native"):
            p = subprocess.run(["objdump", "-d", str(exes[cpu])],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if p.returncode != 0:
                fail(f"evidence: objdump failed for {cpu}")
            dis[cpu] = p.stdout.decode("latin-1")
        # Baseline must lower the 32-byte vector into SSE2 16-byte pairs.
        if not re.search(r"(movdqu|movups)", dis["baseline"]):
            fail("evidence: baseline binary missing unaligned vector move")
        if not re.search(r"\b(pxor|xorps)\b", dis["baseline"]):
            fail("evidence: baseline binary missing vector xor")
        if len(re.findall(r"\b(pxor|xorps)\b[^\n]*%xmm", dis["baseline"])) < 2:
            fail("evidence: baseline expected SSE2 16-byte xor pairs")
        # Native must contain a 4-way 128-byte unrolled ymm loop: four
        # independent xor destinations and four 32-byte stores.
        lines = [ln for ln in dis["native"].splitlines() if "\t" in ln]
        found_4way = False
        found_lines = []
        for i in range(len(lines)):
            win = lines[i:i + 16]
            xors = []
            stores = []
            for ln in win:
                mx = re.search(r"\bv(?:pxor|xorps)\b[^\n]*%ymm(\d+)\s*$", ln)
                if mx:
                    xors.append(mx.group(1))
                ms = re.search(r"\bvmov(?:ups|dqu|dqa)\b[^\n]*%ymm(\d+)", ln)
                if ms:
                    stores.append(ms.group(1))
            if len(set(xors)) >= 4 and len(set(stores)) >= 4:
                # Require the classic 0x20/0x40/0x60 stride inside the cluster.
                blob = "\n".join(win)
                if "0x20(" in blob and "0x40(" in blob and "0x60(" in blob:
                    found_4way = True
                    found_lines = [ln.strip() for ln in win if re.search(
                        r"\bv(?:pxor|xorps)\b[^\n]*%ymm\d+", ln)][:4]
                    break
        if not found_4way:
            fail("evidence: native binary missing 4-way 128B ymm xor/store loop",
                 dis["native"].encode())
        print("evidence ok: native 4-way 128B ymm xor/store loop present:")
        for line in found_lines:
            print("  " + line)
        print("evidence ok: baseline SSE2 16-byte pair loop present")
    else:
        print("evidence skipped objdump checks (non-x86 host or missing objdump)")


def main():
    src, exp = build_source()
    run_all("bytesprims4", src, exp)
    check_negative()
    check_evidence()
    print("bytes prims4 smoke ok")


if __name__ == "__main__":
    main()
